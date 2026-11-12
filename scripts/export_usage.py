"""按用户导出某个月的用量汇总，输出 Markdown 表格。

用法（项目根目录）：
    python scripts/export_usage.py --month 2026-11
"""

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import case, func, select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import UsageLog, User  # noqa: E402
from app.time_utils import month_bounds_for  # noqa: E402


def _parse_month(value: str) -> tuple[int, int]:
    try:
        year_str, month_str = value.split("-", 1)
        year, month = int(year_str), int(month_str)
    except (ValueError, AttributeError):
        raise argparse.ArgumentTypeError("month must be YYYY-MM")
    if not 1 <= month <= 12:
        raise argparse.ArgumentTypeError("month must be YYYY-MM")
    return year, month


def main() -> None:
    now = datetime.now(timezone.utc)
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--month",
        default=f"{now.year:04d}-{now.month:02d}",
        help="YYYY-MM，默认当前月",
    )
    args = parser.parse_args()
    year, month = _parse_month(args.month)
    start, end = month_bounds_for(year, month)

    with SessionLocal() as db:
        rows = db.execute(
            select(
                User.email,
                func.count(UsageLog.id),
                func.coalesce(
                    func.sum(case((UsageLog.status == "success", 1), else_=0)),
                    0,
                ),
                func.coalesce(
                    func.sum(case((UsageLog.status == "error", 1), else_=0)),
                    0,
                ),
                func.coalesce(func.sum(UsageLog.input_tokens), 0),
                func.coalesce(func.sum(UsageLog.output_tokens), 0),
                func.coalesce(func.sum(UsageLog.cost_micros), 0),
                func.coalesce(func.sum(UsageLog.price_micros), 0),
            )
            .join(User, UsageLog.user_id == User.id)
            .where(
                UsageLog.created_at >= start,
                UsageLog.created_at < end,
            )
            .group_by(User.email)
            .order_by(func.sum(UsageLog.price_micros).desc())
        ).all()

    print(f"## {year:04d}-{month:02d} 用户用量汇总\n")
    print(
        "| 用户 | 请求 | 成功 | 失败 | 输入 Token | 输出 Token | 成本 | 应收 |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for row in rows:
        print(
            f"| {row[0]} | {row[1]} | {row[2]} | {row[3]} | "
            f"{row[4]} | {row[5]} | "
            f"¥{row[6] / 1_000_000:.6f} | ¥{row[7] / 1_000_000:.6f} |"
        )
    if not rows:
        print("| （无记录） | 0 | 0 | 0 | 0 | 0 | ¥0.000000 | ¥0.000000 |")


if __name__ == "__main__":
    main()
