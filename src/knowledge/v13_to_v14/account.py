"""account, 13.0 -> 14.0: invoice fields renamed.

Spec: OpenUpgrade 14.0 account/14.0.1.1 pre-migration convert_fields (renames only).
Payments becoming journal entries (account.payment _inherits account.move in 14) is NOT
here yet - see TODO "13 -> 14: payments".
"""

from src.knowledge import Knowledge

KNOWLEDGE = Knowledge(
    module="account",
    status="draft",
    source="OpenUpgrade 14.0 account/14.0.1.1 pre-migration convert_fields",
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
    notes=[
        "account.payment becomes a journal entry (move_id, _inherits) - not done yet",
        "bank statement line currency_id/journal_currency_id swap not done yet",
    ],
)
