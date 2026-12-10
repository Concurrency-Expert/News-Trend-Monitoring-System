"""Prepare chart values from MongoDB daily counts for the canvas renderer."""

from datetime import timedelta


def build_daily_chart(day, grouped_rows):
    """Return seven consecutive UTC dates, including days with zero articles."""
    counts = {row["_id"]: row["count"] for row in grouped_rows}
    return [
        {"date": current.isoformat(), "count": counts.get(current.isoformat(), 0)}
        for current in (day - timedelta(days=offset) for offset in range(6, -1, -1))
    ]
