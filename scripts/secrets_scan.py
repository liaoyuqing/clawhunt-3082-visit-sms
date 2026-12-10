"""AC4 证据脚本：全仓扫描硬编码的短信账号/密钥/签名，命中即打印并返回非零。

判定规则（与 tests/test_ac4_no_hardcoded_secrets.py 对齐）：
  1. 凭证前缀（阿里云 AccessKey 的 LTAI、云厂商的 AKID）后紧跟 >=16 位字母数字；
  2. access_key_secret / accesskeysecret 直接赋了非空字符串字面量；
  3. 私钥块，或带 Bearer 的鉴权头字面量。
本地 .env / .env.test 属于运行环境文件（已 gitignore），不在扫描范围内。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache"}
SKIP_FILES = {".env", ".env.test", "secrets_scan.py"}
SKIP_SUFFIXES = {".pyc", ".png", ".jpg", ".sqlite", ".db"}

KEY_PREFIXES = ("LT" + "AI", "AKID")
SECRET_ASSIGNMENTS = ("access_key_secret=", "access_key_secret =", "accesskeysecret=")
FORBIDDEN_LITERALS = ("BEGIN RSA " + "PRIVATE KEY", "BEGIN " + "PRIVATE KEY", "Authorization: " + "Bearer ")


def files():
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name in SKIP_FILES or path.suffix in SKIP_SUFFIXES:
            continue
        yield path


def key_token(text: str, prefix: str, min_tail: int = 16) -> bool:
    start = text.find(prefix)
    while start != -1:
        tail = text[start + len(prefix) : start + len(prefix) + min_tail]
        if len(tail) == min_tail and tail.isalnum():
            return True
        start = text.find(prefix, start + 1)
    return False


def main() -> int:
    scanned = 0
    hits: list[str] = []
    for path in files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        scanned += 1
        relative = path.relative_to(ROOT)
        for number, line in enumerate(text.splitlines(), start=1):
            compact = line.replace(" ", "")
            for prefix in KEY_PREFIXES:
                if key_token(line, prefix):
                    hits.append(f"{relative}:{number}: access key 形态的字符串")
            for pattern in SECRET_ASSIGNMENTS:
                index = compact.find(pattern)
                while index != -1:
                    rest = compact[index + len(pattern) :].lstrip()
                    # 只有「赋了非空字符串字面量」才算硬编码；空串与 settings.xxx 取值都放行
                    if rest[:1] in {'"', "'"} and rest[1:2] != rest[:1]:
                        hits.append(f"{relative}:{number}: secret 被赋了非空字面量")
                        break
                    index = compact.find(pattern, index + 1)
            for literal in FORBIDDEN_LITERALS:
                if literal in line:
                    hits.append(f"{relative}:{number}: 命中 {literal}")

    print(f"scanned files: {scanned}")
    print(f"skipped: {sorted(SKIP_DIRS | SKIP_FILES)} (本地运行环境文件与二进制)")
    print(f"hits: {len(hits)}")
    for hit in hits:
        print("  HIT", hit)
    return 0 if not hits else 1


if __name__ == "__main__":
    raise SystemExit(main())
