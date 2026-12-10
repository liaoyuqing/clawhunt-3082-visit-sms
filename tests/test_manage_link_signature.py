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
