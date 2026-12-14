"""Odoo 16.0 to 20.0 transformations - changes of *meaning* that the generic engine
(type coercion, related fields, unique keys, defaults) cannot derive."""

from . import (account_account, account_move, account_reconcile_model,
               account_tax_repartition_line, models, product_supplierinfo,
               res_partner_bank, sale_order, uom_uom, xmlids)

__all__ = ["account_account", "account_move", "account_reconcile_model",
           "account_tax_repartition_line", "models", "product_supplierinfo",
           "res_partner_bank", "sale_order", "uom_uom", "xmlids"]
