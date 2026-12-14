"""Read-only Airflow DAG & Medallion pipeline telemetry queries for Django monitor."""
import ast
import copy
from datetime import datetime, timezone
import json
import os
import re
import urllib.error
from urllib.parse import urlsplit
import urllib.request
from pathlib import Path

from pymongo import DESCENDING, MongoClient

DEFAULT_DAG_SPECS = [
    {
        "dag_id": "news_ingestion_pipeline",
        "task_id": "run_dual_channel_ingestion",
        "layer": "BRONZE",
        "schedule": "0 * * * *",
        "schedule_label": "Setiap 1 jam (:00)",
        "owner": "Evan Haryo Widodo",
        "retries": 2,
        "retry_delay": "5 menit",
        "tags": ["ingestion", "bronze", "mongodb"],
        "description": "Dual-channel news ingestion (RSS + Web Index) into MongoDB Bronze Layer",
        "upstream": "Portal Berita (Kompas, Detik, Republika, CNBC)",
        "downstream": "news_analytics_pipeline",
    },
    {
        "dag_id": "news_analytics_pipeline",
        "task_id": "cluster_and_score_topics",
        "layer": "SILVER & GOLD",
        "schedule": "10 * * * *",
        "schedule_label": "Setiap 1 jam (:10)",
        "owner": "nlp-team",
        "retries": 1,
        "retry_delay": "5 menit",
        "tags": ["nlp", "analytics", "trending"],
        "description": "Cluster unassigned Indonesian news articles and update trend scores.",
        "upstream": "news_ingestion_pipeline",
        "downstream": "FastAPI & Django Dashboard",
    },
]

_EXACT_CRON_LABELS = {
    "0 * * * *": "Setiap 1 jam (:00)",
    "10 * * * *": "Setiap 1 jam (:10)",
    "0 */3 * * *": "Setiap 3 jam",
    "*/30 * * * *": "Setiap 30 menit",
    "0,30 * * * *": "Setiap 30 menit (:00 & :30)",
    "5,35 * * * *": "Setiap 30 menit (:05 & :35)",
    "10,40 * * * *": "Setiap 30 menit (:10 & :40)",
}

_EVERY_N_MIN_RE = re.compile(r"^\*/(\d+)\s+\*\s+\*\s+\*\s+\*$")
_EVERY_N_HOUR_RE = re.compile(r"^0\s+\*/(\d+)\s+\*\s+\*\s+\*$")
_SINGLE_MINUTE_HOUR_RE = re.compile(r"^(\d+)\s+\*\s+\*\s+\*\s+\*$")
_MINUTE_LIST_RE = re.compile(r"^(\d+(?:,\d+)+)\s+\*\s+\*\s+\*\s+\*$")

_STATUS_LABELS = {
    "success": "Berhasil",
    "failed": "Gagal",
    "running": "Berjalan",
    "idle": "Belum ada run",
}

_DAG_ENV_SCHEDULE_MAP = {
    "news_ingestion_pipeline": "AIRFLOW_INGESTION_SCHEDULE",
    "news_analytics_pipeline": "AIRFLOW_ANALYTICS_SCHEDULE",
}


def _client():
    return MongoClient(
        os.getenv("MONGO_URI", "mongodb://localhost:27018"),
        serverSelectionTimeoutMS=2500,
    )


def _format_int(value):
    return f"{int(value):,}".replace(",", ".")


def _humanize_cron(expr):
    cleaned = (expr or "").strip()
    if not cleaned:
        return "-"
    if cleaned in _EXACT_CRON_LABELS:
        return _EXACT_CRON_LABELS[cleaned]
    m_min = _EVERY_N_MIN_RE.match(cleaned)
    if m_min:
        return f"Setiap {int(m_min.group(1))} menit"
    m_hr = _EVERY_N_HOUR_RE.match(cleaned)
    if m_hr:
        return f"Setiap {int(m_hr.group(1))} jam"
    m_single = _SINGLE_MINUTE_HOUR_RE.match(cleaned)
    if m_single:
        return f"Setiap 1 jam (:{int(m_single.group(1)):02d})"
    m_list = _MINUTE_LIST_RE.match(cleaned)
    if m_list:
        mins = ", ".join(f":{int(part):02d}" for part in m_list.group(1).split(","))
        return f"Tiap jam (menit {mins})"
    return cleaned


def _format_interval_seconds(seconds):
    sec = max(1, int(seconds))
    hours, rem_sec = divmod(sec, 3600)
    mins, secs = divmod(rem_sec, 60)
    if hours > 0:
        if mins == 0 and secs == 0:
            return f"{hours} jam"
        if secs == 0:
            return f"{hours} jam {mins} menit"
        return f"{hours} jam {mins} menit {secs} detik"
    if mins > 0:
        return f"{mins} menit" if secs == 0 else f"{mins} menit {secs} detik"
    return f"{secs} detik"


def _build_fallback_scheduler_info():
    try:
        ing_sec = max(1, int(os.getenv("INGESTION_INTERVAL_SECONDS", "3600")))
    except ValueError:
        ing_sec = 3600
    try:
        ana_sec = max(1, int(os.getenv("ANALYTICS_INTERVAL_SECONDS", "4200")))
    except ValueError:
        ana_sec = 4200
    return {
        "ingestion_seconds": ing_sec,
        "analytics_seconds": ana_sec,
        "ingestion_label": _format_interval_seconds(ing_sec),
        "analytics_label": _format_interval_seconds(ana_sec),
    }


def _safe_url(value):
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    try:
        scheme = urlsplit(raw).scheme.lower()
    except ValueError:
        return ""
    return raw if scheme in ("http", "https") else ""


def _literal_eval_node(node):
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError):
        return None


def _extract_dag_metadata_from_file(path):
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError):
        return None

    meta = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "default_args":
                    val = _literal_eval_node(node.value)
                    if isinstance(val, dict):
                        if isinstance(val.get("owner"), str):
                            meta["owner"] = val["owner"]
                        if isinstance(val.get("retries"), int):
                            meta["retries"] = val["retries"]
        elif isinstance(node, ast.Call):
            func_name = ""
            if isinstance(node.func, ast.Name):
                func_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                func_name = node.func.attr

            if func_name == "DAG":
                for kw in node.keywords:
                    if kw.arg in ("dag_id", "description", "schedule", "tags"):
                        val = _literal_eval_node(kw.value)
                        if val is not None:
                            meta[kw.arg] = val
            elif func_name == "PythonOperator":
                for kw in node.keywords:
                    if kw.arg == "task_id":
                        val = _literal_eval_node(kw.value)
                        if isinstance(val, str):
                            meta["task_id"] = val
    return meta if meta.get("dag_id") else None


def _find_dags_dir(module_path=None):
    resolved = Path(module_path) if module_path is not None else Path(__file__).resolve()
    for parent in resolved.parents:
        candidate = parent / "airflow" / "dags"
        if candidate.is_dir():
            return candidate
    return None


def _discover_dag_specs():
    specs = copy.deepcopy(DEFAULT_DAG_SPECS)
    by_id = {item["dag_id"]: item for item in specs}

    dags_dir = _find_dags_dir()
    if dags_dir is not None:
        for py_file in sorted(dags_dir.glob("*.py")):
            parsed = _extract_dag_metadata_from_file(py_file)
            if not parsed:
                continue
            dag_id = parsed["dag_id"]
            target = by_id.get(dag_id)
            if target is None:
                target = {
                    "dag_id": dag_id,
                    "task_id": parsed.get("task_id", "-"),
                    "layer": "PIPELINE",
                    "schedule": parsed.get("schedule", "-"),
                    "schedule_label": _humanize_cron(parsed.get("schedule", "-")),
                    "owner": parsed.get("owner", "-"),
                    "retries": parsed.get("retries", 0),
                    "retry_delay": "5 menit",
                    "tags": parsed.get("tags", []),
                    "description": parsed.get("description", ""),
                    "upstream": "-",
                    "downstream": "-",
                }
                specs.append(target)
                by_id[dag_id] = target
            else:
                for field in ("task_id", "description", "schedule", "owner", "retries", "tags"):
                    if field in parsed:
                        target[field] = parsed[field]

    for item in specs:
        env_var = _DAG_ENV_SCHEDULE_MAP.get(item["dag_id"])
        if env_var:
            env_val = os.getenv(env_var, "").strip()
            if env_val:
                item["schedule"] = env_val
        item["schedule_label"] = _humanize_cron(item.get("schedule", "-"))

    return specs


def _probe_json_health(url, timeout=0.5):
    cleaned = (url or "").strip()
    if not cleaned:
        return {"reachable": False, "status": "offline", "payload": {}}
    req = urllib.request.Request(cleaned, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            payload = json.loads(raw) if raw else {}
            if not isinstance(payload, dict):
                payload = {}
            status_val = str(payload.get("status") or ("ok" if resp.status == 200 else "degraded")).lower()
            return {"reachable": True, "status": status_val, "payload": payload}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return {"reachable": False, "status": "offline", "payload": {}}


def _probe_services():
    api_url = os.getenv("FASTAPI_HEALTH_URL", "http://127.0.0.1:8001/health")
    airflow_url = os.getenv("AIRFLOW_HEALTH_URL", "http://127.0.0.1:8080/api/v2/monitor/health")

    api_res = _probe_json_health(api_url, timeout=0.5)
    if api_res["reachable"] and api_res["status"] == "ok":
        api_health = {
            "reachable": True,
            "stage_status": "ok",
            "metric": "API Online",
            "detail": f"Database {api_res['payload'].get('database', 'connected')}",
        }
    elif api_res["reachable"]:
        api_health = {
            "reachable": True,
            "stage_status": "warn",
            "metric": "API Degraded",
            "detail": f"Database {api_res['payload'].get('database', 'disconnected')}",
        }
    else:
        api_health = {
            "reachable": False,
            "stage_status": "offline",
            "metric": "API Offline",
            "detail": "FastAPI belum merespons",
        }

    af_res = _probe_json_health(airflow_url, timeout=0.5)
    af_payload = af_res["payload"]
    meta_st = str((af_payload.get("metadatabase") or {}).get("status") or "").lower()
    sched_st = str((af_payload.get("scheduler") or {}).get("status") or "").lower()
    proc_st = str((af_payload.get("dag_processor") or {}).get("status") or "").lower()

    if af_res["reachable"]:
        is_healthy = (sched_st == "healthy" or sched_st == "") and (meta_st == "healthy" or meta_st == "")
        airflow_health = {
            "reachable": True,
            "status": "healthy" if is_healthy else "degraded",
            "badge": "success" if is_healthy else "running",
            "label": "Airflow 3.4 Online · Scheduler Aktif" if is_healthy else "Airflow Degraded · Cek Scheduler",
            "metadatabase": meta_st or "unknown",
            "scheduler": sched_st or "unknown",
            "dag_processor": proc_st or "unknown",
        }
    else:
        airflow_health = {
            "reachable": False,
            "status": "offline",
            "badge": "idle",
            "label": "Airflow Offline · Fallback Scheduler",
            "metadatabase": "offline",
            "scheduler": "offline",
            "dag_processor": "offline",
        }

    return {
        "api": api_health,
        "airflow": airflow_health,
        "fallback_scheduler": _build_fallback_scheduler_info(),
    }


def _format_duration(seconds):
    if seconds is None:
        return "—"
    sec = max(0.0, float(seconds))
    if sec < 60.0:
        return f"{sec:.2f} dtk"
    minutes = int(sec // 60)
    rem = sec - (minutes * 60)
    return f"{minutes} mnt {rem:.0f} dtk"


def _format_run_summary(doc):
    status = doc.get("status", "running")
    if status == "failed":
        err = (doc.get("error_message") or "Eksekusi gagal").strip()
        return err[:110] + ("…" if len(err) > 110 else "")
    if status == "running":
        return "Sedang mengeksekusi task…"

    metrics = doc.get("metrics") or {}
    dag_id = doc.get("dag_id", "")
    if dag_id == "news_ingestion_pipeline" or "total_saved" in metrics:
        saved = metrics.get("total_saved", 0)
        discovered = metrics.get("total_discovered", 0)
        details = metrics.get("details") or {}
        portal_cnt = len(details) if isinstance(details, dict) else 0
        if portal_cnt:
            return f"{saved}/{discovered} artikel baru tersimpan ({portal_cnt} portal)"
        return f"{saved}/{discovered} artikel baru tersimpan"

    if dag_id == "news_analytics_pipeline" or "pending_articles" in metrics:
        assigned = metrics.get("assigned_articles", 0)
        pending = metrics.get("pending_articles", 0)
        active = metrics.get("active_topics_total", 0)
        daily = metrics.get("daily_stats_updated", 0)
        return (
            f"{assigned}/{pending} terklaster · {active} topik aktif"
            f" · {daily} daily stats"
        )

    return "Eksekusi selesai"


def _build_run_detail_items(doc):
    items = []
    status = doc.get("status", "running")
    if status == "failed" and doc.get("error_message"):
        items.append({"label": "Error Detail", "value": str(doc["error_message"]).strip()})

    metrics = doc.get("metrics") or {}
    if not isinstance(metrics, dict) or not metrics:
        return items

    if "total_discovered" in metrics or "total_saved" in metrics:
        items.append({"label": "Artikel Terdeteksi", "value": str(metrics.get("total_discovered", 0))})
        items.append({"label": "Artikel Tersimpan", "value": str(metrics.get("total_saved", 0))})
        if "elapsed_seconds" in metrics:
            items.append({"label": "Waktu Scraping", "value": f"{metrics['elapsed_seconds']} dtk"})
        details = metrics.get("details")
        if isinstance(details, dict):
            for portal, pstat in sorted(details.items()):
                if isinstance(pstat, dict):
                    items.append(
                        {
                            "label": f"Portal {portal}",
                            "value": f"{pstat.get('saved', 0)}/{pstat.get('discovered', 0)} tersimpan",
                        }
                    )
        return items

    if "pending_articles" in metrics or "assigned_articles" in metrics:
        items.append({"label": "Artikel Antrean", "value": str(metrics.get("pending_articles", 0))})
        items.append({"label": "Artikel Terklaster", "value": str(metrics.get("assigned_articles", 0))})
        items.append({"label": "Singleton Unmatched", "value": str(metrics.get("unmatched_articles", 0))})
        items.append(
            {
                "label": "Topik Baru / Update",
                "value": f"{metrics.get('topics_created', 0)} baru · {metrics.get('topics_updated', 0)} update",
            }
        )
        items.append({"label": "Topik Diarsipkan", "value": str(metrics.get("archived_topics", 0))})
        items.append({"label": "Rebuild Vocabulary", "value": "Ya" if metrics.get("vocab_rebuilt") else "Tidak"})
        items.append({"label": "Daily Stats Update", "value": str(metrics.get("daily_stats_updated", 0))})
        items.append({"label": "Total Topik Aktif", "value": str(metrics.get("active_topics_total", 0))})
        return items

    for key, val in metrics.items():
        if not isinstance(val, (dict, list)):
            items.append({"label": str(key), "value": str(val)})
    return items


def _dag_schedule_hint(dags):
    by_id = {d["dag_id"]: d for d in dags}
    ing = by_id.get("news_ingestion_pipeline")
    ana = by_id.get("news_analytics_pipeline")
    if ing and ana:
        return f"Ingestion ({ing['schedule']}) · Analytics ({ana['schedule']})"
    return " · ".join(f"{d['dag_id']} ({d['schedule']})" for d in dags)


def _build_pipeline_cards(dags, total_runs, total_success, unassigned, nlp_state):
    overall_rate = (
        f"{round((total_success / total_runs) * 100.0)}%"
        if total_runs > 0
        else None
    )
    rate_hint = (
        f"{total_success} dari {total_runs} eksekusi sukses"
        if total_runs > 0
        else "Menunggu eksekusi pipeline"
    )
    unassigned_hint = (
        "Artikel belum bertopik (menunggu NLP)"
        if unassigned > 0
        else "Seluruh artikel sudah diproses"
    )

    if nlp_state:
        terms_count = len(nlp_state.get("terms") or [])
        max_features = max(1, int(nlp_state.get("max_features") or 15000))
        sat_pct = round((terms_count / max_features) * 100.0, 1)
        sat_value = f"{sat_pct}%"
        sat_hint = (
            f"{_format_int(terms_count)} / {_format_int(max_features)} fitur"
            " · rebuild di 95%"
        )
    else:
        sat_value = None
        sat_hint = "Menunggu state TF-IDF"

    return [
        {
            "key": "dag_count",
            "label": "DAG Terdaftar",
            "value": len(dags),
            "hint": _dag_schedule_hint(dags),
        },
        {
            "key": "success_rate",
            "label": "Keberhasilan Run",
            "value": overall_rate,
            "hint": rate_hint,
        },
        {
            "key": "unassigned_articles",
            "label": "Antrean Artikel",
            "value": unassigned,
            "hint": unassigned_hint,
        },
        {
            "key": "vocab_saturation",
            "label": "Saturasi Vocab",
            "value": sat_value,
            "hint": sat_hint,
        },
    ]


def _build_article_traces_and_clusters(
    db,
    nlp_state,
    article_stage_filter="",
    article_limit=24,
    analytics_running=False,
):
    """Build per-article DAG lifecycle traces and live topic-clustering previews."""
    recent_articles = list(
        db.articles.find(
            {},
            {
                "_id": 0,
                "url_hash": 1,
                "title": 1,
                "url": 1,
                "source": 1,
                "published_at": 1,
                "created_at": 1,
                "topic_id": 1,
            },
        )
        .sort([("created_at", DESCENDING), ("published_at", DESCENDING)])
        .limit(60)
    )

    top_active_topics = list(
        db.topics.find(
            {"status": "active"},
            {
                "_id": 0,
                "topic_id": 1,
                "label": 1,
                "keywords": 1,
                "status": 1,
                "article_count": 1,
                "trend_score": 1,
                "velocity": 1,
                "portal_count": 1,
                "portals": 1,
                "last_updated_at": 1,
            },
        )
        .sort([("trend_score", DESCENDING), ("article_count", DESCENDING), ("last_updated_at", DESCENDING)])
        .limit(6)
    )

    topic_map = {t["topic_id"]: t for t in top_active_topics if t.get("topic_id")}
    missing_topic_ids = sorted(
        {
            art["topic_id"]
            for art in recent_articles
            if art.get("topic_id") and art["topic_id"] not in topic_map
        }
    )
    if missing_topic_ids:
        for t in db.topics.find(
            {"topic_id": {"$in": missing_topic_ids}},
            {
                "_id": 0,
                "topic_id": 1,
                "label": 1,
                "keywords": 1,
                "status": 1,
                "article_count": 1,
                "trend_score": 1,
                "velocity": 1,
                "portal_count": 1,
                "portals": 1,
                "last_updated_at": 1,
            },
        ):
            if t.get("topic_id"):
                topic_map[t["topic_id"]] = t

    all_topic_ids = list(topic_map.keys())
    stats_map = {}
    if all_topic_ids:
        stat_rows = list(
            db.topic_daily_stats.aggregate(
                [
                    {"$match": {"topic_id": {"$in": all_topic_ids}}},
                    {"$sort": {"date": -1}},
                    {
                        "$group": {
                            "_id": "$topic_id",
                            "date": {"$first": "$date"},
                            "v_24h": {"$first": "$v_24h"},
                            "daily_volume": {"$first": "$daily_volume"},
                            "growth_rate": {"$first": "$growth_rate"},
                            "is_trending": {"$first": "$is_trending"},
                        }
                    },
                ]
            )
        )
        for row in stat_rows:
            if row.get("_id"):
                stats_map[row["_id"]] = row

    seen_keys = set((nlp_state or {}).get("seen_doc_keys") or [])
    stream_counts = {"total": len(recent_articles), "clustered": 0, "queued": 0, "singleton": 0, "trending": 0}
    all_traces = []
    recent_samples_by_topic = {}

    for art in recent_articles:
        url_hash = str(art.get("url_hash") or "")
        topic_id = art.get("topic_id")
        source = str(art.get("source") or "-")
        title = str(art.get("title") or "Artikel tanpa judul")
        safe_link = _safe_url(art.get("url"))
        entered_at = art.get("created_at") or art.get("published_at")
        published_at = art.get("published_at") or entered_at

        if topic_id:
            topic = topic_map.get(topic_id) or {}
            stat = stats_map.get(topic_id) or {}
            topic_label = topic.get("label") or topic_id
            topic_keywords = list(topic.get("keywords") or [])[:5]
            trend_score = float(topic.get("trend_score") or 0.0)
            is_trending = bool(stat.get("is_trending"))
            topic_date = stat.get("date")
            stage_key = "clustered"
            stream_counts["clustered"] += 1
            if is_trending:
                stream_counts["trending"] += 1

            stage_label = "Trending Dashboard" if is_trending else "Terklaster ke Topik"
            stage_badge = "success"
            gold_detail = "Trending aktif" if is_trending else f"Skor {trend_score:.2f}"
            steps = [
                {"code": "01", "name": "Bronze Ingest", "state": "done", "detail": source},
                {
                    "code": "02",
                    "name": "NLP TF-IDF",
                    "state": "done",
                    "detail": "Terindeks CSR" if (url_hash and url_hash in seen_keys) else "Vektor diproses",
                },
                {"code": "03", "name": "Klaster Topik", "state": "done", "detail": topic_label},
                {"code": "04", "name": "Gold & UI", "state": "done", "detail": gold_detail},
            ]
            recent_samples_by_topic.setdefault(topic_id, [])
            if len(recent_samples_by_topic[topic_id]) < 3:
                recent_samples_by_topic[topic_id].append(
                    {"title": title, "source": source, "url": safe_link, "published_at": published_at}
                )
        elif url_hash and url_hash in seen_keys:
            topic_label = None
            topic_keywords = []
            trend_score = 0.0
            is_trending = False
            topic_date = None
            stage_key = "singleton"
            stream_counts["singleton"] += 1
            stage_label = "Singleton (Tunggu Serupa)"
            stage_badge = "idle"
            steps = [
                {"code": "01", "name": "Bronze Ingest", "state": "done", "detail": source},
                {"code": "02", "name": "NLP TF-IDF", "state": "done", "detail": "Vektor tersimpan"},
                {"code": "03", "name": "Klaster Topik", "state": "waiting", "detail": "Belum ≥2 artikel mirip"},
                {"code": "04", "name": "Gold & UI", "state": "pending", "detail": "Menunggu klaster"},
            ]
        else:
            topic_label = None
            topic_keywords = []
            trend_score = 0.0
            is_trending = False
            topic_date = None
            stage_key = "queued"
            stream_counts["queued"] += 1
            stage_label = "Diproses NLP DAG" if analytics_running else "Antrean NLP DAG"
            stage_badge = "running"
            steps = [
                {"code": "01", "name": "Bronze Ingest", "state": "done", "detail": source},
                {
                    "code": "02",
                    "name": "NLP TF-IDF",
                    "state": "active",
                    "detail": "Sedang diproses DAG" if analytics_running else "Menunggu batch DAG",
                },
                {"code": "03", "name": "Klaster Topik", "state": "pending", "detail": "Menunggu TF-IDF"},
                {"code": "04", "name": "Gold & UI", "state": "pending", "detail": "Menunggu klaster"},
            ]

        if not article_stage_filter or stage_key == article_stage_filter:
            all_traces.append(
                {
                    "url_hash": url_hash,
                    "title": title,
                    "url": safe_link,
                    "source": source,
                    "entered_at": entered_at,
                    "published_at": published_at,
                    "stage_key": stage_key,
                    "stage_label": stage_label,
                    "stage_badge": stage_badge,
                    "topic_id": topic_id,
                    "topic_label": topic_label,
                    "topic_keywords": topic_keywords,
                    "topic_date": topic_date,
                    "trend_score": round(trend_score, 2),
                    "is_trending": is_trending,
                    "steps": steps,
                }
            )

    preview_need_ids = [
        t["topic_id"]
        for t in top_active_topics
        if t.get("topic_id") and len(recent_samples_by_topic.get(t["topic_id"], [])) < 3
    ]
    if preview_need_ids:
        for art in (
            db.articles.find(
                {"topic_id": {"$in": preview_need_ids}},
                {"_id": 0, "topic_id": 1, "title": 1, "source": 1, "url": 1, "published_at": 1},
            )
            .sort([("published_at", DESCENDING)])
            .limit(24)
        ):
            tid = art.get("topic_id")
            if not tid:
                continue
            bucket = recent_samples_by_topic.setdefault(tid, [])
            if len(bucket) >= 3:
                continue
            title = str(art.get("title") or "")
            if any(item["title"] == title for item in bucket):
                continue
            bucket.append(
                {
                    "title": title,
                    "source": str(art.get("source") or "-"),
                    "url": _safe_url(art.get("url")),
                    "published_at": art.get("published_at"),
                }
            )

    cluster_preview = []
    for topic in top_active_topics:
        tid = topic.get("topic_id")
        if not tid:
            continue
        stat = stats_map.get(tid) or {}
        cluster_preview.append(
            {
                "topic_id": tid,
                "label": topic.get("label") or tid,
                "keywords": list(topic.get("keywords") or [])[:5],
                "article_count": int(topic.get("article_count") or 0),
                "portal_count": int(topic.get("portal_count") or len(topic.get("portals") or [])),
                "portals": list(topic.get("portals") or []),
                "trend_score": round(float(topic.get("trend_score") or 0.0), 2),
                "is_trending": bool(stat.get("is_trending")),
                "date": stat.get("date"),
                "samples": recent_samples_by_topic.get(tid, []),
            }
        )

    return all_traces[: max(1, int(article_limit))], stream_counts, cluster_preview


def build_pipeline_error_context(
    dag_filter="", status_filter="", trigger_filter="", article_stage_filter="", error=""
):
    dags = _discover_dag_specs()
    for dag in dags:
        dag.update(
            {
                "last_status": "idle",
                "last_status_label": _STATUS_LABELS["idle"],
                "last_started_at": None,
                "last_duration": "—",
                "total_runs": 0,
                "success_runs": 0,
                "failed_runs": 0,
                "success_rate": None,
            }
        )
    return {
        "dags": dags,
        "dag_options": [d["dag_id"] for d in dags],
        "dag_filter": dag_filter,
        "status_filter": status_filter,
        "trigger_filter": trigger_filter,
        "article_stage_filter": article_stage_filter,
        "cards": [
            {"key": "dag_count", "label": "DAG Terdaftar", "value": len(dags), "hint": _dag_schedule_hint(dags)},
            {"key": "success_rate", "label": "Keberhasilan Run", "value": None, "hint": "Database tidak terjangkau"},
            {"key": "unassigned_articles", "label": "Antrean Artikel", "value": None, "hint": "Database tidak terjangkau"},
            {"key": "vocab_saturation", "label": "Saturasi Vocab", "value": None, "hint": "Database tidak terjangkau"},
        ],
        "stages": [],
        "portals": [],
        "nlp_health": None,
        "article_traces": [],
        "stream_counts": {"total": 0, "clustered": 0, "queued": 0, "singleton": 0, "trending": 0},
        "cluster_preview": [],
        "runs": [],
        "filtered_run_count": 0,
        "total_runs": 0,
        "has_runs": False,
        "has_running_dag": False,
        "latest_run_at": None,
        "server_time_utc": datetime.now(timezone.utc),
        "db_connected": False,
        "airflow_health": {
            "reachable": False,
            "status": "offline",
            "badge": "idle",
            "label": "Airflow Offline · Fallback Scheduler",
            "metadatabase": "offline",
            "scheduler": "offline",
            "dag_processor": "offline",
        },
        "fallback_scheduler": _build_fallback_scheduler_info(),
        "api_health": {
            "reachable": False,
            "stage_status": "offline",
            "metric": "API Offline",
            "detail": "FastAPI belum diperiksa",
        },
        "error": error,
    }


def load_pipeline_overview(
    dag_filter="",
    status_filter="",
    trigger_filter="",
    article_stage_filter="",
    article_limit=24,
    limit=30,
):
    client = _client()
    try:
        db = client[os.getenv("MONGO_DB_NAME", "news_monitoring_db")]
        dags = _discover_dag_specs()
        services = _probe_services()

        total_articles = int(db.articles.count_documents({}))
        unassigned_articles = int(db.articles.count_documents({"topic_id": None}))
        assigned_articles = max(0, total_articles - unassigned_articles)
        assigned_pct = (
            round((assigned_articles / total_articles) * 100.0, 1)
            if total_articles > 0
            else 0.0
        )

        portal_rows = list(
            db.articles.aggregate(
                [
                    {
                        "$group": {
                            "_id": "$source",
                            "count": {"$sum": 1},
                            "latest_published_at": {"$max": "$published_at"},
                        }
                    },
                    {"$sort": {"count": -1, "_id": 1}},
                ]
            )
        )
        portals = []
        for row in portal_rows:
            src = row.get("_id")
            if not isinstance(src, str) or not src:
                continue
            cnt = int(row.get("count", 0))
            pct = round((cnt / total_articles) * 100.0, 1) if total_articles > 0 else 0.0
            portals.append(
                {
                    "source": src,
                    "count": cnt,
                    "percentage": pct,
                    "latest_published_at": row.get("latest_published_at"),
                }
            )

        active_topics = int(db.topics.count_documents({"status": "active"}))
        archived_topics = int(db.topics.count_documents({"status": "archived"}))
        total_topics = int(db.topics.count_documents({}))

        daily_stats_count = int(db.topic_daily_stats.count_documents({}))
        latest_stat = db.topic_daily_stats.find_one(
            {}, {"date": 1}, sort=[("date", DESCENDING)]
        )
        latest_stats_date = latest_stat.get("date") if latest_stat else None
        trending_count = (
            int(
                db.topic_daily_stats.count_documents(
                    {"date": latest_stats_date, "is_trending": True}
                )
            )
            if latest_stats_date
            else 0
        )

        nlp_state = db.nlp_state.find_one({"state_id": "tfidf_vectorizer"}, {"_id": 0})
        if nlp_state:
            terms_count = len(nlp_state.get("terms") or [])
            max_features = max(1, int(nlp_state.get("max_features") or 15000))
            saturation_pct = round((terms_count / max_features) * 100.0, 1)
            ngram_range = nlp_state.get("ngram_range") or [1, 1]
            ngram_label = (
                "Unigram + Bigram"
                if len(ngram_range) == 2 and int(ngram_range[1]) >= 2
                else "Unigram"
            )
            min_ngram_df = int(nlp_state.get("min_ngram_df", 2))
            max_df_pct = round(float(nlp_state.get("max_df_ratio", 0.60)) * 100.0)
            total_docs_vocab = int(nlp_state.get("total_docs", 0))
            nlp_updated_at = nlp_state.get("updated_at")
        else:
            terms_count = 0
            max_features = 15000
            saturation_pct = 0.0
            ngram_label = "—"
            min_ngram_df = 2
            max_df_pct = 60
            total_docs_vocab = 0
            nlp_updated_at = None

        nlp_health = {
            "has_state": bool(nlp_state),
            "terms_count": terms_count,
            "terms_display": _format_int(terms_count),
            "max_features": max_features,
            "max_features_display": _format_int(max_features),
            "saturation_pct": saturation_pct,
            "total_docs": total_docs_vocab,
            "ngram_label": ngram_label,
            "min_ngram_df": min_ngram_df,
            "max_df_pct": max_df_pct,
            "updated_at": nlp_updated_at,
            "total_articles": total_articles,
            "assigned_articles": assigned_articles,
            "unassigned_articles": unassigned_articles,
            "assigned_pct": assigned_pct,
            "active_topics": active_topics,
            "archived_topics": archived_topics,
            "total_topics": total_topics,
            "daily_stats_count": daily_stats_count,
            "trending_count": trending_count,
            "latest_stats_date": latest_stats_date,
        }

        all_stats_rows = list(
            db.pipeline_runs.aggregate(
                [
                    {"$sort": {"started_at": -1}},
                    {
                        "$group": {
                            "_id": "$dag_id",
                            "total_runs": {"$sum": 1},
                            "success_runs": {
                                "$sum": {
                                    "$cond": [{"$eq": ["$status", "success"]}, 1, 0]
                                }
                            },
                            "failed_runs": {
                                "$sum": {
                                    "$cond": [{"$eq": ["$status", "failed"]}, 1, 0]
                                }
                            },
                            "last_status": {"$first": "$status"},
                            "last_started_at": {"$first": "$started_at"},
                            "last_duration": {"$first": "$duration_seconds"},
                        }
                    },
                ]
            )
        )
        stats_by_dag = {row["_id"]: row for row in all_stats_rows if row.get("_id")}

        total_runs = 0
        total_success = 0
        latest_run_at = None
        for dag in dags:
            st = stats_by_dag.get(dag["dag_id"])
            if st:
                d_total = int(st.get("total_runs", 0))
                d_succ = int(st.get("success_runs", 0))
                d_fail = int(st.get("failed_runs", 0))
                last_status = st.get("last_status") or "idle"
                last_started = st.get("last_started_at")
                total_runs += d_total
                total_success += d_succ
                if last_started and (latest_run_at is None or last_started > latest_run_at):
                    latest_run_at = last_started
                dag.update(
                    {
                        "last_status": last_status,
                        "last_status_label": _STATUS_LABELS.get(last_status, last_status),
                        "last_started_at": last_started,
                        "last_duration": _format_duration(st.get("last_duration")),
                        "total_runs": d_total,
                        "success_runs": d_succ,
                        "failed_runs": d_fail,
                        "success_rate": round((d_succ / d_total) * 100.0) if d_total > 0 else None,
                    }
                )
            else:
                dag.update(
                    {
                        "last_status": "idle",
                        "last_status_label": _STATUS_LABELS["idle"],
                        "last_started_at": None,
                        "last_duration": "—",
                        "total_runs": 0,
                        "success_runs": 0,
                        "failed_runs": 0,
                        "success_rate": None,
                    }
                )

        run_query = {}
        if dag_filter:
            run_query["dag_id"] = dag_filter
        if status_filter:
            run_query["status"] = status_filter
        if trigger_filter:
            run_query["trigger"] = trigger_filter

        raw_runs = list(
            db.pipeline_runs.find(run_query, {"_id": 0})
            .sort([("started_at", DESCENDING)])
            .limit(max(1, int(limit)))
        )
        runs = []
        for doc in raw_runs:
            status = doc.get("status") or "running"
            runs.append(
                {
                    "run_id": doc.get("run_id", "-"),
                    "dag_id": doc.get("dag_id", "-"),
                    "task_id": doc.get("task_id", "-"),
                    "trigger": doc.get("trigger", "manual"),
                    "status": status,
                    "status_label": _STATUS_LABELS.get(status, status),
                    "started_at": doc.get("started_at"),
                    "finished_at": doc.get("finished_at"),
                    "duration_display": _format_duration(doc.get("duration_seconds")),
                    "output_summary": _format_run_summary(doc),
                    "detail_items": _build_run_detail_items(doc),
                    "error_message": doc.get("error_message"),
                }
            )

        has_running_dag = any(d.get("last_status") == "running" for d in dags) or any(
            r.get("status") == "running" for r in runs
        )
        analytics_running = any(
            d.get("dag_id") == "news_analytics_pipeline" and d.get("last_status") == "running"
            for d in dags
        )
        article_traces, stream_counts, cluster_preview = _build_article_traces_and_clusters(
            db,
            nlp_state,
            article_stage_filter=article_stage_filter,
            article_limit=article_limit,
            analytics_running=analytics_running,
        )

        api_info = services["api"]
        stages = [
            {
                "code": "BRONZE",
                "title": "Ingestion",
                "subtitle": "RSS + Web Index",
                "metric": f"{_format_int(total_articles)} artikel",
                "detail": f"{len(portals)} portal berita aktif",
                "status": "ok" if total_articles > 0 else "pending",
            },
            {
                "code": "SILVER",
                "title": "NLP Clustering",
                "subtitle": "TF-IDF + Cosine",
                "metric": f"{_format_int(active_topics)} topik aktif",
                "detail": f"{assigned_pct}% artikel terklaster",
                "status": "ok" if active_topics > 0 else "pending",
            },
            {
                "code": "GOLD",
                "title": "Daily Stats",
                "subtitle": "SMA-7/14 & Growth",
                "metric": f"{_format_int(trending_count)} topik trending",
                "detail": f"{_format_int(daily_stats_count)} baris statistik harian",
                "status": "ok" if daily_stats_count > 0 else "pending",
            },
            {
                "code": "SERVING",
                "title": "API & Monitor",
                "subtitle": "FastAPI + Django UI",
                "metric": api_info["metric"],
                "detail": api_info["detail"],
                "status": api_info["stage_status"],
            },
        ]

        cards = _build_pipeline_cards(
            dags, total_runs, total_success, unassigned_articles, nlp_state
        )

        return {
            "dags": dags,
            "dag_options": [d["dag_id"] for d in dags],
            "dag_filter": dag_filter,
            "status_filter": status_filter,
            "trigger_filter": trigger_filter,
            "article_stage_filter": article_stage_filter,
            "cards": cards,
            "stages": stages,
            "portals": portals,
            "nlp_health": nlp_health,
            "article_traces": article_traces,
            "stream_counts": stream_counts,
            "cluster_preview": cluster_preview,
            "runs": runs,
            "filtered_run_count": len(runs),
            "total_runs": total_runs,
            "has_runs": total_runs > 0,
            "has_running_dag": has_running_dag,
            "latest_run_at": latest_run_at,
            "server_time_utc": datetime.now(timezone.utc),
            "db_connected": True,
            "airflow_health": services["airflow"],
            "fallback_scheduler": services["fallback_scheduler"],
            "api_health": api_info,
        }
    finally:
        client.close()
