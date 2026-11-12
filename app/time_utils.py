from datetime import datetime, timezone


def month_bounds_for(year: int, month: int) -> tuple[datetime, datetime]:
    start = datetime(year, month, 1, tzinfo=timezone.utc)
    if month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(year, month + 1, 1, tzinfo=timezone.utc)
    return start, end


def month_bounds(now: datetime) -> tuple[datetime, datetime]:
    return month_bounds_for(now.year, now.month)
