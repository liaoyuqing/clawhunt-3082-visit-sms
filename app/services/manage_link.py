"""管理短链与手机号脱敏。

短链形如 `{PUBLIC_BASE_URL}/m/{8 位随机码}?e={过期时间戳}&s={HMAC 签名}`。
签名覆盖「编码 + 过期时间」，默认 30 天后失效；少参数、改编码、改过期时间都会校验失败，
避免 8 位编码被枚举后长期可读。短链不含预约 UUID、手机号或核验码。
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta

from app.config import Settings
from app.models.booking import Booking


def _sign(key: str, code: str, expire_at: int) -> str:
    message = f"{code}:{expire_at}".encode("utf-8")
    return hmac.new(key.encode("utf-8"), message, hashlib.sha256).hexdigest()[:16]


def build_manage_url(settings: Settings, booking: Booking, *, now: datetime | None = None) -> str:
    settings.require("public_base_url")
    settings.require("manage_signing_key")
    moment = now or datetime.now(settings.tz)
    expire_at = int((moment + timedelta(days=settings.manage_link_ttl_days)).timestamp())
    signature = _sign(settings.manage_signing_key, booking.manage_code, expire_at)
    base = settings.public_base_url.rstrip("/")
    return f"{base}/m/{booking.manage_code}?e={expire_at}&s={signature}"


def verify_manage_link(
    settings: Settings,
    code: str,
    expire_at: int | None,
    signature: str | None,
    *,
    now: datetime | None = None,
) -> bool:
    """校验签名与有效期；缺参数、过期或签名不符都返回 False（调用方统一 404）。"""
    if not expire_at or not signature:
        return False
    moment = now or datetime.now(settings.tz)
    if expire_at < int(moment.timestamp()):
        return False
    expected = _sign(settings.manage_signing_key, code, expire_at)
    return hmac.compare_digest(expected, signature)


def mask_phone(phone: str) -> str:
    if len(phone) < 7:
        return "***"
    return f"{phone[:3]}****{phone[-4:]}"
