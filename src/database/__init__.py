"""Database package exposing MongoDB client, index helpers, and repositories."""

from src.database.mongo_client import (
    COLLECTION_INDEXES,
    MongoClientManager,
    close_mongo_client,
    ensure_all_indexes,
    ensure_analytics_indexes,
    ensure_indexes,
    ensure_pipeline_run_indexes,
    get_database,
    get_mongo_client,
    ping_database,
)
from src.database.repository import (
    WINDOW_DAYS_MAP,
    ArticleRepository,
    NewsDatabaseRepository,
    NewsRepository,
    PipelineRunRepository,
    TopicDailyStatsRepository,
    TopicRepository,
)

__all__ = [
    "ArticleRepository",
    "COLLECTION_INDEXES",
    "MongoClientManager",
    "NewsDatabaseRepository",
    "NewsRepository",
    "PipelineRunRepository",
    "TopicDailyStatsRepository",
    "TopicRepository",
    "WINDOW_DAYS_MAP",
    "close_mongo_client",
    "ensure_all_indexes",
    "ensure_analytics_indexes",
    "ensure_indexes",
    "ensure_pipeline_run_indexes",
    "get_database",
    "get_mongo_client",
    "ping_database",
]