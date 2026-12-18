"""Which unported OpenUpgrade procedures matter for this data (services/knowledge_relevance).

A fake OpenUpgrade clone with one script; a database where only some driving tables have
rows. Requires PostgreSQL for the counting part; the parsing part runs anywhere.
"""

import pathlib

import pytest

from src.knowledge import Knowledge
from src.services.database import DatabaseService
from src.services.knowledge_relevance import function_tables, relevance, script_path
from tests.test_integration_migration_run import _available, _conn, _run, _url

SCRIPT = '''
from openupgradelib import openupgrade

def _helper(env):
    openupgrade.logged_query(env.cr, "UPDATE account_payment SET x = 1")

def fill_payments(env):
    _helper(env)

def move_stock(env):
    openupgrade.logged_query(env.cr, """
        INSERT INTO stock_move_line (a)
        SELECT sm.a FROM stock_move sm JOIN product_product pp ON pp.id = sm.product_id""")

def fix_views(env):
    openupgrade.logged_query(env.cr, "UPDATE ir_ui_view SET active = true")

def by_orm(env):
    env["sale.order"].search([])

def nothing_readable(env):
    pass
'''

DB = "migrator_it_relevance"


@pytest.fixture()
def clone(tmp_path):
    d = tmp_path / "15.0" / "openupgrade_scripts" / "scripts" / "account" / "15.0.1.2"
    d.mkdir(parents=True)
    (d / "pre-migration.py").write_text(SCRIPT)
    return tmp_path


def test_reads_driving_tables_not_lookups(clone):
    p = script_path("15.0", "account", "15.0.1.2/pre-migration.py", clone)
    assert p is not None
    assert function_tables(p, "fill_payments") == {"account_payment"}     # through _helper
    assert function_tables(p, "move_stock") == {"stock_move"}              # not the JOIN / INTO
    assert function_tables(p, "by_orm") == {"sale_order"}
    assert function_tables(p, "nothing_readable") == set()


@pytest.mark.skipif(not _run(_available()), reason="needs a reachable PostgreSQL superuser")
def test_only_procedures_on_tables_with_rows_are_needed(clone):
    async def scenario():
        c = await _conn()
        await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{DB}"')
        await c.close()
        s = await _conn(DB)
        await s.execute("""
            CREATE TABLE account_payment (id int, x int); INSERT INTO account_payment VALUES (1, 0);
            CREATE TABLE stock_move (id int, a int);                  -- empty
            CREATE TABLE ir_ui_view (id int, active bool); INSERT INTO ir_ui_view VALUES (1, false);
            CREATE TABLE sale_order (id int); INSERT INTO sale_order VALUES (1), (2);""")
        await s.close()
        db = DatabaseService(_url(DB))
        await db.connect()
        try:
            k = Knowledge(module="account", notes=[
                "15.0.1.2/pre-migration.py: not ported - fill_payments, move_stock, fix_views, "
                "by_orm, nothing_readable, already_done"])
            done = Knowledge(module="account", ports=["already_done"])
            return await relevance(db, [k, done], {"account"}, "15.0", clone,
                                   not_copied={"sale_order"})
        finally:
            await db.disconnect()

    r = _run(scenario())
    assert r["needed"] == {"account": {"fill_payments": {"account_payment": 1}}}
    assert sorted(r["skipped"]) == ["account.by_orm", "account.fix_views", "account.move_stock"]
    assert r["unknown"] == ["account.nothing_readable"]
