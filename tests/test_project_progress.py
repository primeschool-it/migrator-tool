"""The project page says where the operator is and what comes next."""

from src.services.progress import progress_state

STAGES = [{"stage": 1, "tables": 5, "loaded": 0}, {"stage": 2, "tables": 58, "loaded": 0},
          {"stage": 3, "tables": 77, "loaded": 0}]


def _state(log, stages=STAGES, created=True, mapped=10, unclassified=0):
    return progress_state(target_created=created, tables_mapped=mapped,
                          unclassified=unclassified, stages=stages, run_log=log)


def run(stage, dry, ok=True, kind="stage"):
    return {"kind": kind, "stage": stage, "dry_run": dry, "ok": ok, "summary": "", "at": "x"}


def test_fresh_project_starts_with_the_target():
    assert _state([], created=False)["next"]["key"] == "target"


def test_after_mapping_stage_1_dry_run():
    s = _state([])
    assert s["next"] == {"key": "stage1", "text": "Stage 1: dry run first."}


def test_dry_run_done_then_run():
    assert "run stage 1" in _state([run(1, True)])["next"]["text"]


def test_stages_one_and_two_done_next_is_stage_3_dry_run():
    s = _state([run(1, False), run(2, False)])
    assert s["next"] == {"key": "stage3", "text": "Stage 3: dry run first."}
    assert [x["state"] for x in s["steps"]][:5] == ["done", "done", "done", "done", "next"]


def test_failed_run_is_a_warning():
    s = _state([run(1, False, ok=False)])
    assert s["next"]["key"] == "stage1" and "failures" in s["next"]["text"]
    assert s["steps"][2]["state"] == "warn"


def test_runs_from_before_the_log_count_by_loaded_rows():
    stages = [dict(STAGES[0], loaded=5), dict(STAGES[1], loaded=40), STAGES[2]]
    assert _state([], stages=stages)["next"]["key"] == "stage3"


def test_finalize_then_done():
    log = [run(1, False), run(2, False), run(3, False)]
    assert _state(log)["next"]["key"] == "finalize"
    assert _state(log + [run(None, False, kind="finalize")])["next"]["key"] == "done"
