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
