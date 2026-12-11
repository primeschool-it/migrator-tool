"""account_move: v16.0 -> v20.0

`document_tax_mode` (tax_excluded | tax_included) is new in Odoo 20: whether the prices
of an invoice include its taxes. v16 has no such column - tax-included pricing was a
property of each tax. The database requires it on every invoice, credit note and
receipt:

    account_move_check_document_tax_mode_set:
      move_type NOT IN (out_invoice, out_refund, out_receipt,
                        in_invoice, in_refund, in_receipt)
      OR document_tax_mode IS NOT NULL

Odoo fills it in Python, not as a database default (addons/account/models/
account_move.py, `_compute_document_tax_mode`):

    if not move.is_invoice(include_receipts=True): None
    elif not move.document_tax_mode: company.account_price_include

so the load, which writes to the database directly, must do the same: an invoice type
gets its (target) company's "Default Sales Price Include", anything else stays empty.
The stored amounts are copied as they were, so no total changes.
"""

from ..base import BaseTransformation, FieldTransformation
from ..lookups import company_map
from ..registry import register_transformation

INVOICE_TYPES = {"out_invoice", "out_refund", "out_receipt",
                 "in_invoice", "in_refund", "in_receipt"}
# res_company.account_price_include's own default in Odoo 20.
FALLBACK = "tax_excluded"


@register_transformation
class AccountMoveTransformation(BaseTransformation):
    source_version = "16.0"
    target_version = "20.0"
    table_name = "account_move"

    def __init__(self):
        self.companies = {}
        self.price_include = {}

    async def prefetch(self, source_db, target_db) -> None:
        self.companies = await company_map(source_db, target_db)
        try:
            self.price_include = {
                r["id"]: r["account_price_include"]
                for r in await target_db.fetch(
                    "SELECT id, account_price_include FROM res_company")
            }
        except Exception:  # noqa: BLE001 - column missing: Odoo's own default applies
            self.price_include = {}

    def document_tax_mode(self, row: dict):
        if row.get("document_tax_mode") in ("tax_excluded", "tax_included"):
            return row["document_tax_mode"]  # already v20 shape
        if row.get("move_type") not in INVOICE_TYPES:
            return None
        company = self.companies.get(row.get("company_id"))
        return self.price_include.get(company) or FALLBACK

    def get_field_transformations(self):
        return {
            "document_tax_mode": FieldTransformation(
                target_field="document_tax_mode",
                source_fields=["move_type", "company_id"],
                transform_fn=self.document_tax_mode,
                description="v20 document_tax_mode: invoices get the company's "
                            "account_price_include (Odoo 20 _compute_document_tax_mode)",
            ),
        }
