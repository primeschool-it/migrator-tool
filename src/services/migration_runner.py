"""Run a whole migration: load every mapped table, then repair the foreign keys.

Two phases, and the split is forced by the schema rather than chosen:

  1. LOAD  - insert/update rows for each table. Rows get fresh target ids and
             record where they came from in x_legacy_id. FK columns copied from
             the source still hold *source* ids at this point.
  2. REMAP - rewrite every FK column from its parent's {x_legacy_id -> id} map.

Ordering alone cannot do this. Odoo's core schema is one large cycle - on a real
v16 database, res_company, res_partner, res_users, account_move, product_template
and ~40 others form a single strongly-connected component, so "parents before
children" does not exist for most of the schema. Rows therefore have to go in
with their FKs temporarily wrong and be repaired afterwards, which is exactly
what x_legacy_id is for. Phase 1 still follows the computed order so the tables
outside the cycle land in a sensible sequence.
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
            "loaded": self.loaded,
            "skipped": self.skipped,
            "failed": self.failed,
            "remapped": self.remapped,
        }


async def run_migration(
    db,
    project,
    source_db,
    target_db,
    dry_run: bool = False,
    progress=None,
    workflow_service=None,
) -> RunResult:
    """Load every mapped table, then remap foreign keys across the whole target."""
    from src.services.fk_graph import fetch_foreign_keys, migration_order
    from src.services.fk_remapper import FKRemapper
    from src.services.table_migrator import migrate_mapped_table

    out = RunResult()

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
    msg = step("Reading mappings and foreign keys")
    say(msg, 2)

    result = await db.execute(
        select(TableMapping).where(
            TableMapping.project_id == project.id,
            TableMapping.skip == False,  # noqa: E712
            TableMapping.source_table != None,  # noqa: E711
            TableMapping.source_table != "",
        )
    )
    mappings = {m.target_table: m for m in result.scalars().all()}
    if not mappings:
        raise Exception(
            "No tables are mapped to a source table. Map tables before migrating."
        )

    fks = await fetch_foreign_keys(target_db)
    order, cycles = migration_order(fks, tables=set(mappings))
    step_done(msg)

    if cycles:
        biggest = max(len(c) for c in cycles)
        step_done(
            step(
                f"{len(cycles)} circular FK group(s), largest {biggest} tables - "
                f"FKs are repaired in phase 2, not by ordering"
            )
        )

    # Per-table outcomes for the project's bookkeeping. Recorded only once the run
    # has finished: inside a transaction, a table "migrated" at minute 3 of a run that
    # dies at minute 10 was never kept, and the record must not say otherwise.
    outcomes = []

    # --- phase 1: load --------------------------------------------------------
    total = len(order)
    for i, table in enumerate(order, start=1):
        mapping = mappings.get(table)
        if mapping is None:
            continue

        percent = 5 + int((i / total) * 60)  # phase 1 owns 5..65

        # "Loading X" goes to the status label, which is transient by nature. The
        # log line is written *after* the table finishes and states the outcome:
        # a red line reading "Loading fetchmail_server" tells the operator that
        # something went wrong but not what, and the reason used to be visible
        # only for the instant the status label held it.
        say(f"[{i}/{total}] Loading {table}", percent)

        # Inside the run's transaction (see workflow.run step), each table gets a
        # savepoint: a table that fails is undone on its own - no half-written table
        # stays behind - and the run carries on, as before.
        sp = None
        if not dry_run and hasattr(target_db, "savepoint"):
            sp = target_db.savepoint()
            await sp.start()
        res = await migrate_mapped_table(
            db, project, mapping, source_db, target_db, dry_run=dry_run
        )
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
            step_done(
                step(
                    f"[{i}/{total}] {table}: +{res.inserted} inserted, "
                    f"~{res.updated} updated"
                )
            )
        else:
            out.failed.append(res.to_dict())
            reason = res.errors[0] if res.errors else "no reason reported"
            step_done(step(f"[{i}/{total}] {table} FAILED: {reason}"), "error")

        outcomes.append((table, res.ok, "; ".join(res.errors[:3]) or None))

    if dry_run:
        say("Dry run complete - nothing was written", 100)
        return out

    # --- phase 2: repair the foreign keys ------------------------------------
    # Every loaded table's children may point at source ids. Remap each loaded
    # parent's children, whether or not the parent was inside a cycle.
    loaded_tables = [r["table"] for r in out.loaded]
    remapper = FKRemapper(target_db)

    total = len(loaded_tables) or 1
    for i, parent in enumerate(loaded_tables, start=1):
        percent = 65 + int((i / total) * 33)  # phase 2 owns 65..98
        msg = step(f"[{i}/{total}] Repairing FKs pointing at {parent}")
        say(msg, percent)

        # Reuse the already-fetched graph rather than re-reading the catalog per table.
        stats = await remapper.discover_and_remap_fks(parent, fks=fks)
        for target, s in stats.items():
            updated = s.get("updated", 0)
            unmapped = s.get("unmapped", 0)
            out.fks_rewritten += updated
            out.unmapped_fk_rows += unmapped
            if updated or unmapped or s.get("errors"):
                out.remapped.append({"fk": target, **s})
        step_done(msg)

    # --- phase 2b: links into tables the template owns -------------------------------
    # A migrated row pointing at a table that was *not* migrated (views, groups,
    # countries, units...) still holds the source's id: the pass above only follows
    # loaded parents. Those records exist in the template under the same xmlid, so
    # translate through it. Values with no xmlid counterpart are left and counted -
    # the validation below reports them; nothing is guessed.
    from src.services.migration_service import _id_translation

    loaded_set = set(loaded_tables)
    # Only tables that carry x_legacy_id: link tables were translated on insert.
    stamped = {
        r["table_name"] for r in await target_db.fetch(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'x_legacy_id'"
        )
    }
    owned = sorted({
        (fk.child_table, fk.fk_column, fk.parent_table) for fk in fks
        if fk.child_table in loaded_set and fk.child_table in stamped
        and fk.parent_table not in loaded_set
        and fk.child_table != fk.parent_table
    })
    xmlid_maps = {}
    for child, col, parent in owned:
        if parent not in xmlid_maps:
            xmlid_maps[parent] = await _id_translation(source_db, target_db, parent)
        table_map = {k: v for k, v in xmlid_maps[parent].items() if k != v}
        if not table_map:
            continue
        try:
            rows = await target_db.fetch(
                f"""
                UPDATE "{child}" AS c SET "{col}" = m.new_id
                FROM (SELECT unnest($1::bigint[]) AS old_id,
                             unnest($2::bigint[]) AS new_id) AS m
                WHERE c."{col}" = m.old_id AND c.x_legacy_id IS NOT NULL
                RETURNING 1
                """,
                list(table_map.keys()), list(table_map.values()),
            )
        except Exception as e:  # noqa: BLE001 - reported, the run goes on
            out.remapped.append({"fk": f"{child}.{col}", "errors": [str(e)]})
            continue
        if rows:
            out.fks_rewritten += len(rows)
            out.remapped.append({"fk": f"{child}.{col}", "updated": len(rows),
                                 "via": f"xmlid of {parent}"})

    # --- phase 3: validate the constraints that waited for the repair -------------
    # Constraints re-added NOT VALID while their rows still held source ids. Now the
    # ids are repaired, prove them; whatever still fails points at a record that was
    # never migrated, and is reported - the constraint stays defined either way.
    pending = await target_db.fetch(
        "SELECT conrelid::regclass::text AS tbl, conname FROM pg_constraint "
        "WHERE contype = 'f' AND NOT convalidated"
    )
    out.constraints_validated = 0
    out.constraints_still_invalid = []
    for c in pending:
        try:
            await target_db.execute(
                f'ALTER TABLE {c["tbl"]} VALIDATE CONSTRAINT "{c["conname"]}"'
            )
            out.constraints_validated += 1
        except Exception as e:  # noqa: BLE001 - reported per constraint
            out.constraints_still_invalid.append(f'{c["tbl"]}.{c["conname"]}: {e}')
    if pending:
        step_done(step(
            f"Validated {out.constraints_validated} of {len(pending)} constraint(s) "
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

    say("Migration complete", 100)
    return out
