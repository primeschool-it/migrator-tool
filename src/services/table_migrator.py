"""Migrate one mapped table, end to end.

This logic used to live inside the single-table endpoint, so a full run had no
way to reuse it - which is why "Start Migration" only flipped a status flag.
It lives here so both callers share one definition of what migrating a table
means: build the column map, apply defaults, run the engine, log the result.
"""

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from src.models.mapping import ColumnMapping, MigrationLog, TableMapping


@dataclass
class TableResult:
    """What happened to one table."""

    table: str
    source_table: Optional[str] = None
    ok: bool = False
    skipped_reason: Optional[str] = None
    source_count: int = 0
    inserted: int = 0
    updated: int = 0
    duplicates_detected: int = 0
    mapped_columns: int = 0
    auto_mapped: bool = False
    elapsed: float = 0.0
    errors: List[str] = field(default_factory=list)
    #: Things the operator should know that did not stop the table migrating.
    warnings: List[str] = field(default_factory=list)
    #: One `error_report.explain()` dict per error - what it means and what to do.
    error_details: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "table": self.table,
            "source_table": self.source_table,
            "ok": self.ok,
            "skipped_reason": self.skipped_reason,
            "source_count": self.source_count,
            "inserted": self.inserted,
            "updated": self.updated,
            "duplicates_detected": self.duplicates_detected,
            "mapped_columns": self.mapped_columns,
            "auto_mapped": self.auto_mapped,
            "elapsed": round(self.elapsed, 2),
            "errors": self.errors[:10],
            "warnings": self.warnings[:10],
            "error_details": self.error_details[:10],
        }


def _update_existing(target_table: str) -> bool:
    """Should a matched row in the target be overwritten by the source's version?

    Defaults to yes. The matching-rule library can say otherwise per table
    (`on_existing="skip"`), which is how "this row already exists, leave it alone"
    is expressed for tables whose target values belong to the new version.
    """
    from defaults_library.matching_rules import library

    rule = library.find_rule(target_table)
    return not (rule and rule.on_existing == "skip")


async def build_column_mapping(
    db, mapping: TableMapping, source_db, target_db
) -> Dict[str, Any]:
    """Work out target_col -> source_col and the defaults for one table.

    Falls back to matching column names when the operator has not mapped
    anything yet. Returns {"column_sources", "defaults", "auto_mapped"} or {"error"}.

    Keyed by target, not by source: a target column is filled from exactly one place,
    while one source column may fill several - `partner_id` feeding both `partner_id`
    and a renamed `customer_id` is an ordinary thing to want. Keyed by source, that
    second pair replaced the first and a target column stopped being filled with
    nothing to say so.
    """
    from defaults_library.field_defaults import defaults_library

    result = await db.execute(
        select(ColumnMapping).where(ColumnMapping.table_mapping_id == mapping.id)
    )
    col_mappings = result.scalars().all()

    column_sources: Dict[str, str] = {}
    defaults: Dict[str, str] = {}
    auto_mapped = not col_mappings

    if col_mappings:
        for cm in col_mappings:
            # Skip means "do not copy the source into this column". It does not mean
            # "leave the column out of the insert": a column is marked skipped as soon
            # as no source column shares its name, and that is exactly the case where a
            # NOT NULL column needs a constant. Dropping the default with the column
            # made the only way to fill such a column silently do nothing - the operator
            # typed a value, saw it saved, and the table still failed on not-null.
            if cm.default_value:
                defaults[cm.target_column] = cm.default_value
            if cm.skip:
                continue
            if cm.source_column:
                column_sources[cm.target_column] = cm.source_column
    else:
        source_cols = {c["column_name"] for c in await source_db.get_columns(mapping.source_table)}
        target_cols = {c["column_name"] for c in await target_db.get_columns(mapping.target_table)}
        for col in sorted(target_cols):
            # x_legacy_id is the engine's own bookkeeping, never mapped.
            if col in source_cols and col != "x_legacy_id":
                column_sources[col] = col
        if not column_sources:
            return {"error": "No matching columns found between source and target tables"}

    # Library defaults only fill columns nothing else supplies.
    for field_name, value in defaults_library.get_table_defaults(mapping.target_table).items():
        if field_name not in column_sources and field_name not in defaults:
            defaults[field_name] = value

    return {
        "column_sources": column_sources,
        "defaults": defaults,
        "auto_mapped": auto_mapped,
    }


async def migrate_mapped_table(
    db,
    project,
    mapping: TableMapping,
    source_db,
    target_db,
    dry_run: bool = False,
    write_log: bool = True,
) -> TableResult:
    """Migrate a single mapped table. Never raises - failures land in the result.

    A full run must not stop because one table failed, and the caller needs the
    reason for every table, so errors are returned rather than thrown.
    """
    from src.services.error_report import explain
    from src.services.migration_service import DEFAULT_BATCH_SIZE, MigrationService

    res = TableResult(table=mapping.target_table, source_table=mapping.source_table)
    started = time.time()

    if mapping.skip:
        res.skipped_reason = "marked as skipped"
        return res
    if not mapping.source_table:
        res.skipped_reason = "no source table mapped"
        return res

    try:
        built = await build_column_mapping(db, mapping, source_db, target_db)
        if "error" in built:
            res.errors.append(built["error"])
            res.elapsed = time.time() - started
            return res

        res.mapped_columns = len(built["column_sources"])
        res.auto_mapped = built["auto_mapped"]

        stats = await MigrationService().migrate_table(
            source_db=source_db,
            target_db=target_db,
            source_table=mapping.source_table,
            target_table=mapping.target_table,
            column_sources=built["column_sources"],
            defaults=built["defaults"],
            id_mapping=mapping.id_mapping or {},
            matching_columns=mapping.matching_columns or [],
            # Some tables must not have the template's row overwritten by the source's:
            # ir_config_parameter's value and ir_model_data's external ids belong to the
            # new version. The library rule carries that decision per table.
            update_existing=_update_existing(mapping.target_table),
            dry_run=dry_run,
            source_version=project.source_version,
            target_version=project.target_version,
            batch_size=project.batch_size or DEFAULT_BATCH_SIZE,
        )

        res.source_count = stats.source_count
        res.inserted = stats.inserted
        res.updated = stats.updated
        res.duplicates_detected = stats.duplicates_detected
        res.errors = list(stats.errors)
        res.warnings = [
            f"{c} is not a column of the target's {mapping.target_table} - left out"
            for c in stats.columns_not_in_target
        ]
        res.warnings += [
            f"{n} row(s) adjusted to satisfy {name}, a rule the source's version "
            "did not have"
            for name, n in sorted(stats.constraint_repairs.items())
        ]
        if stats.stale_id_mappings:
            res.warnings.append(
                f"{stats.stale_id_mappings} saved match(es) pointed at target rows that "
                "no longer exist and were ignored"
            )
        res.ok = not stats.errors

    except Exception as e:  # noqa: BLE001 - one bad table must not kill the run
        # Explain from the exception, not its string: asyncpg carries the column,
        # constraint and table as attributes, which regexes can only guess at.
        res.errors.append(str(e))
        res.error_details.append(explain(e, mapping.target_table))

    # Errors collected by the engine arrive as strings; explain those too.
    if res.errors and not res.error_details:
        res.error_details = [explain(msg, mapping.target_table) for msg in res.errors[:10]]

    res.elapsed = time.time() - started

    if write_log and not dry_run:
        db.add(
            MigrationLog(
                project_id=project.id,
                table_name=mapping.target_table,
                started_at=datetime.fromtimestamp(started),
                completed_at=datetime.now(),
                source_rows=res.source_count,
                migrated_rows=res.inserted + res.updated,
                status="complete" if res.ok else "error",
                error_message="; ".join(res.errors[:5]) if res.errors else None,
            )
        )
        await db.commit()

    return res
