# 参观预约短信通知服务

给「会员空间平台」的参观预约提供三类事务短信：预约成功的确认短信（含日期、时段、核验码、管理短链）、
到访前一天 18:00 的批量提醒、取消回执；每一次发送尝试都落到 `visit_notify_log`，失败按指数退避重试。

技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16 / APScheduler（可选兜底）。

## 目录结构

```
app/
  config.py             环境变量映射（全部配置与凭据只从这里来）
  db.py                 engine / session 工厂
  main.py               ASGI 入口，create_app() 可注入 mock 通道
  cli.py                运维命令：python -m app.cli reminders
  scheduler.py          每天 18:00 的 cron 触发器（进程内兜底）
  schemas.py            HTTP 请求/响应模型
  api/deps.py           FastAPI 依赖（会话、发送器、运维口令）
  api/routes.py         预约、结果页、管理短链、运维触发
  models/               bookings / booking_changes / visit_notify_log
  services/
    booking_service.py  创建、改期、取消 + 核验码摘要与密文
    reminder.py         到访前一天的批量提醒（幂等）
    manage_link.py      管理短链与手机号脱敏
    sms/base.py         SmsProvider 抽象接口 + SmsError
    sms/mock.py         mock 通道（测试与本地联调）
    sms/aliyun.py       国内服务商适配器（RPC 签名，仅国内域名）
    sms/factory.py      按 SMS_PROVIDER 选通道
    sms/notifier.py     重试、退避、每次尝试写记录
    sms/templates.py    三个模板的变量与文案预览
alembic/versions/0001_visit_notify.py   三张表 + 索引 + 审计列
scripts/smoke_check.py      真起 uvicorn 的端到端冒烟
scripts/migration_check.py  空 schema 上 upgrade→downgrade→upgrade
scripts/secrets_scan.py     全仓扫描硬编码凭据（AC4 证据）
tests/                      58 个 pytest 用例，覆盖 4 条验收标准
docs/checks/                实跑日志（pytest、迁移、冒烟、扫描）
```

## 依赖服务：PostgreSQL 16

本服务与测试都需要一个可连的 PostgreSQL 16。两种起步方式任选其一，**不需要改代码**：

### 方式 A：Docker Compose（仓库内自带 `docker-compose.yml`）

```bash
docker compose up -d          # 起 postgres:16，映射 15433 -> 5432
docker compose ps             # 等到 healthy
```

连接串：`postgresql+psycopg://postgres:<口令>@主机:15433/appdb`（口令只放本机 `.env`，不进仓库）。

### 方式 B：已有 PostgreSQL 16 实例

建库与确认版本：

```sql
CREATE DATABASE appdb;
SELECT version();   -- 期望 PostgreSQL 16.x
```

再用该实例的连接串填 `DATABASE_URL`。两种方式都要保证：业务表只建在 `DB_SCHEMA` 指定的 schema 里，`public` 不落表。

## 安装

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

## 环境变量

复制 `.env.example` 为 `.env` 后填写（`.env` 与 `.env.test` 已在 `.gitignore` 里）。
**代码与仓库中不含任何账号、密钥、签名或模板 ID 的字面量。**

| 变量 | 含义 | 必填 |
| --- | --- | --- |
| `DATABASE_URL` | 数据库连接串（含口令，只放本机环境） | 是 |
| `DB_SCHEMA` | 业务表所在 schema，默认 `visit`；不会写 `public` | 否 |
| `PUBLIC_BASE_URL` | 对外站点根地址，用于拼管理短链 | 是 |
| `VERIFY_CODE_KEY` | 核验码摘要与加密用的 Fernet 密钥 | 是 |
| `ADMIN_TOKEN` | 运维触发接口的请求头口令 | 否 |
| `SMS_PROVIDER` | `mock` 或 `aliyun`，默认 `mock` | 否 |
| `SMS_SIGN_NAME` | 短信签名 | 是（发送时） |
| `SMS_TEMPLATE_BOOKING_CONFIRMED` / `SMS_TEMPLATE_VISIT_REMINDER` / `SMS_TEMPLATE_CANCEL_RECEIPT` | 三个模板 ID | 是（发送时） |
| `SMS_MAX_RETRIES` | 首次失败后的重试次数，默认 2 | 否 |
| `SMS_MAX_ATTEMPTS` | 总发送次数硬上限，默认 3，配多大都不会超 | 否 |
| `SMS_RETRY_BASE_SECONDS` / `SMS_RETRY_CAP_SECONDS` | 退避基数与上限（秒），默认 1 / 8 | 否 |
| `ALIYUN_SMS_ACCESS_KEY_ID` / `ALIYUN_SMS_ACCESS_KEY_SECRET` | 国内服务商凭据，`SecretStr` 保存，日志与 repr 只显示掩码 | `aliyun` 时必填 |
| `ALIYUN_SMS_ENDPOINT` | 默认 `https://dysmsapi.aliyuncs.com/`，适配器会拒绝非国内域名 | 否 |
| `ALIYUN_SMS_REGION_ID` | 默认 `cn-hangzhou` | 否 |
| `ENABLE_SCHEDULER` | 是否启动进程内 18:00 定时器，默认关闭（生产用 cron） | 否 |

重试口径：需求写「最多重试 3 次」，实现取更严格的一侧——默认首次 1 次 + 重试 2 次，共最多 3 次发送；`SMS_MAX_ATTEMPTS` 再兜一层硬上限（默认 3），即使把 `SMS_MAX_RETRIES` 配到 99，同一预约失败也最多发 3 条短信。退避 1s → 2s（受上限截断）。
不可重试的错误（模板非法、号码非法、余额不足等）一次即止。

## 数据库迁移

```bash
python -m alembic upgrade head
python -m alembic current      # 0001_visit_notify (head)
python -m alembic downgrade base   # 需要回滚时
```

迁移只建 `DB_SCHEMA` 指定的 schema（默认 `visit`），`public` 不会被写入。
自检脚本在空 schema 上跑完整循环：`python scripts/migration_check.py`。

## 启动与冒烟

```bash
python -m uvicorn app.main:app --host <内网或回环地址> --port 8082
python scripts/smoke_check.py     # 自动挑端口起服务，走完整 HTTP 主链路
```

冒烟脚本覆盖：健康检查 → 创建预约（mock 通道）→ 结果页取核验码 → 管理短链 → 取消回执 → 手动触发放提醒（dry-run）。

## 定时提醒怎么被触发

两种方式，跑的是同一个 `run_due_reminders()`：

1. **系统 cron（推荐）**：

```bash
# 服务器时区为 Asia/Shanghai（或设置 CRON_TZ=Asia/Shanghai）
0 18 * * * cd /srv/visit-notify && .venv/bin/python -m app.cli reminders >> var/reminder.log 2>&1
```

2. **进程内 APScheduler**：`ENABLE_SCHEDULER=true` 时随应用启动，每天 18:00（`Asia/Shanghai`）触发一次。

目标日期默认取「明天」。同一预约同一到访日期只发一次：发送成功后写下的 `dedupe_key` 有部分唯一索引兜底，
cron 重复触发、或手动补跑都不会重复发短信。

手动补跑/演练：

```bash
python -m app.cli reminders --date 2026-12-20 --dry-run
curl -X POST <服务地址>/api/v1/admin/reminders/run -H "X-Admin-Token: <口令>" -d '{"dry_run": true}'
```

## 接口

| 方法与路径 | 用途 |
| --- | --- |
| `POST /api/v1/bookings` | 创建预约并发送确认短信，响应带核验码（结果页） |
| `GET /api/v1/bookings/{booking_code}/result` | 结果页：回显核验码（仅 confirmed） |
| `POST /api/v1/bookings/{booking_code}/reschedule` | 改期并重发确认短信 |
| `POST /api/v1/bookings/{booking_code}/cancel` | 取消并发取消回执 |
| `GET /api/v1/bookings` | 列表（脱敏手机号，不含核验码） |
| `GET /m/{manage_code}` | 短信里的管理短链落地页 |
| `POST /api/v1/admin/reminders/run` | 运维触发批量提醒（需 `X-Admin-Token`） |
| `GET /healthz` | 健康检查（含当前通道名） |

核验码的存放：库里只有 HMAC-SHA256 摘要与 Fernet 密文，明文只在确认/改期短信与结果页响应里出现；
取消后结果页不再回显。

## 测试

```bash
python -m pytest -q          # 58 passed
python -m pytest -rA         # 逐条用例结果
```

测试连真实 PostgreSQL 16：`tests/conftest.py` 从环境变量 `TEST_DATABASE_URL`（或本机 `.env.test`）取连接串，
用例会先跑 `alembic upgrade head`，再在独立 schema 上 `TRUNCATE` 三张表。没有配置该项时 pytest 直接退出并提示，
不会误连共享库。

本轮实跑结果（详见 `docs/checks/`）：

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 全量用例 | `python -m pytest -q` | 58 passed in 60.67s |
| 逐条结果 | `python -m pytest -rA` | 58 PASSED，0 FAILED |
| 迁移循环 | `python scripts/migration_check.py` | upgrade / downgrade / upgrade 全部 EXIT=0，public 无表 |
| 端到端冒烟 | `python scripts/smoke_check.py` | SMOKE OK |
| 凭据扫描 | `python scripts/secrets_scan.py` | 45 个文件，0 命中 |

## 与其他工单的对接点（本单用桩数据演示）

- **预约来源**：`POST /api/v1/bookings` 由预约前台或订单系统调用；本单不含前台页面。
- **会员与场地**：`member_ref`、`site_name`、`room_name`、`org_id`、`site_id` 由上游传入，本服务不做身份校验；
  接入时把 `tests/conftest.py` 里的固定 UUID 换成真实租户与站点即可。
- **短链网关**：当前管理短链直连本服务 `GET /m/{manage_code}`；若接入统一短链平台，只改 `app/services/manage_link.py`。
- **短信服务商**：实现 `SmsProvider.send()` 即可新增通道，`factory.py` 注册名字；模板 ID 与签名全部走环境变量。
- **审计**：三张表都带 `org_id / site_id / created_by / updated_at / deleted_at`，由调用方与运维动作写入。

## 边界与已知限制

- 同一时段不校验容量与并发抢位（需求未提），如需限流在 `create_booking` 上加唯一约束与排队。
- 管理短链没有过期时间与鉴权，只靠 8 位随机编码不可枚举；上线前建议加签名或有效期。
- 提醒按「到访日期 = 明天」筛选，跨时区部署需保证 `APP_TIMEZONE` 与场馆所在地一致。
- mock 通道只在进程内留档，重启即丢；线上必须切 `aliyun` 并配置真实模板。
- 失败重试不跨进程持久化：进程在重试中途退出会留下 `pending` 行，需靠运维命令重跑（`pending` 不参与幂等判定）。
