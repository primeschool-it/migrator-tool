"""account_tax_repartition_line: v16.0 -> v20.0

v16 hangs each line on its tax through one of two columns:

  invoice_tax_id  - the line applies to invoices
  refund_tax_id   - the line applies to credit notes

Odoo 17 merged them (still so in 20):

  tax_id          - the tax, whichever document
  document_type   - invoice | refund  (required)

Copied as-is, document_type arrives empty and the whole table fails NOT NULL.

tax_id is a source tax id here; the load translates it to the target's tax like any
mapped foreign key (migration_service: transformation outputs are translated too).

Matching: the template's taxes already have their own lines, and a source tax that was
matched to a template tax must update those lines rather than add a second set (a tax
with two base lines doubles its base). A line is recognised by its tax, document type,
role and sequence. factor_percent is left out: v16 stores it as float and v20 as
numeric, which compare unequal as text.

A v16 line with neither column set belongs to no tax; it is kept as an invoice line
with no tax (tax_id is optional in v20) rather than failing the table.
"""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation


def compute_tax_id(row: dict):
    if row.get("tax_id") is not None:
        return row["tax_id"]  # already v20 shape
    return row.get("invoice_tax_id") or row.get("refund_tax_id")


def compute_document_type(row: dict) -> str:
    if row.get("document_type") in ("invoice", "refund"):
        return row["document_type"]
    if row.get("invoice_tax_id") is None and row.get("refund_tax_id") is not None:
        return "refund"
    return "invoice"


@register_transformation
class AccountTaxRepartitionLineTransformation(BaseTransformation):
    source_version = "16.0"
    target_version = "20.0"
    table_name = "account_tax_repartition_line"
    default_matching_columns = ["tax_id", "document_type", "repartition_type", "sequence"]

    def get_field_transformations(self):
        # document_type first: both read the v16 columns, neither reads the other.
        return {
            "document_type": FieldTransformation(
                target_field="document_type",
                source_fields=["invoice_tax_id", "refund_tax_id"],
                transform_fn=compute_document_type,
                description="v16 invoice_tax_id / refund_tax_id -> v20 document_type",
            ),
            "tax_id": FieldTransformation(
                target_field="tax_id",
                source_fields=["invoice_tax_id", "refund_tax_id"],
                transform_fn=compute_tax_id,
                description="v16 invoice_tax_id / refund_tax_id -> v20 tax_id",
            ),
        }
