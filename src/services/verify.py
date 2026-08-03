"""Did the source's data actually arrive in the target?

A run that reports "loaded 47 tables, inserted 3678" has said nothing about whether
the *right* rows are there. Rows can go missing quietly: a table whose match key
collapses many source rows onto one target row, an insert batch that failed after a
constraint was dropped, a table that was skipped by mistake. None of that raises.

The check is arithmetic, not opinion. `x_legacy_id` records which source row each
target row came from, so for any table that has it:

    rows in source  vs  distinct x_legacy_id in target

Anything below par names rows the operator asked to migrate that are not there.

M2M tables have no `x_legacy_id`, so they can only be compared by row count, and the
target legitimately holds the template's own links as well - the count is reported as
indicative and labelled as such rather than being silently treated as a shortfall.

Nothing here is specific to a database or a version pair: it reads counts.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class TableVerdict:
    table: str
    source_table: Optional[str]
    source_rows: int = 0
    migrated_rows: int = 0        # distinct x_legacy_id present in the target
    target_rows: int = 0          # everything, template rows included
    missing: int = 0
    exact: bool = True            # False when x_legacy_id is unavailable (M2M)
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.missing <= 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "table": self.table,
            "source_table": self.source_table,
            "source_rows": self.source_rows,
            "migrated_rows": self.migrated_rows,
            "target_rows": self.target_rows,
            "missing": self.missing,
            "exact": self.exact,
            "ok": self.ok,
            "error": self.error,
        }


@dataclass
class VerifyReport:
    checked: List[TableVerdict] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        incomplete = [v for v in self.checked if not v.ok]
        return {
            "tables_checked": len(self.checked),
            "tables_complete": sum(1 for v in self.checked if v.ok),
            "tables_incomplete": len(incomplete),
            "source_rows": sum(v.source_rows for v in self.checked),
            "migrated_rows": sum(v.migrated_rows for v in self.checked),
            "missing_rows": sum(max(v.missing, 0) for v in self.checked),
            "incomplete": [v.to_dict() for v in incomplete],
            "complete": [v.to_dict() for v in self.checked if v.ok],
        }


async def _count(db, sql: str) -> int:
    row = await db.fetchrow(sql)
    return int(row["n"]) if row else 0


async def _is_stamped(db, table: str) -> bool:
    """Can this table's migrated rows be counted exactly?

    Only if it has **both** `x_legacy_id` and `id`. Prepare adds x_legacy_id to link
    tables too, but `migrate_table` only stamps rows of tables that have an `id`, so
    the column being present says nothing on its own - counting stamps on a link table
    returns zero however many links were migrated.
    """
    rows = await db.fetch(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
          AND column_name IN ('x_legacy_id', 'id')
        """,
        table,
    )
    present = {r["column_name"] for r in rows}
    return {"x_legacy_id", "id"} <= present


async def verify_table(source_db, target_db, target_table: str, source_table: str) -> TableVerdict:
    """Compare one table's source rows against what carries its stamp in the target."""
    verdict = TableVerdict(table=target_table, source_table=source_table)
    try:
        verdict.source_rows = await _count(
            source_db, f'SELECT count(*) AS n FROM "{source_table}"'
        )
        verdict.target_rows = await _count(
            target_db, f'SELECT count(*) AS n FROM "{target_table}"'
        )

        if await _is_stamped(target_db, target_table):
            verdict.migrated_rows = await _count(
                target_db,
                f'SELECT count(DISTINCT x_legacy_id) AS n FROM "{target_table}" '
                "WHERE x_legacy_id IS NOT NULL",
            )
            verdict.missing = verdict.source_rows - verdict.migrated_rows
        else:
            # No stamp to count - a link table, or one prepare never reached. The
            # target holds the template's own rows too, so a target count at or above
            # the source's is the most that can honestly be said.
            verdict.exact = False
            verdict.migrated_rows = verdict.target_rows
            verdict.missing = max(verdict.source_rows - verdict.target_rows, 0)
    except Exception as e:  # noqa: BLE001 - one unreadable table must not stop the report
        verdict.error = str(e)
    return verdict
