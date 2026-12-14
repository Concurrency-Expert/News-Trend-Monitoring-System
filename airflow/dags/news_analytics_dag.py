"""Airflow DAG orchestrating scheduled NLP topic clustering and trend scoring."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.append(str(PROJECT_ROOT))

from src.analytics.pipeline import NewsAnalyticsPipeline

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:  # Allow local importing/testing outside an Airflow runtime.
    DAG = None
    PythonOperator = None

ANALYTICS_SCHEDULE = (
    os.getenv("AIRFLOW_ANALYTICS_SCHEDULE", "*/30 * * * *").strip() or "*/30 * * * *"
)


def run_news_analytics(**context: Any) -> dict[str, Any]:
    """Execute one batch of NewsAnalyticsPipeline using Airflow logical date if present."""
    logical_date = context.get("logical_date") or context.get("execution_date")
    pipeline = NewsAnalyticsPipeline()
    if hasattr(pipeline, "default_trigger"):
        pipeline.default_trigger = "airflow"
    return pipeline.run(batch_time=logical_date)


if DAG is not None and PythonOperator is not None:
    default_args = {
        "owner": "nlp-team",
        "depends_on_past": False,
        "retries": 1,
        "retry_delay": timedelta(minutes=5),
    }

    dag = DAG(
        dag_id="news_analytics_pipeline",
        default_args=default_args,
        description="Cluster unassigned Indonesian news articles and update trend scores.",
        schedule=ANALYTICS_SCHEDULE,
        start_date=datetime(2026, 11, 1, tzinfo=timezone.utc),
        catchup=False,
        max_active_runs=1,
        tags=["nlp", "analytics", "trending"],
    )

    cluster_and_score_task = PythonOperator(
        task_id="cluster_and_score_topics",
        python_callable=run_news_analytics,
        dag=dag,
    )
else:
    dag = None
    cluster_and_score_task = None