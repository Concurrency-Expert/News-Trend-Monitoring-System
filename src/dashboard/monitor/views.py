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
        data = {"day": day or date.today(), "source": source, "sources": [], "ranked": [], "chart": [], "cards": build_kpi_cards(None, [], False), "total": None, "latest": None, "has_daily_stats": False, "error": "MongoDB belum dapat dihubungi. Periksa layanan dan coba muat ulang halaman."}
    fragment = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    data["base_template"] = "monitor/overview_fragment.html" if fragment else "monitor/base.html"
    data["fragment"] = fragment
    return render(request, "monitor/overview.html", data)


def topic_detail(request, topic_id):
    day, source = _filters(request)
    if day is None:
        raise Http404("Tanggal diperlukan")
    try:
        data = load_topic(topic_id, day, source)
    except PyMongoError:
        data = {"topic": {}, "articles": [], "error": "MongoDB belum dapat dihubungi."}
    data.update({"day": day, "source": source, "topic_id": topic_id})
    data["label"] = data["topic"].get("label") or data["topic"].get("topic_name") or "Topik berita"
    data["keywords"] = data["topic"].get("keywords", [])
    return render(request, "monitor/topic.html", data)
