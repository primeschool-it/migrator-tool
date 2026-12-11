"""New rows keep their source id when the target does not use it.

The first full 16->20 run gave sale orders 1-20 the ids 47-66 (each rolled-back dry run
used up ids). Requires a reachable PostgreSQL superuser; skips otherwise.
"""

import pytest

from src.services.database import DatabaseService
from src.services.migration_service import MigrationService
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

SRC_DB, TGT_DB = "migrator_it_ids_source", "migrator_it_ids_target"
SOURCE = """
    CREATE TABLE sale_order (id serial PRIMARY KEY, name text);
    INSERT INTO sale_order VALUES (1,'S1'), (2,'S2'), (4,'S4');            -- 3 deleted
    CREATE TABLE res_partner (id serial PRIMARY KEY, name text);
    INSERT INTO res_partner VALUES (1,'Acme'), (2,'Globex'), (6,'Initech');
"""
TARGET = """
    CREATE TABLE sale_order (id serial PRIMARY KEY, name text, x_legacy_id int);
    SELECT setval('sale_order_id_seq', 46);           -- used up by earlier dry runs
    CREATE TABLE res_partner (id serial PRIMARY KEY, name text, x_legacy_id int);
    INSERT INTO res_partner (name) VALUES ('Tpl A'), ('Tpl B');           -- ids 1, 2 taken
"""


async def _go():
    c = await _conn()
    for db in (SRC_DB, TGT_DB):
        await c.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{db}"')
    await c.close()
    s = await _conn(SRC_DB); await s.execute(SOURCE); await s.close()
    t = await _conn(TGT_DB); await t.execute(TARGET); await t.close()
    src, tgt = DatabaseService(_url(SRC_DB)), DatabaseService(_url(TGT_DB))
    await src.connect(); await tgt.connect()
    try:
        e, stats = MigrationService(), {}
        for table in ("sale_order", "res_partner"):
            stats[table] = await e.migrate_table(
                source_db=src, target_db=tgt, source_table=table, target_table=table,
                column_sources={"name": "name"}, defaults={}, id_mapping={},
                matching_columns=[])
        orders = {r["name"]: r["id"] for r in await tgt.fetch("SELECT id, name FROM sale_order")}
        partners = {r["name"]: r["id"] for r in await tgt.fetch("SELECT id, name FROM res_partner")}
        # the counter is past every id: a row Odoo creates next does not collide
        nxt = await tgt.fetchval("INSERT INTO res_partner (name) VALUES ('new') RETURNING id")
        return stats, orders, partners, nxt
    finally:
        await src.disconnect(); await tgt.disconnect()
        c = await _conn()
        for db in (SRC_DB, TGT_DB):
            await c.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        await c.close()


@pytest.fixture(scope="module")
def result():
    return _run(_go())


def test_empty_table_keeps_the_source_ids_gaps_included(result):
    _stats, orders, _p, _n = result
    assert orders == {"S1": 1, "S2": 2, "S4": 4}


def test_taken_ids_get_new_ones_free_ids_are_kept(result):
    stats, _o, partners, nxt = result
    assert partners["Initech"] == 6                       # free: kept
    assert {partners["Acme"], partners["Globex"]} == {7, 8}  # 1, 2 are the template's
    assert (stats["res_partner"].ids_kept, stats["res_partner"].ids_new) == (1, 2)
    assert nxt == 9
