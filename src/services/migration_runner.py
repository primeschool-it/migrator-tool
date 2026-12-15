"""Run a migration stage (or all of them): load tables in order, ids translated as they go.

Tables are typed (src/services/table_types.py) and the type gives the stage:
1 foundation (partners, companies, users), 2 configuration the template already has,
3 business data. Each stage is its own run - its own transaction and report - so a
problem in stage 3 never means re-running stage 1.

Foreign keys are translated to the target's ids while each table is written
(MigrationService.migrate_table): parents come first, so the parent is usually in.
A link to a table loaded *later* - later in this run, or in a later stage
(res_company -> its journals) - is written empty and remembered; it is filled at the
end of the run that loads its parent. Remembered links that wait for a later stage are
kept in the target (schema `migrator`), so they survive between stage runs and vanish
with the target when it is recreated.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from src.models.mapping import TableMapping


@dataclass
class RunResult:
    """Outcome of a full migration run."""

    loaded: List[Dict[str, Any]] = field(default_factory=list)
    skipped: List[Dict[str, Any]] = field(default_factory=list)
    failed: List[Dict[str, Any]] = field(default_factory=list)
    remapped: List[Dict[str, Any]] = field(default_factory=list)
    rows_inserted: int = 0
    rows_updated: int = 0
    fks_rewritten: int = 0
    unmapped_fk_rows: int = 0
    constraints_validated: int = 0
    constraints_still_invalid: List[str] = field(default_factory=list)
    stage: Optional[int] = None
    pending_saved: int = 0

    def to_dict(self) -> Dict[str, Any]:
        # A table that migrated with a column left out is not a failure, but it is not
        # nothing either - the operator has to know which column did not arrive, or a
        # silent gap looks like success.
        warned = [
            {"table": t["table"], "warnings": t["warnings"]}
            for t in self.loaded + self.failed
            if t.get("warnings")
        ]
        return {
            "tables_loaded": len(self.loaded),
            "tables_skipped": len(self.skipped),
            "tables_failed": len(self.failed),
            "warned": warned,
            "rows_inserted": self.rows_inserted,
            "rows_updated": self.rows_updated,
            "fks_rewritten": self.fks_rewritten,
            "unmapped_fk_rows": self.unmapped_fk_rows,
            "constraints_validated": self.constraints_validated,
            "constraints_still_invalid": self.constraints_still_invalid,
            "stage": self.stage,
            "pending_saved": self.pending_saved,
            "loaded": self.loaded,
            "skipped": self.skipped,
            "failed": self.failed,
            "remapped": self.remapped,
        }


PENDING_DDL = """
    CREATE SCHEMA IF NOT EXISTS migrator;
    CREATE TABLE IF NOT EXISTS migrator.pending_fk (
        child text NOT NULL, col text NOT NULL, parent text NOT NULL,
        legacy_id bigint NOT NULL, value bigint NOT NULL,
        PRIMARY KEY (child, col, legacy_id)
    );
"""


async def _load_pending(target_db) -> List[Dict[str, Any]]:
    try:
        rows = await target_db.fetch(
            "SELECT child, col, parent, legacy_id, value FROM migrator.pending_fk"
        )
    except Exception:  # noqa: BLE001 - nothing saved yet
        return []
    return [dict(r) for r in rows]


async def _save_pending(target_db, child_done: set, parents_done: set,
                        keep: List[Dict[str, Any]]):
    """Replace what is stored for this run's tables with what still waits."""
    await target_db.execute(PENDING_DDL)
    if child_done or parents_done:
        await target_db.execute(
            "DELETE FROM migrator.pending_fk WHERE child = ANY($1::text[]) "
            "OR parent = ANY($2::text[])",
            list(child_done), list(parents_done),
        )
    if keep:
        await target_db.executemany(
            "INSERT INTO migrator.pending_fk (child, col, parent, legacy_id, value) "
            "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (child, col, legacy_id) "
            "DO UPDATE SET parent = EXCLUDED.parent, value = EXCLUDED.value",
            [(p["child"], p["col"], p["parent"], int(p["legacy_id"]), int(p["value"]))
             for p in keep],
        )


async def stage_plan(db, project, target_db):
    """(mappings by table, {table: type}, {table: stage}, load order, fks)."""
    from src.services.fk_graph import fetch_foreign_keys
    from src.services.table_types import effective_type, plan_stages

    result = await db.execute(
        select(TableMapping).where(
            TableMapping.project_id == project.id,
            TableMapping.source_table != None,  # noqa: E711
            TableMapping.source_table != "",
        )
    )
    mappings = {m.target_table: m for m in result.scalars().all()}
    types = {t: effective_type(t, m.table_type, m.skip) for t, m in mappings.items()}
    fks = await fetch_foreign_keys(target_db)
    stages, order = plan_stages(types, fks)
    return mappings, types, stages, order, fks


async def run_migration(
    db,
    project,
    source_db,
    target_db,
    dry_run: bool = False,
    progress=None,
    workflow_service=None,
    stage: Optional[int] = None,
    rehearsal: bool = False,
) -> RunResult:
    """Load one stage's tables (all stages if `stage` is None), parents first.

    `rehearsal`: the dry run. Everything is written exactly as in a real run - so the
    database's own rules (check constraints, NOT NULL, unique keys) answer - inside a
    transaction the caller rolls back. Nothing is logged as migrated, and the earlier-
    stage gate only warns. (The old dry run planned writes without sending them, and
    stage 3 reported 0 failures where the real run had 4.)
    """
    from src.services.migration_service import resolve_pending
    from src.services.table_migrator import migrate_mapped_table
    from src.services.table_types import STAGES

    out = RunResult()
    out.stage = stage

    def say(message: str, percent: Optional[int] = None):
        if progress:
            progress.set_status("running", message)
            if percent is not None:
                progress.percent = percent

    def step(message: str):
        if progress:
            progress.add_step(message, "running")
        return message

    def step_done(message: str, status: str = "complete"):
        if progress:
            progress.update_step(message, status)

    # --- work out what to migrate, and in what order --------------------------
    msg = step("Reading table types and foreign keys")
    say(msg, 2)
    mappings, types, stages, order, fks = await stage_plan(db, project, target_db)
    run_tables = [t for t in order if stage is None or stages[t] == stage]
    step_done(msg)
    if not run_tables:
        raise Exception(
            f"Stage {stage} has no tables to migrate." if stage
            else "No tables to migrate: map tables to a source table first."
        )
    # Without x_legacy_id nothing can be matched again or linked to: every table would
    # fail with "column x_legacy_id does not exist". Say what to do once, up front.
    prepared = await target_db.fetchval(
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_schema = 'public' AND column_name = 'x_legacy_id'"
    )
    if not prepared:
        raise Exception(
            "The target has no x_legacy_id columns - it was created before they were "
            "added automatically. Press Create / Recreate target (step 1) first."
        )
    if stage:
        name = STAGES.get(stage, (f"Stage {stage}",))[0]
        step_done(step(f"Stage {stage} - {name}: {len(run_tables)} table(s)"))

    # --- gate: what this stage requires must already be in -------------------
    # A required link into an earlier stage's table that has no migrated rows would
    # drop every row pointing at it. Say so before writing anything.
    if stage and stage > 1:
        missing = []
        for fk in fks:
            p = fk.parent_table
            if (fk.child_table in run_tables and fk.is_required and p in stages
                    and stages[p] < stage and fk.child_table != p):
                try:
                    has = await target_db.fetchval(
                        f'SELECT EXISTS (SELECT 1 FROM "{p}" WHERE x_legacy_id IS NOT NULL)'
                    )
                    src_has = await source_db.fetchval(
                        f'SELECT EXISTS (SELECT 1 FROM "{mappings[p].source_table}")'
                    )
                except Exception:  # noqa: BLE001 - cannot tell: let the load report it
                    continue
                if src_has and not has:
                    missing.append(f"{fk.child_table}.{fk.fk_column} needs {p} "
                                   f"(stage {stages[p]})")
        if missing:
            text = ("Run the earlier stage(s) first - nothing migrated yet in: "
                    + "; ".join(sorted(set(missing))[:10]))
            if not dry_run and not rehearsal:
                raise Exception(text)
            step_done(step("Dry run: " + text), "error")

    # Per-table outcomes for the project's bookkeeping. Recorded only once the run
    # has finished: inside a transaction, a table "migrated" at minute 3 of a run that
    # dies at minute 10 was never kept, and the record must not say otherwise.
    outcomes = []
    pending: List[Dict[str, Any]] = []
    fk_cache: Dict[str, Dict[int, int]] = {}
    later_stages = {t for t, st in stages.items() if stage and st > stage}

    # --- load -------------------------------------------------------------------
    total = len(run_tables)
    for i, table in enumerate(run_tables, start=1):
        mapping = mappings[table]
        percent = 5 + int((i / total) * 80)  # loading owns 5..85

        # "Loading X" goes to the status label, which is transient by nature. The
        # log line is written *after* the table finishes and states the outcome.
        say(f"[{i}/{total}] Loading {table}", percent)

        # Inside the run's transaction (see workflow.run step), each table gets a
        # savepoint: a table that fails is undone on its own - no half-written table
        # stays behind - and the run carries on.
        sp = None
        if not dry_run and hasattr(target_db, "savepoint"):
            sp = target_db.savepoint()
            await sp.start()
        res = await migrate_mapped_table(
            db, project, mapping, source_db, target_db, dry_run=dry_run,
            write_log=not rehearsal,
            deferred_parents=set(run_tables[i:]) | later_stages,
            fk_cache=fk_cache,
            # "[11/18] mail_message: writing 120,000 / 226,480 new rows" - a big table
            # shows what it is doing instead of one frozen line
            on_progress=lambda text, i=i, table=table: say(f"[{i}/{total}] {table}: {text}"),
        )
        fk_cache.pop(table, None)
        if sp is not None:
            if res.ok or res.skipped_reason:
                await sp.commit()
            else:
                await sp.rollback()
                res.warnings.append("rolled back: nothing of this table was kept")

        if res.skipped_reason:
            out.skipped.append(res.to_dict())
            step_done(step(f"[{i}/{total}] {table} - skipped: {res.skipped_reason}"))
        elif res.ok:
            out.loaded.append(res.to_dict())
            out.rows_inserted += res.inserted
            out.rows_updated += res.updated
            pending += [{**p, "child": table} for p in res.pending_fks]
            step_done(
                step(
                    f"[{i}/{total}] {table}: +{res.inserted} inserted, "
                    f"~{res.updated} updated"
                    + (f" ({res.on_match})" if res.on_match != "overwrite" else "")
                    + res.slow_note()
                )
            )
        else:
            out.failed.append(res.to_dict())
            reason = res.errors[0] if res.errors else "no reason reported"
            step_done(step(f"[{i}/{total}] {table} FAILED: {reason}"), "error")

        outcomes.append((table, res.ok, "; ".join(res.errors[:3]) or None))

    if dry_run:
        waiting = len(pending)
        if waiting:
            step_done(step(f"{waiting} link(s) would be filled once their table loads"))
        say("Dry run complete - nothing was written", 100)
        return out

    # --- links that waited for a table loaded later ------------------------------
    loaded = {r["table"] for r in out.loaded}
    pending += await _load_pending(target_db)
    now, keep = [], []
    for p in pending:
        if p["parent"] in loaded:
            now.append(p)
        elif p["parent"] in later_stages:
            keep.append(p)
        else:
            # Parent failed in this run, or was never loaded: stays empty, counted.
            out.unmapped_fk_rows += 1
    if now:
        msg = step(f"Filling {len(now)} link(s) to tables loaded after them")
        say(msg, 88)
        by_child: Dict[str, List[Dict[str, Any]]] = {}
        for p in now:
            by_child.setdefault(p["child"], []).append(p)
        for child, items in by_child.items():
            try:
                resolved, unresolved = await resolve_pending(
                    source_db, target_db, child, items,
                    (project.source_version, project.target_version),
                )
            except Exception as e:  # noqa: BLE001 - reported, the run goes on
                out.remapped.append({"fk": child, "errors": [str(e)]})
                continue
            out.fks_rewritten += resolved
            out.unmapped_fk_rows += sum(unresolved.values())
            out.remapped.append({"fk": child, "updated": resolved,
                                 "unmapped": sum(unresolved.values())})
        step_done(msg)
    out.pending_saved = len(keep)
    await _save_pending(target_db, loaded, loaded, keep)
    if keep:
        step_done(step(
            f"{len(keep)} link(s) wait for a later stage's table - filled when it runs"
        ))

    # --- validate the constraints that waited ------------------------------------------
    # Constraints re-added NOT VALID because rows the target already had do not satisfy
    # them. Prove what can be proven; report the rest - they stay defined either way.
    unvalidated = await target_db.fetch(
        "SELECT conrelid::regclass::text AS tbl, conname FROM pg_constraint "
        "WHERE contype = 'f' AND NOT convalidated"
    )
    out.constraints_validated = 0
    out.constraints_still_invalid = []
    for c in unvalidated:
        try:
            await target_db.execute(
                f'ALTER TABLE {c["tbl"]} VALIDATE CONSTRAINT "{c["conname"]}"'
            )
            out.constraints_validated += 1
        except Exception as e:  # noqa: BLE001 - reported per constraint
            out.constraints_still_invalid.append(f'{c["tbl"]}.{c["conname"]}: {e}')
    if unvalidated:
        step_done(step(
            f"Validated {out.constraints_validated} of {len(unvalidated)} constraint(s) "
            f"re-added during loading"
            + (f"; {len(out.constraints_still_invalid)} still point at records never "
               "migrated" if out.constraints_still_invalid else "")
        ), "error" if out.constraints_still_invalid else "complete")

    if workflow_service is not None:
        for table, ok, error in outcomes:
            try:
                await workflow_service.record_table_migration(project.id, table, ok, error)
            except Exception:  # noqa: BLE001 - bookkeeping must never sink the run
                pass

    # Crons stay off until "Activate crons" (services/crons.py): a stage may just have
    # inserted the source's jobs, active.
    from src.services.crons import hold_crons
    try:
        held = await hold_crons(target_db, source_db)
        if held["switched_off"]:
            step_done(step(f"Crons: {held['switched_off']} switched off - Activate crons "
                           "when the migration is done"))
    except Exception as e:  # noqa: BLE001 - reported, the run itself stands
        step_done(step(f"Crons: could not switch them off: {e}"), "error")

    if rehearsal:
        say("Dry run complete - everything was rolled back, nothing was kept", 100)
    else:
        say(f"Stage {stage} complete" if stage else "Migration complete", 100)
    return out
