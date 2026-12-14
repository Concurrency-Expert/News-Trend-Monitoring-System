"""Smoke test against a disposable MongoDB database in the Compose network."""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pymongo import MongoClient

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "news_dashboard.settings")
os.environ["MONGO_DB_NAME"] = "news_monitoring_dashboard_test"

import django
django.setup()

from django.test import Client
from django.test.utils import setup_test_environment


mongo = MongoClient(os.environ["MONGO_URI"], serverSelectionTimeoutMS=5000)
db = mongo[os.environ["MONGO_DB_NAME"]]
try:
    setup_test_environment()
    mongo.admin.command("ping")
    date = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    db.topics.insert_one({"topic_id": "test-topic", "label": "Energi bersih", "trend_score": 2.4})
    db.articles.insert_many([
        {"topic_id": "test-topic", "title": "Berita Kompas", "source": "Kompas.com",
         "url": "https://example.com/kompas", "published_at": date},
        {"topic_id": "test-topic", "title": "Berita Tempo", "source": "Tempo.co",
         "url": "https://example.com/tempo", "published_at": date},
    ])
    db.topic_daily_stats.insert_one({"topic_id": "test-topic", "date": "2026-12-10",
                                     "growth_percentage": 100.0, "is_trending": True})
    browser = Client()
    overview = browser.get("/?date=2026-12-10")
    assert overview.status_code == 200
    assert b"Energi bersih" in overview.content
    assert b"100,0%" in overview.content or b"100.0%" in overview.content
    assert overview.context["total"] == 2
    assert overview.context["source_count"] == 2
    assert overview.context["cards"][0]["value"] == 2
    assert overview.context["cards"][3]["value"] == 1
    assert overview.context["chart"][-1]["count"] == 2
    filtered = browser.get("/?date=2026-12-10&source=Kompas.com")
    assert filtered.status_code == 200
    assert filtered.context["total"] == 1
    detail = browser.get("/topics/test-topic/?date=2026-12-10")
    assert detail.status_code == 200
    assert b"Berita Kompas" in detail.content and b"Berita Tempo" in detail.content
    print("MongoDB ping, overview, source filter, daily stats, and topic articles: OK")
finally:
    mongo.drop_database(os.environ["MONGO_DB_NAME"])
    mongo.close()
