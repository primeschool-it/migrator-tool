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


#: skipped_reason of a migrated table with no column mapped - cycle_report shows it as
#: something to check (rows may be left behind), unlike system / wizard skips.
NO_COLUMNS = ("no column mapped to a source column - nothing copied (map its columns and "
              "run again, or set its type to excluded)")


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
    #: FK values waiting for a parent loaded later (see MigrationService.migrate_table)
    pending_fks: List[Dict[str, Any]] = field(default_factory=list)
    on_match: str = "overwrite"
    matched_lines: str = "add"
    #: phase -> seconds (see migration_service.PhaseClock)
    timings: Dict[str, float] = field(default_factory=dict)

    def slow_note(self, threshold: float = 5.0) -> str:
        """' - 78s: matching 40s, writing 30s' for a table that took a while, else ''."""
        if self.elapsed < threshold:
            return ""
        parts = sorted(self.timings.items(), key=lambda kv: -kv[1])
        shown = ", ".join(f"{k} {v:.0f}s" for k, v in parts if v >= 1)[:200]
        return f" - {self.elapsed:.0f}s" + (f": {shown}" if shown else "")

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
            "timings": self.timings,
            "errors": self.errors[:10],
            "warnings": self.warnings[:10],
            "error_details": self.error_details[:10],
            "on_match": self.on_match,
            "matched_lines": self.matched_lines,
        }


def on_match_for(mapping: TableMapping) -> str:
    """What a source row that matched an existing target row does to it.

    The operator's choice on the table wins. Otherwise the matching-rule library can
    say "leave it alone" (`on_existing="skip"`) for tables whose target values belong
    to the new version (ir_config_parameter); otherwise the table type's default.
    """
    from src.services.migration_service import ON_MATCH

    if mapping.on_match in ON_MATCH:
        return mapping.on_match
    return default_on_match_for(mapping)


def default_on_match_for(mapping: TableMapping) -> str:
    """What `on_match_for` gives when the operator chose nothing (shown on Tables)."""
    from defaults_library.matching_rules import library
    from src.services.table_types import default_on_match, effective_type

    rule = library.find_rule(mapping.target_table)
    if rule and rule.on_existing == "skip":
        return "keep_target"
    return default_on_match(
        effective_type(mapping.target_table, mapping.table_type, mapping.skip),
        mapping.target_table,
    )


def matched_lines_for(mapping: TableMapping) -> str:
    """add / keep_template / replace: the operator's choice, else the default."""
    from src.services.table_types import MATCHED_LINES, default_matched_lines

    if mapping.matched_lines in MATCHED_LINES:
        return mapping.matched_lines
    return default_matched_lines(mapping.target_table)


async def resolve_ref_defaults(target_db, defaults: Dict[str, str]) -> Dict[str, str]:
    """`ref:module.name` defaults -> that record's id in *this* target (ir_model_data).

    Unresolved ones stay as written: migrate_table's default check reports them
    ("names a record this target does not have") and leaves them out.
    """
    from src.services.pg_coerce import REF_PREFIX

    from datetime import date, datetime

    out = dict(defaults)
    for c, v in defaults.items():  # =today / =now (source_defaults.known_callable)
        if v == "=today":
            out[c] = date.today().isoformat()
        elif v == "=now":
            out[c] = datetime.utcnow().replace(microsecond=0).isoformat(sep=" ")
    refs = {c: v[len(REF_PREFIX):] for c, v in defaults.items()
            if isinstance(v, str) and v.startswith(REF_PREFIX) and "." in v}
    if not refs:
        return out
    for col, xmlid in refs.items():
        module, name = xmlid.split(".", 1)
        try:
            res_id = await target_db.fetchval(
                "SELECT res_id FROM ir_model_data WHERE module = $1 AND name = $2",
                module, name)
        except Exception:  # noqa: BLE001 - not an Odoo catalog: stays unresolved
            res_id = None
        if res_id is not None:
            out[col] = str(res_id)
    return out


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

    # Stored related fields the target declares (journal_id = move_id.journal_id).
    # They fill a column only when the operator supplied neither a source nor a
    # default - an explicit choice always wins. See src/services/related_fields.py.
    from src.services.related_fields import related_definitions

    related_defs = await related_definitions(target_db, mapping.target_table)
    related = {
        col: path for col, path in related_defs.items()
        if col not in column_sources and col not in defaults
    }

    # Library defaults only fill columns nothing else supplies - and only columns this
    # target has: they are general knowledge (sale_stock's picking_policy), so a target
    # without that module simply does not need them. Not a "column left out" warning.
    library = defaults_library.get_table_defaults(mapping.target_table)
    if library:
        try:
            have = {c["column_name"] for c in await target_db.get_columns(mapping.target_table)}
        except Exception:  # noqa: BLE001 - unreadable catalog: let migrate_table decide
            have = set(library)
        for field_name, value in library.items():
            if (field_name in have and field_name not in column_sources
                    and field_name not in defaults and field_name not in related):
                defaults[field_name] = value

    defaults = await resolve_ref_defaults(target_db, defaults)

    return {
        "column_sources": column_sources,
        "defaults": defaults,
        "related": related,
        "related_defs": related_defs,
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
    deferred_parents: Optional[set] = None,
    fk_cache: Optional[dict] = None,
    on_progress=None,
) -> TableResult:
    """Migrate a single mapped table. Never raises - failures land in the result.

    A full run must not stop because one table failed, and the caller needs the
    reason for every table, so errors are returned rather than thrown.
    """
    from src.services.error_report import explain
    from src.services.migration_service import DEFAULT_BATCH_SIZE, MigrationService

    res = TableResult(table=mapping.target_table, source_table=mapping.source_table)
    started = time.time()

    from src.services.table_types import NEVER_MIGRATED, TYPE_LABELS, effective_type

    kind = effective_type(mapping.target_table, mapping.table_type, mapping.skip)
    if kind in NEVER_MIGRATED:
        res.skipped_reason = TYPE_LABELS.get(kind, kind)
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
        if not built["column_sources"] and not built["defaults"] and not built.get("related"):
            # Nothing to copy: not migrated, not a failure (a failure rolls a Full run
            # back) - but never silent: the log lists it under "check".
            res.skipped_reason = NO_COLUMNS
            res.elapsed = time.time() - started
            return res

        # No criteria chosen: recognise the template's rows by the target's own unique
        # key instead of inserting duplicates it will reject. Operator criteria win.
        # See src/services/natural_keys.py for which keys are safe to use.
        matching_columns = list(mapping.matching_columns or [])
        natural_note = None
        null_equal = set()
        null_only = set()
        # Version knowledge may say how this table's rows are recognised (v20
        # account_account: code per company in code_store). Operator criteria win.
        if not matching_columns:
            from src.transformations.registry import get_registry

            t = get_registry().get_transformation(
                project.source_version, project.target_version, mapping.target_table
            )
            if t and t.default_matching_columns:
                matching_columns = list(t.default_matching_columns)
                natural_note = (
                    f"matched existing rows on {', '.join(matching_columns)} "
                    f"(from the {project.source_version}->{project.target_version} knowledge "
                    f"for {mapping.target_table}; no criteria were set)"
                )
        if not matching_columns:
            from src.services.natural_keys import choose_natural_key, fk_columns, unique_keys

            from src.services.migration_service import _fk_columns

            filled = set(built["column_sources"]) | set(built.get("related") or {})
            # FK columns migrate_table translates before matching: single-column FKs
            # whose parent is already in the target (not later in this run, not self).
            waiting = set(deferred_parents or ()) | {mapping.target_table}
            translated = {
                c for c, (parent, _req) in
                (await _fk_columns(target_db, mapping.target_table)).items()
                if parent not in waiting
            }
            chosen, suggestions = choose_natural_key(
                await unique_keys(target_db, mapping.target_table),
                filled,
                await fk_columns(target_db, mapping.target_table),
                translated,
            )
            if chosen:
                matching_columns = chosen[1]
                from src.services.natural_keys import null_equal_columns
                null_equal = await null_equal_columns(target_db, mapping.target_table,
                                                      chosen[0])
                natural_note = (
                    f"matched existing rows on {', '.join(chosen[1])} - the target's "
                    f"unique key {chosen[0]} (no criteria were set)"
                )
            elif suggestions:
                # A key with record ids the load cannot translate: used only for rows
                # whose such ids are EMPTY (the same in both databases) - ir_filters'
                # module filters (action_id, user_id empty) are recognised, a user's own
                # filter with an action is never compared across numberings.
                from src.services.natural_keys import null_equal_columns
                name, cols = suggestions[0]
                matching_columns = cols
                null_equal = await null_equal_columns(target_db, mapping.target_table, name)
                null_only = set(cols) & (
                    await fk_columns(target_db, mapping.target_table) - translated)
                natural_note = (
                    f"matched existing rows on {', '.join(cols)} - the target's unique key "
                    f"{name}, only where {', '.join(sorted(null_only))} is empty (record ids "
                    "not translated here; no criteria were set)"
                )

        stats = await MigrationService().migrate_table(
            source_db=source_db,
            target_db=target_db,
            source_table=mapping.source_table,
            target_table=mapping.target_table,
            column_sources=built["column_sources"],
            defaults=built["defaults"],
            related=built.get("related"),
            related_defs=built.get("related_defs"),
            id_mapping=mapping.id_mapping or {},
            matching_columns=matching_columns,
            # overwrite / fill_empty / keep_target - see on_match_for.
            on_match=on_match_for(mapping),
            # add / keep_template / replace - see matched_lines_for.
            matched_lines=matched_lines_for(mapping),
            deferred_parents=deferred_parents,
            fk_cache=fk_cache,
            dry_run=dry_run,
            source_version=project.source_version,
            target_version=project.target_version,
            batch_size=project.batch_size or DEFAULT_BATCH_SIZE,
            on_progress=on_progress,
            null_equal_columns=null_equal,
            null_only_columns=null_only,
        )
        res.timings = dict(stats.timings)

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
        res.warnings += [
            f"{col} filled from {path} (a related field in the target)"
            for col, path in sorted(stats.related_filled.items())
        ]
        res.warnings += [
            f"{col} is a related field in the target but cannot be followed in the "
            f"source: {why} - left empty"
            for col, why in sorted(stats.related_unresolved.items())
        ]
        if natural_note:
            res.warnings.append(natural_note)
        if stats.matched_by_xmlid:
            res.warnings.append(
                f"{stats.matched_by_xmlid} row(s) recognised by their xmlid (module.name) "
                "as records the template already has"
            )
        res.warnings += list(stats.transform_notes)
        res.pending_fks = list(stats.pending_fks)
        res.on_match = stats.on_match
        res.matched_lines = stats.matched_lines
        if stats.ids_kept or stats.ids_new:
            res.warnings.append(
                f"source ids kept on {stats.ids_kept} new row(s)"
                + (f"; {stats.ids_new} got a new id (theirs is used in the target)"
                   if stats.ids_new else ""))
        for col, why in sorted(stats.bad_defaults.items()):
            res.warnings.append(
                f"default for {col} not used: {why} - fix it on the table's column page "
                "(the column is left to the target's own default)"
            )
        for col, (parents, n) in sorted(stats.lines_kept_template.items()):
            res.warnings.append(
                f"{n} source line(s) not written: their {col} matched a template record "
                f"that has its own lines ({parents} record(s)) - the template's lines kept"
            )
        for col, (parents, n) in sorted(stats.lines_replaced.items()):
            res.warnings.append(
                f"{n} template line(s) of {parents} matched {col} record(s) replaced by "
                "the source's lines"
            )
        for col, (parents, n) in sorted(stats.lines_added_to_template.items()):
            res.warnings.append(
                f"{n} source line(s) added to {parents} {col} record(s) that already had "
                "template lines - check for doubles; set 'lines of matched parent' to "
                "keep the template's or replace them"
            )
        if stats.fk_translated:
            res.warnings.append(
                "links translated to the target's ids: "
                + ", ".join(f"{c} ({n})" for c, n in sorted(stats.fk_translated.items()))
            )
        for col, n in sorted(stats.fk_missing.items()):
            res.warnings.append(
                f"{n} value(s) of {col} point at a record that is not in the target - "
                "left empty (on matched rows: the target's value kept). Migrate that "
                "table first, or it was deleted in the source"
            )
        for col, n in sorted(stats.fk_rows_dropped.items()):
            res.warnings.append(
                f"{n} new row(s) NOT written: {col} is required and its record is not "
                "in the target"
            )
        if stats.fk_deferred:
            res.warnings.append(
                "filled once their table is loaded: "
                + ", ".join(f"{c} ({n})" for c, n in sorted(stats.fk_deferred.items()))
            )
        if stats.on_match != "overwrite" and stats.to_update:
            res.warnings.append(
                f"{stats.to_update} matched row(s): "
                + ("only empty columns were filled" if stats.on_match == "fill_empty"
                   else "the target's values were kept (only linked)")
            )
        if stats.constraints_not_valid:
            res.warnings.append(
                "kept as NOT VALID: " + ", ".join(stats.constraints_not_valid)
                + " - rows the target already had do not satisfy them; validated again "
                "at the end of the run"
            )
        for lost in stats.constraints_lost:
            res.warnings.append(f"FOREIGN KEY COULD NOT BE RE-ADDED: {lost}")
        if stats.link_translated:
            res.warnings.append(
                "link table: ids translated to the target's for "
                + ", ".join(f"{c} ({t})" for c, t in sorted(stats.link_translated.items()))
            )
        for col, n in sorted(stats.link_untranslatable.items()):
            parent = stats.link_translated.get(col, "?")
            res.warnings.append(
                f"{n} link row(s) left out: their {col} has no counterpart in the target's "
                f"{parent} - migrate {parent} first, or the record no longer exists"
            )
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
