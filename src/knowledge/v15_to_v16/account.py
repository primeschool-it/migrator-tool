"""account, 15.0 -> 16.0: an account's kind, and what a move line is.

Odoo 16 dropped the account type records (account_account_type, linked by user_type_id):
an account says its kind itself in account_type (required). Filled from the old type's
xmlid; a type Odoo did not ship (no xmlid) is read from its own kind and group instead of
OpenUpgrade's blanket 'off_balance', so a custom expense type stays an expense.
include_initial_balance comes from the old type; internal_group follows account_type.

Odoo 16 dropped exclude_from_invoice_tab: every line has a display_type - 'product' (an
invoice line, or any line of a plain entry), 'tax', 'payment_term' (receivable / payable of
an invoice), plus the section/note lines that already had one. Tax and payment-term lines
have quantity 0.

Spec: OpenUpgrade 16.0 account/16.0.1.2 pre-migration _fill_account_account_type,
_fill_account_account_include_initial_balance, _account_move_fast_fill_display_type.
Ours reads the account kind through account_account_type (v16's account_type does not
exist yet at this step).
"""

from src.knowledge import Knowledge, none_left
from src.services.version_steps import add_columns, columns

INVOICES = "('out_invoice', 'out_refund', 'in_invoice', 'in_refund', 'out_receipt', 'in_receipt')"


# Odoo's own v15 type records -> v16 account_type (OpenUpgrade's table).
TYPE_BY_XMLID = {
    "data_account_type_receivable": "asset_receivable",
    "data_account_type_payable": "liability_payable",
    "data_account_type_liquidity": "asset_cash",
    "data_account_type_credit_card": "liability_credit_card",
    "data_account_type_current_assets": "asset_current",
    "data_account_type_non_current_assets": "asset_non_current",
    "data_account_type_prepayments": "asset_prepayments",
    "data_account_type_fixed_assets": "asset_fixed",
    "data_account_type_current_liabilities": "liability_current",
    "data_account_type_non_current_liabilities": "liability_non_current",
    "data_account_type_equity": "equity",
    "data_unaffected_earnings": "equity_unaffected",
    "data_account_type_revenue": "income",
    "data_account_type_other_income": "income_other",
    "data_account_type_expenses": "expense",
    "data_account_type_depreciation": "expense_depreciation",
    "data_account_type_direct_costs": "expense_direct_cost",
    "account_type_off_balance": "off_balance",
}
# A type without one of those xmlids: by its kind first, then its group.
BY_KIND = {"receivable": "asset_receivable", "payable": "liability_payable",
           "liquidity": "asset_cash"}
BY_GROUP = {"asset": "asset_current", "liability": "liability_current", "equity": "equity",
            "income": "income", "expense": "expense", "off_balance": "off_balance"}
NO_INITIAL_BALANCE = ("income", "income_other", "expense", "expense_depreciation",
                      "expense_direct_cost", "off_balance")


def _case(column: str, mapping: dict) -> str:
    whens = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in mapping.items())
    return f"CASE {column} {whens} END"


async def fill_account_type(db, table: str = "account_account") -> None:
    cols = await columns(db, table)
    if not cols or "user_type_id" not in cols:
        return
    await add_columns(db, table, [("account_type", "varchar")])
    # Data upgraded from an older version may lack a type column Odoo added later
    # (internal_group came in 13.0; the steps do not invent it).
    type_cols = await columns(db, "account_account_type")
    by = [_case("d.name", TYPE_BY_XMLID)]
    by += [_case(f"t.{c}", m) for c, m in (("type", BY_KIND), ("internal_group", BY_GROUP))
           if c in type_cols]
    await db.execute(f"""
        UPDATE {table} a SET account_type = COALESCE({", ".join(by)}, 'off_balance')
        FROM account_account_type t
        LEFT JOIN ir_model_data d
          ON d.model = 'account.account.type' AND d.module = 'account' AND d.res_id = t.id
        WHERE t.id = a.user_type_id AND a.account_type IS NULL""")
    # An account without a type at all (should not exist: user_type_id was required).
    await db.execute(f"UPDATE {table} SET account_type = 'off_balance' "
                     "WHERE account_type IS NULL")
    if table != "account_account":
        return
    await add_columns(db, table, [("include_initial_balance", "boolean"),
                                  ("internal_group", "varchar")])
    if "include_initial_balance" in type_cols:
        await db.execute(f"""
            UPDATE {table} a SET include_initial_balance = t.include_initial_balance
            FROM account_account_type t
            WHERE t.id = a.user_type_id AND a.include_initial_balance IS NULL""")
    await db.execute(f"""
        UPDATE {table} SET include_initial_balance = account_type NOT IN {NO_INITIAL_BALANCE}
        WHERE include_initial_balance IS NULL""")
    await db.execute(f"""
        UPDATE {table} SET internal_group = CASE WHEN account_type = 'off_balance'
            THEN 'off_balance' ELSE split_part(account_type, '_', 1) END
        WHERE internal_group IS NULL""")


async def fill_display_type(db) -> None:
    await add_columns(db, "account_move_line", [("display_type", "varchar")])
    kind = ("(SELECT t.type FROM account_account a JOIN account_account_type t "
            "ON t.id = a.user_type_id WHERE a.id = aml.account_id)")
    if "user_type_id" not in await columns(db, "account_account"):
        kind = "(SELECT a.internal_type FROM account_account a WHERE a.id = aml.account_id)"
    await db.execute(f"""
        UPDATE account_move_line aml SET display_type = CASE
            WHEN am.move_type NOT IN {INVOICES} THEN 'product'
            WHEN aml.tax_line_id IS NOT NULL THEN 'tax'
            WHEN {kind} IN ('receivable', 'payable') THEN 'payment_term'
            ELSE 'product' END
        FROM account_move am
        WHERE am.id = aml.move_id AND aml.display_type IS NULL""")
    await db.execute("UPDATE account_move_line SET quantity = 0 "
                     "WHERE display_type IN ('tax', 'payment_term') "
                     "AND quantity IS DISTINCT FROM 0")


async def upgrade_account(db) -> None:
    from src.knowledge.v15_to_v16.analytic import fill_analytic_distribution
    # account_type first: display_type reads the old type, which stays in place.
    await fill_account_type(db, "account_account")
    await fill_account_type(db, "account_account_template")
    await fill_display_type(db)
    await fill_analytic_distribution(db, "account_move_line",
                                     "account_analytic_tag_account_move_line_rel",
                                     "account_move_line_id")
    await fill_analytic_distribution(db, "account_reconcile_model_line",
                                     "account_reconcile_model_analytic_tag_rel",
                                     "account_reconcile_model_line_id")


KNOWLEDGE = Knowledge(
    module="account",
    status="draft",
    source="OpenUpgrade 16.0 account/16.0.1.2 pre-migration (spec only; SQL ours)",
    procedure=upgrade_account,
    ports=["_fill_account_account_type", "_fill_account_account_include_initial_balance",
           "_account_move_fast_fill_display_type", "fill_analytic_distribution"],
    checks=[
        none_left("accounts without account_type", "account_account", "account_type IS NULL"),
    ],
    notes=[
        "lines Odoo had grouped (exclude_from_invoice_tab, not tax / payment term) become "
        "'product' as in OpenUpgrade: an invoice can then show them next to its own lines",
    ],
)
