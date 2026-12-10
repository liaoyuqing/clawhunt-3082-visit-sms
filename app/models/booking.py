"""预约主表。"""
from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, Date, DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditMixin, Base


class BookingStatus(StrEnum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class Booking(AuditMixin, Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("status IN ('confirmed','cancelled','completed')", name="status_valid"),
        Index("ix_bookings_visit_date_status", "visit_date", "status"),
    )

    booking_code: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    manage_code: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    member_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    contact_phone: Mapped[str] = mapped_column(String(20), nullable=False)
    site_name: Mapped[str] = mapped_column(String(64), nullable=False)
    room_name: Mapped[str] = mapped_column(String(64), nullable=False)
    visit_date: Mapped[date] = mapped_column(Date, nullable=False)
    slot_code: Mapped[str] = mapped_column(String(8), nullable=False)
    slot_label: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=BookingStatus.CONFIRMED.value, server_default="confirmed"
    )
    # 核验码明文不落库：只存 HMAC 摘要（前台核验用）与密文（结果页回显用）
    verify_code_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    verify_code_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:  # 不打印手机号与核验码
        return f"<Booking {self.booking_code} {self.visit_date} {self.status}>"
