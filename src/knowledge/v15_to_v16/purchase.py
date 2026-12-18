"""purchase, 15.0 -> 16.0: purchase_order_line's analytic becomes analytic_distribution (json).

From the line's analytic account (account_analytic_id, 100%) and its analytic tags with a distribution.
Spec: OpenUpgrade 16.0 purchase pre-migration (openupgrade_160.fill_analytic_distribution).
"""

from src.knowledge import Knowledge
from src.knowledge.v15_to_v16.analytic import fill_analytic_distribution


async def distribution(db) -> None:
    await fill_analytic_distribution(db, "purchase_order_line", "account_analytic_tag_purchase_order_line_rel", "purchase_order_line_id", "account_analytic_id")


KNOWLEDGE = Knowledge(
    module="purchase",
    status="draft",
    source="OpenUpgrade 16.0 purchase pre-migration (spec only; SQL ours)",
    procedure=distribution,
    ports=["migrate"],
)
