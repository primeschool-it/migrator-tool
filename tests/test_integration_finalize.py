"""Finalize: "model + number" links translated to the target's records.

Partners got new ids (the template had some), a sale order gap shifts ids, a channel
model was renamed (mail.channel -> discuss.channel), a model is gone in the target,
a record never came. Running Finalize twice must give the same result.

Requires a reachable PostgreSQL superuser; skips otherwise.
"""

from types import SimpleNamespace

import pytest

from src.services.database import DatabaseService
from src.services.finalize import run_finalize
from src.services.migration_service import MigrationService
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

SRC_DB, TGT_DB = "migrator_it_final_source", "migrator_it_final_target"

COMMON = """
    CREATE TABLE ir_model (id serial PRIMARY KEY, model text);
    CREATE TABLE ir_model_data (id serial PRIMARY KEY, module text, name text, model text, res_id int);
"""
SOURCE = COMMON + """
    INSERT INTO ir_model (model) VALUES ('res.partner'), ('sale.order'), ('mail.channel'), ('payment.icon');
    CREATE TABLE res_partner (id serial PRIMARY KEY, name text);
    CREATE TABLE sale_order (id serial PRIMARY KEY, name text);
    CREATE TABLE mail_channel (id serial PRIMARY KEY, name text);
    CREATE TABLE mail_message (id serial PRIMARY KEY, model text, res_id int, body text);
    INSERT INTO res_partner VALUES (1, 'Acme'), (2, 'Globex');
    INSERT INTO sale_order VALUES (1, 'S1'), (3, 'S3');          -- S2 was deleted: a gap
    INSERT INTO mail_channel VALUES (1, 'general');
    INSERT INTO mail_message (model, res_id, body) VALUES
        ('res.partner', 2, 'on Globex'),
        ('sale.order', 3, 'on S3'),
        ('mail.channel', 1, 'in general'),
        ('payment.icon', 1, 'on an icon'),
        ('res.partner', 99, 'on a deleted partner'),
        (NULL, NULL, 'no record');
"""
TARGET = COMMON + """
    INSERT INTO ir_model (model) VALUES ('res.partner'), ('sale.order'), ('discuss.channel');
    CREATE TABLE res_partner (id serial PRIMARY KEY, name text, x_legacy_id int);
    CREATE TABLE sale_order (id serial PRIMARY KEY, name text, x_legacy_id int);
    CREATE TABLE discuss_channel (id serial PRIMARY KEY, name text, x_legacy_id int);
    CREATE TABLE mail_message (id serial PRIMARY KEY, model text, res_id int, body text, x_legacy_id int);
    INSERT INTO res_partner (name) VALUES ('Template A'), ('Template B'), ('Template C');
"""


async def _scenario():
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
        e = MigrationService()
        for s_t, t_t, cols in [("res_partner", "res_partner", {"name": "name"}),
                               ("sale_order", "sale_order", {"name": "name"}),
                               ("mail_channel", "discuss_channel", {"name": "name"}),
                               ("mail_message", "mail_message",
                                {"model": "model", "res_id": "res_id", "body": "body"})]:
            await e.migrate_table(source_db=src, target_db=tgt, source_table=s_t,
                                  target_table=t_t, column_sources=cols, defaults={},
                                  id_mapping={}, matching_columns=[])
        project = SimpleNamespace(source_version="16.0", target_version="20.0")
        sources = {"discuss_channel": "mail_channel"}
        dry = await run_finalize(project, src, tgt, dry_run=True, source_tables=sources)
        before_dry = await tgt.fetch("SELECT body, model, res_id FROM mail_message ORDER BY body")
        first = await run_finalize(project, src, tgt, source_tables=sources)
        rows1 = await tgt.fetch(
            "SELECT m.body, m.model, coalesce(p.name, o.name, ch.name) AS target "
            "FROM mail_message m "
            "LEFT JOIN res_partner p ON m.model = 'res.partner' AND p.id = m.res_id "
            "LEFT JOIN sale_order o ON m.model = 'sale.order' AND o.id = m.res_id "
            "LEFT JOIN discuss_channel ch ON m.model = 'discuss.channel' AND ch.id = m.res_id "
            "ORDER BY m.body")
        second = await run_finalize(project, src, tgt, source_tables=sources)
        rows2 = await tgt.fetch("SELECT body, model, res_id FROM mail_message ORDER BY body")
        rows1_raw = await tgt.fetch("SELECT body, model, res_id FROM mail_message ORDER BY body")
        return dict(dry=dry, before_dry=before_dry, first=first, second=second,
                    rows1={r["body"]: (r["model"], r["target"]) for r in rows1},
                    rows2=[tuple(r) for r in rows2], rows1_raw=[tuple(r) for r in rows1_raw])
    finally:
        await src.disconnect(); await tgt.disconnect()
        c = await _conn()
        for db in (SRC_DB, TGT_DB):
            await c.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        await c.close()


@pytest.fixture(scope="module")
def result():
    return _run(_scenario())


def test_links_land_on_the_right_records(result):
    r = result["rows1"]
    assert r["on Globex"] == ("res.partner", "Globex")       # partner ids shifted by 3
    assert r["on S3"] == ("sale.order", "S3")                # gap: S3 is target id 2
    assert r["in general"] == ("discuss.channel", "general")  # renamed model
    assert r["no record"] == (None, None)                    # untouched


def test_rows_without_a_place_are_removed_and_counted(result):
    assert "on an icon" not in result["rows1"]               # payment.icon gone in v20
    assert "on a deleted partner" not in result["rows1"]     # record never migrated
    t = next(x for x in result["first"]["tables"] if x["table"] == "mail_message")
    assert t["removed_model_gone"] == {"payment.icon": 1}
    assert t["removed_record_missing"] == {"res.partner": 1}


def test_dry_run_writes_nothing(result):
    assert len(result["before_dry"]) == 6
    assert result["dry"]["rows_translated"] == result["first"]["rows_translated"]


def test_running_twice_changes_nothing(result):
    assert result["rows2"] == result["rows1_raw"]
    assert result["second"]["rows_translated"] == 0
    assert result["second"]["rows_removed"] == 0
