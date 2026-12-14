"""End-to-end Medallion integration tests: Bronze -> Silver -> Gold -> FastAPI + DAGs."""

from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta, timezone
import json
from typing import Any, Optional

from fastapi import FastAPI

from airflow.dags.news_analytics_dag import run_news_analytics
from src.analytics.pipeline import NewsAnalyticsPipeline
from src.analytics.topic_clusterer import TopicClusterer
from src.analytics.trend_calculator import TrendCalculator
from src.api.main import create_app
from src.api.routes import get_repository
from src.api.schemas import (
    ArticleDocument,
    StatsSummaryResponse,
    TopicArticlesResponse,
    TopicHistoryResponse,
    TrendsResponse,
)
from src.database.repository import NewsDatabaseRepository, NewsRepository


def _match_query(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for field, cond in (query or {}).items():
        val = doc.get(field)
        if isinstance(cond, dict):
            for op, target in cond.items():
                if op == "$gte" and (val is None or val < target):
                    return False
                if op == "$lte" and (val is None or val > target):
                    return False
                if op == "$lt" and (val is None or val >= target):
                    return False
                if op == "$gt" and (val is None or val <= target):
                    return False
                if op == "$in" and val not in target:
                    return False
        elif val != cond:
            return False
    return True


def _project_doc(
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


def _resolve_expr(doc: dict[str, Any], expr: Any) -> Any:
    if isinstance(expr, str) and expr.startswith("$"):
        cur: Any = doc
        for part in expr[1:].split("."):
            if isinstance(cur, dict):
                cur = cur.get(part)
            else:
                return None
        return cur
    if isinstance(expr, dict) and "$ifNull" in expr:
        for candidate in expr["$ifNull"]:
            val = _resolve_expr(doc, candidate)
            if val is not None:
                return val
        return None
    return expr


class _InMemoryCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, key_or_list: Any, direction: int = 1) -> _InMemoryCursor:
        specs = (
            key_or_list
            if isinstance(key_or_list, list)
            else [(key_or_list, direction)]
        )
        for field, order in reversed(specs):
            reverse = int(order) < 0
            self._docs.sort(
                key=lambda d: (d.get(field) is None, d.get(field)),
                reverse=reverse,
            )
        return self

    def limit(self, n: int) -> _InMemoryCursor:
        self._docs = self._docs[:n]
        return self

    def __iter__(self):
        return iter(self._docs)


class _InMemoryCollection:
    def __init__(self, name: str, db: _InMemoryDatabase) -> None:
        self.name = name
        self._db = db
        self.docs: list[dict[str, Any]] = []
        self.indexes: list[Any] = []

    def create_index(self, keys: Any, **kwargs: Any) -> str:
        self.indexes.append((keys, kwargs))
        return f"idx_{len(self.indexes)}"

    def insert_one(self, doc: dict[str, Any]) -> None:
        copied = copy.deepcopy(doc)
        copied.setdefault("_id", len(self.docs) + 1)
        self.docs.append(copied)

    def count_documents(self, query: dict[str, Any]) -> int:
        return sum(1 for doc in self.docs if _match_query(doc, query))

    def find(
        self,
        query: Optional[dict[str, Any]] = None,
        projection: Optional[dict[str, int]] = None,
    ) -> _InMemoryCursor:
        matched = [
            _project_doc(doc, projection)
            for doc in self.docs
            if _match_query(doc, query or {})
        ]
        return _InMemoryCursor(matched)

    def find_one(
        self,
        query: Optional[dict[str, Any]] = None,
        projection: Optional[dict[str, int]] = None,
        sort: Optional[list[tuple[str, int]]] = None,
    ) -> Optional[dict[str, Any]]:
        cursor = self.find(query, projection)
        if sort:
            cursor = cursor.sort(sort)
        rows = list(cursor.limit(1))
        return rows[0] if rows else None

    def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        upsert: bool = False,
    ) -> Any:
        matched = 0
        modified = 0
        upserted = 0
        for doc in self.docs:
            if _match_query(doc, query):
                matched = 1
                if "$set" in update:
                    doc.update(copy.deepcopy(update["$set"]))
                    modified = 1
                break
        if matched == 0 and upsert:
            new_doc = copy.deepcopy(query)
            if "$set" in update:
                new_doc.update(copy.deepcopy(update["$set"]))
            new_doc.setdefault("_id", len(self.docs) + 1)
            self.docs.append(new_doc)
            upserted = 1
        return type(
            "UpdateRes",
            (),
            {
                "matched_count": matched,
                "modified_count": modified,
                "upserted_count": upserted,
            },
        )()

    def update_many(self, query: dict[str, Any], update: dict[str, Any]) -> Any:
        modified = 0
        for doc in self.docs:
            if _match_query(doc, query) and "$set" in update:
                doc.update(copy.deepcopy(update["$set"]))
                modified += 1
        return type("UpdateManyRes", (), {"modified_count": modified})()

    def bulk_write(self, ops: list[Any], ordered: bool = False) -> Any:
        del ordered
        modified = 0
        upserted = 0
        for op in ops:
            res = self.update_one(op._filter, op._doc, upsert=bool(op._upsert))
            modified += res.modified_count
            upserted += res.upserted_count
        return type(
            "BulkRes",
            (),
            {"modified_count": modified, "upserted_count": upserted},
        )()

    def aggregate(self, pipeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows = [copy.deepcopy(d) for d in self.docs]
        for stage in pipeline:
            if "$match" in stage:
                rows = [r for r in rows if _match_query(r, stage["$match"])]
            elif "$sort" in stage:
                specs = list(stage["$sort"].items())
                for field, order in reversed(specs):
                    rows.sort(
                        key=lambda r: (r.get(field) is None, r.get(field)),
                        reverse=int(order) < 0,
                    )
            elif "$group" in stage:
                spec = stage["$group"]
                grouped: dict[Any, list[dict[str, Any]]] = {}
                for r in rows:
                    gid = _resolve_expr(r, spec["_id"])
                    grouped.setdefault(gid, []).append(r)
                out: list[dict[str, Any]] = []
                for gid, members in grouped.items():
                    gdoc: dict[str, Any] = {"_id": gid}
                    for out_field, agg_expr in spec.items():
                        if out_field == "_id":
                            continue
                        if "$first" in agg_expr:
                            gdoc[out_field] = _resolve_expr(
                                members[0], agg_expr["$first"]
                            )
                        elif "$max" in agg_expr:
                            vals = [
                                _resolve_expr(m, agg_expr["$max"])
                                for m in members
                            ]
                            non_null = [v for v in vals if v is not None]
                            gdoc[out_field] = max(non_null) if non_null else None
                        elif "$sum" in agg_expr:
                            target = agg_expr["$sum"]
                            if isinstance(target, (int, float)):
                                gdoc[out_field] = len(members) * target
                            elif isinstance(target, dict) and "$cond" in target:
                                cond_expr, true_val, false_val = target["$cond"]
                                gdoc[out_field] = sum(
                                    true_val if _resolve_expr(m, cond_expr) else false_val
                                    for m in members
                                )
                            else:
                                gdoc[out_field] = sum(
                                    _resolve_expr(m, target) or 0 for m in members
                                )
                    out.append(gdoc)
                rows = out
            elif "$lookup" in stage:
                spec = stage["$lookup"]
                foreign_col = self._db[spec["from"]]
                for r in rows:
                    local_val = r.get(spec["localField"])
                    r[spec["as"]] = [
                        copy.deepcopy(fdoc)
                        for fdoc in foreign_col.docs
                        if fdoc.get(spec["foreignField"]) == local_val
                    ]
            elif "$unwind" in stage:
                spec = stage["$unwind"]
                path_key = spec["path"].lstrip("$")
                preserve = spec.get("preserveNullAndEmptyArrays", False)
                unwound: list[dict[str, Any]] = []
                for r in rows:
                    arr = r.get(path_key)
                    if arr:
                        for item in arr:
                            nr = copy.deepcopy(r)
                            nr[path_key] = item
                            unwound.append(nr)
                    elif preserve:
                        nr = copy.deepcopy(r)
                        nr[path_key] = None
                        unwound.append(nr)
                rows = unwound
            elif "$project" in stage:
                spec = stage["$project"]
                projected: list[dict[str, Any]] = []
                for r in rows:
                    pdoc: dict[str, Any] = {}
                    for k, rule in spec.items():
                        if k == "_id" and rule == 0:
                            continue
                        if rule == 1:
                            if k in r:
                                pdoc[k] = r[k]
                        else:
                            pdoc[k] = _resolve_expr(r, rule)
                    projected.append(pdoc)
                rows = projected
            elif "$limit" in stage:
                rows = rows[: int(stage["$limit"])]
        return rows


class _InMemoryDatabase:
    def __init__(self) -> None:
        self._cols: dict[str, _InMemoryCollection] = {}

    def __getitem__(self, name: str) -> _InMemoryCollection:
        if name not in self._cols:
            self._cols[name] = _InMemoryCollection(name, self)
        return self._cols[name]


def _asgi_get(app: FastAPI, path: str, query_string: str = "") -> tuple[int, Any]:
    async def _call() -> tuple[int, Any]:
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
            m.get("body", b"")
            for m in messages
            if m["type"] == "http.response.body"
        )
        return status_code, json.loads(body.decode("utf-8"))

    return asyncio.run(_call())


def test_compute_daily_stats_sma_laplace_growth_and_trending_rules() -> None:
    calc = TrendCalculator()
    day2 = datetime(2026, 11, 8, 23, 0, tzinfo=timezone.utc)
    topics = [
        {
            "topic_id": "topik_trending",
            "status": "active",
            "first_seen_at": day2 - timedelta(days=7),
            "last_updated_at": day2,
        },
        {
            "topic_id": "topik_small",
            "status": "active",
            "first_seen_at": day2,
            "last_updated_at": day2,
        },
    ]

    # 7 prior days summing to 30 -> SMA_7 = round(30 / 7, 2) = 4.29
    prior_stats = [
        {
            "topic_id": "topik_trending",
            "date": (day2.date() - timedelta(days=i)).strftime("%Y-%m-%d"),
            "v_24h": vol,
        }
        for i, vol in enumerate([5, 4, 4, 4, 4, 4, 5], start=1)
    ]

    # 6 recent articles for topik_trending (>= 5) and 3 for topik_small (< 5)
    articles = [
        {
            "url_hash": f"tr_{i}",
            "topic_id": "topik_trending",
            "published_at": day2 - timedelta(hours=i),
        }
        for i in range(1, 7)
    ] + [
        {
            "url_hash": f"sm_{i}",
            "topic_id": "topik_small",
            "published_at": day2 - timedelta(hours=i),
        }
        for i in range(1, 4)
    ]

    stats = calc.compute_daily_stats(
        topics, articles, prior_stats=prior_stats, now_utc=day2
    )
    by_id = {row["topic_id"]: row for row in stats}

    # topik_small: cold-start day 1 -> baseline_7d = 0.0, growth = +300%, but v_24h = 3 < 5 -> NOT trending
    assert by_id["topik_small"]["v_24h"] == 3
    assert by_id["topik_small"]["baseline_7d"] == 0.0
    assert by_id["topik_small"]["growth_rate"] == 300.0
    assert by_id["topik_small"]["is_trending"] is False

    # topik_trending: v_24h = 6, baseline_7d = 4.29 -> growth = (6 - 4.29)/(4.29 + 1)*100 = 32.33% -> False
    assert by_id["topik_trending"]["v_24h"] == 6
    assert by_id["topik_trending"]["baseline_7d"] == 4.29
    assert by_id["topik_trending"]["is_trending"] is False

    # Add 8 more articles (total v_24h = 14): growth = (14 - 4.29)/5.29*100 = 183.55% >= 50% and 14 >= 5 -> True
    more_articles = articles + [
        {
            "url_hash": f"tr_extra_{i}",
            "topic_id": "topik_trending",
            "published_at": day2 - timedelta(minutes=10 * i),
        }
        for i in range(1, 9)
    ]
    stats_burst = calc.compute_daily_stats(
        topics, more_articles, prior_stats=prior_stats, now_utc=day2
    )
    burst_by_id = {row["topic_id"]: row for row in stats_burst}
    assert burst_by_id["topik_trending"]["v_24h"] == 14
    assert burst_by_id["topik_trending"]["growth_rate"] == 183.55
    assert burst_by_id["topik_trending"]["is_trending"] is True


def test_end_to_end_bronze_silver_gold_to_fastapi_serving() -> None:
    db = _InMemoryDatabase()
    analytics_repo = NewsRepository(db=db, ensure_idx=True)
    serving_repo = NewsDatabaseRepository(db=db)

    # Day 1 (2026-11-10): 2 articles form initial topic on "Subsidi Energi"
    day1 = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
    day1_articles = [
        ArticleDocument(
            url_hash="d1_a1",
            title="Pemerintah Tetapkan Skema Subsidi Energi Baru",
            clean_text="Kementerian ESDM menetapkan kebijakan skema subsidi energi terbarukan nasional.",
            url="https://kompas.com/read/d1_a1",
            source="kompas",
            published_at=day1 - timedelta(hours=2),
        ),
        ArticleDocument(
            url_hash="d1_a2",
            title="Skema Subsidi Energi Baru Resmi Ditetapkan Pemerintah",
            clean_text="Kebijakan skema subsidi energi terbarukan resmi ditetapkan Kementerian ESDM.",
            url="https://cnbcindonesia.com/news/d1_a2",
            source="cnbc",
            published_at=day1 - timedelta(hours=1),
        ),
    ]
    for doc in day1_articles:
        db["articles"].insert_one(doc.model_dump())

    pipeline = NewsAnalyticsPipeline(
        repository=analytics_repo,
        clusterer=TopicClusterer(similarity_threshold=0.35, min_cluster_size=2),
    )
    summary_d1 = pipeline.run(batch_time=day1)
    assert summary_d1["topics_created"] == 1
    assert summary_d1["daily_stats_updated"] == 1

    # Day 2 (2026-11-11): 6 new articles across all 4 portals trigger is_trending = True
    day2 = datetime(2026, 11, 11, 15, 0, tzinfo=timezone.utc)
    portals = ["kompas", "detik", "republika", "cnbc", "kompas", "detik"]
    for idx, portal in enumerate(portals, start=1):
        art = ArticleDocument(
            url_hash=f"d2_a{idx}",
            title=f"Lonjakan Pembahasan Skema Subsidi Energi Nasional Bagian {idx}",
            clean_text="Pemerintah dan Kementerian ESDM mematangkan aturan skema subsidi energi terbarukan.",
            url=f"https://{portal}.example.id/d2_a{idx}",
            source=portal,
            published_at=day2 - timedelta(minutes=25 * idx),
        )
        db["articles"].insert_one(art.model_dump())

    summary_d2 = pipeline.run(batch_time=day2)
    assert summary_d2["assigned_articles"] == 6
    assert summary_d2["daily_stats_updated"] == 1

    # Verify FastAPI endpoints read populated Silver + Gold data seamlessly
    app = create_app()
    app.dependency_overrides[get_repository] = lambda: serving_repo

    status_trends, body_trends = _asgi_get(app, "/api/trends", "window=7d&limit=10")
    assert status_trends == 200
    trends = TrendsResponse(**body_trends)
    assert trends.total == 1
    top_item = trends.items[0]
    assert top_item.v_24h == 6
    assert top_item.window_volume == 8  # 2 (Day 1) + 6 (Day 2)
    assert top_item.baseline_7d == 2.0
    assert top_item.growth_rate == 133.33  # (6 - 2.0) / (2.0 + 1.0) * 100
    assert top_item.peak_growth_rate == 200.0
    assert top_item.trending_days == 1
    assert top_item.is_trending is True

    topic_id = top_item.topic_id

    status_hist, body_hist = _asgi_get(app, f"/api/topics/{topic_id}/history", "days=14")
    assert status_hist == 200
    history = TopicHistoryResponse(**body_hist)
    assert [p.date for p in history.history] == ["2026-11-10", "2026-11-11"]
    assert [p.v_24h for p in history.history] == [2, 6]

    status_arts, body_arts = _asgi_get(app, f"/api/topics/{topic_id}/articles", "limit=20")
    assert status_arts == 200
    articles_resp = TopicArticlesResponse(**body_arts)
    assert articles_resp.total == 8

    status_sum, body_sum = _asgi_get(app, "/api/stats/summary")
    assert status_sum == 200
    stats_summary = StatsSummaryResponse(**body_sum)
    assert stats_summary.total_articles == 8
    assert stats_summary.unassigned_articles == 0
    assert stats_summary.active_topics == 1
    assert stats_summary.trending_topics_count == 1


def test_analytics_dag_callable_passes_logical_date(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class _DummyPipeline:
        def run(self, batch_time=None, force_rebuild=False):
            captured["batch_time"] = batch_time
            return {"ok": True}

    monkeypatch.setattr(
        "airflow.dags.news_analytics_dag.NewsAnalyticsPipeline", _DummyPipeline
    )
    ts = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
    out = run_news_analytics(logical_date=ts)
    assert out == {"ok": True}
    assert captured["batch_time"] == ts


def test_daily_stats_no_cross_midnight_double_counting() -> None:
    db = _InMemoryDatabase()
    analytics_repo = NewsRepository(db=db, ensure_idx=True)
    serving_repo = NewsDatabaseRepository(db=db)
    calc = TrendCalculator()

    topic_id = "topik_20261213_001"
    day1 = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    pub_time = datetime(2026, 12, 13, 9, 0, tzinfo=timezone.utc)
    topics = [
        {
            "topic_id": topic_id,
            "label": "Bandung TNI",
            "keywords": ["bandung", "tni"],
            "centroid_vector": [1.0],
            "status": "active",
            "article_count": 8,
            "first_seen_at": pub_time,
            "last_updated_at": pub_time,
        }
    ]
    db["topics"].insert_one(topics[0])
    articles = [
        ArticleDocument(
            url_hash=f"bm_{i}",
            title=f"Berita Bandung TNI {i}",
            clean_text="Isi berita bandung tni.",
            url=f"https://kompas.com/bm_{i}",
            source="kompas",
            published_at=pub_time,
            topic_id=topic_id,
        ).model_dump()
        for i in range(8)
    ]

    # Day 1 (2026-12-13): 8 articles published -> v_24h=8, daily_volume=8
    d1_stats = calc.compute_daily_stats(topics, articles, prior_stats=[], now_utc=day1)
    assert len(d1_stats) == 1
    assert d1_stats[0]["v_24h"] == 8
    assert d1_stats[0]["daily_volume"] == 8
    analytics_repo.upsert_daily_stats(d1_stats)

    # Day 2 (2026-12-14 05:16 UTC, 0 new articles): still inside 24h rolling window,
    # so v_24h=8, but UTC calendar-day daily_volume=0 (no double-counting in 7d).
    day2 = datetime(2026, 12, 14, 5, 16, tzinfo=timezone.utc)
    d2_stats = calc.compute_daily_stats(
        topics, articles, prior_stats=d1_stats, now_utc=day2
    )
    assert len(d2_stats) == 1
    assert d2_stats[0]["v_24h"] == 8
    assert d2_stats[0]["daily_volume"] == 0
    analytics_repo.upsert_daily_stats(d2_stats)

    trends_7d = serving_repo.daily_stats.get_trends(window="7d", limit=10)
    assert len(trends_7d) == 1
    assert trends_7d[0]["window_volume"] == 8
    trends_24h = serving_repo.daily_stats.get_trends(window="24h", limit=10)
    assert len(trends_24h) == 1
    assert trends_24h[0]["window_volume"] == 8

    # Day 3 (2026-12-15 10:00 UTC): prior daily_volume [8, 0] -> baseline_7d = 4.0
    day3 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    prior_for_d3 = analytics_repo.get_daily_stats_for_topics(
        [topic_id], since_date="2026-12-01", before_date="2026-12-15"
    )
    d3_stats = calc.compute_daily_stats(
        topics, articles, prior_stats=prior_for_d3, now_utc=day3
    )
    assert len(d3_stats) == 1
    assert d3_stats[0]["daily_volume"] == 0
    assert d3_stats[0]["baseline_7d"] == 4.0