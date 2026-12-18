"""Migration service with clean dataframe-based workflow."""

from typing import List, Dict, Any, Tuple, Optional
import itertools
import time

import asyncpg
import json
from dataclasses import dataclass, field


@dataclass
class MigrationStats:
    source_count: int = 0
    target_before_count: int = 0
    target_after_count: int = 0
    to_insert: int = 0
    to_update: int = 0
    inserted: int = 0
    updated: int = 0
    skipped: int = 0
    duplicates_detected: int = 0  # Records that matched existing by criteria
    matched_by_criteria: int = 0  # Records matched by matching_columns
    match_lookup_size: int = 0    # Size of target match lookup
    stale_id_mappings: int = 0    # Saved matches whose target row no longer exists
    #: Mapped or defaulted columns the target table does not have - left out, not fatal.
    columns_not_in_target: List[str] = field(default_factory=list)
    #: constraint name -> rows adjusted to satisfy a rule the source's version lacked.
    constraint_repairs: Dict[str, int] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    transformations_applied: List[str] = field(default_factory=list)
    #: target column -> related path it was read through (see related_fields.py)
    related_filled: Dict[str, str] = field(default_factory=dict)
    #: target column -> why its related path could not be followed in the source
    related_unresolved: Dict[str, str] = field(default_factory=dict)
    #: source rows recognised by their xmlid (module.name) in the target
    matched_by_xmlid: int = 0
    #: notes from the transformation's after_migrate hook
    transform_notes: List[str] = field(default_factory=list)
    #: FK constraints re-added NOT VALID (their rows await the id-repair pass)
    constraints_not_valid: List[str] = field(default_factory=list)
    #: FK constraints that could not be re-added at all - reported, never silent
    constraints_lost: List[str] = field(default_factory=list)
    #: link tables: column -> parent table whose ids were translated source->target
    link_translated: Dict[str, str] = field(default_factory=dict)
    #: link tables: rows left out because an id had no target counterpart, per column
    link_untranslatable: Dict[str, int] = field(default_factory=dict)
    #: FK column -> values translated source id -> target id while loading
    fk_translated: Dict[str, int] = field(default_factory=dict)
    #: FK column -> values whose parent row is not in the target: written empty on
    #: insert, left as the target had it on update - never a source id
    fk_missing: Dict[str, int] = field(default_factory=dict)
    #: FK column -> new rows not written: the column is required and its parent is missing
    fk_rows_dropped: Dict[str, int] = field(default_factory=dict)
    #: FK column -> parent loaded later in this run (or this table itself): written
    #: empty now, filled by resolve_pending once the parent is in
    fk_deferred: Dict[str, int] = field(default_factory=dict)
    #: [{"col", "parent", "legacy_id", "value"}] still to resolve after this table
    pending_fks: List[Dict[str, Any]] = field(default_factory=list)
    #: new rows that kept their source id (it was free in the target) / got a new one
    ids_kept: int = 0
    ids_new: int = 0
    #: column -> why its configured default was not used (wrong type for the column)
    bad_defaults: Dict[str, str] = field(default_factory=dict)
    #: on_match policy applied to rows that matched an existing target row
    on_match: str = "overwrite"
    #: lines owned by a parent that matched a template row with its own lines
    #: (add / keep_template / replace), and per owner column (parents, lines):
    matched_lines: str = "add"
    lines_kept_template: Dict[str, Tuple[int, int]] = field(default_factory=dict)
    lines_replaced: Dict[str, Tuple[int, int]] = field(default_factory=dict)
    lines_added_to_template: Dict[str, Tuple[int, int]] = field(default_factory=dict)
    #: phase -> seconds spent (reading the source, matching, writing...), for slow tables
    timings: Dict[str, float] = field(default_factory=dict)


class PhaseClock:
    """What a table is doing right now, for the page, and how long each part took.

    `on_progress(text)` gets a short line ("writing 40,000 / 226,480 new rows") so a
    large table does not look stuck; `stats.timings` keeps the seconds per phase.
    """

    def __init__(self, stats: "MigrationStats", on_progress=None):
        self.stats, self.on_progress = stats, on_progress
        self.name, self.started = None, time.monotonic()

    def phase(self, name: str, text: Optional[str] = None):
        self._close()
        self.name, self.started = name, time.monotonic()
        self.say(text or name)

    def say(self, text: str):
        if self.on_progress:
            try:
                self.on_progress(text)
            except Exception:  # noqa: BLE001 - progress must never stop a migration
                pass

    def _close(self):
        if self.name:
            t = self.stats.timings
            t[self.name] = round(t.get(self.name, 0.0) + time.monotonic() - self.started, 2)

    def done(self):
        self._close()
        self.name = None


def _n(x: int) -> str:
    return f"{x:,}"


#: Rows per `executemany` when no project setting says otherwise. Ten thousand is a
#: compromise: large enough that round trips stop dominating, small enough that one
#: batch of a wide table is not a memory problem and the event loop is handed back
#: often enough for the UI to answer during a long load. Override per project.
DEFAULT_BATCH_SIZE = 10_000


NULL_KEY = "\x00null"


def _match_keys(values, null_equal=(), null_only=()) -> List[tuple]:
    """Comparable keys for one row's matching values; empty if any value is missing -
    except at positions in `null_equal` (the key wraps that column in COALESCE, so two
    empty values ARE the same key there: ir_filters' user_id / action_id).
    At positions in `null_only` (a record id the load cannot translate) only an EMPTY
    value can match - an empty id is the same in both databases, a filled one is not.

    Scalars compare as text, as before. A JSON *object* - a company-dependent column
    such as v18+ account_account.code_store = {"1": "101000", "2": "1010"} - is compared
    key by key: it yields one variant per entry, so a source {"1": "101000"} matches a
    target account whose JSON contains that entry even when it also holds codes for
    other companies. Several JSON columns yield every combination.
    """
    parts = []
    for i, v in enumerate(values):
        if i in null_only and v is not None:
            return []
        if v is None:
            if i in null_equal or i in null_only:
                parts.append([NULL_KEY])
                continue
            return []
        obj = v
        if isinstance(v, str) and v[:1] == "{":
            try:
                obj = json.loads(v)
            except ValueError:
                obj = v
        if isinstance(obj, dict):
            entries = [f"{k}\x1f{val}" for k, val in obj.items() if val is not None]
            if not entries:
                return []
            parts.append(entries)
        else:
            parts.append([str(v)])
    return [tuple(p) for p in itertools.product(*parts)]


async def _xmlid_matches(
    source_db, target_db, source_table: str, target_table: str, versions=None,
) -> Dict[int, int]:
    """{source id: target id} for rows carrying the same xmlid (module.name) in both.

    Records a module ships - the main company, the admin user, currencies, units - have
    the same xmlid in every database, while their ids and even names differ ("YourCompany"
    vs "My Company"). That makes the xmlid the one identity safe to match on across
    databases. Export/import xmlids (__export__, __import__) are made per database and
    mean nothing elsewhere, so they are ignored.
    """
    try:
        src = await source_db.fetch(
            """
            SELECT d.res_id, d.module, d.name FROM ir_model_data d
            JOIN ir_model m ON m.model = d.model
            WHERE translate(m.model, '.', '_') = $1 AND d.res_id IS NOT NULL
              AND d.module NOT IN ('__export__', '__import__')
            """,
            source_table,
        )
        if not src:
            return {}
        tgt = await target_db.fetch(
            f"""
            SELECT d.res_id, d.module, d.name FROM ir_model_data d
            JOIN ir_model m ON m.model = d.model
            JOIN "{target_table}" t ON t.id = d.res_id
            WHERE translate(m.model, '.', '_') = $1
            """,
            target_table,
        )
        by_name = {(r["module"], r["name"]): r["res_id"] for r in tgt}
        out = {
            r["res_id"]: by_name[(r["module"], r["name"])]
            for r in src if (r["module"], r["name"]) in by_name
        }
        # Records the target version renamed (16 -> 20: l10n_*.X -> account.<company>_X),
        # from the version knowledge. Used only when the exact name is absent and
        # exactly one candidate exists in the target.
        renames = None
        if versions and all(versions):
            from src.transformations.registry import get_registry
            renames = get_registry().get_xmlid_renames(*versions)
        if renames:
            from src.transformations.lookups import company_map
            companies = await company_map(source_db, target_db)
            for r in src:
                if r["res_id"] in out:
                    continue
                hits = {by_name[c] for c in renames(r["module"], r["name"], companies)
                        if c in by_name}
                if len(hits) == 1:
                    out[r["res_id"]] = hits.pop()
        return out
    except (asyncpg.PostgresError, KeyError):
        # Not an Odoo catalog (no ir_model_data / ir_model): there are no xmlids to
        # match on, which is an answer, not a failure.
        return {}


async def _id_translation(source_db, target_db, parent_table: str, versions=None) -> Dict[int, int]:
    """{source id: target id} for `parent_table`: migrated rows (x_legacy_id), then the
    rows the template already had, recognised by xmlid (groups, tags, units...)."""
    mapping: Dict[int, int] = {}
    try:
        for r in await target_db.fetch(
            f'SELECT id, x_legacy_id FROM "{parent_table}" WHERE x_legacy_id IS NOT NULL'
        ):
            mapping[r["x_legacy_id"]] = r["id"]
    except asyncpg.UndefinedColumnError:
        pass  # parent never prepared/migrated: only xmlids can answer
    for src_id, tgt_id in (await _xmlid_matches(
        source_db, target_db, parent_table, parent_table, versions
    )).items():
        mapping.setdefault(src_id, tgt_id)
    # Reference records the target ships (currencies, countries, states, languages):
    # by their ISO code where the xmlid found nothing. See reference_keys.
    from src.services.reference_keys import code_matches
    for src_id, tgt_id in (await code_matches(source_db, target_db, parent_table)).items():
        mapping.setdefault(src_id, tgt_id)
    return mapping


async def _link_columns(target_db, table: str) -> Dict[str, str]:
    """{column: referenced table} for a link table's foreign keys, from the catalog."""
    rows = await target_db.fetch(
        """
        SELECT a.attname AS col, c.confrelid::regclass::text AS ref
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
        WHERE c.contype = 'f' AND c.conrelid = $1::regclass
          AND array_length(c.conkey, 1) = 1
        """,
        f'"{table}"',
    )
    return {r["col"]: r["ref"].strip('"') for r in rows}


def _by_columns(records: List[Dict]) -> Dict[tuple, List[Dict]]:
    """Group write records by their column set, keeping first-seen order."""
    groups: Dict[tuple, List[Dict]] = {}
    for r in records:
        groups.setdefault(tuple(r['values'].keys()), []).append(r)
    return groups


#: Policies for a source row that matched a row the target already has.
ON_MATCH = ("overwrite", "fill_empty", "keep_target")


async def _fk_columns(target_db, table: str) -> Dict[str, Tuple[str, bool]]:
    """{column: (referenced table, required)} for a table's single-column FKs."""
    try:
        rows = await target_db.fetch(
            """
            SELECT a.attname AS col, c.confrelid::regclass::text AS ref,
                   a.attnotnull AS is_required
            FROM pg_constraint c
            JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
            WHERE c.contype = 'f' AND c.conrelid = $1::regclass
              AND array_length(c.conkey, 1) = 1
            """,
            f'"{table}"',
        )
    except (asyncpg.PostgresError, KeyError, TypeError):
        return {}
    return {r["col"]: (r["ref"].strip('"'), bool(r["is_required"])) for r in rows or []}


async def _sync_id_sequence(db, table: str) -> None:
    """Move the id counter of `table` past its highest id (after explicit ids)."""
    rows = await db.fetch(
        "SELECT pg_get_serial_sequence($1, 'id') AS seq", f'"{table}"') or []
    seq = rows[0].get("seq") if rows and hasattr(rows[0], "get") else None
    if seq:
        await db.fetch(
            f'SELECT setval($1::regclass, GREATEST((SELECT max(id) FROM "{table}"), 1))', seq)


async def _owner_columns(target_db, table: str) -> Dict[str, str]:
    """{column: parent table} tying a row to the parent that owns it: required,
    single-column FK to another table, ON DELETE CASCADE (payment term line -> term)."""
    try:
        rows = await target_db.fetch(
            """
            SELECT a.attname AS col, c.confrelid::regclass::text AS ref
            FROM pg_constraint c
            JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
            WHERE c.contype = 'f' AND c.conrelid = $1::regclass
              AND array_length(c.conkey, 1) = 1 AND c.confdeltype = 'c'
              AND a.attnotnull AND c.confrelid <> c.conrelid
            """,
            f'"{table}"',
        )
    except (asyncpg.PostgresError, KeyError, TypeError):
        return {}
    return {r["col"]: r["ref"].strip('"') for r in rows or []}


async def resolve_pending(source_db, target_db, table: str, pending: List[Dict[str, Any]], versions=None):
    """Fill FK values written empty because their parent loaded later.

    Each pending entry names the migrated row by its x_legacy_id and carries the source
    id it should point at. Translated through the parent's map now that the parent is
    in; values still without a counterpart stay empty and are counted.
    Returns (resolved, {column: unresolved count}).
    """
    resolved, unresolved = 0, {}
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for p in pending:
        groups.setdefault((p["col"], p["parent"]), []).append(p)
    for (col, parent), items in groups.items():
        table_map = await _id_translation(source_db, target_db, parent, versions)
        legacy, new = [], []
        for p in items:
            tgt = table_map.get(p["value"])
            if tgt is None:
                unresolved[col] = unresolved.get(col, 0) + 1
            else:
                legacy.append(p["legacy_id"])
                new.append(tgt)
        if legacy:
            rows = await target_db.fetch(
                f"""
                UPDATE "{table}" AS c SET "{col}" = m.new_id
                FROM (SELECT unnest($1::bigint[]) AS legacy,
                             unnest($2::bigint[]) AS new_id) AS m
                WHERE c.x_legacy_id = m.legacy
                RETURNING 1
                """,
                legacy, new,
            )
            resolved += len(rows)
    return resolved, unresolved


class MigrationService:
    """Service for migrating data between databases."""
    
    async def migrate_table(
        self,
        source_db,
        target_db,
        source_table: str,
        target_table: str,
        column_sources: Dict[str, str],  # target_col -> source_col
        defaults: Dict[str, str] = None,  # target_col -> default_value
        related: Dict[str, str] = None,  # target_col -> related path to follow in the source
        related_defs: Dict[str, str] = None,  # every related definition of the target table
        id_mapping: Dict[str, int] = None,  # {str(target_id): source_id} - as persisted on TableMapping
        matching_columns: List[str] = None,  # Columns to match existing records (e.g., ['code', 'company_id'])
        update_existing: bool = True,
        dry_run: bool = False,
        source_version: str = None,
        target_version: str = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        on_match: Optional[str] = None,
        deferred_parents: Optional[set] = None,
        fk_cache: Optional[Dict[str, Dict[int, int]]] = None,
        matched_lines: Optional[str] = None,
        keep_source_ids: bool = True,
        on_progress=None,
        null_equal_columns: Optional[set] = None,
        null_only_columns: Optional[set] = None,
    ) -> MigrationStats:
        """
        Migrate data using dataframe approach.
        
        1. Read source records
        2. Read destination records  
        3. Match based on ID/x_legacy_id OR matching criteria (code, company_id, etc.)
        4. Split into insert/update dataframes
        5. Drop constraints
        6. Bulk migrate
        7. Recreate constraints

        Foreign keys are translated to the target's ids **while loading** (see
        `_fk_columns` below), so a written row never holds a source id: a parent
        already in the target gives its id now; a parent in `deferred_parents` (loaded
        later in this run, or this table itself) leaves the value empty and returns it
        in `stats.pending_fks` for `resolve_pending`.

        on_match: what a matched row gets - "overwrite" (all mapped columns),
        "fill_empty" (only columns the target has empty) or "keep_target" (only the
        x_legacy_id stamp, so children can find it). `update_existing=False` is the
        old spelling of keep_target.
        """
        stats = MigrationStats()
        clock = PhaseClock(stats, on_progress)
        defaults = defaults or {}
        if on_match not in ON_MATCH:
            on_match = "overwrite" if update_existing else "keep_target"
        stats.on_match = on_match
        stats.matched_lines = matched_lines or "add"

        # A column the target does not have cannot be written to, whatever the mapping
        # says. That happens for ordinary reasons - the column was dropped in the new
        # version, or belongs to a module installed in the source and not in the target
        # (res_partner.customer_rank is the usual one) - and it used to fail the whole
        # table on the first row, losing every other column with it. The right response
        # is to leave that column out and say which, not to abandon the table.
        from src.services.check_conform import conform_row, fetch_check_rules
        from src.services.pg_coerce import fetch_column_types

        # Rules the target enforces that the source's version did not. Read from the
        # target itself, so this needs no knowledge of which tables or versions are
        # involved. See check_conform for what it will and will not act on.
        try:
            check_rules = await fetch_check_rules(target_db, target_table)
        except Exception:  # noqa: BLE001 - a table with no readable constraints migrates
            check_rules = []

        target_types = await fetch_column_types(target_db, target_table)
        if target_types and defaults:
            from src.services.pg_coerce import default_problem

            bad = {c: (v, default_problem(v, target_types.get(c, '')))
                   for c, v in defaults.items()}
            bad = {c: vp for c, vp in bad.items() if vp[1]}
            if bad:
                defaults = {c: v for c, v in defaults.items() if c not in bad}
                stats.bad_defaults = {c: f"{v!r} {why}" for c, (v, why) in bad.items()}
        if target_types:
            absent = [c for c in column_sources if c not in target_types]
            absent += [c for c in defaults if c not in target_types and c not in absent]
            if absent:
                column_sources = {
                    t: s for t, s in column_sources.items() if t in target_types
                }
                defaults = {t: v for t, v in defaults.items() if t in target_types}
                stats.columns_not_in_target = sorted(absent)

        # Stored related fields: read through joins in the source query. Each becomes an
        # ordinary column_sources entry under an alias, so everything downstream -
        # coercion, constraint repair, insert/update, FK remap - treats it like any
        # other copied column. See src/services/related_fields.py.
        related_plan = None
        if related:
            from src.services.related_fields import fetch_source_catalog, plan_related

            columns, many2one = await fetch_source_catalog(source_db)
            related_plan = plan_related(
                related, source_table, column_sources, columns, many2one,
                all_defs=related_defs or related,
            )
            column_sources = {**column_sources, **related_plan.sources}
            stats.related_filled = dict(related_plan.paths)
            stats.related_unresolved = dict(related_plan.unresolved)

        # Keyed by target column, which is the direction the domain actually runs in: a
        # target column can be filled from exactly one place, while a source column may
        # feed several - a field that was renamed and kept, or split in two. Keyed by
        # source, the second of those pairs overwrote the first and a target column
        # silently stopped being filled. Keyed by target, that cannot be expressed, and
        # neither can its mirror image (two sources fighting over one target).
        pairs: List[Tuple[str, str]] = [(src, tgt) for tgt, src in column_sources.items()]

        # Each source column is read once however many targets it feeds.
        source_cols = list(dict.fromkeys(src for src, _ in pairs))
        target_cols = list(column_sources.keys())
        matching_columns = matching_columns or []
        
        # Check for transformation and get required source fields
        transform = None
        transform_source_fields = set()
        transform_target_fields = set()
        if source_version and target_version:
            from src.transformations.registry import get_registry
            registry = get_registry()
            transform = registry.get_transformation(
                source_version, target_version, target_table
            )
            if transform:
                # Get all source fields needed by transformations
                for field_name, field_trans in transform.get_field_transformations().items():
                    transform_source_fields.update(field_trans.source_fields)
                    # BaseTransformation.transform writes results under the dict key
                    transform_target_fields.add(field_name)
                # Add to source_cols if not already included
                extra_fields = []
                for field in transform_source_fields:
                    if field not in source_cols:
                        source_cols.append(field)
                        extra_fields.append(field)
                if extra_fields:
                    print(f"[Migration] Including extra fields for transformation: {extra_fields}")
        
        # Check if source table has 'id' column (M2M tables don't)
        source_has_id_check = await source_db.fetch(
            """
            SELECT 1 FROM information_schema.columns 
            WHERE table_name = $1 AND column_name = 'id'
            """,
            source_table
        )
        source_has_id_column = len(source_has_id_check) > 0
        
        # 1. Read source records (including fields needed for transformations).
        clock.phase("reading the source")
        # Columns are qualified with the alias `t` so related joins can sit beside them;
        # a related value is selected under its alias and arrives as an ordinary key.
        rel_selects = related_plan.selects if related_plan else {}

        def _select(c: str) -> str:
            return f'{rel_selects[c]} AS "{c}"' if c in rel_selects else f't."{c}"'

        col_list = ", ".join(_select(c) for c in source_cols)
        from_clause = f'"{source_table}" t'
        if related_plan and related_plan.joins:
            from_clause += " " + " ".join(related_plan.joins)

        if source_has_id_column:
            # Regular table with id column
            source_rows = await source_db.fetch(
                f'SELECT t.id, {col_list} FROM {from_clause}'
            )
            source_df = [{**row, '_source_id': row['id']} for row in source_rows]
        else:
            # M2M table without id - use hash of values as synthetic id
            source_rows = await source_db.fetch(
                f'SELECT {col_list} FROM {from_clause}'
            )
            source_df = []
            for row in source_rows:
                # Create synthetic id from hash of all values
                row_values = tuple(row.get(c) for c in source_cols)
                synthetic_id = hash(row_values) % (2**31)  # Keep it positive and int32 range
                source_df.append({**row, '_source_id': synthetic_id})
        
        # Apply transformations if available
        if transform:
            clock.phase("transforming", f"transforming {_n(len(source_df))} rows")
            # Lookups the transformation needs (company map, ...). An exception here
            # stops the table with its message: rows are never transformed on guesses.
            await transform.prefetch(source_db, target_db)
            transformed_df = []
            for row in source_df:
                try:
                    transformed_row = transform.transform(row)
                    transformed_df.append(transformed_row)
                except Exception as e:
                    stats.errors.append(f"Transform error for row {row['_source_id']}: {e}")
                    transformed_df.append(row)  # Use original on error
            source_df = transformed_df
            stats.transformations_applied = list(transform.get_field_transformations().keys())
        
        stats.source_count = len(source_df)
        
        # Check if target table has an 'id' column (M2M tables don't)
        has_id_check = await target_db.fetch(
            """
            SELECT 1 FROM information_schema.columns 
            WHERE table_name = $1 AND column_name = 'id'
            """,
            target_table
        )
        has_id_column = len(has_id_check) > 0

        # An M2M link table has no `id`, so it never gets an x_legacy_id stamp and
        # nothing records that a row was already migrated. Re-running therefore tried
        # to insert every link again, and only the primary key stopped it - the table
        # failed with "duplicate key value violates unique constraint ..._pkey" instead
        # of being a no-op. But such a row *is* its columns: the pair of foreign keys is
        # the natural key. Matching on all of them makes the run idempotent through the
        # same path regular tables use.
        # Link tables (no id): their rows are pairs of record ids, and the source's ids
        # are not the target's. Copied as they were, the rows pointed at unrelated
        # records (account 400000's tag landed on 252000) and "already there" was a
        # coincidence of numbers. Translate every id to the target's before matching,
        # so duplicates are recognised for real and links point where they meant to.
        # A row with an id that has no target counterpart is left out and counted -
        # never written with a source id. The FK remap cannot do this afterwards: link
        # rows have no x_legacy_id to tell them from the template's own.
        if not has_id_column:
            link_cols = await _link_columns(target_db, target_table)
            translations = {}
            for tgt_col, parent in link_cols.items():
                if tgt_col in column_sources:
                    translations[tgt_col] = await _id_translation(
                        source_db, target_db, parent, (source_version, target_version))
                    stats.link_translated[tgt_col] = parent
            if translations:
                kept = []
                for row in source_df:
                    ok = True
                    for tgt_col, table_map in translations.items():
                        src_col = column_sources[tgt_col]
                        value = row.get(src_col)
                        if value is None:
                            continue
                        if value in table_map:
                            row[src_col] = table_map[value]
                        else:
                            stats.link_untranslatable[tgt_col] = (
                                stats.link_untranslatable.get(tgt_col, 0) + 1
                            )
                            ok = False
                            break
                    if ok:
                        kept.append(row)
                source_df = kept

        if not has_id_column and not matching_columns:
            matching_columns = [c for c in target_cols if c != "id"]

        # Foreign keys of a regular table, translated to the target's ids before
        # matching and writing. Copied as they were, they pointed at whatever record had
        # that number in the target until a repair pass rewrote them - and a repair pass
        # cannot tell a source id from a target id (a default `company_id = 1`, a row an
        # earlier stage already repaired), so it rewrote some twice. Translating here,
        # once, from the value as it was read, has no such ambiguity, and criteria on an
        # FK column (journal: code + company_id) compare target ids with target ids.
        fk_info: Dict[str, Tuple[str, bool]] = {}
        if has_id_column:
            fk_info = {
                c: v for c, v in (await _fk_columns(target_db, target_table)).items()
                # A transformation's output is a source value too (v16 invoice_tax_id
                # -> v20 tax_id) and needs the same translation - unless it says it
                # already holds a target id (BaseTransformation.target_id_fields).
                if (c in column_sources or c in transform_target_fields)
                and not (transform and c in getattr(transform, "target_id_fields", ()))
            }
        wait_for = set(deferred_parents or ()) | {target_table}
        fk_maps: Dict[str, Dict[int, int]] = {}
        clock.phase("translating links", f"translating links of {_n(len(source_df))} rows")
        for col, (parent, _required) in fk_info.items():
            if parent in wait_for or parent in fk_maps:
                continue
            if fk_cache is not None and parent in fk_cache:
                fk_maps[parent] = fk_cache[parent]
            else:
                fk_maps[parent] = await _id_translation(
                    source_db, target_db, parent, (source_version, target_version))
                if fk_cache is not None:
                    fk_cache[parent] = fk_maps[parent]

        def _raw(row, tgt_col):
            """The value about to be written for tgt_col, before FK translation."""
            if tgt_col in transform_target_fields and tgt_col in row:
                return row[tgt_col]
            return row.get(column_sources.get(tgt_col, tgt_col))

        if fk_info:
            for row in source_df:
                fk = {}
                for col, (parent, _required) in fk_info.items():
                    value = _raw(row, col)
                    if value is None:
                        continue
                    if parent in wait_for:
                        fk[col] = ("deferred", value)
                    elif value in fk_maps[parent]:
                        fk[col] = ("ok", fk_maps[parent][value])
                    else:
                        fk[col] = ("missing", value)
                row["__fk__"] = fk

        def _value(row, tgt_col):
            """The comparable value of tgt_col for matching: FKs as target ids."""
            fk = row.get("__fk__", {}).get(tgt_col)
            if fk is not None:
                return fk[1] if fk[0] == "ok" else None
            return row.get(column_sources.get(tgt_col, tgt_col))

        clock.phase("matching", f"matching {_n(len(source_df))} rows with the target's")
        # 2. Read destination records. Matching columns are read too even when no source
        # column feeds them directly - a transformation's output (code_store) is compared
        # against the target's value, which must therefore be in the row. fill_empty
        # needs every column it may write, to see which are empty.
        extra_read = []
        if on_match == "fill_empty":
            extra_read = [
                c for c in list(defaults) + sorted(transform_target_fields)
                if not target_types or c in target_types
            ]
        read_cols = list(dict.fromkeys(
            [c for c in target_cols if c != "id"]
            + [c for c in matching_columns if c != "id"]
            + [c for c in extra_read if c != "id"]
        ))
        target_col_list = ", ".join([f'"{c}"' for c in read_cols])
        
        # Only select x_legacy_id if table has 'id' column
        if has_id_column:
            target_rows = await target_db.fetch(
                f'SELECT id, x_legacy_id, {target_col_list} FROM "{target_table}"'
            )
        else:
            # M2M table - no id, no x_legacy_id
            target_rows = await target_db.fetch(
                f'SELECT {target_col_list} FROM "{target_table}"'
            )
        
        # Build lookup: source_id -> target_id
        target_lookup = {}  # Maps source_id -> target_id
        
        # Method 1: By x_legacy_id (migrated from source in previous runs) - only for tables with id
        if has_id_column:
            for row in target_rows:
                if row.get('x_legacy_id'):
                    target_lookup[row['x_legacy_id']] = row['id']
        
        # Method 2: By stored id_mapping (from matching criteria UI)
        # id_mapping is stored as: {target_id: source_id}
        # We need: target_lookup[source_id] = target_id
        #
        # It was computed against the target as it stood when the operator saved the
        # matching criteria, so some of those target ids may be gone - the database was
        # recreated from the template, or the rows were deleted. A stale entry is worse
        # than no entry: the source row is treated as already present and turned into an
        # UPDATE of an id that does not exist, which changes nothing and reports no
        # error. Only ids the target actually holds are honoured.
        if id_mapping and has_id_column:
            live_ids = {row['id'] for row in target_rows}
            for tgt_id_str, src_id in id_mapping.items():
                tgt_id = int(tgt_id_str)
                if tgt_id in live_ids:
                    target_lookup[src_id] = tgt_id
                else:
                    stats.stale_id_mappings += 1
        
        # Method 2b: by xmlid. Module-shipped records (main company, admin user,
        # currencies...) carry the same module.name in every database - the one identity
        # that survives different ids and names. Before criteria, after explicit choices.
        if has_id_column:
            for src_id, tgt_id in (await _xmlid_matches(
                source_db, target_db, source_table, target_table,
                (source_version, target_version),
            )).items():
                if src_id not in target_lookup and tgt_id not in target_lookup.values():
                    target_lookup[src_id] = tgt_id
                    stats.matched_by_xmlid += 1

        # Method 3: By matching columns (e.g., code + company_id)
        # Build lookup: tuple(match_values) -> target_id
        match_lookup = {}
        
        # Build reverse mapping: target_col -> source_col
        target_to_source = column_sources
        null_pos = {i for i, c in enumerate(matching_columns or [])
                    if c in (null_equal_columns or ())}
        only_pos = {i for i, c in enumerate(matching_columns or [])
                    if c in (null_only_columns or ())}

        if matching_columns:
            # Build lookup from target records
            for row in target_rows:
                try:
                    # One key per variant (JSON objects compare entry by entry);
                    # none when a match column is empty.
                    for normalized_key in _match_keys([row.get(col) for col in matching_columns], null_pos, only_pos):
                        # For tables with id, store the id. For M2M without id, store True to indicate existence
                        if has_id_column:
                            match_lookup[normalized_key] = row['id']
                        else:
                            match_lookup[normalized_key] = True
                except Exception as e:
                    pass
            
            stats.match_lookup_size = len(match_lookup)
        
        # Match source records using matching columns
        if matching_columns and match_lookup:
            matched_by_criteria = 0
            for row in source_df:
                source_id = row['_source_id']
                # Skip if already matched by x_legacy_id or id_mapping
                if source_id in target_lookup:
                    continue
                
                try:
                    # Build match key from source row using SOURCE column names
                    # Source values by target column; FKs already as target ids.
                    source_match_key = [_value(row, c) for c in matching_columns]
                    
                    for normalized_key in _match_keys(source_match_key, null_pos, only_pos):
                        target_id = match_lookup.get(normalized_key)
                        if target_id:
                            target_lookup[source_id] = target_id
                            matched_by_criteria += 1
                            break
                except Exception as e:
                    pass
            
            stats.matched_by_criteria = matched_by_criteria
        
        stats.target_before_count = len(target_rows)
        
        # 2c. Lines of a parent that matched a template row (see table_types.MATCHED_LINES).
        # Owner = a required, single-column, ON DELETE CASCADE FK to another table. A
        # parent "has template lines" when the target holds rows for it that no source
        # row claimed: x_legacy_id empty and not matched in this run. Works the same on a
        # re-run (kept template lines are still unclaimed; replaced ones are gone).
        owner_template_lines: Dict[str, Dict[int, List[int]]] = {}
        if has_id_column and fk_info:
            matched_now = set(target_lookup.values())
            for col, parent in (await _owner_columns(target_db, target_table)).items():
                if col not in fk_info:
                    continue
                # Only parents a migration claimed (x_legacy_id set): a field definition
                # owning an ir_default, a model owning a mail_alias are system records,
                # never "matched", and their rows are not lines of a matched record.
                lines: Dict[int, List[int]] = {}
                try:
                    found = await target_db.fetch(
                        f'SELECT c.id, c."{col}" AS p FROM "{target_table}" c '
                        f'JOIN "{parent}" o ON o.id = c."{col}" '
                        f'WHERE c.x_legacy_id IS NULL AND o.x_legacy_id IS NOT NULL'
                    )
                except asyncpg.UndefinedColumnError:
                    found = []  # parent never prepared: not a migrated table
                for r in found:
                    if r["id"] not in matched_now:
                        lines.setdefault(r["p"], []).append(r["id"])
                if lines:
                    owner_template_lines[col] = lines
        replace_lines: Dict[str, set] = {}

        # A new row keeps its source id when the target does not hold that id: sale
        # order 7 stays 7. Ids the template already uses get a new one. (Without this,
        # every rolled-back dry run used up ids and a table empty in the template came
        # out as 47-66 instead of 1-20.)
        taken_ids = {r['id'] for r in target_rows} if has_id_column else set()

        def _owned_by_template(row):
            """(owner column, target parent id) when a new row joins template lines."""
            for col, lines in owner_template_lines.items():
                state = row.get("__fk__", {}).get(col)
                if state and state[0] == "ok" and state[1] in lines:
                    return col, state[1]
            return None

        def _tally(bucket, col, parent):
            parents, n = bucket.get(col, (set(), 0))
            parents = set(parents) | {parent}
            bucket[col] = (parents, n + 1)

        # 3. Split into insert/update
        to_insert = []  # New records
        to_update = []  # Existing records to update
        to_skip_duplicate = []  # Records that would violate unique constraint
        target_by_id = {r['id']: r for r in target_rows} if has_id_column else {}

        def _count(bucket, col):
            bucket[col] = bucket.get(col, 0) + 1

        for row in source_df:
            source_id = row['_source_id']
            target_id = target_lookup.get(source_id)

            # Criteria hit not recorded above (keys only checked once a row is new).
            if not target_id and matching_columns and match_lookup:
                try:
                    match_key = [_value(row, c) for c in matching_columns]
                    hit = next((k for k in _match_keys(match_key, null_pos, only_pos) if k in match_lookup), None)
                except Exception:  # noqa: BLE001 - an unmatchable row is simply new
                    hit = None
                if hit is not None:
                    target_id = match_lookup[hit]
                    if has_id_column:
                        target_lookup[source_id] = target_id

            if target_id and not has_id_column:
                # M2M table - the link already exists
                to_skip_duplicate.append({'source_id': source_id})
                continue

            # Build value dict (exclude id, include x_legacy_id)
            values = {}
            for src_col, tgt_col in pairs:
                if tgt_col != 'id':  # Never map ID column
                    values[tgt_col] = row[src_col]

            # Computed fields from the transformation. These target columns have no
            # source column to map from, so they reach `values` only via this loop.
            # Must precede defaults so a library default cannot clobber a computed value.
            for tgt_col in transform_target_fields:
                if tgt_col != 'id' and tgt_col in row:
                    values[tgt_col] = row[tgt_col]

            # Foreign keys as target ids. Not yet translatable (parent later in the
            # run, or missing) = empty here, so a default may still fill it below.
            fk_state = row.get('__fk__', {})
            for col, (state, v) in fk_state.items():
                values[col] = v if state == 'ok' else None

            # Apply defaults to columns nothing else filled. A mapped column whose
            # source value is NULL counts as unfilled: a default exists precisely so a
            # NOT NULL target column has something to hold, and "the column was mapped"
            # is no help when the row it was mapped from is empty. A default never
            # overrides a value that is actually there.
            for tgt_col, default_val in defaults.items():
                if tgt_col != 'id' and values.get(tgt_col) is None:
                    values[tgt_col] = default_val

            # Last, because it judges the row as it will actually be written: a value
            # that arrives from the source, from a transformation or from a default is
            # equally capable of breaking a rule the source's version never had.
            if check_rules:
                values, repaired = conform_row(values, check_rules)
                for name in repaired:
                    stats.constraint_repairs[name] = stats.constraint_repairs.get(name, 0) + 1

            # FKs that are still empty: decide per insert/update, never write a source id.
            pending, drop_reason = [], None
            for col, (state, v) in fk_state.items():
                if state == 'ok':
                    _count(stats.fk_translated, col)
                    continue
                if values.get(col) is not None:
                    continue  # a default filled it
                parent, required = fk_info[col]
                if state == 'deferred':
                    _count(stats.fk_deferred, col)
                    pending.append({'col': col, 'parent': parent,
                                    'legacy_id': source_id, 'value': v})
                else:
                    _count(stats.fk_missing, col)
                if target_id:
                    values.pop(col, None)  # keep what the target row has
                elif required:
                    drop_reason = col

            # Only add x_legacy_id for tables with 'id' column (not M2M)
            if has_id_column:
                values['x_legacy_id'] = source_id

            if target_id:
                if on_match == 'keep_target':
                    # Only claim the row, so children can find it by x_legacy_id.
                    values, pending = {'x_legacy_id': source_id}, []
                elif on_match == 'fill_empty':
                    current = target_by_id.get(target_id, {})
                    values = {
                        c: v for c, v in values.items()
                        if c == 'x_legacy_id' or current.get(c) is None
                    }
                    pending = [p for p in pending if p['col'] in values or
                               current.get(p['col']) is None]
                to_update.append({
                    'target_id': target_id,
                    'values': values,
                    'source_id': source_id
                })
            elif drop_reason:
                _count(stats.fk_rows_dropped, drop_reason)
                continue
            elif (owned := _owned_by_template(row)) and stats.matched_lines == 'keep_template':
                _tally(stats.lines_kept_template, *owned)
                continue
            else:
                if owned and stats.matched_lines == 'replace':
                    replace_lines.setdefault(owned[0], set()).add(owned[1])
                elif owned and owned[0] not in matching_columns:
                    # Worth a warning only when a double is possible: if the matching
                    # key includes the parent column (mail_followers: res_model, res_id,
                    # partner_id), a source row equal to a template line matched it.
                    _tally(stats.lines_added_to_template, *owned)
                if has_id_column and keep_source_ids:
                    if isinstance(source_id, int) and source_id > 0 and source_id not in taken_ids:
                        values['id'] = source_id
                        taken_ids.add(source_id)
                        stats.ids_kept += 1
                    else:
                        stats.ids_new += 1
                to_insert.append({
                    'values': values,
                    'source_id': source_id
                })
            stats.pending_fks.extend(pending)

        stats.to_insert = len(to_insert)
        stats.to_update = len(to_update)
        stats.duplicates_detected = len(to_skip_duplicate)
        replace_ids = []
        for col, parents in replace_lines.items():
            ids = [i for p in parents for i in owner_template_lines[col][p]]
            replace_ids += ids
            stats.lines_replaced[col] = (len(parents), len(ids))
        # (parents, lines) as counts for the report
        for bucket in (stats.lines_kept_template, stats.lines_added_to_template):
            for col, (parents, n) in list(bucket.items()):
                bucket[col] = (len(parents), n)

        if dry_run:
            if transform:
                stats.transform_notes = await transform.after_migrate(source_db, target_db, True)
            clock.done()
            return stats

        # 4. Drop constraints
        clock.phase("writing")
        dropped_constraints = await self._drop_constraints(target_db, target_table)

        try:
            # 5a. Template lines replaced by the source's (matched_lines = replace).
            # Plain DELETE: anything still pointing at them fails the table (rolled back
            # by the runner's savepoint) instead of cascading away silently.
            if replace_ids:
                await target_db.execute(
                    f'DELETE FROM "{target_table}" WHERE id = ANY($1::int[])', replace_ids
                )

            # 5. Bulk INSERT - rows keeping their source id first, then the counter
            # moved past the highest id, then rows that need a new id: drawn before,
            # a new id could be one a later row wants to keep.
            if to_insert:
                kept = [r for r in to_insert if 'id' in r['values']]
                fresh = [r for r in to_insert if 'id' not in r['values']]
                total = len(to_insert)

                def wrote(n, offset=0):
                    clock.say(f"writing {_n(offset + n)} / {_n(total)} new rows")

                await self._bulk_insert(target_db, target_table, kept, batch_size, wrote)
                if kept:
                    await _sync_id_sequence(target_db, target_table)
                await self._bulk_insert(target_db, target_table, fresh, batch_size,
                                        lambda n: wrote(n, len(kept)))
                stats.inserted = len(to_insert)

            # 6. Bulk UPDATE
            if to_update:
                clock.phase("updating", f"updating {_n(len(to_update))} matched rows")
                await self._bulk_update(target_db, target_table, to_update, batch_size,
                                        lambda n: clock.say(
                                            f"updating {_n(n)} / {_n(len(to_update))} matched rows"))
                stats.updated = len(to_update)

            # 6b. References to this same table (parent_id...): every row is in now.
            own = [p for p in stats.pending_fks if p['parent'] == target_table]
            if own:
                clock.phase("linking", f"linking {_n(len(own))} rows to rows of the same table")
                _resolved, unresolved = await resolve_pending(
                    source_db, target_db, target_table, own,
                    (source_version, target_version),
                )
                for col, n in unresolved.items():
                    stats.fk_missing[col] = stats.fk_missing.get(col, 0) + n
                stats.pending_fks = [
                    p for p in stats.pending_fks if p['parent'] != target_table
                ]

            # 7. Get final count
            count_result = await target_db.fetchrow(
                f'SELECT COUNT(*) as cnt FROM "{target_table}"'
            )
            stats.target_after_count = count_result['cnt'] if count_result else 0

        except Exception as e:
            stats.errors.append(str(e))
            raise
        finally:
            # 8. Recreate constraints
            clock.phase("restoring constraints")
            stats.constraints_not_valid, stats.constraints_lost = await self._recreate_constraints(
                target_db, target_table, dropped_constraints
            )

        # What the rows cannot carry (link-table rows...). After the writes, so the rows
        # just inserted already have their x_legacy_id.
        if transform:
            clock.phase("finishing", "finishing (transformation)")
            stats.transform_notes = await transform.after_migrate(source_db, target_db, False)

        clock.done()
        return stats

    async def _drop_constraints(self, db, table: str) -> List[Dict]:
        """Drop all FK constraints and return their definitions."""
        constraints = []
        try:
            rows = await db.fetch(
                """
                SELECT conname, pg_get_constraintdef(oid) as def
                FROM pg_constraint 
                WHERE conrelid = (SELECT oid FROM pg_class WHERE relname = $1)
                AND contype = 'f'
                """,
                table
            )
            
            for row in rows:
                try:
                    await db.execute(
                        f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS "{row["conname"]}"'
                    )
                    constraints.append({'name': row['conname'], 'def': row['def']})
                except Exception:
                    pass
        except Exception:
            pass
        
        return constraints
    
    async def _recreate_constraints(self, db, table: str, constraints: List[Dict]):
        """Put every dropped FK back. Returns (re-added NOT VALID, could not re-add).

        Right after a table loads, its optional FKs may still hold *source* ids - the
        id-repair pass translates them once every table is in. Re-adding such a
        constraint fails, and that failure used to be swallowed: the data was later
        repaired but the constraint was gone for good (res_users_partner_id_fkey).
        Now it goes back as NOT VALID - defined, enforced for new rows, visible in the
        catalog - and the run validates it after the repair pass, reporting what is
        still broken. Only if even that fails is it reported as lost.
        """
        not_valid, lost = [], []
        for c in constraints:
            sql = f'ALTER TABLE "{table}" ADD CONSTRAINT "{c["name"]}" {c["def"]}'
            try:
                await db.execute(sql)
            except Exception:  # noqa: BLE001 - data not repaired yet: retry NOT VALID
                try:
                    await db.execute(sql + " NOT VALID")
                    not_valid.append(c["name"])
                except Exception as e:  # noqa: BLE001 - reported, never silent
                    lost.append(f'{c["name"]}: {e}')
        return not_valid, lost
    
    async def _bulk_insert(self, db, table: str, records: List[Dict],
                           batch_size: int = DEFAULT_BATCH_SIZE, on_batch=None):
        """Insert multiple records."""
        if not records:
            return

        from src.services.pg_coerce import coerce_row, fetch_column_types

        # Read once per table, not per row. Odoo 16 turned every translated field into
        # jsonb, so a v12 varchar value has to be reshaped before asyncpg will send it.
        column_types = await fetch_column_types(db, table)

        # Rows can carry different columns (a transformation output present on some
        # rows only), so one statement per column set.
        done = 0
        for cols, group in _by_columns(records).items():
            cols = list(cols)
            if not cols:
                # Postgres would answer `INSERT INTO t () VALUES ()` with a bare
                # `syntax error at or near ")"` - say what is actually wrong.
                raise ValueError(
                    f"{len(group)} row(s) of {table} have no column to write - no column is "
                    "mapped to a source column (press Map tables, or map the columns)")
            cols_str = ', '.join(f'"{c}"' for c in cols)
            placeholders = ', '.join(f'${i+1}' for i in range(len(cols)))
            sql = f'INSERT INTO "{table}" ({cols_str}) VALUES ({placeholders})'

            # Chunked rather than one giant executemany: it bounds the memory a wide
            # table can take, and the await between chunks hands the event loop back
            # so the UI stays answerable while a large table loads.
            for start in range(0, len(group), batch_size):
                batch = []
                for r in group[start:start + batch_size]:
                    row = coerce_row(r['values'], column_types)  # once per row, not per column
                    batch.append(tuple(row[c] for c in cols))
                await db.executemany(sql, batch)
                done += len(batch)
                if on_batch:
                    on_batch(done)
    
    async def _bulk_update(self, db, table: str, records: List[Dict],
                           batch_size: int = DEFAULT_BATCH_SIZE, on_batch=None):
        """Update multiple records."""
        if not records:
            return

        from src.services.pg_coerce import coerce_row, fetch_column_types

        column_types = await fetch_column_types(db, table)

        # Check if table has 'id' column
        id_check = await db.fetch(
            """
            SELECT 1 FROM information_schema.columns 
            WHERE table_name = $1 AND column_name = 'id'
            """,
            table
        )
        has_id = len(id_check) > 0
        
        if not has_id:
            # M2M table - nothing to update by. Matched rows are skipped upstream;
            # re-inserting them is what would duplicate.
            return

        # fill_empty and kept FK values make rows update different columns.
        done = 0
        for cols, group in _by_columns(records).items():
            cols = list(cols)
            if not cols:
                continue
            set_clause = ', '.join([f'"{c}" = ${i+1}' for i, c in enumerate(cols)])
            sql = f'UPDATE "{table}" SET {set_clause} WHERE id = ${len(cols) + 1}'

            for start in range(0, len(group), batch_size):
                batch = []
                for record in group[start:start + batch_size]:
                    row = coerce_row(record['values'], column_types)
                    batch.append(tuple([row[c] for c in cols] + [record['target_id']]))
                await db.executemany(sql, batch)
                done += len(batch)
                if on_batch:
                    on_batch(done)
