"""预约业务：创建、改期、取消，并在每个事件后触发对应短信。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.booking import Booking, BookingStatus
from app.models.booking_change import BookingChange, BookingChangeType
from app.services.sms.notifier import NotifyOutcome, SmsNotifier
from app.services.sms.templates import (
    TEMPLATE_BOOKING_CONFIRMED,
    TEMPLATE_CANCEL_RECEIPT,
    build_message,
)

SLOT_CATALOG: dict[str, str] = {
    "A": "09:30-11:00",
    "B": "14:00-16:00",
    "C": "19:00-20:30",
}
MAX_BOOKING_HORIZON_DAYS = 180
BOOKING_CODE_PREFIX = "BK"


class BookingError(Exception):
    """业务错误：带 HTTP 状态码与机器可读 code。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class BookingResult:
    booking: Booking
    verify_code: str | None
    outcome: NotifyOutcome | None


def _fernet(settings: Settings) -> Fernet:
    settings.require("verify_code_key")
    return Fernet(settings.verify_code_key.encode("utf-8"))


def issue_verify_code() -> str:
    """6 位数字核验码（secrets，不用 random）。"""
    return f"{secrets.randbelow(900000) + 100000}"


def digest_verify_code(settings: Settings, code: str) -> str:
    settings.require("verify_code_key")
    return hmac.new(
        settings.verify_code_key.encode("utf-8"), code.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def encrypt_verify_code(settings: Settings, code: str) -> str:
    return _fernet(settings).encrypt(code.encode("utf-8")).decode("ascii")


def decrypt_verify_code(settings: Settings, ciphertext: str) -> str | None:
    try:
        return _fernet(settings).decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def _today(settings: Settings) -> date:
    return datetime.now(settings.tz).date()


def validate_visit_date(settings: Settings, visit_date: date, today: date | None = None) -> None:
    base = today or _today(settings)
    if visit_date < base:
        raise BookingError("visit_date_in_past", "到访日期不能早于今天", 422)
    if visit_date > base + timedelta(days=MAX_BOOKING_HORIZON_DAYS):
        raise BookingError("visit_date_too_far", "到访日期超出可预约范围", 422)


def resolve_slot(slot_code: str) -> str:
    label = SLOT_CATALOG.get(slot_code.upper())
    if label is None:
        raise BookingError("unknown_slot", "未知时段", 422)
    return label


def get_booking(session: Session, booking_code: str) -> Booking:
    booking = session.execute(
        select(Booking).where(Booking.booking_code == booking_code, Booking.deleted_at.is_(None))
    ).scalar_one_or_none()
    if booking is None:
        raise BookingError("booking_not_found", "预约不存在", 404)
    return booking


def _unique_booking_code(session: Session) -> str:
    for _ in range(8):
        candidate = f"{BOOKING_CODE_PREFIX}{secrets.token_hex(4).upper()}"
        exists = session.execute(select(Booking.id).where(Booking.booking_code == candidate)).first()
        if exists is None:
            return candidate
    raise BookingError("code_generation_failed", "预约号生成失败", 500)


def _unique_manage_code(session: Session) -> str:
    for _ in range(8):
        candidate = secrets.token_hex(4)
        exists = session.execute(select(Booking.id).where(Booking.manage_code == candidate)).first()
        if exists is None:
            return candidate
    raise BookingError("code_generation_failed", "短链编码生成失败", 500)


def create_booking(
    session: Session,
    notifier: SmsNotifier,
    settings: Settings,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    member_ref: str,
    contact_phone: str,
    site_name: str,
    room_name: str,
    visit_date: date,
    slot_code: str,
    actor: str = "portal",
    today: date | None = None,
) -> BookingResult:
    validate_visit_date(settings, visit_date, today)
    slot_label = resolve_slot(slot_code)
    verify_code = issue_verify_code()

    booking = Booking(
        org_id=org_id,
        site_id=site_id,
        booking_code=_unique_booking_code(session),
        manage_code=_unique_manage_code(session),
        member_ref=member_ref,
        contact_phone=contact_phone,
        site_name=site_name,
        room_name=room_name,
        visit_date=visit_date,
        slot_code=slot_code.upper(),
        slot_label=slot_label,
        status=BookingStatus.CONFIRMED.value,
        verify_code_digest=digest_verify_code(settings, verify_code),
        verify_code_ciphertext=encrypt_verify_code(settings, verify_code),
        created_by=actor,
    )
    session.add(booking)
    session.flush()
    session.add(
        BookingChange(
            booking_id=booking.id,
            org_id=org_id,
            site_id=site_id,
            change_type=BookingChangeType.CONFIRMED.value,
            to_visit_date=visit_date,
            to_slot_label=slot_label,
            created_by=actor,
        )
    )
    session.commit()

    message = build_message(settings, booking, TEMPLATE_BOOKING_CONFIRMED, verify_code=verify_code)
    outcome = notifier.send(
        booking_id=booking.id,
        org_id=org_id,
        site_id=site_id,
        message=message,
        template=TEMPLATE_BOOKING_CONFIRMED,
        actor=actor,
    )
    if outcome.sent:
        booking.last_notified_at = datetime.now(settings.tz)
        session.commit()
    return BookingResult(booking=booking, verify_code=verify_code, outcome=outcome)


def reschedule_booking(
    session: Session,
    notifier: SmsNotifier,
    settings: Settings,
    *,
    booking_code: str,
    visit_date: date,
    slot_code: str,
    reason: str | None = None,
    actor: str = "portal",
    today: date | None = None,
) -> BookingResult:
    booking = get_booking(session, booking_code)
    if booking.status != BookingStatus.CONFIRMED.value:
        raise BookingError("booking_not_active", "预约已取消或已完成，不能改期", 409)
    validate_visit_date(settings, visit_date, today)
    slot_label = resolve_slot(slot_code)
    if visit_date == booking.visit_date and slot_code.upper() == booking.slot_code:
        raise BookingError("booking_unchanged", "新时段与当前时段相同", 409)

    from_date, from_slot = booking.visit_date, booking.slot_label
    booking.visit_date = visit_date
    booking.slot_code = slot_code.upper()
    booking.slot_label = slot_label
    session.add(
        BookingChange(
            booking_id=booking.id,
            org_id=booking.org_id,
            site_id=booking.site_id,
            change_type=BookingChangeType.RESCHEDULED.value,
            from_visit_date=from_date,
            to_visit_date=visit_date,
            from_slot_label=from_slot,
            to_slot_label=slot_label,
            reason=reason,
            created_by=actor,
        )
    )
    session.commit()

    verify_code = decrypt_verify_code(settings, booking.verify_code_ciphertext)
    message = build_message(settings, booking, TEMPLATE_BOOKING_CONFIRMED, verify_code=verify_code)
    outcome = notifier.send(
        booking_id=booking.id,
        org_id=booking.org_id,
        site_id=booking.site_id,
        message=message,
        template=TEMPLATE_BOOKING_CONFIRMED,
        actor=actor,
    )
    if outcome.sent:
        booking.last_notified_at = datetime.now(settings.tz)
        session.commit()
    return BookingResult(booking=booking, verify_code=None, outcome=outcome)


def cancel_booking(
    session: Session,
    notifier: SmsNotifier,
    settings: Settings,
    *,
    booking_code: str,
    reason: str | None = None,
    actor: str = "portal",
) -> BookingResult:
    booking = get_booking(session, booking_code)
    if booking.status == BookingStatus.CANCELLED.value:
        raise BookingError("already_cancelled", "预约已取消，无需重复操作", 409)
    if booking.status != BookingStatus.CONFIRMED.value:
        raise BookingError("booking_not_active", "预约状态不允许取消", 409)

    booking.status = BookingStatus.CANCELLED.value
    session.add(
        BookingChange(
            booking_id=booking.id,
            org_id=booking.org_id,
            site_id=booking.site_id,
            change_type=BookingChangeType.CANCELLED.value,
            from_visit_date=booking.visit_date,
            from_slot_label=booking.slot_label,
            reason=reason,
            created_by=actor,
        )
    )
    session.commit()

    message = build_message(settings, booking, TEMPLATE_CANCEL_RECEIPT)
    outcome = notifier.send(
        booking_id=booking.id,
        org_id=booking.org_id,
        site_id=booking.site_id,
        message=message,
        template=TEMPLATE_CANCEL_RECEIPT,
        actor=actor,
    )
    return BookingResult(booking=booking, verify_code=None, outcome=outcome)
