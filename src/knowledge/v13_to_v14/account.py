"""account, 13.0 -> 14.0: invoice fields renamed; payments and statement lines become entries.

In 14.0 account.payment and account.bank.statement.line _inherit account.move: each one IS
a journal entry (move_id, required) and the entry points back (account_move.payment_id /
statement_line_id). Before, the link was only on the entry's lines (aml.payment_id /
statement_line_id).

- payment.move_id from its lines; an old internal transfer ('transfer') had two entries -
  the one in its own journal stays its entry, the other gets a new counterpart payment
  (inbound into the destination journal), both is_internal_transfer;
- a payment without an entry (draft / cancelled, or a posted one whose entry was deleted)
  gets an empty entry: draft, or cancel (a "posted" one without entry is cancelled);
- the payment's memo (communication) goes to the entry's narration; partner_type is
  required (customer when empty); the entry takes the payment's currency;
- statement line move_id from its lines, the entry's statement_line_id back.

is_matched / is_reconciled and the amounts Odoo stores on the entry are computed fields:
the Odoo recompute pass fills them.

Spec: OpenUpgrade 14.0 account/14.0.1.1 pre-migration convert_fields (renames),
add_move_id_field_account_payment, add_move_id_field_account_bank_statement_line,
fill_empty_partner_type_account_payment; post-migration fill_payment_id_and_statement_line_id_fields,
pass_payment_to_journal_entry_narration, create_new_counterpart_account_payment_transfer,
map_account_payment_transfer, fill_account_payment_with_no_move. Our SQL; the entry for a
payment without one is written directly (OpenUpgrade goes through the ORM).
"""

from src.knowledge import Knowledge, none_left
from src.services.version_steps import add_columns, columns


async def link_payments(db) -> None:
    pay = await columns(db, "account_payment")
    if not pay:
        return
    await add_columns(db, "account_payment", [("move_id", "integer"),
                                              ("is_internal_transfer", "boolean")])
    await add_columns(db, "account_move", [("payment_id", "integer")])
    if "partner_type" in pay:
        await db.execute("UPDATE account_payment SET partner_type = 'customer' "
                         "WHERE partner_type IS NULL")

    # Its entry: the one in the payment's own journal first (a transfer has two).
    own = "am.journal_id = ap.journal_id" if "journal_id" in pay else "true"
    await db.execute(f"""
        UPDATE account_payment ap SET move_id = (
            SELECT am.id FROM account_move_line aml JOIN account_move am ON am.id = aml.move_id
            WHERE aml.payment_id = ap.id
            ORDER BY ({own}) DESC, am.id LIMIT 1)
        WHERE ap.move_id IS NULL""")
    await db.execute("""
        UPDATE account_move am SET payment_id = ap.id
        FROM account_payment ap WHERE am.id = ap.move_id AND am.payment_id IS NULL""")

    # Old internal transfers: the second entry gets its own (counterpart) payment.
    if "payment_type" in pay:
        copied = sorted(pay - {"id", "move_id", "payment_type", "is_internal_transfer"}
                        - ({"journal_id"} if "journal_id" in pay else set()))
        extra = ", journal_id" if "journal_id" in pay else ""
        extra_val = ", am.journal_id" if "journal_id" in pay else ""
        cols = "".join(f', "{c}"' for c in copied)
        vals = "".join(f', ap."{c}"' for c in copied)
        await db.execute(f"""
            WITH other AS (
                SELECT DISTINCT ON (am.id) am.id AS move_id, ap.id AS payment_id
                FROM account_payment ap
                JOIN account_move_line aml ON aml.payment_id = ap.id
                JOIN account_move am ON am.id = aml.move_id
                WHERE ap.payment_type = 'transfer' AND am.id <> ap.move_id
                  AND am.payment_id IS NULL)
            INSERT INTO account_payment (move_id, payment_type, is_internal_transfer{extra}{cols})
            SELECT o.move_id, 'inbound', true{extra_val}{vals}
            FROM other o JOIN account_payment ap ON ap.id = o.payment_id
            JOIN account_move am ON am.id = o.move_id""")
        await db.execute("""
            UPDATE account_move am SET payment_id = ap.id
            FROM account_payment ap WHERE am.id = ap.move_id AND am.payment_id IS NULL""")
        await db.execute("UPDATE account_payment SET payment_type = 'outbound', "
                         "is_internal_transfer = true WHERE payment_type = 'transfer'")
    await db.execute("UPDATE account_payment SET is_internal_transfer = false "
                     "WHERE is_internal_transfer IS NULL")

    await _entries_for_payments_without_one(db, pay)

    if "communication" in pay:
        await db.execute("""
            UPDATE account_move am SET narration = CASE
                WHEN COALESCE(am.narration, '') = '' THEN ap.communication
                ELSE am.narration || ' ' || ap.communication END
            FROM account_payment ap
            WHERE ap.move_id = am.id AND COALESCE(ap.communication, '') <> ''
              AND position(ap.communication IN COALESCE(am.narration, '')) = 0""")
    if "currency_id" in pay:
        await db.execute("""
            UPDATE account_move am SET currency_id = ap.currency_id
            FROM account_payment ap
            WHERE am.id = ap.move_id AND ap.currency_id IS NOT NULL
              AND am.currency_id IS DISTINCT FROM ap.currency_id""")


async def _entries_for_payments_without_one(db, pay: set) -> None:
    if not await db.fetchval("SELECT count(*) FROM account_payment WHERE move_id IS NULL"):
        return
    if not {"journal_id", "state"} <= pay:
        return   # nothing to build the entry from; the check reports them
    move = await columns(db, "account_move")
    date = "COALESCE(ap.payment_date, ap.create_date::date, now()::date)" \
        if "payment_date" in pay else "COALESCE(ap.create_date::date, now()::date)"
    vals = {
        "name": "'/'",
        "state": "CASE WHEN ap.state = 'draft' THEN 'draft' ELSE 'cancel' END",
        "date": date,
        "journal_id": "ap.journal_id",
        "company_id": "aj.company_id",
        "currency_id": "COALESCE(ap.currency_id, aj.currency_id, rc.currency_id)",
        "move_type": "'entry'",
        "payment_id": "ap.id",
        "partner_id": "ap.partner_id" if "partner_id" in pay else None,
        "ref": "ap.communication" if "communication" in pay else None,
        "create_uid": "ap.create_uid", "create_date": "ap.create_date",
        "write_uid": "ap.write_uid", "write_date": "ap.write_date",
    }
    vals = {k: v for k, v in vals.items() if v and k in move}
    await db.execute(f"""
        INSERT INTO account_move ({", ".join(vals)})
        SELECT {", ".join(vals.values())}
        FROM account_payment ap
        JOIN account_journal aj ON aj.id = ap.journal_id
        JOIN res_company rc ON rc.id = aj.company_id
        WHERE ap.move_id IS NULL""")
    await db.execute("""
        UPDATE account_payment ap SET move_id = am.id
        FROM account_move am WHERE am.payment_id = ap.id AND ap.move_id IS NULL""")


async def link_statement_lines(db) -> None:
    if not await columns(db, "account_bank_statement_line"):
        return
    await add_columns(db, "account_bank_statement_line", [("move_id", "integer")])
    # The link was on the entry's lines (aml.statement_line_id) - or, in data from v10, on
    # the entry itself (account_move.statement_line_id). Whichever the data has.
    if "statement_line_id" in await columns(db, "account_move_line"):
        await db.execute("""
            UPDATE account_bank_statement_line absl SET move_id = (
                SELECT min(aml.move_id) FROM account_move_line aml
                WHERE aml.statement_line_id = absl.id)
            WHERE absl.move_id IS NULL""")
    if "statement_line_id" in await columns(db, "account_move"):
        await db.execute("""
            UPDATE account_bank_statement_line absl SET move_id = (
                SELECT min(am.id) FROM account_move am WHERE am.statement_line_id = absl.id)
            WHERE absl.move_id IS NULL""")
    await add_columns(db, "account_move", [("statement_line_id", "integer")])
    await db.execute("""
        UPDATE account_move am SET statement_line_id = absl.id
        FROM account_bank_statement_line absl
        WHERE am.id = absl.move_id AND am.statement_line_id IS NULL""")


async def fill_line_currency(db) -> None:
    """14.0: every journal item has a currency (required from 15/16); before, it was set
    only for a foreign one. Company currency, with the residual in it."""
    aml = await columns(db, "account_move_line")
    if not {"currency_id", "company_currency_id"} <= aml:
        return
    residual = (", amount_residual_currency = amount_residual"
                if {"amount_residual_currency", "amount_residual"} <= aml else "")
    await db.execute("ALTER TABLE account_move_line DROP CONSTRAINT IF EXISTS "
                     "account_move_line_check_amount_currency_balance_sign")
    await db.execute(f"UPDATE account_move_line SET currency_id = company_currency_id"
                     f"{residual} WHERE currency_id IS NULL")
    if {"amount_currency", "debit", "credit"} <= aml:
        # amount_currency is in the line's currency - for the company's, debit - credit.
        await db.execute("""
            UPDATE account_move_line SET amount_currency = debit - credit
            WHERE currency_id = company_currency_id AND debit + credit > 0
              AND COALESCE(amount_currency, 0) = 0""")


async def fill_partial_amounts(db) -> None:
    """14.0: a reconciliation keeps its amount in each side's currency
    (debit/credit_amount_currency, debit/credit_currency_id - Odoo's open-amount compute
    adds them and fails on an empty one). Taken from the old amount_currency when set,
    else the amount; each side's currency from its journal item (filled just before)."""
    have = await columns(db, "account_partial_reconcile")
    if not have:
        return
    await add_columns(db, "account_partial_reconcile", [
        ("debit_amount_currency", "numeric"), ("credit_amount_currency", "numeric"),
        ("debit_currency_id", "integer"), ("credit_currency_id", "integer")])
    amount = ("COALESCE(NULLIF(p.amount_currency, 0), p.amount)"
              if "amount_currency" in have else "p.amount")
    for side in ("debit", "credit"):
        await db.execute(f"""
            UPDATE account_partial_reconcile p SET
                {side}_amount_currency = CASE WHEN l.currency_id = l.company_currency_id
                    THEN p.amount ELSE {amount} END,
                {side}_currency_id = COALESCE(p.{side}_currency_id, l.currency_id)
            FROM account_move_line l
            WHERE l.id = p.{side}_move_id AND p.{side}_amount_currency IS NULL""")
        await db.execute(f"""
            UPDATE account_partial_reconcile p SET {side}_amount_currency = {amount}
            WHERE p.{side}_amount_currency IS NULL""")


async def fill_payment_reconciliation(db) -> None:
    """14.0 stores on the payment whether it is reconciled (its receivable / payable side
    fully matched with invoices) and matched (its bank side on the bank account). Before
    14.0 a payment posted straight to the bank account, so `matched` is whether its entry
    has a bank (liquidity) line; `reconciled` whether its other reconcilable lines have
    nothing open (no such line: nothing open, as Odoo computes it). A payment of 0 is
    both."""
    pay = await columns(db, "account_payment")
    if not pay or "move_id" not in pay:
        return
    await add_columns(db, "account_payment", [("is_reconciled", "boolean"),
                                              ("is_matched", "boolean")])
    acc = await columns(db, "account_account")
    if "user_type_id" in acc:
        liq = ("EXISTS (SELECT 1 FROM account_account_type t WHERE t.id = a.user_type_id "
               "AND t.type = 'liquidity')")
    elif "internal_type" in acc:
        liq = "a.internal_type = 'liquidity'"
    else:
        liq = "a.account_type = 'asset_cash'"
    await db.execute(f"""
        WITH s AS (
            SELECT ap.id,
                   bool_or({liq}) AS matched,
                   round(coalesce(sum(CASE WHEN a.reconcile AND NOT ({liq})
                                           THEN abs(coalesce(aml.amount_residual, 0))
                                           ELSE 0 END), 0), 2) = 0 AS reconciled
            FROM account_payment ap
            JOIN account_move_line aml ON aml.move_id = ap.move_id
            JOIN account_account a ON a.id = aml.account_id
            GROUP BY ap.id)
        UPDATE account_payment ap SET is_reconciled = s.reconciled, is_matched = s.matched
        FROM s WHERE s.id = ap.id AND ap.is_reconciled IS NULL""")
    await db.execute("UPDATE account_payment SET is_reconciled = true, is_matched = true "
                     "WHERE round(coalesce(amount, 0), 2) = 0")
    await db.execute("UPDATE account_payment SET is_reconciled = coalesce(is_reconciled, true), "
                     "is_matched = coalesce(is_matched, false)")


async def payments_and_statements(db) -> None:
    await link_payments(db)
    await link_statement_lines(db)
    await fill_line_currency(db)
    await fill_partial_amounts(db)
    await fill_payment_reconciliation(db)


KNOWLEDGE = Knowledge(
    module="account",
    status="draft",
    source="OpenUpgrade 14.0 account/14.0.1.1 (spec only; SQL ours)",
    rename_fields=[
        ("account.move", "type", "move_type"),
        ("account.move", "invoice_payment_state", "payment_state"),
        ("account.move", "invoice_payment_ref", "payment_reference"),
        ("account.move", "invoice_partner_bank_id", "partner_bank_id"),
        ("account.move", "invoice_sent", "is_move_sent"),
        ("account.move.line", "tag_ids", "tax_tag_ids"),
        ("account.bank.statement.line", "name", "payment_ref"),
        ("account.cash.rounding", "account_id", "profit_account_id"),
        ("account.group", "code_prefix", "code_prefix_start"),
    ],
    rename_tables=[
        ("account_account_type_rel", "journal_account_control_rel"),
        ("account_journal_type_rel", "journal_account_type_control_rel"),
    ],
    procedure=payments_and_statements,
    ports=["convert_fields", "add_move_id_field_account_payment",
           "add_move_id_field_account_bank_statement_line",
           "fill_empty_partner_type_account_payment",
           "fill_payment_id_and_statement_line_id_fields",
           "pass_payment_to_journal_entry_narration",
           "create_new_counterpart_account_payment_transfer",
           "map_account_payment_transfer", "fill_account_payment_with_no_move",
           "fill_account_move_line_currency_id", "fill_account_move_line_amounts",
           "fill_partial_reconcile_debit_and_credit_amounts",
           "fill_account_payment_reconciliation"],
    checks=[
        none_left("payments without a journal entry", "account_payment", "move_id IS NULL"),
        none_left("reconciliations without amounts in currency", "account_partial_reconcile",
                  "debit_amount_currency IS NULL OR credit_amount_currency IS NULL"),
        none_left("journal items without the company currency", "account_move_line",
                  "company_currency_id IS NULL AND company_id IS NOT NULL"),
        none_left("journal items without a currency", "account_move_line",
                  "currency_id IS NULL AND company_currency_id IS NOT NULL"),
    ],
    notes=[
        "bank statement line currency_id/journal_currency_id swap not done yet",
    ],
)
