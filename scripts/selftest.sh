#!/usr/bin/env bash
# 一键复跑：起一个一次性 PostgreSQL 16 → 迁移 → 跑全部测试 → 销毁容器与数据卷。
# 用法：POSTGRES_PASSWORD=*** bash scripts/selftest.sh
# 口令只在本进程内使用，脚本不写盘、不回显。
set -euo pipefail

cd "$(dirname "$0")/.."

: "${POSTGRES_PASSWORD:?请先设置 POSTGRES_PASSWORD（仅用于本次临时容器）}"
POSTGRES_USER="${POSTGRES_USER:-postgres}"
POSTGRES_DB="${POSTGRES_DB:-appdb}"
DB_PORT="${DB_PORT:-15433}"
export POSTGRES_USER POSTGRES_DB

cleanup() {
  docker compose down -v >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "== 启动 PostgreSQL 16 容器 =="
docker compose up -d --wait

echo "== 等待数据库可连接 =="
for i in $(seq 1 60); do
  if docker compose exec -T db pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1; then
    echo "数据库已就绪（第 ${i} 次探测）"
    break
  fi
  if [ "$i" -eq 60 ]; then
    echo "数据库在 60 秒内未就绪" >&2
    exit 1
  fi
  sleep 1
done

export TEST_DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:${DB_PORT}/${POSTGRES_DB}"
export DATABASE_URL="$TEST_DATABASE_URL"
export DB_SCHEMA="${DB_SCHEMA:-visit_test}"

echo "== Alembic 迁移到 head（schema=$DB_SCHEMA，不碰 public）=="
python -m alembic upgrade head

echo "== pytest -q =="
python -m pytest -q

echo "== 完成；容器与数据卷将在退出时销毁 =="
