"""AC4：代码库里搜不到硬编码的短信账号、密钥或签名值。

扫描范围是整个仓库（不含 .git / 虚拟环境 / .env 本地文件），命中的判定是
「凭证前缀 + 连续字母数字」或私钥块、Bearer 令牌，避免把文档里的变量名误判成密钥。
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.config import Settings
from app.services.sms.aliyun import AliyunSmsProvider
from app.services.sms.factory import build_provider

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache"}
SKIP_FILES = {".env", ".env.test"}
SKIP_SUFFIXES = {".pyc", ".png", ".jpg", ".sqlite", ".db"}

KEY_PREFIXES = ("LT" + "AI", "AKID")
# 字面量拆开拼接，避免扫描器把测试文件自己判成违规样本
FORBIDDEN_LITERALS = ("BEGIN RSA " + "PRIVATE KEY", "BEGIN " + "PRIVATE KEY", "Authorization: " + "Bearer")


def iter_repo_text_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name in SKIP_FILES or path.suffix in SKIP_SUFFIXES:
            continue
        yield path


def has_key_like_token(text: str, prefix: str, min_tail: int = 16) -> bool:
    """凭证前缀后紧跟至少 16 位字母数字，才算一个像样的 access key。"""
    start = text.find(prefix)
    while start != -1:
        tail = text[start + len(prefix) : start + len(prefix) + min_tail]
        if len(tail) == min_tail and tail.isalnum():
            return True
        start = text.find(prefix, start + 1)
    return False


def test_repository_contains_no_hardcoded_access_key():
    offenders: list[str] = []
    for path in iter_repo_text_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for prefix in KEY_PREFIXES:
            if has_key_like_token(text, prefix):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], f"发现疑似硬编码 access key: {offenders}"


def test_repository_contains_no_private_key_or_bearer_literal():
    offenders: list[str] = []
    for path in iter_repo_text_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for literal in FORBIDDEN_LITERALS:
            if literal in text:
                offenders.append(f"{path.relative_to(ROOT)} -> {literal}")
    assert offenders == []


def test_env_example_ships_with_empty_secret_values():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    secret_keys = (
        "DATABASE_URL=",
        "PUBLIC_BASE_URL=",
        "VERIFY_CODE_KEY=",
        "ADMIN_TOKEN=",
        "SMS_SIGN_NAME=",
        "SMS_TEMPLATE_BOOKING_CONFIRMED=",
        "SMS_TEMPLATE_VISIT_REMINDER=",
        "SMS_TEMPLATE_CANCEL_RECEIPT=",
        "ALIYUN_SMS_ACCESS_KEY_ID=",
        "ALIYUN_SMS_ACCESS_KEY_SECRET=",
    )
    for line in lines:
        for key in secret_keys:
            if line.startswith(key):
                assert line.strip() == key, f"{key} 在示例里必须留空"


def test_local_env_files_are_gitignored():
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignored
    assert ".env.test" in ignored


def test_provider_credentials_come_from_environment(monkeypatch):
    monkeypatch.setenv("ALIYUN_SMS_ACCESS_KEY_ID", "env-provided-id")
    monkeypatch.setenv("ALIYUN_SMS_ACCESS_KEY_SECRET", "env-provided-secret-value")
    monkeypatch.setenv("SMS_PROVIDER", "aliyun")
    settings = Settings()
    provider = build_provider(settings)
    assert isinstance(provider, AliyunSmsProvider)
    assert "env-provided-secret-value" not in repr(provider)
    assert "env-provided-id" not in repr(provider)


def test_aliyun_provider_refuses_to_start_without_credentials(monkeypatch):
    monkeypatch.setenv("ALIYUN_SMS_ACCESS_KEY_ID", "")
    monkeypatch.setenv("ALIYUN_SMS_ACCESS_KEY_SECRET", "")
    monkeypatch.setenv("SMS_PROVIDER", "aliyun")
    settings = Settings()
    with pytest.raises(RuntimeError) as excinfo:
        build_provider(settings)
    assert "ALIYUN_SMS_ACCESS_KEY_ID" in str(excinfo.value)


def test_settings_never_print_credentials(monkeypatch):
    monkeypatch.setenv("ALIYUN_SMS_ACCESS_KEY_SECRET", "env-provided-secret-value")
    settings = Settings()
    assert "env-provided-secret-value" not in repr(settings)
