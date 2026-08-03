"""Turn a Postgres error into something an operator can act on.

A failed table currently reports whatever asyncpg raised - a paragraph naming a
constraint, followed by the entire failing row. That is the right information in the
wrong shape: the useful part is *which column*, *why*, and *what to do about it*, and
all three are buried in a wall of nulls.

Every failure here is one of a handful of shapes, and each has a standard remedy in
this tool. Nothing in this module knows about a particular database or version pair -
it reads the error's own structure, so it works for any table in any migration.
"""

import re
from typing import Any, Dict, Optional

# asyncpg exposes these as attributes; the regexes are the fallback for when a failure
# has already been flattened to a string on its way here.
_NOT_NULL = re.compile(
    r'null value in column "(?P<column>[^"]+)" of relation "(?P<table>[^"]+)"'
)
_MISSING_COLUMN = re.compile(
    r'column "(?P<column>[^"]+)" of relation "(?P<table>[^"]+)" does not exist'
)
_CHECK = re.compile(
    r'new row for relation "(?P<table>[^"]+)" violates check constraint "(?P<constraint>[^"]+)"'
)
_UNIQUE = re.compile(
    r'duplicate key value violates unique constraint "(?P<constraint>[^"]+)"'
)
_FK = re.compile(
    r'insert or update on table "(?P<table>[^"]+)" violates foreign key constraint '
    r'"(?P<constraint>[^"]+)"'
)
_JSON = re.compile(r'invalid input syntax for type json')
_ARGUMENT = re.compile(
    r'invalid input for query argument \$(?P<position>\d+): (?P<value>.*?) \(expected (?P<expected>\w+), got (?P<got>\w+)\)'
)
_KEY_DETAIL = re.compile(r"Key \((?P<columns>[^)]+)\)=\((?P<values>[^)]*)\)")


def _first_line(text: str) -> str:
    return text.split("\n")[0].strip()


def explain(error: Any, table: str = "") -> Dict[str, Optional[str]]:
    """Describe one failure: what happened, what it means, what to do next.

    Accepts an exception or a string. Returns `kind`, `title`, `detail` (plain
    English), `fix` (the action in this tool), `column`/`constraint` where known, and
    `raw` for the operator who wants the original.
    """
    text = str(error)
    head = _first_line(text)
    column = getattr(error, "column_name", None)
    constraint = getattr(error, "constraint_name", None)
    table = getattr(error, "table_name", None) or table

    match = _NOT_NULL.search(text)
    if match:
        column = column or match.group("column")
        table = table or match.group("table")
        return {
            "kind": "missing-required-value",
            "title": f"{table}.{column} is required and arrived empty",
            "detail": (
                f"The target requires a value in {column}, and the source rows have "
                f"none - usually because the column is new in the target version, or "
                f"is named differently in the source."
            ),
            "fix": (
                f"Open the table's mapping and either map a source column onto "
                f"{column}, or give it a default. **Fetch Defaults** fills in whatever "
                f"the target itself declares."
            ),
            "column": column, "constraint": None, "table": table, "raw": text,
        }

    match = _MISSING_COLUMN.search(text)
    if match:
        column = column or match.group("column")
        table = table or match.group("table")
        return {
            "kind": "column-not-in-target",
            "title": f"{table} has no column {column} in the target",
            "detail": (
                f"Something is trying to write {column}, but the target's {table} does "
                f"not have it. Either the column was removed in the target version, or "
                f"it belongs to a module that is installed in the source and not in the "
                f"target."
            ),
            "fix": (
                "Check the Database Report for modules missing from the target. If the "
                f"column is genuinely gone, remove {column} from the mapping (and from "
                "the defaults library if it was added there)."
            ),
            "column": column, "constraint": None, "table": table, "raw": text,
        }

    match = _CHECK.search(text)
    if match:
        table = table or match.group("table")
        constraint = constraint or match.group("constraint")
        return {
            "kind": "check-constraint",
            "title": f"{table} rejected a row: {constraint}",
            "detail": (
                "The target version enforces a rule the source's data does not satisfy "
                "- typically a value that was free text in the old version and is now "
                "restricted to a fixed set."
            ),
            "fix": (
                f"This needs a transformation for {table} in src/transformations/ to "
                "convert the old values to ones the new version accepts. Look up the "
                f"constraint {constraint} in the target to see exactly what it allows."
            ),
            "column": None, "constraint": constraint, "table": table, "raw": text,
        }

    match = _UNIQUE.search(text)
    if match:
        constraint = constraint or match.group("constraint")
        key = _KEY_DETAIL.search(text)
        columns = key.group("columns") if key else None
        return {
            "kind": "duplicate",
            "title": f"{table or 'the table'} already has this row: {constraint}",
            "detail": (
                f"A source row was inserted as new, but the target already holds one "
                f"with the same {columns or 'key'}. The target came from the template, "
                "so its own rows are already there - they have to be recognised rather "
                "than inserted again."
            ),
            "fix": (
                f"Set matching criteria for this table to {columns or 'its natural key'} "
                "so existing rows are matched instead of re-inserted."
            ),
            "column": columns, "constraint": constraint, "table": table, "raw": text,
        }

    match = _FK.search(text)
    if match:
        table = table or match.group("table")
        constraint = constraint or match.group("constraint")
        return {
            "kind": "foreign-key",
            "title": f"{table} points at a row that is not there: {constraint}",
            "detail": (
                "A foreign key still holds an id from the source database, or the "
                "parent table has not been migrated yet."
            ),
            "fix": (
                "Migrate the parent table first - the run orders parents before "
                "children, but a parent that failed or is skipped leaves its children "
                "with nothing to point at."
            ),
            "column": None, "constraint": constraint, "table": table, "raw": text,
        }

    if _JSON.search(text):
        return {
            "kind": "json-shape",
            "title": f"{table or 'A column'} expected JSON and got plain text",
            "detail": (
                "Odoo 16 stores translated fields as jsonb keyed by language, so a "
                "value like 'Access' has to arrive as {\"en_US\": \"Access\"}."
            ),
            "fix": (
                "This is handled automatically by the type coercion; seeing it means a "
                "value reached the insert without going through it. Report it."
            ),
            "column": column, "constraint": None, "table": table, "raw": text,
        }

    match = _ARGUMENT.search(text)
    if match:
        return {
            "kind": "type-mismatch",
            "title": f"{table or 'A column'} got a {match.group('got')} where a {match.group('expected')} was expected",
            "detail": (
                f"The value {match.group('value')} does not fit the target column's "
                "type. Postgres names the argument position rather than the column, so "
                f"count to column {match.group('position')} of the insert to find it."
            ),
            "fix": (
                "Lossless conversions are handled by the type coercion. If this one is "
                "not, it needs a transformation."
            ),
            "column": None, "constraint": None, "table": table, "raw": text,
        }

    return {
        "kind": "other",
        "title": head[:140] or "Migration failed",
        "detail": "",
        "fix": "",
        "column": column, "constraint": constraint, "table": table, "raw": text,
    }
