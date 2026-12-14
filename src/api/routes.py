"""FastAPI REST endpoints for News Trend Monitoring System."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.api.schemas import (
    ArticleSummaryItem,
    PipelineLiveResponse,
    SourceBreakdownItem,
    StatsSummaryResponse,
    TopicArticlesResponse,
    TopicHistoryPoint,
    TopicHistoryResponse,
    TrendsResponse,
    TrendTopicItem,
    TrendWindow,
)
from src.database.mongo_client import get_database
from src.database.repository import NewsDatabaseRepository

router = APIRouter(prefix="/api", tags=["News Trend Monitoring"])


def get_repository() -> NewsDatabaseRepository:
    """FastAPI dependency providing a repository bound to the MongoDB database."""
    return NewsDatabaseRepository(db=get_database())


def _get_topic_or_404(
    repo: NewsDatabaseRepository, topic_id: str
) -> dict[str, Any]:
    """Fetch a topic document by ID or raise HTTP 404 when absent."""
    topic = repo.topics.get_topic_by_id(topic_id)
    if topic is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Topic '{topic_id}' not found.",
        )
    return topic


@router.get("/trends", response_model=TrendsResponse)
def get_trends(
    window: TrendWindow = Query(
        default="24h",
        description="Time window for trend aggregation: 24h, 7d, or 14d.",
    ),
    limit: int = Query(
        default=20,
        ge=1,
        le=100,
        description="Maximum number of ranked topics to return.",
    ),
    repo: NewsDatabaseRepository = Depends(get_repository),
) -> TrendsResponse:
    """Return ranked trending topics for the requested time window."""
    raw_items = repo.daily_stats.get_trends(window=window, limit=limit)
    items = [TrendTopicItem(**item) for item in raw_items]
    return TrendsResponse(window=window, total=len(items), items=items)


@router.get(
    "/topics/{topic_id}/articles",
    response_model=TopicArticlesResponse,
)
def get_topic_articles(
    topic_id: str,
    limit: int = Query(
        default=50,
        ge=1,
        le=200,
        description="Maximum number of source articles to return.",
    ),
    repo: NewsDatabaseRepository = Depends(get_repository),
) -> TopicArticlesResponse:
    """Return newest-first source articles assigned to a topic."""
    topic = _get_topic_or_404(repo, topic_id)
    raw_articles = repo.articles.get_articles_by_topic(
        topic_id=topic_id, limit=limit
    )
    articles = [ArticleSummaryItem(**doc) for doc in raw_articles]
    return TopicArticlesResponse(
        topic_id=topic_id,
        label=topic.get("label"),
        total=len(articles),
        articles=articles,
    )


@router.get(
    "/topics/{topic_id}/history",
    response_model=TopicHistoryResponse,
)
def get_topic_history(
    topic_id: str,
    days: int = Query(
        default=14,
        ge=1,
        le=90,
        description="Number of trailing days of daily metrics to return.",
    ),
    repo: NewsDatabaseRepository = Depends(get_repository),
) -> TopicHistoryResponse:
    """Return chronological daily volume and growth history for a topic."""
    topic = _get_topic_or_404(repo, topic_id)
    raw_history = repo.daily_stats.get_topic_history(
        topic_id=topic_id, days=days
    )
    history = [TopicHistoryPoint(**point) for point in raw_history]
    return TopicHistoryResponse(
        topic_id=topic_id,
        label=topic.get("label"),
        days=days,
        history=history,
    )


@router.get("/stats/summary", response_model=StatsSummaryResponse)
def get_stats_summary(
    repo: NewsDatabaseRepository = Depends(get_repository),
) -> StatsSummaryResponse:
    """Return global KPI metrics across articles, topics, and portals."""
    total_articles = repo.articles.count_total_articles()
    unassigned_articles = repo.articles.count_unassigned_articles()
    source_counts = repo.articles.count_articles_by_source()
    topic_counts = repo.topics.count_topics_by_status()

    active_topics = topic_counts.get("active", 0)
    archived_topics = topic_counts.get("archived", 0)
    total_topics = sum(topic_counts.values())
    trending_topics_count = repo.daily_stats.count_trending_topics()

    sources = [
        SourceBreakdownItem(
            source=source_name,
            count=count,
            percentage=round((count / total_articles) * 100.0, 2)
            if total_articles > 0
            else 0.0,
        )
        for source_name, count in source_counts.items()
    ]

    return StatsSummaryResponse(
        total_articles=total_articles,
        unassigned_articles=unassigned_articles,
        total_topics=total_topics,
        active_topics=active_topics,
        archived_topics=archived_topics,
        trending_topics_count=trending_topics_count,
        sources=sources,
    )


@router.get("/pipeline/live", response_model=PipelineLiveResponse)
def get_pipeline_live(
    article_limit: int = Query(
        default=20,
        ge=1,
        le=60,
        description="Maximum number of recent article lifecycle traces to return.",
    ),
    run_limit: int = Query(
        default=10,
        ge=1,
        le=30,
        description="Maximum number of recent DAG execution runs to return.",
    ),
    repo: NewsDatabaseRepository = Depends(get_repository),
) -> PipelineLiveResponse:
    """Return realtime pipeline telemetry, DAG runs, and per-article clustering flow."""
    snapshot = repo.get_live_pipeline_snapshot(
        article_limit=article_limit,
        run_limit=run_limit,
    )
    return PipelineLiveResponse(**snapshot)
