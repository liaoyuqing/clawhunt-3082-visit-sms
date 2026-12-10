"""发送编排：一次尝试一行 visit_notify_log，失败按指数退避重试。

重试语义（可被环境变量覆盖）：首次发送 1 次 + 最多 SMS_MAX_RETRIES 次重试（默认 3，
即最多 4 次发送，另有 SMS_MAX_ATTEMPTS 硬上限），第 n 次失败后等待
min(SMS_RETRY_CAP_SECONDS, SMS_RETRY_BASE_SECONDS * 2^(n-1)) 秒。
致命错误（模板非法、号码非法、余额不足等 retryable=False）立即停止，不再浪费配额。

记录写入用独立会话，逐次提交：业务事务回滚也不影响「失败已记录」这一事实。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models.notify_log import NotifyStatus, VisitNotifyLog
from app.services.sms.base import SmsError, SmsMessage, SmsProvider

ERROR_MAX_LEN = 500


def backoff_delay(settings: Settings, attempt: int) -> float:
    """第 attempt 次失败后的等待秒数：基数按 2 的幂增长，被上限截断。"""
    return min(
        settings.sms_retry_cap_seconds,
        settings.sms_retry_base_seconds * (2 ** (attempt - 1)),
    )


@dataclass(frozen=True)
class NotifyOutcome:
    template: str
    sent: bool
    attempts: int
    provider_msg_id: str | None
    errors: tuple[str, ...] = ()
    delays: tuple[float, ...] = ()
    log_ids: tuple[uuid.UUID, ...] = ()


class SmsNotifier:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        provider: SmsProvider,
        settings: Settings,
        *,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self.provider = provider
        self.settings = settings
        self._sleep = sleep or time.sleep
        self.last_errors: list[str] = []

    def send(
        self,
        *,
        booking_id: uuid.UUID,
        org_id: uuid.UUID,
        site_id: uuid.UUID,
        message: SmsMessage,
        template: str,
        dedupe_key: str | None = None,
        actor: str = "system",
    ) -> NotifyOutcome:
        max_attempts = self.settings.max_attempts
        errors: list[str] = []
        delays: list[float] = []
        log_ids: list[uuid.UUID] = []

        for attempt in range(1, max_attempts + 1):
            log_id = self._open_attempt(
                booking_id=booking_id,
                org_id=org_id,
                site_id=site_id,
                template=template,
                attempt=attempt,
                dedupe_key=dedupe_key,
                actor=actor,
            )
            log_ids.append(log_id)
            try:
                provider_msg_id = self.provider.send(message)
            except SmsError as exc:
                detail = f"{exc.code}: {exc}"[:ERROR_MAX_LEN]
                errors.append(detail)
                self.last_errors.append(detail)
                self._close_attempt(log_id, status=NotifyStatus.FAILED, error_message=detail)
                retryable = exc.retryable
                if attempt >= max_attempts or not retryable:
                    break
                delay = backoff_delay(self.settings, attempt)
                delays.append(delay)
                self._sleep(delay)
            except Exception as exc:  # 适配器自身的意外异常，也如实落库
                detail = f"{type(exc).__name__}: {exc}"[:ERROR_MAX_LEN]
                errors.append(detail)
                self.last_errors.append(detail)
                self._close_attempt(log_id, status=NotifyStatus.FAILED, error_message=detail)
                break
            else:
                self._close_attempt(log_id, status=NotifyStatus.SENT, provider_msg_id=provider_msg_id)
                return NotifyOutcome(
                    template=template,
                    sent=True,
                    attempts=attempt,
                    provider_msg_id=provider_msg_id,
                    errors=tuple(errors),
                    delays=tuple(delays),
                    log_ids=tuple(log_ids),
                )

        return NotifyOutcome(
            template=template,
            sent=False,
            attempts=len(log_ids),
            provider_msg_id=None,
            errors=tuple(errors),
            delays=tuple(delays),
            log_ids=tuple(log_ids),
        )

    def _open_attempt(
        self,
        *,
        booking_id: uuid.UUID,
        org_id: uuid.UUID,
        site_id: uuid.UUID,
        template: str,
        attempt: int,
        dedupe_key: str | None,
        actor: str,
    ) -> uuid.UUID:
        session = self._session_factory()
        try:
            log = VisitNotifyLog(
                booking_id=booking_id,
                org_id=org_id,
                site_id=site_id,
                template=template,
                status=NotifyStatus.PENDING.value,
                attempt=attempt,
                dedupe_key=dedupe_key,
                created_by=actor,
            )
            session.add(log)
            session.commit()
            return log.id
        finally:
            session.close()

    def _close_attempt(
        self,
        log_id: uuid.UUID,
        *,
        status: NotifyStatus,
        provider_msg_id: str | None = None,
        error_message: str | None = None,
    ) -> None:
        session = self._session_factory()
        try:
            log = session.get(VisitNotifyLog, log_id)
            if log is None:
                return
            log.status = status.value
            log.provider_msg_id = provider_msg_id
            log.error_message = error_message
            session.commit()
        finally:
            session.close()
