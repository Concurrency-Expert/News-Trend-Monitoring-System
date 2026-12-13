from datetime import datetime, timedelta
import logging
import sys
from pathlib import Path

from airflow import DAG
from airflow.operators.python import PythonOperator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.append(str(PROJECT_ROOT))

from src.ingestion.pipeline import NewsIngestionPipeline

logger = logging.getLogger(__name__)


def run_news_ingestion(**context) -> dict:
    pipeline = NewsIngestionPipeline()
    if hasattr(pipeline, "default_trigger"):
        pipeline.default_trigger = "airflow"
    result = pipeline.run()
    logger.info(f"Airflow ingestion finished: {result}")
    return result


default_args = {
    "owner": "Evan Haryo Widodo",
    "depends_on_past": False,
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
}

with DAG(
    dag_id="news_ingestion_pipeline",
    description="Dual-channel news ingestion (RSS + Web Index) into MongoDB Bronze Layer",
    default_args=default_args,
    start_date=datetime(2026, 11, 1),
    schedule="0 */3 * * *",
    catchup=False,
    max_active_runs=1,
    tags=["ingestion", "bronze", "mongodb"],
) as dag:
    ingest_task = PythonOperator(
        task_id="run_dual_channel_ingestion",
        python_callable=run_news_ingestion,
    )