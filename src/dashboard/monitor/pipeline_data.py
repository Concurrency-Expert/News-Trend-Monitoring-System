"""Read-only Airflow DAG & Medallion pipeline telemetry queries for Django monitor."""
import ast
import copy
import os
from datetime import datetime, timezone
from pathlib import Path

from pymongo import DESCENDING, MongoClient

DEFAULT_DAG_SPECS = [
    {
        "dag_id": "news_ingestion_pipeline",
        "task_id": "run_dual_channel_ingestion",
        "layer": "BRONZE",
        "schedule": "0 */3 * * *",
        "schedule_label": "Setiap 3 jam",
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
        "schedule": "*/30 * * * *",
        "schedule_label": "Setiap 30 menit",
        "owner": "nlp-team",
        "retries": 1,
        "retry_delay": "5 menit",
        "tags": ["nlp", "analytics", "trending"],
        "description": "Cluster unassigned Indonesian news articles and update trend scores.",
        "upstream": "news_ingestion_pipeline",
        "downstream": "FastAPI & Django Dashboard",
    },
]

_SCHEDULE_LABELS = {
    "0 */3 * * *": "Setiap 3 jam",
    "*/30 * * * *": "Setiap 30 menit",
}

_STATUS_LABELS = {
    "success": "Berhasil",
    "failed": "Gagal",
    "running": "Berjalan",
    "idle": "Belum ada run",
}


def _client():
    return MongoClient(
        os.getenv("MONGO_URI", "mongodb://localhost:27018"),
        serverSelectionTimeoutMS=2500,
    )


def _format_int(value):
    return f"{int(value):,}".replace(",", ".")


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


def _discover_dag_specs():
    specs = copy.deepcopy(DEFAULT_DAG_SPECS)
    by_id = {item["dag_id"]: item for item in specs}

    dags_dir = Path(__file__).resolve().parents[3] / "airflow" / "dags"
    if not dags_dir.is_dir():
        return specs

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
                "schedule_label": _SCHEDULE_LABELS.get(
                    parsed.get("schedule", ""), parsed.get("schedule", "-")
                ),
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
            if "schedule" in parsed:
                target["schedule_label"] = _SCHEDULE_LABELS.get(
                    parsed["schedule"], parsed["schedule"]
                )
    return specs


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
            "hint": "Ingestion (3 jam) & Analytics (30 mnt)",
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


def build_pipeline_error_context(dag_filter="", status_filter="", error=""):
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
        "cards": [
            {"key": "dag_count", "label": "DAG Terdaftar", "value": len(dags), "hint": "Ingestion (3 jam) & Analytics (30 mnt)"},
            {"key": "success_rate", "label": "Keberhasilan Run", "value": None, "hint": "Database tidak terjangkau"},
            {"key": "unassigned_articles", "label": "Antrean Artikel", "value": None, "hint": "Database tidak terjangkau"},
            {"key": "vocab_saturation", "label": "Saturasi Vocab", "value": None, "hint": "Database tidak terjangkau"},
        ],
        "stages": [],
        "portals": [],
        "nlp_health": None,
        "runs": [],
        "has_runs": False,
        "latest_run_at": None,
        "db_connected": False,
        "error": error,
    }


def load_pipeline_overview(dag_filter="", status_filter="", limit=30):
    client = _client()
    try:
        db = client[os.getenv("MONGO_DB_NAME", "news_monitoring_db")]
        dags = _discover_dag_specs()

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

        # Aggregate per-DAG run telemetry from `pipeline_runs`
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
                    "error_message": doc.get("error_message"),
                }
            )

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
                "metric": f"{len(dags)} DAG terdaftar",
                "detail": "Tersinkron ke MongoDB",
                "status": "ok",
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
            "cards": cards,
            "stages": stages,
            "portals": portals,
            "nlp_health": nlp_health,
            "runs": runs,
            "has_runs": total_runs > 0,
            "latest_run_at": latest_run_at,
            "db_connected": True,
        }
    finally:
        client.close()
