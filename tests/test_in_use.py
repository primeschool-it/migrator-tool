"""Finalize unarchives the records migrated data uses (src/services/in_use.py).

Currencies are not migrated (system / lookup): the target keeps the template's archived
USD although the client's invoices are in USD. Requires PostgreSQL; skips otherwise.
"""

import pytest

from src.services.database import DatabaseService
from src.services.in_use import unarchive_in_use
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

DB = "migrator_it_in_use"


def test_used_archived_lookup_rows_become_active_others_do_not():
    async def scenario():
        c = await _conn()
        await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{DB}"')
        await c.close()
        s = await _conn(DB)
        await s.execute("""
            CREATE TABLE res_currency (id int PRIMARY KEY, name text, active bool);
            INSERT INTO res_currency VALUES (1, 'EUR', true), (2, 'USD', false), (3, 'INR', false);
            CREATE TABLE ir_ui_view (id int PRIMARY KEY, active bool, x_legacy_id int);
            INSERT INTO ir_ui_view VALUES (9, false, NULL);
            CREATE TABLE res_partner (id int PRIMARY KEY, active bool, x_legacy_id int);
            INSERT INTO res_partner VALUES (5, false, 50);              -- migrated: its own state
            CREATE TABLE account_move (id int PRIMARY KEY, x_legacy_id int,
                currency_id int REFERENCES res_currency, partner_id int REFERENCES res_partner,
                view_id int REFERENCES ir_ui_view);
            INSERT INTO account_move VALUES (1, 10, 2, 5, 9),           -- migrated, in USD
                                            (2, NULL, 3, NULL, NULL);   -- template's, in INR
        """)
        await s.close()
        db = DatabaseService(_url(DB))
        await db.connect()
        try:
            dry = await unarchive_in_use(db, dry_run=True)
            real = await unarchive_in_use(db)
            again = await unarchive_in_use(db)
            state = {r["name"]: r["active"] for r in await db.fetch("SELECT * FROM res_currency")}
            other = (await db.fetchval("SELECT active FROM res_partner"),
                     await db.fetchval("SELECT active FROM ir_ui_view"))
            return dry, real, again, state, other
        finally:
            await db.disconnect()
            c = await _conn()
            await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
            await c.close()

    dry, real, again, state, other = _run(scenario())
    assert dry == real == {"res_currency": 1} and again == {}
    assert state == {"EUR": True, "USD": True, "INR": False}
    assert other == (False, False)      # a migrated table, an ir_* table: untouched
