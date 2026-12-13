"""Exercise the unmerged ingestion/NLP snapshots against a disposable MongoDB database.

Run from the repository root with the dependencies in ../.integration-deps installed.
The docs snapshots are imported read-only; no network scraping is performed.
"""
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
DASHBOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DASHBOARD))
sys.path.insert(0, str(DASHBOARD / ".integration-deps"))
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27018")
os.environ["MONGO_DB_NAME"] = "news_monitoring_docs_integration_test"
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from pymongo import MongoClient


def ingestion():
    sys.path.insert(0, str(ROOT / "docs" / "ingestion"))
    from unittest.mock import patch
    from src.ingestion.pipeline import NewsIngestionPipeline
    from src.ingestion.preprocessor import generate_url_hash
    from src.ingestion.scrapers.factory import ScraperFactory

    now = datetime.now(timezone.utc)

    class Strategy:
        def extract_index_urls(self):
            return []

        def scrape_article_detail(self, url):
            return {
                "title": "Pemerintah umumkan kebijakan energi terbarukan nasional",
                "clean_text": "Pemerintah mengumumkan kebijakan energi terbarukan nasional untuk listrik bersih.",
            }

    with MongoClient(os.environ["MONGO_URI"]) as mongo:
        pipeline = NewsIngestionPipeline(mongo_client=mongo)

        def feed(source):
            return [
                {"url_hash": generate_url_hash(url), "url": url,
                 "title": "Pemerintah umumkan kebijakan energi terbarukan nasional",
                 "published_at": now, "source": source}
                for url in [f"https://example.com/{source}/{i}" for i in range(2)]
            ]

        pipeline.rss_fetcher.fetch_feeds_by_source = feed
        with patch.object(ScraperFactory, "get_strategy", return_value=Strategy()):
            assert pipeline.run_portal("kompas")["saved"] == 2
            assert pipeline.run_portal("republika")["saved"] == 2
            assert pipeline.run_portal("kompas")["saved"] == 0
        assert mongo[os.environ["MONGO_DB_NAME"]].articles.count_documents({}) == 4
    print("Ingestion snapshot: 4 articles, duplicate rerun: 0 new articles")


def nlp():
    sys.path.insert(0, str(ROOT / "docs" / "nlp"))
    from src.analytics.pipeline import NewsAnalyticsPipeline

    result = NewsAnalyticsPipeline().run(batch_time=datetime.now(timezone.utc))
    assert result["assigned_articles"] >= 2, result
    assert result["topics_created"] >= 1, result
    with MongoClient(os.environ["MONGO_URI"]) as mongo:
        db = mongo[os.environ["MONGO_DB_NAME"]]
        assert db.topics.count_documents({}) >= 1
        assert db.articles.count_documents({"topic_id": {"$ne": None}}) >= 2
    print(f"NLP snapshot: {result['assigned_articles']} assigned, {result['topics_created']} topics")


def dashboard():
    from monitor.data import load_overview, load_topic

    day = datetime.now(timezone.utc).date()
    overview = load_overview(day)
    assert overview["total"] == 4, overview
    assert overview["topic_count"] >= 1, overview
    assert overview["source_count"] == 2, overview
    assert overview["cards"][0]["value"] == 4, overview
    assert overview["cards"][3]["value"] is None, overview
    assert overview["chart"][-1]["count"] == 4, overview
    assert overview["ranked"][0]["score"] is not None, overview
    detail = load_topic(overview["ranked"][0]["id"], day)
    assert len(detail["articles"]) >= 2, detail
    assert load_overview(day, "kompas")["total"] == 2
    print("Dashboard: articles, topics, current NLP score, sources, filter, detail: OK")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode == "all":
        with MongoClient(os.environ["MONGO_URI"], serverSelectionTimeoutMS=5000) as mongo:
            mongo.admin.command("ping")
            mongo.drop_database(os.environ["MONGO_DB_NAME"])
            try:
                for stage in ("ingestion", "nlp", "dashboard"):
                    subprocess.run([sys.executable, __file__, stage], check=True, env=os.environ.copy())
            finally:
                mongo.drop_database(os.environ["MONGO_DB_NAME"])
    elif mode == "ingestion":
        ingestion()
    elif mode == "nlp":
        nlp()
    elif mode == "dashboard":
        dashboard()
    else:
        raise SystemExit(f"Unknown mode: {mode}")
