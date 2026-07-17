"""Tests for the shared background-operation runner.

The pattern (make a tracker, run detached, hand back an operation_id, poll it)
was hand-written three times before this existed, each subtly different. These
pin the parts that were wrong in at least one of those copies.

Run with `pytest tests/` or directly with `python tests/test_operations.py`.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.core.operations import start_operation  # noqa: E402
from src.core.progress import get_progress  # noqa: E402


class FakeBackgroundTasks:
    """Stands in for FastAPI's BackgroundTasks, which runs tasks after the response."""

    def __init__(self):
        self.tasks = []

    def add_task(self, fn, *a, **kw):
        self.tasks.append((fn, a, kw))

    def run_all(self):
        for fn, a, kw in self.tasks:
            asyncio.new_event_loop().run_until_complete(fn(*a, **kw))


def test_returns_a_pollable_operation_immediately():
    bg = FakeBackgroundTasks()

    async def work(progress, db):
        progress.set_status("complete", "done")

    out = start_operation(bg, "thing-1", work, start_message="Starting the thing")

    assert out["success"] is True
    assert out["operation_id"].startswith("thing-1-")
    assert out["message"] == "Starting the thing"

    # Pollable before the work has run - the UI starts polling straight away.
    tracker = get_progress(out["operation_id"])
    assert tracker is not None
    assert tracker.status == "pending"


def test_operation_ids_are_unique():
    bg = FakeBackgroundTasks()

    async def work(progress, db):
        pass

    a = start_operation(bg, "same", work)["operation_id"]
    b = start_operation(bg, "same", work)["operation_id"]
    assert a != b, "two runs of the same job must not share a tracker"


def test_work_failure_is_recorded_not_lost():
    """Nothing awaits a background task, so an exception must land on the tracker."""
    bg = FakeBackgroundTasks()

    async def work(progress, db):
        raise RuntimeError("template database is on fire")

    out = start_operation(bg, "boom", work)
    bg.run_all()

    tracker = get_progress(out["operation_id"])
    assert tracker.status == "error"
    assert "on fire" in tracker.error
    assert "on fire" in tracker.message


def test_work_gets_a_session_and_can_report_progress_and_result():
    bg = FakeBackgroundTasks()

    async def work(progress, db):
        assert db is not None, "work must be handed its own session"
        progress.add_step("Step one", "running")
        progress.percent = 50
        progress.update_step("Step one", "complete")
        progress.set_result({"tables": 209})
        progress.set_status("complete", "All done")

    out = start_operation(bg, "job", work)
    bg.run_all()

    d = get_progress(out["operation_id"]).to_dict()
    assert d["status"] == "complete"
    assert d["message"] == "All done"
    assert d["result"] == {"tables": 209}
    assert d["steps"][0]["status"] == "complete"


if __name__ == "__main__":
    passed = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"  PASS  {name}")
            passed += 1
    print(f"\n{passed} passed")
