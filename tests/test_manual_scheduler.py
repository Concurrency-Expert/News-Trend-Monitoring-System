"""Unit tests for the production pipeline scheduler."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock

from src.scheduler import run_cycle, run_scheduler


def test_run_cycle_isolates_ingestion_failure_and_still_runs_analytics() -> None:
    bad_ing = MagicMock()
    bad_ing.run.side_effect = RuntimeError("network error")
    ok_ana = MagicMock()
    ok_ana.run.return_value = {"topics_created": 1}

    run_cycle(
        run_ingestion=True,
        ingestion_factory=lambda: bad_ing,
        analytics_factory=lambda: ok_ana,
    )

    bad_ing.run.assert_called_once()
    ok_ana.run.assert_called_once()


def test_run_scheduler_respects_intervals_and_max_cycles() -> None:
    ing = MagicMock()
    ing.run.return_value = {"saved": 5}
    ana = MagicMock()
    ana.run.return_value = {"topics_created": 1}

    stop_event = threading.Event()
    cycles = run_scheduler(
        ingestion_interval_seconds=3600,
        analytics_interval_seconds=1,
        stop_event=stop_event,
        max_cycles=2,
        ingestion_factory=lambda: ing,
        analytics_factory=lambda: ana,
    )

    assert cycles == 2
    assert ing.run.call_count == 1
    assert ana.run.call_count == 2
def test_run_scheduler_supports_ingestion_faster_than_analytics(monkeypatch) -> None:
    ing = MagicMock()
    ing.run.return_value = {"saved": 1}
    ana = MagicMock()
    ana.run.return_value = {"topics_created": 1}

    clock = {"now": 0.0}
    waits: list[float] = []

    class FakeEvent:
        def is_set(self) -> bool:
            return False

        def wait(self, timeout: float = 0.0) -> bool:
            waits.append(timeout)
            clock["now"] += timeout
            return False

    monkeypatch.setattr("src.scheduler.time.monotonic", lambda: clock["now"])

    # 10 min (600s) ingestion vs 15 min (900s) analytics across 4 cycles:
    # t=0s (both), t=600s (ing), t=900s (ana), t=1200s (ing)
    cycles = run_scheduler(
        ingestion_interval_seconds=600,
        analytics_interval_seconds=900,
        stop_event=FakeEvent(),  # type: ignore[arg-type]
        max_cycles=4,
        ingestion_factory=lambda: ing,
        analytics_factory=lambda: ana,
    )

    assert cycles == 4
    assert ing.run.call_count == 3
    assert ana.run.call_count == 2
    assert waits == [600.0, 300.0, 300.0]


def test_run_cycle_sets_scheduler_default_trigger() -> None:
    class DummyPipeline:
        def __init__(self) -> None:
            self.default_trigger = "manual"
            self.seen_trigger = None

        def run(self) -> dict[str, int]:
            self.seen_trigger = self.default_trigger
            return {"ok": 1}

    ing = DummyPipeline()
    ana = DummyPipeline()
    run_cycle(
        run_ingestion=True,
        run_analytics=True,
        ingestion_factory=lambda: ing,  # type: ignore[return-value]
        analytics_factory=lambda: ana,  # type: ignore[return-value]
    )
    assert ing.seen_trigger == "scheduler"
    assert ana.seen_trigger == "scheduler"