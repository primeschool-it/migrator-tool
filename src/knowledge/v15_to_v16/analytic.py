"""analytic, 15.0 -> 16.0: every analytic account belongs to a plan (required).

The generated facts rename account.analytic.group -> account.analytic.plan and group_id ->
plan_id. An account without a group (or data from before 13.0, which had no groups and so
has no plan table at all) goes to one plan named 'Default' - the name Odoo 16 gives its own
default plan, so Map tables can match the two. root_plan_id follows plan_id.

Spec: OpenUpgrade 16.0 analytic/16.0.1.1 pre-migration analytic_account_set_plan_id_if_null.
Our SQL; OpenUpgrade names the plan 'Legacy'.
"""

from src.knowledge import Knowledge, none_left
from src.services.version_steps import add_columns, columns

PLAN = "Default"


async def plan_for_every_account(db) -> None:
    if not await columns(db, "account_analytic_account"):
        return
    if not await columns(db, "account_analytic_plan"):
        await db.execute("""
            CREATE TABLE account_analytic_plan (
                id serial PRIMARY KEY, name varchar NOT NULL, complete_name varchar,
                parent_id integer, parent_path varchar, company_id integer,
                description text, color integer,
                create_uid integer, create_date timestamp,
                write_uid integer, write_date timestamp)""")
    await add_columns(db, "account_analytic_plan", [("default_applicability", "varchar"),
                                                    ("complete_name", "varchar"),
                                                    ("parent_path", "varchar")])
    await add_columns(db, "account_analytic_account", [("plan_id", "integer"),
                                                       ("root_plan_id", "integer")])
    if await db.fetchval("SELECT count(*) FROM account_analytic_account WHERE plan_id IS NULL"):
        plan = await db.fetchval(
            "SELECT id FROM account_analytic_plan WHERE name = $1 AND parent_id IS NULL "
            "ORDER BY id LIMIT 1", PLAN)
        if plan is None:
            plan = await db.fetchval(
                "INSERT INTO account_analytic_plan (name, complete_name, default_applicability, "
                "create_date, write_date) VALUES ($1, $1, 'optional', now(), now()) "
                "RETURNING id", PLAN)
        await db.execute("UPDATE account_analytic_account SET plan_id = $1 "
                         "WHERE plan_id IS NULL", plan)
    await db.execute("UPDATE account_analytic_plan SET default_applicability = 'optional' "
                     "WHERE default_applicability IS NULL")
    await db.execute("UPDATE account_analytic_plan SET parent_path = id || '/' "
                     "WHERE parent_path IS NULL AND parent_id IS NULL")
    await db.execute("UPDATE account_analytic_plan SET complete_name = name "
                     "WHERE complete_name IS NULL AND parent_id IS NULL")
    # root plan: walk up parent_path's first id; a plan without a path is its own root.
    await db.execute("""
        UPDATE account_analytic_account a SET root_plan_id = COALESCE(
            NULLIF(split_part(p.parent_path, '/', 1), '')::int, p.id)
        FROM account_analytic_plan p WHERE p.id = a.plan_id AND a.root_plan_id IS NULL""")


KNOWLEDGE = Knowledge(
    module="analytic",
    status="draft",
    source="OpenUpgrade 16.0 analytic/16.0.1.1 pre-migration (spec only; SQL ours)",
    procedure=plan_for_every_account,
    ports=["analytic_account_set_plan_id_if_null"],
    checks=[none_left("analytic accounts without a plan", "account_analytic_account", "plan_id IS NULL")],
)
