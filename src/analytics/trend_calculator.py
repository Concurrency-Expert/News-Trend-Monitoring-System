"""Topic lifecycle detection and trend scoring across time windows and portals."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from config.settings import settings
from src.analytics.topic_clusterer import _parse_utc_datetime


class TrendCalculator:
    """Compute velocity, portal diversity, recency decay, and trend scores for topics."""

    def __init__(
        self,
        recent_window_hours: int = settings.TREND_RECENT_WINDOW_HOURS,
        baseline_window_hours: int = settings.TREND_BASELINE_WINDOW_HOURS,
        archive_after_hours: int = settings.NLP_ARCHIVE_AFTER_HOURS,
    ) -> None:
        if recent_window_hours < 1:
            raise ValueError("recent_window_hours must be >= 1")
        if baseline_window_hours <= recent_window_hours:
            raise ValueError("baseline_window_hours must be > recent_window_hours")
        if archive_after_hours < 1:
            raise ValueError("archive_after_hours must be >= 1")

        self.recent_window_hours = int(recent_window_hours)
        self.baseline_window_hours = int(baseline_window_hours)
        self.archive_after_hours = int(archive_after_hours)

    def find_stale_topic_ids(
        self,
        active_topics: Sequence[dict[str, Any]],
        now_utc: Optional[datetime] = None,
    ) -> list[str]:
        """Return sorted IDs of active topics inactive past `archive_after_hours`."""
        now = _parse_utc_datetime(now_utc, datetime.now(timezone.utc))
        cutoff = now - timedelta(hours=self.archive_after_hours)

        stale_ids: list[str] = []
        for topic in active_topics:
            if topic.get("status", "active") != "active":
                continue
            tid = str(topic.get("topic_id", "")).strip()
            if not tid:
                continue
            last_updated = _parse_utc_datetime(topic.get("last_updated_at"), now)
            if last_updated < cutoff:
                stale_ids.append(tid)
        return sorted(stale_ids)

    def compute_topic_trends(
        self,
        active_topics: Sequence[dict[str, Any]],
        articles: Sequence[dict[str, Any]],
        now_utc: Optional[datetime] = None,
    ) -> list[dict[str, Any]]:
        """Compute trend metrics for all active topics ordered by descending `trend_score`."""
        now = _parse_utc_datetime(now_utc, datetime.now(timezone.utc))
        recent_cutoff = now - timedelta(hours=self.recent_window_hours)
        baseline_cutoff = now - timedelta(hours=self.baseline_window_hours)
        baseline_span_hours = float(self.baseline_window_hours - self.recent_window_hours)

        articles_by_topic: dict[str, list[dict[str, Any]]] = {}
        for article in articles:
            tid = str(article.get("topic_id") or "").strip()
            if tid:
                articles_by_topic.setdefault(tid, []).append(article)

        ranked_rows: list[dict[str, Any]] = []
        for topic in active_topics:
            if topic.get("status", "active") != "active":
                continue
            tid = str(topic.get("topic_id", "")).strip()
            if not tid:
                continue

            member_articles = articles_by_topic.get(tid, [])
            recent_count = 0
            baseline_count = 0
            portal_set: set[str] = set()

            for article in member_articles:
                source = str(article.get("source") or "").strip()
                if source:
                    portal_set.add(source)
                pub_dt = _parse_utc_datetime(
                    article.get("published_at") or article.get("created_at"),
                    now,
                )
                if pub_dt >= recent_cutoff:
                    recent_count += 1
                elif pub_dt >= baseline_cutoff:
                    baseline_count += 1

            recent_rate = recent_count / float(self.recent_window_hours)
            baseline_rate = baseline_count / baseline_span_hours
            velocity = round((recent_rate + 0.1) / (baseline_rate + 0.1), 4)

            portals = sorted(portal_set)
            portal_count = len(portals)
            total_count = max(int(topic.get("article_count", 0)), len(member_articles))

            last_updated = _parse_utc_datetime(topic.get("last_updated_at"), now)
            age_hours = max(0.0, (now - last_updated).total_seconds() / 3600.0)
            recency_decay = math.exp(-age_hours / 24.0)

            trend_score = round(
                math.log1p(recent_count + 0.5 * total_count)
                * math.log1p(velocity)
                * (1.0 + 0.25 * max(0, portal_count - 1))
                * recency_decay,
                4,
            )

            ranked_rows.append(
                {
                    "topic_id": tid,
                    "trend_score": trend_score,
                    "velocity": velocity,
                    "portal_count": portal_count,
                    "portals": portals,
                    "recent_count": recent_count,
                    "_sort_total": total_count,
                }
            )

        ranked_rows.sort(
            key=lambda row: (-row["trend_score"], -row["_sort_total"], row["topic_id"])
        )
        for row in ranked_rows:
            row.pop("_sort_total", None)
        return ranked_rows
