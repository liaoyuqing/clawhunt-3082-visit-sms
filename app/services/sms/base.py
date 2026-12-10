"""SmsProvider 抽象接口。

约定：send() 成功返回服务商消息 ID，失败一律抛 SmsError，由调用方决定是否重试。
异常里不带模板参数（模板参数含核验码），避免错误日志泄漏核验码。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class SmsError(Exception):
    """短信发送失败。retryable=False 表示重试无意义（模板非法、号码非法、余额不足等）。"""

    def __init__(self, message: str, *, code: str = "SMS_SEND_FAILED", retryable: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class SmsMessage:
    """一次发送请求。params 是模板变量，不含任何发送凭据。"""

    phone: str
    sign_name: str
    template_id: str
    params: dict[str, str] = field(default_factory=dict, repr=False)
    preview: str = ""
    biz_ref: str = ""


class SmsProvider(ABC):
    """服务商适配器接口。"""

    name: str = "base"

    @abstractmethod
    def send(self, message: SmsMessage) -> str:
        """发送一条模板短信，返回服务商消息 ID；失败抛 SmsError。"""
        raise NotImplementedError
