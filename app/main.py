"""ASGI 入口。

启动：uvicorn app.main:app --host <回环地址> --port <端口>
所有配置来自环境变量；缺 DATABASE_URL 时进程直接启动失败，不带着空配置运行。
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import manage_router, router
from app.config import Settings, get_settings
from app.db import build_engine, build_session_factory
from app.services.booking_service import BookingError
from app.services.reminder import run_due_reminders
from app.services.sms.base import SmsProvider
from app.services.sms.factory import build_provider
from app.services.sms.notifier import SmsNotifier
from app.scheduler import start_scheduler


def create_app(
    settings: Settings | None = None,
    *,
    provider: SmsProvider | None = None,
    sleep: Callable[[float], None] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    engine = build_engine(settings.database_url, settings.db_echo)
    session_factory = build_session_factory(engine)
    sms_provider = provider or build_provider(settings)
    notifier = SmsNotifier(session_factory, sms_provider, settings, sleep=sleep)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        scheduler = None
        if settings.enable_scheduler:
            scheduler = start_scheduler(
                settings,
                lambda: run_due_reminders(settings, session_factory, notifier),
            )
            application.state.scheduler = scheduler
        yield
        if scheduler is not None:
            scheduler.shutdown(wait=False)

    application = FastAPI(
        title="参观预约短信通知",
        version="1.0.0",
        description="预约确认、到访前提醒与取消回执的短信发送服务",
        lifespan=lifespan,
    )
    application.state.settings = settings
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.provider = sms_provider
    application.state.notifier = notifier

    @application.exception_handler(BookingError)
    async def booking_error_handler(request: Request, exc: BookingError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @application.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok", "provider": sms_provider.name, "app": settings.app_name}

    application.include_router(router, prefix="/api/v1")
    # 短信里的管理短链形如 PUBLIC_BASE_URL/m/<编码>，是给会员点的公开页
    application.include_router(manage_router, prefix="/m", tags=["manage"])
    application.include_router(manage_router, prefix="/api/v1/manage", tags=["manage"])
    return application


app = create_app()
