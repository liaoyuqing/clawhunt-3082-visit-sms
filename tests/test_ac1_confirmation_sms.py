"""AC1：预约成功后 mock 收到 1 条包含核验码的短信请求。"""
from __future__ import annotations

from sqlalchemy import select

from app.models.booking import Booking
from app.models.notify_log import VisitNotifyLog
from app.services.sms.templates import TEMPLATE_BOOKING_CONFIRMED


def test_confirmation_sends_exactly_one_sms_with_verify_code(create_booking, provider, settings):
    body = create_booking()

    assert len(provider.outbox) == 1, "预约成功应只发 1 条短信"
    record = provider.outbox[0]
    assert record.template_id == settings.sms_template_booking_confirmed
    assert record.sign_name == settings.sms_sign_name
    assert record.phone == "13800000001"

    code = record.params["code"]
    assert len(code) == 6 and code.isdigit(), "核验码必须是 6 位数字"
    assert code in record.text, "短信正文里必须出现核验码"
    assert "2026年" in record.params["date"] or record.params["date"].endswith("日")
    assert record.params["slot"] == "09:30-11:00"
    assert record.params["link"].startswith(settings.public_base_url.rstrip("/") + "/m/")
    assert body["verify_code"] == code, "结果页返回的核验码与短信一致"
    assert body["notify"]["sent"] is True
    assert body["notify"]["attempts"] == 1
    assert body["notify"]["provider_msg_id"].startswith("mock-")


def test_manage_link_is_short_and_carries_no_booking_uuid(create_booking, provider):
    body = create_booking()
    link = provider.outbox[0].params["link"]
    tail, _, query = link.rsplit("/m/", 1)[1].partition("?")
    assert len(tail) == 8, "短链只带 8 位编码"
    assert "e=" in query and "s=" in query, "短链带过期时间与签名"
    assert body["booking_code"] not in link
    assert body["booking_code"] != tail


def test_verify_code_is_hashed_and_encrypted_at_rest(create_booking, session_factory):
    body = create_booking()
    code = body["verify_code"]
    with session_factory() as session:
        booking = session.execute(
            select(Booking).where(Booking.booking_code == body["booking_code"])
        ).scalar_one()
        assert code not in booking.verify_code_digest
        assert code not in booking.verify_code_ciphertext
        assert len(booking.verify_code_digest) == 64
        assert booking.last_notified_at is not None


def test_result_page_returns_same_verify_code(create_booking, client):
    body = create_booking()
    response = client.get(f"/api/v1/bookings/{body['booking_code']}/result")
    assert response.status_code == 200
    payload = response.json()
    assert payload["verify_code"] == body["verify_code"]
    assert payload["contact_phone_masked"] == "138****0001"
    assert payload["notify"] is None


def test_sent_attempt_is_recorded_in_visit_notify_log(create_booking, session_factory):
    body = create_booking()
    with session_factory() as session:
        rows = session.execute(select(VisitNotifyLog)).scalars().all()
    assert len(rows) == 1
    log = rows[0]
    assert log.template == TEMPLATE_BOOKING_CONFIRMED
    assert log.status == "sent"
    assert log.attempt == 1
    assert log.provider_msg_id.startswith("mock-")
    assert log.error_message is None
    assert log.booking_id is not None
    assert log.created_at is not None


def test_list_endpoint_never_exposes_verify_code(create_booking, client):
    body = create_booking()
    response = client.get("/api/v1/bookings")
    assert response.status_code == 200
    items = response.json()
    assert items and items[0]["booking_code"] == body["booking_code"]
    assert "verify_code" not in items[0]
    assert body["verify_code"] not in response.text
