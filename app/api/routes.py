"""预约、结果页、管理短链与运维触发接口。"""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_notifier, get_settings_dep, require_admin
from app.config import Settings
from app.models.booking import Booking, BookingStatus
from app.schemas import (
    BookingCreateRequest,
    BookingListItem,
    BookingResultResponse,
    CancelRequest,
    NotifySummary,
    ReminderRunRequest,
    RescheduleRequest,
)
from app.services.booking_service import (
    BookingResult,
    cancel_booking,
    create_booking,
    decrypt_verify_code,
    get_booking,
    reschedule_booking,
)
from app.services.manage_link import build_manage_url, mask_phone, verify_manage_link
from app.services.reminder import run_due_reminders
from app.services.sms.notifier import SmsNotifier

router = APIRouter()


def _notify_summary(result: BookingResult) -> NotifySummary | None:
    outcome = result.outcome
    if outcome is None:
        return None
    return NotifySummary(
        template=outcome.template,
        sent=outcome.sent,
        attempts=outcome.attempts,
        provider_msg_id=outcome.provider_msg_id,
        errors=list(outcome.errors),
    )


def _result_payload(
    settings: Settings,
    result: BookingResult,
    *,
    with_verify_code: bool,
) -> BookingResultResponse:
    booking = result.booking
    verify_code = result.verify_code
    if with_verify_code and verify_code is None and booking.status == BookingStatus.CONFIRMED.value:
        verify_code = decrypt_verify_code(settings, booking.verify_code_ciphertext)
    return BookingResultResponse(
        booking_code=booking.booking_code,
        status=booking.status,
        site_name=booking.site_name,
        room_name=booking.room_name,
        visit_date=booking.visit_date,
        slot_code=booking.slot_code,
        slot_label=booking.slot_label,
        member_ref=booking.member_ref,
        contact_phone_masked=mask_phone(booking.contact_phone),
        manage_url=build_manage_url(settings, booking),
        verify_code=verify_code,
        notify=_notify_summary(result),
    )


@router.post("/bookings", response_model=BookingResultResponse, status_code=201)
def create_booking_endpoint(
    payload: BookingCreateRequest,
    session: Session = Depends(get_db),
    notifier: SmsNotifier = Depends(get_notifier),
    settings: Settings = Depends(get_settings_dep),
) -> BookingResultResponse:
    result = create_booking(
        session,
        notifier,
        settings,
        org_id=payload.org_id,
        site_id=payload.site_id,
        member_ref=payload.member_ref,
        contact_phone=payload.contact_phone,
        site_name=payload.site_name,
        room_name=payload.room_name,
        visit_date=payload.visit_date,
        slot_code=payload.slot_code,
    )
    return _result_payload(settings, result, with_verify_code=True)


@router.get("/bookings/{booking_code}/result", response_model=BookingResultResponse)
def booking_result_endpoint(
    booking_code: str,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> BookingResultResponse:
    booking = get_booking(session, booking_code)
    return _result_payload(settings, BookingResult(booking=booking, verify_code=None, outcome=None), with_verify_code=True)


@router.post("/bookings/{booking_code}/reschedule", response_model=BookingResultResponse)
def reschedule_endpoint(
    booking_code: str,
    payload: RescheduleRequest,
    session: Session = Depends(get_db),
    notifier: SmsNotifier = Depends(get_notifier),
    settings: Settings = Depends(get_settings_dep),
) -> BookingResultResponse:
    result = reschedule_booking(
        session,
        notifier,
        settings,
        booking_code=booking_code,
        visit_date=payload.visit_date,
        slot_code=payload.slot_code,
        reason=payload.reason,
    )
    return _result_payload(settings, result, with_verify_code=True)


@router.post("/bookings/{booking_code}/cancel", response_model=BookingResultResponse)
def cancel_endpoint(
    booking_code: str,
    payload: CancelRequest | None = None,
    session: Session = Depends(get_db),
    notifier: SmsNotifier = Depends(get_notifier),
    settings: Settings = Depends(get_settings_dep),
) -> BookingResultResponse:
    result = cancel_booking(
        session,
        notifier,
        settings,
        booking_code=booking_code,
        reason=payload.reason if payload else None,
    )
    return _result_payload(settings, result, with_verify_code=False)


@router.get("/bookings", response_model=list[BookingListItem])
def list_bookings_endpoint(
    site_id: uuid.UUID | None = Query(default=None),
    visit_date: date | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_db),
) -> list[BookingListItem]:
    stmt = select(Booking).where(Booking.deleted_at.is_(None))
    if site_id is not None:
        stmt = stmt.where(Booking.site_id == site_id)
    if visit_date is not None:
        stmt = stmt.where(Booking.visit_date == visit_date)
    stmt = stmt.order_by(Booking.visit_date, Booking.booking_code).limit(limit)
    rows = session.execute(stmt).scalars().all()
    return [
        BookingListItem(
            booking_code=row.booking_code,
            status=row.status,
            site_name=row.site_name,
            room_name=row.room_name,
            visit_date=row.visit_date,
            slot_label=row.slot_label,
            member_ref=row.member_ref,
            contact_phone_masked=mask_phone(row.contact_phone),
        )
        for row in rows
    ]


manage_router = APIRouter()


@manage_router.get("/{manage_code}")
def manage_page_endpoint(
    manage_code: str,
    request: Request,
    e: int | None = Query(default=None),
    s: str | None = Query(default=None),
    session: Session = Depends(get_db),
) -> dict:
    settings = request.app.state.settings
    if not verify_manage_link(settings, manage_code, e, s):
        raise HTTPException(status_code=404, detail={"code": "manage_link_not_found", "message": "短链无效或已失效"})
    booking = session.execute(
        select(Booking).where(Booking.manage_code == manage_code, Booking.deleted_at.is_(None))
    ).scalar_one_or_none()
    if booking is None:
        raise HTTPException(status_code=404, detail={"code": "manage_link_not_found", "message": "短链无效或已失效"})
    actions = ["reschedule", "cancel"] if booking.status == BookingStatus.CONFIRMED.value else []
    return {
        "booking_code": booking.booking_code,
        "status": booking.status,
        "site_name": booking.site_name,
        "room_name": booking.room_name,
        "visit_date": booking.visit_date.isoformat(),
        "slot_label": booking.slot_label,
        "member_ref": booking.member_ref,
        "contact_phone_masked": mask_phone(booking.contact_phone),
        "actions": actions,
    }


@router.post("/admin/reminders/run", dependencies=[Depends(require_admin)])
def run_reminders_endpoint(payload: ReminderRunRequest, request: Request) -> dict:
    result = run_due_reminders(
        request.app.state.settings,
        request.app.state.session_factory,
        request.app.state.notifier,
        target_date=payload.target_date,
        dry_run=payload.dry_run,
    )
    return result.as_dict()
