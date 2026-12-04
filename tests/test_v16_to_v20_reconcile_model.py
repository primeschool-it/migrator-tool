"""v16 reconciliation models get v20's rule_type values and a required trigger."""

import pytest

from src.transformations.registry import get_registry


def _t():
    t = get_registry().get_transformation("16.0", "20.0", "account_reconcile_model")
    assert t is not None
    return t


@pytest.mark.parametrize("rule_type, auto, expected_type, expected_trigger", [
    ("invoice_matching", True, "matching_rule", "auto_reconcile"),
    ("invoice_matching", False, "matching_rule", "manual"),
    ("writeoff_suggestion", None, "reco_model", "manual"),
    ("writeoff_suggestion", True, "reco_model", "auto_reconcile"),
    ("writeoff_button", True, "reco_model", "manual"),
])
def test_values_are_translated(rule_type, auto, expected_type, expected_trigger):
    row = _t().transform({"rule_type": rule_type, "auto_reconcile": auto})
    assert row["rule_type"] == expected_type
    assert row["trigger"] == expected_trigger


@pytest.mark.parametrize("rule_type, auto", [
    ("something_custom", True),   # unknown type: never automate by guess
    (None, True),
    ("invoice_matching", None),   # flag missing: meaning unknown
])
def test_undeterminable_rows_get_the_stored_fallbacks(rule_type, auto):
    row = _t().transform({"rule_type": rule_type, "auto_reconcile": auto})
    assert row["trigger"] == "manual"
    assert row["rule_type"] in ("matching_rule", "reco_model")


def test_unknown_rule_type_falls_back_to_odoo_20_default():
    row = _t().transform({"rule_type": "something_custom", "auto_reconcile": False})
    assert row["rule_type"] == "reco_model"
