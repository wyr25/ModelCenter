from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Model, UpstreamChannel, UsageLog, User
from .time_utils import month_bounds_for


def summarize_month(
    db: Session, project_id: int | None, year: int, month: int
) -> dict:
    month_key = f"{year:04d}-{month:02d}"
    start, end = month_bounds_for(year, month)
    filters = [
        UsageLog.created_at >= start,
        UsageLog.created_at < end,
    ]
    if project_id is not None:
        filters.insert(0, UsageLog.project_id == project_id)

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

    channel_rows = db.execute(
        select(
            func.coalesce(UpstreamChannel.name, "未归属"),
            func.count(UsageLog.id),
            func.coalesce(func.sum(UsageLog.input_tokens), 0),
            func.coalesce(func.sum(UsageLog.output_tokens), 0),
            func.coalesce(func.sum(UsageLog.cost_micros), 0),
            func.coalesce(func.sum(UsageLog.price_micros), 0),
        )
        .outerjoin(
            UpstreamChannel,
            UsageLog.channel_id == UpstreamChannel.id,
        )
        .where(*filters)
        .group_by(UpstreamChannel.name)
        .order_by(UpstreamChannel.name)
    ).all()
    by_channel = [
        {
            "channel": row[0],
            "requests": row[1],
            "input_tokens": row[2],
            "output_tokens": row[3],
            "cost_micros": row[4],
            "price_micros": row[5],
            "gross_margin_micros": row[5] - row[4],
        }
        for row in channel_rows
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
        "by_channel": by_channel,
    }


def summarize_month_by_user(
    db: Session, year: int, month: int
) -> list[dict]:
    start, end = month_bounds_for(year, month)
    rows = db.execute(
        select(
            User.email,
            func.count(UsageLog.id),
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
    return [
        {
            "user": row[0],
            "requests": row[1],
            "input_tokens": row[2],
            "output_tokens": row[3],
            "cost_micros": row[4],
            "price_micros": row[5],
            "gross_margin_micros": row[5] - row[4],
        }
        for row in rows
    ]
