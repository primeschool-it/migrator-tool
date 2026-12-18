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


async def fill_analytic_distribution(db, table: str, m2m_rel: str = None,
                                     m2m_column: str = None,
                                     account_column: str = "analytic_account_id") -> None:
    """16.0 analytic.mixin: a line's analytic is one json {"<account id>": percent}.

    From its analytic account (100) and its analytic tags that carry a distribution
    (account_analytic_distribution: tag -> account, percentage); the same account from
    both adds up. Lines already holding a distribution are left alone. Spec: openupgradelib
    openupgrade_160.fill_analytic_distribution and the sale/purchase/hr_expense callers."""
    have = await columns(db, table)
    if not have:
        return
    await add_columns(db, table, [("analytic_distribution", "jsonb")])
    parts = []
    if account_column in have:
        parts.append(f'SELECT t.id AS line_id, t."{account_column}" AS account_id, '
                     f'100.0::float AS pct FROM "{table}" t WHERE t."{account_column}" IS NOT NULL')
    rel = await columns(db, m2m_rel) if m2m_rel else set()
    if (m2m_column in rel and await columns(db, "account_analytic_distribution")
            and "active_analytic_distribution" in await columns(db, "account_analytic_tag")):
        parts.append(f"""
            SELECT r."{m2m_column}", d.account_id, d.percentage::float
            FROM "{m2m_rel}" r
            JOIN account_analytic_tag tag ON tag.id = r.account_analytic_tag_id
            JOIN account_analytic_distribution d ON d.tag_id = tag.id
            WHERE tag.active_analytic_distribution""")
    if not parts:
        return
    await db.execute(f"""
        WITH per_account AS (
            SELECT line_id, account_id, sum(pct) AS pct
            FROM ({" UNION ALL ".join(parts)}) x GROUP BY line_id, account_id),
        per_line AS (
            SELECT line_id, jsonb_object_agg(account_id::text, pct) AS dist
            FROM per_account GROUP BY line_id)
        UPDATE "{table}" t SET analytic_distribution = p.dist
        FROM per_line p WHERE p.line_id = t.id AND t.analytic_distribution IS NULL""")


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
