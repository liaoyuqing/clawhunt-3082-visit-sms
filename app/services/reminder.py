"""到访前一天 18:00 的批量提醒。

筛选条件：visit_date = 目标日期、status = confirmed、未软删除。
已取消的预约不会命中；改期到其他日期的预约也不会出现在旧日期里（visit_date 已更新）。
幂等：同一预约同一模板同一到访日期只发一次，靠 visit_notify_log 的成功记录与短事务行锁保证。
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models.booking import Booking, BookingStatus
from app.models.notify_log import NotifyStatus, VisitNotifyLog
from app.services.sms.notifier import SmsNotifier
from app.services.sms.templates import TEMPLATE_VISIT_REMINDER, build_message


@dataclass
class ReminderRunResult:
    target_date: date
    dry_run: bool = False
    scanned: int = 0
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    items: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def dedupe_key_for(booking_id: uuid.UUID, visit_date: date) -> str:
    return f"{booking_id}:{TEMPLATE_VISIT_REMINDER}:{visit_date.isoformat()}"


def select_due_booking_ids(session: Session, target_date: date) -> list[uuid.UUID]:
    stmt = (
        select(Booking.id)
        .where(
            Booking.visit_date == target_date,
            Booking.status == BookingStatus.CONFIRMED.value,
            Booking.deleted_at.is_(None),
        )
        .order_by(Booking.visit_date, Booking.booking_code)
    )
    return list(session.execute(stmt).scalars().all())


def _already_claimed(session: Session, dedupe_key: str) -> bool:
    """已成功或正在发送都算已占用，避免崩溃留下的 pending 行被再发一次。"""
    stmt = select(VisitNotifyLog.id).where(
        VisitNotifyLog.dedupe_key == dedupe_key,
        VisitNotifyLog.status.in_((NotifyStatus.SENT.value, NotifyStatus.PENDING.value)),
    )
    return session.execute(stmt).first() is not None


def reset_stale_pending(
    session_factory: sessionmaker[Session], older_than_minutes: int = 30
) -> int:
    """把超时未收尾的 pending 行标记为 failed，交由运维决定是否重跑。"""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max(1, older_than_minutes))
    with session_factory() as session:
        rows = (
            session.execute(
                select(VisitNotifyLog).where(
                    VisitNotifyLog.status == NotifyStatus.PENDING.value,
                    VisitNotifyLog.created_at < cutoff,
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            row.status = NotifyStatus.FAILED.value
            row.error_message = "stale_pending_reset"
        session.commit()
        return len(rows)


def run_due_reminders(
    settings: Settings,
    session_factory: sessionmaker[Session],
    notifier: SmsNotifier,
    *,
    target_date: date | None = None,
    dry_run: bool = False,
    today: date | None = None,
) -> ReminderRunResult:
    base_day = today or datetime.now(settings.tz).date()
    target = target_date or (base_day + timedelta(days=1))
    result = ReminderRunResult(target_date=target, dry_run=dry_run)

    with session_factory() as probe:
        booking_ids = select_due_booking_ids(probe, target)
    result.scanned = len(booking_ids)

    for booking_id in booking_ids:
        session = session_factory()
        try:
            booking = session.execute(
                select(Booking)
                .where(
                    Booking.id == booking_id,
                    Booking.status == BookingStatus.CONFIRMED.value,
                    Booking.deleted_at.is_(None),
                )
                .with_for_update(key_share=True, skip_locked=True)
            ).scalar_one_or_none()
            if booking is None:
                result.skipped += 1
                result.items.append({"booking_code": None, "booking_id": str(booking_id), "result": "skipped", "reason": "locked_or_changed"})
                continue

            key = dedupe_key_for(booking.id, booking.visit_date)
            if _already_claimed(session, key):
                result.skipped += 1
                result.items.append({"booking_code": booking.booking_code, "result": "skipped", "reason": "already_claimed"})
                continue

            if dry_run:
                result.items.append({"booking_code": booking.booking_code, "result": "dry_run"})
                continue

            message = build_message(settings, booking, TEMPLATE_VISIT_REMINDER)
            outcome = notifier.send(
                booking_id=booking.id,
                org_id=booking.org_id,
                site_id=booking.site_id,
                message=message,
                template=TEMPLATE_VISIT_REMINDER,
                dedupe_key=key,
            )
            if outcome.sent:
                result.sent += 1
                booking.last_notified_at = datetime.now(settings.tz)
                session.commit()
                result.items.append({"booking_code": booking.booking_code, "result": "sent", "attempts": outcome.attempts})
            else:
                result.failed += 1
                result.items.append({"booking_code": booking.booking_code, "result": "failed", "attempts": outcome.attempts, "errors": list(outcome.errors)})
        finally:
            session.close()

    return result
