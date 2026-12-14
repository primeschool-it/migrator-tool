"""Required columns a module adds only in the target (stock + sale -> sale_stock) get
Odoo's own default from the built-in knowledge, not a not-null failure."""

from defaults_library.field_defaults import DEFAULT_FIELD_DEFAULTS, FieldDefaultsLibrary


def _lib(tmp_path):
    return FieldDefaultsLibrary(storage_path=tmp_path / "none.json")


def test_sale_order_picking_policy(tmp_path):
    assert _lib(tmp_path).find_default("sale_order", "picking_policy").default_value == "direct"


def test_company_stock_fields(tmp_path):
    lib = _lib(tmp_path)
    assert lib.find_default("res_company", "picking_policy").default_value == "direct"
    assert lib.find_default("res_company", "security_lead").default_value == "0"
    assert lib.find_default("res_company", "horizon_days").default_value == "365"


def test_built_in_defaults_are_unique():
    keys = [(d.table_pattern, d.field_name) for d in DEFAULT_FIELD_DEFAULTS]
    assert len(keys) == len(set(keys))
