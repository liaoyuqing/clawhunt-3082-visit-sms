"""命令行入口：cron 每天 18:00 调一次即可。

    python -m app.cli reminders --date 2026-12-20 --dry-run
    python -m app.cli reminders            # 目标日期默认取「明天」（Asia/Shanghai）
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from app.config import Settings
from app.db import build_engine, build_session_factory
from app.services.reminder import reset_stale_pending, run_due_reminders
from app.services.sms.factory import build_provider
from app.services.sms.notifier import SmsNotifier


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="参观预约短信通知运维命令")
    sub = parser.add_subparsers(dest="command", required=True)
    reminders = sub.add_parser("reminders", help="给「到访前一天」的预约批量发提醒")
    reminders.add_argument("--date", help="到访日期 YYYY-MM-DD，默认明天")
    reminders.add_argument("--dry-run", action="store_true", help="只统计不发送")
    reset = sub.add_parser("reset-pending", help="把超时未收尾的 pending 发送记录标记为 failed")
    reset.add_argument("--older-than", type=int, default=30, help="超过多少分钟算超时，默认 30")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    engine = build_engine(settings.database_url, settings.db_echo)
    session_factory = build_session_factory(engine)
    notifier = SmsNotifier(session_factory, build_provider(settings), settings)

    if args.command == "reminders":
        target = date.fromisoformat(args.date) if args.date else None
        result = run_due_reminders(
            settings, session_factory, notifier, target_date=target, dry_run=args.dry_run
        )
        print(json.dumps(result.as_dict(), ensure_ascii=False, default=str))
        return 0

    if args.command == "reset-pending":
        count = reset_stale_pending(session_factory, args.older_than)
        print(json.dumps({"reset": count}, ensure_ascii=False))
        return 0

    print(f"unknown command: {args.command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
