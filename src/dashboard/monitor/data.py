"""Read-only dashboard queries and FastAPI trend integrations."""
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from pymongo import DESCENDING, MongoClient
from bson import ObjectId
from components.charts import build_daily_chart
from components.kpi_cards import build_kpi_cards
from monitor.api_client import fetch_stats_summary, fetch_topic_articles, fetch_topic_history, fetch_trends


WIB = timezone(timedelta(hours=7))


def _to_wib(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB).replace(tzinfo=None)


def _client():
    return MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27018"), serverSelectionTimeoutMS=2500)


def _day_range(day):
    start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def _topic_key(value):
    return str(value) if value is not None else ""


def _safe_url(value):
    if not isinstance(value, str):
        return ""
    parsed = urlparse(value)
    return value if parsed.scheme in ("http", "https") and parsed.netloc else ""


def _normalize_trend_items(items, limit=5):
    """Filter to `is_trending=True` topics (up to `limit`) and normalize template fields."""
    trending_only = [item for item in items if item.get("is_trending") is True][:limit]
    normalized = []
    for idx, item in enumerate(trending_only, start=1):
        topic_id = _topic_key(item.get("topic_id") or item.get("id"))
        normalized.append({
            "rank": idx,
            "id": topic_id,
            "topic_id": topic_id,
            "label": item.get("label") or topic_id or "Topik tanpa nama",
            "keywords": item.get("keywords") or [],
            "date": item.get("date"),
            "v_24h": int(item.get("v_24h") or 0),
            "window_volume": int(item.get("window_volume") or item.get("v_24h") or 0),
            "baseline_7d": item.get("baseline_7d"),
            "baseline_14d": item.get("baseline_14d"),
            "growth_rate": item.get("growth_rate"),
            "peak_growth_rate": item.get("peak_growth_rate"),
            "trending_days": int(item.get("trending_days") or 0),
            "article_count": int(item.get("article_count") or 0),
            "is_trending": True,
        })
    return normalized


def _query_continuous_trends_fallback(db, window_days, limit=5):
    """Fallback MongoDB aggregation mirroring `GET /api/trends` when FastAPI is unavailable."""
    latest_doc = db.topic_daily_stats.find_one(
        {"date": {"$type": "string"}},
        {"_id": 0, "date": 1},
        sort=[("date", DESCENDING)],
    )
    if not latest_doc or not latest_doc.get("date"):
        return []
    latest_date = str(latest_doc["date"])
    try:
        anchor_dt = datetime.strptime(latest_date, "%Y-%m-%d")
    except ValueError:
        return []
    start_date = (anchor_dt - timedelta(days=window_days - 1)).strftime("%Y-%m-%d")
    sort_stage = {"trending_days": -1, "peak_growth_rate": -1, "article_count": -1, "topic_id": 1}
    pipeline = [
        {"$match": {"date": {"$gte": start_date, "$lte": latest_date}}},
        {"$sort": {"date": -1}},
        {
            "$group": {
                "_id": "$topic_id",
                "topic_id": {"$first": "$topic_id"},
                "date": {"$first": "$date"},
                "v_24h": {"$first": "$v_24h"},
                "window_volume": {"$sum": "$v_24h"},
                "baseline_7d": {"$first": "$baseline_7d"},
                "baseline_14d": {"$first": "$baseline_14d"},
                "growth_rate": {"$first": "$growth_rate"},
                "peak_growth_rate": {"$max": "$growth_rate"},
                "trending_days": {"$sum": {"$cond": ["$is_trending", 1, 0]}},
                "is_trending": {"$max": "$is_trending"},
            }
        },
        {"$match": {"is_trending": True}},
        {
            "$lookup": {
                "from": "topics",
                "localField": "topic_id",
                "foreignField": "topic_id",
                "as": "topic_info",
            }
        },
        {"$unwind": {"path": "$topic_info", "preserveNullAndEmptyArrays": True}},
        {
            "$project": {
                "_id": 0,
                "topic_id": 1,
                "label": {"$ifNull": ["$topic_info.label", "$topic_id"]},
                "keywords": {"$ifNull": ["$topic_info.keywords", []]},
                "article_count": {"$ifNull": ["$topic_info.article_count", "$window_volume"]},
                "date": 1,
                "v_24h": 1,
                "window_volume": 1,
                "baseline_7d": 1,
                "baseline_14d": 1,
                "growth_rate": 1,
                "peak_growth_rate": 1,
                "trending_days": 1,
                "is_trending": 1,
            }
        },
        {"$sort": sort_stage},
        {"$limit": max(1, limit)},
    ]
    return _normalize_trend_items(list(db.topic_daily_stats.aggregate(pipeline)), limit=limit)


def _load_window_trends(db, window, window_days, limit=5):
    """Fetch continuous trending topics via FastAPI `/api/trends`, falling back to MongoDB."""
    api_items = fetch_trends(window=window, limit=limit)
    if api_items is not None:
        return _normalize_trend_items(api_items, limit=limit), "api"
    return _query_continuous_trends_fallback(db, window_days, limit=limit), "fallback"


def load_overview(day=None, source=""):
    client = _client()
    try:
        db = client[os.getenv("MONGO_DB_NAME", "news_monitoring_db")]
        articles = db.articles
        latest = articles.find_one({"published_at": {"$type": "date"}}, {"published_at": 1}, sort=[("published_at", -1)])
        if day is None:
            day = latest["published_at"].date() if latest else datetime.now(timezone.utc).date()
        start, end = _day_range(day)
        sources = sorted(s for s in articles.distinct("source") if isinstance(s, str) and s)
        base = {"published_at": {"$gte": start, "$lt": end}}
        if source:
            base["source"] = source
        total = articles.count_documents(base)
        topic_rows = list(articles.aggregate([
            {"$match": {**base, "topic_id": {"$ne": None}}},
            {"$group": {"_id": "$topic_id", "count": {"$sum": 1}, "sources": {"$addToSet": "$source"}}},
        ]))
        ids = [row["_id"] for row in topic_rows]
        topic_docs = list(db.topics.find({"$or": [{"topic_id": {"$in": [_topic_key(x) for x in ids]}}, {"_id": {"$in": ids}}]}, {"centroid_vector": 0})) if ids else []
        topics = {_topic_key(doc.get("topic_id", doc.get("_id"))): doc for doc in topic_docs}
        stats = {}
        if not source and ids:
            stats = {_topic_key(row.get("topic_id")): row for row in db.topic_daily_stats.find({"date": day.isoformat(), "topic_id": {"$in": ids}})}
        ranked = []
        for row in topic_rows:
            key = _topic_key(row["_id"])
            topic = topics.get(key, {})
            stat = stats.get(key, {})
            media = sorted(str(s) for s in row["sources"] if s)
            ranked.append({
                "id": key,
                "label": topic.get("label") or topic.get("topic_name") or "Topik tanpa nama",
                "count": row["count"],
                "media_count": len(media),
                "sources": media,
                "score": topic.get("trend_score"),
                "growth": stat.get("growth_rate") if stat.get("growth_rate") is not None else stat.get("growth_percentage"),
                "baseline": stat.get("baseline_7d") if stat.get("baseline_7d") is not None else stat.get("baseline_7d_avg"),
                "partial_baseline": stat.get("partial_baseline", False),
                "is_trending": stat.get("is_trending"),
                "keywords": topic.get("keywords", []),
            })
        ranked.sort(
            key=lambda x: (
                x["is_trending"] is True,
                x["growth"] is not None,
                x["growth"] if x["growth"] is not None else (x["score"] or 0),
                x["count"],
            ),
            reverse=True,
        )
        for idx, item in enumerate(ranked, start=1):
            item["rank"] = idx

        chart_start = start - timedelta(days=6)
        chart_match = {"published_at": {"$gte": chart_start, "$lt": end}}
        if source:
            chart_match["source"] = source
        daily = list(articles.aggregate([
            {"$match": chart_match},
            {"$group": {"_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$published_at", "timezone": "UTC"}}, "count": {"$sum": 1}}},
        ]))
        chart = build_daily_chart(day, daily)
        cards = build_kpi_cards(total, ranked, bool(stats))
        metrics = {card["key"]: card["value"] for card in cards}

        trends_7d, src_7d = _load_window_trends(db, "7d", 7, limit=5)
        trends_14d, src_14d = _load_window_trends(db, "14d", 14, limit=5)
        trends_source = "api" if (src_7d == "api" and src_14d == "api") else "fallback"
        api_summary = fetch_stats_summary()

        return {
            "day": day, "sources": sources, "source": source, "cards": cards, **metrics,
            "ranked": ranked, "chart": chart, "latest": latest["published_at"] if latest else None,
            "latest_wib": _to_wib(latest["published_at"]) if latest else None,
            "has_daily_stats": bool(stats),
            "trends_7d": trends_7d,
            "trends_14d": trends_14d,
            "trends_source": trends_source,
            "api_summary": api_summary,
        }
    finally:
        client.close()


def _parse_iso_utc(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        return None


def load_topic(topic_id, day, source="", window=""):
    client = _client()
    try:
        db = client[os.getenv("MONGO_DB_NAME", "news_monitoring_db")]
        keys = [topic_id]
        if ObjectId.is_valid(topic_id):
            keys.append(ObjectId(topic_id))
        topic = db.topics.find_one({"$or": [{"topic_id": topic_id}, {"_id": {"$in": keys}}]}, {"centroid_vector": 0})
        canonical_topic_id = _topic_key((topic or {}).get("topic_id") or topic_id)
        articles = []
        used_api_articles = False

        if window == "all" and not source:
            api_articles = fetch_topic_articles(canonical_topic_id, limit=200)
            if api_articles is not None and len(api_articles) < 200:
                used_api_articles = True
                for doc in api_articles:
                    articles.append({
                        "title": doc.get("title") or "Tanpa judul",
                        "url": _safe_url(doc.get("url")),
                        "source": doc.get("source") or "Sumber tidak diketahui",
                        "published_at": _parse_iso_utc(doc.get("published_at")),
                    })

        if not used_api_articles:
            if window == "all":
                query = {"topic_id": {"$in": keys}}
                article_limit = 500
            else:
                end_start, end = _day_range(day)
                if window == "7d":
                    start = end_start - timedelta(days=6)
                elif window == "14d":
                    start = end_start - timedelta(days=13)
                else:
                    start = end_start
                query = {"topic_id": {"$in": keys}, "published_at": {"$gte": start, "$lt": end}}
                article_limit = 500 if window in ("7d", "14d") else 100
            if source:
                query["source"] = source
            for doc in db.articles.find(query, {"title": 1, "url": 1, "source": 1, "published_at": 1}).sort("published_at", -1).limit(article_limit):
                articles.append({"title": doc.get("title") or "Tanpa judul", "url": _safe_url(doc.get("url")), "source": doc.get("source") or "Sumber tidak diketahui", "published_at": doc.get("published_at")})

        history = fetch_topic_history(canonical_topic_id, days=14) or []
        return {"topic": topic or {}, "articles": articles, "history": history}
    finally:
        client.close()
