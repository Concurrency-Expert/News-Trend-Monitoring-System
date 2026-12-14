from datetime import date

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.vary import vary_on_headers
from pymongo.errors import PyMongoError
from components.kpi_cards import build_kpi_cards

from .data import load_overview, load_topic
from .pipeline_data import build_pipeline_error_context, load_pipeline_overview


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


_ALLOWED_PIPELINE_STATUSES = {"", "success", "failed", "running"}
_ALLOWED_PIPELINE_TRIGGERS = {"", "airflow", "scheduler", "manual"}
_ALLOWED_ARTICLE_STAGES = {"", "clustered", "queued", "singleton"}


@vary_on_headers("X-Requested-With")
def pipeline_monitor(request):
    dag_filter = request.GET.get("dag", "").strip()[:100]
    raw_status = request.GET.get("status", "").strip().lower()[:32]
    raw_trigger = request.GET.get("trigger", "").strip().lower()[:32]
    raw_stage = request.GET.get("article_stage", "").strip().lower()[:32]
    status_filter = raw_status if raw_status in _ALLOWED_PIPELINE_STATUSES else ""
    trigger_filter = raw_trigger if raw_trigger in _ALLOWED_PIPELINE_TRIGGERS else ""
    article_stage_filter = raw_stage if raw_stage in _ALLOWED_ARTICLE_STAGES else ""

    load_kwargs = {
        "dag_filter": dag_filter,
        "status_filter": status_filter,
        "trigger_filter": trigger_filter,
    }
    if article_stage_filter:
        load_kwargs["article_stage_filter"] = article_stage_filter

    try:
        data = load_pipeline_overview(**load_kwargs)
        data["error"] = ""
    except PyMongoError:
        data = build_pipeline_error_context(
            **load_kwargs,
            error="MongoDB belum dapat dihubungi. Periksa layanan dan coba muat ulang halaman.",
        )
    data.setdefault("article_stage_filter", article_stage_filter)
    fragment = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    data["base_template"] = (
        "monitor/pipeline_fragment.html" if fragment else "monitor/base.html"
    )
    data["fragment"] = fragment
    return render(request, "monitor/pipeline.html", data)
