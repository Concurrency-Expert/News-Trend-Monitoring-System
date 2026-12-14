"""Read-only dashboard queries for the shared MongoDB schema."""
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from pymongo import MongoClient
from bson import ObjectId
from components.charts import build_daily_chart
from components.kpi_cards import build_kpi_cards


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
        ranked.sort(key=lambda x: (x["growth"] is not None, x["growth"] if x["growth"] is not None else (x["score"] or 0), x["count"]), reverse=True)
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
        return {
            "day": day, "sources": sources, "source": source, "cards": cards, **metrics,
            "ranked": ranked, "chart": chart, "latest": latest["published_at"] if latest else None,
            "has_daily_stats": bool(stats),
        }
    finally:
        client.close()


def load_topic(topic_id, day, source=""):
    client = _client()
    try:
        db = client[os.getenv("MONGO_DB_NAME", "news_monitoring_db")]
        keys = [topic_id]
        if ObjectId.is_valid(topic_id):
            keys.append(ObjectId(topic_id))
        topic = db.topics.find_one({"$or": [{"topic_id": topic_id}, {"_id": {"$in": keys}}]}, {"centroid_vector": 0})
        start, end = _day_range(day)
        query = {"topic_id": {"$in": keys}, "published_at": {"$gte": start, "$lt": end}}
        if source:
            query["source"] = source
        articles = []
        for doc in db.articles.find(query, {"title": 1, "url": 1, "source": 1, "published_at": 1}).sort("published_at", -1).limit(100):
            articles.append({"title": doc.get("title") or "Tanpa judul", "url": _safe_url(doc.get("url")), "source": doc.get("source") or "Sumber tidak diketahui", "published_at": doc.get("published_at")})
        return {"topic": topic or {}, "articles": articles}
    finally:
        client.close()
