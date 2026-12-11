"""Where the operator is in a project, and what to do next.

Built from the project's run log (`MigrationWorkflow.run_log`: every stage / Finalize
run on the current target) and what the target holds. A stage counts as done once a
real run finished without failed tables; a stage whose tables hold migrated rows but
has no logged run (runs from before the log existed) counts as done too.
"""

from typing import Any, Dict, List, Optional


def _last(log: List[Dict[str, Any]], kind: str, stage, dry: bool) -> Optional[Dict[str, Any]]:
    for r in reversed(log or []):
        if r.get("kind") == kind and r.get("stage") == stage and bool(r.get("dry_run")) == dry:
            return r
    return None


def progress_state(*, target_created: bool, tables_mapped: int, unclassified: int,
                   stages: List[Dict[str, Any]], run_log: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{"steps": [{key, label, state, last_run, last_dry_run}], "next": {key, text}}.

    `stages`: [{"stage": n, "tables": count, "loaded": count}] in order.
    state: done | next | todo | warn.
    """
    steps: List[Dict[str, Any]] = []
    nxt: Optional[Dict[str, str]] = None

    def add(key, label, done, next_text, warn=None, last_run=None, last_dry=None):
        nonlocal nxt
        state = "done" if done else "todo"
        if not done and nxt is None:
            state = "warn" if warn else "next"
            nxt = {"key": key, "text": warn or next_text}
        steps.append({"key": key, "label": label, "state": state,
                      "last_run": last_run, "last_dry_run": last_dry})

    add("target", "Target", target_created, "Create the target database (step 1).")
    add("map", "Map tables", target_created and tables_mapped > 0 and not unclassified,
        "Press Map tables (step 2)." if not unclassified else
        f"{unclassified} table(s) have no type - press Map tables (step 2).")

    for st in stages:
        n = st["stage"]
        if not st.get("tables"):
            continue
        run, dry = _last(run_log, "stage", n, False), _last(run_log, "stage", n, True)
        done = bool(run and run.get("ok")) or (run is None and st.get("loaded", 0) > 0)
        warn = None
        if run and not run.get("ok"):
            text = f"Stage {n}: the last run had failures - check them, fix, and run stage {n} again."
            warn = text
        elif dry is None or (run is None and dry and not dry.get("ok")):
            text = (f"Stage {n}: dry run first." if dry is None else
                    f"Stage {n}: the dry run reported failures - check them before running.")
        else:
            text = f"Stage {n}: the dry run is done - run stage {n}."
        add(f"stage{n}", f"Stage {n}", done, text, warn, run, dry)

    run, dry = _last(run_log, "finalize", None, False), _last(run_log, "finalize", None, True)
    add("finalize", "Finalize", bool(run and run.get("ok")),
        "Finalize: dry run first." if dry is None else "Finalize: the dry run is done - run Finalize.",
        "Finalize: the last run had failures - check them and run again."
        if run and not run.get("ok") else None, run, dry)

    if nxt is None:
        nxt = {"key": "done", "text": "All steps done - check the result in the target Odoo."}
    return {"steps": steps, "next": nxt}
