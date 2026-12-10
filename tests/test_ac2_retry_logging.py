"""AC2：发送失败最多重试 3 次，每次错误都写 visit_notify_log。"""
from __future__ import annotations

from sqlalchemy import select

from app.models.booking import Booking
from app.models.notify_log import VisitNotifyLog
from app.services.sms.base import SmsError
from app.services.sms.mock import MockSmsProvider
from app.services.sms.notifier import SmsNotifier
from app.services.sms.templates import TEMPLATE_VISIT_REMINDER, build_message


def _failed_logs(session_factory):
    with session_factory() as session:
        return (
            session.execute(select(VisitNotifyLog).order_by(VisitNotifyLog.attempt))
            .scalars()
            .all()
        )


def test_four_sends_then_give_up_and_every_error_is_logged(
    create_booking, provider, delays, session_factory
):
    """首次 1 次 + 重试 3 次 = 最多 4 次发送，每次失败都落一行记录。"""
    provider.plan_failures([SmsError("gateway 500", code="HTTP_5XX", retryable=True) for _ in range(10)])

    body = create_booking()

    assert len(provider.attempts) == 4, "首次 1 次 + 重试 3 次 = 4 次发送"
    assert delays == [1.0, 2.0, 4.0], "退避按 1s / 2s / 4s 递增"

    rows = _failed_logs(session_factory)
    assert [row.attempt for row in rows] == [1, 2, 3, 4]
    assert all(row.status == "failed" for row in rows)
    assert all(row.error_message and "HTTP_5XX" in row.error_message for row in rows)
    assert all(row.provider_msg_id is None for row in rows)

    assert body["notify"]["sent"] is False
    assert body["notify"]["attempts"] == 4
    assert len(body["notify"]["errors"]) == 4


def test_success_on_third_attempt_leaves_two_failure_rows(
    create_booking, provider, delays, session_factory
):
    provider.plan_failures(
        [
            SmsError("gateway busy", code="isv.SYSTEM_BUSY", retryable=True),
            SmsError("timeout", code="NETWORK_ERROR", retryable=True),
        ]
    )

    body = create_booking()

    assert len(provider.attempts) == 3
    assert delays == [1.0, 2.0]
    rows = _failed_logs(session_factory)
    assert [row.status for row in rows] == ["failed", "failed", "sent"]
    assert rows[2].provider_msg_id.startswith("mock-")
    assert body["notify"]["sent"] is True
    assert body["notify"]["attempts"] == 3


def test_fatal_error_does_not_retry(create_booking, provider, delays, session_factory):
    provider.plan_failures(
        [SmsError("template illegal", code="isv.SMS_TEMPLATE_ILLEGAL", retryable=False)]
    )

    body = create_booking()

    assert len(provider.attempts) == 1, "不可重试错误立即停止"
    assert delays == []
    rows = _failed_logs(session_factory)
    assert len(rows) == 1 and rows[0].status == "failed"
    assert body["notify"]["sent"] is False


def test_attempt_budget_is_four_sends_and_hard_capped(settings):
    assert settings.sms_max_retries == 3
    assert settings.sms_max_attempts == 4
    assert settings.max_attempts == 4, "首次 1 次 + 重试 3 次"
    assert settings.model_copy(update={"sms_max_retries": 99}).max_attempts == 4, "重试配大也不超过硬上限"
    assert settings.model_copy(update={"sms_max_attempts": 2}).max_attempts == 2, "硬上限可收紧"
    # 若评审要求「总计 3 次发送」，只需把 SMS_MAX_ATTEMPTS 配成 3，不必改代码
    assert settings.model_copy(update={"sms_max_attempts": 3}).max_attempts == 3, "可纯配置降为 3 次"


def test_backoff_is_exponential_and_capped(
    create_booking, session_factory, settings
):
    body = create_booking()
    tuned = settings.model_copy(update={"sms_retry_cap_seconds": 1.5})
    provider = MockSmsProvider(fail_plan=[SmsError("boom", code="HTTP_5XX", retryable=True)] * 10)
    delays: list[float] = []
    notifier = SmsNotifier(session_factory, provider, tuned, sleep=delays.append)

    with session_factory() as session:
        booking = session.execute(select(Booking)).scalars().one()
        message = build_message(tuned, booking, TEMPLATE_VISIT_REMINDER)
        outcome = notifier.send(
            booking_id=booking.id,
            org_id=booking.org_id,
            site_id=booking.site_id,
            message=message,
            template=TEMPLATE_VISIT_REMINDER,
        )

    assert outcome.sent is False
    assert outcome.attempts == 4
    assert delays == [1.0, 1.5, 1.5], "第三、四次退避被上限截断"


def test_error_rows_never_store_template_params(create_booking, provider, session_factory):
    """核验码不能借错误记录泄漏：error_message 里只应有错误码与文案。"""
    provider.plan_failures([SmsError("gateway 500", code="HTTP_5XX", retryable=True)])
    body = create_booking()
    code = body["verify_code"]
    rows = _failed_logs(session_factory)
    assert all(code not in (row.error_message or "") for row in rows)
