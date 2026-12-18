"""Recognise template rows by the target's own unique keys when no criteria are set.

The target is a copy of a fresh template, so many tables already hold rows the source
also has (account_payment_method's manual/inbound and manual/outbound). With no
matching criteria every source row was inserted as new and the target's unique key
rejected it - even though that same key says exactly how to recognise the row:
`account_payment_method_name_code_unique UNIQUE (code, payment_type)`.

So when the operator has chosen no criteria, a unique key of the target is used, read
from the catalog: nothing here names a table, a client or a version.

Only keys that are safe to compare are used automatically:
  - unique indexes on columns, no WHERE clause; an expression only as COALESCE(col,
    const) or lower(col) - ir_filters' key is (model_id, COALESCE(user_id, -1), ...);
  - every column filled from the source, so the source row has the values;
  - a column that holds a record id only when the load translates it to the target's
    id before comparing (a single-column FK whose parent is already in the target).
    Untranslated, a source id and a target id are different numberings - (code,
    company_id) compared across them can match the wrong row by coincidence. Keys with
    such a column are returned as suggestions only. res_users_settings is the case
    that needed translated ids: its only key is user_id, and the template already
    holds admin's settings row.
Criteria the operator set always win; this is a fallback, never an override.
"""

from typing import Dict, List, Optional, Set, Tuple


def choose_natural_key(
    keys: Dict[str, List[str]],
    filled: Set[str],
    fk_columns: Set[str],
    translated: Set[str] = frozenset(),
) -> Tuple[Optional[Tuple[str, List[str]]], List[Tuple[str, List[str]]]]:
    """Pick the unique key to match on; return ((name, columns) | None, suggestions).

    Pure, for tests. `keys` is {constraint/index name: columns}; `filled` the target
    columns the migration fills from the source; `fk_columns` the target's FK columns;
    `translated` the FK columns the load turns into target ids before matching.
    The narrowest safe key wins (fewest columns, then name, so the choice is stable).
    """
    safe, suggestions = [], []
    for name, cols in sorted(keys.items()):
        if not cols or not set(cols) <= filled:
            continue
        if set(cols) & (set(fk_columns) - set(translated)):
            suggestions.append((name, cols))
        else:
            safe.append((name, cols))
    safe.sort(key=lambda k: (len(k[1]), k[0]))
    return (safe[0] if safe else None), suggestions


# An index element that is one column under a wrapper which does not change which rows
# are "the same" for matching purposes: COALESCE(col, <constant>) (NULL as a value -
# matching already treats two empty values as equal) and lower(col) (case: compared
# exactly here, so at worst a row differing only in case is not recognised).
_ELEMENT = [
    __import__("re").compile(r'^"?([a-z_][a-z0-9_]*)"?$'),
    __import__("re").compile(r'^COALESCE\(\(?"?([a-z_][a-z0-9_]*)"?\)?, *[^,()]+\)$', 2),
    __import__("re").compile(r'^lower\(\(?"?([a-z_][a-z0-9_]*)"?(?:\)?::[a-z ]+\)?)?\)$', 2),
]


def index_columns(indexdef: str) -> Optional[List[str]]:
    """Columns of a unique index's definition, or None when an element is not a plain
    column or one of the wrappers above. Pure, for tests."""
    body = indexdef[indexdef.index("(", indexdef.upper().index(" USING ")) + 1:]
    depth, parts, cur = 0, [], ""
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    parts.append(cur.strip())
    cols = []
    for part in parts:
        for rx in _ELEMENT:
            m = rx.match(part)
            if m:
                cols.append(m.group(1))
                break
        else:
            return None
    return cols


def coalesced_columns(indexdef: str) -> Set[str]:
    """Columns the index wraps in COALESCE(col, const): empty counts as a value there."""
    import re
    return set(re.findall(r'COALESCE\(\(?"?([a-z_][a-z0-9_]*)"?\)?,', indexdef, re.I))


async def null_equal_columns(target_db, table: str, index: str) -> Set[str]:
    """COALESCE'd columns of `index` - or of ANY unique index on the same columns: Odoo
    often keeps a plain constraint beside the expression index (ir_filters has both), and
    it is the expression index that makes two empty values a duplicate."""
    rows = await target_db.fetch(
        "SELECT i.indexrelid::regclass::text AS name, pg_get_indexdef(i.indexrelid) AS def "
        "FROM pg_index i WHERE i.indrelid = $1::regclass AND i.indisunique "
        "AND i.indpred IS NULL", f'"{table}"')
    defs = {r["name"].strip('"'): r["def"] for r in rows}
    if index not in defs:
        return set()
    cols = set(index_columns(defs[index]) or ())
    out: Set[str] = set()
    for d in defs.values():
        if set(index_columns(d) or ()) == cols:
            out |= coalesced_columns(d)
    return out


async def unique_keys(target_db, table: str) -> Dict[str, List[str]]:
    """Unique indexes of `table` (primary key and partial indexes excluded) whose every
    element is a column or a column under COALESCE(col, const) / lower(col)."""
    rows = await target_db.fetch(
        """
        SELECT i.indexrelid::regclass::text AS name, pg_get_indexdef(i.indexrelid) AS def
        FROM pg_index i
        WHERE i.indrelid = $1::regclass
          AND i.indisunique AND NOT i.indisprimary
          AND i.indpred IS NULL            -- no partial indexes
        """,
        f'"{table}"',
    )
    out = {}
    for r in rows:
        cols = index_columns(r["def"])
        if cols:
            out[r["name"].strip('"')] = cols
    return out


async def fk_columns(target_db, table: str) -> Set[str]:
    """Columns that hold ids of other records.

    From Postgres's foreign keys *and* Odoo's many2one fields: a constraint can be
    missing (dropped, or never created), and then a Postgres-only answer would let an
    id column through as safe to compare.
    """
    import asyncpg

    cols: Set[str] = set()
    try:
        for r in await target_db.fetch(
            "SELECT name FROM ir_model_fields WHERE ttype = 'many2one' AND store "
            "AND translate(model, '.', '_') = $1",
            table,
        ):
            cols.add(r["name"])
    except (asyncpg.UndefinedTableError, asyncpg.UndefinedColumnError):
        pass  # not an Odoo database: the Postgres constraints below still answer
    rows = await target_db.fetch(
        """
        SELECT a.attname
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
        WHERE c.contype = 'f' AND c.conrelid = $1::regclass
        """,
        f'"{table}"',
    )
    return cols | {r["attname"] for r in rows}
