"""FastAPI 依赖：配置、会话、发送器与运维口令。"""
from __future__ import annotations

import secrets
from collections.abc import Iterator

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.services.sms.notifier import SmsNotifier


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_session_factory(request: Request) -> sessionmaker[Session]:
    return request.app.state.session_factory


def get_db(factory: sessionmaker[Session] = Depends(get_session_factory)) -> Iterator[Session]:
    session = factory()
    try:
        yield session
    finally:
        session.close()


def get_notifier(request: Request) -> SmsNotifier:
    return request.app.state.notifier


def require_admin(
    request: Request,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    expected = request.app.state.settings.admin_token
    if not expected:
        raise HTTPException(status_code=503, detail={"code": "admin_disabled", "message": "未配置运维口令"})
    if not x_admin_token or not secrets.compare_digest(x_admin_token, expected):
        raise HTTPException(status_code=401, detail={"code": "admin_unauthorized", "message": "运维口令无效"})
