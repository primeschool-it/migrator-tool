"""Version steps: a v10-shaped database brought to v12 one step at a time, with the real
knowledge files; a step whose check changes is undone; running again repeats nothing.

Requires a reachable PostgreSQL superuser; skips otherwise.
"""

import pytest

from src.knowledge import Check, Knowledge, knowledge_for, steps_between
from src.services.database import DatabaseService
from src.services.version_steps import MARKER, data_version, upgrade
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

DB = "migrator_it_version_steps"

V10 = """
    CREATE TABLE ir_module_module (id serial PRIMARY KEY, name text, state text, latest_version text);
    CREATE TABLE ir_module_module_dependency (id serial PRIMARY KEY, module_id int, name text);
    CREATE TABLE ir_model_data (id serial PRIMARY KEY, module text, name text, model text, res_id int);
    CREATE TABLE ir_model (id serial PRIMARY KEY, model text);
    CREATE TABLE ir_model_fields (id serial PRIMARY KEY, model text, name text, relation text);
    CREATE TABLE ir_translation (id serial PRIMARY KEY, name text, module text, value text);
    CREATE TABLE res_partner (id serial PRIMARY KEY, name text);
    CREATE TABLE ir_attachment (id serial PRIMARY KEY, res_model text, res_id int);
    CREATE TABLE mail_message (id serial PRIMARY KEY, model text, res_id int);
    CREATE TABLE account_move_line (id serial PRIMARY KEY, debit numeric, credit numeric);
    CREATE TABLE base_action_rule (id serial PRIMARY KEY, name text);
    CREATE TABLE product_uom (id serial PRIMARY KEY, name text);

    INSERT INTO ir_module_module (name, state, latest_version) VALUES
        ('base', 'installed', '10.0.1.3'), ('base_action_rule', 'installed', '10.0.1.0'),
        ('procurement', 'installed', '10.0.1.0'), ('stock', 'installed', '10.0.1.1'),
        ('product', 'installed', '10.0.1.2'), ('crm', 'uninstalled', '10.0.1.0');
    INSERT INTO ir_module_module_dependency (module_id, name) VALUES (4, 'procurement');
    INSERT INTO ir_model_data (module, name, model, res_id) VALUES
        ('base_action_rule', 'rule_1', 'base.action.rule', 1),
        ('base', 'model_base_action_rule', 'ir.model', 1),
        ('procurement', 'some_record', 'res.partner', 1),
        ('product', 'product_uom_unit', 'product.uom', 1);
    INSERT INTO ir_model (model) VALUES ('base.action.rule'), ('product.uom');
    INSERT INTO ir_model_fields (model, name, relation) VALUES
        ('base.action.rule', 'name', NULL), ('res.partner', 'x_uom', 'product.uom');
    INSERT INTO ir_translation (name, module, value) VALUES
        ('base.action.rule,name', 'base_action_rule', 'Regra');
    INSERT INTO res_partner (name) VALUES ('Acme'), ('Globex');
    INSERT INTO ir_attachment (res_model, res_id) VALUES ('base.action.rule', 1);
    INSERT INTO mail_message (model, res_id) VALUES ('product.uom', 1);
    INSERT INTO account_move_line (debit, credit) VALUES (100, 0), (0, 100);
    INSERT INTO base_action_rule (name) VALUES ('notify');
    INSERT INTO product_uom (name) VALUES ('Unit');
"""


def _breaks_a_partner(step):
    """Test knowledge: 10 -> 11 deletes a partner - the always-on check must catch it."""
    async def delete_one(db):
        await db.execute("DELETE FROM res_partner WHERE name = 'Globex'")
    if step == ("10.0", "11.0"):
        return knowledge_for(step) + [Knowledge(module="base", procedure=delete_one)]
    return knowledge_for(step)


async def _scenario():
    c = await _conn()
    await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
    await c.execute(f'CREATE DATABASE "{DB}"')
    await c.close()
    s = await _conn(DB); await s.execute(V10); await s.close()
    db = DatabaseService(_url(DB))
    await db.connect()
    out = {}
    try:
        out["start"] = await data_version(db)
        bad = await upgrade(db, "12.0", knowledge=_breaks_a_partner)
        out["bad"] = [r.to_dict() for r in bad]
        out["after_bad"] = await data_version(db)
        out["partners_after_bad"] = await db.fetchval("SELECT count(*) FROM res_partner")
        out["table_after_bad"] = await db.fetchval("SELECT to_regclass('base_action_rule')::text")

        good = await upgrade(db, "12.0")
        out["good"] = [r.to_dict() for r in good]
        out["version"] = await data_version(db)
        q = db.fetchval
        out["modules"] = sorted(r["name"] for r in await db.fetch(
            "SELECT name FROM ir_module_module"))
        out["dependency"] = await q("SELECT name FROM ir_module_module_dependency")
        out["xmlids"] = sorted(f'{r["module"]}.{r["name"]}' for r in await db.fetch(
            "SELECT module, name FROM ir_model_data"))
        out["tables"] = [await q(f"SELECT to_regclass('{t}')::text") for t in
                         ("base_automation", "base_action_rule", "uom_uom", "product_uom")]
        out["seq"] = await q("SELECT to_regclass('base_automation_id_seq')::text")
        out["models"] = sorted(r["model"] for r in await db.fetch("SELECT model FROM ir_model"))
        out["relation"] = await q("SELECT relation FROM ir_model_fields WHERE name = 'x_uom'")
        out["translation"] = await q("SELECT name || '|' || module FROM ir_translation")
        out["attachment"] = await q("SELECT res_model FROM ir_attachment")
        out["message"] = await q("SELECT model FROM mail_message")
        out["again"] = await upgrade(db, "12.0")
        out["marker_rows"] = await q(f"SELECT count(*) FROM {MARKER}")
    finally:
        await db.disconnect()
    return out


@pytest.fixture(scope="module")
def result():
    return _run(_scenario())


def test_steps_are_consecutive():
    assert steps_between("10.0", "16.0") == [
        ("10.0", "11.0"), ("11.0", "12.0"), ("12.0", "13.0"), ("13.0", "14.0"),
        ("14.0", "15.0"), ("15.0", "16.0")]
    assert steps_between("16.0", "16.0") == []


def test_a_step_that_loses_data_is_undone_and_stops(result):
    assert result["start"] == "10.0"
    assert len(result["bad"]) == 1 and "partners" in result["bad"][0]["error"]
    assert result["after_bad"] == "10.0"                  # marker not moved
    assert result["partners_after_bad"] == 2              # the delete was rolled back
    assert result["table_after_bad"] == "base_action_rule"  # so were the renames


def test_v10_data_reaches_v12_shape(result):
    assert result["version"] == "12.0"
    assert [s["step"] for s in result["good"]] == ["10.0 -> 11.0", "11.0 -> 12.0"]
    assert "procurement" not in result["modules"] and "base_action_rule" not in result["modules"]
    assert "base_automation" in result["modules"]
    assert result["dependency"] == "stock"                # merged module's dependents follow
    assert result["tables"] == ["base_automation", None, "uom_uom", None]
    assert result["seq"] == "base_automation_id_seq"
    assert result["models"] == ["base.automation", "uom.uom"]
    assert result["relation"] == "uom.uom"
    assert result["translation"] == "base.automation,name|base_automation"
    assert result["attachment"] == "base.automation"
    assert result["message"] == "uom.uom"
    assert "base_automation.rule_1" in result["xmlids"]
    assert "base.model_base_automation" in result["xmlids"]
    assert "stock.some_record" in result["xmlids"]        # merged into stock
    assert "uom.product_uom_unit" in result["xmlids"]


def test_running_again_repeats_nothing(result):
    assert result["again"] == []
    assert result["marker_rows"] == 1


def test_reports_say_what_is_draft_and_unknown(result):
    first = result["good"][0]
    assert "base_automation" in first["applied"] and "base_automation" in first["drafts"]
    assert "draft" in first["summary"]


def test_check_with_renamed_table_uses_after_sql():
    c = Check("rules", "SELECT count(*) FROM base_action_rule",
              "SELECT count(*) FROM base_automation")
    assert c.after_sql.endswith("base_automation")
