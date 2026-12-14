from datetime import date

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.vary import vary_on_headers
from pymongo.errors import PyMongoError
from components.kpi_cards import build_kpi_cards

from .data import load_overview, load_topic


def _filters(request):
    raw = request.GET.get("date", "")
    try:
        day = date.fromisoformat(raw) if raw else None
    except ValueError:
        day = None
    source = request.GET.get("source", "")[:100]
    return day, source


@vary_on_headers("X-Requested-With")
def overview(request):
    day, source = _filters(request)
    try:
        data = load_overview(day, source)
        data["error"] = ""
    except PyMongoError:
        data = {
            "day": day or date.today(), "source": source, "sources": [], "ranked": [], "chart": [],
            "cards": build_kpi_cards(None, [], False), "total": None, "latest": None, "latest_wib": None, "has_daily_stats": False,
            "trends_7d": [], "trends_14d": [], "trends_source": "unavailable", "api_summary": None,
            "error": "MongoDB belum dapat dihubungi. Periksa layanan dan coba muat ulang halaman.",
        }
    fragment = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    data["base_template"] = "monitor/overview_fragment.html" if fragment else "monitor/base.html"
    data["fragment"] = fragment
    return render(request, "monitor/overview.html", data)


def topic_detail(request, topic_id):
    day, source = _filters(request)
    raw_window = request.GET.get("window", "")
    window = raw_window if raw_window in ("7d", "14d", "all") else ""
    if day is None and window != "all":
        raise Http404("Tanggal diperlukan")
    if day is None:
        day = date.today()
    try:
        data = load_topic(topic_id, day, source, window=window) if window else load_topic(topic_id, day, source)
    except PyMongoError:
        data = {"topic": {}, "articles": [], "history": [], "error": "MongoDB belum dapat dihubungi."}
    data.update({"day": day, "source": source, "window": window, "topic_id": topic_id})
    data["label"] = data["topic"].get("label") or data["topic"].get("topic_name") or "Topik berita"
    data["keywords"] = data["topic"].get("keywords", [])
    return render(request, "monitor/topic.html", data)
