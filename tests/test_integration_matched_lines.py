"""Lines of a parent that matched a template record with its own lines.

Stage 2 on a 16->20 pair doubled every matched payment term's schedule: the term
matched the template's, its source lines were inserted next to the template's lines.
Per table: add (old behaviour, reported) / keep_template / replace.

Requires a reachable PostgreSQL superuser; skips otherwise.
"""

import pytest

from src.services.database import DatabaseService
from src.services.migration_service import MigrationService
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

SRC_DB, TGT_DB = "migrator_it_lines_source", "migrator_it_lines_target"

SOURCE = """
    CREATE TABLE pay_term (id serial PRIMARY KEY, name text);
    CREATE TABLE pay_term_line (id serial PRIMARY KEY, value text,
        payment_id integer NOT NULL REFERENCES pay_term(id) ON DELETE CASCADE);
    INSERT INTO pay_term VALUES (1, '30 Days'), (2, 'Custom');
    INSERT INTO pay_term_line VALUES (1, 'src-30', 1), (2, 'src-custom-a', 2), (3, 'src-custom-b', 2);
"""
TARGET = """
    CREATE TABLE pay_term (id serial PRIMARY KEY, name text, x_legacy_id integer);
    CREATE TABLE pay_term_line (id serial PRIMARY KEY, value text,
        payment_id integer NOT NULL REFERENCES pay_term(id) ON DELETE CASCADE,
        x_legacy_id integer);
    INSERT INTO pay_term (id, name) VALUES (1, 'Immediate'), (2, '30 Days');
    INSERT INTO pay_term_line (id, value, payment_id) VALUES (1, 'tpl-imm', 1), (2, 'tpl-30', 2);
    SELECT setval('pay_term_id_seq', 2); SELECT setval('pay_term_line_id_seq', 2);
"""


async def _go(mode, dry_run=False, line_match=None):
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
        await e.migrate_table(source_db=src, target_db=tgt, source_table="pay_term",
                              target_table="pay_term", column_sources={"name": "name"},
                              defaults={}, id_mapping={}, matching_columns=["name"])
        stats = await e.migrate_table(
            source_db=src, target_db=tgt, source_table="pay_term_line",
            target_table="pay_term_line",
            column_sources={"value": "value", "payment_id": "payment_id"},
            defaults={}, id_mapping={}, matching_columns=line_match or [], matched_lines=mode,
            dry_run=dry_run)
        rows = await tgt.fetch(
            "SELECT t.name, l.value FROM pay_term_line l JOIN pay_term t ON t.id = l.payment_id")
        lines = {}
        for r in rows:
            lines.setdefault(r["name"], set()).add(r["value"])
        return stats, lines
    finally:
        await src.disconnect(); await tgt.disconnect()
        c = await _conn()
        for db in (SRC_DB, TGT_DB):
            await c.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        await c.close()


def test_add_keeps_old_behaviour_and_reports_it():
    stats, lines = _run(_go("add"))
    assert lines["30 Days"] == {"tpl-30", "src-30"}            # doubled, as before
    assert stats.lines_added_to_template == {"payment_id": (1, 1)}


def test_keep_template_skips_lines_of_matched_parents_only():
    stats, lines = _run(_go("keep_template"))
    assert lines["30 Days"] == {"tpl-30"}
    assert lines["Custom"] == {"src-custom-a", "src-custom-b"}  # new term: its lines come
    assert lines["Immediate"] == {"tpl-imm"}                     # untouched template term
    assert stats.lines_kept_template == {"payment_id": (1, 1)}


def test_replace_swaps_the_template_lines_for_the_source():
    stats, lines = _run(_go("replace"))
    assert lines["30 Days"] == {"src-30"}
    assert lines["Custom"] == {"src-custom-a", "src-custom-b"}
    assert lines["Immediate"] == {"tpl-imm"}
    assert stats.lines_replaced == {"payment_id": (1, 1)}


def test_dry_run_reports_without_deleting():
    stats, lines = _run(_go("replace", dry_run=True))
    assert stats.lines_replaced == {"payment_id": (1, 1)}
    assert lines["30 Days"] == {"tpl-30"}


def test_no_doubles_warning_when_the_match_key_covers_the_parent():
    # mail_followers matches on (res_model, res_id, partner_id): a source line equal to a
    # template line matches it, so lines added next to the template's cannot be doubles.
    stats, lines = _run(_go("add", line_match=["payment_id", "value"]))
    assert lines["30 Days"] == {"tpl-30", "src-30"}
    assert stats.lines_added_to_template == {}
