"""13 -> 14: payments and statement lines become journal entries (v13_to_v14/account.py).

A posted customer payment with one entry, an old internal transfer with two entries (one
per journal), a draft payment without an entry, a statement line reconciled on an entry.
Requires PostgreSQL; skips otherwise.
"""

import pytest

from src.knowledge.v13_to_v14.account import payments_and_statements
from src.services.database import DatabaseService
from tests.test_integration_migration_run import _available, _conn, _run, _url

pytestmark = pytest.mark.skipif(
    not _run(_available()), reason="needs a reachable PostgreSQL superuser"
)

DB = "migrator_it_payments_v14"

V13 = """
    CREATE TABLE res_company (id serial PRIMARY KEY, currency_id int);
    CREATE TABLE account_journal (id serial PRIMARY KEY, company_id int, currency_id int);
    CREATE TABLE account_move (id serial PRIMARY KEY, name varchar NOT NULL, state varchar NOT NULL,
        journal_id int NOT NULL, date date NOT NULL, company_id int, currency_id int,
        move_type varchar, partner_id int, ref varchar, narration text,
        create_uid int, create_date timestamp, write_uid int, write_date timestamp);
    CREATE TABLE account_move_line (id serial PRIMARY KEY, move_id int NOT NULL, payment_id int,
        statement_line_id int, account_id int, currency_id int, company_currency_id int, debit numeric,
        credit numeric, amount_currency numeric, amount_residual numeric,
        amount_residual_currency numeric);
    CREATE TABLE account_payment (id serial PRIMARY KEY, name varchar, state varchar NOT NULL,
        payment_type varchar NOT NULL, partner_type varchar, amount numeric NOT NULL,
        journal_id int NOT NULL, destination_journal_id int, payment_date date NOT NULL,
        communication varchar, currency_id int, partner_id int,
        create_uid int, create_date timestamp, write_uid int, write_date timestamp);
    CREATE TABLE account_bank_statement_line (id serial PRIMARY KEY, payment_ref varchar);
    CREATE TABLE account_account_type (id int PRIMARY KEY, type varchar);
    INSERT INTO account_account_type VALUES (1, 'liquidity'), (2, 'receivable');
    CREATE TABLE account_account (id int PRIMARY KEY, user_type_id int, reconcile bool);
    INSERT INTO account_account VALUES (100, 1, false), (200, 2, true);

    INSERT INTO res_company VALUES (1, 7);
    INSERT INTO account_journal VALUES (1, 1, NULL), (2, 1, NULL);
    INSERT INTO account_move (id, name, state, journal_id, date, company_id, currency_id, move_type)
        VALUES (10, 'BNK1/1', 'posted', 1, '2019-01-05', 1, 7, 'entry'),
               (11, 'BNK1/2', 'posted', 1, '2019-02-01', 1, 7, 'entry'),
               (12, 'BNK2/1', 'posted', 2, '2019-02-01', 1, 7, 'entry'),
               (13, 'BNK1/3', 'posted', 1, '2019-03-01', 1, 7, 'entry');
    INSERT INTO account_payment (id, name, state, payment_type, partner_type, amount, journal_id,
            destination_journal_id, payment_date, communication, currency_id, partner_id)
        VALUES (1, 'CUST.IN/1', 'posted', 'inbound', NULL, 100, 1, NULL, '2019-01-05', 'INV/1', 7, 5),
               (2, 'TRANS/1', 'posted', 'transfer', 'customer', 50, 1, 2, '2019-02-01', NULL, 7, NULL),
               (3, 'Draft', 'draft', 'outbound', 'supplier', 30, 2, NULL, '2019-04-01', 'later', 7, 6);
    INSERT INTO account_move_line (move_id, payment_id, statement_line_id) VALUES
        (10, 1, NULL), (10, 1, NULL),              -- payment 1
        (12, 2, NULL), (11, 2, NULL),              -- transfer: other journal first in id order
        (13, NULL, 1);                             -- statement line 1
    UPDATE account_move_line SET company_currency_id = 7, debit = 0, credit = 40,
        amount_residual = -40 WHERE id = 1;
    -- payment 1: bank line + receivable line fully matched with its invoice
    INSERT INTO account_move_line (move_id, payment_id, account_id, debit, credit, amount_residual)
        VALUES (10, 1, 100, 100, 0, 0);
    UPDATE account_move_line SET account_id = 200 WHERE id = 1;
    UPDATE account_move_line SET company_currency_id = 7, currency_id = 9, debit = 0,
        credit = 10, amount_currency = -12 WHERE id = 2;
    INSERT INTO account_bank_statement_line VALUES (1, 'Deposit');
    CREATE TABLE account_partial_reconcile (id serial PRIMARY KEY, debit_move_id int,
        credit_move_id int, amount numeric, amount_currency numeric, currency_id int);
    INSERT INTO account_partial_reconcile (debit_move_id, credit_move_id, amount, amount_currency)
        VALUES (2, 1, 10, -12);
    SELECT setval('account_move_id_seq', 100), setval('account_payment_id_seq', 100);
"""


@pytest.fixture(scope="module")
def data():
    async def scenario():
        c = await _conn()
        await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{DB}"')
        await c.close()
        s = await _conn(DB)
        await s.execute(V13)
        await s.close()
        db = DatabaseService(_url(DB))
        await db.connect()
        try:
            await payments_and_statements(db)
            await payments_and_statements(db)        # again: nothing added or changed
            pays = await db.fetch("SELECT * FROM account_payment ORDER BY id")
            moves = await db.fetch("SELECT * FROM account_move ORDER BY id")
            stl = await db.fetchrow("SELECT * FROM account_bank_statement_line")
            lines = {r["id"]: dict(r) for r in await db.fetch("SELECT * FROM account_move_line")}
            lines["partial"] = dict(await db.fetchrow("SELECT * FROM account_partial_reconcile"))
            return ([dict(r) for r in pays], {r["id"]: dict(r) for r in moves}, dict(stl), lines)
        finally:
            await db.disconnect()
            c = await _conn()
            await c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
            await c.close()

    return _run(scenario())


def test_payment_is_its_entry(data):
    pays, moves, _, _ = data
    p = pays[0]
    assert p["move_id"] == 10 and moves[10]["payment_id"] == 1
    assert p["partner_type"] == "customer"                      # was empty
    assert moves[10]["narration"] == "INV/1"                    # memo carried over
    assert p["is_internal_transfer"] is False


def test_transfer_becomes_two_internal_payments(data):
    pays, moves, _, _ = data
    t = pays[1]
    assert t["move_id"] == 11                                   # its own journal's entry
    assert (t["payment_type"], t["is_internal_transfer"]) == ("outbound", True)
    counter = [p for p in pays if p["move_id"] == 12]
    assert len(counter) == 1
    c = counter[0]
    assert (c["payment_type"], c["is_internal_transfer"], c["journal_id"]) == ("inbound", True, 2)
    assert c["amount"] == 50 and moves[12]["payment_id"] == c["id"]
    assert len(pays) == 4                                       # not duplicated on rerun


def test_draft_payment_gets_a_draft_entry(data):
    pays, moves, _, _ = data
    d = pays[2]
    m = moves[d["move_id"]]
    assert (m["state"], m["journal_id"], m["payment_id"], m["move_type"]) == \
        ("draft", 2, 3, "entry")
    assert str(m["date"]) == "2019-04-01" and m["currency_id"] == 7
    assert len(moves) == 5                                      # one new entry, once


def test_statement_line_linked_on_the_entry_as_in_v10():
    """v10 kept the link on account_move, not on its lines."""
    db_name = DB + "_v10"

    async def scenario():
        c = await _conn()
        await c.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{db_name}"')
        await c.close()
        s = await _conn(db_name)
        await s.execute("""
            CREATE TABLE account_move (id serial PRIMARY KEY, statement_line_id int);
            CREATE TABLE account_move_line (id serial PRIMARY KEY, move_id int);
            CREATE TABLE account_bank_statement_line (id serial PRIMARY KEY);
            INSERT INTO account_bank_statement_line VALUES (1), (2);
            INSERT INTO account_move VALUES (20, 2);""")
        await s.close()
        db = DatabaseService(_url(db_name))
        await db.connect()
        try:
            await payments_and_statements(db)
            return [tuple(r.values()) for r in await db.fetch(
                "SELECT id, move_id FROM account_bank_statement_line ORDER BY id")]
        finally:
            await db.disconnect()
            c = await _conn()
            await c.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
            await c.close()

    assert _run(scenario()) == [(1, None), (2, 20)]


def test_statement_line_is_its_entry(data):
    _, moves, stl, _ = data
    assert stl["move_id"] == 13 and moves[13]["statement_line_id"] == 1


def test_lines_in_company_currency_get_it(data):
    lines = data[3]
    assert (lines[1]["currency_id"], lines[1]["amount_currency"],
            lines[1]["amount_residual_currency"]) == (7, -40, -40)
    assert (lines[2]["currency_id"], lines[2]["amount_currency"]) == (9, -12)   # foreign: kept


def test_reconciliation_amount_per_side_currency(data):
    p = data[3]["partial"]
    # debit side: line 2 in a foreign currency (9) -> old amount_currency;
    # credit side: line 1 in the company currency (7) -> the amount
    assert (p["debit_amount_currency"], p["debit_currency_id"]) == (-12, 9)
    assert (p["credit_amount_currency"], p["credit_currency_id"]) == (10, 7)


def test_reconciled_and_matched_flags(data):
    pays = data[0]
    p1 = pays[0]
    # receivable line still has 40 open -> not reconciled; its bank line -> matched
    assert (p1["is_reconciled"], p1["is_matched"]) == (False, True)
    d = pays[2]                       # draft, no lines at all
    assert (d["is_reconciled"], d["is_matched"]) == (True, False)
