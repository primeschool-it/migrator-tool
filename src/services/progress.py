"""Where the operator is in a project, and what to do next.

Built from the project's run log (`MigrationWorkflow.run_log`: every stage / Finalize
run on the current target) and what the target holds. A stage counts as done once a
real run finished without failed tables; a stage whose tables hold migrated rows but
has no logged run (runs from before the log existed) counts as done too.
"""

from typing import Any, Dict, Iterable, List, Optional


def mapping_drift(source_tables: Iterable[str], target_tables: Iterable[str],
                  mappings: Iterable[Any]) -> Dict[str, List[str]]:
    """Tables the mappings do not know about - a module installed since Map tables ran.

    new_target: target tables with no mapping at all (stock installed in the template).
    new_source: mapped target tables that had no source table, whose source table now
                exists (stock installed in the source after Map tables).
    Either means Map tables must run again; until then those tables are silently skipped.
    """
    source, maps = set(source_tables), list(mappings)
    known = {m.target_table for m in maps}
    return {
        "new_target": sorted(set(target_tables) - known),
        # Wizard and system tables are never migrated, so Map tables never pairs them:
        # a source that has them (crm's lead-to-opportunity pop-ups) is not drift.
        "new_source": sorted(m.target_table for m in maps
                             if not m.source_table and m.target_table in source
                             and getattr(m, "table_type", None) not in ("wizard", "system")),
    }


def _last(log: List[Dict[str, Any]], kind: str, stage, dry: bool) -> Optional[Dict[str, Any]]:
    for r in reversed(log or []):
        if r.get("kind") == kind and r.get("stage") == stage and bool(r.get("dry_run")) == dry:
            return r
    return None


def progress_state(*, target_created: bool, tables_mapped: int, unclassified: int,
                   stages: List[Dict[str, Any]], run_log: List[Dict[str, Any]],
                   drift: Optional[Dict[str, List[str]]] = None) -> Dict[str, Any]:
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
    new_t, new_s = (drift or {}).get("new_target", []), (drift or {}).get("new_source", [])
    if new_t or new_s:
        parts = [f"{len(t)} {where} table(s) {e}" for t, where, e in (
            (new_t, "target", "have no mapping"), (new_s, "source", "appeared since"))
            if t]
        example = ", ".join((new_t + new_s)[:3])
        map_text = (f"{' and '.join(parts)} the last Map tables (e.g. {example}) - "
                    f"a module was installed? Press Map tables again (step 2).")
    elif unclassified:
        map_text = f"{unclassified} table(s) have no type - press Map tables (step 2)."
    else:
        map_text = "Press Map tables (step 2) - after every Create / Recreate target."
    # Sequential: Map tables counts only when pressed since the target was (re)created -
    # Recreate target clears the run log. Mappings and choices are kept either way.
    mapped_now = _last(run_log, "map", None, False) is not None
    add("map", "Map tables",
        target_created and mapped_now and tables_mapped > 0 and not unclassified
        and not new_t and not new_s,
        map_text, last_run=_last(run_log, "map", None, False))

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

    # Files: the attachments' contents (filestore), after Finalize.
    run = _last(run_log, "filestore", None, False)
    add("filestore", "Files", bool(run and run.get("ok")),
        "Copy the attachments' files (step 5) - set the filestore folders in Edit project first.",
        "Files: the last copy had errors - check them and copy again."
        if run and not run.get("ok") else None, run, _last(run_log, "filestore", None, True))

    # Crons: off during the migration, turned on by the operator (step 6) - last.
    run = _last(run_log, "crons", None, False)
    add("crons", "Crons", bool(run and run.get("ok")),
        "Activate crons (step 6) when the migration is checked - they are off until then.",
        None, run, None)

    if nxt is None:
        nxt = {"key": "done", "text": "All steps done - check the result in the target Odoo."}
    return {"steps": steps, "next": nxt}
