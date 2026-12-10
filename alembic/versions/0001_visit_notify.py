"""创建预约、变更与短信发送记录三张表。

Revision ID: 0001_visit_notify
Revises:
Create Date: 2026-12-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_visit_notify"
down_revision = None
branch_labels = None
depends_on = None


def _schema() -> str | None:
    return op.get_context().config.get_main_option("app_schema") or None


def _audit_columns() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.String(length=64), server_default="system", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    schema = _schema()

    op.create_table(
        "bookings",
        *_audit_columns(),
        sa.Column("booking_code", sa.String(length=16), nullable=False),
        sa.Column("manage_code", sa.String(length=16), nullable=False),
        sa.Column("member_ref", sa.String(length=32), nullable=False),
        sa.Column("contact_phone", sa.String(length=20), nullable=False),
        sa.Column("site_name", sa.String(length=64), nullable=False),
        sa.Column("room_name", sa.String(length=64), nullable=False),
        sa.Column("visit_date", sa.Date(), nullable=False),
        sa.Column("slot_code", sa.String(length=8), nullable=False),
        sa.Column("slot_label", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="confirmed", nullable=False),
        sa.Column("verify_code_digest", sa.String(length=64), nullable=False),
        sa.Column("verify_code_ciphertext", sa.Text(), nullable=False),
        sa.Column("last_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_bookings"),
        sa.UniqueConstraint("booking_code", name="uq_bookings_booking_code"),
        sa.UniqueConstraint("manage_code", name="uq_bookings_manage_code"),
        sa.CheckConstraint("status IN ('confirmed','cancelled','completed')", name="ck_bookings_status_valid"),
        schema=schema,
    )
    op.create_index("ix_bookings_org_id", "bookings", ["org_id"], schema=schema)
    op.create_index("ix_bookings_site_id", "bookings", ["site_id"], schema=schema)
    op.create_index("ix_bookings_visit_date_status", "bookings", ["visit_date", "status"], schema=schema)

    op.create_table(
        "booking_changes",
        *_audit_columns(),
        sa.Column("booking_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("change_type", sa.String(length=16), nullable=False),
        sa.Column("from_visit_date", sa.Date(), nullable=True),
        sa.Column("to_visit_date", sa.Date(), nullable=True),
        sa.Column("from_slot_label", sa.String(length=32), nullable=True),
        sa.Column("to_slot_label", sa.String(length=32), nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_booking_changes"),
        sa.ForeignKeyConstraint(
            ["booking_id"],
            [f"{schema}.bookings.id" if schema else "bookings.id"],
            name="fk_booking_changes_booking_id_bookings",
            ondelete="CASCADE",
        ),
        schema=schema,
    )
    op.create_index("ix_booking_changes_org_id", "booking_changes", ["org_id"], schema=schema)
    op.create_index("ix_booking_changes_site_id", "booking_changes", ["site_id"], schema=schema)
    op.create_index("ix_booking_changes_booking_id", "booking_changes", ["booking_id"], schema=schema)

    op.create_table(
        "visit_notify_log",
        *_audit_columns(),
        sa.Column("booking_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("template", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("provider_msg_id", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("dedupe_key", sa.String(length=160), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_visit_notify_log"),
        sa.ForeignKeyConstraint(
            ["booking_id"],
            [f"{schema}.bookings.id" if schema else "bookings.id"],
            name="fk_visit_notify_log_booking_id_bookings",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("status IN ('pending','sent','failed')", name="ck_visit_notify_log_status_valid"),
        schema=schema,
    )
    op.create_index("ix_visit_notify_log_org_id", "visit_notify_log", ["org_id"], schema=schema)
    op.create_index("ix_visit_notify_log_site_id", "visit_notify_log", ["site_id"], schema=schema)
    op.create_index("ix_visit_notify_log_booking_id", "visit_notify_log", ["booking_id"], schema=schema)
    op.create_index(
        "uq_visit_notify_log_dedupe_sent",
        "visit_notify_log",
        ["dedupe_key"],
        unique=True,
        schema=schema,
        postgresql_where=sa.text("dedupe_key IS NOT NULL AND status = 'sent'"),
    )


def downgrade() -> None:
    schema = _schema()
    op.drop_table("visit_notify_log", schema=schema)
    op.drop_table("booking_changes", schema=schema)
    op.drop_table("bookings", schema=schema)
