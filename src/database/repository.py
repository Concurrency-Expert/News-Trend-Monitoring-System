"""Data Access Layer (Repository Pattern) for MongoDB collections."""

from datetime import datetime, timedelta
from typing import Any, Optional, Sequence, Union

import pymongo
from pydantic import BaseModel
from pymongo.collection import Collection
from pymongo.database import Database

from src.api.schemas import (
    TopicDailyStatsDocument,
    TopicDocument,
    TrendWindow,
)
from src.database.mongo_client import ensure_all_indexes, get_database

WINDOW_DAYS_MAP: dict[TrendWindow, int] = {
    "24h": 1,
    "7d": 7,
    "14d": 14,
}


def _to_document_dict(item: Union[dict[str, Any], BaseModel]) -> dict[str, Any]:
    """Convert a Pydantic model or dict into a mutable dict without `_id`."""
    raw = item.model_dump() if isinstance(item, BaseModel) else dict(item)
    raw.pop("_id", None)
    return raw


class ArticleRepository:
    """Repository managing the Bronze `articles` collection."""

    def __init__(self, db: Database) -> None:
        self.collection: Collection = db["articles"]

    def get_unassigned_articles(
        self, limit: Optional[int] = None
    ) -> list[dict[str, Any]]:
        """Return articles whose `topic_id` is None, ordered chronologically."""
        cursor = self.collection.find(
            {"topic_id": None},
            {"_id": 0},
        ).sort(
            [
                ("published_at", pymongo.ASCENDING),
                ("url_hash", pymongo.ASCENDING),
            ]
        )
        if limit is not None and limit > 0:
            cursor = cursor.limit(limit)
        return list(cursor)

    def assign_topics_bulk(self, assignments: dict[str, str]) -> int:
        """Bulk-assign `topic_id` to articles keyed by `url_hash`."""
        if not assignments:
            return 0
        operations = [
            pymongo.UpdateOne(
                {"url_hash": url_hash},
                {"$set": {"topic_id": topic_id}},
            )
            for url_hash, topic_id in assignments.items()
        ]
        result = self.collection.bulk_write(operations, ordered=False)
        return int(result.modified_count)

    def get_articles_by_topic(
        self, topic_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Return articles belonging to a topic ordered newest-first."""
        cursor = (
            self.collection.find({"topic_id": topic_id}, {"_id": 0})
            .sort([("published_at", pymongo.DESCENDING)])
            .limit(max(1, limit))
        )
        return list(cursor)

    def count_total_articles(self) -> int:
        """Return total number of stored articles."""
        return int(self.collection.count_documents({}))

    def count_unassigned_articles(self) -> int:
        """Return count of articles waiting for topic clustering."""
        return int(self.collection.count_documents({"topic_id": None}))

    def count_articles_by_source(self) -> dict[str, int]:
        """Aggregate article counts grouped by news portal `source`."""
        pipeline = [
            {"$group": {"_id": "$source", "count": {"$sum": 1}}},
            {"$sort": {"count": -1, "_id": 1}},
        ]
        rows = self.collection.aggregate(pipeline)
        return {
            str(row["_id"]): int(row["count"])
            for row in rows
            if row.get("_id") is not None
        }


class TopicRepository:
    """Repository managing the Silver `topics` collection."""

    def __init__(self, db: Database) -> None:
        self.collection: Collection = db["topics"]

    def get_active_topics(self) -> list[dict[str, Any]]:
        """Return all topics with status `active`."""
        return self.get_all_topics(status="active")

    def get_all_topics(
        self, status: Optional[str] = None
    ) -> list[dict[str, Any]]:
        """Return topics optionally filtered by status."""
        query: dict[str, Any] = {"status": status} if status is not None else {}
        cursor = self.collection.find(query, {"_id": 0}).sort(
            [
                ("last_updated_at", pymongo.DESCENDING),
                ("topic_id", pymongo.ASCENDING),
            ]
        )
        return list(cursor)

    def get_topic_by_id(self, topic_id: str) -> Optional[dict[str, Any]]:
        """Return a single topic document by `topic_id`, or None if absent."""
        return self.collection.find_one({"topic_id": topic_id}, {"_id": 0})

    def upsert_topics(
        self, topics: Sequence[Union[dict[str, Any], TopicDocument]]
    ) -> int:
        """Idempotently insert or update topic documents keyed by `topic_id`."""
        if not topics:
            return 0
        operations = []
        for item in topics:
            payload = _to_document_dict(item)
            operations.append(
                pymongo.UpdateOne(
                    {"topic_id": payload["topic_id"]},
                    {"$set": payload},
                    upsert=True,
                )
            )
        result = self.collection.bulk_write(operations, ordered=False)
        return int(result.upserted_count + result.modified_count)

    def archive_stale_topics(self, cutoff_date: datetime) -> int:
        """Mark active topics with no updates since `cutoff_date` as archived."""
        result = self.collection.update_many(
            {
                "status": "active",
                "last_updated_at": {"$lte": cutoff_date},
            },
            {"$set": {"status": "archived"}},
        )
        return int(result.modified_count)

    def count_topics_by_status(self) -> dict[str, int]:
        """Return counts of topics grouped by status (`active`, `archived`)."""
        counts: dict[str, int] = {"active": 0, "archived": 0}
        pipeline = [{"$group": {"_id": "$status", "count": {"$sum": 1}}}]
        for row in self.collection.aggregate(pipeline):
            status_key = row.get("_id")
            if status_key is not None:
                counts[str(status_key)] = int(row["count"])
        return counts


class TopicDailyStatsRepository:
    """Repository managing the Gold `topic_daily_stats` collection."""

    def __init__(self, db: Database) -> None:
        self.collection: Collection = db["topic_daily_stats"]

    def upsert_daily_stats(
        self, stats: Sequence[Union[dict[str, Any], TopicDailyStatsDocument]]
    ) -> int:
        """Idempotently upsert daily topic metrics keyed by `(topic_id, date)`."""
        if not stats:
            return 0
        operations = []
        for item in stats:
            payload = _to_document_dict(item)
            operations.append(
                pymongo.UpdateOne(
                    {
                        "topic_id": payload["topic_id"],
                        "date": payload["date"],
                    },
                    {"$set": payload},
                    upsert=True,
                )
            )
        result = self.collection.bulk_write(operations, ordered=False)
        return int(result.upserted_count + result.modified_count)

    def get_latest_stats_date(self) -> Optional[str]:
        """Return the most recent `date` string (YYYY-MM-DD) in daily stats."""
        doc = self.collection.find_one(
            {},
            {"_id": 0, "date": 1},
            sort=[("date", pymongo.DESCENDING)],
        )
        return str(doc["date"]) if doc and doc.get("date") else None

    def count_trending_topics(self, date: Optional[str] = None) -> int:
        """Return number of trending topics for `date` (defaults to latest date)."""
        target_date = date or self.get_latest_stats_date()
        if target_date is None:
            return 0
        return int(
            self.collection.count_documents(
                {"date": target_date, "is_trending": True}
            )
        )

    def get_trends(
        self, window: TrendWindow = "24h", limit: int = 20
    ) -> list[dict[str, Any]]:
        """Return ranked topic trends joined with topic metadata for a time window."""
        if window not in WINDOW_DAYS_MAP:
            raise ValueError(f"Unsupported trend window: {window}")

        latest_date = self.get_latest_stats_date()
        if latest_date is None:
            return []

        window_days = WINDOW_DAYS_MAP[window]
        anchor_dt = datetime.strptime(latest_date, "%Y-%m-%d")
        start_date = (anchor_dt - timedelta(days=window_days - 1)).strftime(
            "%Y-%m-%d"
        )

        pipeline: list[dict[str, Any]] = [
            {"$match": {"date": {"$gte": start_date, "$lte": latest_date}}},
            {"$sort": {"date": -1}},
            {
                "$group": {
                    "_id": "$topic_id",
                    "topic_id": {"$first": "$topic_id"},
                    "date": {"$first": "$date"},
                    "v_24h": {"$first": "$v_24h"},
                    "window_volume": {"$sum": "$v_24h"},
                    "baseline_7d": {"$first": "$baseline_7d"},
                    "baseline_14d": {"$first": "$baseline_14d"},
                    "growth_rate": {"$first": "$growth_rate"},
                    "is_trending": {"$first": "$is_trending"},
                }
            },
            {
                "$lookup": {
                    "from": "topics",
                    "localField": "topic_id",
                    "foreignField": "topic_id",
                    "as": "topic_info",
                }
            },
            {
                "$unwind": {
                    "path": "$topic_info",
                    "preserveNullAndEmptyArrays": True,
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "topic_id": 1,
                    "label": {"$ifNull": ["$topic_info.label", "$topic_id"]},
                    "keywords": {"$ifNull": ["$topic_info.keywords", []]},
                    "status": {"$ifNull": ["$topic_info.status", "active"]},
                    "article_count": {
                        "$ifNull": [
                            "$topic_info.article_count",
                            "$window_volume",
                        ]
                    },
                    "last_updated_at": "$topic_info.last_updated_at",
                    "date": 1,
                    "v_24h": 1,
                    "window_volume": 1,
                    "baseline_7d": 1,
                    "baseline_14d": 1,
                    "growth_rate": 1,
                    "is_trending": 1,
                }
            },
            {
                "$sort": {
                    "is_trending": -1,
                    "growth_rate": -1,
                    "window_volume": -1,
                    "topic_id": 1,
                }
            },
            {"$limit": max(1, limit)},
        ]
        return list(self.collection.aggregate(pipeline))

    def get_topic_history(
        self, topic_id: str, days: int = 14
    ) -> list[dict[str, Any]]:
        """Return chronological daily metrics for a topic up to `days` entries."""
        cursor = (
            self.collection.find(
                {"topic_id": topic_id},
                {
                    "_id": 0,
                    "date": 1,
                    "v_24h": 1,
                    "baseline_7d": 1,
                    "baseline_14d": 1,
                    "growth_rate": 1,
                    "is_trending": 1,
                },
            )
            .sort([("date", pymongo.DESCENDING)])
            .limit(max(1, days))
        )
        rows = list(cursor)
        rows.reverse()
        return rows


class NewsDatabaseRepository:
    """Unified facade exposing Bronze, Silver, and Gold collection repositories."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db: Database = db if db is not None else get_database()
        self.articles = ArticleRepository(self.db)
        self.topics = TopicRepository(self.db)
        self.daily_stats = TopicDailyStatsRepository(self.db)

    def ensure_indexes(self) -> None:
        """Ensure required indexes exist across all managed collections."""
        ensure_all_indexes(self.db)
