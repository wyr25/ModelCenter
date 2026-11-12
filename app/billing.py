from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Model, UsageLog
from .time_utils import month_bounds_for


def summarize_month(
    db: Session, project_id: int, year: int, month: int
) -> dict:
    month_key = f"{year:04d}-{month:02d}"
    start, end = month_bounds_for(year, month)
    filters = (
        UsageLog.project_id == project_id,
        UsageLog.created_at >= start,
        UsageLog.created_at < end,
    )

    totals = db.execute(
        select(
            func.count(UsageLog.id),
            func.coalesce(func.sum(UsageLog.input_tokens), 0),
            func.coalesce(func.sum(UsageLog.output_tokens), 0),
            func.coalesce(func.sum(UsageLog.cost_micros), 0),
            func.coalesce(func.sum(UsageLog.price_micros), 0),
        ).where(*filters)
    ).one()

    rows = db.execute(
        select(
            Model.public_name,
            func.count(UsageLog.id),
            func.coalesce(func.sum(UsageLog.input_tokens), 0),
            func.coalesce(func.sum(UsageLog.output_tokens), 0),
            func.coalesce(func.sum(UsageLog.cost_micros), 0),
            func.coalesce(func.sum(UsageLog.price_micros), 0),
        )
        .join(Model, UsageLog.model_id == Model.id)
        .where(*filters)
        .group_by(Model.public_name)
        .order_by(Model.public_name)
    ).all()

    by_model = [
        {
            "model": row[0],
            "requests": row[1],
            "input_tokens": row[2],
            "output_tokens": row[3],
            "cost_micros": row[4],
            "price_micros": row[5],
            "gross_margin_micros": row[5] - row[4],
        }
        for row in rows
    ]

    cost_micros = totals[3] or 0
    price_micros = totals[4] or 0
    return {
        "month": month_key,
        "requests": totals[0] or 0,
        "input_tokens": totals[1] or 0,
        "output_tokens": totals[2] or 0,
        "cost_micros": cost_micros,
        "price_micros": price_micros,
        "gross_margin_micros": price_micros - cost_micros,
        "by_model": by_model,
    }
