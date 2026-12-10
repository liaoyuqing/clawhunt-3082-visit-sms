"""3 个短信模板的参数映射与预览文案。

模板 ID 与签名一律来自环境变量；本文件只定义「变量名 → 值」的对应关系，
真实文案保存在服务商模板库里（预览串仅用于 mock 与本地演示）。
核验码只会出现在「预约成功」模板的变量里。
"""
from __future__ import annotations

from datetime import date

from app.config import Settings
from app.models.booking import Booking
from app.services.manage_link import build_manage_url
from app.services.sms.base import SmsMessage

TEMPLATE_BOOKING_CONFIRMED = "booking_confirmed"
TEMPLATE_VISIT_REMINDER = "visit_reminder"
TEMPLATE_CANCEL_RECEIPT = "cancel_receipt"

PREVIEW_TEMPLATES = {
    TEMPLATE_BOOKING_CONFIRMED: "【{sign}】{site}参观预约已确认：{date} {slot}，核验码 {code}，改期或取消 {link}",
    TEMPLATE_VISIT_REMINDER: "【{sign}】提醒：您预约的{site}参观在{date} {slot}，请携核验码准时到访。{link}",
    TEMPLATE_CANCEL_RECEIPT: "【{sign}】{site}参观预约已取消，原定{date} {slot}，预约号 {booking_code}。",
}

TEMPLATE_SETTING_NAMES = {
    TEMPLATE_BOOKING_CONFIRMED: "sms_template_booking_confirmed",
    TEMPLATE_VISIT_REMINDER: "sms_template_visit_reminder",
    TEMPLATE_CANCEL_RECEIPT: "sms_template_cancel_receipt",
}


def cn_date(value: date) -> str:
    return f"{value.year}年{value.month}月{value.day}日"


def resolve_template_id(settings: Settings, template: str) -> str:
    setting_name = TEMPLATE_SETTING_NAMES.get(template)
    if setting_name is None:
        raise ValueError(f"未知模板: {template}")
    settings.require("sms_sign_name", setting_name)
    return getattr(settings, setting_name)


def build_message(
    settings: Settings,
    booking: Booking,
    template: str,
    *,
    verify_code: str | None = None,
) -> SmsMessage:
    template_id = resolve_template_id(settings, template)
    if template == TEMPLATE_BOOKING_CONFIRMED:
        if not verify_code:
            raise ValueError("预约成功短信必须带核验码")
        params = {
            "site": booking.site_name,
            "date": cn_date(booking.visit_date),
            "slot": booking.slot_label,
            "code": verify_code,
            "link": build_manage_url(settings, booking),
        }
    elif template == TEMPLATE_VISIT_REMINDER:
        params = {
            "site": booking.site_name,
            "date": cn_date(booking.visit_date),
            "slot": booking.slot_label,
            "link": build_manage_url(settings, booking),
        }
    elif template == TEMPLATE_CANCEL_RECEIPT:
        params = {
            "site": booking.site_name,
            "date": cn_date(booking.visit_date),
            "slot": booking.slot_label,
            "booking_code": booking.booking_code,
        }
    else:
        raise ValueError(f"未知模板: {template}")

    return SmsMessage(
        phone=booking.contact_phone,
        sign_name=settings.sms_sign_name,
        template_id=template_id,
        params=params,
        preview=PREVIEW_TEMPLATES[template],
        biz_ref=booking.booking_code,
    )
