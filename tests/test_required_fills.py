"""Version steps that fill a column the next version requires (src/knowledge):
cron -> server action (10 -> 11), project name (11 -> 12), picking type sequence_code
(12 -> 13), campaign title and analytic plan (15 -> 16). Each runs twice: the second run
changes nothing. Requires PostgreSQL; skips otherwise.
"""

import pytest

from src.knowledge.v10_to_v11.base_crons import crons_to_server_actions
from src.knowledge.v11_to_v12.project import project_own_fields
from src.knowledge.v12_to_v13.stock import fill_sequence_code
from src.knowledge.v14_to_v15.mail import drop_channel_followers
from src.knowledge.v15_to_v16.analytic import plan_for_every_account
from src.knowledge.v15_to_v16.utm import fill_title
from src.services.database import DatabaseService
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

DB = "migrator_it_required_fills"

SCHEMA = """
    CREATE TABLE ir_model (id serial PRIMARY KEY, model varchar);
    INSERT INTO ir_model (model) VALUES ('ir.cron'), ('mail.mail');
    CREATE TABLE ir_act_server (id serial PRIMARY KEY, name varchar NOT NULL, type varchar NOT NULL,
        state varchar NOT NULL, model_id int NOT NULL, use_create varchar NOT NULL,
        use_relational_model varchar NOT NULL, use_write varchar NOT NULL, usage varchar,
        code text, sequence int, create_uid int, create_date timestamp,
        write_uid int, write_date timestamp);
    CREATE TABLE ir_cron (id serial PRIMARY KEY, name varchar, model varchar, function varchar,
        args text, create_uid int, create_date timestamp, write_uid int, write_date timestamp);
    INSERT INTO ir_cron (name, model, function, args) VALUES
        ('Mail queue', 'mail.mail', 'process_email_queue', NULL),
        ('Gone', 'procurement.order', 'run_scheduler', '(True,)');

    CREATE TABLE account_analytic_account (id serial PRIMARY KEY, name varchar, partner_id int,
        company_id int);
    INSERT INTO account_analytic_account (name, partner_id, company_id)
        VALUES ('Website', 7, 1), ('Internal', NULL, 1);
    CREATE TABLE project_project (id serial PRIMARY KEY, analytic_account_id int);
    INSERT INTO project_project (analytic_account_id) VALUES (1), (2);

    CREATE TABLE ir_sequence (id serial PRIMARY KEY, prefix varchar);
    INSERT INTO ir_sequence (prefix) VALUES ('WH/IN/'), ('Yoges/PICK/'), ('RET-');
    CREATE TABLE stock_picking_type (id serial PRIMARY KEY, code varchar, warehouse_id int,
        sequence_id int);
    INSERT INTO stock_picking_type (code, warehouse_id, sequence_id) VALUES
        ('incoming', 1, 1), ('internal', 2, 2), ('incoming', NULL, 3), ('outgoing', 1, NULL);

    CREATE TABLE mail_followers (id serial PRIMARY KEY, partner_id int, channel_id int,
        res_model varchar, res_id int);
    INSERT INTO mail_followers (partner_id, channel_id, res_model, res_id)
        VALUES (3, NULL, 'res.partner', 1), (NULL, 2, 'res.partner', 1);
    CREATE TABLE mail_followers_mail_message_subtype_rel (mail_followers_id int,
        mail_message_subtype_id int);
    INSERT INTO mail_followers_mail_message_subtype_rel VALUES (1, 1), (2, 1);

    CREATE TABLE utm_campaign (id serial PRIMARY KEY, name varchar);
    INSERT INTO utm_campaign (name) VALUES ('Christmas Special');
"""


@pytest.fixture(scope="module")
def data():
    async def scenario():
        c = await _conn()
        await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{DB}"')
        await c.close()
        s = await _conn(DB)
        await s.execute(SCHEMA)
        await s.close()
        db = DatabaseService(_url(DB))
        await db.connect()
        try:
            for _ in range(2):
                for f in (crons_to_server_actions, project_own_fields, fill_sequence_code,
                          fill_title, plan_for_every_account, drop_channel_followers):
                    await f(db)
            q = db.fetch
            return {
                "crons": [dict(r) for r in await q(
                    "SELECT c.name, a.code, m.model, a.usage FROM ir_cron c "
                    "JOIN ir_act_server a ON a.id = c.ir_actions_server_id "
                    "JOIN ir_model m ON m.id = a.model_id ORDER BY c.id")],
                "actions": await db.fetchval("SELECT count(*) FROM ir_act_server"),
                "projects": [tuple(r.values()) for r in await q(
                    "SELECT name, partner_id, company_id FROM project_project ORDER BY id")],
                "codes": [r["sequence_code"] for r in await q(
                    "SELECT sequence_code FROM stock_picking_type ORDER BY id")],
                "title": await db.fetchval("SELECT title FROM utm_campaign"),
                "followers": [tuple(r.values()) for r in await q(
                    "SELECT f.partner_id, r.mail_message_subtype_id FROM mail_followers f "
                    "LEFT JOIN mail_followers_mail_message_subtype_rel r "
                    "ON r.mail_followers_id = f.id")],
                "orphan_links": await db.fetchval(
                    "SELECT count(*) FROM mail_followers_mail_message_subtype_rel "
                    "WHERE mail_followers_id NOT IN (SELECT id FROM mail_followers)"),
                "plans": [dict(r) for r in await q("SELECT * FROM account_analytic_plan")],
                "accounts": [tuple(r.values()) for r in await q(
                    "SELECT plan_id, root_plan_id FROM account_analytic_account")],
            }
        finally:
            await db.disconnect()
            c = await _conn()
            await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
            await c.close()

    return _run(scenario())


def test_each_cron_gets_its_server_action(data):
    assert data["crons"] == [
        {"name": "Mail queue", "code": "model.process_email_queue()", "model": "mail.mail",
         "usage": "ir_cron"},
        {"name": "Gone", "code": "model.run_scheduler(True,)", "model": "ir.cron",
         "usage": "ir_cron"},          # its model is gone: kept valid on ir.cron
    ]
    assert data["actions"] == 2        # once, not again on the second run


def test_project_takes_name_partner_company_from_its_analytic_account(data):
    assert data["projects"] == [("Website", 7, 1), ("Internal", None, 1)]


def test_sequence_code_from_the_sequence_prefix(data):
    assert data["codes"] == ["IN", "PICK", "RET-", "OUT"]


def test_campaign_title_is_its_name(data):
    assert data["title"] == "Christmas Special"


def test_accounts_without_plan_go_to_one_default_plan(data):
    assert len(data["plans"]) == 1
    p = data["plans"][0]
    assert (p["name"], p["default_applicability"], p["parent_path"]) == \
        ("Default", "optional", f"{p['id']}/")
    assert data["accounts"] == [(p["id"], p["id"])] * 2


def test_channel_followers_go_with_their_subtype_links(data):
    assert data["followers"] == [(3, 1)]
    assert data["orphan_links"] == 0
