"""Pydantic data contracts for MongoDB documents (Bronze, Silver, Gold) and FastAPI responses."""

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

TopicStatus = Literal["active", "archived"]
TrendWindow = Literal["24h", "7d", "14d"]
PipelineRunStatus = Literal["running", "success", "failed"]


# ---------------------------------------------------------------------------
# MongoDB Document Schemas (Medallion Layers)
# ---------------------------------------------------------------------------


class ArticleDocument(BaseModel):
    """Bronze layer document stored in the `articles` collection."""

    url_hash: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    clean_text: str = Field(..., min_length=1)
    url: str = Field(..., min_length=1)
    source: str = Field(..., min_length=1)
    published_at: datetime
    topic_id: Optional[str] = None
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class TopicDocument(BaseModel):
    """Silver layer document stored in the `topics` collection."""

    topic_id: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    keywords: list[str] = Field(default_factory=list)
    centroid_vector: list[float] = Field(default_factory=list)
    status: TopicStatus = "active"
    article_count: int = Field(default=0, ge=0)
    first_seen_at: datetime
    last_updated_at: datetime
    trend_score: float = 0.0
    velocity: float = 0.0
    portal_count: int = Field(default=0, ge=0)
    portals: list[str] = Field(default_factory=list)


class TopicDailyStatsDocument(BaseModel):
    """Gold layer document stored in the `topic_daily_stats` collection."""

    topic_id: str = Field(..., min_length=1)
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    v_24h: int = Field(..., ge=0)
    daily_volume: Optional[int] = Field(default=None, ge=0)
    baseline_7d: float = Field(default=0.0, ge=0.0)
    baseline_14d: float = Field(default=0.0, ge=0.0)
    growth_rate: float
    is_trending: bool
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    @field_validator("date")
    @classmethod
    def validate_iso_date(cls, value: str) -> str:
        """Ensure `date` is a valid calendar date formatted as YYYY-MM-DD."""
        datetime.strptime(value, "%Y-%m-%d")
        return value


class VocabularyStateDocument(BaseModel):
    """Incremental TF-IDF vectorizer state persisted in the `nlp_state` collection."""

    state_id: str = "tfidf_vectorizer"
    terms: list[str]
    doc_freqs: list[int]
    total_docs: int = Field(ge=0)
    max_features: int = Field(ge=1)
    sublinear_tf: bool = True
    ngram_range: list[int] = Field(default_factory=lambda: [1, 1])
    min_ngram_df: int = Field(default=2, ge=1)
    max_df_ratio: float = Field(default=0.60, gt=0.0, le=1.0)
    seen_doc_keys: list[str] = Field(default_factory=list)
    max_seen_keys: int = Field(default=50_000, ge=1)
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class PipelineRunDocument(BaseModel):
    """Execution telemetry document stored in the `pipeline_runs` collection."""

    run_id: str = Field(..., min_length=1)
    dag_id: str = Field(..., min_length=1)
    task_id: str = Field(..., min_length=1)
    trigger: str = Field(default="manual", min_length=1)
    status: PipelineRunStatus = "running"
    started_at: datetime
    finished_at: Optional[datetime] = None
    duration_seconds: Optional[float] = Field(default=None, ge=0.0)
    metrics: dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None


# ---------------------------------------------------------------------------
# FastAPI REST Response Schemas
# ---------------------------------------------------------------------------


class TrendTopicItem(BaseModel):
    """Single topic trend entry returned by `GET /api/trends`."""

    topic_id: str
    label: str
    keywords: list[str] = Field(default_factory=list)
    status: TopicStatus = "active"
    article_count: int = Field(default=0, ge=0)
    date: Optional[str] = None
    v_24h: int = Field(default=0, ge=0)
    window_volume: int = Field(default=0, ge=0)
    baseline_7d: float = Field(default=0.0, ge=0.0)
    baseline_14d: float = Field(default=0.0, ge=0.0)
    growth_rate: float = 0.0
    peak_growth_rate: Optional[float] = None
    trending_days: int = Field(default=0, ge=0)
    is_trending: bool = False
    last_updated_at: Optional[datetime] = None


class TrendsResponse(BaseModel):
    """Response payload for `GET /api/trends`."""

    window: TrendWindow
    total: int = Field(..., ge=0)
    items: list[TrendTopicItem] = Field(default_factory=list)


class ArticleSummaryItem(BaseModel):
    """Article item returned inside `GET /api/topics/{topic_id}/articles`."""

    url_hash: str
    title: str
    url: str
    source: str
    published_at: datetime
    topic_id: Optional[str] = None
    clean_text: Optional[str] = None


class TopicArticlesResponse(BaseModel):
    """Response payload for `GET /api/topics/{topic_id}/articles`."""

    topic_id: str
    label: Optional[str] = None
    total: int = Field(..., ge=0)
    articles: list[ArticleSummaryItem] = Field(default_factory=list)


class TopicHistoryPoint(BaseModel):
    """Single daily metric point for `GET /api/topics/{topic_id}/history`."""

    date: str
    v_24h: int = Field(..., ge=0)
    daily_volume: Optional[int] = Field(default=None, ge=0)
    baseline_7d: float = Field(default=0.0, ge=0.0)
    baseline_14d: float = Field(default=0.0, ge=0.0)
    growth_rate: float
    is_trending: bool


class TopicHistoryResponse(BaseModel):
    """Response payload for `GET /api/topics/{topic_id}/history`."""

    topic_id: str
    label: Optional[str] = None
    days: int = Field(..., ge=1)
    history: list[TopicHistoryPoint] = Field(default_factory=list)


class SourceBreakdownItem(BaseModel):
    """Per-portal article count and share for KPI summary."""

    source: str
    count: int = Field(..., ge=0)
    percentage: float = Field(..., ge=0.0, le=100.0)


class StatsSummaryResponse(BaseModel):
    """Response payload for `GET /api/stats/summary`."""

    total_articles: int = Field(..., ge=0)
    unassigned_articles: int = Field(default=0, ge=0)
    total_topics: int = Field(..., ge=0)
    active_topics: int = Field(..., ge=0)
    archived_topics: int = Field(..., ge=0)
    trending_topics_count: int = Field(..., ge=0)
    sources: list[SourceBreakdownItem] = Field(default_factory=list)
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class HealthResponse(BaseModel):
    """Response payload for `GET /health`."""

    status: Literal["ok", "degraded"]
    database: Literal["connected", "disconnected"]


class PipelineLiveCounts(BaseModel):
    """Medallion layer counters for live pipeline monitoring."""

    total_articles: int = Field(default=0, ge=0)
    clustered_articles: int = Field(default=0, ge=0)
    unassigned_articles: int = Field(default=0, ge=0)
    active_topics: int = Field(default=0, ge=0)
    archived_topics: int = Field(default=0, ge=0)
    trending_topics: int = Field(default=0, ge=0)


class PipelineRunBrief(BaseModel):
    """Compact DAG execution telemetry item returned in live pipeline snapshots."""

    run_id: str
    dag_id: str
    status: PipelineRunStatus
    trigger: str
    started_at: datetime
    finished_at: Optional[datetime] = None
    duration_seconds: Optional[float] = None


class PipelineArticleTraceItem(BaseModel):
    """Per-article journey snapshot from Bronze ingestion through NLP clustering."""

    url_hash: str
    title: str
    source: str
    url: str
    published_at: datetime
    stage: Literal["clustered", "queued", "singleton"]
    topic_id: Optional[str] = None
    topic_label: Optional[str] = None
    keywords: list[str] = Field(default_factory=list)
    trend_score: float = 0.0
    is_trending: bool = False


class PipelineLiveResponse(BaseModel):
    """Response payload for `GET /api/pipeline/live`."""

    counts: PipelineLiveCounts
    recent_runs: list[PipelineRunBrief] = Field(default_factory=list)
    article_traces: list[PipelineArticleTraceItem] = Field(default_factory=list)
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )