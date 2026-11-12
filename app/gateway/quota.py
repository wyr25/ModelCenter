from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import UsageLog, utcnow


def month_spend_micros(
    db: Session, project_id: int, now: datetime | None = None
) -> int:
    now = now or utcnow()
    month_key = now.strftime("%Y-%m")
    spent = db.scalar(
        select(func.coalesce(func.sum(UsageLog.price_micros), 0)).where(
            UsageLog.project_id == project_id,
            func.strftime("%Y-%m", UsageLog.created_at) == month_key,
        )
    )
    return int(spent or 0)
