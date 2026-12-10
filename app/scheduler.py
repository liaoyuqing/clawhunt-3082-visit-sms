"""到访前一天 18:00 的定时器（可选）与 cron 入口。

生产首选：系统 cron / systemd timer 在每天 18:00 调 `python -m app.cli reminders`，
进程内 APScheduler 只是没有调度系统时的兜底（ENABLE_SCHEDULER=true 才启动）。
两者跑的是同一个 run_due_reminders()，并有发送记录去重，重复触发也不会重复发短信。
"""
from __future__ import annotations

from typing import Callable

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import Settings

REMINDER_HOUR = 18
REMINDER_MINUTE = 0
REMINDER_JOB_ID = "visit-reminder-daily"


def reminder_trigger(timezone_name: str = "Asia/Shanghai") -> CronTrigger:
    """每天 18:00（默认东八区）触发一次。"""
    return CronTrigger(hour=REMINDER_HOUR, minute=REMINDER_MINUTE, timezone=timezone_name)


def start_scheduler(
    settings: Settings,
    job: Callable[[], object],
) -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=settings.app_timezone)
    scheduler.add_job(
        job,
        trigger=reminder_trigger(settings.app_timezone),
        id=REMINDER_JOB_ID,
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    scheduler.start()
    return scheduler
