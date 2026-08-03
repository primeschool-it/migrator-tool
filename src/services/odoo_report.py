"""What is actually in these two Odoo databases, side by side.

The migration only works if the target has the modules the source's data belongs to.
A v12 database with `sale` installed, copied into a v16 template without it, has
nowhere to put `sale_order` - and the failure shows up late, as an unmapped table or a
missing column, rather than as the one-line answer it should be: *`sale` is installed
in the source and not in the target*.

Everything here is read-only and comes from the databases themselves - `ir_module_module`
for the module lists, `pg_class.reltuples` for row counts. Nothing is written and no Odoo
needs to be running.
"""

from typing import Any, Dict, List, Optional

# Modules Odoo installs into every database. Listing them as "missing" would bury the
# handful of module differences that actually matter under noise.
UNIVERSAL_MODULES = {"base", "web", "base_setup"}


async def installed_modules(db) -> List[Dict[str, str]]:
    """Modules marked installed/to upgrade, straight from ir_module_module."""
    rows = await db.fetch(
        """
        SELECT name, latest_version, state
        FROM ir_module_module
        WHERE state IN ('installed', 'to upgrade', 'to install')
        ORDER BY name
        """
    )
    return [
        {"name": r["name"], "version": r["latest_version"] or "", "state": r["state"]}
        for r in rows
    ]


async def database_size(db) -> str:
    """Human-readable on-disk size of the database currently connected to."""
    row = await db.fetchrow("SELECT pg_size_pretty(pg_database_size(current_database())) AS size")
    return row["size"] if row else "unknown"


async def row_counts(db, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """Every table by estimated row count, biggest first. `limit` truncates.

    `reltuples` is the planner's estimate, not a `count(*)`: exact counts over a few
    hundred tables would mean a sequential scan of the whole database every time this
    page loads. Estimates are accurate enough to compare source and target, and are
    labelled as estimates in the UI. Freshly restored databases read -1 until analyzed.

    The full list is returned by default. It is one index scan of pg_class either way,
    and "the 8 biggest tables" answers a question nobody asked - the operator wants to
    find *their* table, which is usually not in the top eight.
    """
    sql = """
        SELECT c.relname AS table_name,
               GREATEST(c.reltuples, 0)::bigint AS rows
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r'
        ORDER BY c.reltuples DESC, c.relname
    """
    if limit is None:
        rows = await db.fetch(sql)
    else:
        rows = await db.fetch(sql + " LIMIT $1", limit)
    return [{"table": r["table_name"], "rows": int(r["rows"])} for r in rows]


async def total_rows(db) -> int:
    """Estimated total rows across the public schema."""
    row = await db.fetchrow(
        """
        SELECT COALESCE(SUM(GREATEST(c.reltuples, 0)), 0)::bigint AS total
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r'
        """
    )
    return int(row["total"]) if row else 0


async def summarise(db, label: str, version: str) -> Dict[str, Any]:
    """One database's numbers. Raises nothing - a failure is reported as `error`."""
    try:
        modules = await installed_modules(db)
        tables = await db.get_tables()
        return {
            "label": label,
            "version": version,
            "size": await database_size(db),
            "tables": len(tables),
            "modules": modules,
            "module_count": len(modules),
            "total_rows": await total_rows(db),
            "biggest_tables": await row_counts(db),
            "error": None,
        }
    except Exception as e:  # noqa: BLE001 - the report degrades rather than 500s
        return {
            "label": label, "version": version, "error": str(e),
            "modules": [], "module_count": 0, "tables": 0,
            "size": None, "total_rows": 0, "biggest_tables": [],
        }


def compare_modules(source: Dict[str, Any], target: Dict[str, Any]) -> Dict[str, Any]:
    """Which modules exist on one side and not the other.

    `missing_in_target` is the actionable list: the source has data belonging to these
    modules and the target has nowhere to put it. Install them in the template, recreate
    the target, and re-map. `extra_in_target` is usually harmless - a newer Odoo splits
    and renames modules - but it is worth showing so a rename is not read as a loss.
    """
    src = {m["name"] for m in source.get("modules", [])} - UNIVERSAL_MODULES
    tgt = {m["name"] for m in target.get("modules", [])} - UNIVERSAL_MODULES
    return {
        "missing_in_target": sorted(src - tgt),
        "extra_in_target": sorted(tgt - src),
        "common": len(src & tgt),
    }
