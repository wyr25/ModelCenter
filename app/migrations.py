"""轻量级加法迁移。

MVP 没有引入 Alembic；这里只处理“新增列”这一种情况，且可重复执行。
生产环境仍应使用 Alembic 管理迁移。
"""

from sqlalchemy import inspect, text

from .db import engine

_COLUMNS: list[tuple[str, str, str]] = [
    (
        "upstream_channels",
        "plan_type",
        "VARCHAR(40) DEFAULT '按量 API'",
    ),
    (
        "upstream_channels",
        "monthly_quota_micros",
        "INTEGER DEFAULT 0",
    ),
    (
        "models",
        "protocols",
        "VARCHAR(120) DEFAULT 'chat,responses,messages,dashscope'",
    ),
    ("models", "rpm_limit", "INTEGER DEFAULT 60"),
    ("models", "tpm_limit", "INTEGER DEFAULT 100000"),
    ("models", "monthly_quota_micros", "INTEGER DEFAULT 0"),
    (
        "usage_logs",
        "input_price_micros_per_1m",
        "INTEGER DEFAULT 0",
    ),
    (
        "usage_logs",
        "output_price_micros_per_1m",
        "INTEGER DEFAULT 0",
    ),
    (
        "usage_logs",
        "input_cost_micros_per_1m",
        "INTEGER DEFAULT 0",
    ),
    (
        "usage_logs",
        "output_cost_micros_per_1m",
        "INTEGER DEFAULT 0",
    ),
]


def ensure_schema() -> None:
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table, column, ddl in _COLUMNS:
            if table not in existing_tables:
                continue
            columns = {
                item["name"]
                for item in inspector.get_columns(table)
            }
            if column in columns:
                continue
            conn.execute(
                text(
                    f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"
                )
            )
            inspector.clear_cache()
