"""15 -> 16: account_type replaces the account type records (src/knowledge/v15_to_v16/account.py).

Odoo's own types map by xmlid; a custom type (no xmlid) by its kind, then its group -
not all to 'off_balance'. Requires PostgreSQL; skips otherwise.
"""

import pytest

from src.knowledge.v15_to_v16.account import fill_account_type
from src.services.database import DatabaseService
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

DB = "migrator_it_account_type_v16"

V15 = """
    CREATE TABLE ir_model_data (id serial PRIMARY KEY, module text, name text, model text, res_id int);
    CREATE TABLE account_account_type (id serial PRIMARY KEY, name text, type varchar,
        internal_group varchar, include_initial_balance bool);
    CREATE TABLE account_account (id serial PRIMARY KEY, code varchar, user_type_id int NOT NULL,
        internal_group varchar);
    CREATE TABLE account_account_template (id serial PRIMARY KEY, code varchar, user_type_id int);
    INSERT INTO account_account_type VALUES
        (1, 'Receivable', 'receivable', 'asset', true),
        (2, 'Expenses', 'other', 'expense', false),
        (3, 'Current Earnings', 'other', 'equity', true),
        (4, 'My payables', 'payable', 'liability', true),     -- custom
        (5, 'My costs', 'other', 'expense', false),           -- custom
        (6, 'Odd', 'other', NULL, false);                     -- custom, no group
    INSERT INTO ir_model_data (module, name, model, res_id) VALUES
        ('account', 'data_account_type_receivable', 'account.account.type', 1),
        ('account', 'data_account_type_expenses', 'account.account.type', 2),
        ('account', 'data_unaffected_earnings', 'account.account.type', 3);
    INSERT INTO account_account (code, user_type_id) VALUES
        ('1100', 1), ('6000', 2), ('9990', 3), ('2101', 4), ('6100', 5), ('0000', 6);
    INSERT INTO account_account_template (code, user_type_id) VALUES ('1100', 1);
"""


@pytest.fixture(scope="module")
def accounts():
    async def scenario():
        c = await _conn()
        await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{DB}"')
        await c.close()
        s = await _conn(DB)
        await s.execute(V15)
        await s.close()
        db = DatabaseService(_url(DB))
        await db.connect()
        try:
            await fill_account_type(db, "account_account")
            await fill_account_type(db, "account_account")          # again: nothing changes
            await fill_account_type(db, "account_account_template")
            rows = await db.fetch("SELECT code, account_type, include_initial_balance, "
                                  "internal_group FROM account_account")
            tmpl = await db.fetchval("SELECT account_type FROM account_account_template")
            return {r["code"]: tuple(r.values())[1:] for r in rows}, tmpl
        finally:
            await db.disconnect()
            c = await _conn()
            await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
            await c.close()

    return _run(scenario())


def test_odoo_types_map_by_xmlid(accounts):
    got, _ = accounts
    assert got["1100"] == ("asset_receivable", True, "asset")
    assert got["6000"] == ("expense", False, "expense")
    assert got["9990"] == ("equity_unaffected", True, "equity")


def test_custom_types_keep_their_kind(accounts):
    got, _ = accounts
    assert got["2101"][0] == "liability_payable"     # by kind
    assert got["6100"][0] == "expense"               # by group, not off_balance
    assert got["0000"][0] == "off_balance"           # nothing to go by
    assert got["0000"][2] == "off_balance"


def test_templates_get_account_type_too(accounts):
    assert accounts[1] == "asset_receivable"


def test_data_from_before_13_without_internal_group():
    """A type table as v10 left it (no internal_group): the kind and the xmlid still answer."""
    db_name = DB + "_old"

    async def scenario():
        c = await _conn()
        await c.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{db_name}"')
        await c.close()
        s = await _conn(db_name)
        await s.execute("""
            CREATE TABLE ir_model_data (id serial PRIMARY KEY, module text, name text, model text, res_id int);
            CREATE TABLE account_account_type (id serial PRIMARY KEY, type varchar,
                include_initial_balance bool);
            CREATE TABLE account_account (id serial PRIMARY KEY, code varchar, user_type_id int);
            INSERT INTO account_account_type VALUES (1, 'other', false), (2, 'payable', true);
            INSERT INTO ir_model_data (module, name, model, res_id)
                VALUES ('account', 'data_account_type_expenses', 'account.account.type', 1);
            INSERT INTO account_account (code, user_type_id) VALUES ('6000', 1), ('2100', 2);""")
        await s.close()
        db = DatabaseService(_url(db_name))
        await db.connect()
        try:
            await fill_account_type(db, "account_account")
            return {r["code"]: (r["account_type"], r["include_initial_balance"], r["internal_group"])
                    for r in await db.fetch("SELECT * FROM account_account")}
        finally:
            await db.disconnect()
            c = await _conn()
            await c.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
            await c.close()

    got = _run(scenario())
    assert got["6000"] == ("expense", False, "expense")
    assert got["2100"] == ("liability_payable", True, "liability")
