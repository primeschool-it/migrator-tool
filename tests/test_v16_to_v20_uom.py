"""uom_uom 16 -> 20: matched units keep the template's values, client units converted,
m2/ft2 xmlids renamed. Values from the v16 demo database and the v20 template."""

from types import SimpleNamespace

from src.services.table_migrator import on_match_for
from src.services.table_types import default_on_match
from src.transformations.v16_to_v20.uom_uom import UomUomTransformation, relative_factor
from src.transformations.v16_to_v20.xmlids import xmlid_candidates


def _uom():
    t = UomUomTransformation()
    t.reference_of = {1: 1, 2: 12}  # Unit -> Units (1), Weight -> kg (12)
    return t


def test_bigger_unit_becomes_multiple_of_reference():
    # v16 Dozens: factor 1/12 -> v20 12 x Units
    row = _uom().transform({"id": 2, "category_id": 1, "uom_type": "bigger",
                            "factor": 0.08333333333333333})
    assert row["relative_factor"] == 12.0
    assert row["relative_uom_id"] == 1


def test_smaller_unit_becomes_fraction_of_reference():
    # v16 g: factor 1000 -> 0.001 x kg
    row = _uom().transform({"id": 13, "category_id": 2, "uom_type": "smaller", "factor": 1000.0})
    assert row["relative_factor"] == 0.001
    assert row["relative_uom_id"] == 12


def test_reference_unit_becomes_root():
    row = _uom().transform({"id": 12, "category_id": 2, "uom_type": "reference", "factor": 1.0})
    assert row["relative_factor"] == 1.0
    assert row["relative_uom_id"] is None


def test_v16_factor_is_never_copied():
    # same column name, opposite meaning: computed after the load instead
    row = _uom().transform({"id": 2, "category_id": 1, "uom_type": "bigger", "factor": 0.0833})
    assert row["factor"] is None


def test_zero_factor_does_not_divide():
    assert relative_factor({"uom_type": "bigger", "factor": 0}) == 1.0


def test_square_units_xmlids_renamed():
    assert xmlid_candidates("uom", "uom_square_meter", {}) == [("uom", "product_uom_square_meter")]
    assert xmlid_candidates("uom", "uom_square_foot", {}) == [("uom", "product_uom_square_foot")]
    assert xmlid_candidates("uom", "product_uom_dozen", {}) == []  # same name in both


def test_chart_rule_still_applies():
    assert xmlid_candidates("l10n_generic_coa", "1_sale_tax_template", {1: 1}) == [
        ("account", "1_sale_tax_template")]


def test_units_groups_cron_keep_target_by_default():
    for table in ("uom_uom", "res_groups", "ir_cron"):
        assert default_on_match("config", table) == "keep_target"
    assert default_on_match("config", "account_journal") == "overwrite"
    assert default_on_match("foundation") == "overwrite"


def test_operator_choice_still_wins():
    m = SimpleNamespace(target_table="uom_uom", on_match="overwrite", table_type="config", skip=False)
    assert on_match_for(m) == "overwrite"
    m.on_match = None
    assert on_match_for(m) == "keep_target"
