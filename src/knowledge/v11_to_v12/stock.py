"""stock, 11.0 -> 12.0.

Procurement rules became stock rules; incoterms moved from stock to account.
Spec: OpenUpgrade 12.0 stock/12.0.1.1 pre-migration and base/12.0.1.3 pre-migration
(incoterms, done there when stock is installed).
"""

from src.knowledge import Knowledge

KNOWLEDGE = Knowledge(
    module="stock",
    status="draft",
    source="OpenUpgrade 12.0 stock/12.0.1.1 + base/12.0.1.3 pre-migration",
    rename_models=[
        ("procurement.rule", "stock.rule"),
        ("stock.incoterms", "account.incoterms"),
    ],
    rename_tables=[
        ("procurement_rule", "stock_rule"),
        ("stock_incoterms", "account_incoterms"),
    ],
    rename_xmlids=[
        ('stock.incoterm_CFR', 'account.incoterm_CFR'),
        ('stock.incoterm_CIF', 'account.incoterm_CIF'),
        ('stock.incoterm_CIP', 'account.incoterm_CIP'),
        ('stock.incoterm_CPT', 'account.incoterm_CPT'),
        ('stock.incoterm_DAF', 'account.incoterm_DAF'),
        ('stock.incoterm_DAP', 'account.incoterm_DAP'),
        ('stock.incoterm_DAT', 'account.incoterm_DAT'),
        ('stock.incoterm_DDP', 'account.incoterm_DDP'),
        ('stock.incoterm_DDU', 'account.incoterm_DDU'),
        ('stock.incoterm_DEQ', 'account.incoterm_DEQ'),
        ('stock.incoterm_DES', 'account.incoterm_DES'),
        ('stock.incoterm_EXW', 'account.incoterm_EXW'),
        ('stock.incoterm_FAS', 'account.incoterm_FAS'),
        ('stock.incoterm_FCA', 'account.incoterm_FCA'),
        ('stock.incoterm_FOB', 'account.incoterm_FOB'),
    ],
    notes=["stock_move.push_rule_id is gone in v12 (push rules merged into stock rules)"],
)
