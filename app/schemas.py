"""HTTP 请求/响应模型。响应里只有结果页带核验码，其余接口一律不带。"""
from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, Field

PHONE_PATTERN = "^1[3-9][0-9]{9}$"


class BookingCreateRequest(BaseModel):
    org_id: uuid.UUID
    site_id: uuid.UUID
    member_ref: str = Field(min_length=2, max_length=32)
    contact_phone: str = Field(pattern=PHONE_PATTERN)
    site_name: str = Field(min_length=1, max_length=64)
    room_name: str = Field(min_length=1, max_length=64)
    visit_date: date
    slot_code: str = Field(min_length=1, max_length=8)


class RescheduleRequest(BaseModel):
    visit_date: date
    slot_code: str = Field(min_length=1, max_length=8)
    reason: str | None = Field(default=None, max_length=200)


class CancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


class NotifySummary(BaseModel):
    template: str
    sent: bool
    attempts: int
    provider_msg_id: str | None = None
    errors: list[str] = Field(default_factory=list)


class BookingResultResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    booking_code: str
    status: str
    site_name: str
    room_name: str
    visit_date: date
    slot_code: str
    slot_label: str
    member_ref: str
    contact_phone_masked: str
    manage_url: str
    verify_code: str | None = None
    notify: NotifySummary | None = None


class BookingListItem(BaseModel):
    booking_code: str
    status: str
    site_name: str
    room_name: str
    visit_date: date
    slot_label: str
    member_ref: str
    contact_phone_masked: str


class ReminderRunRequest(BaseModel):
    target_date: date | None = None
    dry_run: bool = False
