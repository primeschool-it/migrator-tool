"""hr_expense, 15.0 -> 16.0: hr_expense's analytic becomes analytic_distribution (json).

From the line's analytic account (analytic_account_id, 100%) and its analytic tags with a distribution.
Spec: OpenUpgrade 16.0 hr_expense pre-migration (openupgrade_160.fill_analytic_distribution).
"""

from src.knowledge import Knowledge
from src.knowledge.v15_to_v16.analytic import fill_analytic_distribution


async def distribution(db) -> None:
    await fill_analytic_distribution(db, "hr_expense", "account_analytic_tag_hr_expense_rel", "hr_expense_id", "analytic_account_id")


KNOWLEDGE = Knowledge(
    module="hr_expense",
    status="draft",
    source="OpenUpgrade 16.0 hr_expense pre-migration (spec only; SQL ours)",
    procedure=distribution,
    ports=["_fast_fill_analytic_distribution_on_hr_expense"],
)
