from datetime import date, datetime, timezone
from unittest.mock import patch

from django.test import SimpleTestCase, Client
from pymongo.errors import ServerSelectionTimeoutError

from monitor.data import _safe_url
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
