"""Unit and integration tests for Pydantic schemas, MongoDB DAL, and FastAPI routes."""

import asyncio
from datetime import datetime, timezone
import json
from typing import Any, Optional
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from pydantic import ValidationError
import pymongo
from pymongo.errors import PyMongoError
import pytest

from src.api.main import create_app, lifespan
from src.api.routes import get_repository
from src.api.schemas import (
    ArticleDocument,
    HealthResponse,
    PipelineLiveResponse,
    StatsSummaryResponse,
    TopicArticlesResponse,
    TopicDailyStatsDocument,
    TopicDocument,
    TopicHistoryResponse,
    TrendsResponse,
)
from src.database.mongo_client import (
    COLLECTION_INDEXES,
    close_mongo_client,
    ensure_all_indexes,
    ensure_indexes,
    get_database,
    get_mongo_client,
    ping_database,
)
from src.database.repository import NewsDatabaseRepository


class _AsgiResponse:
    """Minimal HTTP response container for ASGI test calls."""

    def __init__(self, status_code: int, body: bytes) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> Any:
        return json.loads(self._body.decode("utf-8"))


def asgi_get(
    app: FastAPI, path: str, query_string: str = ""
) -> _AsgiResponse:
    """Execute an in-process ASGI GET request against a FastAPI app."""

    async def _call() -> _AsgiResponse:
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("utf-8"),
            "query_string": query_string.encode("utf-8"),
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }
        messages: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            messages.append(message)

        await app(scope, receive, send)
        status_code = int(messages[0]["status"])
        body = b"".join(
            msg.get("body", b"")
            for msg in messages
            if msg["type"] == "http.response.body"
        )
        return _AsgiResponse(status_code=status_code, body=body)

    return asyncio.run(_call())


def _build_mock_db() -> tuple[MagicMock, dict[str, MagicMock]]:
    """Create a mock PyMongo Database exposing mocked collections."""
    collections = {}
    for name in ("articles", "topics", "topic_daily_stats"):
        col = MagicMock()
        col.name = name
        collections[name] = col

    mock_db = MagicMock()
    mock_db.__getitem__.side_effect = collections.__getitem__
    return mock_db, collections


# ---------------------------------------------------------------------------
# 1. Pydantic Schema Tests
# ---------------------------------------------------------------------------


def test_article_document_valid_and_defaults() -> None:
    now = datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)
    doc = ArticleDocument(
        url_hash="a" * 64,
        title="Subsidi Energi Ditetapkan",
        clean_text="Pemerintah merilis skema subsidi baru.",
        url="https://news.example.id/1",
        source="kompas",
        published_at=now,
    )
    assert doc.topic_id is None
    assert doc.created_at.tzinfo is not None


def test_topic_document_validation() -> None:
    now = datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)
    topic = TopicDocument(
        topic_id="topik_20261102_001",
        label="Subsidi Energi",
        keywords=["subsidi", "energi"],
        centroid_vector=[0.1, 0.9],
        status="active",
        article_count=12,
        first_seen_at=now,
        last_updated_at=now,
    )
    assert topic.status == "active"

    with pytest.raises(ValidationError):
        TopicDocument(
            topic_id="topik_1",
            label="Invalid Status",
            status="deleted",  # type: ignore[arg-type]
            first_seen_at=now,
            last_updated_at=now,
        )


@pytest.mark.parametrize("bad_date", ["2026-99-99", "02-11-2026", "2026/11/02"])
def test_topic_daily_stats_rejects_invalid_date(bad_date: str) -> None:
    with pytest.raises(ValidationError):
        TopicDailyStatsDocument(
            topic_id="topik_20261102_001",
            date=bad_date,
            v_24h=5,
            growth_rate=120.0,
            is_trending=True,
        )


def test_topic_daily_stats_valid() -> None:
    stat = TopicDailyStatsDocument(
        topic_id="topik_20261102_001",
        date="2026-11-02",
        v_24h=14,
        baseline_7d=4.28,
        baseline_14d=3.10,
        growth_rate=184.09,
        is_trending=True,
    )
    assert stat.v_24h == 14
    assert stat.is_trending is True


# ---------------------------------------------------------------------------
# 2. MongoDB Singleton Client & Indexing Tests
# ---------------------------------------------------------------------------


def test_mongo_client_singleton_and_close() -> None:
    close_mongo_client()
    with patch("src.database.mongo_client.pymongo.MongoClient") as mock_cls:
        mock_instance_1 = MagicMock()
        mock_instance_2 = MagicMock()
        mock_cls.side_effect = [mock_instance_1, mock_instance_2]

        c1 = get_mongo_client()
        c2 = get_mongo_client()
        assert c1 is c2
        assert mock_cls.call_count == 1

        close_mongo_client()
        mock_instance_1.close.assert_called_once()

        c3 = get_mongo_client()
        assert c3 is mock_instance_2
        close_mongo_client()


def test_get_database_uses_injected_client() -> None:
    injected = MagicMock()
    db = get_database(client=injected)
    injected.__getitem__.assert_called_once()
    assert db is injected.__getitem__.return_value


def test_ensure_indexes_and_ensure_all_indexes() -> None:
    mock_db, collections = _build_mock_db()
    ensure_all_indexes(mock_db)

    for name, expected_specs in COLLECTION_INDEXES.items():
        assert collections[name].create_index.call_count == len(expected_specs)

    # Verify compound unique index on topic_daily_stats
    stats_calls = collections["topic_daily_stats"].create_index.call_args_list
    assert any(
        call.args[0] == [("topic_id", pymongo.ASCENDING), ("date", pymongo.ASCENDING)]
        and call.kwargs.get("unique") is True
        for call in stats_calls
    )

    # Unknown collection name is safely a no-op
    unknown_col = MagicMock()
    unknown_col.name = "other"
    ensure_indexes(unknown_col)
    unknown_col.create_index.assert_not_called()


def test_ping_database_success_and_failure() -> None:
    ok_client = MagicMock()
    assert ping_database(client=ok_client) is True
    ok_client.admin.command.assert_called_once_with("ping")

    bad_client = MagicMock()
    bad_client.admin.command.side_effect = PyMongoError("connection refused")
    assert ping_database(client=bad_client) is False


# ---------------------------------------------------------------------------
# 3. Repository (DAL) Tests
# ---------------------------------------------------------------------------


def test_article_repository_operations() -> None:
    mock_db, collections = _build_mock_db()
    repo = NewsDatabaseRepository(db=mock_db)

    # Unassigned articles with limit
    cursor = MagicMock()
    cursor.sort.return_value = cursor
    cursor.limit.return_value = [{"url_hash": "h1"}]
    collections["articles"].find.return_value = cursor
    assert repo.articles.get_unassigned_articles(limit=10) == [{"url_hash": "h1"}]
    collections["articles"].find.assert_called_with({"topic_id": None}, {"_id": 0})
    cursor.limit.assert_called_once_with(10)

    # Bulk assign
    assert repo.articles.assign_topics_bulk({}) == 0
    bulk_result = MagicMock(modified_count=2)
    collections["articles"].bulk_write.return_value = bulk_result
    assert repo.articles.assign_topics_bulk({"h1": "t1", "h2": "t1"}) == 2

    # Source aggregation
    collections["articles"].aggregate.return_value = [
        {"_id": "kompas", "count": 7},
        {"_id": "cnbc", "count": 3},
    ]
    assert repo.articles.count_articles_by_source() == {"kompas": 7, "cnbc": 3}


def test_topic_repository_upsert_and_archive() -> None:
    mock_db, collections = _build_mock_db()
    repo = NewsDatabaseRepository(db=mock_db)
    now = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)

    topic_doc = TopicDocument(
        topic_id="topik_20261102_001",
        label="Subsidi Energi",
        keywords=["subsidi", "energi"],
        centroid_vector=[0.1, 0.2],
        first_seen_at=now,
        last_updated_at=now,
    )
    bulk_res = MagicMock(upserted_count=1, modified_count=0)
    collections["topics"].bulk_write.return_value = bulk_res
    assert repo.topics.upsert_topics([topic_doc]) == 1
    assert repo.topics.upsert_topics([]) == 0

    archive_res = MagicMock(modified_count=4)
    collections["topics"].update_many.return_value = archive_res
    assert repo.topics.archive_stale_topics(now) == 4
    collections["topics"].update_many.assert_called_once_with(
        {"status": "active", "last_updated_at": {"$lte": now}},
        {"$set": {"status": "archived"}},
    )

    collections["topics"].aggregate.return_value = [
        {"_id": "active", "count": 5},
        {"_id": "archived", "count": 2},
    ]
    assert repo.topics.count_topics_by_status() == {"active": 5, "archived": 2}


def test_daily_stats_repository_trends_and_history() -> None:
    mock_db, collections = _build_mock_db()
    repo = NewsDatabaseRepository(db=mock_db)

    stat_doc = TopicDailyStatsDocument(
        topic_id="topik_20261102_001",
        date="2026-11-02",
        v_24h=14,
        baseline_7d=4.28,
        baseline_14d=3.10,
        growth_rate=184.09,
        is_trending=True,
    )
    bulk_res = MagicMock(upserted_count=0, modified_count=1)
    collections["topic_daily_stats"].bulk_write.return_value = bulk_res
    assert repo.daily_stats.upsert_daily_stats([stat_doc]) == 1

    # Empty collection returns []
    collections["topic_daily_stats"].find_one.return_value = None
    assert repo.daily_stats.get_trends(window="24h") == []
    assert repo.daily_stats.count_trending_topics() == 0

    # 14d window computes 13-day lookback from latest date
    collections["topic_daily_stats"].find_one.return_value = {"date": "2026-11-14"}
    collections["topic_daily_stats"].aggregate.return_value = [
        {"topic_id": "topik_20261102_001"}
    ]
    trends = repo.daily_stats.get_trends(window="14d", limit=15)
    assert trends == [{"topic_id": "topik_20261102_001"}]
    pipeline = collections["topic_daily_stats"].aggregate.call_args[0][0]
    assert pipeline[0]["$match"]["date"] == {
        "$gte": "2026-11-01",
        "$lte": "2026-11-14",
    }
    group_stage = next(s["$group"] for s in pipeline if "$group" in s)
    sort_stage = next(s["$sort"] for s in pipeline if "$sort" in s and "is_trending" in s["$sort"])
    assert group_stage["is_trending"] == {"$max": "$is_trending"}
    assert group_stage["peak_growth_rate"] == {"$max": "$growth_rate"}
    assert "trending_days" in group_stage
    assert list(sort_stage.keys()) == [
        "is_trending",
        "trending_days",
        "peak_growth_rate",
        "article_count",
        "topic_id",
    ]

    # 24h uses latest is_trending ($first) while 7d and 14d share the same unified sort order
    repo.daily_stats.get_trends(window="24h", limit=10)
    p24 = collections["topic_daily_stats"].aggregate.call_args[0][0]
    assert next(s["$group"] for s in p24 if "$group" in s)["is_trending"] == {"$first": "$is_trending"}

    repo.daily_stats.get_trends(window="7d", limit=10)
    p7 = collections["topic_daily_stats"].aggregate.call_args[0][0]
    s7 = next(s["$sort"] for s in p7 if "$sort" in s and "is_trending" in s["$sort"])
    assert list(s7.keys()) == list(sort_stage.keys())

    with pytest.raises(ValueError):
        repo.daily_stats.get_trends(window="30d")  # type: ignore[arg-type]

    # History reverses descending DB results to chronological ascending
    hist_cursor = MagicMock()
    hist_cursor.sort.return_value = hist_cursor
    hist_cursor.limit.return_value = [
        {"date": "2026-11-02", "v_24h": 14},
        {"date": "2026-11-01", "v_24h": 5},
    ]
    collections["topic_daily_stats"].find.return_value = hist_cursor
    assert repo.daily_stats.get_topic_history("topik_20261102_001", days=14) == [
        {"date": "2026-11-01", "v_24h": 5},
        {"date": "2026-11-02", "v_24h": 14},
    ]


# ---------------------------------------------------------------------------
# 4. FastAPI Endpoints & Lifespan Tests
# ---------------------------------------------------------------------------


def _build_api_test_app(mock_repo: Optional[MagicMock] = None) -> FastAPI:
    app = create_app()
    if mock_repo is not None:
        app.dependency_overrides[get_repository] = lambda: mock_repo
    return app


def test_lifespan_initializes_and_closes_mongo() -> None:
    app = create_app()
    with (
        patch("src.api.main.ensure_all_indexes") as mock_ensure,
        patch("src.api.main.close_mongo_client") as mock_close,
    ):

        async def _run_lifespan() -> None:
            async with lifespan(app):
                mock_ensure.assert_called_once()
                mock_close.assert_not_called()
            mock_close.assert_called_once()

        asyncio.run(_run_lifespan())


def test_health_endpoint_ok_and_degraded() -> None:
    app = _build_api_test_app()
    with patch("src.api.main.ping_database", return_value=True):
        res = asgi_get(app, "/health")
        assert res.status_code == 200
        payload = HealthResponse(**res.json())
        assert payload.status == "ok"
        assert payload.database == "connected"

    with patch("src.api.main.ping_database", return_value=False):
        res = asgi_get(app, "/health")
        assert res.status_code == 200
        payload = HealthResponse(**res.json())
        assert payload.status == "degraded"
        assert payload.database == "disconnected"


@pytest.mark.parametrize("window", ["24h", "7d", "14d"])
def test_get_trends_endpoint_windows(window: str) -> None:
    now = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
    mock_repo = MagicMock()
    mock_repo.daily_stats.get_trends.return_value = [
        {
            "topic_id": "topik_20261102_001",
            "label": "Subsidi Energi",
            "keywords": ["subsidi", "energi"],
            "status": "active",
            "article_count": 28,
            "date": "2026-11-02",
            "v_24h": 14,
            "window_volume": 28 if window != "24h" else 14,
            "baseline_7d": 4.28,
            "baseline_14d": 3.10,
            "growth_rate": 184.09,
            "is_trending": True,
            "last_updated_at": now,
        }
    ]
    app = _build_api_test_app(mock_repo)

    res = asgi_get(app, "/api/trends", f"window={window}&limit=10")
    assert res.status_code == 200
    parsed = TrendsResponse(**res.json())
    assert parsed.window == window
    assert parsed.total == 1
    assert parsed.items[0].topic_id == "topik_20261102_001"
    mock_repo.daily_stats.get_trends.assert_called_once_with(
        window=window, limit=10
    )


def test_get_trends_invalid_params_returns_422() -> None:
    app = _build_api_test_app(MagicMock())
    assert asgi_get(app, "/api/trends", "window=30d").status_code == 422
    assert asgi_get(app, "/api/trends", "limit=0").status_code == 422


def test_get_topic_articles_success_and_404() -> None:
    now = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
    mock_repo = MagicMock()
    mock_repo.topics.get_topic_by_id.return_value = {
        "topic_id": "topik_20261102_001",
        "label": "Subsidi Energi",
    }
    mock_repo.articles.get_articles_by_topic.return_value = [
        {
            "url_hash": "hash1",
            "title": "Berita Pertama",
            "url": "https://kompas.com/1",
            "source": "kompas",
            "published_at": now,
            "topic_id": "topik_20261102_001",
        }
    ]
    app = _build_api_test_app(mock_repo)

    res = asgi_get(app, "/api/topics/topik_20261102_001/articles", "limit=25")
    assert res.status_code == 200
    parsed = TopicArticlesResponse(**res.json())
    assert parsed.total == 1
    assert parsed.label == "Subsidi Energi"
    assert parsed.articles[0].source == "kompas"
    mock_repo.articles.get_articles_by_topic.assert_called_once_with(
        topic_id="topik_20261102_001", limit=25
    )

    mock_repo.topics.get_topic_by_id.return_value = None
    assert asgi_get(app, "/api/topics/unknown_topic/articles").status_code == 404


def test_get_topic_history_success_and_404() -> None:
    mock_repo = MagicMock()
    mock_repo.topics.get_topic_by_id.return_value = {
        "topic_id": "topik_20261102_001",
        "label": "Subsidi Energi",
    }
    mock_repo.daily_stats.get_topic_history.return_value = [
        {
            "date": "2026-11-01",
            "v_24h": 5,
            "baseline_7d": 3.0,
            "baseline_14d": 2.5,
            "growth_rate": 25.0,
            "is_trending": False,
        },
        {
            "date": "2026-11-02",
            "v_24h": 14,
            "baseline_7d": 4.28,
            "baseline_14d": 3.10,
            "growth_rate": 184.09,
            "is_trending": True,
        },
    ]
    app = _build_api_test_app(mock_repo)

    res = asgi_get(app, "/api/topics/topik_20261102_001/history", "days=7")
    assert res.status_code == 200
    parsed = TopicHistoryResponse(**res.json())
    assert parsed.days == 7
    assert [p.date for p in parsed.history] == ["2026-11-01", "2026-11-02"]

    assert asgi_get(app, "/api/topics/topik_20261102_001/history", "days=0").status_code == 422

    mock_repo.topics.get_topic_by_id.return_value = None
    assert asgi_get(app, "/api/topics/unknown_topic/history").status_code == 404


def test_get_stats_summary_endpoint() -> None:
    mock_repo = MagicMock()
    mock_repo.articles.count_total_articles.return_value = 20
    mock_repo.articles.count_unassigned_articles.return_value = 3
    mock_repo.articles.count_articles_by_source.return_value = {
        "kompas": 10,
        "cnbc": 6,
        "detik": 4,
    }
    mock_repo.topics.count_topics_by_status.return_value = {
        "active": 4,
        "archived": 1,
    }
    mock_repo.daily_stats.count_trending_topics.return_value = 2
    app = _build_api_test_app(mock_repo)

    res = asgi_get(app, "/api/stats/summary")
    assert res.status_code == 200
    parsed = StatsSummaryResponse(**res.json())
    assert parsed.total_articles == 20
    assert parsed.unassigned_articles == 3
    assert parsed.total_topics == 5
    assert parsed.active_topics == 4
    assert parsed.archived_topics == 1
    assert parsed.trending_topics_count == 2
    assert {s.source: s.percentage for s in parsed.sources} == {
        "kompas": 50.0,
        "cnbc": 30.0,
        "detik": 20.0,
    }


def test_get_pipeline_live_endpoint() -> None:
    now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
    mock_repo = MagicMock()
    mock_repo.get_live_pipeline_snapshot.return_value = {
        "counts": {
            "total_articles": 25,
            "clustered_articles": 15,
            "unassigned_articles": 10,
            "active_topics": 4,
            "archived_topics": 1,
            "trending_topics": 1,
        },
        "recent_runs": [
            {
                "run_id": "news_analytics_pipeline__20261214T100000_ab12cd",
                "dag_id": "news_analytics_pipeline",
                "status": "success",
                "trigger": "airflow",
                "started_at": now,
                "finished_at": now,
                "duration_seconds": 3.5,
            }
        ],
        "article_traces": [
            {
                "url_hash": "h1",
                "title": "Berita Energi Baru",
                "source": "kompas",
                "url": "https://kompas.com/1",
                "published_at": now,
                "stage": "clustered",
                "topic_id": "topik_1",
                "topic_label": "Energi Baru",
                "keywords": ["energi", "baru"],
                "trend_score": 4.2,
                "is_trending": True,
            },
            {
                "url_hash": "h2",
                "title": "Berita Antrean DAG",
                "source": "cnbc",
                "url": "https://cnbc.com/2",
                "published_at": now,
                "stage": "queued",
                "topic_id": None,
                "topic_label": None,
                "keywords": [],
                "trend_score": 0.0,
                "is_trending": False,
            },
        ],
        "generated_at": now,
    }
    app = _build_api_test_app(mock_repo)

    res = asgi_get(app, "/api/pipeline/live", "article_limit=15&run_limit=5")
    assert res.status_code == 200
    parsed = PipelineLiveResponse(**res.json())
    assert parsed.counts.total_articles == 25
    assert parsed.counts.trending_topics == 1
    assert len(parsed.article_traces) == 2
    assert parsed.article_traces[0].stage == "clustered"
    assert parsed.article_traces[1].stage == "queued"
    mock_repo.get_live_pipeline_snapshot.assert_called_once_with(
        article_limit=15, run_limit=5
    )
