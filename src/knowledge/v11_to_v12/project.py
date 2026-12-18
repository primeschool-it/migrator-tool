"""project, 11.0 -> 12.0: a project has its own name, partner and company.

Up to 11.0 project.project _inherits account.analytic.account: name, partner_id and
company_id lived on the analytic account. 12.0 keeps them on the project (name required);
the analytic account stays linked (analytic_account_id).

Spec: OpenUpgrade 12.0 project/12.0.1.1 pre-migration fill_project_project_inherits_values.
"""

from src.knowledge import Knowledge, none_left
from src.services.version_steps import add_columns, columns


async def project_own_fields(db) -> None:
    have = await columns(db, "project_project")
    if "analytic_account_id" not in have:
        return
    await add_columns(db, "project_project", [("name", "varchar"), ("partner_id", "integer"),
                                              ("company_id", "integer")])
    await db.execute("""
        UPDATE project_project p SET
            name = COALESCE(p.name, a.name),
            partner_id = COALESCE(p.partner_id, a.partner_id),
            company_id = COALESCE(p.company_id, a.company_id)
        FROM account_analytic_account a WHERE a.id = p.analytic_account_id""")


KNOWLEDGE = Knowledge(
    module="project",
    status="draft",
    source="OpenUpgrade 12.0 project/12.0.1.1 pre-migration (spec only; SQL ours)",
    procedure=project_own_fields,
    ports=["fill_project_project_inherits_values"],
    checks=[none_left("projects without a name", "project_project", "name IS NULL")],
)
