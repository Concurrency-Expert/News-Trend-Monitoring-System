"""Database package exposing MongoDB client, index helpers, and repositories."""

from src.database.mongo_client import (
    COLLECTION_INDEXES,
    MongoClientManager,
    close_mongo_client,
    ensure_all_indexes,
    ensure_indexes,
    get_database,
    get_mongo_client,
    ping_database,
)
from src.database.repository import (
    WINDOW_DAYS_MAP,
    ArticleRepository,
    NewsDatabaseRepository,
    TopicDailyStatsRepository,
    TopicRepository,
)

__all__ = [
    "ArticleRepository",
    "COLLECTION_INDEXES",
    "MongoClientManager",
    "NewsDatabaseRepository",
    "TopicDailyStatsRepository",
    "TopicRepository",
    "WINDOW_DAYS_MAP",
    "close_mongo_client",
    "ensure_all_indexes",
    "ensure_indexes",
    "get_database",
    "get_mongo_client",
    "ping_database",
]
