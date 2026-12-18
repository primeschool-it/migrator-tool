"""account, 15.0 -> 16.0: what a move line is, said by display_type.

Odoo 16 dropped exclude_from_invoice_tab: every line has a display_type - 'product' (an
invoice line, or any line of a plain entry), 'tax', 'payment_term' (receivable / payable of
an invoice), plus the section/note lines that already had one. Tax and payment-term lines
have quantity 0.

Spec: OpenUpgrade 16.0 account/16.0.1.2 pre-migration _account_move_fast_fill_display_type.
Ours reads the account kind through account_account_type (v16's account_type does not
exist yet at this step).
"""

from src.knowledge import Knowledge
from src.services.version_steps import add_columns, columns

INVOICES = "('out_invoice', 'out_refund', 'in_invoice', 'in_refund', 'out_receipt', 'in_receipt')"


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


KNOWLEDGE = Knowledge(
    module="account",
    status="draft",
    source="OpenUpgrade 16.0 account/16.0.1.2 pre-migration (spec only; SQL ours)",
    procedure=fill_display_type,
    ports=["_account_move_fast_fill_display_type"],
    notes=[
        "lines Odoo had grouped (exclude_from_invoice_tab, not tax / payment term) become "
        "'product' as in OpenUpgrade: an invoice can then show them next to its own lines",
        "v16 analytic_distribution (json) replaces analytic_account_id / tags - not done yet",
        "v16 account_type replaces user_type_id - not done yet",
    ],
)
