"""Records the client's data uses must be usable: unarchive them (a Finalize step).

Tables the migration does not copy (lookup / system: currencies, countries, units...)
keep the template's state - including `active`. The client's invoices in USD then point
at a currency that is archived in the new database: Odoo hides it from every list and
the client cannot pick it again. So: every row of a NOT migrated table (no row with
x_legacy_id) that a migrated row points to through a foreign key, and that is archived
(active = false), is made active. Only what is in use; never a migrated table (its
`active` came from the source); never Odoo's own ir_* tables (views, actions, crons).
"""

from typing import Dict


async def unarchive_in_use(target_db, dry_run: bool = False) -> Dict[str, int]:
    fks = await target_db.fetch("""
        SELECT c.conrelid::regclass::text AS tbl, a.attname AS col,
               c.confrelid::regclass::text AS ref
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
        WHERE c.contype = 'f' AND array_length(c.conkey, 1) = 1
          AND c.connamespace = 'public'::regnamespace""")
    has = {}

    async def columns(table):
        if table not in has:
            has[table] = {r["column_name"] for r in await target_db.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = $1", table)}
        return has[table]

    migrated = {}

    async def is_migrated(table):
        if table not in migrated:
            migrated[table] = "x_legacy_id" in await columns(table) and bool(
                await target_db.fetchval(
                    f'SELECT 1 FROM "{table}" WHERE x_legacy_id IS NOT NULL LIMIT 1'))
        return migrated[table]

    out: Dict[str, int] = {}
    for fk in fks:
        tbl, col, ref = fk["tbl"].strip('"'), fk["col"], fk["ref"].strip('"')
        if ref.startswith("ir_") or col in ("create_uid", "write_uid"):
            continue
        if "active" not in await columns(ref) or await is_migrated(ref):
            continue
        if "x_legacy_id" not in await columns(tbl):
            continue
        ids = f'SELECT DISTINCT "{col}" FROM "{tbl}" WHERE x_legacy_id IS NOT NULL'
        where = f'active IS NOT TRUE AND id IN ({ids})'
        n = await target_db.fetchval(f'SELECT count(*) FROM "{ref}" WHERE {where}')
        if n and not dry_run:
            await target_db.execute(f'UPDATE "{ref}" SET active = true WHERE {where}')
        if n:
            out[ref] = out.get(ref, 0) + n
    return out
