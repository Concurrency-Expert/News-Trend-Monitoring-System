"""Database package exposing MongoDB singleton client and index helpers."""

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

__all__ = [
    "COLLECTION_INDEXES",
    "MongoClientManager",
    "close_mongo_client",
    "ensure_all_indexes",
    "ensure_indexes",
    "get_database",
    "get_mongo_client",
    "ping_database",
]
