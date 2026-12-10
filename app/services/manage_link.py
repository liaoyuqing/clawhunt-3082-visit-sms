"""管理短链与手机号脱敏。

短链只带 8 位 manage_code，不含预约 UUID、手机号或核验码；
短链落到前台管理页（/m/{code}），可查看时段并做改期/取消。
"""
from __future__ import annotations

from app.config import Settings
from app.models.booking import Booking


def build_manage_url(settings: Settings, booking: Booking) -> str:
    settings.require("public_base_url")
    return f"{settings.public_base_url.rstrip('/')}/m/{booking.manage_code}"


def mask_phone(phone: str) -> str:
    if len(phone) < 7:
        return "***"
    return f"{phone[:3]}****{phone[-4:]}"
