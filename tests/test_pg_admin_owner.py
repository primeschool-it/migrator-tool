"""A copy of the template must belong to the template's owner, not to whoever ran it.

Odoo lists only databases owned by its own role, so a target created by the
superuser was invisible to the Odoo serving the template: /web/login redirected
to the database selector even though the copy had succeeded.
"""

import asyncio

from src.services import pg_admin


class FakeConn:
    """Records statements; answers the owner lookup and the session queries."""

    def __init__(self, template_owner):
        self.template_owner = template_owner
        self.executed = []

    async def fetchval(self, sql, *args):
        assert "datdba" in sql
        return self.template_owner

    async def fetch(self, sql, *args):
        return []

    async def execute(self, sql, *args):
        self.executed.append(sql)


def _create_statement(conn):
    return next(s for s in conn.executed if s.startswith("CREATE DATABASE"))


def test_copy_defaults_to_template_owner():
    conn = FakeConn(template_owner="odoo_role")
    asyncio.run(pg_admin.copy_database(conn, "template_db", "target_db"))
    assert _create_statement(conn) == (
        'CREATE DATABASE "target_db" TEMPLATE "template_db" OWNER "odoo_role"'
    )


def test_explicit_owner_wins():
    conn = FakeConn(template_owner="odoo_role")
    asyncio.run(pg_admin.copy_database(conn, "template_db", "target_db", owner="someone"))
    assert _create_statement(conn).endswith('OWNER "someone"')


def test_template_is_unblocked_after_copy():
    conn = FakeConn(template_owner="odoo_role")
    asyncio.run(pg_admin.copy_database(conn, "template_db", "target_db"))
    assert conn.executed[-1] == 'ALTER DATABASE "template_db" WITH ALLOW_CONNECTIONS true'
