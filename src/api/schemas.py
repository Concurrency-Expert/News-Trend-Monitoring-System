from datetime import datetime, timezone
from typing import Literal, Optional
from pydantic import BaseModel, Field


class ArticleDocument(BaseModel):
    url_hash: str
    title: str
    clean_text: str
    url: str
    source: str
    published_at: datetime
    topic_id: Optional[str] = None
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class TopicDocument(BaseModel):
    topic_id: str
    label: str
    keywords: list[str]
    centroid_vector: list[float]
    status: Literal["active", "archived"] = "active"
    article_count: int = Field(ge=0)
    first_seen_at: datetime
    last_updated_at: datetime
    trend_score: float = 0.0
    velocity: float = 0.0
    portal_count: int = 0
    portals: list[str] = Field(default_factory=list)


class VocabularyStateDocument(BaseModel):
    state_id: str = "tfidf_vectorizer"
    terms: list[str]
    doc_freqs: list[int]
    total_docs: int = Field(ge=0)
    max_features: int = Field(ge=1)
    sublinear_tf: bool = True
    ngram_range: list[int] = Field(default_factory=lambda: [1, 1])
    seen_doc_keys: list[str] = Field(default_factory=list)
    max_seen_keys: int = Field(default=50_000, ge=1)
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )