"""短信发送记录（visit_notify_log）：一次尝试一行，只追加。"""
from __future__ import annotations

import uuid
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditMixin, Base, table_ref


class NotifyStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class VisitNotifyLog(AuditMixin, Base):
    __tablename__ = "visit_notify_log"
    __table_args__ = (
        CheckConstraint("status IN ('pending','sent','failed')", name="status_valid"),
        # 同一预约同一模板同一时段只允许一条成功记录，重复跑批不会二次发送
        Index(
            "uq_visit_notify_log_dedupe_sent",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL AND status = 'sent'"),
        ),
    )

    booking_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(table_ref("bookings.id"), ondelete="CASCADE"), nullable=False, index=True
    )
    template: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_msg_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    dedupe_key: Mapped[str | None] = mapped_column(String(160), nullable=True)

    def __repr__(self) -> str:
        return f"<VisitNotifyLog {self.template} {self.status} attempt={self.attempt}>"
