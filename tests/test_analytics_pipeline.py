"""Integration and unit tests for Phase 3 persistence, trends, pipeline, and calibration."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest

from src.analytics import (
    NewsAnalyticsPipeline,
    TopicClusterer,
    TrendCalculator,
    evaluate_thresholds,
)
from src.api.schemas import (
    PipelineRunDocument,
    TopicDocument,
    VocabularyStateDocument,
)
from src.database.repository import NewsRepository, PipelineRunRepository


def _matches_filter(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for field, cond in query.items():
        val = doc.get(field)
        if isinstance(cond, dict):
            for op, target in cond.items():
                if op == "$gte":
                    if val is None or val < target:
                        return False
                elif op == "$lt":
                    if val is None or val >= target:
                        return False
                elif op == "$in":
                    if val not in target:
                        return False
                else:
                    raise NotImplementedError(f"Unsupported operator: {op}")
        else:
            if val != cond:
                return False
    return True


def _apply_projection(
    doc: dict[str, Any], projection: Optional[dict[str, int]]
) -> dict[str, Any]:
    copied = copy.deepcopy(doc)
    if not projection:
        return copied
    excludes = {k for k, v in projection.items() if v == 0}
    includes = {k for k, v in projection.items() if v == 1}
    if includes:
        res = {k: copied[k] for k in includes if k in copied}
        if "_id" not in excludes and "_id" in copied:
            res["_id"] = copied["_id"]
        return res
    for k in excludes:
        copied.pop(k, None)
    return copied


class FakeCursor:
    """Chainable in-memory cursor supporting sort and limit."""

    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, key_or_list: Any, direction: int = 1) -> FakeCursor:
        specs = key_or_list if isinstance(key_or_list, list) else [(key_or_list, direction)]
        # Apply multi-key sort stably from least significant to most significant key.
        for field, order in reversed(specs):
            reverse = int(order) < 0
            self._docs.sort(key=lambda d: (d.get(field) is None, d.get(field)), reverse=reverse)
        return self

    def limit(self, n: int) -> FakeCursor:
        self._docs = self._docs[:n]
        return self

    def __iter__(self):
        return iter(self._docs)


class FakeCollection:
    """In-memory subset of PyMongo Collection API for deterministic tests."""

    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []
        self.indexes: list[Any] = []

    def create_index(self, keys: Any, **kwargs: Any) -> str:
        self.indexes.append((keys, kwargs))
        return "idx_fake"

    def insert_one(self, doc: dict[str, Any]) -> None:
        copied = copy.deepcopy(doc)
        copied.setdefault("_id", len(self.docs) + 1)
        self.docs.append(copied)

    def find(
        self,
        query: Optional[dict[str, Any]] = None,
        projection: Optional[dict[str, int]] = None,
    ) -> FakeCursor:
        q = query or {}
        matched = [
            _apply_projection(doc, projection)
            for doc in self.docs
            if _matches_filter(doc, q)
        ]
        return FakeCursor(matched)

    def find_one(
        self,
        query: Optional[dict[str, Any]] = None,
        projection: Optional[dict[str, int]] = None,
    ) -> Optional[dict[str, Any]]:
        results = list(self.find(query, projection).limit(1))
        return results[0] if results else None

    def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        upsert: bool = False,
    ) -> Any:
        matched_count = 0
        modified_count = 0
        for doc in self.docs:
            if _matches_filter(doc, query):
                matched_count = 1
                if "$set" in update:
                    doc.update(copy.deepcopy(update["$set"]))
                    modified_count = 1
                break
        if matched_count == 0 and upsert:
            new_doc = copy.deepcopy(query)
            if "$set" in update:
                new_doc.update(copy.deepcopy(update["$set"]))
            new_doc.setdefault("_id", len(self.docs) + 1)
            self.docs.append(new_doc)
        return type("Res", (), {"matched_count": matched_count, "modified_count": modified_count})()

    def update_many(self, query: dict[str, Any], update: dict[str, Any]) -> Any:
        modified = 0
        for doc in self.docs:
            if _matches_filter(doc, query):
                if "$set" in update:
                    doc.update(copy.deepcopy(update["$set"]))
                    modified += 1
        return type("Res", (), {"modified_count": modified})()

    def bulk_write(self, ops: list[Any], ordered: bool = False) -> Any:
        del ordered
        modified = 0
        for op in ops:
            res = self.update_one(op._filter, op._doc, upsert=bool(op._upsert))
            modified += res.modified_count or (1 if op._upsert else 0)
        return type("BulkRes", (), {"modified_count": modified})()


class FakeDatabase:
    """In-memory mapping of MongoDB collections."""

    def __init__(self) -> None:
        self._cols: dict[str, FakeCollection] = {}

    def __getitem__(self, name: str) -> FakeCollection:
        if name not in self._cols:
            self._cols[name] = FakeCollection()
        return self._cols[name]


def _article(
    url_hash: str,
    title: str,
    clean_text: str,
    source: str,
    published_at: datetime,
    topic_id: Optional[str] = None,
) -> dict[str, Any]:
    return {
        "url_hash": url_hash,
        "title": title,
        "clean_text": clean_text,
        "url": f"https://example.com/{source}/{url_hash}",
        "source": source,
        "published_at": published_at,
        "topic_id": topic_id,
        "created_at": published_at,
    }


def test_pydantic_schemas_topic_and_vocab_state():
    now = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)
    topic = TopicDocument(
        topic_id="topik_20261129_001",
        label="Suku Bunga",
        keywords=["suku", "bunga", "bank"],
        centroid_vector=[0.6, 0.8],
        article_count=2,
        first_seen_at=now,
        last_updated_at=now,
        trend_score=1.42,
        velocity=1.5,
        portal_count=2,
        portals=["cnbc", "kompas"],
    )
    assert topic.status == "active"
    assert topic.portal_count == 2

    vocab = VocabularyStateDocument(
        terms=["bunga", "suku"],
        doc_freqs=[2, 2],
        total_docs=2,
        max_features=5000,
    )
    assert vocab.ngram_range == [1, 1]
    assert vocab.state_id == "tfidf_vectorizer"


def test_trend_calculator_velocity_portal_diversity_and_stale_detection():
    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    calc = TrendCalculator(recent_window_hours=6, baseline_window_hours=24, archive_after_hours=48)

    topics = [
        {
            "topic_id": "topik_hot",
            "status": "active",
            "article_count": 4,
            "last_updated_at": now - timedelta(minutes=30),
        },
        {
            "topic_id": "topik_cooling",
            "status": "active",
            "article_count": 4,
            "last_updated_at": now - timedelta(hours=10),
        },
        {
            "topic_id": "topik_stale",
            "status": "active",
            "article_count": 2,
            "last_updated_at": now - timedelta(hours=60),
        },
    ]

    articles = [
        _article("h1", "t", "c", "detik", now - timedelta(hours=1), "topik_hot"),
        _article("h2", "t", "c", "kompas", now - timedelta(hours=2), "topik_hot"),
        _article("h3", "t", "c", "cnbc", now - timedelta(hours=3), "topik_hot"),
        _article("h4", "t", "c", "republika", now - timedelta(hours=12), "topik_hot"),
        _article("c1", "t", "c", "detik", now - timedelta(hours=10), "topik_cooling"),
        _article("c2", "t", "c", "detik", now - timedelta(hours=12), "topik_cooling"),
        _article("c3", "t", "c", "detik", now - timedelta(hours=15), "topik_cooling"),
        _article("c4", "t", "c", "detik", now - timedelta(hours=18), "topik_cooling"),
    ]

    assert calc.find_stale_topic_ids(topics, now_utc=now) == ["topik_stale"]

    metrics = calc.compute_topic_trends(topics[:2], articles, now_utc=now)
    assert metrics[0]["topic_id"] == "topik_hot"
    assert metrics[0]["portal_count"] == 4
    assert metrics[0]["portals"] == ["cnbc", "detik", "kompas", "republika"]
    assert metrics[0]["recent_count"] == 3
    assert metrics[0]["velocity"] > metrics[1]["velocity"]
    assert metrics[0]["trend_score"] > metrics[1]["trend_score"]


def test_repository_lookback_bulk_persistence_and_trending_query():
    db = FakeDatabase()
    repo = NewsRepository(db=db, ensure_idx=True)
    assert len(db["articles"].indexes) == 4
    assert len(db["topics"].indexes) == 4
    assert len(db["nlp_state"].indexes) == 1

    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    repo.articles.insert_one(_article("old", "Old News", "old body", "detik", now - timedelta(hours=72)))
    repo.articles.insert_one(_article("r1", "IHSG Melemah", "ihsg saham melemah", "cnbc", now - timedelta(hours=2)))
    repo.articles.insert_one(_article("r2", "Saham Melemah Tekan IHSG", "saham menekan ihsg", "kompas", now - timedelta(hours=1)))

    recent_unassigned = repo.get_unassigned_articles(since=now - timedelta(hours=48))
    assert [a["url_hash"] for a in recent_unassigned] == ["r1", "r2"]

    clusterer = TopicClusterer(similarity_threshold=0.50, min_cluster_size=2)
    res = clusterer.cluster_articles(recent_unassigned, active_topics=[], batch_time=now)
    summary = repo.save_clustering_result(res)
    assert summary["topics_created"] == 1
    assert summary["articles_updated"] == 2
    assert repo.load_vocabulary_state() is not None

    tid = res.new_topics[0]["topic_id"]
    repo.update_topic_metrics(
        [
            {
                "topic_id": tid,
                "trend_score": 2.5,
                "velocity": 3.0,
                "portal_count": 2,
                "portals": ["cnbc", "kompas"],
            }
        ]
    )
    trending = repo.get_trending_topics(limit=5, include_vectors=False)
    assert len(trending) == 1
    assert "centroid_vector" not in trending[0]
    assert trending[0]["trend_score"] == 2.5


def test_analytics_pipeline_end_to_end_lifecycle_and_saturation_rebuild():
    db = FakeDatabase()
    repo = NewsRepository(db=db, ensure_idx=True)
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)

    # Batch 1: 1 active topic (2 articles), 1 singleton, and 1 pre-existing stale topic
    db["topics"].insert_one(
        {
            "topic_id": "topik_20261124_001",
            "label": "Topik Lama",
            "keywords": ["lama"],
            "centroid_vector": [0.0],
            "status": "active",
            "article_count": 2,
            "first_seen_at": t0 - timedelta(hours=80),
            "last_updated_at": t0 - timedelta(hours=60),
            "trend_score": 0.1,
            "velocity": 0.1,
            "portal_count": 1,
            "portals": ["detik"],
        }
    )
    for art in [
        _article("p1", "Kemenkeu Atur Pajak Karbon", "kebijakan pajak karbon nasional disiapkan", "cnbc", t0 - timedelta(hours=2)),
        _article("p2", "Aturan Pajak Karbon Kemenkeu", "kemenkeu merancang regulasi pajak karbon", "kompas", t0 - timedelta(hours=1)),
        _article("s1", "Vale Bangun Smelter Nikel", "vale mengoperasikan smelter nikel baru sulawesi", "detik", t0 - timedelta(hours=1)),
    ]:
        db["articles"].insert_one(art)

    pipeline1 = NewsAnalyticsPipeline(
        repository=repo,
        clusterer=TopicClusterer(similarity_threshold=0.50, min_cluster_size=2, max_features=14),
        lookback_hours=48,
        archive_after_hours=48,
        vocab_rebuild_ratio=0.95,
    )
    summary1 = pipeline1.run(batch_time=t0)
    assert summary1["archived_topics"] == 1
    assert summary1["topics_created"] == 1
    assert summary1["unmatched_articles"] == 1

    # Batch 2 (2 hours later): singleton s1 matches new s2; check zero DF double-counting
    t1 = t0 + timedelta(hours=2)
    db["articles"].insert_one(
        _article("s2", "Smelter Nikel Baru Vale Beroperasi", "smelter nikel baru vale di sulawesi mulai operasi", "republika", t1 - timedelta(minutes=20))
    )
    pipeline2 = NewsAnalyticsPipeline(
        repository=repo,
        clusterer=TopicClusterer(similarity_threshold=0.50, min_cluster_size=2, max_features=14),
        lookback_hours=48,
        archive_after_hours=48,
        vocab_rebuild_ratio=0.95,
    )
    summary2 = pipeline2.run(batch_time=t1)
    assert summary2["topics_created"] == 1
    assert summary2["assigned_articles"] == 2
    assert summary2["unmatched_articles"] == 0

    vocab_after_b2 = repo.load_vocabulary_state()
    assert vocab_after_b2 is not None
    # Exactly 4 distinct articles ever existed across batches (p1, p2, s1, s2), NOT 5.
    assert vocab_after_b2["total_docs"] == 4

    # Batch 3: force_rebuild resets vocabulary and updates active centroids cleanly
    t2 = t1 + timedelta(hours=1)
    summary3 = pipeline2.run(batch_time=t2, force_rebuild=True)
    assert summary3["vocab_rebuilt"] is True
    assert summary3["active_topics_total"] == 2
    assert summary3["metrics_updated"] == 2


def test_calibration_evaluate_thresholds_sweep():
    now = datetime(2026, 11, 29, 8, 0, tzinfo=timezone.utc)
    articles = [
        _article("k1", "IHSG Turun Tekan Saham Bank", "Indeks saham perbankan terkoreksi.", "cnbc", now, topic_id="existing_topic"),
        _article("k2", "Saham Bank Tekan IHSG Hari Ini", "Saham perbankan menekan laju IHSG.", "kompas", now, topic_id="existing_topic"),
        _article("k3", "Harga Emas Antam Naik Tajam", "Logam mulia emas Antam menguat signifikan.", "detik", now),
    ]

    reports = evaluate_thresholds(
        articles,
        thresholds=(0.30, 0.50),
        ngram_ranges=((1, 1), (1, 2)),
        min_cluster_size=2,
    )
    assert len(reports) == 4
    for row in reports:
        assert row["total_articles"] == 3
        assert row["assigned_articles"] + row["singleton_articles"] == 3
        assert 0.0 <= row["assigned_ratio"] <= 1.0


def test_pipeline_run_document_and_repository_lifecycle():
    db = FakeDatabase()
    run_repo = PipelineRunRepository(db=db, ensure_idx=False)
    t0 = datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc)

    doc = PipelineRunDocument(
        run_id="run_test_001",
        dag_id="news_ingestion_pipeline",
        task_id="run_dual_channel_ingestion",
        trigger="airflow",
        status="running",
        started_at=t0,
    )
    assert doc.status == "running"

    run_repo.record_start(
        run_id="run_test_001",
        dag_id="news_ingestion_pipeline",
        task_id="run_dual_channel_ingestion",
        trigger="airflow",
        started_at=t0,
    )
    run_repo.record_finish(
        run_id="run_test_001",
        status="success",
        finished_at=t0 + timedelta(seconds=12),
        duration_seconds=12.34,
        metrics={"total_discovered": 10, "total_saved": 4},
    )

    run_repo.record_start(
        run_id="run_test_002",
        dag_id="news_analytics_pipeline",
        task_id="cluster_and_score_topics",
        trigger="manual",
        started_at=t0 + timedelta(minutes=5),
    )
    run_repo.record_finish(
        run_id="run_test_002",
        status="failed",
        finished_at=t0 + timedelta(minutes=5, seconds=2),
        duration_seconds=2.1,
        error_message="Connection reset",
    )

    all_runs = run_repo.get_recent_runs(limit=10)
    assert [r["run_id"] for r in all_runs] == ["run_test_002", "run_test_001"]
    assert all_runs[0]["status"] == "failed"
    assert all_runs[0]["error_message"] == "Connection reset"
    assert all_runs[1]["status"] == "success"
    assert all_runs[1]["metrics"]["total_saved"] == 4

    failed_only = run_repo.get_recent_runs(status="failed", limit=10)
    assert len(failed_only) == 1
    assert failed_only[0]["dag_id"] == "news_analytics_pipeline"

    # Verify NewsAnalyticsPipeline.run() automatically logs telemetry to `pipeline_runs`.
    analytics_repo = NewsRepository(db=db, ensure_idx=True)
    db["articles"].insert_one(
        _article("tr1", "Saham Bank Naik", "saham bank menguat hari ini", "cnbc", t0)
    )
    db["articles"].insert_one(
        _article("tr2", "Saham Bank Menguat", "saham bank terus naik", "kompas", t0)
    )
    pipeline = NewsAnalyticsPipeline(
        repository=analytics_repo,
        clusterer=TopicClusterer(similarity_threshold=0.35, min_cluster_size=2),
    )
    summary = pipeline.run(batch_time=t0 + timedelta(minutes=10))
    analytics_runs = run_repo.get_recent_runs(
        dag_id="news_analytics_pipeline", status="success", limit=10
    )
    assert len(analytics_runs) == 1
    assert analytics_runs[0]["metrics"]["topics_created"] == summary["topics_created"] == 1
    assert analytics_runs[0]["metrics"]["daily_stats_updated"] == 1
