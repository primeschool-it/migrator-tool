"""sale, 15.0 -> 16.0: sale_order_line's analytic becomes analytic_distribution (json).

From the line's analytic account (analytic_account_id, 100%) and its analytic tags with a distribution.
Spec: OpenUpgrade 16.0 sale pre-migration (openupgrade_160.fill_analytic_distribution).
"""

from src.knowledge import Knowledge
from src.knowledge.v15_to_v16.analytic import fill_analytic_distribution


async def distribution(db) -> None:
    await fill_analytic_distribution(db, "sale_order_line", "account_analytic_tag_sale_order_line_rel", "sale_order_line_id", "analytic_account_id")


KNOWLEDGE = Knowledge(
    module="sale",
    status="draft",
    source="OpenUpgrade 16.0 sale pre-migration (spec only; SQL ours)",
    procedure=distribution,
    ports=["_fast_fill_analytic_distribution_on_sale_order_line"],
)
