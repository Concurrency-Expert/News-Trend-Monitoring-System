from datetime import date, datetime, timezone
import os
from pathlib import Path
import io
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, Client
from pymongo.errors import ServerSelectionTimeoutError

from monitor.api_client import fetch_stats_summary, fetch_topic_articles, fetch_topic_history, fetch_trends
from monitor.data import _load_window_trends, _normalize_trend_items, _safe_url, load_overview, load_topic
from monitor.data import _safe_url
from monitor.pipeline_data import (
    _build_article_traces_and_clusters,
    _discover_dag_specs,
    _find_dags_dir,
    _format_interval_seconds,
    _humanize_cron,
    _safe_url as _pipeline_safe_url,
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
            "ranked": [{"id": "topic-1", "rank": 1, "label": "Energi bersih", "count": 3,
                        "media_count": 1, "sources": ["Kompas.com"],
                        "is_trending": None, "keywords": ["energi"], "score": 2.5, "growth": None}],
            "trends_7d": [],
            "trends_14d": [],
            "trends_source": "api",
            "api_summary": None,
        }
        payload["cards"] = build_kpi_cards(3, payload["ranked"], False)
        load.return_value = payload
        response = self.client.get("/?date=2026-12-10&source=Kompas.com")
        self.assertEqual(response.status_code, 200)
        load.assert_called_once_with(date(2026, 12, 10), "Kompas.com")
        self.assertContains(response, "Energi bersih")
        self.assertContains(response, "topic-1")
        self.assertContains(response, "#1")
        self.assertContains(response, '"count": 3', html=False)
        self.assertContains(response, "Menunggu statistik harian")

    @patch("monitor.views.load_overview")
    def test_overview_renders_ranking_trending_highlight_and_continuous_7d_14d_trends(self, load):
        ranked = [
            {"id": "t-trend", "rank": 1, "label": "Subsidi BBM", "count": 12,
             "media_count": 3, "sources": ["Kompas.com", "Tempo.co", "CNBC Indonesia"],
             "is_trending": True, "keywords": ["bbm", "subsidi"], "score": 4.2, "growth": 140.0},
            {"id": "t-normal", "rank": 2, "label": "Agenda Wisata", "count": 4,
             "media_count": 1, "sources": ["Republika"],
             "is_trending": False, "keywords": ["wisata"], "score": 1.1, "growth": 10.0},
        ]
        trends_7d = [
            {"rank": i, "id": f"t7-{i}", "topic_id": f"t7-{i}", "label": f"Topik 7H {i}",
             "keywords": ["ekonomi"], "date": "2026-12-10", "v_24h": 6 + i,
             "window_volume": 20 + i, "article_count": 20 + i,
             "growth_rate": 80.0 + i, "peak_growth_rate": 150.0 + i, "trending_days": 2, "is_trending": True}
            for i in range(1, 6)
        ]
        trends_14d = [
            {"rank": 1, "id": "t14-1", "topic_id": "t14-1", "label": "Topik 14H Utama",
             "keywords": ["ikn"], "date": "2026-12-10", "v_24h": 15,
             "window_volume": 64, "article_count": 64,
             "growth_rate": 190.5, "peak_growth_rate": 240.0, "trending_days": 3, "is_trending": True}
        ]
        payload = {
            "day": date(2026, 12, 10), "source": "", "sources": ["Kompas.com"],
            "total": 16, "has_daily_stats": True,
            "latest": datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc),
            "latest_wib": datetime(2026, 12, 10, 11, 0),
            "chart": [{"date": "2026-12-10", "count": 16}],
            "ranked": ranked,
            "trends_7d": trends_7d,
            "trends_14d": trends_14d,
            "trends_source": "api",
            "api_summary": {"total_articles": 120, "active_topics": 15, "trending_topics_count": 5},
        }
        payload["cards"] = build_kpi_cards(16, ranked, True)
        payload.update({card["key"]: card["value"] for card in payload["cards"]})
        load.return_value = payload

        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertLess(html.index("01 / TREN BERKESINAMBUNGAN"), html.index("02 / FILTER"))
        self.assertContains(response, 'class="is-trending-row"')
        self.assertContains(response, 'class="trend-item-link"')
        self.assertContains(response, "/topics/t7-1/?date=2026-12-10&amp;window=all")
        self.assertContains(response, "/topics/t14-1/?date=2026-12-10&amp;window=all")
        self.assertContains(response, "10 Dec 2026 04:00 UTC")
        self.assertContains(response, "11:00 WIB")
        self.assertContains(response, "TRENDING")
        self.assertContains(response, "#1")
        self.assertContains(response, "#2")
        self.assertContains(response, "Topik 7H 5")
        self.assertContains(response, "Topik 14H Utama")
        self.assertContains(response, "2 hari trending")
        self.assertContains(response, "5/5 TOPIK")
        self.assertContains(response, "1/5 TOPIK")
        self.assertNotContains(response, "FASTAPI /API/TRENDS")
        self.assertContains(response, "120 artikel")
        self.assertNotContains(response, "topik trending terkini")
        self.assertNotContains(response, "Menampilkan maksimal 5 topik berstatus trending")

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
            "trends_7d": [
                {"rank": 1, "id": "t7-1", "topic_id": "t7-1", "label": "Tren Berkesinambungan",
                 "keywords": ["energi"], "date": "2026-12-10", "v_24h": 8,
                 "window_volume": 30, "growth_rate": 110.0, "is_trending": True}
            ],
            "trends_14d": [],
            "trends_source": "api",
            "api_summary": None,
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
        self.assertContains(response, "Tren Berkesinambungan")
        self.assertContains(response, '"count": 2', html=False)
        self.assertNotContains(response, "<html")
        self.assertNotContains(response, 'src="/static/monitor/chart.js"')

    @patch("monitor.views.load_topic")
    def test_topic_detail_links_to_source_and_renders_history(self, load):
        load.return_value = {
            "topic": {"label": "Energi bersih"},
            "articles": [
                {"title": "Kabar energi", "source": "Kompas.com", "url": "https://example.com/news",
                 "published_at": datetime(2026, 12, 10, tzinfo=timezone.utc)}
            ],
            "history": [
                {"date": "2026-12-10", "v_24h": 9, "baseline_7d": 3.0, "baseline_14d": 2.5,
                 "growth_rate": 150.0, "is_trending": True}
            ],
        }
        response = self.client.get("/topics/topic-1/?date=2026-12-10")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "https://example.com/news")
        self.assertContains(response, "Statistik 14 hari terakhir")
        self.assertContains(response, "150")
        self.assertEqual(self.client.get("/topics/topic-1/").status_code, 404)

        win_resp = self.client.get("/topics/topic-1/?date=2026-12-10&window=all")
        self.assertEqual(win_resp.status_code, 200)
        self.assertContains(win_resp, "Seluruh artikel dalam topik ini")
        self.assertContains(win_resp, "SELURUH ARTIKEL TOPIK")
        load.assert_any_call("topic-1", date(2026, 12, 10), "", window="all")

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

    def test_normalize_trend_items_filters_non_trending_and_caps_at_five(self):
        raw = [
            {"topic_id": f"t-{i}", "label": f"Topik {i}", "is_trending": i <= 6, "growth_rate": 100 - i}
            for i in range(1, 9)
        ]
        normalized = _normalize_trend_items(raw, limit=5)
        self.assertEqual(len(normalized), 5)
        self.assertEqual([item["rank"] for item in normalized], [1, 2, 3, 4, 5])
        self.assertTrue(all(item["is_trending"] for item in normalized))

        partial = _normalize_trend_items([
            {"topic_id": "t-1", "label": "A", "is_trending": True},
            {"topic_id": "t-2", "label": "B", "is_trending": False},
        ], limit=5)
        self.assertEqual(len(partial), 1)
        self.assertEqual(partial[0]["topic_id"], "t-1")

    @patch("monitor.api_client.urlopen")
    def test_api_client_calls_expected_fastapi_endpoints(self, mock_urlopen):
        def fake_response(payload):
            resp = MagicMock()
            resp.status = 200
            resp.read.return_value = json.dumps(payload).encode("utf-8")
            ctx = MagicMock()
            ctx.__enter__.return_value = resp
            ctx.__exit__.return_value = False
            return ctx

        mock_urlopen.side_effect = [
            fake_response({"window": "7d", "total": 1, "items": [{"topic_id": "t1", "is_trending": True}]}),
            fake_response({"total_articles": 50, "active_topics": 8, "trending_topics_count": 2}),
            fake_response({"topic_id": "t1", "days": 14, "history": [{"date": "2026-12-10", "v_24h": 7}]}),
            fake_response({"topic_id": "t1", "total": 1, "articles": [{"title": "Berita A"}]}),
        ]

        with patch.dict("os.environ", {"API_BASE_URL": "http://api:8000"}):
            trends = fetch_trends("7d", limit=5)
            summary = fetch_stats_summary()
            history = fetch_topic_history("t1", days=14)
            topic_articles = fetch_topic_articles("t1", limit=200)

        self.assertEqual(len(trends), 1)
        self.assertEqual(summary["total_articles"], 50)
        self.assertEqual(history[0]["v_24h"], 7)
        self.assertEqual(topic_articles[0]["title"], "Berita A")
        called_urls = [call.args[0].full_url for call in mock_urlopen.call_args_list]
        self.assertEqual(called_urls[0], "http://api:8000/api/trends?window=7d&limit=5")
        self.assertEqual(called_urls[1], "http://api:8000/api/stats/summary")
        self.assertEqual(called_urls[2], "http://api:8000/api/topics/t1/history?days=14")
        self.assertEqual(called_urls[3], "http://api:8000/api/topics/t1/articles?limit=200")

    @patch("monitor.data.fetch_topic_history", return_value=[])
    @patch("monitor.data.fetch_topic_articles")
    @patch("monitor.data._client")
    def test_load_topic_window_all_uses_api_articles_for_entire_topic(self, mock_client_fn, mock_fetch_articles, _mock_hist):
        mock_db = MagicMock()
        mock_client = MagicMock()
        mock_client.__getitem__.return_value = mock_db
        mock_client_fn.return_value = mock_client
        mock_db.topics.find_one.return_value = {"topic_id": "t-all", "label": "Topik Penuh"}
        mock_fetch_articles.return_value = [
            {"title": "Hari 1", "url": "https://example.com/1", "source": "kompas", "published_at": "2026-12-01T10:00:00Z"},
            {"title": "Hari 14", "url": "https://example.com/2", "source": "tempo", "published_at": "2026-12-14T02:00:00Z"},
        ]

        res = load_topic("t-all", date(2026, 12, 14), window="all")
        self.assertEqual(len(res["articles"]), 2)
        self.assertEqual(res["articles"][0]["published_at"], datetime(2026, 12, 1, 10, 0))
        mock_fetch_articles.assert_called_once_with("t-all", limit=200)

    @patch("monitor.data.fetch_trends", return_value=None)
    def test_load_window_trends_falls_back_to_mongo_when_api_unreachable(self, _mock_fetch):
        mock_db = MagicMock()
        mock_db.topic_daily_stats.find_one.return_value = {"date": "2026-12-10"}
        mock_db.topic_daily_stats.aggregate.return_value = [
            {"topic_id": "t-fb", "label": "Fallback Topik", "is_trending": True, "v_24h": 7, "window_volume": 25, "growth_rate": 95.0}
        ]
        items, source_mode = _load_window_trends(mock_db, "7d", 7, limit=5)
        self.assertEqual(source_mode, "fallback")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["label"], "Fallback Topik")
        self.assertEqual(items[0]["rank"], 1)

    @patch("monitor.data.fetch_stats_summary", return_value={"total_articles": 10, "active_topics": 2, "trending_topics_count": 1})
    @patch("monitor.data.fetch_trends")
    @patch("monitor.data._client")
    def test_load_overview_ranks_trending_first_and_ignores_daily_filter_for_7d_14d(self, mock_client_fn, mock_fetch_trends, _mock_summary):
        mock_db = MagicMock()
        mock_client = MagicMock()
        mock_client.__getitem__.return_value = mock_db
        mock_client_fn.return_value = mock_client

        mock_db.articles.find_one.return_value = {"published_at": datetime(2026, 12, 10, tzinfo=timezone.utc)}
        mock_db.articles.distinct.return_value = ["Kompas.com"]
        mock_db.articles.count_documents.return_value = 14
        mock_db.articles.aggregate.side_effect = [
            [
                {"_id": "t-non", "count": 2, "sources": ["Kompas.com"]},
                {"_id": "t-trend", "count": 12, "sources": ["Kompas.com"]},
            ],
            [{"_id": "2026-12-10", "count": 14}],
        ]
        mock_db.topics.find.return_value = [
            {"topic_id": "t-non", "label": "Non Trending", "keywords": ["a"], "trend_score": 1.0},
            {"topic_id": "t-trend", "label": "Sedang Trending", "keywords": ["b"], "trend_score": 3.0},
        ]
        mock_db.topic_daily_stats.find.return_value = [
            {"topic_id": "t-non", "date": "2026-12-10", "growth_rate": 150.0, "baseline_7d": 0.0, "is_trending": False},
            {"topic_id": "t-trend", "date": "2026-12-10", "growth_rate": 90.0, "baseline_7d": 5.0, "is_trending": True},
        ]
        mock_fetch_trends.side_effect = [
            [{"topic_id": "t-7d", "label": "Tren 7 Hari", "is_trending": True, "v_24h": 8, "window_volume": 40, "growth_rate": 120.0}],
            [{"topic_id": "t-14d", "label": "Tren 14 Hari", "is_trending": True, "v_24h": 6, "window_volume": 75, "growth_rate": 85.0}],
        ]

        result = load_overview(day=date(2026, 12, 10), source="")
        self.assertEqual([r["id"] for r in result["ranked"]], ["t-trend", "t-non"])
        self.assertEqual([r["rank"] for r in result["ranked"]], [1, 2])
        self.assertEqual(result["trends_source"], "api")
        self.assertEqual(result["trends_7d"][0]["topic_id"], "t-7d")
        self.assertEqual(result["trends_14d"][0]["topic_id"], "t-14d")
        mock_fetch_trends.assert_any_call(window="7d", limit=5)
        mock_fetch_trends.assert_any_call(window="14d", limit=5)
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

    def test_hourly_cron_and_interval_formatting(self):
        self.assertEqual(_humanize_cron("0 * * * *"), "Setiap 1 jam (:00)")
        self.assertEqual(_humanize_cron("10 * * * *"), "Setiap 1 jam (:10)")
        self.assertEqual(_humanize_cron("25 * * * *"), "Setiap 1 jam (:25)")
        self.assertEqual(_format_interval_seconds(3600), "1 jam")
        self.assertEqual(_format_interval_seconds(4200), "1 jam 10 menit")
        self.assertEqual(_pipeline_safe_url("javascript:alert(1)"), "")
        self.assertEqual(_pipeline_safe_url("https://kompas.com/a"), "https://kompas.com/a")

    def test_build_article_traces_and_clusters_stages(self):
        now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
        mock_db = MagicMock()
        mock_db.articles.find.return_value.sort.return_value.limit.return_value = [
            {
                "url_hash": "h-clustered",
                "title": "Berita Subsidi BBM",
                "url": "https://kompas.com/1",
                "source": "kompas",
                "published_at": now,
                "created_at": now,
                "topic_id": "t-sub",
            },
            {
                "url_hash": "h-singleton",
                "title": "Berita Unik Tunggal",
                "url": "https://detik.com/2",
                "source": "detik",
                "published_at": now,
                "created_at": now,
                "topic_id": None,
            },
            {
                "url_hash": "h-queued",
                "title": "Berita Baru Masuk Bronze",
                "url": "https://cnbc.com/3",
                "source": "cnbc",
                "published_at": now,
                "created_at": now,
                "topic_id": None,
            },
        ]
        mock_db.topics.find.return_value.sort.return_value.limit.return_value = [
            {
                "topic_id": "t-sub",
                "label": "Subsidi BBM",
                "keywords": ["subsidi", "bbm", "energi"],
                "status": "active",
                "article_count": 4,
                "trend_score": 4.5,
                "portal_count": 2,
                "portals": ["kompas", "cnbc"],
            }
        ]
        mock_db.topic_daily_stats.aggregate.return_value = [
            {"_id": "t-sub", "date": "2026-12-14", "is_trending": True, "growth_rate": 120.0}
        ]
        nlp_state = {"seen_doc_keys": ["h-clustered", "h-singleton"]}

        traces, counts, clusters = _build_article_traces_and_clusters(
            mock_db, nlp_state, article_stage_filter=""
        )
        self.assertEqual(counts, {"total": 3, "clustered": 1, "queued": 1, "singleton": 1, "trending": 1})
        self.assertEqual([t["stage_key"] for t in traces], ["clustered", "singleton", "queued"])
        self.assertEqual(traces[0]["topic_label"], "Subsidi BBM")
        self.assertEqual(clusters[0]["label"], "Subsidi BBM")

        filtered, _, _ = _build_article_traces_and_clusters(
            mock_db, nlp_state, article_stage_filter="queued"
        )
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["url_hash"], "h-queued")

    @patch("monitor.views.load_pipeline_overview")
    def test_pipeline_monitor_article_stage_filter_and_live_ui(self, load):
        ctx = build_pipeline_error_context(article_stage_filter="clustered", error="")
        ctx["db_connected"] = True
        load.return_value = ctx

        res = self.client.get("/pipeline/?article_stage=clustered")
        self.assertEqual(res.status_code, 200)
        load.assert_called_once_with(
            dag_filter="", status_filter="", trigger_filter="", article_stage_filter="clustered"
        )
        self.assertContains(res, "LIVE AUTO-SYNC")
        self.assertContains(res, "Jejak pemrosesan berita")
        self.assertContains(res, '<input type="hidden" name="article_stage" value="clustered">', html=False)

        res_ajax = self.client.get(
            "/pipeline/?article_stage=clustered",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(res_ajax.status_code, 200)
        self.assertContains(res_ajax, 'data-article-stage="clustered"')

        load.reset_mock()
        res_bad = self.client.get("/pipeline/?article_stage=unknown")
        self.assertEqual(res_bad.status_code, 200)
        load.assert_called_once_with(
            dag_filter="", status_filter="", trigger_filter=""
        )
