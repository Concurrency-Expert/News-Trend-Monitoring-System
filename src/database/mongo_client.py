"""Thread-safe MongoDB Singleton client and collection index management."""

import logging
import threading
from typing import Any, Optional

import pymongo
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import PyMongoError

from config.settings import settings

logger = logging.getLogger(__name__)

IndexSpec = tuple[list[tuple[str, int]], dict[str, Any]]

COLLECTION_INDEXES: dict[str, list[IndexSpec]] = {
    "articles": [
        ([("url_hash", pymongo.ASCENDING)], {"unique": True}),
        ([("published_at", pymongo.DESCENDING)], {}),
        ([("topic_id", pymongo.ASCENDING)], {}),
        (
            [("topic_id", pymongo.ASCENDING), ("published_at", pymongo.DESCENDING)],
            {},
        ),
    ],
    "topics": [
        ([("topic_id", pymongo.ASCENDING)], {"unique": True}),
        ([("status", pymongo.ASCENDING)], {}),
        ([("last_updated_at", pymongo.DESCENDING)], {}),
    ],
    "topic_daily_stats": [
        (
            [("topic_id", pymongo.ASCENDING), ("date", pymongo.ASCENDING)],
            {"unique": True},
        ),
        ([("date", pymongo.DESCENDING)], {}),
        ([("is_trending", pymongo.ASCENDING)], {}),
    ],
}


class MongoClientManager:
    """Thread-safe singleton holder for the shared PyMongo client."""

    _lock = threading.Lock()
    _client: Optional[pymongo.MongoClient] = None
    _uri: Optional[str] = None

    @classmethod
    def get_client(cls) -> pymongo.MongoClient:
        """Return the shared MongoClient instance, creating it on first access."""
        target_uri = settings.MONGO_URI
        if cls._client is None or cls._uri != target_uri:
            with cls._lock:
                if cls._client is None or cls._uri != target_uri:
                    if cls._client is not None:
                        cls._client.close()
                    cls._client = pymongo.MongoClient(
                        target_uri,
                        maxPoolSize=50,
                        serverSelectionTimeoutMS=5000,
                    )
                    cls._uri = target_uri
        return cls._client

    @classmethod
    def close_client(cls) -> None:
        """Close the active MongoClient singleton and reset internal state."""
        with cls._lock:
            if cls._client is not None:
                cls._client.close()
                cls._client = None
                cls._uri = None


def get_mongo_client() -> pymongo.MongoClient:
    """Return the singleton PyMongo client."""
    return MongoClientManager.get_client()


def close_mongo_client() -> None:
    """Close and reset the singleton PyMongo client."""
    MongoClientManager.close_client()


def get_database(client: Optional[pymongo.MongoClient] = None) -> Database:
    """Return the configured MongoDB database instance."""
    cli = client if client is not None else get_mongo_client()
    return cli[settings.MONGO_DB_NAME]


def ping_database(client: Optional[pymongo.MongoClient] = None) -> bool:
    """Verify MongoDB server reachability via an admin ping command."""
    cli = client if client is not None else get_mongo_client()
    try:
        cli.admin.command("ping")
        return True
    except PyMongoError as exc:
        logger.warning("MongoDB ping failed: %s", exc)
        return False


def ensure_indexes(collection: Collection) -> None:
    """Create or verify required indexes for a known collection."""
    col_name = getattr(collection, "name", None)
    specs = COLLECTION_INDEXES.get(col_name) if isinstance(col_name, str) else None
    if not specs:
        return

    try:
        for keys, kwargs in specs:
            collection.create_index(keys, **kwargs)
        logger.info("MongoDB indexes verified for collection '%s'.", col_name)
    except PyMongoError as exc:
        logger.warning(
            "Failed to create/verify indexes for '%s': %s", col_name, exc
        )


def ensure_all_indexes(db: Optional[Database] = None) -> None:
    """Create or verify required indexes across articles, topics, and topic_daily_stats."""
    target_db = db if db is not None else get_database()
    for collection_name in COLLECTION_INDEXES:
        ensure_indexes(target_db[collection_name])


def ensure_analytics_indexes(db: Database) -> None:
    """Create or verify indexes required across articles, topics, daily stats, and nlp_state."""
    try:
        articles_col = db["articles"]
        for keys, kwargs in COLLECTION_INDEXES["articles"]:
            articles_col.create_index(keys, **kwargs)

        topics_col = db["topics"]
        for keys, kwargs in COLLECTION_INDEXES["topics"]:
            topics_col.create_index(keys, **kwargs)
        topics_col.create_index([("trend_score", pymongo.DESCENDING)])

        stats_col = db["topic_daily_stats"]
        for keys, kwargs in COLLECTION_INDEXES["topic_daily_stats"]:
            stats_col.create_index(keys, **kwargs)

        db["nlp_state"].create_index("state_id", unique=True)
        logger.info("MongoDB analytics indexes verified successfully.")
    except PyMongoError as exc:
        logger.warning("Failed to create/verify analytics indexes: %s", exc)


def ensure_pipeline_run_indexes(db: Database) -> None:
    """Create or verify indexes required for the `pipeline_runs` telemetry collection."""
    try:
        runs_col = db["pipeline_runs"]
        runs_col.create_index("run_id", unique=True)
        runs_col.create_index(
            [("dag_id", pymongo.ASCENDING), ("started_at", pymongo.DESCENDING)]
        )
        runs_col.create_index([("started_at", pymongo.DESCENDING)])
        runs_col.create_index([("status", pymongo.ASCENDING)])
        logger.info("MongoDB pipeline_runs indexes verified successfully.")
    except PyMongoError as exc:
        logger.warning("Failed to create/verify pipeline_runs indexes: %s", exc)