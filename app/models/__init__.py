"""ORM 模型聚合导入，供 Alembic 与测试使用。"""
from app.models.base import AuditMixin, Base, SCHEMA, table_ref
from app.models.booking import Booking, BookingStatus
from app.models.booking_change import BookingChange, BookingChangeType
from app.models.notify_log import NotifyStatus, VisitNotifyLog

__all__ = [
    "AuditMixin",
    "Base",
    "SCHEMA",
    "table_ref",
    "Booking",
    "BookingStatus",
    "BookingChange",
    "BookingChangeType",
    "VisitNotifyLog",
    "NotifyStatus",
]
