"""Fields new and required in Odoo 20, computed in Python there, filled during the load.

Stage 3 (rolled-back dry run) failed on sale_order.document_tax_mode,
product_supplierinfo.uom_id and res_partner_bank.clearing_label_id.
"""

from src.transformations.registry import get_registry


def _t(table):
    t = get_registry().get_transformation("16.0", "20.0", table)
    assert t is not None, table
    return t


def test_sale_order_gets_the_company_setting():
    t = _t("sale_order")
    t.companies, t.price_include = {1: 2}, {2: "tax_included"}
    assert t.transform({"company_id": 1})["document_tax_mode"] == "tax_included"
    assert t.transform({"company_id": 9})["document_tax_mode"] == "tax_excluded"


def test_vendor_price_keeps_the_v16_purchase_unit():
    t = _t("product_supplierinfo")
    t.tmpl_uom, t.product_tmpl = {5: 7}, {50: 5}
    assert t.transform({"product_tmpl_id": 5})["uom_id"] == 7
    assert t.transform({"product_tmpl_id": None, "product_id": 50})["uom_id"] == 7


def test_bank_account_label_follows_the_country():
    t = _t("res_partner_bank")
    t.partner_country, t.company_country = {7: 233, 8: None}, {1: 13}
    t.country_map = {233: 1233, 13: 1013}
    t.labels, t.default_label = {1233: 13, 1013: 2}, 1
    us = t.transform({"partner_id": 7, "company_id": 1})
    assert (us["country_id"], us["clearing_label_id"]) == (233, 13)       # Routing Number
    no_country = t.transform({"partner_id": 8, "company_id": 1})
    assert (no_country["country_id"], no_country["clearing_label_id"]) == (13, 2)  # company's: BSB
    t.company_country = {1: None}
    assert t.transform({"partner_id": 8, "company_id": 1})["clearing_label_id"] == 1  # generic


def test_clearing_label_is_not_translated_again():
    assert "clearing_label_id" in _t("res_partner_bank").target_id_fields


def test_bank_account_columns_renamed_and_bank_folded_in():
    t = _t("res_partner_bank")
    t.partner_country, t.company_country, t.partner_name = {7: 233}, {}, {7: "Deco Addict"}
    t.country_map, t.labels, t.default_label = {233: 1233}, {1233: 13}, 1
    t.banks = {3: {"name": "Bank of X", "bic": "BOFXUS33", "street": "1 Main St",
                   "street2": None, "zip": "10001", "city": "NY", "state": 44}}
    row = t.transform({"partner_id": 7, "company_id": 1, "acc_number": "60-16-13 31926819",
                       "acc_holder_name": None, "bank_id": 3})
    assert row["account_number"] == "60-16-13 31926819"
    assert row["sanitized_account_number"] == "60161331926819"
    assert row["holder_name"] == "Deco Addict"
    assert (row["bank_name"], row["bank_bic"], row["city"], row["state_id"]) == (
        "Bank of X", "BOFXUS33", "NY", 44)
