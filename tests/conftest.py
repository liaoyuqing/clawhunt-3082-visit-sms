"""测试夹具：真实 PostgreSQL 16（独立库 + 独立 schema），每个用例前清空三张业务表。

数据库连接串只从环境变量 TEST_DATABASE_URL（或本地 .env.test，已被 .gitignore 忽略）读取，
仓库里不保存任何连接串与口令；测试用的核验码摘要密钥与短链签名密钥由固定串在运行时派生。
"""
from __future__ import annotations

import base64
import hashlib
import os
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_env_file(ROOT / ".env.test")

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
if not TEST_DATABASE_URL:
    pytest.exit(
        "TEST_DATABASE_URL 未设置：请指向一个 PostgreSQL 16 独立库（迁移会建表，勿指向共享 public schema）",
        returncode=2,
    )

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("DB_SCHEMA", "visit_test")
os.environ.setdefault("PUBLIC_BASE_URL", "https://member-space.example.com")
os.environ.setdefault("SMS_PROVIDER", "mock")
os.environ.setdefault("SMS_SIGN_NAME", "会员空间平台")
os.environ.setdefault("SMS_TEMPLATE_BOOKING_CONFIRMED", "SMS_000000001")
os.environ.setdefault("SMS_TEMPLATE_VISIT_REMINDER", "SMS_000000002")
os.environ.setdefault("SMS_TEMPLATE_CANCEL_RECEIPT", "SMS_000000003")
os.environ.setdefault("ADMIN_TOKEN", "test-admin-token")
os.environ.setdefault("SMS_RETRY_BASE_SECONDS", "1")
os.environ.setdefault("SMS_RETRY_CAP_SECONDS", "8")
os.environ.setdefault("SMS_MAX_RETRIES", "3")
os.environ.setdefault("SMS_MAX_ATTEMPTS", "4")
os.environ.setdefault(
    "VERIFY_CODE_KEY",
    base64.urlsafe_b64encode(hashlib.sha256(b"visit-notify-tests-only").digest()).decode("ascii"),
)
os.environ.setdefault(
    "MANAGE_LINK_KEY",
    base64.urlsafe_b64encode(hashlib.sha256(b"visit-notify-manage-link-tests").digest()).decode("ascii"),
)

ORG_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
SITE_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")
TZ = ZoneInfo("Asia/Shanghai")


def today() -> date:
    return datetime.now(TZ).date()


@pytest.fixture(scope="session")
def settings():
    from app.config import Settings

    return Settings()


@pytest.fixture(scope="session", autouse=True)
def migrated_schema(settings):
    """用真实 Alembic 迁移建表，顺带验证 upgrade head 可执行。"""
    from alembic import command
    from alembic.config import Config

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "head")
    return True


@pytest.fixture(scope="session")
def engine(settings):
    from app.db import build_engine

    engine = build_engine(settings.database_url)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def session_factory(engine):
    from app.db import build_session_factory

    return build_session_factory(engine)


@pytest.fixture(autouse=True)
def clean_tables(engine, settings, migrated_schema):
    from sqlalchemy import text

    schema = settings.db_schema
    with engine.begin() as connection:
        connection.execute(
            text(
                f'TRUNCATE TABLE "{schema}".visit_notify_log, "{schema}".booking_changes, "{schema}".bookings'
            )
        )
    yield


@pytest.fixture()
def provider():
    from app.services.sms.mock import MockSmsProvider

    return MockSmsProvider()


@pytest.fixture()
def delays():
    """收集退避等待时长，测试里不真的 sleep。"""
    return []


@pytest.fixture()
def app(settings, provider, delays):
    from app.main import create_app

    return create_app(settings, provider=provider, sleep=delays.append)


@pytest.fixture()
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def notifier(app):
    return app.state.notifier


@pytest.fixture()
def make_payload():
    def _payload(**overrides):
        payload = {
            "org_id": str(ORG_ID),
            "site_id": str(SITE_ID),
            "member_ref": "M-9001",
            "contact_phone": "13800000001",
            "site_name": "会员空间平台·滨江中心",
            "room_name": "云栖厅",
            "visit_date": (today() + timedelta(days=3)).isoformat(),
            "slot_code": "A",
        }
        payload.update(overrides)
        return payload

    return _payload


@pytest.fixture()
def create_booking(client, make_payload):
    def _create(**overrides):
        response = client.post("/api/v1/bookings", json=make_payload(**overrides))
        assert response.status_code == 201, response.text
        return response.json()

    return _create
