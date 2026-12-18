"""15 -> 16: analytic account + tags become analytic_distribution json
(src/knowledge/v15_to_v16/analytic.py fill_analytic_distribution). Requires PostgreSQL."""

import json

import pytest

from src.knowledge.v15_to_v16.analytic import fill_analytic_distribution
from src.services.database import DatabaseService
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

DB = "migrator_it_analytic_distribution"


def test_account_and_tags_add_up_per_account():
    async def scenario():
        c = await _conn()
        await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{DB}"')
        await c.close()
        s = await _conn(DB)
        await s.execute("""
            CREATE TABLE account_analytic_tag (id int PRIMARY KEY, active_analytic_distribution bool);
            INSERT INTO account_analytic_tag VALUES (1, true), (2, false);
            CREATE TABLE account_analytic_distribution (id serial, tag_id int, account_id int,
                percentage float);
            INSERT INTO account_analytic_distribution (tag_id, account_id, percentage)
                VALUES (1, 7, 50), (1, 8, 50), (2, 9, 100);
            CREATE TABLE account_move_line (id int PRIMARY KEY, analytic_account_id int);
            INSERT INTO account_move_line VALUES (1, 7), (2, NULL), (3, NULL), (4, 5);
            CREATE TABLE account_analytic_tag_account_move_line_rel (account_move_line_id int,
                account_analytic_tag_id int);
            INSERT INTO account_analytic_tag_account_move_line_rel VALUES (1, 1), (3, 2);""")
        await s.close()
        db = DatabaseService(_url(DB))
        await db.connect()
        try:
            for _ in range(2):
                await fill_analytic_distribution(
                    db, "account_move_line", "account_analytic_tag_account_move_line_rel",
                    "account_move_line_id")
            return {r["id"]: (json.loads(r["d"]) if r["d"] else None) for r in await db.fetch(
                "SELECT id, analytic_distribution::text AS d FROM account_move_line")}
        finally:
            await db.disconnect()
            c = await _conn()
            await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
            await c.close()

    got = _run(scenario())
    assert got[1] == {"7": 150.0, "8": 50.0}     # account 7 (100) + tag's 7 (50)
    assert got[2] is None                          # nothing analytic
    assert got[3] is None                          # tag without an active distribution
    assert got[4] == {"5": 100.0}
