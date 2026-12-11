"""product_supplierinfo: v16.0 -> v20.0

`uom_id` (the unit of the vendor's price and minimum quantity) is new and required in
Odoo 20. v16 had no column: a vendor price was in the product's *purchase* unit
(`product_template.uom_po_id`; the supplierinfo field `product_uom` was only a related
field). Odoo 20 removed the separate purchase unit, and its compute
(`_compute_uom_id`) would take the product's sales unit - but the v16 price is per
purchase unit, so that is the unit carried over. Falls back to the template's `uom_id`.

The value is a source unit id; it is translated like any unit link (xmlid etc.).
"""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation


@register_transformation
class ProductSupplierinfoTransformation(BaseTransformation):
    source_version = "16.0"
    target_version = "20.0"
    table_name = "product_supplierinfo"

    def __init__(self):
        self.tmpl_uom, self.product_tmpl = {}, {}

    async def prefetch(self, source_db, target_db) -> None:
        self.tmpl_uom = {r["id"]: r["uom_po_id"] or r["uom_id"] for r in await source_db.fetch(
            "SELECT id, uom_id, uom_po_id FROM product_template")}
        self.product_tmpl = {r["id"]: r["product_tmpl_id"] for r in await source_db.fetch(
            "SELECT id, product_tmpl_id FROM product_product")}

    def uom_id(self, row: dict):
        if row.get("uom_id"):
            return row["uom_id"]
        tmpl = row.get("product_tmpl_id") or self.product_tmpl.get(row.get("product_id"))
        return self.tmpl_uom.get(tmpl)

    def get_field_transformations(self):
        return {"uom_id": FieldTransformation(
            target_field="uom_id", source_fields=["product_tmpl_id", "product_id"],
            transform_fn=self.uom_id,
            description="v16 purchase unit of the product -> v20 supplierinfo uom_id")}
