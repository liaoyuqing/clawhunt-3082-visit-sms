"""预约变更流水：确认、改期、取消。提醒任务据此判断旧时段是否已失效。"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import Date, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditMixin, Base, table_ref


class BookingChangeType(StrEnum):
    CONFIRMED = "confirmed"
    RESCHEDULED = "rescheduled"
    CANCELLED = "cancelled"


class BookingChange(AuditMixin, Base):
    __tablename__ = "booking_changes"

    booking_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(table_ref("bookings.id"), ondelete="CASCADE"), nullable=False, index=True
    )
    change_type: Mapped[str] = mapped_column(String(16), nullable=False)
    from_visit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    to_visit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    from_slot_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_slot_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
