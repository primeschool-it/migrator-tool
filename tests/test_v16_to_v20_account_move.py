"""v20 requires document_tax_mode on invoices; v16 has none. Stage 3 failed with
account_move_check_document_tax_mode_set on INV/2026/00001."""

import pytest

from src.transformations.registry import get_registry


def _t(price_include="tax_excluded"):
    t = get_registry().get_transformation("16.0", "20.0", "account_move")
    assert t is not None
    t.companies, t.price_include = {1: 3}, {3: price_include}
    return t


@pytest.mark.parametrize("move_type", ["out_invoice", "out_refund", "out_receipt",
                                       "in_invoice", "in_refund", "in_receipt"])
def test_invoice_types_get_the_company_setting(move_type):
    row = _t("tax_included").transform({"move_type": move_type, "company_id": 1})
    assert row["document_tax_mode"] == "tax_included"


def test_other_entries_stay_empty():
    assert _t().transform({"move_type": "entry", "company_id": 1})["document_tax_mode"] is None


def test_unknown_company_falls_back_to_odoo_default():
    row = _t().transform({"move_type": "out_invoice", "company_id": 99})
    assert row["document_tax_mode"] == "tax_excluded"
