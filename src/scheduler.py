"""Lightweight production scheduler for periodic ingestion and NLP analytics batches."""

from __future__ import annotations

import logging
import os
import signal
import threading
import time
from typing import Callable, Optional

from src.analytics.pipeline import NewsAnalyticsPipeline
from src.ingestion.pipeline import NewsIngestionPipeline

logger = logging.getLogger(__name__)


def run_cycle(
    run_ingestion: bool,
    run_analytics: bool = True,
    ingestion_factory: Callable[[], NewsIngestionPipeline] = NewsIngestionPipeline,
    analytics_factory: Callable[[], NewsAnalyticsPipeline] = NewsAnalyticsPipeline,
) -> None:
    """Execute one scheduled cycle, isolating ingestion and analytics errors."""
    if run_ingestion:
        try:
            logger.info("Scheduled ingestion cycle started.")
            ing_pipeline = ingestion_factory()
            if hasattr(ing_pipeline, "default_trigger"):
                ing_pipeline.default_trigger = "scheduler"
            summary = ing_pipeline.run()
            logger.info("Scheduled ingestion cycle finished: %s", summary)
        except Exception:
            logger.exception("Scheduled ingestion cycle failed.")

    if run_analytics:
        try:
            logger.info("Scheduled analytics cycle started.")
            ana_pipeline = analytics_factory()
            if hasattr(ana_pipeline, "default_trigger"):
                ana_pipeline.default_trigger = "scheduler"
            summary = ana_pipeline.run()
            logger.info("Scheduled analytics cycle finished: %s", summary)
        except Exception:
            logger.exception("Scheduled analytics cycle failed.")


def run_scheduler(
    ingestion_interval_seconds: int = 10_800,
    analytics_interval_seconds: int = 1_800,
    stop_event: Optional[threading.Event] = None,
    max_cycles: Optional[int] = None,
    ingestion_factory: Callable[[], NewsIngestionPipeline] = NewsIngestionPipeline,
    analytics_factory: Callable[[], NewsAnalyticsPipeline] = NewsAnalyticsPipeline,
) -> int:
    """Run ingestion and analytics pipelines on independent intervals until stopped."""
    if ingestion_interval_seconds < 1 or analytics_interval_seconds < 1:
        raise ValueError("Scheduler intervals must be >= 1 second.")

    event = stop_event or threading.Event()
    now_mono = time.monotonic()
    next_ingestion_ts = now_mono
    next_analytics_ts = now_mono
    cycles = 0

    while not event.is_set():
        now_mono = time.monotonic()
        due_ingestion = now_mono >= next_ingestion_ts
        due_analytics = now_mono >= next_analytics_ts

        if due_ingestion or due_analytics:
            run_cycle(
                run_ingestion=due_ingestion,
                run_analytics=due_analytics,
                ingestion_factory=ingestion_factory,
                analytics_factory=analytics_factory,
            )
            after_mono = time.monotonic()
            if due_ingestion:
                next_ingestion_ts = after_mono + ingestion_interval_seconds
            if due_analytics:
                next_analytics_ts = after_mono + analytics_interval_seconds

            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break

        wait_seconds = max(
            0.0, min(next_ingestion_ts, next_analytics_ts) - time.monotonic()
        )
        event.wait(timeout=wait_seconds)

    return cycles


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    ingestion_interval = int(os.getenv("INGESTION_INTERVAL_SECONDS", "10800"))
    analytics_interval = int(os.getenv("ANALYTICS_INTERVAL_SECONDS", "1800"))

    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received signal %s; shutting down scheduler gracefully.", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    logger.info(
        "Starting News Trend scheduler (ingestion=%ss, analytics=%ss).",
        ingestion_interval,
        analytics_interval,
    )
    run_scheduler(
        ingestion_interval_seconds=ingestion_interval,
        analytics_interval_seconds=analytics_interval,
        stop_event=stop_event,
    )


if __name__ == "__main__":
    main()