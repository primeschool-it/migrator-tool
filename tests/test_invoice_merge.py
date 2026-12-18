"""12 -> 13: invoices become their journal entries (src/knowledge/v12_to_v13/account.py).

A posted customer invoice with two IDENTICAL lines and a tax, a draft vendor bill without
a move, a payment link and chatter on the invoice. Requires PostgreSQL; skips otherwise.
"""

import pytest

from src.services.database import DatabaseService
from src.services.version_steps import upgrade
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

DB = "migrator_it_invoice_merge"

V12 = """
    CREATE TABLE ir_module_module (id serial PRIMARY KEY, name text, state text, latest_version text);
    CREATE TABLE ir_module_module_dependency (id serial PRIMARY KEY, module_id int, name text);
    CREATE TABLE ir_model_data (id serial PRIMARY KEY, module text, name text, model text, res_id int);
    CREATE TABLE ir_model_fields (id serial PRIMARY KEY, model text, name text, relation text);
    CREATE TABLE res_partner (id serial PRIMARY KEY, name text);
    CREATE TABLE ir_attachment (id serial PRIMARY KEY, res_model text, res_id int);
    CREATE TABLE mail_message (id serial PRIMARY KEY, model text, res_id int, body text);
    CREATE TABLE res_company (id serial PRIMARY KEY, currency_id int);
    -- as v10 stores it: rounding only, decimal_places is computed
    CREATE TABLE res_currency (id serial PRIMARY KEY, rounding numeric);
    INSERT INTO res_currency VALUES (1, 0.01);
    CREATE TABLE account_move (id serial PRIMARY KEY, name varchar NOT NULL, state varchar NOT NULL,
        journal_id int NOT NULL, date date NOT NULL, company_id int, partner_id int, ref varchar,
        narration text, currency_id int, create_uid int, create_date timestamp,
        write_uid int, write_date timestamp);
    CREATE TABLE account_invoice (id serial PRIMARY KEY, type varchar, state varchar, number varchar,
        move_name varchar, name varchar, reference varchar, comment text, origin varchar,
        date date, date_invoice date, date_due date, journal_id int, company_id int,
        currency_id int, partner_id int, commercial_partner_id int, account_id int,
        move_id int REFERENCES account_move(id), user_id int, payment_term_id int,
        partner_bank_id int, fiscal_position_id int, sent bool, refund_invoice_id int,
        amount_untaxed numeric, amount_tax numeric, amount_total numeric, residual numeric,
        amount_untaxed_signed numeric, amount_total_signed numeric,
        amount_total_company_signed numeric, residual_signed numeric,
        residual_company_signed numeric,
        create_uid int, create_date timestamp, write_uid int, write_date timestamp);
    CREATE TABLE account_invoice_line (id serial PRIMARY KEY, invoice_id int, name text NOT NULL,
        sequence int, account_id int, product_id int, uom_id int, quantity numeric,
        price_unit numeric, discount numeric, price_subtotal numeric, company_id int,
        partner_id int, account_analytic_id int,
        create_uid int, create_date timestamp, write_uid int, write_date timestamp);
    CREATE TABLE account_invoice_tax (id serial PRIMARY KEY, invoice_id int, name varchar,
        sequence int, tax_id int, account_id int, account_analytic_id int, amount numeric,
        company_id int, currency_id int,
        create_uid int, create_date timestamp, write_uid int, write_date timestamp);
    CREATE TABLE account_move_line (id serial PRIMARY KEY, move_id int NOT NULL, name varchar NOT NULL,
        account_id int NOT NULL, date_maturity date NOT NULL, date date, journal_id int,
        company_id int, company_currency_id int, currency_id int, partner_id int,
        product_id int, product_uom_id int, quantity numeric, analytic_account_id int,
        tax_line_id int, invoice_id int, debit numeric, credit numeric, balance numeric,
        create_uid int, create_date timestamp, write_uid int, write_date timestamp);
    CREATE TABLE account_invoice_line_tax (invoice_line_id int, tax_id int);
    CREATE TABLE account_move_line_account_tax_rel (account_move_line_id int, account_tax_id int,
        PRIMARY KEY (account_move_line_id, account_tax_id));
    CREATE TABLE account_invoice_payment_rel (payment_id int,
        invoice_id int REFERENCES account_invoice(id));

    INSERT INTO ir_module_module (name, state, latest_version) VALUES
        ('base', 'installed', '12.0.1.3'), ('account', 'installed', '12.0.1.1');
    INSERT INTO res_company (id, currency_id) VALUES (1, 1);
    INSERT INTO res_partner (id, name) VALUES (7, 'Acme'), (8, 'Supplier');
    -- posted customer invoice 1 -> move 50: two identical service lines + tax
    INSERT INTO account_move (id, name, state, journal_id, date, company_id, partner_id) VALUES
        (50, 'INV/001', 'posted', 1, '2024-01-10', 1, 7),
        (60, 'MISC/001', 'posted', 3, '2024-01-11', 1, 7);
    INSERT INTO account_invoice (id, type, state, number, name, reference, date, date_invoice,
        date_due, journal_id, company_id, currency_id, partner_id, commercial_partner_id,
        account_id, move_id, amount_untaxed, amount_tax, amount_total, residual,
        amount_untaxed_signed, amount_total_signed, amount_total_company_signed,
        residual_signed, residual_company_signed) VALUES
        (1, 'out_invoice', 'open', 'INV/001', 'SO001', NULL, '2024-01-10', '2024-01-10',
         '2024-02-10', 1, 1, 1, 7, 7, 400, 50, 200, 46, 246, 246, 200, 246, 246, 246, 246),
        (2, 'in_invoice', 'draft', NULL, NULL, 'BILL-9', NULL, '2024-01-12', NULL, 2, 1, 1,
         8, 8, 401, NULL, 30, 0, 30, 30, 30, 30, 30, 30, 30);
    INSERT INTO account_invoice_line (id, invoice_id, name, sequence, account_id, quantity,
        price_unit, discount, price_subtotal, company_id, partner_id) VALUES
        (11, 1, 'Support hour', 1, 700, 1, 100, 0, 100, 1, 7),
        (12, 1, 'Support hour', 2, 700, 1, 100, 0, 100, 1, 7),
        (21, 2, 'Paper', 1, 600, 3, 10, 0, 30, 1, 8);
    INSERT INTO account_invoice_tax (id, invoice_id, name, sequence, tax_id, account_id, amount,
        company_id, currency_id) VALUES (31, 1, 'VAT 23%', 1, 5, 800, 46, 1, 1);
    INSERT INTO account_move_line (id, move_id, name, account_id, date_maturity, company_id,
        partner_id, quantity, tax_line_id, invoice_id, debit, credit, balance) VALUES
        (101, 50, 'Support hour', 700, '2024-01-10', 1, 7, 1, NULL, 1, 0, 100, -100),
        (102, 50, 'Support hour', 700, '2024-01-10', 1, 7, 1, NULL, 1, 0, 100, -100),
        (103, 50, 'VAT 23%', 800, '2024-01-10', 1, 7, 1, 5, 1, 0, 46, -46),
        (104, 50, 'INV/001', 400, '2024-02-10', 1, 7, 1, NULL, 1, 246, 0, 246),
        (105, 60, 'misc', 500, '2024-01-11', 1, 7, 1, NULL, NULL, 10, 0, 10),
        (106, 60, 'misc', 501, '2024-01-11', 1, 7, 1, NULL, NULL, 0, 10, -10);
    INSERT INTO account_invoice_line_tax VALUES (11, 5), (12, 5);
    INSERT INTO account_invoice_payment_rel VALUES (900, 1);
    INSERT INTO mail_message (model, res_id, body) VALUES
        ('account.invoice', 1, 'sent to Acme'), ('account.invoice', 2, 'bill received');
    INSERT INTO ir_attachment (res_model, res_id) VALUES ('account.invoice', 2);
"""


async def _scenario():
    c = await _conn()
    await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
    await c.execute(f'CREATE DATABASE "{DB}"')
    await c.close()
    s = await _conn(DB); await s.execute(V12); await s.close()
    db = DatabaseService(_url(DB))
    await db.connect()
    try:
        reports = await upgrade(db, "13.0")
        q = db.fetch
        moves = {r["x_migrator_invoice_id"]: dict(r) for r in await q(
            "SELECT * FROM account_move WHERE x_migrator_invoice_id IS NOT NULL")}
        lines = [dict(r) for r in await q("SELECT * FROM account_move_line ORDER BY id")]
        out = {
            "report": reports[0].to_dict(),
            "moves": moves,
            "lines": lines,
            "misc": dict(await db.fetchrow("SELECT type, partner_id, amount_total FROM account_move WHERE id = 60")),
            "taxes": sorted(tuple(r) for r in await q("SELECT * FROM account_move_line_account_tax_rel")),
            "payments": [tuple(r) for r in await q("SELECT payment_id, invoice_id FROM account_invoice_payment_rel")],
            "messages": sorted((r["model"], r["res_id"]) for r in await q("SELECT model, res_id FROM mail_message")),
            "attachment": tuple(await db.fetchrow("SELECT res_model, res_id FROM ir_attachment")),
        }
    finally:
        await db.disconnect()
    return out


@pytest.fixture(scope="module")
def r():
    return _run(_scenario())


def test_step_passes_its_checks(r):
    assert r["report"]["error"] is None, r["report"]["error"]
    assert "account" in r["report"]["applied"]
    assert any(c.startswith("invoice lines: 3") for c in r["report"]["checks"])


def test_posted_invoice_is_its_move(r):
    m = r["moves"][1]
    assert m["id"] == 50 and m["type"] == "out_invoice" and m["state"] == "posted"
    assert m["invoice_date"].isoformat() == "2024-01-10"
    assert m["invoice_payment_state"] == "not_paid"
    assert m["amount_total"] == 246 and m["amount_total_signed"] == 246
    assert m["invoice_payment_ref"] == "INV/001" and m["ref"] == "SO001"


def test_identical_lines_pair_one_to_one(r):
    by_inv_line = {l["x_migrator_invoice_line_id"]: l for l in r["lines"]
                   if l["x_migrator_invoice_line_id"]}
    assert {by_inv_line[11]["id"], by_inv_line[12]["id"]} == {101, 102}
    assert by_inv_line[11]["price_unit"] == 100 and by_inv_line[11]["exclude_from_invoice_tab"] is False
    tax = next(l for l in r["lines"] if l["id"] == 103)
    assert tax["x_migrator_invoice_tax_id"] == 31 and tax["exclude_from_invoice_tab"] is True
    receivable = next(l for l in r["lines"] if l["id"] == 104)
    assert receivable["exclude_from_invoice_tab"] is True
    assert sorted(r["taxes"]) == [(101, 5), (102, 5)]


def test_draft_bill_gets_a_move_with_vendor_signs(r):
    m = r["moves"][2]
    assert m["type"] == "in_invoice" and m["state"] == "draft"
    assert m["amount_total"] == 30 and m["amount_total_signed"] == -30   # v13: vendor negative
    assert m["ref"] == "BILL-9"
    line = next(l for l in r["lines"] if l["x_migrator_invoice_line_id"] == 21)
    # a bill's own line is a debit; the payable line balances it (Odoo 13+ refuses an
    # unbalanced entry, even a draft)
    assert line["move_id"] == m["id"] and line["debit"] == 30 and line["credit"] == 0
    assert line["quantity"] == 3 and line["price_subtotal"] == 30
    rest = [l for l in r["lines"] if l["move_id"] == m["id"] and l is not line]
    assert [(l["account_id"], l["debit"], l["credit"], l["partner_id"]) for l in rest] == \
        [(401, 0, 30, 8)]


def test_plain_entry_is_entry_without_partner(r):
    assert r["misc"] == {"type": "entry", "partner_id": None, "amount_total": 10}


def test_references_follow_the_invoice(r):
    assert r["payments"] == [(900, 50)]
    draft_move = r["moves"][2]["id"]
    assert r["messages"] == sorted([("account.move", 50), ("account.move", draft_move)])
    assert r["attachment"] == ("account.move", draft_move)
