from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.append(str(PROJECT_ROOT))

from src.ingestion.pipeline import NewsIngestionPipeline

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:  # Allow local importing/testing outside an Airflow runtime.
    DAG = None
    PythonOperator = None

logger = logging.getLogger(__name__)

INGESTION_SCHEDULE = (
    os.getenv("AIRFLOW_INGESTION_SCHEDULE", "0 */3 * * *").strip() or "0 */3 * * *"
)


def run_news_ingestion(**context: Any) -> dict[str, Any]:
    """Execute one batch of NewsIngestionPipeline."""
    del context
    pipeline = NewsIngestionPipeline()
    if hasattr(pipeline, "default_trigger"):
        pipeline.default_trigger = "airflow"
    result = pipeline.run()
    logger.info("Airflow ingestion finished: %s", result)
    return result


if DAG is not None and PythonOperator is not None:
    default_args = {
        "owner": "Evan Haryo Widodo",
        "depends_on_past": False,
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
    }

    dag = DAG(
        dag_id="news_ingestion_pipeline",
        description="Dual-channel news ingestion (RSS + Web Index) into MongoDB Bronze Layer",
        default_args=default_args,
        start_date=datetime(2026, 11, 1, tzinfo=timezone.utc),
        schedule=INGESTION_SCHEDULE,
        catchup=False,
        max_active_runs=1,
        tags=["ingestion", "bronze", "mongodb"],
    )

    ingest_task = PythonOperator(
        task_id="run_dual_channel_ingestion",
        python_callable=run_news_ingestion,
        dag=dag,
    )
else:
    dag = None
    ingest_task = None