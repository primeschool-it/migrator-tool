"""Tests for the progress tracker used by long-running workflow operations.

Run with `pytest tests/` or directly with `python tests/test_progress.py`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.core.progress import ProgressTracker, create_progress, get_progress  # noqa: E402


def test_steps_and_percent_are_reported():
    t = ProgressTracker(operation_id="op1")
    t.add_step("Connecting", "running")
    t.percent = 5
    t.set_status("running", "Connecting")
    t.update_step("Connecting", "complete")

    d = t.to_dict()
    assert d["status"] == "running"
    assert d["percent"] == 5
    assert d["steps"][0] == {"message": "Connecting", "status": "complete", "time": d["steps"][0]["time"]}


def test_error_replaces_the_stale_step_message():
    """On failure `message` must be the error, not whatever step was running.

    A UI that renders `message` otherwise reports the last step as the outcome.
    """
    t = ProgressTracker(operation_id="op2")
    t.add_step("Checking template database 'nope'", "running")
    t.set_status("running", "Checking template database 'nope'")

    t.set_error("Template database 'nope' does not exist")

    d = t.to_dict()
    assert d["status"] == "error"
    assert d["error"] == "Template database 'nope' does not exist"
    assert d["message"] == "Template database 'nope' does not exist"
    assert d["message"] != "Checking template database 'nope'"


def test_error_marks_the_in_flight_step_failed():
    """The log should show which step broke, not leave it spinning."""
    t = ProgressTracker(operation_id="op3")
    t.add_step("Connecting", "running")
    t.update_step("Connecting", "complete")
    t.add_step("Dropping database", "running")

    t.set_error("database is in use")

    steps = {s["message"]: s["status"] for s in t.to_dict()["steps"]}
    assert steps["Connecting"] == "complete", "finished steps must stay complete"
    assert steps["Dropping database"] == "error"


def test_registry_round_trip():
    t = create_progress("op4")
    assert get_progress("op4") is t
    assert get_progress("nonexistent") is None


if __name__ == "__main__":
    passed = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"  PASS  {name}")
            passed += 1
    print(f"\n{passed} passed")
