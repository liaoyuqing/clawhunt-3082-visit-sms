"""AC3：到访前一天 18:00 批量提醒，已取消/已改期的预约不发旧时段提醒。"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models.booking import Booking
from app.models.notify_log import VisitNotifyLog
from app.scheduler import REMINDER_HOUR, REMINDER_JOB_ID, REMINDER_MINUTE, reminder_trigger
from app.services.manage_link import verify_manage_link
from app.services.reminder import dedupe_key_for, run_due_reminders
from app.services.sms.templates import TEMPLATE_CANCEL_RECEIPT, TEMPLATE_VISIT_REMINDER

from .conftest import today


def _tomorrow() -> str:
    return (today() + timedelta(days=1)).isoformat()


def test_reminder_batch_covers_only_confirmed_bookings_of_target_date(
    create_booking, client, provider, settings, session_factory, notifier
):
    create_booking(visit_date=_tomorrow(), contact_phone="13800000011", member_ref="M-11")
    create_booking(visit_date=_tomorrow(), contact_phone="13800000012", member_ref="M-12")
    cancelled = create_booking(visit_date=_tomorrow(), contact_phone="13800000013", member_ref="M-13")
    create_booking(
        visit_date=(today() + timedelta(days=5)).isoformat(),
        contact_phone="13800000014",
        member_ref="M-14",
    )
    assert client.post(f"/api/v1/bookings/{cancelled['booking_code']}/cancel", json={}).status_code == 200

    provider.outbox.clear()
    provider.attempts.clear()

    result = run_due_reminders(settings, session_factory, notifier, target_date=today() + timedelta(days=1))

    assert result.scanned == 2, "目标日期只有两条仍有效的预约命中扫描"
    assert result.sent == 2 and result.failed == 0
    assert len(provider.outbox) == 2
    phones = sorted(record.phone for record in provider.outbox)
    assert phones == ["13800000011", "13800000012"]
    for record in provider.outbox:
        assert record.template_id == settings.sms_template_visit_reminder
        assert record.params["slot"] == "09:30-11:00"
        assert "code" not in record.params, "提醒短信不带核验码"
        assert record.params["date"].endswith("日")
    assert "13800000013" not in phones, "已取消的预约不发提醒"
    assert "13800000014" not in phones, "其他日期的预约不发提醒"


def test_reminder_carries_the_manage_short_link(create_booking, provider, settings, session_factory, notifier):
    booking = create_booking(visit_date=_tomorrow())
    provider.outbox.clear()
    run_due_reminders(settings, session_factory, notifier, target_date=today() + timedelta(days=1))
    record = provider.outbox[0]
    link = record.params["link"]
    # 链接在发送时刻重新签发，过期时间戳可能与创建响应差 1 秒，因此比对编码与签名是否有效，
    # 而不是整串相等（整串相等会让用例在跨秒时随机失败）
    assert link.startswith(settings.public_base_url.rstrip("/") + "/m/")
    code, _, query = link.split("/m/", 1)[1].partition("?")
    params = dict(part.split("=", 1) for part in query.split("&"))
    assert code == urlparse(booking["manage_url"]).path.rsplit("/", 1)[-1], "提醒指向同一预约的管理短链"
    assert verify_manage_link(settings, code, int(params["e"]), params["s"]), "提醒里的短链签名有效"


def test_cancelled_booking_never_receives_reminder(
    create_booking, client, provider, settings, session_factory, notifier
):
    booking = create_booking(visit_date=_tomorrow())
    client.post(f"/api/v1/bookings/{booking['booking_code']}/cancel", json={"reason": "会员行程变更"})

    provider.outbox.clear()
    result = run_due_reminders(settings, session_factory, notifier, target_date=today() + timedelta(days=1))

    assert result.scanned == 0
    assert result.sent == 0 and provider.outbox == []
    with session_factory() as session:
        templates = [row.template for row in session.execute(select(VisitNotifyLog)).scalars().all()]
    assert TEMPLATE_VISIT_REMINDER not in templates


def test_rescheduled_booking_is_not_reminded_for_the_old_date(
    create_booking, client, provider, settings, session_factory, notifier
):
    booking = create_booking(visit_date=_tomorrow())
    new_date = today() + timedelta(days=6)
    response = client.post(
        f"/api/v1/bookings/{booking['booking_code']}/reschedule",
        json={"visit_date": new_date.isoformat(), "slot_code": "B", "reason": "改期"},
    )
    assert response.status_code == 200, response.text

    provider.outbox.clear()
    old_run = run_due_reminders(settings, session_factory, notifier, target_date=today() + timedelta(days=1))
    assert old_run.scanned == 0 and old_run.sent == 0
    assert provider.outbox == [], "改期后不得再发旧日期的提醒"

    new_run = run_due_reminders(settings, session_factory, notifier, target_date=new_date)
    assert new_run.sent == 1
    assert provider.outbox[0].params["slot"] == "14:00-16:00", "提醒里是新时段"


def test_reminder_is_idempotent_across_repeated_runs(
    create_booking, provider, settings, session_factory, notifier
):
    booking = create_booking(visit_date=_tomorrow())
    provider.outbox.clear()
    target = today() + timedelta(days=1)

    first = run_due_reminders(settings, session_factory, notifier, target_date=target)
    second = run_due_reminders(settings, session_factory, notifier, target_date=target)

    assert first.sent == 1 and second.sent == 0
    assert second.skipped == 1
    assert len(provider.outbox) == 1, "重复触发 cron 不会重复发短信"
    with session_factory() as session:
        row = session.execute(
            select(Booking).where(Booking.booking_code == booking["booking_code"])
        ).scalar_one()
        assert row.last_notified_at is not None


def test_cancel_receipt_is_sent_with_booking_code(create_booking, client, provider, settings):
    booking = create_booking()
    provider.outbox.clear()
    response = client.post(
        f"/api/v1/bookings/{booking['booking_code']}/cancel",
        json={"reason": "临时出差"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "cancelled"
    assert payload["verify_code"] is None, "取消后结果页不再回显核验码"
    assert payload["notify"]["template"] == TEMPLATE_CANCEL_RECEIPT
    assert len(provider.outbox) == 1
    receipt = provider.outbox[0]
    assert receipt.template_id == settings.sms_template_cancel_receipt
    assert receipt.params["booking_code"] == booking["booking_code"]
    assert "code" not in receipt.params


def test_daily_trigger_fires_at_18_00():
    trigger = reminder_trigger("Asia/Shanghai")
    text = str(trigger)
    assert f"hour='{REMINDER_HOUR}'" in text
    assert f"minute='{REMINDER_MINUTE}'" in text
    assert "day='*'" not in text and "day_of_week='*'" not in text, "每天触发，不限定星期"
    assert REMINDER_HOUR == 18 and REMINDER_MINUTE == 0
    assert REMINDER_JOB_ID == "visit-reminder-daily"

    tz = ZoneInfo("Asia/Shanghai")
    before = datetime(2026, 12, 10, 9, 0, tzinfo=tz)
    after = datetime(2026, 12, 10, 19, 0, tzinfo=tz)
    assert trigger.get_next_fire_time(None, before) == datetime(2026, 12, 10, 18, 0, tzinfo=tz)
    assert trigger.get_next_fire_time(None, after) == datetime(2026, 12, 11, 18, 0, tzinfo=tz)


def test_default_target_is_tomorrow(create_booking, provider, settings, session_factory, notifier):
    create_booking(visit_date=_tomorrow())
    provider.outbox.clear()
    result = run_due_reminders(settings, session_factory, notifier)
    assert result.target_date == today() + timedelta(days=1)
    assert result.sent == 1


def test_dry_run_does_not_send(create_booking, provider, settings, session_factory, notifier):
    create_booking(visit_date=_tomorrow())
    provider.outbox.clear()
    result = run_due_reminders(
        settings, session_factory, notifier, target_date=today() + timedelta(days=1), dry_run=True
    )
    assert result.scanned == 1
    assert result.sent == 0
    assert provider.outbox == []


def test_dedupe_key_is_per_booking_per_date():
    key = dedupe_key_for(uuid.UUID(int=1), today())
    assert today().isoformat() in key
    assert TEMPLATE_VISIT_REMINDER in key
    assert key != dedupe_key_for(uuid.UUID(int=1), today() + timedelta(days=1))

def test_pending_row_blocks_resend_and_reset_marks_failed(
    create_booking, provider, settings, session_factory, notifier
):
    """崩溃留下的 pending 行也算已占用，重跑不会再发；reset 后才放行。"""
    booking = create_booking(visit_date=_tomorrow())
    provider.outbox.clear()
    provider.attempts.clear()

    with session_factory() as session:
        row = session.execute(select(Booking).where(Booking.booking_code == booking["booking_code"])).scalar_one()
        key = dedupe_key_for(row.id, row.visit_date)
        session.add(
            VisitNotifyLog(
                booking_id=row.id,
                org_id=row.org_id,
                site_id=row.site_id,
                template=TEMPLATE_VISIT_REMINDER,
                status="pending",
                attempt=1,
                dedupe_key=key,
            )
        )
        session.commit()

    blocked = run_due_reminders(settings, session_factory, notifier, target_date=today() + timedelta(days=1))
    assert blocked.sent == 0 and blocked.skipped == 1
    assert provider.outbox == [], "pending 占用期间不能再发一次"

    from app.services.reminder import reset_stale_pending

    with session_factory() as session:
        pending_row = session.execute(
            select(VisitNotifyLog).where(VisitNotifyLog.dedupe_key == key)
        ).scalar_one()
        pending_row.created_at = datetime.now(ZoneInfo("UTC")) - timedelta(hours=2)
        session.commit()

    assert reset_stale_pending(session_factory, older_than_minutes=30) == 1
    again = run_due_reminders(settings, session_factory, notifier, target_date=today() + timedelta(days=1))
    assert again.sent == 1, "过期 pending 被清理后可以重发"
    assert len(provider.outbox) == 1
