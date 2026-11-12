from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import UsageLog, utcnow
from ..time_utils import month_bounds


def month_spend_micros(
    db: Session, project_id: int, now: datetime | None = None
) -> int:
    now = now or utcnow()
    start, end = month_bounds(now)
    spent = db.scalar(
        select(func.coalesce(func.sum(UsageLog.price_micros), 0)).where(
            UsageLog.project_id == project_id,
            UsageLog.created_at >= start,
            UsageLog.created_at < end,
        )
    )
    return int(spent or 0)


def model_spend_micros(
    db: Session, model_id: int, now: datetime | None = None
) -> int:
    """模型池本月已消耗的上游成本（微元）。"""
    now = now or utcnow()
    start, end = month_bounds(now)
    spent = db.scalar(
        select(func.coalesce(func.sum(UsageLog.cost_micros), 0)).where(
            UsageLog.model_id == model_id,
            UsageLog.created_at >= start,
            UsageLog.created_at < end,
        )
    )
    return int(spent or 0)


def channel_spend_micros(
    db: Session, channel_id: int, now: datetime | None = None
) -> int:
    """渠道池本月已消耗的上游成本（微元）。"""
    now = now or utcnow()
    start, end = month_bounds(now)
    spent = db.scalar(
        select(func.coalesce(func.sum(UsageLog.cost_micros), 0)).where(
            UsageLog.channel_id == channel_id,
            UsageLog.created_at >= start,
            UsageLog.created_at < end,
        )
    )
    return int(spent or 0)
