"""Data Access Layer (Repository Pattern) for MongoDB collections and NLP state."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import TYPE_CHECKING, Any, Literal, Optional, Sequence, Union

import pymongo
from pydantic import BaseModel
from pymongo import UpdateOne
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import PyMongoError

from src.api.schemas import (
    PipelineRunDocument,
    TopicDailyStatsDocument,
    TopicDocument,
    TrendWindow,
    VocabularyStateDocument,
)
from src.database.mongo_client import (
    ensure_all_indexes,
    ensure_analytics_indexes,
    ensure_pipeline_run_indexes,
    get_database,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from src.analytics.topic_clusterer import ClusteringResult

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
        window_volume_expr = (
            {"$first": "$v_24h"}
            if window_days == 1
            else {"$sum": {"$ifNull": ["$daily_volume", "$v_24h"]}}
        )

        is_trending_expr: dict[str, Any] = (
            {"$first": "$is_trending"}
            if window == "24h"
            else {"$max": "$is_trending"}
        )

        if window == "24h":
            sort_stage: dict[str, int] = {
                "is_trending": -1,
                "growth_rate": -1,
                "window_volume": -1,
                "topic_id": 1,
            }
        else:
            sort_stage = {
                "is_trending": -1,
                "trending_days": -1,
                "peak_growth_rate": -1,
                "article_count": -1,
                "topic_id": 1,
            }

        pipeline: list[dict[str, Any]] = [
            {"$match": {"date": {"$gte": start_date, "$lte": latest_date}}},
            {"$sort": {"date": -1}},
            {
                "$group": {
                    "_id": "$topic_id",
                    "topic_id": {"$first": "$topic_id"},
                    "date": {"$first": "$date"},
                    "v_24h": {"$first": "$v_24h"},
                    "window_volume": window_volume_expr,
                    "baseline_7d": {"$first": "$baseline_7d"},
                    "baseline_14d": {"$first": "$baseline_14d"},
                    "growth_rate": {"$first": "$growth_rate"},
                    "peak_growth_rate": {"$max": "$growth_rate"},
                    "trending_days": {
                        "$sum": {"$cond": ["$is_trending", 1, 0]}
                    },
                    "is_trending": is_trending_expr,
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
                    "peak_growth_rate": 1,
                    "trending_days": 1,
                    "is_trending": 1,
                }
            },
            {"$sort": sort_stage},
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
                    "daily_volume": 1,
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

    def get_live_pipeline_snapshot(
        self, article_limit: int = 20, run_limit: int = 10
    ) -> dict[str, Any]:
        """Return live Medallion counts, recent DAG runs, and per-article traces."""
        total_articles = self.articles.count_total_articles()
        unassigned_articles = self.articles.count_unassigned_articles()
        clustered_articles = max(0, total_articles - unassigned_articles)
        topic_counts = self.topics.count_topics_by_status()
        active_topics = int(topic_counts.get("active", 0))
        archived_topics = int(topic_counts.get("archived", 0))
        trending_topics = self.daily_stats.count_trending_topics()

        seen_keys: set[str] = set()
        recent_runs: list[dict[str, Any]] = []
        try:
            nlp_state = self.db["nlp_state"].find_one(
                {"state_id": "tfidf_vectorizer"},
                {"_id": 0, "seen_doc_keys": 1},
            )
            if isinstance(nlp_state, dict):
                seen_keys = set(nlp_state.get("seen_doc_keys") or [])
        except (KeyError, PyMongoError):
            seen_keys = set()

        try:
            recent_runs = list(
                self.db["pipeline_runs"]
                .find(
                    {},
                    {
                        "_id": 0,
                        "run_id": 1,
                        "dag_id": 1,
                        "status": 1,
                        "trigger": 1,
                        "started_at": 1,
                        "finished_at": 1,
                        "duration_seconds": 1,
                    },
                )
                .sort([("started_at", pymongo.DESCENDING)])
                .limit(max(1, int(run_limit)))
            )
        except (KeyError, PyMongoError):
            recent_runs = []

        raw_articles = list(
            self.articles.collection.find(
                {},
                {
                    "_id": 0,
                    "url_hash": 1,
                    "title": 1,
                    "source": 1,
                    "url": 1,
                    "published_at": 1,
                    "created_at": 1,
                    "topic_id": 1,
                },
            )
            .sort(
                [
                    ("created_at", pymongo.DESCENDING),
                    ("published_at", pymongo.DESCENDING),
                ]
            )
            .limit(max(1, int(article_limit)))
        )

        topic_ids = sorted(
            {
                str(doc["topic_id"])
                for doc in raw_articles
                if doc.get("topic_id")
            }
        )
        topic_map: dict[str, dict[str, Any]] = {}
        trending_set: set[str] = set()
        if topic_ids:
            for topic in self.topics.collection.find(
                {"topic_id": {"$in": topic_ids}},
                {
                    "_id": 0,
                    "topic_id": 1,
                    "label": 1,
                    "keywords": 1,
                    "trend_score": 1,
                },
            ):
                if topic.get("topic_id"):
                    topic_map[str(topic["topic_id"])] = topic

            latest_date = self.daily_stats.get_latest_stats_date()
            if latest_date:
                for stat in self.daily_stats.collection.find(
                    {"date": latest_date, "topic_id": {"$in": topic_ids}},
                    {"_id": 0, "topic_id": 1, "is_trending": 1},
                ):
                    if stat.get("topic_id") and stat.get("is_trending"):
                        trending_set.add(str(stat["topic_id"]))

        article_traces: list[dict[str, Any]] = []
        for art in raw_articles:
            url_hash = str(art.get("url_hash") or "")
            topic_id = art.get("topic_id")
            if topic_id:
                tid = str(topic_id)
                tinfo = topic_map.get(tid, {})
                stage = "clustered"
                topic_label = tinfo.get("label") or tid
                keywords = list(tinfo.get("keywords") or [])[:5]
                trend_score = round(float(tinfo.get("trend_score") or 0.0), 4)
                is_trending = tid in trending_set
            elif url_hash and url_hash in seen_keys:
                stage = "singleton"
                tid = None
                topic_label = None
                keywords = []
                trend_score = 0.0
                is_trending = False
            else:
                stage = "queued"
                tid = None
                topic_label = None
                keywords = []
                trend_score = 0.0
                is_trending = False

            article_traces.append(
                {
                    "url_hash": url_hash,
                    "title": str(art.get("title") or ""),
                    "source": str(art.get("source") or ""),
                    "url": str(art.get("url") or ""),
                    "published_at": art.get("published_at") or datetime.now(timezone.utc),
                    "stage": stage,
                    "topic_id": tid,
                    "topic_label": topic_label,
                    "keywords": keywords,
                    "trend_score": trend_score,
                    "is_trending": is_trending,
                }
            )

        return {
            "counts": {
                "total_articles": total_articles,
                "clustered_articles": clustered_articles,
                "unassigned_articles": unassigned_articles,
                "active_topics": active_topics,
                "archived_topics": archived_topics,
                "trending_topics": trending_topics,
            },
            "recent_runs": recent_runs,
            "article_traces": article_traces,
            "generated_at": datetime.now(timezone.utc),
        }


class PipelineRunRepository:
    """Repository managing execution telemetry in the `pipeline_runs` collection."""

    def __init__(
        self,
        db: Optional[Database] = None,
        ensure_idx: bool = False,
    ) -> None:
        self.db: Database = db if db is not None else get_database()
        self.collection: Collection = self.db["pipeline_runs"]
        if ensure_idx:
            ensure_pipeline_run_indexes(self.db)

    def record_start(
        self,
        *,
        run_id: str,
        dag_id: str,
        task_id: str,
        trigger: str = "manual",
        started_at: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Insert or update a `running` execution telemetry record."""
        start_dt = started_at or datetime.now(timezone.utc)
        payload = PipelineRunDocument(
            run_id=run_id,
            dag_id=dag_id,
            task_id=task_id,
            trigger=trigger,
            status="running",
            started_at=start_dt,
        ).model_dump()
        try:
            self.collection.update_one(
                {"run_id": run_id},
                {"$set": payload},
                upsert=True,
            )
        except PyMongoError as exc:
            logger.warning("Failed to record pipeline run start (%s): %s", run_id, exc)
        return payload

    def record_finish(
        self,
        *,
        run_id: str,
        status: Literal["success", "failed"],
        finished_at: Optional[datetime] = None,
        duration_seconds: Optional[float] = None,
        metrics: Optional[dict[str, Any]] = None,
        error_message: Optional[str] = None,
    ) -> None:
        """Update execution telemetry upon completion or failure."""
        end_dt = finished_at or datetime.now(timezone.utc)
        update_fields: dict[str, Any] = {
            "status": status,
            "finished_at": end_dt,
            "duration_seconds": (
                round(float(duration_seconds), 2)
                if duration_seconds is not None
                else None
            ),
            "metrics": dict(metrics or {}),
            "error_message": error_message,
        }
        try:
            self.collection.update_one(
                {"run_id": run_id},
                {"$set": update_fields},
                upsert=True,
            )
        except PyMongoError as exc:
            logger.warning("Failed to record pipeline run finish (%s): %s", run_id, exc)

    def get_recent_runs(
        self,
        *,
        dag_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """Return recent pipeline runs ordered newest-first by `started_at`."""
        query: dict[str, Any] = {}
        if dag_id:
            query["dag_id"] = dag_id
        if status:
            query["status"] = status
        cursor = (
            self.collection.find(query, {"_id": 0})
            .sort([("started_at", pymongo.DESCENDING)])
            .limit(max(1, int(limit)))
        )
        return list(cursor)


class NewsRepository:
    """Data-access layer decoupling NLP analytics from raw PyMongo queries."""

    def __init__(
        self,
        db: Optional[Database] = None,
        mongo_client: Optional[pymongo.MongoClient] = None,
        ensure_idx: bool = True,
    ) -> None:
        self.db: Database = db if db is not None else get_database(client=mongo_client)
        self.articles: Collection = self.db["articles"]
        self.topics: Collection = self.db["topics"]
        self.daily_stats: Collection = self.db["topic_daily_stats"]
        self.nlp_state: Collection = self.db["nlp_state"]
        if ensure_idx:
            ensure_analytics_indexes(self.db)

    def get_unassigned_articles(
        self,
        since: Optional[datetime] = None,
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        """Fetch unassigned articles (`topic_id = None`), optionally bounded by `since`."""
        query: dict[str, Any] = {"topic_id": None}
        if since is not None:
            query["published_at"] = {"$gte": since}

        cursor = self.articles.find(query).sort(
            [("published_at", pymongo.ASCENDING), ("url_hash", pymongo.ASCENDING)]
        )
        if limit is not None and limit > 0:
            cursor = cursor.limit(limit)
        return list(cursor)

    def get_active_topics(self) -> list[dict[str, Any]]:
        """Fetch all active topics ordered deterministically by `topic_id`."""
        return list(
            self.topics.find({"status": "active"}, {"_id": 0}).sort(
                "topic_id", pymongo.ASCENDING
            )
        )

    def get_articles_by_topic_ids(
        self,
        topic_ids: Sequence[str],
        since: Optional[datetime] = None,
    ) -> list[dict[str, Any]]:
        """Fetch articles assigned to any of `topic_ids`, optionally bounded by `since`."""
        ids = [tid for tid in topic_ids if tid]
        if not ids:
            return []

        query: dict[str, Any] = {"topic_id": {"$in": ids}}
        if since is not None:
            query["published_at"] = {"$gte": since}

        return list(
            self.articles.find(query).sort([("published_at", pymongo.ASCENDING)])
        )

    def load_vocabulary_state(
        self, state_id: str = "tfidf_vectorizer"
    ) -> Optional[dict[str, Any]]:
        """Load persisted incremental TF-IDF vocabulary state from MongoDB."""
        return self.nlp_state.find_one({"state_id": state_id}, {"_id": 0})

    def save_vocabulary_state(
        self,
        state: dict[str, Any],
        state_id: str = "tfidf_vectorizer",
    ) -> None:
        """Upsert incremental TF-IDF vocabulary state after validation."""
        payload_input = {
            k: v for k, v in state.items() if k not in {"state_id", "updated_at"}
        }
        doc = VocabularyStateDocument(
            state_id=state_id,
            updated_at=datetime.now(timezone.utc),
            **payload_input,
        ).model_dump()
        self.nlp_state.update_one(
            {"state_id": state_id},
            {"$set": doc},
            upsert=True,
        )

    def save_clustering_result(
        self,
        result: ClusteringResult,
        state_id: str = "tfidf_vectorizer",
    ) -> dict[str, int]:
        """Persist article assignments, topic updates/creations, and vocabulary state."""
        article_ops = [
            UpdateOne({"url_hash": key}, {"$set": {"topic_id": topic_id}})
            for key, topic_id in result.article_topic_assignments.items()
        ]
        articles_updated = 0
        if article_ops:
            article_res = self.articles.bulk_write(article_ops, ordered=False)
            articles_updated = int(
                getattr(article_res, "modified_count", len(article_ops))
            )

        topic_ops: list[UpdateOne] = []
        for topic in result.updated_topics:
            topic_fields = {
                "label": topic["label"],
                "keywords": topic["keywords"],
                "centroid_vector": topic["centroid_vector"],
                "status": topic.get("status", "active"),
                "article_count": int(topic["article_count"]),
                "first_seen_at": topic["first_seen_at"],
                "last_updated_at": topic["last_updated_at"],
            }
            topic_ops.append(
                UpdateOne(
                    {"topic_id": topic["topic_id"]},
                    {"$set": topic_fields},
                    upsert=True,
                )
            )

        for topic in result.new_topics:
            validated = TopicDocument(**topic).model_dump()
            topic_ops.append(
                UpdateOne(
                    {"topic_id": validated["topic_id"]},
                    {"$set": validated},
                    upsert=True,
                )
            )

        if topic_ops:
            self.topics.bulk_write(topic_ops, ordered=False)

        self.save_vocabulary_state(result.vocabulary_state, state_id=state_id)

        return {
            "articles_updated": articles_updated,
            "topics_updated": len(result.updated_topics),
            "topics_created": len(result.new_topics),
        }

    def replace_active_topic_centroids(
        self,
        rebuilt_topics: Sequence[dict[str, Any]],
        vocab_state: dict[str, Any],
        state_id: str = "tfidf_vectorizer",
    ) -> int:
        """Persist rebuilt centroids/keywords and reset vocabulary state atomically per run."""
        ops = [
            UpdateOne(
                {"topic_id": topic["topic_id"]},
                {
                    "$set": {
                        "centroid_vector": topic["centroid_vector"],
                        "keywords": topic["keywords"],
                        "label": topic["label"],
                    }
                },
            )
            for topic in rebuilt_topics
        ]
        if ops:
            self.topics.bulk_write(ops, ordered=False)
        self.save_vocabulary_state(vocab_state, state_id=state_id)
        return len(ops)

    def update_topic_metrics(
        self, metric_updates: Sequence[dict[str, Any]]
    ) -> int:
        """Bulk-update trend score, velocity, and portal diversity on topics."""
        ops = [
            UpdateOne(
                {"topic_id": metric["topic_id"]},
                {
                    "$set": {
                        "trend_score": float(metric["trend_score"]),
                        "velocity": float(metric["velocity"]),
                        "portal_count": int(metric["portal_count"]),
                        "portals": list(metric["portals"]),
                    }
                },
            )
            for metric in metric_updates
        ]
        if not ops:
            return 0
        self.topics.bulk_write(ops, ordered=False)
        return len(ops)

    def get_daily_stats_for_topics(
        self,
        topic_ids: Sequence[str],
        since_date: Optional[str] = None,
        before_date: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Fetch persisted `topic_daily_stats` rows for `topic_ids` within a date range."""
        ids = [tid for tid in topic_ids if tid]
        if not ids:
            return []

        query: dict[str, Any] = {"topic_id": {"$in": ids}}
        date_filter: dict[str, str] = {}
        if since_date is not None:
            date_filter["$gte"] = since_date
        if before_date is not None:
            date_filter["$lt"] = before_date
        if date_filter:
            query["date"] = date_filter

        return list(
            self.daily_stats.find(query, {"_id": 0}).sort(
                [("date", pymongo.ASCENDING), ("topic_id", pymongo.ASCENDING)]
            )
        )

    def upsert_daily_stats(
        self,
        stats: Sequence[Union[dict[str, Any], TopicDailyStatsDocument]],
    ) -> int:
        """Validate and idempotently upsert Gold-layer `topic_daily_stats` documents."""
        if not stats:
            return 0
        ops: list[UpdateOne] = []
        for item in stats:
            doc = (
                item
                if isinstance(item, TopicDailyStatsDocument)
                else TopicDailyStatsDocument(**item)
            )
            payload = doc.model_dump()
            ops.append(
                UpdateOne(
                    {
                        "topic_id": payload["topic_id"],
                        "date": payload["date"],
                    },
                    {"$set": payload},
                    upsert=True,
                )
            )
        res = self.daily_stats.bulk_write(ops, ordered=False)
        upserted = int(getattr(res, "upserted_count", 0))
        modified = int(getattr(res, "modified_count", 0))
        return upserted + modified if (upserted or modified) else len(ops)

    def archive_stale_topics(self, cutoff_time: datetime) -> int:
        """Mark active topics older than `cutoff_time` as `archived`."""
        res = self.topics.update_many(
            {"status": "active", "last_updated_at": {"$lt": cutoff_time}},
            {"$set": {"status": "archived"}},
        )
        return int(getattr(res, "modified_count", 0))

    def get_trending_topics(
        self,
        limit: int = 10,
        status: Optional[str] = "active",
        include_vectors: bool = False,
    ) -> list[dict[str, Any]]:
        """Query trending topics sorted by `trend_score`, volume, and recency."""
        query: dict[str, Any] = {"status": status} if status else {}
        projection: dict[str, int] = {"_id": 0}
        if not include_vectors:
            projection["centroid_vector"] = 0

        cursor = (
            self.topics.find(query, projection)
            .sort(
                [
                    ("trend_score", pymongo.DESCENDING),
                    ("article_count", pymongo.DESCENDING),
                    ("last_updated_at", pymongo.DESCENDING),
                ]
            )
            .limit(max(1, int(limit)))
        )
        return list(cursor)