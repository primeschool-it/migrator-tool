"""Foreign key remapping.

Migrated rows are inserted with fresh target ids (the target already holds the
template's rows, and primary keys are project-specific, so source ids cannot be
preserved). Each migrated row records where it came from in x_legacy_id.

A child row copied from the source still carries the *source's* parent ids in
its FK columns. This module rewrites those to the parent's new target ids, using
the parent's {x_legacy_id -> id} map.

The critical rule: only rows that were themselves migrated may be remapped.
A template-origin row's FK column already holds a valid target id, and that id
can easily collide with some source row's legacy id - rewriting it would
silently re-point a template record at the wrong parent. `x_legacy_id IS NOT
NULL` is what separates the two, which is why it must never be seeded onto
template rows (see PrepareDatabaseService.create_legacy_id_columns).
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from src.services.fk_graph import fetch_foreign_keys, fks_referencing


@dataclass
class FKRemapInfo:
    """Info about a foreign key relationship to remap."""

    child_table: str
    fk_column: str
    parent_table: str
    parent_table_legacy_col: str = "x_legacy_id"


def _quote_ident(name: str) -> str:
    """Quote a SQL identifier. Names come from the catalog, but they are still
    interpolated into SQL, so quote them properly rather than trusting them."""
    return '"' + name.replace('"', '""') + '"'


class FKRemapper:
    """Remap foreign key columns after a parent table has been migrated.

    Usage:
        remapper = FKRemapper(target_db)
        await remapper.discover_and_remap_fks('account_account')
    """

    def __init__(self, db):
        self.db = db

    async def get_fk_constraints(self, child_table: str) -> List[Dict[str, Any]]:
        """Get all FK constraints for a table."""
        query = """
            SELECT
                tc.constraint_name,
                kcu.column_name,
                ccu.table_name AS foreign_table_name,
                ccu.column_name AS foreign_column_name
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
                ON tc.constraint_name = kcu.constraint_name
                AND tc.table_schema = kcu.table_schema
            JOIN information_schema.constraint_column_usage AS ccu
                ON ccu.constraint_name = tc.constraint_name
                AND ccu.table_schema = tc.table_schema
            WHERE tc.constraint_type = 'FOREIGN KEY'
            AND tc.table_name = $1
        """
        return await self.db.fetch(query, child_table)

    async def _has_column(self, table: str, column: str) -> bool:
        rows = await self.db.fetch(
            """SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = $1 AND column_name = $2""",
            table,
            column,
        )
        return bool(rows)

    async def remap_fk(
        self,
        child_table: str,
        fk_column: str,
        parent_table: str,
        parent_table_legacy_col: str = "x_legacy_id",
    ) -> Dict[str, Any]:
        """Rewrite child_table.fk_column from source parent ids to target parent ids.

        Only rows with a non-NULL x_legacy_id are touched - see the module
        docstring for why that guard is load-bearing.

        Returns {'updated': int, 'unmapped': int, 'errors': [str]}.
        """
        stats: Dict[str, Any] = {"updated": 0, "unmapped": 0, "errors": []}

        try:
            if not await self._has_column(child_table, fk_column):
                stats["errors"].append(f"Column {fk_column} not found in {child_table}")
                return stats

            # Without a marker on the child we cannot tell a migrated row from a
            # template row, and remapping would corrupt template data. M2M tables
            # (no id, so x_legacy_id is never stamped) land here by design.
            if not await self._has_column(child_table, "x_legacy_id"):
                stats["errors"].append(
                    f"{child_table} has no x_legacy_id column - cannot distinguish "
                    f"migrated rows from template rows, refusing to remap"
                )
                return stats

            # Build {source_id -> new target id} from the parent.
            legacy_col = _quote_ident(parent_table_legacy_col)
            mapping_rows = await self.db.fetch(
                f"SELECT id, {legacy_col} AS legacy_id FROM {_quote_ident(parent_table)} "
                f"WHERE {legacy_col} IS NOT NULL"
            )
            if not mapping_rows:
                stats["errors"].append(
                    f"No migrated rows found in {parent_table} "
                    f"(x_legacy_id all NULL) - migrate it before remapping its children"
                )
                return stats

            old_ids = [int(r["legacy_id"]) for r in mapping_rows]
            new_ids = [int(r["id"]) for r in mapping_rows]

            child = _quote_ident(child_table)
            col = _quote_ident(fk_column)

            # Set-based, parameterised, and safe for large maps. The previous
            # implementation built a CASE arm per mapped id and inlined every
            # value into the SQL text.
            updated_rows = await self.db.fetch(
                f"""
                UPDATE {child} AS c
                SET {col} = m.new_id
                FROM (
                    SELECT unnest($1::bigint[]) AS old_id,
                           unnest($2::bigint[]) AS new_id
                ) AS m
                WHERE c.{col} = m.old_id
                  AND c.x_legacy_id IS NOT NULL
                  AND c.{col} IS DISTINCT FROM m.new_id
                RETURNING 1
                """,
                old_ids,
                new_ids,
            )
            stats["updated"] = len(updated_rows)

            # Migrated child rows still pointing at a parent id we have no
            # mapping for: the parent row was never migrated. Surfacing this
            # matters - these are the rows that will fail FK validation.
            unmapped_rows = await self.db.fetch(
                f"""
                SELECT COUNT(*) AS cnt FROM {child} AS c
                WHERE c.x_legacy_id IS NOT NULL
                  AND c.{col} IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM {_quote_ident(parent_table)} AS p
                      WHERE p.id = c.{col}
                  )
                """
            )
            stats["unmapped"] = unmapped_rows[0]["cnt"] if unmapped_rows else 0

        except Exception as e:
            stats["errors"].append(str(e))

        return stats

    async def remap_all_fks_for_table(
        self, parent_table: str, child_tables_info: List[FKRemapInfo]
    ) -> Dict[str, Dict[str, Any]]:
        """Remap an explicit list of FKs pointing at parent_table."""
        results = {}
        for info in child_tables_info:
            if info.parent_table == parent_table:
                results[f"{info.child_table}.{info.fk_column}"] = await self.remap_fk(
                    info.child_table,
                    info.fk_column,
                    info.parent_table,
                    info.parent_table_legacy_col,
                )
        return results

    async def discover_and_remap_fks(
        self, parent_table: str, fks: Optional[List] = None
    ) -> Dict[str, Dict[str, Any]]:
        """Find every FK pointing at parent_table in the catalog and remap it.

        Schema-agnostic: no table is special-cased. Pass `fks` to reuse an
        already-fetched graph instead of re-reading the catalog per table.
        """
        results: Dict[str, Dict[str, Any]] = {}
        try:
            if fks is None:
                fks = await fetch_foreign_keys(self.db)

            for fk in fks_referencing(fks, parent_table):
                results[f"{fk.child_table}.{fk.fk_column}"] = await self.remap_fk(
                    child_table=fk.child_table,
                    fk_column=fk.fk_column,
                    parent_table=parent_table,
                )
        except Exception as e:
            results["error"] = {"errors": [str(e)]}

        return results


async def remap_after_migration(
    db, migrated_table: str, related_tables: List[str] = None
) -> Dict[str, Any]:
    """Remap every FK pointing at `migrated_table`, discovered from the catalog.

    Usage:
        results = await remap_after_migration(target_db, 'account_account')
    """
    remapper = FKRemapper(db)
    return await remapper.discover_and_remap_fks(migrated_table)
