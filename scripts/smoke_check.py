"""端到端冒烟：真起一个 uvicorn 进程，走 HTTP 把主链路跑一遍。

覆盖：健康检查 → 创建预约（mock 通道，响应一次性带核验码）→ 结果页确认不回显核验码
→ 管理短链 → 取消回执
→ 运维触发放提醒（dry-run）。失败即非零退出，输出可存档为验收日志。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HOST = os.environ.get("SMOKE_HOST", "127.0.0.1")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((HOST, 0))
        return int(sock.getsockname()[1])


def wait_for_health(base: str, timeout: float = 40.0) -> dict:
    deadline = time.time() + timeout
    last_error: str = ""
    while time.time() < deadline:
        try:
            response = httpx.get(f"{base}/healthz", timeout=2.0)
            if response.status_code == 200:
                return response.json()
        except httpx.HTTPError as exc:
            last_error = type(exc).__name__
        time.sleep(0.5)
    raise SystemExit(f"服务未在 {timeout}s 内就绪: {last_error}")


def main() -> int:
    port = free_port()
    base = f"http://{HOST}:{port}"
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        HOST,
        "--port",
        str(port),
        "--log-level",
        "info",
    ]
    process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        health = wait_for_health(base)
        print("healthz:", json.dumps(health, ensure_ascii=False))

        visit_day = datetime.now(ZoneInfo("Asia/Shanghai")).date() + timedelta(days=2)
        payload = {
            "org_id": "11111111-1111-1111-1111-111111111111",
            "site_id": "22222222-2222-2222-2222-222222222222",
            "member_ref": "SMOKE-1",
            "contact_phone": "13800000099",
            "site_name": "会员空间平台·滨江中心",
            "room_name": "云栖厅",
            "visit_date": visit_day.isoformat(),
            "slot_code": "A",
        }
        created = httpx.post(f"{base}/api/v1/bookings", json=payload, timeout=20.0)
        created.raise_for_status()
        booking = created.json()
        print("created:", json.dumps({
            "booking_code": booking["booking_code"],
            "visit_date": booking["visit_date"],
            "slot_label": booking["slot_label"],
            "notify": booking["notify"],
            "verify_code_len": len(booking["verify_code"] or ""),
        }, ensure_ascii=False))

        assert booking["verify_code"] and len(booking["verify_code"]) == 6, "创建响应应一次性带 6 位核验码"
        result_page = httpx.get(f"{base}/api/v1/bookings/{booking['booking_code']}/result", timeout=10.0)
        result_page.raise_for_status()
        assert result_page.json()["verify_code"] is None, "结果页不回显核验码"
        assert booking["verify_code"] not in result_page.text, "结果页正文不含核验码明文"
        print("result_page: 不回显核验码（明文只在创建响应与短信里）")

        # 短链域名是部署环境的对外域名，冒烟时改打本进程的同一路径
        manage_url = urlparse(booking["manage_url"])
        manage = httpx.get(f"{base}{manage_url.path}?{manage_url.query}", timeout=10.0)
        manage.raise_for_status()
        print("manage_page:", json.dumps(manage.json(), ensure_ascii=False))

        cancelled = httpx.post(
            f"{base}/api/v1/bookings/{booking['booking_code']}/cancel",
            json={"reason": "冒烟验证"},
            timeout=20.0,
        )
        cancelled.raise_for_status()
        cancel_body = cancelled.json()
        assert cancel_body["status"] == "cancelled"
        assert cancel_body["verify_code"] is None
        print("cancel_receipt:", json.dumps(cancel_body["notify"], ensure_ascii=False))

        from app.config import Settings

        token = Settings().admin_token or os.environ.get("ADMIN_TOKEN", "")
        reminder = httpx.post(
            f"{base}/api/v1/admin/reminders/run",
            json={"dry_run": True},
            headers={"X-Admin-Token": token},
            timeout=60.0,
        )
        reminder.raise_for_status()
        print("reminder_run:", json.dumps(reminder.json(), ensure_ascii=False))
        print("SMOKE OK")
        return 0
    finally:
        process.terminate()
        try:
            output, _ = process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate()
        print("--- uvicorn output (tail) ---")
        print("\n".join((output or "").splitlines()[-15:]))


if __name__ == "__main__":
    raise SystemExit(main())
