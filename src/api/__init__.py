"""FastAPI backend service package and Pydantic schemas."""

from src.api.schemas import (
    ArticleDocument,
    ArticleSummaryItem,
    HealthResponse,
    SourceBreakdownItem,
    StatsSummaryResponse,
    TopicArticlesResponse,
    TopicDailyStatsDocument,
    TopicDocument,
    TopicHistoryPoint,
    TopicHistoryResponse,
    TopicStatus,
    TrendTopicItem,
    TrendsResponse,
    TrendWindow,
    VocabularyStateDocument,
)

__all__ = [
    "ArticleDocument",
    "ArticleSummaryItem",
    "HealthResponse",
    "SourceBreakdownItem",
    "StatsSummaryResponse",
    "TopicArticlesResponse",
    "TopicDailyStatsDocument",
    "TopicDocument",
    "TopicHistoryPoint",
    "TopicHistoryResponse",
    "TopicStatus",
    "TrendTopicItem",
    "TrendWindow",
    "TrendsResponse",
    "VocabularyStateDocument",
]