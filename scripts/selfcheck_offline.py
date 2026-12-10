"""离线自检：不连数据库、不联网，只校验纯函数与配置口径。

覆盖模板渲染、退避序列、手机号脱敏、短链签名与过期、缺失密钥的报错行为、
以及重试次数上限；逐项打印 PASS，任一失败即退出码 1。用于在没有 PostgreSQL 的
环境里快速确认「发什么、退避多久、缺配置会不会静默降级」。
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 只给进程内存里的假配置：不读 .env，也不碰数据库与网络
os.environ.update(
    {
        "DATABASE_URL": "postgresql+psycopg://selfcheck@db.invalid/visit",
        "PUBLIC_BASE_URL": "https://member-space.example.com",
        "VERIFY_CODE_KEY": "selfcheck-verify-code-key-0123456789abcdef",
        "MANAGE_LINK_KEY": "selfcheck-manage-link-key-0123456789abcdef",
        "SMS_SIGN_NAME": "会员空间平台",
        "SMS_TEMPLATE_BOOKING_CONFIRMED": "SMS_000000001",
        "SMS_TEMPLATE_VISIT_REMINDER": "SMS_000000002",
        "SMS_TEMPLATE_CANCEL_RECEIPT": "SMS_000000003",
        "SMS_RETRY_BASE_SECONDS": "1",
        "SMS_RETRY_CAP_SECONDS": "8",
        "SMS_MAX_RETRIES": "3",
        "SMS_MAX_ATTEMPTS": "4",
    }
)

from app.config import Settings  # noqa: E402
from app.services.manage_link import build_manage_url, mask_phone, verify_manage_link  # noqa: E402
from app.services.sms.mock import render_preview  # noqa: E402
from app.services.sms.notifier import backoff_delay  # noqa: E402
from app.services.sms.templates import (  # noqa: E402
    PREVIEW_TEMPLATES,
    TEMPLATE_BOOKING_CONFIRMED,
    TEMPLATE_CANCEL_RECEIPT,
    TEMPLATE_VISIT_REMINDER,
    build_message,
)

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"PASS {name}")
    else:
        FAILURES.append(name)
        print(f"FAIL {name} {detail}".rstrip())


def booking() -> SimpleNamespace:
    return SimpleNamespace(
        booking_code="BK1234ABCD",
        manage_code="9f3a1c7e",
        member_ref="SELF-CHECK",
        contact_phone="13800000001",
        site_name="会员空间平台·滨江中心",
        room_name="云栖厅",
        visit_date=date(2027, 1, 8),
        slot_label="09:30-11:00",
    )


def text_of(settings: Settings, template: str, verify_code: str | None = None) -> str:
    message = build_message(settings, booking(), template, verify_code=verify_code)
    return render_preview(message.preview, message.params, message.sign_name)


def main() -> int:
    settings = Settings()
    row = booking()

    confirmed = text_of(settings, TEMPLATE_BOOKING_CONFIRMED, "482915")
    check("确认短信含日期", "2027年1月8日" in confirmed, confirmed)
    check("确认短信含时段", "09:30-11:00" in confirmed, confirmed)
    check("确认短信含核验码", "482915" in confirmed, confirmed)
    check("确认短信含管理短链", "/m/9f3a1c7e?e=" in confirmed, confirmed)

    reminder = text_of(settings, TEMPLATE_VISIT_REMINDER)
    check("提醒短信含日期与时段", "2027年1月8日" in reminder and "09:30-11:00" in reminder, reminder)
    check("提醒短信带短链且不含核验码", "/m/9f3a1c7e?e=" in reminder and "482915" not in reminder, reminder)

    receipt = text_of(settings, TEMPLATE_CANCEL_RECEIPT)
    check("取消回执含预约号", "BK1234ABCD" in receipt, receipt)
    check("取消回执含原日期时段", "2027年1月8日" in receipt and "09:30-11:00" in receipt, receipt)
    check("取消回执不含核验码", "482915" not in receipt, receipt)

    check("退避序列为 1/2/4 秒", [backoff_delay(settings, n) for n in (1, 2, 3)] == [1.0, 2.0, 4.0])
    capped = settings.model_copy(update={"sms_retry_cap_seconds": 3.0})
    check("退避被上限截断", [backoff_delay(capped, n) for n in (1, 2, 3)] == [1.0, 2.0, 3.0])

    check("默认最多 4 次发送", settings.max_attempts == 4, str(settings.max_attempts))
    check("重试配大也不超上限", settings.model_copy(update={"sms_max_retries": 99}).max_attempts == 4)
    check("硬上限可收紧到 2 次", settings.model_copy(update={"sms_max_attempts": 2}).max_attempts == 2)

    check("手机号脱敏", mask_phone("13800000001") == "138****0001")
    check("短手机号兜底", mask_phone("123") == "***")

    url = build_manage_url(settings, row)
    query = parse_qs(urlparse(url).query)
    expire_at, signature = int(query["e"][0]), query["s"][0]
    check("短链不含预约 UUID/手机号/核验码", "BK1234ABCD" not in url and "13800000001" not in url)
    check("短链签名可校验", verify_manage_link(settings, row.manage_code, expire_at, signature))
    check("签名被篡改即失败", not verify_manage_link(settings, row.manage_code, expire_at, "0" * 16))
    check("编码被换即失败", not verify_manage_link(settings, "00000000", expire_at, signature))
    check("缺签名参数即失败", not verify_manage_link(settings, row.manage_code, expire_at, None))
    check("缺过期参数即失败", not verify_manage_link(settings, row.manage_code, None, signature))
    expired_now = datetime.now(settings.tz) + timedelta(days=settings.manage_link_ttl_days + 1)
    check("过期后即失败", not verify_manage_link(settings, row.manage_code, expire_at, signature, now=expired_now))

    keyless = settings.model_copy(update={"manage_link_key": ""})
    try:
        build_manage_url(keyless, row)
    except RuntimeError as exc:
        check("缺 MANAGE_LINK_KEY 时签发报错", "MANAGE_LINK_KEY" in str(exc), str(exc))
    else:
        check("缺 MANAGE_LINK_KEY 时签发报错", False, "没有报错，疑似回落到别的密钥")
    try:
        verify_manage_link(keyless, row.manage_code, expire_at, signature)
    except RuntimeError as exc:
        check("缺 MANAGE_LINK_KEY 时校验报错", "MANAGE_LINK_KEY" in str(exc), str(exc))
    else:
        check("缺 MANAGE_LINK_KEY 时校验报错", False, "没有报错，疑似回落到别的密钥")

    weak = settings.model_copy(update={"manage_link_key": "changeme" * 5})
    try:
        build_manage_url(weak, row)
    except RuntimeError as exc:
        check("弱 MANAGE_LINK_KEY 被拒绝", "MANAGE_LINK_KEY" in str(exc), str(exc))
    else:
        check("弱 MANAGE_LINK_KEY 被拒绝", False, "占位片段密钥也被接受")

    same = settings.model_copy(update={"manage_link_key": settings.verify_code_key})
    try:
        build_manage_url(same, row)
    except RuntimeError as exc:
        check("与核验码密钥相同被拒绝", "VERIFY_CODE_KEY" in str(exc), str(exc))
    else:
        check("与核验码密钥相同被拒绝", False, "两处复用同一把密钥也被接受")

    no_template = settings.model_copy(update={"sms_template_visit_reminder": ""})
    try:
        build_message(no_template, row, TEMPLATE_VISIT_REMINDER)
    except RuntimeError as exc:
        check("缺模板 ID 时渲染报错", "SMS_TEMPLATE_VISIT_REMINDER" in str(exc), str(exc))
    else:
        check("缺模板 ID 时渲染报错", False, "没有报错")

    try:
        build_message(settings, row, TEMPLATE_BOOKING_CONFIRMED)
    except ValueError:
        check("确认短信缺核验码时报错", True)
    else:
        check("确认短信缺核验码时报错", False, "无核验码也渲染成功")

    check("三个模板预览串齐全", set(PREVIEW_TEMPLATES) == {TEMPLATE_BOOKING_CONFIRMED, TEMPLATE_VISIT_REMINDER, TEMPLATE_CANCEL_RECEIPT})

    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项: {FAILURES}")
        return 1
    print("OFFLINE SELF-CHECK OK（未连接数据库与网络）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
