"""Integration test: a full migration run against real PostgreSQL.

Proves the two-phase design end to end on a schema shaped like Odoo's:

  - the target is a copy of a TEMPLATE and already holds rows, so migrating is an
    upsert, not a fresh load
  - source ids cannot be preserved (the template already occupies them), so rows
    get fresh ids and record their origin in x_legacy_id
  - a child's FK columns arrive holding SOURCE ids and must be repaired from the
    parent's {x_legacy_id -> id} map
  - template rows must come through untouched: they have no x_legacy_id, so
    nothing may match or remap them

Requires a reachable PostgreSQL superuser; skips otherwise.

    pytest tests/test_integration_migration_run.py -v
"""

import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncpg  # noqa: E402

from src.services.database import DatabaseService  # noqa: E402
from src.services.fk_graph import fetch_foreign_keys  # noqa: E402
from src.services.fk_remapper import FKRemapper  # noqa: E402
from src.services.migration_service import MigrationService  # noqa: E402

PG_HOST = os.environ.get("PGHOST", "localhost")
PG_PORT = int(os.environ.get("PGPORT", "5432"))
PG_USER = os.environ.get("PGSUPERUSER", "postgres")
PG_PASS = os.environ.get("PGSUPERPASS", "")

SRC_DB = "migrator_it_run_source"
TGT_DB = "migrator_it_run_target"

# v12-ish source: ids here are the source's own and mean nothing in the target.
SOURCE_SCHEMA = """
    CREATE TABLE res_partner (id serial PRIMARY KEY, name text, ref text);
    CREATE TABLE account_account (id serial PRIMARY KEY, code text, name text);
    CREATE TABLE account_move_line (
        id serial PRIMARY KEY,
        name text,
        partner_id integer REFERENCES res_partner(id),
        account_id integer REFERENCES account_account(id)
    );

    INSERT INTO res_partner (id, name, ref) VALUES (1,'Acme','A1'), (2,'Globex','G1');
    INSERT INTO account_account (id, code, name) VALUES (1,'1000','Cash'), (2,'2000','Bank');
    INSERT INTO account_move_line (id, name, partner_id, account_id) VALUES
        (1,'line-acme-cash',   1, 1),
        (2,'line-globex-bank', 2, 2);
    SELECT setval('res_partner_id_seq', 2);
    SELECT setval('account_account_id_seq', 2);
    SELECT setval('account_move_line_id_seq', 2);
"""

# v16-ish target, already populated from a template. Its ids deliberately
# COLLIDE with the source's: template partner 1 is not source partner 1.
TARGET_SCHEMA = """
    CREATE TABLE res_partner (id serial PRIMARY KEY, name text, ref text, x_legacy_id integer);
    CREATE TABLE account_account (id serial PRIMARY KEY, code text, name text, x_legacy_id integer);
    CREATE TABLE account_move_line (
        id serial PRIMARY KEY,
        name text,
        partner_id integer REFERENCES res_partner(id),
        account_id integer REFERENCES account_account(id),
        x_legacy_id integer
    );

    -- Template rows. x_legacy_id stays NULL: they did not come from the source.
    INSERT INTO res_partner (id, name, ref) VALUES (1,'Template Partner','TPL');
    INSERT INTO account_account (id, code, name) VALUES (1,'9999','Template Account');
    INSERT INTO account_move_line (id, name, partner_id, account_id) VALUES
        (1,'template-line', 1, 1);
    SELECT setval('res_partner_id_seq', 1);
    SELECT setval('account_account_id_seq', 1);
    SELECT setval('account_move_line_id_seq', 1);
"""


async def _conn(db="postgres"):
    return await asyncpg.connect(
        host=PG_HOST, port=PG_PORT, user=PG_USER,
        password=PG_PASS or None, database=db, timeout=5,
    )


async def _available():
    try:
        c = await _conn()
        ok = await c.fetchval("SELECT usesuper FROM pg_user WHERE usename=current_user")
        await c.close()
        return bool(ok)
    except Exception:
        return False


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)


async def _build():
    c = await _conn()
    for db in (SRC_DB, TGT_DB):
        await c.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname=$1 AND pid<>pg_backend_pid()", db,
        )
        await c.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
    await c.execute(f'CREATE DATABASE "{SRC_DB}"')
    await c.execute(f'CREATE DATABASE "{TGT_DB}"')
    await c.close()

    s = await _conn(SRC_DB); await s.execute(SOURCE_SCHEMA); await s.close()
    t = await _conn(TGT_DB); await t.execute(TARGET_SCHEMA); await t.close()


async def _teardown():
    c = await _conn()
    for db in (SRC_DB, TGT_DB):
        await c.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname=$1 AND pid<>pg_backend_pid()", db,
        )
        await c.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
    await c.close()


def _url(db):
    auth = f"{PG_USER}:{PG_PASS}@" if PG_PASS else f"{PG_USER}@"
    return f"postgresql://{auth}{PG_HOST}:{PG_PORT}/{db}"


@pytest.fixture(scope="module")
def migrated():
    """Run the real two-phase migration once; hand the target's state to the tests."""
    _run(_build())

    async def go():
        src = DatabaseService(_url(SRC_DB))
        tgt = DatabaseService(_url(TGT_DB))
        await src.connect()
        await tgt.connect()
        try:
            engine = MigrationService()
            # Phase 1: load. Parents first, though the FK repair does not rely on it.
            for source_t, target_t, cols in [
                ("res_partner", "res_partner", {"name": "name", "ref": "ref"}),
                ("account_account", "account_account", {"code": "code", "name": "name"}),
                ("account_move_line", "account_move_line",
                 {"name": "name", "partner_id": "partner_id", "account_id": "account_id"}),
            ]:
                await engine.migrate_table(
                    source_db=src, target_db=tgt,
                    source_table=source_t, target_table=target_t,
                    column_mapping=cols, defaults={}, id_mapping={},
                    matching_columns=[], update_existing=True, dry_run=False,
                )

            # Phase 2: repair FKs from each parent's x_legacy_id map.
            fks = await fetch_foreign_keys(tgt)
            remapper = FKRemapper(tgt)
            stats = {}
            for parent in ("res_partner", "account_account"):
                stats[parent] = await remapper.discover_and_remap_fks(parent, fks=fks)

            rows = await tgt.fetch(
                "SELECT l.id, l.name, l.x_legacy_id, "
                "       p.name AS partner, a.code AS account "
                "FROM account_move_line l "
                "LEFT JOIN res_partner p ON p.id = l.partner_id "
                "LEFT JOIN account_account a ON a.id = l.account_id "
                "ORDER BY l.id"
            )
            partners = await tgt.fetch("SELECT id, name, x_legacy_id FROM res_partner ORDER BY id")
            return {
                "lines": [dict(r) for r in rows],
                "partners": [dict(r) for r in partners],
                "remap_stats": stats,
            }
        finally:
            await src.disconnect()
            await tgt.disconnect()

    data = _run(go())
    yield data
    _run(_teardown())


def test_source_rows_are_added_alongside_the_template_rows(migrated):
    """An upsert into a populated target: template row survives, source rows arrive."""
    names = {p["name"] for p in migrated["partners"]}
    assert "Template Partner" in names, "template row must not be destroyed"
    assert {"Acme", "Globex"} <= names, "source rows must be inserted"


def test_migrated_rows_get_fresh_ids_and_record_their_origin(migrated):
    """Source ids cannot be kept - the template already occupies them."""
    by_name = {p["name"]: p for p in migrated["partners"]}

    assert by_name["Template Partner"]["x_legacy_id"] is None, (
        "template rows must never be stamped - that is what distinguishes them"
    )
    # Source 'Acme' had id 1, which the template already uses.
    assert by_name["Acme"]["x_legacy_id"] == 1
    assert by_name["Acme"]["id"] != 1, "must not collide with the template row"


def test_child_fks_are_repaired_to_the_right_parents(migrated):
    """The heart of it: FK columns arrive holding SOURCE ids and get rewritten.

    Without the repair, 'line-acme-cash' (partner_id=1 in the source) would point
    at the template's partner 1 - a real record, so no error would be raised.
    """
    lines = {l["name"]: l for l in migrated["lines"]}

    assert lines["line-acme-cash"]["partner"] == "Acme"
    assert lines["line-acme-cash"]["account"] == "1000"
    assert lines["line-globex-bank"]["partner"] == "Globex"
    assert lines["line-globex-bank"]["account"] == "2000"


def test_template_child_row_is_left_alone(migrated):
    """The template's own line has no x_legacy_id, so the remap must skip it -
    even though its partner_id=1 collides with a source legacy id."""
    lines = {l["name"]: l for l in migrated["lines"]}
    tpl = lines["template-line"]

    assert tpl["x_legacy_id"] is None
    assert tpl["partner"] == "Template Partner", (
        "remapping a template row would silently re-point it at a migrated record"
    )
    assert tpl["account"] == "9999"


def test_remap_reports_what_it_touched(migrated):
    stats = migrated["remap_stats"]["res_partner"]["account_move_line.partner_id"]
    assert stats["errors"] == []
    assert stats["updated"] >= 1
    assert stats["unmapped"] == 0, "every migrated child should find its parent"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
