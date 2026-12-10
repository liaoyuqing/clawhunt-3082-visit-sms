"""按环境变量选择通道：默认 mock，生产切国内服务商。"""
from __future__ import annotations

import httpx

from app.config import Settings
from app.services.sms.aliyun import AliyunSmsProvider
from app.services.sms.base import SmsProvider
from app.services.sms.mock import MockSmsProvider


def build_provider(settings: Settings, *, client: httpx.Client | None = None) -> SmsProvider:
    name = (settings.sms_provider or "mock").strip().lower()
    if name == "mock":
        return MockSmsProvider()
    if name in {"aliyun", "aliyun_sms"}:
        return AliyunSmsProvider(
            access_key_id=settings.aliyun_key_id,
            access_key_secret=settings.aliyun_key_secret,
            endpoint=settings.aliyun_sms_endpoint,
            region_id=settings.aliyun_sms_region_id,
            client=client,
        )
    raise RuntimeError(f"未知短信通道: {name}（可选 mock / aliyun）")
