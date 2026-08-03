"""Does a migrated row still point at the same thing it pointed at in the source?

Counting rows proves they arrived. It says nothing about what their foreign keys mean.

The ids of a table the migration never touches are not stable across versions. Between
Odoo 12 and 16, `res_country_state` grew from 709 rows to 1667, and 76 of the ids that
exist in both name a *different* state: v16 inserted three Papua provinces at 637-639
and every Indonesian state after them slid along, so id 640 was Sulawesi Tengah and is
now Riau. A partner carried across with `state_id = 640` is silently in the wrong
country. Nothing raises, no constraint is violated, and a row-count verification passes.

So the comparison has to be made on something that means the same thing in both
databases - the parent's own natural key:

    source:  partner 41 -> res_country_state 640 -> code 'ST'
    target:  partner 41 -> res_country_state 640 -> code 'RI'    <- mismatch

`x_legacy_id` says which target row each source row became, so the two sides can be
lined up per row. The parent's key column is discovered, not configured: `code` if it
has one, else `login`, `key` or `name`.

This is a check, not a repair. What it finds needs a decision - remap the column, map
the parent table too, or accept it - and that decision is the operator's.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

#: Columns that identify a row independently of its id, best first. `code` beats `name`
#: because names are translated and were moved to jsonb in v16.
NATURAL_KEYS = ("code", "login", "key", "name")

#: Bookkeeping columns that are never worth comparing through.
IGNORED_FK_COLUMNS = {"create_uid", "write_uid"}


@dataclass
class RefVerdict:
    """One foreign key column, checked."""

    table: str
    column: str
    parent_table: str
    key_column: Optional[str] = None
    checked: int = 0
    mismatched: int = 0
    unresolved: int = 0          # points at a parent row the target does not have
    examples: List[Dict[str, Any]] = field(default_factory=list)
    note: Optional[str] = None
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.mismatched == 0 and self.unresolved == 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "table": self.table,
            "column": self.column,
            "parent_table": self.parent_table,
            "key_column": self.key_column,
            "checked": self.checked,
            "mismatched": self.mismatched,
            "unresolved": self.unresolved,
            "examples": self.examples[:5],
            "note": self.note,
            "error": self.error,
            "ok": self.ok,
        }


async def _columns(db, table: str) -> set:
    rows = await db.fetch(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
        """,
        table,
    )
    return {r["column_name"] for r in rows}


async def foreign_keys(db, table: str) -> List[Dict[str, str]]:
    """Single-column foreign keys of `table`: which column points at which table."""
    rows = await db.fetch(
        """
        SELECT kcu.column_name AS column, ccu.table_name AS parent
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON kcu.constraint_name = tc.constraint_name
        JOIN information_schema.constraint_column_usage ccu
          ON ccu.constraint_name = tc.constraint_name
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND tc.table_schema = 'public'
          AND tc.table_name = $1
        """,
        table,
    )
    return [
        {"column": r["column"], "parent": r["parent"]}
        for r in rows
        if r["column"] not in IGNORED_FK_COLUMNS
    ]


async def _natural_key(source_db, target_db, parent: str) -> Optional[str]:
    """A column that identifies a parent row in both databases."""
    shared = await _columns(source_db, parent) & await _columns(target_db, parent)
    for candidate in NATURAL_KEYS:
        if candidate in shared:
            return candidate
    return None


async def verify_reference(
    source_db, target_db, table: str, column: str, parent: str, sample: int = 5
) -> RefVerdict:
    """Compare what `table.column` points at, by the parent's natural key."""
    verdict = RefVerdict(table=table, column=column, parent_table=parent)
    try:
        key = await _natural_key(source_db, target_db, parent)
        if key is None:
            verdict.note = (
                f"{parent} has no column that identifies a row without its id "
                f"({', '.join(NATURAL_KEYS)}), so there is nothing to compare against"
            )
            return verdict
        verdict.key_column = key

        target_rows = await target_db.fetch(
            f'''
            SELECT c.x_legacy_id AS legacy, p."{key}" AS k
            FROM "{table}" c
            LEFT JOIN "{parent}" p ON p.id = c."{column}"
            WHERE c.x_legacy_id IS NOT NULL AND c."{column}" IS NOT NULL
            '''
        )
        if not target_rows:
            verdict.note = "no migrated row in the target sets this column"
            return verdict

        source_rows = await source_db.fetch(
            f'''
            SELECT c.id AS legacy, p."{key}" AS k
            FROM "{table}" c
            JOIN "{parent}" p ON p.id = c."{column}"
            WHERE c."{column}" IS NOT NULL
            '''
        )
        source_key = {r["legacy"]: r["k"] for r in source_rows}

        for row in target_rows:
            legacy = row["legacy"]
            if legacy not in source_key:
                continue  # the source row is gone, or the column was set by a default
            verdict.checked += 1
            if row["k"] is None:
                # The join found no parent row: the id points at nothing in the target.
                verdict.unresolved += 1
                if len(verdict.examples) < sample:
                    verdict.examples.append({
                        "source_row": legacy,
                        "source": _text(source_key[legacy]),
                        "target": None,
                    })
                continue
            if _text(row["k"]) != _text(source_key[legacy]):
                verdict.mismatched += 1
                if len(verdict.examples) < sample:
                    verdict.examples.append({
                        "source_row": legacy,
                        "source": _text(source_key[legacy]),
                        "target": _text(row["k"]),
                    })
    except Exception as e:  # noqa: BLE001 - one unreadable FK must not stop the report
        verdict.error = str(e)
    return verdict


def _text(value: Any) -> Optional[str]:
    """Compare v12 varchar against v16 jsonb translations on equal terms."""
    if value is None:
        return None
    if isinstance(value, dict):
        return str(value.get("en_US") or next(iter(value.values()), ""))
    text = str(value)
    if text.startswith('{"') and '"' in text:
        import json
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return str(parsed.get("en_US") or next(iter(parsed.values()), ""))
        except ValueError:
            pass
    return text


async def verify_table_references(
    source_db, target_db, table: str
) -> List[RefVerdict]:
    """Every foreign key of one table, checked by the parent's natural key."""
    if "x_legacy_id" not in await _columns(target_db, table):
        return []
    shared_parents = await _columns(source_db, table)
    verdicts = []
    for fk in await foreign_keys(target_db, table):
        if fk["column"] not in shared_parents:
            continue  # the source has no such column, so nothing to compare
        verdicts.append(
            await verify_reference(source_db, target_db, table, fk["column"], fk["parent"])
        )
    return verdicts


def summarise(verdicts: List[RefVerdict]) -> Dict[str, Any]:
    problems = [v for v in verdicts if not v.ok and v.error is None]
    return {
        "references_checked": len(verdicts),
        "rows_checked": sum(v.checked for v in verdicts),
        "mismatched": sum(v.mismatched for v in verdicts),
        "unresolved": sum(v.unresolved for v in verdicts),
        "problems": [v.to_dict() for v in problems],
        "clean": [v.to_dict() for v in verdicts if v.ok and v.checked],
        "skipped": [v.to_dict() for v in verdicts if v.note and not v.checked],
    }
