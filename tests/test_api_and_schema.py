"""表结构、接口边界与失败路径。"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import inspect, select

from app.models.booking_change import BookingChange
from app.services.booking_service import MAX_BOOKING_HORIZON_DAYS

from .conftest import today

AUDIT_COLUMNS = {"id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at"}
NOTIFY_LOG_COLUMNS = {
    "booking_id",
    "template",
    "status",
    "provider_msg_id",
    "error_message",
    "attempt",
}


def test_tables_live_in_dedicated_schema_with_audit_columns(engine, settings):
    inspector = inspect(engine)
    schema = settings.db_schema
    tables = set(inspector.get_table_names(schema=schema))
    assert {"bookings", "booking_changes", "visit_notify_log"} <= tables
    for table in ("bookings", "booking_changes", "visit_notify_log"):
        columns = {column["name"] for column in inspector.get_columns(table, schema=schema)}
        assert AUDIT_COLUMNS <= columns, f"{table} 缺统一审计列"


def test_visit_notify_log_has_required_columns(engine, settings):
    inspector = inspect(engine)
    columns = {
        column["name"]
        for column in inspector.get_columns("visit_notify_log", schema=settings.db_schema)
    }
    assert NOTIFY_LOG_COLUMNS <= columns
    indexes = {index["name"] for index in inspector.get_indexes("visit_notify_log", schema=settings.db_schema)}
    assert "uq_visit_notify_log_dedupe_sent" in indexes


def test_public_schema_is_left_untouched(engine):
    inspector = inspect(engine)
    public_tables = set(inspector.get_table_names(schema="public"))
    assert {"bookings", "booking_changes", "visit_notify_log"} & public_tables == set()


def test_unknown_slot_is_rejected(client, make_payload):
    response = client.post("/api/v1/bookings", json=make_payload(slot_code="Z"))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_slot"


def test_past_visit_date_is_rejected(client, make_payload):
    response = client.post(
        "/api/v1/bookings", json=make_payload(visit_date=(today() - timedelta(days=1)).isoformat())
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "visit_date_in_past"


def test_too_far_visit_date_is_rejected(client, make_payload):
    far = today() + timedelta(days=MAX_BOOKING_HORIZON_DAYS + 1)
    response = client.post("/api/v1/bookings", json=make_payload(visit_date=far.isoformat()))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "visit_date_too_far"


def test_cancel_twice_returns_conflict(create_booking, client):
    booking = create_booking()
    first = client.post(f"/api/v1/bookings/{booking['booking_code']}/cancel", json={})
    second = client.post(f"/api/v1/bookings/{booking['booking_code']}/cancel", json={})
    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "already_cancelled"


def test_reschedule_after_cancel_returns_conflict(create_booking, client):
    booking = create_booking()
    client.post(f"/api/v1/bookings/{booking['booking_code']}/cancel", json={})
    response = client.post(
        f"/api/v1/bookings/{booking['booking_code']}/reschedule",
        json={"visit_date": (today() + timedelta(days=4)).isoformat(), "slot_code": "C"},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "booking_not_active"


def test_reschedule_to_same_slot_returns_conflict(create_booking, client):
    booking = create_booking(slot_code="B")
    response = client.post(
        f"/api/v1/bookings/{booking['booking_code']}/reschedule",
        json={"visit_date": (today() + timedelta(days=3)).isoformat(), "slot_code": "B"},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "booking_unchanged"


def test_unknown_booking_returns_404(client):
    response = client.get("/api/v1/bookings/BK00000000/result")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "booking_not_found"


def test_manage_page_lists_actions_and_hides_verify_code(create_booking, client):
    booking = create_booking()
    code = booking["manage_url"].rsplit("/m/", 1)[1]
    response = client.get(f"/m/{code}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["booking_code"] == booking["booking_code"]
    assert payload["actions"] == ["reschedule", "cancel"]
    assert "verify_code" not in payload
    assert booking["verify_code"] not in response.text

    client.post(f"/api/v1/bookings/{booking['booking_code']}/cancel", json={})
    after = client.get(f"/m/{code}").json()
    assert after["actions"] == []
    assert after["status"] == "cancelled"


def test_manage_page_unknown_code_returns_404(client):
    response = client.get("/m/deadbeef")
    assert response.status_code == 404


def test_change_trail_records_confirm_reschedule_cancel(create_booking, client, session_factory):
    booking = create_booking()
    client.post(
        f"/api/v1/bookings/{booking['booking_code']}/reschedule",
        json={"visit_date": (today() + timedelta(days=7)).isoformat(), "slot_code": "C", "reason": "改期"},
    )
    client.post(f"/api/v1/bookings/{booking['booking_code']}/cancel", json={"reason": "取消"})

    with session_factory() as session:
        rows = session.execute(select(BookingChange).order_by(BookingChange.occurred_at)).scalars().all()
    types = [row.change_type for row in rows]
    assert types == ["confirmed", "rescheduled", "cancelled"]
    assert rows[1].from_slot_label == "09:30-11:00"
    assert rows[1].to_slot_label == "19:00-20:30"
    assert rows[1].reason == "改期"


def test_admin_reminder_endpoint_requires_token(client, create_booking):
    denied = client.post("/api/v1/admin/reminders/run", json={"dry_run": True})
    assert denied.status_code == 401

    wrong = client.post(
        "/api/v1/admin/reminders/run", json={"dry_run": True}, headers={"X-Admin-Token": "wrong-token"}
    )
    assert wrong.status_code == 401

    create_booking(visit_date=(today() + timedelta(days=1)).isoformat())
    ok = client.post(
        "/api/v1/admin/reminders/run",
        json={"dry_run": True},
        headers={"X-Admin-Token": "test-admin-token"},
    )
    assert ok.status_code == 200
    assert ok.json()["scanned"] == 1
    assert ok.json()["target_date"] == (today() + timedelta(days=1)).isoformat()


def test_healthz_reports_provider(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["provider"] == "mock"


def test_booking_codes_are_unique_and_readable(create_booking):
    first = create_booking(member_ref="M-21")
    second = create_booking(member_ref="M-22")
    assert first["booking_code"] != second["booking_code"]
    assert first["booking_code"].startswith("BK")
    assert first["manage_url"] != second["manage_url"]
    assert date.fromisoformat(first["visit_date"]) > today()
