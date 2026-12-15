"""The project page says where the operator is and what comes next."""

from src.services.progress import progress_state

STAGES = [{"stage": 1, "tables": 5, "loaded": 0}, {"stage": 2, "tables": 58, "loaded": 0},
          {"stage": 3, "tables": 77, "loaded": 0}]


MAPPED = {"kind": "map", "stage": None, "dry_run": False, "ok": True, "summary": "", "at": "x"}


def _state(log, stages=STAGES, created=True, mapped=10, unclassified=0, map_pressed=True):
    log = ([MAPPED] if map_pressed else []) + list(log)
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
    after_fin = log + [run(None, False, kind="finalize")]
    assert _state(after_fin)["next"]["key"] == "filestore"
    after_files = after_fin + [run(None, False, kind="filestore")]
    assert _state(after_files)["next"]["key"] == "crons"
    assert _state(after_files + [run(None, False, kind="crons")])["next"]["key"] == "done"


# --- Map tables is not "done" when the databases have tables the mappings do not know --

from types import SimpleNamespace as _M

from src.services.progress import mapping_drift


def _maps():
    return [_M(target_table="res_partner", source_table="res_partner"),
            _M(target_table="stock_picking", source_table=None)]


def test_drift_new_target_table():
    d = mapping_drift(["res_partner"], ["res_partner", "stock_picking", "stock_move"], _maps())
    assert d == {"new_target": ["stock_move"], "new_source": []}


def test_drift_source_table_appeared():
    d = mapping_drift(["res_partner", "stock_picking"], ["res_partner", "stock_picking"], _maps())
    assert d == {"new_target": [], "new_source": ["stock_picking"]}


def test_no_drift():
    assert mapping_drift(["res_partner"], ["res_partner", "stock_picking"], _maps()) == {
        "new_target": [], "new_source": []}


def test_map_step_not_done_on_drift():
    p = progress_state(target_created=True, tables_mapped=10, unclassified=0, stages=[],
                       run_log=[], drift={"new_target": ["stock_move"], "new_source": []})
    step = next(s for s in p["steps"] if s["key"] == "map")
    assert step["state"] == "next"
    assert p["next"]["key"] == "map" and "Map tables again" in p["next"]["text"]


def test_after_recreate_map_tables_comes_next_even_with_old_mappings():
    # Recreate target clears the run log; the mappings themselves are still there
    p = _state([], map_pressed=False)
    assert p["next"]["key"] == "map"


def test_wizard_tables_in_the_source_are_not_drift():
    """Never paired by Map tables (never migrated) - counting them kept the banner on
    Map tables forever."""
    maps = [_M(target_table="crm_lead_lost", source_table=None, table_type="wizard"),
            _M(target_table="ir_profile", source_table=None, table_type="system"),
            _M(target_table="crm_tag", source_table=None, table_type="excluded")]
    d = mapping_drift(["crm_lead_lost", "ir_profile", "crm_tag"],
                      ["crm_lead_lost", "ir_profile", "crm_tag"], maps)
    assert d == {"new_target": [], "new_source": ["crm_tag"]}  # excluded: a real change
