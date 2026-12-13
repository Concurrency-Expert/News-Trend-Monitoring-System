"""MongoDB persistence repository for articles, topics, metrics, and NLP state."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional, Sequence

import pymongo
from pymongo import UpdateOne
from pymongo.collection import Collection
from pymongo.database import Database

from src.analytics.topic_clusterer import ClusteringResult
from src.api.schemas import TopicDocument, VocabularyStateDocument
from src.database.mongo_client import ensure_analytics_indexes, get_database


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
            articles_updated = int(getattr(article_res, "modified_count", len(article_ops)))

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
