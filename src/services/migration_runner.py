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

        res = await migrate_mapped_table(
            db, project, mapping, source_db, target_db, dry_run=dry_run
        )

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

        if workflow_service is not None and not dry_run:
            try:
                await workflow_service.record_table_migration(
                    project.id, table, res.ok, "; ".join(res.errors[:3]) or None
                )
            except Exception:
                pass  # bookkeeping must never sink the run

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

    say("Migration complete", 100)
    return out
