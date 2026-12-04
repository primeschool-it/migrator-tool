"""Integration test: can we actually start a new project?

Exercises the real first steps against a real PostgreSQL, with no mocks:

  1. create the target database from a template  (CREATE DATABASE ... TEMPLATE)
  2. re-run it over an existing target           (DROP ... WITH FORCE, then recreate)
  3. prepare it                                  (add x_legacy_id, unseeded, indexed)
  4. read the FK graph and derive migration order from the live catalog

This is the part that is hard to verify by reading: it needs superuser, it drops
databases, and it depends on the server's actual behaviour. If this passes, a new
project can get off the ground on this machine.

Requires a reachable PostgreSQL superuser. Skips (does not fail) if there is none,
so the unit suite still runs anywhere.

Config via env: PGHOST, PGPORT, PGSUPERUSER, PGSUPERPASS.

    pytest tests/test_integration_new_project.py -v
"""

import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncpg  # noqa: E402

from src.services.fk_graph import fetch_foreign_keys, migration_order  # noqa: E402
from src.services.migration import PrepareDatabaseService  # noqa: E402

PG_HOST = os.environ.get("PGHOST", "localhost")
PG_PORT = int(os.environ.get("PGPORT", "5432"))
PG_SUPERUSER = os.environ.get("PGSUPERUSER", "postgres")
PG_SUPERPASS = os.environ.get("PGSUPERPASS", "")

TEMPLATE_DB = "migrator_it_template"
TARGET_DB = "migrator_it_target"

# A miniature Odoo-shaped schema: a parent, a child, a grandchild, a
# self-reference, and mutual optional FKs (res_company <-> res_partner).
TEMPLATE_SCHEMA = """
    CREATE TABLE res_company (id serial PRIMARY KEY, name text, partner_id integer);
    CREATE TABLE res_partner (
        id serial PRIMARY KEY,
        name text,
        parent_id integer REFERENCES res_partner(id),
        company_id integer REFERENCES res_company(id)
    );
    ALTER TABLE res_company
        ADD CONSTRAINT res_company_partner_fk FOREIGN KEY (partner_id) REFERENCES res_partner(id);
    CREATE TABLE account_account (
        id serial PRIMARY KEY,
        code text,
        company_id integer REFERENCES res_company(id)
    );
    CREATE TABLE account_move_line (
        id serial PRIMARY KEY,
        account_id integer REFERENCES account_account(id),
        partner_id integer REFERENCES res_partner(id)
    );
    -- an m2m table: no id column
    CREATE TABLE res_groups_users_rel (gid integer, uid integer);

    INSERT INTO res_company (name) VALUES ('Template Co');
    INSERT INTO res_partner (name, company_id) VALUES ('Template Partner', 1);
    UPDATE res_company SET partner_id = 1 WHERE id = 1;
    INSERT INTO account_account (code, company_id) VALUES ('1000', 1), ('2000', 1);
"""


class FakeProject:
    """Stands in for the Project ORM row - only connection fields are used."""

    target_host = PG_HOST
    target_port = PG_PORT
    target_db = TARGET_DB
    template_db = TEMPLATE_DB
    target_user = PG_SUPERUSER
    target_password = PG_SUPERPASS
    pg_superuser = PG_SUPERUSER
    pg_superpass = PG_SUPERPASS


async def _connect(database="postgres"):
    return await asyncpg.connect(
        host=PG_HOST,
        port=PG_PORT,
        user=PG_SUPERUSER,
        password=PG_SUPERPASS or None,
        database=database,
        timeout=5,
    )


async def _postgres_available():
    try:
        conn = await _connect()
        is_super = await conn.fetchval(
            "SELECT usesuper FROM pg_user WHERE usename = current_user"
        )
        await conn.close()
        return bool(is_super)
    except Exception:
        return False


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


pytestmark = pytest.mark.skipif(
    not _run(_postgres_available()),
    reason="needs a reachable PostgreSQL superuser (set PGHOST/PGSUPERUSER/PGSUPERPASS)",
)


async def _drop_db(conn, name):
    await conn.execute(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname = $1 AND pid <> pg_backend_pid()",
        name,
    )
    await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


async def _build_template():
    """A fresh, correctly-versioned database, standing in for a clean Odoo."""
    conn = await _connect()
    await _drop_db(conn, TARGET_DB)
    await _drop_db(conn, TEMPLATE_DB)
    await conn.execute(f'CREATE DATABASE "{TEMPLATE_DB}"')
    await conn.close()

    tconn = await _connect(TEMPLATE_DB)
    await tconn.execute(TEMPLATE_SCHEMA)
    await tconn.close()


async def _teardown():
    conn = await _connect()
    await _drop_db(conn, TARGET_DB)
    await _drop_db(conn, TEMPLATE_DB)
    await conn.close()


@pytest.fixture(scope="module", autouse=True)
def template_db():
    _run(_build_template())
    yield
    _run(_teardown())


def _prep():
    return PrepareDatabaseService(FakeProject(), PG_SUPERUSER, PG_SUPERPASS)


def test_create_target_from_template():
    """Step 1: the new project's target database comes into existence."""

    async def go():
        await _prep().recreate_from_template()
        conn = await _connect(TARGET_DB)
        tables = {
            r["table_name"]
            for r in await conn.fetch(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='public' AND table_type='BASE TABLE'"
            )
        }
        # The template's data must come across - the target is a populated Odoo,
        # which is why migration is an upsert and not a fresh load.
        accounts = await conn.fetchval("SELECT count(*) FROM account_account")
        await conn.close()
        return tables, accounts

    tables, accounts = _run(go())
    assert {"res_company", "res_partner", "account_account", "account_move_line"} <= tables
    assert accounts == 2, "template rows must be present in the new target"


def test_recreate_is_idempotent_over_an_existing_target():
    """Step 2: re-running must drop and rebuild, not fail because it exists."""

    async def go():
        await _prep().recreate_from_template()
        # Hold a connection open: recreate must terminate it, not give up.
        squatter = await _connect(TARGET_DB)
        await _prep().recreate_from_template()
        try:
            await squatter.close()
        except Exception:
            pass
        conn = await _connect(TARGET_DB)
        n = await conn.fetchval("SELECT count(*) FROM account_account")
        await conn.close()
        return n

    assert _run(go()) == 2


def test_prepare_adds_x_legacy_id_unseeded_and_indexed():
    """Step 3: the regression that matters most.

    x_legacy_id must be NULL on template rows. Seeding it to `id` made every
    template row claim to be the source row with the same id, and migrate then
    overwrote unrelated records.
    """

    async def go():
        await _prep().recreate_from_template()
        await _prep().create_legacy_id_columns()

        conn = await _connect(TARGET_DB)
        has_col = await conn.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema='public' AND column_name='x_legacy_id'"
        )
        seeded = await conn.fetchval(
            "SELECT count(*) FROM account_account WHERE x_legacy_id IS NOT NULL"
        )
        indexed = await conn.fetchval(
            "SELECT count(*) FROM pg_indexes WHERE tablename='account_account' "
            "AND indexdef LIKE '%x_legacy_id%'"
        )
        await conn.close()
        return has_col, seeded, indexed

    has_col, seeded, indexed = _run(go())
    assert has_col >= 4, "x_legacy_id must be added to every table"
    assert seeded == 0, "x_legacy_id must be NULL on template rows"
    assert indexed >= 1, "x_legacy_id must be indexed - every lookup keys on it"


def test_prepare_is_rerunnable():
    """Preparing twice must not error (ADD COLUMN / CREATE INDEX IF NOT EXISTS)."""

    async def go():
        await _prep().recreate_from_template()
        await _prep().create_legacy_id_columns()
        await _prep().create_legacy_id_columns()
        conn = await _connect(TARGET_DB)
        n = await conn.fetchval(
            "SELECT count(*) FROM account_account WHERE x_legacy_id IS NOT NULL"
        )
        await conn.close()
        return n

    assert _run(go()) == 0


def test_migration_order_from_the_live_catalog():
    """Step 4: order tables parents-first from the real target catalog."""

    class DB:
        """Adapts an asyncpg connection to the .fetch() the services expect."""

        def __init__(self, conn):
            self.conn = conn

        async def fetch(self, query, *args):
            return await self.conn.fetch(query, *args)

    async def go():
        await _prep().recreate_from_template()
        conn = await _connect(TARGET_DB)
        fks = await fetch_foreign_keys(DB(conn))
        await conn.close()
        return fks

    fks = _run(go())
    pairs = {(f.child_table, f.fk_column, f.parent_table) for f in fks}
    assert ("account_move_line", "account_id", "account_account") in pairs
    assert ("res_partner", "parent_id", "res_partner") in pairs, "self-FK must be found"

    order, cycles = migration_order(
        fks,
        tables={"res_company", "res_partner", "account_account", "account_move_line"},
    )

    assert order.index("account_account") < order.index("account_move_line")
    # res_company <-> res_partner refer to each other, but both links are optional:
    # ordering follows required links only (the optional ones are filled once both
    # are in), so there is no cycle and both tables are still ordered.
    assert cycles == []
    assert {"res_company", "res_partner"} <= set(order)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
