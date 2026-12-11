"""sale_order: v16.0 -> v20.0

`document_tax_mode` is new in Odoo 20 and required (NOT NULL) on every order. Odoo
computes it in Python (addons/sale/models/sale_order.py, `_compute_document_tax_mode`):
the company's `account_price_include`. Same rule as account_move, without the
invoice-type condition. Stored amounts are copied as they were.
"""

from ..base import BaseTransformation, FieldTransformation
from ..lookups import company_map
from ..registry import register_transformation
from .account_move import FALLBACK


@register_transformation
class SaleOrderTransformation(BaseTransformation):
    source_version = "16.0"
    target_version = "20.0"
    table_name = "sale_order"

    def __init__(self):
        self.companies, self.price_include = {}, {}

    async def prefetch(self, source_db, target_db) -> None:
        self.companies = await company_map(source_db, target_db)
        try:
            self.price_include = {r["id"]: r["account_price_include"] for r in await target_db.fetch(
                "SELECT id, account_price_include FROM res_company")}
        except Exception:  # noqa: BLE001 - column missing: Odoo's own default applies
            self.price_include = {}

    def document_tax_mode(self, row: dict):
        if row.get("document_tax_mode") in ("tax_excluded", "tax_included"):
            return row["document_tax_mode"]
        return self.price_include.get(self.companies.get(row.get("company_id"))) or FALLBACK

    def get_field_transformations(self):
        return {"document_tax_mode": FieldTransformation(
            target_field="document_tax_mode", source_fields=["company_id"],
            transform_fn=self.document_tax_mode,
            description="v20 document_tax_mode: the company's account_price_include")}
