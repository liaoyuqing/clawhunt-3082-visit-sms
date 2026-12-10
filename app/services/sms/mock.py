"""mock 适配器：不发网络请求，把请求留在内存里，供测试与本地联调断言。

fail_plan 允许脚本化失败序列（每个元素是一次失败的异常），用于验证重试与写入记录。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

from app.services.sms.base import SmsError, SmsMessage, SmsProvider


@dataclass(frozen=True)
class MockSmsRecord:
    phone: str
    sign_name: str
    template_id: str
    params: dict[str, str]
    text: str
    provider_msg_id: str


def render_preview(preview: str, params: dict[str, str], sign_name: str) -> str:
    """把模板变量套进预览串；只用于 mock 与本地演示，真实文案在服务商侧模板里。"""
    values = dict(params)
    values["sign"] = sign_name
    return preview.format(**values)


class MockSmsProvider(SmsProvider):
    name = "mock"

    def __init__(self, fail_plan: list[SmsError] | None = None) -> None:
        self.outbox: list[MockSmsRecord] = []
        self.attempts: list[SmsMessage] = []
        self._fail_plan: list[SmsError] = list(fail_plan or [])
        self._lock = threading.Lock()

    def plan_failures(self, errors: list[SmsError]) -> None:
        with self._lock:
            self._fail_plan = list(errors)

    def send(self, message: SmsMessage) -> str:
        with self._lock:
            self.attempts.append(message)
            if self._fail_plan:
                raise self._fail_plan.pop(0)
            msg_id = f"mock-{len(self.outbox) + 1:05d}"
            self.outbox.append(
                MockSmsRecord(
                    phone=message.phone,
                    sign_name=message.sign_name,
                    template_id=message.template_id,
                    params=dict(message.params),
                    text=render_preview(message.preview, message.params, message.sign_name),
                    provider_msg_id=msg_id,
                )
            )
            return msg_id
