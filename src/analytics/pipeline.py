"""End-to-end batch orchestration pipeline for NLP clustering and trend scoring."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import uuid4

from pymongo.database import Database

from config.settings import settings
from src.analytics.topic_clusterer import (
    IncrementalTfidfVectorizer,
    TopicClusterer,
    _parse_utc_datetime,
)
from src.analytics.trend_calculator import TrendCalculator
from src.database.repository import NewsRepository, PipelineRunRepository

logger = logging.getLogger(__name__)


class NewsAnalyticsPipeline:
    """Coordinate archiving, vocabulary rebuilds, clustering, persistence, and trends."""

    def __init__(
        self,
        repository: Optional[NewsRepository] = None,
        clusterer: Optional[TopicClusterer] = None,
        trend_calculator: Optional[TrendCalculator] = None,
        lookback_hours: int = settings.NLP_LOOKBACK_HOURS,
        archive_after_hours: int = settings.NLP_ARCHIVE_AFTER_HOURS,
        vocab_rebuild_ratio: float = settings.NLP_VOCAB_REBUILD_RATIO,
    ) -> None:
        if lookback_hours < 1 or archive_after_hours < 1:
            raise ValueError("lookback_hours and archive_after_hours must be >= 1")
        if not 0.0 < vocab_rebuild_ratio <= 1.0:
            raise ValueError("vocab_rebuild_ratio must be in (0.0, 1.0]")

        self.repository = repository or NewsRepository()
        self._clusterer_override = clusterer
        self.trend_calculator = trend_calculator or TrendCalculator(
            archive_after_hours=archive_after_hours
        )
        self.lookback_hours = int(lookback_hours)
        self.archive_after_hours = int(archive_after_hours)
        self.vocab_rebuild_ratio = float(vocab_rebuild_ratio)
        self.default_trigger: str = "manual"

    def _prepare_clusterer(
        self, vocab_state: Optional[dict[str, Any]]
    ) -> TopicClusterer:
        """Instantiate or hydrate a TopicClusterer from persisted vocabulary state."""
        clusterer = self._clusterer_override or TopicClusterer()
        if vocab_state is not None:
            clusterer.vectorizer = IncrementalTfidfVectorizer.from_state(vocab_state)
        return clusterer

    def run(
        self,
        batch_time: Optional[datetime] = None,
        force_rebuild: bool = False,
    ) -> dict[str, Any]:
        """Execute one full analytics batch cycle and return operational metrics."""
        now_utc = _parse_utc_datetime(batch_time, datetime.now(timezone.utc))
        started_wall = time.perf_counter()
        started_at = datetime.now(timezone.utc)
        run_id = f"news_analytics_pipeline__{started_at.strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
        repo_db = getattr(self.repository, "db", None)
        run_repo = (
            PipelineRunRepository(
                db=repo_db,
                ensure_idx=isinstance(repo_db, Database),
            )
            if repo_db is not None
            else None
        )
        if run_repo is not None:
            run_repo.record_start(
                run_id=run_id,
                dag_id="news_analytics_pipeline",
                task_id="cluster_and_score_topics",
                trigger=self.default_trigger,
                started_at=started_at,
            )

        try:
            # 1. Archive topics that have gone stale past archive_after_hours.
            archive_cutoff = now_utc - timedelta(hours=self.archive_after_hours)
            archived_count = self.repository.archive_stale_topics(archive_cutoff)

            # 2. Load persisted TF-IDF state and active topics.
            vocab_state = self.repository.load_vocabulary_state()
            clusterer = self._prepare_clusterer(vocab_state)
            active_topics = self.repository.get_active_topics()

            # 3. Rebuild vocabulary & active centroids when saturated or explicitly requested.
            vocab_rebuilt = False
            if active_topics and (
                force_rebuild or clusterer.vectorizer.is_saturated(self.vocab_rebuild_ratio)
            ):
                active_ids = [t["topic_id"] for t in active_topics if t.get("topic_id")]
                active_articles = self.repository.get_articles_by_topic_ids(active_ids)
                rebuilt_topics, new_vocab_state = clusterer.rebuild_active_state(
                    active_articles, active_topics
                )
                self.repository.replace_active_topic_centroids(
                    rebuilt_topics, new_vocab_state
                )
                active_topics = self.repository.get_active_topics()
                vocab_rebuilt = True
                logger.info(
                    "Rebuilt vocabulary (%d terms) and %d active topic centroids.",
                    len(clusterer.vectorizer.terms),
                    len(rebuilt_topics),
                )

            # 4. Fetch unassigned articles inside lookback window and run clustering.
            lookback_since = now_utc - timedelta(hours=self.lookback_hours)
            pending_articles = self.repository.get_unassigned_articles(since=lookback_since)

            result = clusterer.cluster_articles(
                pending_articles,
                active_topics=active_topics,
                batch_time=now_utc,
            )

            if pending_articles or vocab_state is None:
                persist_counts = self.repository.save_clustering_result(result)
            else:
                persist_counts = {
                    "articles_updated": 0,
                    "topics_updated": 0,
                    "topics_created": 0,
                }

            # 5. Recompute trend scores across all currently active topics.
            current_active_topics = self.repository.get_active_topics()
            trend_since = now_utc - timedelta(
                hours=self.trend_calculator.baseline_window_hours
            )
            active_ids = [t["topic_id"] for t in current_active_topics if t.get("topic_id")]
            trend_articles = self.repository.get_articles_by_topic_ids(
                active_ids, since=trend_since
            )
            trend_metrics = self.trend_calculator.compute_topic_trends(
                current_active_topics, trend_articles, now_utc=now_utc
            )
            metrics_updated = self.repository.update_topic_metrics(trend_metrics)

            # 6. Compute and upsert Gold-layer daily stats (`topic_daily_stats`) for active topics.
            target_date = now_utc.strftime("%Y-%m-%d")
            stats_since_date = (now_utc.date() - timedelta(days=14)).strftime("%Y-%m-%d")
            daily_articles = self.repository.get_articles_by_topic_ids(
                active_ids, since=now_utc - timedelta(days=15)
            )
            prior_stats = self.repository.get_daily_stats_for_topics(
                active_ids,
                since_date=stats_since_date,
                before_date=target_date,
            )
            daily_stats_docs = self.trend_calculator.compute_daily_stats(
                current_active_topics,
                daily_articles,
                prior_stats=prior_stats,
                now_utc=now_utc,
            )
            daily_stats_updated = self.repository.upsert_daily_stats(daily_stats_docs)

            summary = {
                "batch_time": now_utc.isoformat(),
                "archived_topics": archived_count,
                "vocab_rebuilt": vocab_rebuilt,
                "pending_articles": len(pending_articles),
                "assigned_articles": len(result.article_topic_assignments),
                "unmatched_articles": len(result.unmatched_article_keys),
                "topics_updated": persist_counts["topics_updated"],
                "topics_created": persist_counts["topics_created"],
                "metrics_updated": metrics_updated,
                "daily_stats_updated": daily_stats_updated,
                "active_topics_total": len(current_active_topics),
            }
            if run_repo is not None:
                run_repo.record_finish(
                    run_id=run_id,
                    status="success",
                    finished_at=datetime.now(timezone.utc),
                    duration_seconds=time.perf_counter() - started_wall,
                    metrics=summary,
                )
            logger.info("NewsAnalyticsPipeline finished: %s", summary)
            return summary
        except Exception as exc:
            if run_repo is not None:
                run_repo.record_finish(
                    run_id=run_id,
                    status="failed",
                    finished_at=datetime.now(timezone.utc),
                    duration_seconds=time.perf_counter() - started_wall,
                    error_message=str(exc),
                )
            raise


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    NewsAnalyticsPipeline().run()