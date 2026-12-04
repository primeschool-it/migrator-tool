"""Fill stored *related* fields by following Odoo's own definition through the source.

Newer Odoo versions store fields that older ones only computed. v17 made
`account.bank.statement.line.journal_id` a stored, required column; v16 had no such
column and reached the journal through the line's move. The target declares exactly
how to get the value - `ir_model_fields.related = 'move_id.journal_id'` - so the tool
does not need to know it: it reads the definition from the target and follows the
same path in the source with joins:

    SELECT t.id, ..., r1."journal_id" AS "__rel__journal_id"
    FROM "account_bank_statement_line" t
    LEFT JOIN "account_move" r1 ON r1.id = t."move_id"

That works for any table, any client database and any version pair, with no table
named in code. The value read is a *source* id, exactly like every other foreign key
copied from the source, so the ordinary FK remap turns it into the target's id once the
parent table has been migrated - parents first, as always.

What it will not do, and reports instead of guessing:
  - follow a step that is not a stored many-to-one in the source;
  - follow one-to-many / many-to-many steps (Odoo's stored related fields do not);
  - compute values Odoo derives in Python (that needs Odoo itself).

Precedence (see table_migrator.build_column_mapping): the operator's source column,
then the operator's default, then a related path, then library defaults. A related
path only ever fills a column nothing else fills.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import asyncpg

from src.core.logging import get_logger

logger = get_logger(__name__)

#: How many times a first step may itself be expanded through another related field
#: (statement.company_id = journal_id.company_id, journal_id = move_id.journal_id...).
MAX_EXPANSION = 5

ALIAS_PREFIX = "__rel__"


def _q(name: str) -> str:
    """Quote an identifier for SQL."""
    return '"' + name.replace('"', '""') + '"'


def model_table(model: str) -> str:
    """Odoo's default table for a model: dots become underscores."""
    return model.replace(".", "_")


@dataclass
class RelatedPlan:
    """How to read related values in the source query."""

    #: alias -> SQL expression, e.g. "__rel__journal_id" -> 'r1."journal_id"'
    selects: Dict[str, str] = field(default_factory=dict)
    #: LEFT JOIN clauses, in order
    joins: List[str] = field(default_factory=list)
    #: target column -> alias it is read as
    sources: Dict[str, str] = field(default_factory=dict)
    #: target column -> the path actually followed (after expansion)
    paths: Dict[str, str] = field(default_factory=dict)
    #: target column -> why it could not be followed
    unresolved: Dict[str, str] = field(default_factory=dict)


def _expand(path: str, column_sources: Dict[str, str], base_columns: Set[str],
            all_defs: Dict[str, str]) -> Tuple[Optional[List[str]], Optional[str]]:
    """Rewrite the first step through other related fields until the source has it."""
    hops = path.split(".")
    for _ in range(MAX_EXPANSION + 1):
        first = hops[0]
        if first in column_sources or first in base_columns:
            return hops, None
        if first in all_defs:
            hops = all_defs[first].split(".") + hops[1:]
            continue
        return None, f"{first} is not a column of the source table"
    return None, f"{path}: related definitions nest more than {MAX_EXPANSION} deep"


def plan_related(
    targets: Dict[str, str],
    source_table: str,
    column_sources: Dict[str, str],
    columns: Dict[str, Set[str]],
    many2one: Dict[Tuple[str, str], str],
    all_defs: Optional[Dict[str, str]] = None,
    base_alias: str = "t",
) -> RelatedPlan:
    """Plan joins in the source for each `targets` {target_col: 'a_id.b_id.field'}.

    Pure: works only from the catalog passed in, so it is unit-testable.
      columns        source table -> its column names
      many2one       (source table, column) -> source table it points at
      column_sources the operator's mapping {target_col: source_col}; the *first* step
                     of a path uses it, so a renamed many-to-one is still followed
      all_defs       every related definition of this target table, to expand a first
                     step that is itself a new related field
    """
    plan = RelatedPlan()
    all_defs = all_defs or targets
    base_columns = columns.get(source_table, set())
    join_alias: Dict[Tuple[str, str], Tuple[str, str]] = {}  # (alias, col) -> (alias, table)

    for target_col, path in sorted(targets.items()):
        hops, reason = _expand(path, column_sources, base_columns, all_defs)
        if hops is None:
            plan.unresolved[target_col] = reason
            continue

        cur_table, cur_alias = source_table, base_alias
        failed = None
        for i, hop in enumerate(hops[:-1]):
            col = column_sources.get(hop, hop) if i == 0 else hop
            if col not in columns.get(cur_table, set()):
                failed = f"{cur_table}.{col} is not a column in the source"
                break
            nxt = many2one.get((cur_table, col))
            if not nxt:
                failed = f"{cur_table}.{col} is not a many-to-one in the source"
                break
            if nxt not in columns:
                failed = f"{cur_table}.{col} points at {nxt}, which the source does not have"
                break
            key = (cur_alias, col)
            if key not in join_alias:
                alias = f"r{len(join_alias) + 1}"
                join_alias[key] = (alias, nxt)
                plan.joins.append(
                    f"LEFT JOIN {_q(nxt)} {alias} ON {alias}.id = {cur_alias}.{_q(col)}"
                )
            cur_alias, cur_table = join_alias[key]
        if failed:
            plan.unresolved[target_col] = failed
            continue

        last = hops[-1]
        if len(hops) == 1:
            last = column_sources.get(last, last)
        if last not in columns.get(cur_table, set()):
            plan.unresolved[target_col] = f"{cur_table}.{last} is not a column in the source"
            continue

        alias = f"{ALIAS_PREFIX}{target_col}"
        plan.selects[alias] = f"{cur_alias}.{_q(last)}"
        plan.sources[target_col] = alias
        plan.paths[target_col] = ".".join(hops)

    return plan


async def related_definitions(target_db, table: str) -> Dict[str, str]:
    """Stored related fields the target declares for `table`: {column: path}.

    Read from the target's own ir_model_fields, so it is whatever that Odoo version
    says - nothing here knows a version. A database without Odoo's catalog has none,
    and so does no database at all.
    """
    if target_db is None:
        return {}
    try:
        rows = await target_db.fetch(
            """
            SELECT name, related
            FROM ir_model_fields
            WHERE store AND related IS NOT NULL AND related <> ''
              AND translate(model, '.', '_') = $1
              -- `store` is also true for attachment-backed fields (every image_*
              -- size), which have no column to fill. Only real columns count.
              AND EXISTS (
                  SELECT 1 FROM information_schema.columns c
                  WHERE c.table_schema = 'public' AND c.table_name = $1
                    AND c.column_name = ir_model_fields.name
              )
            """,
            table,
        )
    except (asyncpg.UndefinedTableError, asyncpg.UndefinedColumnError) as e:
        logger.warning(f"No related-field definitions readable for {table}: {e}")
        return {}
    return {r["name"]: r["related"] for r in rows}


async def fetch_source_catalog(source_db) -> Tuple[Dict[str, Set[str]], Dict[Tuple[str, str], str]]:
    """Columns of every source table, and where each many-to-one points.

    Many-to-ones come from two places, unioned: Odoo's ir_model_fields (relation
    model -> table) and Postgres's own single-column foreign keys. Either alone would
    do on a healthy Odoo database; both together survive a missing constraint or a
    field Odoo declares without one.
    """
    columns: Dict[str, Set[str]] = {}
    for r in await source_db.fetch(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public'"
    ):
        columns.setdefault(r["table_name"], set()).add(r["column_name"])

    many2one: Dict[Tuple[str, str], str] = {}
    for r in await source_db.fetch(
        """
        SELECT c.conrelid::regclass::text AS tbl, a.attname AS col,
               c.confrelid::regclass::text AS ref
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
        WHERE c.contype = 'f' AND array_length(c.conkey, 1) = 1
        """
    ):
        many2one[(r["tbl"].strip('"'), r["col"])] = r["ref"].strip('"')

    try:
        for r in await source_db.fetch(
            "SELECT model, name, relation FROM ir_model_fields "
            "WHERE ttype = 'many2one' AND relation IS NOT NULL AND store"
        ):
            many2one.setdefault((model_table(r["model"]), r["name"]), model_table(r["relation"]))
    except (asyncpg.UndefinedTableError, asyncpg.UndefinedColumnError) as e:
        logger.warning(f"Source has no readable ir_model_fields, using FKs only: {e}")

    return columns, many2one
