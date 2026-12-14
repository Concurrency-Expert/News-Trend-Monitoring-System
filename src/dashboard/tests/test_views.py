from datetime import date, datetime, timezone
import os
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, Client
from pymongo.errors import ServerSelectionTimeoutError

from monitor.data import _safe_url
from monitor.pipeline_data import (
    _discover_dag_specs,
    _find_dags_dir,
    _humanize_cron,
    build_pipeline_error_context,
)
from components.charts import build_daily_chart
from components.kpi_cards import build_kpi_cards


class DashboardTests(SimpleTestCase):
    def setUp(self):
        self.client = Client()

    @patch("monitor.views.load_overview")
    def test_overview_renders_real_query_result_and_filters(self, load):
        payload = {
            "day": date(2026, 12, 10), "source": "Kompas.com", "sources": ["Kompas.com"],
            "total": 3, "topic_count": 1, "source_count": 1, "trending_count": 0,
            "has_daily_stats": False, "latest": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "chart": [{"date": "2026-12-10", "count": 3}],
            "ranked": [{"id": "topic-1", "label": "Energi bersih", "count": 3,
                        "media_count": 1, "sources": ["Kompas.com"],
                        "is_trending": None, "keywords": ["energi"], "score": 2.5, "growth": None}],
        }
        payload["cards"] = build_kpi_cards(3, payload["ranked"], False)
        load.return_value = payload
        response = self.client.get("/?date=2026-12-10&source=Kompas.com")
        self.assertEqual(response.status_code, 200)
        load.assert_called_once_with(date(2026, 12, 10), "Kompas.com")
        self.assertContains(response, "Energi bersih")
        self.assertContains(response, "topic-1")
        self.assertContains(response, '"count": 3', html=False)
        self.assertContains(response, "Menunggu statistik harian")

    @patch("monitor.views.load_overview", side_effect=ServerSelectionTimeoutError("unavailable"))
    def test_database_outage_has_visible_status(self, _load):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "MongoDB belum dapat dihubungi")

    @patch("monitor.views.load_overview")
    def test_ajax_filter_returns_only_updated_dashboard_content(self, load):
        load.return_value = {
            "day": date(2026, 12, 9), "source": "Kompas.com", "sources": ["Kompas.com"],
            "total": 2, "has_daily_stats": False, "latest": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "chart": [{"date": "2026-12-09", "count": 2}], "ranked": [],
            "cards": build_kpi_cards(2, [], False),
        }
        response = self.client.get(
            "/?date=2026-12-09&source=Kompas.com",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        load.assert_called_once_with(date(2026, 12, 9), "Kompas.com")
        self.assertContains(response, 'id="overview-fragment"')
        self.assertContains(response, 'data-day="2026-12-09"')
        self.assertContains(response, 'value="2026-12-09"')
        self.assertContains(response, '"count": 2', html=False)
        self.assertNotContains(response, "<html")
        self.assertNotContains(response, 'src="/static/monitor/chart.js"')

    @patch("monitor.views.load_topic")
    def test_topic_detail_links_to_source(self, load):
        load.return_value = {"topic": {"label": "Energi bersih"}, "articles": [
            {"title": "Kabar energi", "source": "Kompas.com", "url": "https://example.com/news",
             "published_at": datetime(2026, 12, 10, tzinfo=timezone.utc)}]}
        response = self.client.get("/topics/topic-1/?date=2026-12-10")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "https://example.com/news")
        self.assertEqual(self.client.get("/topics/topic-1/").status_code, 404)

    def test_only_http_article_links_are_allowed(self):
        self.assertEqual(_safe_url("javascript:alert(1)"), "")
        self.assertEqual(_safe_url("https://example.com/story"), "https://example.com/story")

    def test_chart_includes_dates_without_articles_and_trending_remains_unknown(self):
        series = build_daily_chart(date(2026, 12, 10), [{"_id": "2026-12-10", "count": 3}])
        self.assertEqual(len(series), 7)
        self.assertEqual(series[0], {"date": "2026-12-04", "count": 0})
        self.assertEqual(series[-1], {"date": "2026-12-10", "count": 3})
        cards = build_kpi_cards(3, [{"sources": ["Kompas.com"], "is_trending": None}], False)
        self.assertEqual(cards[2]["value"], 1)
        self.assertIsNone(cards[3]["value"])

    @patch("monitor.views.load_pipeline_overview")
    def test_pipeline_monitor_renders_dags_and_run_history(self, load):
        now = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)
        load.return_value = {
            "dags": [
                {
                    "dag_id": "news_ingestion_pipeline",
                    "task_id": "run_dual_channel_ingestion",
                    "layer": "BRONZE",
                    "schedule": "0 */3 * * *",
                    "schedule_label": "Setiap 3 jam",
                    "owner": "Evan Haryo Widodo",
                    "retries": 2,
                    "retry_delay": "5 menit",
                    "tags": ["ingestion", "bronze"],
                    "description": "Ingestion pipeline",
                    "upstream": "Portal Berita",
                    "downstream": "news_analytics_pipeline",
                    "last_status": "success",
                    "last_status_label": "Berhasil",
                    "last_started_at": now,
                    "last_duration": "12.50 dtk",
                    "total_runs": 1,
                    "success_runs": 1,
                    "failed_runs": 0,
                    "success_rate": 100,
                },
                {
                    "dag_id": "news_analytics_pipeline",
                    "task_id": "cluster_and_score_topics",
                    "layer": "SILVER & GOLD",
                    "schedule": "*/30 * * * *",
                    "schedule_label": "Setiap 30 menit",
                    "owner": "nlp-team",
                    "retries": 1,
                    "retry_delay": "5 menit",
                    "tags": ["nlp", "analytics"],
                    "description": "NLP pipeline",
                    "upstream": "news_ingestion_pipeline",
                    "downstream": "FastAPI & Django Dashboard",
                    "last_status": "success",
                    "last_status_label": "Berhasil",
                    "last_started_at": now,
                    "last_duration": "6.63 dtk",
                    "total_runs": 1,
                    "success_runs": 1,
                    "failed_runs": 0,
                    "success_rate": 100,
                },
            ],
            "dag_options": ["news_ingestion_pipeline", "news_analytics_pipeline"],
            "dag_filter": "",
            "status_filter": "",
            "trigger_filter": "",
            "cards": [
                {"key": "dag_count", "label": "DAG Terdaftar", "value": 2, "hint": "Ingestion (0,30 * * * *) · Analytics (5,35 * * * *)"},
                {"key": "success_rate", "label": "Keberhasilan Run", "value": "100%", "hint": "2 dari 2"},
                {"key": "unassigned_articles", "label": "Antrean Artikel", "value": 119, "hint": "Menunggu NLP"},
                {"key": "vocab_saturation", "label": "Saturasi Vocab", "value": "60.7%", "hint": "9.108 / 15.000"},
            ],
            "stages": [
                {"code": "BRONZE", "title": "Ingestion", "subtitle": "RSS + Index", "metric": "176 artikel", "detail": "4 portal", "status": "ok"},
                {"code": "SILVER", "title": "NLP Clustering", "subtitle": "TF-IDF", "metric": "22 topik aktif", "detail": "32.4% terklaster", "status": "ok"},
                {"code": "SERVING", "title": "API & Monitor", "subtitle": "FastAPI + Django UI", "metric": "API Online", "detail": "Database connected", "status": "ok"},
            ],
            "portals": [
                {"source": "cnbc", "count": 78, "percentage": 44.3, "latest_published_at": now},
            ],
            "nlp_health": {
                "has_state": True,
                "terms_count": 9108,
                "terms_display": "9.108",
                "max_features": 15000,
                "max_features_display": "15.000",
                "saturation_pct": 60.7,
                "total_docs": 175,
                "ngram_label": "Unigram + Bigram",
                "min_ngram_df": 2,
                "max_df_pct": 60,
                "updated_at": now,
                "total_articles": 176,
                "assigned_articles": 57,
                "unassigned_articles": 119,
                "assigned_pct": 32.4,
                "active_topics": 22,
                "archived_topics": 0,
                "total_topics": 22,
                "daily_stats_count": 22,
                "trending_count": 1,
                "latest_stats_date": "2026-12-13",
            },
            "runs": [
                {
                    "run_id": "news_analytics_pipeline__20261213T100000_ab12cd",
                    "dag_id": "news_analytics_pipeline",
                    "task_id": "cluster_and_score_topics",
                    "trigger": "airflow",
                    "status": "success",
                    "status_label": "Berhasil",
                    "started_at": now,
                    "finished_at": now,
                    "duration_display": "6.63 dtk",
                    "output_summary": "57/175 terklaster · 22 topik aktif · 22 daily stats",
                    "detail_items": [
                        {"label": "Artikel Terklaster", "value": "57"},
                        {"label": "Total Topik Aktif", "value": "22"},
                    ],
                    "error_message": None,
                }
            ],
            "filtered_run_count": 1,
            "total_runs": 2,
            "has_runs": True,
            "latest_run_at": now,
            "db_connected": True,
            "airflow_health": {
                "reachable": True,
                "status": "healthy",
                "badge": "success",
                "label": "Airflow 3.4 Online · Scheduler Aktif",
                "metadatabase": "healthy",
                "scheduler": "healthy",
                "dag_processor": "healthy",
            },
            "fallback_scheduler": {
                "ingestion_seconds": 10800,
                "analytics_seconds": 1800,
                "ingestion_label": "3 jam",
                "analytics_label": "30 menit",
            },
            "api_health": {
                "reachable": True,
                "stage_status": "ok",
                "metric": "API Online",
                "detail": "Database connected",
            },
        }
        response = self.client.get("/pipeline/")
        self.assertEqual(response.status_code, 200)
        load.assert_called_once_with(
            dag_filter="", status_filter="", trigger_filter=""
        )
        self.assertContains(response, "Airflow &amp; DAG")
        self.assertContains(response, "news_ingestion_pipeline")
        self.assertContains(response, "news_analytics_pipeline")
        self.assertContains(response, "API Online")
        self.assertContains(response, "Airflow 3.4 Online")
        self.assertContains(response, "9.108 / 15.000")
        self.assertContains(response, "57/175 terklaster")
        self.assertContains(response, "Lihat rincian metrik")

    @patch("monitor.views.load_pipeline_overview")
    def test_pipeline_monitor_ajax_filter_returns_fragment(self, load):
        load.return_value = build_pipeline_error_context(
            dag_filter="news_analytics_pipeline",
            status_filter="success",
            trigger_filter="scheduler",
            error="",
        )
        load.return_value["db_connected"] = True
        response = self.client.get(
            "/pipeline/?dag=news_analytics_pipeline&status=success&trigger=scheduler",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        load.assert_called_once_with(
            dag_filter="news_analytics_pipeline",
            status_filter="success",
            trigger_filter="scheduler",
        )
        self.assertContains(response, 'id="pipeline-fragment"')
        self.assertContains(response, 'data-dag="news_analytics_pipeline"')
        self.assertContains(response, 'data-trigger="scheduler"')
        self.assertNotContains(response, "<html")
        self.assertNotContains(response, 'src="/static/monitor/pipeline.js"')

    @patch("monitor.views.load_pipeline_overview")
    def test_pipeline_monitor_normalizes_invalid_status_and_trigger(self, load):
        load.return_value = build_pipeline_error_context(error="")
        load.return_value["db_connected"] = True
        response = self.client.get("/pipeline/?status=invalid&trigger=bogus")
        self.assertEqual(response.status_code, 200)
        load.assert_called_once_with(
            dag_filter="", status_filter="", trigger_filter=""
        )

    def test_pipeline_dynamic_env_schedules_and_cron_humanizer(self):
        self.assertEqual(_humanize_cron("0,30 * * * *"), "Setiap 30 menit (:00 & :30)")
        self.assertEqual(_humanize_cron("5,35 * * * *"), "Setiap 30 menit (:05 & :35)")
        self.assertEqual(_humanize_cron("10,40 * * * *"), "Setiap 30 menit (:10 & :40)")
        self.assertEqual(_humanize_cron("*/15 * * * *"), "Setiap 15 menit")
        with patch.dict(
            os.environ,
            {
                "AIRFLOW_INGESTION_SCHEDULE": "0,30 * * * *",
                "AIRFLOW_ANALYTICS_SCHEDULE": "5,35 * * * *",
            },
        ):
            specs = {d["dag_id"]: d for d in _discover_dag_specs()}
        self.assertEqual(specs["news_ingestion_pipeline"]["schedule"], "0,30 * * * *")
        self.assertEqual(
            specs["news_ingestion_pipeline"]["schedule_label"],
            "Setiap 30 menit (:00 & :30)",
        )
        self.assertEqual(specs["news_analytics_pipeline"]["schedule"], "5,35 * * * *")
        self.assertEqual(
            specs["news_analytics_pipeline"]["schedule_label"],
            "Setiap 30 menit (:05 & :35)",
        )

    @patch("monitor.views.load_pipeline_overview", side_effect=ServerSelectionTimeoutError("down"))
    def test_pipeline_monitor_database_outage_has_visible_status(self, _load):
        response = self.client.get("/pipeline/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "MongoDB belum dapat dihubungi")

    @patch("monitor.views.load_pipeline_overview")
    def test_pipeline_monitor_empty_runs_shows_guidance(self, load):
        ctx = build_pipeline_error_context(error="")
        ctx["db_connected"] = True
        load.return_value = ctx
        response = self.client.get("/pipeline/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Belum ada riwayat eksekusi di koleksi")

    def test_find_dags_dir_handles_shallow_container_path(self):
        self.assertIsNone(_find_dags_dir(Path("/app/monitor/pipeline_data.py")))
        with patch("monitor.pipeline_data._find_dags_dir", return_value=None):
            specs = _discover_dag_specs()
        self.assertEqual(
            [item["dag_id"] for item in specs],
            ["news_ingestion_pipeline", "news_analytics_pipeline"],
        )
