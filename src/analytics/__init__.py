"""Analytics package exposing Phase 2–3 NLP clustering, trends, pipeline, and calibration."""

from typing import TYPE_CHECKING, Any

from src.analytics.text_preprocessor import (
    IndonesianTextPreprocessor,
    MEDIA_STOPWORDS,
)
from src.analytics.topic_clusterer import (
    ClusteringResult,
    IncrementalTfidfVectorizer,
    TopicClusterer,
)
from src.analytics.trend_calculator import TrendCalculator

if TYPE_CHECKING:
    from src.analytics.calibration import evaluate_thresholds
    from src.analytics.pipeline import NewsAnalyticsPipeline

__all__ = [
    "ClusteringResult",
    "IncrementalTfidfVectorizer",
    "IndonesianTextPreprocessor",
    "MEDIA_STOPWORDS",
    "NewsAnalyticsPipeline",
    "TopicClusterer",
    "TrendCalculator",
    "evaluate_thresholds",
]


def __getattr__(name: str) -> Any:
    if name == "NewsAnalyticsPipeline":
        from src.analytics.pipeline import NewsAnalyticsPipeline

        return NewsAnalyticsPipeline
    if name == "evaluate_thresholds":
        from src.analytics.calibration import evaluate_thresholds

        return evaluate_thresholds
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
