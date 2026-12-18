"""account, 12.0 -> 13.0: invoices become journal entries.

Odoo 13 dropped account.invoice / account.invoice.line / account.invoice.tax: an invoice IS
its account.move (with `type` out_invoice, in_refund...), its lines are the move's lines
(the ones shown on the invoice: exclude_from_invoice_tab = False).

Specification: OpenUpgrade 13.0 account/13.0.1.1 (pre-migration add_helper_invoice_move_rel,
post-migration migration_invoice_moves and the fills after it). The SQL here is ours, and
reads only the columns the database has: a v10 database lacks several v12 columns
(access_token, display_type, price_total, amount_tax_company_signed...).

  1. every invoice gets its move (x_migrator_invoice_id): posted invoices through move_id
     (or a move line's invoice_id); draft / cancelled ones get a new move
  2. the invoice's header fields go onto the move, amounts with v13's signs (vendor
     documents negative); other moves are type 'entry' without a partner
  3. invoice lines are matched to the move lines they produced - strictly (account, partner,
     analytic, product, unit, quantity), then loosely; those become the invoice's lines.
     Lines Odoo had grouped are kept for the accounting but left off the invoice; invoice
     lines with no move line of their own are added with no amount (shown on the invoice,
     no effect on the books). Tax lines carry their invoice tax.
  4. links follow: line taxes, analytic tags, sale order lines, payments, refunds, and every
     "model + number" reference to account.invoice (attachments, chatter, followers...)

Checks: number of invoices, totals and open amounts per type, number of invoice lines; the
always-on journal debit/credit check proves no amount was booked twice.
"""

from src.knowledge import Check, Knowledge
from src.services.version_steps import (add_columns, columns, merge_records,
                                        _table_exists as table_exists)

VENDOR = "('in_invoice', 'in_refund')"
REFUND = "('out_refund', 'in_refund')"

MOVE_COLUMNS = [
    ("type", "varchar"), ("invoice_date", "date"), ("invoice_date_due", "date"),
    ("invoice_payment_state", "varchar"), ("invoice_origin", "varchar"),
    ("invoice_payment_term_id", "int4"), ("invoice_partner_bank_id", "int4"),
    ("invoice_user_id", "int4"), ("invoice_payment_ref", "varchar"), ("invoice_sent", "bool"),
    ("fiscal_position_id", "int4"), ("commercial_partner_id", "int4"),
    ("amount_untaxed", "numeric"), ("amount_tax", "numeric"), ("amount_total", "numeric"),
    ("amount_residual", "numeric"), ("amount_untaxed_signed", "numeric"),
    ("amount_tax_signed", "numeric"), ("amount_total_signed", "numeric"),
    ("amount_residual_signed", "numeric"), ("invoice_incoterm_id", "int4"),
    ("invoice_source_email", "varchar"), ("invoice_partner_display_name", "varchar"),
    ("invoice_cash_rounding_id", "int4"), ("access_token", "varchar"),
    ("message_main_attachment_id", "int4"), ("reversed_entry_id", "int4"),
    ("team_id", "int4"), ("campaign_id", "int4"), ("medium_id", "int4"),
    ("source_id", "int4"), ("partner_shipping_id", "int4"),
    ("x_migrator_invoice_id", "int4"),
]
LINE_COLUMNS = [
    ("exclude_from_invoice_tab", "bool"), ("price_unit", "numeric"),
    ("discount", "numeric DEFAULT 0"), ("price_subtotal", "numeric"),
    ("price_total", "numeric"), ("display_type", "varchar"), ("sequence", "int4 DEFAULT 10"),
    ("is_rounding_line", "bool"), ("parent_state", "varchar"), ("move_name", "varchar"),
    ("purchase_line_id", "int4"), ("tax_base_amount", "numeric"),
    ("x_migrator_invoice_line_id", "int4"), ("x_migrator_invoice_tax_id", "int4"),
]


def _col(have: set, name: str, alias: str, fallback: str = "NULL") -> str:
    """`alias.name` when the column exists, else the fallback (a v10 db lacks v12 columns)."""
    return f"{alias}.{name}" if name in have else fallback


async def merge_invoices(db) -> None:
    if not await table_exists(db, "account_invoice"):
        return
    ai = await columns(db, "account_invoice")
    ail = await columns(db, "account_invoice_line")
    await add_columns(db, "account_move", MOVE_COLUMNS)
    await add_columns(db, "account_move_line", LINE_COLUMNS)

    def a(name, fallback="NULL"):
        return _col(ai, name, "ai", fallback)

    def l(name, fallback="NULL"):  # noqa: E743 - invoice line column
        return _col(ail, name, "ail", fallback)

    # v13's amount_tax_signed is in company currency: the invoice's own rate
    # (company-currency total / invoice-currency total), sign of v13 (vendor negative)
    rate = ("CASE WHEN coalesce(ai.amount_total, 0) = 0 THEN 1 ELSE "
            "abs(coalesce(ai.amount_total_company_signed, ai.amount_total)) / abs(ai.amount_total) END")
    tax_company = a("amount_tax_company_signed", f"ai.amount_tax * {rate}")
    neg = f"CASE WHEN ai.type IN {VENDOR} THEN -1 ELSE 1 END"
    refund = f"CASE WHEN ai.type IN {REFUND} THEN -1 ELSE 1 END"

    # 1. the move of each invoice
    await db.execute("UPDATE account_move am SET x_migrator_invoice_id = ai.id "
                     "FROM account_invoice ai WHERE ai.move_id = am.id")
    if "invoice_id" in await columns(db, "account_move_line"):
        await db.execute(
            "UPDATE account_move am SET x_migrator_invoice_id = aml.invoice_id "
            "FROM account_move_line aml WHERE aml.move_id = am.id "
            "AND am.x_migrator_invoice_id IS NULL AND aml.invoice_id IS NOT NULL")

    header = f"""
        type = ai.type, journal_id = ai.journal_id, company_id = ai.company_id,
        currency_id = ai.currency_id, partner_id = ai.partner_id,
        commercial_partner_id = ai.commercial_partner_id,
        ref = CASE WHEN ai.type IN {VENDOR} THEN ai.reference ELSE ai.name END,
        narration = CASE WHEN ai.type = 'in_refund' THEN coalesce(ai.comment, ai.name)
                         WHEN ai.type = 'out_refund' THEN coalesce(ai.comment, ai.reference)
                         ELSE ai.comment END,
        amount_untaxed = ai.amount_untaxed, amount_tax = ai.amount_tax,
        amount_total = ai.amount_total, amount_residual = ai.residual,
        amount_untaxed_signed = {neg} * coalesce(ai.amount_untaxed_signed, ai.amount_untaxed * {refund}),
        amount_tax_signed = {neg} * {tax_company} * {refund if 'amount_tax_company_signed' not in ai else 1},
        amount_total_signed = {neg} * coalesce(ai.amount_total_company_signed, ai.amount_total_signed),
        amount_residual_signed = {neg} * coalesce(ai.residual_company_signed, ai.residual_signed),
        fiscal_position_id = ai.fiscal_position_id, invoice_user_id = ai.user_id,
        invoice_date = ai.date_invoice, invoice_date_due = ai.date_due,
        invoice_payment_ref = CASE WHEN ai.type IN {VENDOR} THEN ai.name
                                   ELSE coalesce(ai.reference, ai.number) END,
        invoice_sent = ai.sent, invoice_origin = ai.origin,
        invoice_payment_term_id = ai.payment_term_id,
        invoice_partner_bank_id = ai.partner_bank_id,
        invoice_incoterm_id = {a('incoterm_id', a('incoterms_id'))},
        invoice_source_email = {a('source_email')},
        invoice_partner_display_name = {a('vendor_display_name')},
        invoice_cash_rounding_id = {a('cash_rounding_id')},
        access_token = {a('access_token')},
        message_main_attachment_id = {a('message_main_attachment_id')},
        team_id = {a('team_id')}, campaign_id = {a('campaign_id')},
        medium_id = {a('medium_id')}, source_id = {a('source_id')},
        partner_shipping_id = {a('partner_shipping_id')}"""

    # 2a. posted invoices: their existing move takes the header
    await db.execute(f"""
        UPDATE account_move am SET {header},
            name = coalesce(ai.number, ai.move_name, am.name),
            date = coalesce(ai.date, am.date), state = 'posted',
            invoice_payment_state = CASE WHEN ai.state IN ('in_payment', 'paid')
                                         THEN ai.state ELSE 'not_paid' END
        FROM account_invoice ai
        WHERE am.x_migrator_invoice_id = ai.id AND ai.state NOT IN ('draft', 'cancel')""")
    # 2b. draft / cancelled invoices without a move get one
    await db.execute(f"""
        INSERT INTO account_move (name, date, state, journal_id, company_id, x_migrator_invoice_id,
                                  create_uid, create_date, write_uid, write_date)
        SELECT coalesce(nullif(ai.number, ''), nullif(ai.move_name, ''), '/'),
               coalesce(ai.date, ai.date_invoice, ai.write_date::date, ai.create_date::date),
               ai.state, ai.journal_id, ai.company_id, ai.id,
               ai.create_uid, ai.create_date, ai.write_uid, ai.write_date
        FROM account_invoice ai
        WHERE ai.state IN ('draft', 'cancel')
          AND NOT EXISTS (SELECT 1 FROM account_move m WHERE m.x_migrator_invoice_id = ai.id)""")
    await db.execute(f"""
        UPDATE account_move am SET {header}, invoice_payment_state = 'not_paid',
            state = CASE WHEN ai.state = 'cancel' THEN 'cancel' ELSE 'draft' END
        FROM account_invoice ai
        WHERE am.x_migrator_invoice_id = ai.id AND ai.state IN ('draft', 'cancel')""")

    # 3. lines of posted invoices: matched to the move lines they produced. Identical lines
    #    (same key) are paired one to one in order - an invoice with five equal lines has
    #    five equal move lines. Passes from strict to loose; each takes only free lines.
    async def pair(inv_key: str, aml_key: str) -> None:
        await db.execute(f"""
            WITH l AS (
                SELECT ail.id, am.id AS move_id, {inv_key} AS k,
                       row_number() OVER (PARTITION BY am.id, {inv_key} ORDER BY ail.sequence, ail.id) AS rn
                FROM account_invoice_line ail
                JOIN account_invoice ai ON ai.id = ail.invoice_id AND ai.state NOT IN ('draft', 'cancel')
                JOIN account_move am ON am.x_migrator_invoice_id = ai.id
                WHERE NOT EXISTS (SELECT 1 FROM account_move_line o
                                  WHERE o.x_migrator_invoice_line_id = ail.id)
            ), m AS (
                SELECT aml.id, aml.move_id, {aml_key} AS k,
                       row_number() OVER (PARTITION BY aml.move_id, {aml_key} ORDER BY aml.id) AS rn
                FROM account_move_line aml
                JOIN account_move am ON am.id = aml.move_id
                JOIN account_invoice ai ON ai.id = am.x_migrator_invoice_id
                WHERE aml.x_migrator_invoice_line_id IS NULL AND aml.tax_line_id IS NULL
                  AND aml.account_id <> ai.account_id
            )
            UPDATE account_move_line aml
            SET exclude_from_invoice_tab = FALSE, x_migrator_invoice_line_id = ail.id,
                sequence = ail.sequence, name = ail.name, price_unit = ail.price_unit,
                discount = coalesce(ail.discount, 0), price_subtotal = ail.price_subtotal,
                price_total = {l('price_total', 'ail.price_subtotal')},
                display_type = {l('display_type')},
                is_rounding_line = {l('is_rounding_line', 'FALSE')}
            FROM l JOIN m ON m.move_id = l.move_id AND m.k = l.k AND m.rn = l.rn
            JOIN account_invoice_line ail ON ail.id = l.id
            WHERE aml.id = m.id""")

    def key(*parts):
        return "concat_ws('|', " + ", ".join(f"coalesce(({p})::text, '')" for p in parts) + ")"

    loose_inv = ["ail.product_id", "ail.uom_id", "round(ail.quantity, 4)"]
    loose_aml = ["aml.product_id", "aml.product_uom_id", "round(aml.quantity, 4)"]
    strict_inv = loose_inv + ["ail.account_id", "ai.commercial_partner_id", "ail.account_analytic_id"]
    strict_aml = loose_aml + ["aml.account_id", "aml.partner_id", "aml.analytic_account_id"]
    await pair(key(*strict_inv, "ail.name"), key(*strict_aml, "aml.name"))
    await pair(key(*strict_inv), key(*strict_aml))
    await pair(key(*loose_inv), key(*loose_aml))
    # lines Odoo had grouped into one move line: kept for the books, off the invoice
    await db.execute("""
        UPDATE account_move_line aml SET exclude_from_invoice_tab = TRUE
        FROM account_move am
        WHERE aml.move_id = am.id AND am.x_migrator_invoice_id IS NOT NULL
          AND aml.x_migrator_invoice_line_id IS NULL""")
    # invoice lines with no move line of their own: shown on the invoice, no amount
    await db.execute(f"""
        INSERT INTO account_move_line (move_id, company_id, journal_id, account_id, date,
            date_maturity, exclude_from_invoice_tab, sequence, name, quantity, price_unit, discount,
            price_subtotal, price_total, display_type, is_rounding_line,
            company_currency_id, currency_id, partner_id, product_uom_id, product_id,
            analytic_account_id, x_migrator_invoice_line_id, parent_state, move_name,
            debit, credit, balance, create_uid, create_date, write_uid, write_date)
        SELECT am.id, ail.company_id, am.journal_id, ail.account_id,
            coalesce(ai.date, ai.date_invoice, am.date),
            coalesce(ai.date_due, ai.date, ai.date_invoice, am.date), FALSE, ail.sequence, ail.name,
            ail.quantity, ail.price_unit, coalesce(ail.discount, 0), ail.price_subtotal,
            {l('price_total', 'ail.price_subtotal')}, {l('display_type')},
            {l('is_rounding_line', 'FALSE')}, rc.currency_id,
            CASE WHEN rc.currency_id <> ai.currency_id THEN ai.currency_id END,
            ail.partner_id, ail.uom_id, ail.product_id, ail.account_analytic_id, ail.id,
            am.state, am.name, 0, 0, 0,
            ail.create_uid, ail.create_date, ail.write_uid, ail.write_date
        FROM account_invoice_line ail
        JOIN account_invoice ai ON ai.id = ail.invoice_id
        JOIN account_move am ON am.x_migrator_invoice_id = ai.id
        LEFT JOIN res_company rc ON rc.id = ai.company_id
        WHERE NOT EXISTS (SELECT 1 FROM account_move_line o
                          WHERE o.x_migrator_invoice_line_id = ail.id)""")
    # tax lines of posted invoices carry their invoice tax
    await db.execute("""
        UPDATE account_move_line aml
        SET exclude_from_invoice_tab = TRUE, x_migrator_invoice_tax_id = ait.id,
            sequence = ait.sequence, price_unit = ait.amount
        FROM account_invoice_tax ait
        JOIN account_move am ON am.x_migrator_invoice_id = ait.invoice_id
        WHERE aml.move_id = am.id AND aml.tax_line_id = ait.tax_id
          AND aml.account_id = ait.account_id AND aml.x_migrator_invoice_tax_id IS NULL
          AND aml.analytic_account_id IS NOT DISTINCT FROM ait.account_analytic_id""")
    # taxes of draft / cancelled invoices: lines with no amount, like their other lines
    await db.execute("""
        INSERT INTO account_move_line (move_id, company_id, journal_id, account_id, date,
            date_maturity, exclude_from_invoice_tab, sequence, name, quantity, price_unit,
            company_currency_id, currency_id,
            tax_line_id, analytic_account_id, partner_id, x_migrator_invoice_tax_id,
            parent_state, move_name, debit, credit, balance,
            create_uid, create_date, write_uid, write_date)
        SELECT am.id, ait.company_id, am.journal_id, ait.account_id,
            coalesce(ai.date, ai.date_invoice, am.date),
            coalesce(ai.date_due, ai.date, ai.date_invoice, am.date), TRUE, ait.sequence,
            coalesce(ait.name, '/'), 1,
            ait.amount, rc.currency_id,
            CASE WHEN rc.currency_id <> ai.currency_id THEN ai.currency_id END,
            ait.tax_id, ait.account_analytic_id,
            ai.commercial_partner_id, ait.id, am.state, am.name, 0, 0, 0,
            ait.create_uid, ait.create_date, ait.write_uid, ait.write_date
        FROM account_invoice_tax ait
        JOIN account_invoice ai ON ai.id = ait.invoice_id AND ai.state IN ('draft', 'cancel')
        JOIN account_move am ON am.x_migrator_invoice_id = ai.id
        LEFT JOIN res_company rc ON rc.id = ai.company_id
        WHERE NOT EXISTS (SELECT 1 FROM account_move_line o
                          WHERE o.x_migrator_invoice_tax_id = ait.id)""")

    # 3b. draft / cancelled invoices: their lines carry the amounts (Odoo 13+ recomputes
    #     a draft's lines from quantity x price and refuses an unbalanced entry), and the
    #     receivable / payable line balances them - what OpenUpgrade's
    #     compute_balance_for_draft_invoice_lines asks the ORM for, in SQL.
    await balance_draft_invoices(db, ai)

    # 4. links
    if await table_exists(db, "account_invoice_line_tax") and \
            await table_exists(db, "account_move_line_account_tax_rel"):
        await db.execute("""
            INSERT INTO account_move_line_account_tax_rel (account_move_line_id, account_tax_id)
            SELECT DISTINCT aml.id, t.tax_id FROM account_invoice_line_tax t
            JOIN account_move_line aml ON aml.x_migrator_invoice_line_id = t.invoice_line_id
            ON CONFLICT DO NOTHING""")
    for rel, col in (("account_analytic_tag_account_invoice_line_rel", "account_invoice_line_id"),):
        if await table_exists(db, rel) and \
                await table_exists(db, "account_analytic_tag_account_move_line_rel"):
            await db.execute(f"""
                INSERT INTO account_analytic_tag_account_move_line_rel
                    (account_move_line_id, account_analytic_tag_id)
                SELECT DISTINCT aml.id, r.account_analytic_tag_id FROM {rel} r
                JOIN account_move_line aml ON aml.x_migrator_invoice_line_id = r.{col}
                ON CONFLICT DO NOTHING""")
    # sale order lines and payments pointed at invoice (line) ids: now move (line) ids
    for rel, col, via in (
            ("sale_order_line_invoice_rel", "invoice_line_id",
             "SELECT x_migrator_invoice_line_id, id FROM account_move_line "
             "WHERE x_migrator_invoice_line_id IS NOT NULL"),
            ("account_invoice_payment_rel", "invoice_id",
             "SELECT x_migrator_invoice_id, id FROM account_move "
             "WHERE x_migrator_invoice_id IS NOT NULL")):
        if not await table_exists(db, rel):
            continue
        # the column pointed at the invoice tables; from v13 on it points at moves
        for fk in await db.fetch(
                "SELECT c.conname FROM pg_constraint c JOIN pg_attribute a "
                "ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
                "WHERE c.contype = 'f' AND c.conrelid = $1::regclass AND a.attname = $2",
                rel, col):
            await db.execute(f'ALTER TABLE {rel} DROP CONSTRAINT "{fk["conname"]}"')
        others = [c for c in await columns(db, rel) if c != col]
        keep = ", ".join(others)
        await db.execute(f"CREATE TEMP TABLE x_migrator_rel AS SELECT * FROM {rel}")
        await db.execute(f"DELETE FROM {rel}")
        await db.execute(f"""
            INSERT INTO {rel} ({keep}, {col})
            SELECT DISTINCT {", ".join("r." + c for c in others)}, m.new_id
            FROM x_migrator_rel r JOIN ({via}) AS m(old_id, new_id) ON m.old_id = r.{col}""")
        await db.execute("DROP TABLE x_migrator_rel")
    if "refund_invoice_id" in ai:
        await db.execute("""
            UPDATE account_move am SET reversed_entry_id = am2.id
            FROM account_invoice ai JOIN account_move am2 ON am2.x_migrator_invoice_id = ai.refund_invoice_id
            WHERE am.x_migrator_invoice_id = ai.id AND am.reversed_entry_id IS NULL""")
    await merge_records(db, "account.invoice", "account.move",
                        "SELECT x_migrator_invoice_id AS old_id, id AS new_id FROM account_move "
                        "WHERE x_migrator_invoice_id IS NOT NULL")
    await merge_records(db, "account.invoice.line", "account.move.line",
                        "SELECT x_migrator_invoice_line_id AS old_id, id AS new_id "
                        "FROM account_move_line WHERE x_migrator_invoice_line_id IS NOT NULL")

    # 5. every other move is a plain entry; v13 fills these for all lines
    await db.execute("UPDATE account_move SET type = 'entry' WHERE type IS NULL")
    await db.execute("UPDATE account_move SET partner_id = NULL "
                     "WHERE type = 'entry' AND partner_id IS NOT NULL")
    await db.execute("""
        UPDATE account_move am SET amount_total_signed = abs(s.total),
            amount_total = abs(s.total)
        FROM (SELECT move_id, sum(debit) AS total FROM account_move_line GROUP BY move_id) s
        WHERE s.move_id = am.id AND am.type = 'entry'""")
    await db.execute("""
        UPDATE account_move_line aml SET parent_state = am.state, move_name = am.name
        FROM account_move am WHERE am.id = aml.move_id""")


async def balance_draft_invoices(db, ai: set) -> None:
    aml = await columns(db, "account_move_line")
    has_cur = "amount_currency" in aml
    # sign of the invoice's own lines: debit on a bill / customer refund, credit otherwise;
    # rate = company currency per invoice currency (1 when they are the same).
    rate = ("coalesce(abs(ai.amount_total_company_signed) / "
            "nullif(abs(ai.amount_total_signed), 0), 1)"
            if {"amount_total_company_signed", "amount_total_signed"} <= ai else "1")
    # the company currency's decimals: stored as decimal_places in newer data, derived
    # from rounding (0.01 -> 2) in older; 2 when neither is there.
    places, cur_join = "2", ""
    cur = await columns(db, "res_currency")
    if "decimal_places" in cur:
        places = "coalesce(cur.decimal_places, 2)"
    elif "rounding" in cur:
        places = ("coalesce(greatest(0, ceil(-log(nullif(cur.rounding, 0))))::int, 2)")
    if places != "2":
        cur_join = "LEFT JOIN res_currency cur ON cur.id = rc.currency_id"
    drafts = f"""
        SELECT am.id AS move_id, ai.id AS invoice_id,
               CASE WHEN ai.type IN ('in_invoice', 'out_refund') THEN 1 ELSE -1 END AS sign,
               {rate} AS rate, {places} AS places,
               rc.currency_id AS company_currency
        FROM account_invoice ai
        JOIN account_move am ON am.x_migrator_invoice_id = ai.id
        LEFT JOIN res_company rc ON rc.id = ai.company_id
        {cur_join}
        WHERE ai.state IN ('draft', 'cancel')"""
    # product lines (price_subtotal) and tax lines (price_unit = the tax amount)
    await db.execute(f"""
        WITH d AS ({drafts}), v AS (
            SELECT aml.id, d.sign * coalesce(CASE WHEN aml.x_migrator_invoice_tax_id IS NOT NULL
                       THEN aml.price_unit ELSE aml.price_subtotal END, 0) AS amt,
                   d.rate, d.places
            FROM account_move_line aml JOIN d ON d.move_id = aml.move_id
            WHERE coalesce(aml.debit, 0) = 0 AND coalesce(aml.credit, 0) = 0
              AND (aml.x_migrator_invoice_line_id IS NOT NULL
                   OR aml.x_migrator_invoice_tax_id IS NOT NULL))
        UPDATE account_move_line aml SET
            balance = round(v.amt * v.rate, v.places),
            debit = greatest(round(v.amt * v.rate, v.places), 0),
            credit = greatest(-round(v.amt * v.rate, v.places), 0)
            {", amount_currency = CASE WHEN aml.currency_id IS NOT NULL THEN v.amt ELSE 0 END"
             if has_cur else ""}
        FROM v WHERE v.id = aml.id""")
    # the receivable / payable line: the rest, on the invoice's account and due date
    await db.execute(f"""
        WITH d AS ({drafts})
        INSERT INTO account_move_line (move_id, company_id, journal_id, account_id, date,
            date_maturity, exclude_from_invoice_tab, sequence, name, quantity,
            company_currency_id, currency_id, partner_id, parent_state, move_name,
            debit, credit, balance, {"amount_currency, " if has_cur else ""}price_unit,
            price_subtotal, price_total, create_uid, create_date, write_uid, write_date)
        SELECT am.id, ai.company_id, am.journal_id, ai.account_id, am.date,
            coalesce(ai.date_due, ai.date_invoice, am.date), TRUE, 9999, '', 1,
            d.company_currency, CASE WHEN d.company_currency <> ai.currency_id
                                     THEN ai.currency_id END,
            ai.commercial_partner_id, am.state, am.name,
            greatest(-t.bal, 0), greatest(t.bal, 0), -t.bal,
            {"CASE WHEN d.company_currency <> ai.currency_id THEN -t.cur ELSE 0 END,"
             if has_cur else ""}
            -t.cur, -t.cur, -t.cur,
            ai.create_uid, ai.create_date, ai.write_uid, ai.write_date
        FROM d
        JOIN account_invoice ai ON ai.id = d.invoice_id
        JOIN account_move am ON am.id = d.move_id
        JOIN LATERAL (SELECT sum(l.balance) AS bal,
                             sum({"CASE WHEN l.currency_id IS NOT NULL THEN l.amount_currency ELSE l.balance END"
                                  if has_cur else "l.balance"}) AS cur
                      FROM account_move_line l WHERE l.move_id = am.id) t ON true
        WHERE t.bal IS NOT NULL AND t.bal <> 0 AND ai.account_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM account_move_line o WHERE o.move_id = am.id
                          AND o.account_id = ai.account_id AND o.exclude_from_invoice_tab
                          AND o.x_migrator_invoice_line_id IS NULL
                          AND o.x_migrator_invoice_tax_id IS NULL)""")


def _per_type(table: str, amount: str, where: str = "") -> str:
    return (f"SELECT string_agg(t || ' ' || n || ' / ' || round(s, 2), '; ' ORDER BY t) FROM "
            f"(SELECT type AS t, count(*) AS n, coalesce(sum({amount}), 0) AS s "
            f"FROM {table} {where} GROUP BY type) x")


KNOWLEDGE = Knowledge(
    module="account",
    status="draft",
    source="OpenUpgrade 13.0 account/13.0.1.1 (spec only; SQL ours)",
    procedure=merge_invoices,
    ports=["compute_balance_for_draft_invoice_lines", "add_helper_invoice_move_rel", "create_account_invoice_amount_tax_company_signed",
           "create_account_move_new_columns", "fill_account_move_line", "migration_invoice_moves",
           "fill_account_move_reversed_entry_id", "fill_account_move_type",
           "_recompute_move_entries_totals", "fill_account_move_line_move_name",
           "_empty_move_partner_field", "fill_account_move_commercial_partner_id"],
    checks=[
        Check("invoices per type: count / total",
              _per_type("account_invoice", "amount_total"),
              _per_type("account_move", "amount_total", "WHERE x_migrator_invoice_id IS NOT NULL")),
        Check("invoices per type: count / open amount",
              _per_type("account_invoice", "residual"),
              _per_type("account_move", "amount_residual", "WHERE x_migrator_invoice_id IS NOT NULL")),
        Check("invoice lines",
              "SELECT count(*) FROM account_invoice_line",
              "SELECT count(*) FROM account_move_line WHERE x_migrator_invoice_line_id IS NOT NULL"),
    ],
    notes=[
        "draft / cancelled invoices: line amounts and the receivable/payable line are built "
        "in SQL (balance_draft_invoices) so the entry balances as Odoo 13+ requires",
        "v10 layout categories (sections on invoices) are not turned into section lines yet",
        "account.invoice references in ir_property ('account.invoice,ID') are not rewritten",
    ],
)
