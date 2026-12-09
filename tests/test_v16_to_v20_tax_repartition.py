"""v16 repartition lines (invoice_tax_id / refund_tax_id) get v20's tax_id + document_type.

A stage-2 run failed with "document_type is required and arrived empty" and rolled the
table back.
"""

import pytest

from src.transformations.registry import get_registry


def _t():
    t = get_registry().get_transformation("16.0", "20.0", "account_tax_repartition_line")
    assert t is not None
    return t


@pytest.mark.parametrize("inv, ref, tax, doc", [
    (7, None, 7, "invoice"),
    (None, 7, 7, "refund"),
    (None, None, None, "invoice"),   # belongs to no tax: kept, never fails the table
])
def test_columns_are_merged(inv, ref, tax, doc):
    row = _t().transform({"invoice_tax_id": inv, "refund_tax_id": ref})
    assert row["tax_id"] == tax
    assert row["document_type"] == doc


def test_template_lines_are_recognised_not_duplicated():
    # A matched tax already has the template's lines; a second set doubles its base.
    assert _t().default_matching_columns == [
        "tax_id", "document_type", "repartition_type", "sequence"]
