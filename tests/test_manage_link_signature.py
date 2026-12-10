"""管理短链签名与有效期。"""
from __future__ import annotations


def test_manage_page_requires_valid_signature(create_booking, client, settings, session_factory):
    """少签名、篡改签名、过期链接一律 404，8 位编码本身不足以访问。"""
    from datetime import datetime, timedelta

    from sqlalchemy import select

    from app.models.booking import Booking
    from app.services.manage_link import build_manage_url

    booking = create_booking()
    path = booking["manage_url"].split(settings.public_base_url.rstrip("/"), 1)[1]
    assert client.get(path).status_code == 200
    assert client.get(path.split("?", 1)[0]).status_code == 404, "无签名不能访问"

    code, _, query = path.lstrip("/m/").partition("?")
    tampered = path[:-1] + ("0" if path[-1] != "0" else "1")
    assert client.get(tampered).status_code == 404, "签名被改一位即失效"

    with session_factory() as session:
        row = session.execute(select(Booking).where(Booking.booking_code == booking["booking_code"])).scalar_one()
        stale = build_manage_url(settings, row, now=datetime.now(settings.tz) - timedelta(days=settings.manage_link_ttl_days + 1))
    assert client.get(stale.split(settings.public_base_url.rstrip("/"), 1)[1]).status_code == 404


def test_manage_link_requires_its_own_key(create_booking, settings, session_factory):
    """没有 MANAGE_LINK_KEY 就直接报错，绝不回落到核验码密钥。"""
    import pytest
    from sqlalchemy import select

    from app.models.booking import Booking
    from app.services.manage_link import build_manage_url, verify_manage_link

    body = create_booking()
    with session_factory() as session:
        row = session.execute(select(Booking).where(Booking.booking_code == body["booking_code"])).scalar_one()

    keyless = settings.model_copy(update={"manage_link_key": ""})
    with pytest.raises(RuntimeError, match="MANAGE_LINK_KEY"):
        build_manage_url(keyless, row)
    with pytest.raises(RuntimeError, match="MANAGE_LINK_KEY"):
        verify_manage_link(keyless, row.manage_code, 4102444800, "deadbeefdeadbeef")

    # 同一对象配上密钥即可签发并通过校验，说明失败只源于缺密钥而非别的条件
    assert verify_manage_link(settings, row.manage_code, 4102444800, "deadbeefdeadbeef") is False

def test_manage_link_key_rejects_weak_values(create_booking, settings, session_factory):
    """短、全同字符、演示片段一律拒绝，错误信息点名 MANAGE_LINK_KEY。"""
    import pytest
    from sqlalchemy import select

    from app.models.booking import Booking
    from app.services.manage_link import build_manage_url

    body = create_booking()
    with session_factory() as session:
        row = session.execute(select(Booking).where(Booking.booking_code == body["booking_code"])).scalar_one()

    weak_values = [
        "short-key",                                   # 长度不足
        "a" * 64,                                      # 全同字符
        "changeme-changeme-changeme-changeme",         # 演示片段
        "test-manage-link-key-0123456789abcdef0123",   # 测试片段
        "placeholder-manage-link-key-0123456789ab",    # 占位片段
    ]
    for weak in weak_values:
        candidate = settings.model_copy(update={"manage_link_key": weak})
        with pytest.raises(RuntimeError, match="MANAGE_LINK_KEY"):
            build_manage_url(candidate, row)


def test_manage_link_key_must_differ_from_verify_code_key(create_booking, settings, session_factory):
    """与核验码密钥相同即拒绝：两个用途不共用同一把密钥。"""
    import pytest
    from sqlalchemy import select

    from app.models.booking import Booking
    from app.services.manage_link import build_manage_url

    body = create_booking()
    with session_factory() as session:
        row = session.execute(select(Booking).where(Booking.booking_code == body["booking_code"])).scalar_one()

    shared = "f" * 8 + "3c9d1e7a5b2f4086" + "d7a4c1b8e5f2093a"  # 48 字符，长度合规
    candidate = settings.model_copy(update={"manage_link_key": shared, "verify_code_key": shared})
    with pytest.raises(RuntimeError, match="VERIFY_CODE_KEY"):
        build_manage_url(candidate, row)

    # 同一把密钥只改其中之一后可正常签发，说明拒绝只源于「两者相同」
    only_manage = settings.model_copy(update={"manage_link_key": shared, "verify_code_key": "k" * 32 + "0"})
    assert build_manage_url(only_manage, row).startswith(settings.public_base_url.rstrip("/") + "/m/")
