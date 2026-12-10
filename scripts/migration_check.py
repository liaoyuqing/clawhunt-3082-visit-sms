"""迁移自检：在空 schema 上跑 upgrade → downgrade → upgrade，并打印落地结构。

只操作 DB_SCHEMA 指定的 schema（默认 visit_check），不碰 public。
输出即验收日志：python scripts/migration_check.py > docs/checks/alembic-migration.log
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, stream=sys.stdout, format="%(levelname)s [%(name)s] %(message)s", force=True
    )
    settings = Settings()
    schema = settings.db_schema
    print(f"database schema : {schema}")
    print(f"database host   : {create_engine(settings.database_url).url.host}")

    engine = create_engine(settings.database_url)
    with engine.begin() as connection:
        connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    print("dropped schema, starting from empty state")

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    config.attributes["skip_logging_config"] = True

    print("\n[1/3] upgrade head")
    command.upgrade(config, "head")
    print("\n[2/3] downgrade base")
    command.downgrade(config, "base")
    print("\n[3/3] upgrade head again")
    command.upgrade(config, "head")
    print("\ncurrent revision")
    command.current(config)

    inspector = inspect(engine)
    print("\ntables:")
    for table in sorted(inspector.get_table_names(schema=schema)):
        print(f"  - {schema}.{table}")
    print("public schema tables:", inspector.get_table_names(schema="public") or "(none)")
    print("\nvisit_notify_log columns:")
    for column in inspector.get_columns("visit_notify_log", schema=schema):
        print(f"  - {column['name']:<22} {column['type']} nullable={column['nullable']}")
    print("\nindexes:")
    for index in inspector.get_indexes("visit_notify_log", schema=schema):
        print(f"  - {index['name']} unique={index['unique']}")
    print("\nMIGRATION CHECK OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
