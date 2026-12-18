"""Crons: off during the migration, back on - as the source / template had them - on demand.

Requires a reachable PostgreSQL superuser; skips otherwise.
"""

import pytest

from src.services.crons import HOLD, activate_crons, cron_status, hold_crons
from src.services.database import DatabaseService
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

SRC_DB, TGT_DB = "migrator_it_crons_source", "migrator_it_crons_target"

TEMPLATE = """
    CREATE TABLE ir_cron (id serial PRIMARY KEY, name text, active boolean,
                          nextcall timestamp, x_legacy_id int);
    INSERT INTO ir_cron (id, name, active, nextcall) VALUES
        (1, 'A template on',         true,  '2020-01-01'),
        (2, 'B template off',        false, '2020-01-01'),
        (3, 'C on here, off in src', true,  '2999-01-01');
"""
SOURCE = """
    CREATE TABLE ir_cron (id serial PRIMARY KEY, name text, active boolean);
    INSERT INTO ir_cron VALUES (5, 'D source only', true), (7, 'C', false);
"""


async def _scenario():
    c = await _conn()
    for db in (SRC_DB, TGT_DB):
        await c.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{db}"')
    await c.close()
    s = await _conn(SRC_DB); await s.execute(SOURCE); await s.close()
    t = await _conn(TGT_DB); await t.execute(TEMPLATE); await t.close()
    src, tgt = DatabaseService(_url(SRC_DB)), DatabaseService(_url(TGT_DB))
    await src.connect(); await tgt.connect()
    out = {}
    try:
        # Recreate target: the template's crons go off at once
        out["created"] = await hold_crons(tgt)
        out["after_create"] = await tgt.fetchval("SELECT count(*) FROM ir_cron WHERE active")
        # A stage: inserts the source-only cron (active, as in the source) and matches C
        await tgt.execute("INSERT INTO ir_cron (id, name, active, nextcall, x_legacy_id) "
                          "VALUES (4, 'D', true, '2020-01-01', 5)")
        await tgt.execute("UPDATE ir_cron SET x_legacy_id = 7 WHERE id = 3")
        out["stage"] = await hold_crons(tgt, src)
        out["after_stage"] = await tgt.fetchval("SELECT count(*) FROM ir_cron WHERE active")
        out["status"] = await cron_status(tgt)
        out["plan"] = {r["cron_id"]: (r["active"], r["origin"]) for r in await tgt.fetch(
            f"SELECT * FROM {HOLD}")}
        out["again"] = await hold_crons(tgt, src)
        out["activate"] = await activate_crons(tgt)
        out["active"] = {r["id"]: r["active"] for r in await tgt.fetch("SELECT id, active FROM ir_cron")}
        out["past"] = await tgt.fetchval(
            "SELECT count(*) FROM ir_cron WHERE active AND nextcall < '2021-01-01'")
        out["future_kept"] = await tgt.fetchval("SELECT nextcall FROM ir_cron WHERE id = 3")
        out["activate_again"] = await activate_crons(tgt)
    finally:
        await src.disconnect(); await tgt.disconnect()
    return out


@pytest.fixture(scope="module")
def result():
    return _run(_scenario())


def test_everything_off_from_create_on(result):
    assert result["created"] == {"held": 3, "switched_off": 2}
    assert result["after_create"] == 0
    assert result["stage"]["switched_off"] == 1      # the source's cron the stage inserted
    assert result["after_stage"] == 0


def test_intended_state_source_wins_then_template(result):
    assert result["plan"] == {
        1: (True, "template"), 2: (False, "template"),
        3: (False, "source"),                       # matched: the source had it off
        4: (True, "source"),                        # source only: as in the source
    }
    assert result["status"] == {"held": 4, "to_activate": 2, "active_now": 0}
    assert result["again"]["switched_off"] == 0      # holding twice changes nothing


def test_activate_restores_exactly_and_moves_past_runs(result):
    assert result["activate"] == {"activated": 2, "kept_off": 2}
    assert result["active"] == {1: True, 2: False, 3: False, 4: True}
    assert result["past"] == 0                        # no catch-up of missed runs
    assert result["future_kept"].year == 2999
    assert result["activate_again"]["activated"] == 0


def test_hold_table_belongs_to_the_owner_of_ir_cron():
    """Create target holds the crons as the superuser; stages and Finalize write to the
    hold table as the project's user - it must be theirs (permission denied otherwise)."""
    from src.services.crons import HOLD, hold_crons
    db_name, role = "migrator_it_cron_owner", "migrator_it_cron_owner_role"

    async def scenario():
        c = await _conn()
        await c.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        await c.execute(f'DROP ROLE IF EXISTS "{role}"')
        await c.execute(f'CREATE ROLE "{role}"')
        await c.execute(f'CREATE DATABASE "{db_name}"')
        await c.close()
        s = await _conn(db_name)
        try:
            await s.execute("CREATE TABLE ir_cron (id serial PRIMARY KEY, active boolean)")
            await s.execute(f'ALTER TABLE ir_cron OWNER TO "{role}"')
            await hold_crons(s)
            return await s.fetchval(
                "SELECT tableowner FROM pg_tables WHERE tablename = $1", HOLD)
        finally:
            await s.close()
            c = await _conn()
            await c.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
            await c.execute(f'DROP ROLE IF EXISTS "{role}"')
            await c.close()

    assert _run(scenario()) == role
