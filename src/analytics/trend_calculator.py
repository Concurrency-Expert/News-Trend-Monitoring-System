"""Topic lifecycle detection and trend scoring across time windows and portals."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from config.settings import settings
from src.analytics.topic_clusterer import _parse_utc_datetime


class TrendCalculator:
    """Compute velocity, portal diversity, recency decay, daily SMA baselines, and trend scores."""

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

    def compute_daily_stats(
        self,
        active_topics: Sequence[dict[str, Any]],
        articles: Sequence[dict[str, Any]],
        prior_stats: Sequence[dict[str, Any]] = (),
        now_utc: Optional[datetime] = None,
    ) -> list[dict[str, Any]]:
        """Compute Gold-layer `topic_daily_stats` (V_24h, SMA_7, SMA_14, growth_rate, is_trending)."""
        now = _parse_utc_datetime(now_utc, datetime.now(timezone.utc))
        target_day = now.date()
        target_date = target_day.strftime("%Y-%m-%d")
        v24_cutoff = now - timedelta(hours=24)

        articles_by_topic: dict[str, list[dict[str, Any]]] = {}
        for article in articles:
            tid = str(article.get("topic_id") or "").strip()
            if tid:
                articles_by_topic.setdefault(tid, []).append(article)

        persisted_by_topic: dict[str, dict[str, int]] = {}
        for row in prior_stats:
            tid = str(row.get("topic_id") or "").strip()
            row_date = str(row.get("date") or "").strip()
            if tid and row_date and row_date < target_date:
                hist_raw = row.get("daily_volume")
                persisted_by_topic.setdefault(tid, {})[row_date] = int(
                    hist_raw if hist_raw is not None else row.get("v_24h", 0)
                )

        stats_docs: list[dict[str, Any]] = []
        for topic in active_topics:
            if topic.get("status", "active") != "active":
                continue
            tid = str(topic.get("topic_id", "")).strip()
            if not tid:
                continue

            member_articles = articles_by_topic.get(tid, [])
            v_24h = 0
            daily_volume = 0
            daily_counts: dict[str, int] = {}

            for article in member_articles:
                pub_dt = _parse_utc_datetime(
                    article.get("published_at") or article.get("created_at"),
                    now,
                )
                if v24_cutoff <= pub_dt <= now:
                    v_24h += 1
                art_day = pub_dt.date()
                if art_day == target_day:
                    daily_volume += 1
                elif art_day < target_day:
                    day_key = art_day.strftime("%Y-%m-%d")
                    daily_counts[day_key] = daily_counts.get(day_key, 0) + 1

            # Persisted daily snapshots take precedence on historical dates when available.
            for hist_date, hist_vol in persisted_by_topic.get(tid, {}).items():
                daily_counts[hist_date] = hist_vol

            first_seen_day = _parse_utc_datetime(
                topic.get("first_seen_at"), now
            ).date()
            earliest_day = first_seen_day
            if daily_counts:
                earliest_hist_day = min(
                    datetime.strptime(d, "%Y-%m-%d").date()
                    for d in daily_counts
                )
                if earliest_hist_day < earliest_day:
                    earliest_day = earliest_hist_day

            available_days = max(0, (target_day - earliest_day).days)
            k7 = min(7, available_days)
            k14 = min(14, available_days)

            if k7 > 0:
                sum_7 = sum(
                    daily_counts.get(
                        (target_day - timedelta(days=i)).strftime("%Y-%m-%d"), 0
                    )
                    for i in range(1, k7 + 1)
                )
                baseline_7d = round(sum_7 / float(k7), 2)
            else:
                baseline_7d = 0.0

            if k14 > 0:
                sum_14 = sum(
                    daily_counts.get(
                        (target_day - timedelta(days=i)).strftime("%Y-%m-%d"), 0
                    )
                    for i in range(1, k14 + 1)
                )
                baseline_14d = round(sum_14 / float(k14), 2)
            else:
                baseline_14d = 0.0

            growth_rate = round(
                ((v_24h - baseline_7d) / (baseline_7d + 1.0)) * 100.0,
                2,
            )
            is_trending = bool(growth_rate >= 50.0 and v_24h >= 5)

            stats_docs.append(
                {
                    "topic_id": tid,
                    "date": target_date,
                    "v_24h": v_24h,
                    "daily_volume": daily_volume,
                    "baseline_7d": baseline_7d,
                    "baseline_14d": baseline_14d,
                    "growth_rate": growth_rate,
                    "is_trending": is_trending,
                    "created_at": now,
                }
            )

        stats_docs.sort(
            key=lambda d: (
                not d["is_trending"],
                -d["growth_rate"],
                -d["v_24h"],
                d["topic_id"],
            )
        )
        return stats_docs