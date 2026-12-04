"""Saving a project checks its connections, so a wrong DB user is caught at the form.

Before this, `role "admin" does not exist` (the Odoo login typed where the Postgres
role belongs) was accepted on save and only surfaced stages later.
"""

import asyncio

import asyncpg

from src.services.connection_check import check_connections


def _err(cls, message):
    e = cls.__new__(cls)
    Exception.__init__(e, message)
    return e


class FakeServer:
    """`connect` stand-in: known roles and databases, records what was tried."""

    def __init__(self, roles, databases):
        self.roles, self.databases, self.tried = set(roles), set(databases), []

    async def connect(self, host, port, user, password, database, timeout):
        self.tried.append((user, database))
        if user not in self.roles:
            raise _err(asyncpg.InvalidAuthorizationSpecificationError,
                       f'role "{user}" does not exist')
        if database not in self.databases:
            raise _err(asyncpg.InvalidCatalogNameError,
                       f'database "{database}" does not exist')

        class Conn:
            async def close(self):
                pass

        return Conn()


def _cfg(**over):
    cfg = {}
    for role, db, user in (("source", "src.v160", "odoo160"),
                           ("target", "tgt.v200", "odoo200"),
                           ("template", "tpl.v200", "odoo200")):
        cfg.update({f"{role}_host": "localhost", f"{role}_port": 5432,
                    f"{role}_db": db, f"{role}_user": user, f"{role}_password": "x"})
    cfg.update(over)
    return cfg


def _run(cfg, server):
    return asyncio.run(check_connections(cfg, connect=server.connect))


def test_all_good():
    server = FakeServer({"odoo160", "odoo200"}, {"src.v160", "tgt.v200", "tpl.v200"})
    assert _run(_cfg(), server) == []


def test_odoo_login_instead_of_db_user_is_named_and_explained():
    server = FakeServer({"odoo160", "odoo200"}, {"src.v160", "tgt.v200", "tpl.v200"})
    problems = _run(_cfg(source_user="admin", target_user="admin", template_user="admin"), server)
    assert len(problems) == 3
    assert all('DB user "admin" does not exist' in p for p in problems)
    assert all("not the Odoo login" in p for p in problems)


def test_target_not_created_yet_is_fine_if_the_user_works():
    # Stage 0 creates the target, so a new project's target does not exist yet.
    server = FakeServer({"odoo160", "odoo200"}, {"src.v160", "tpl.v200"})
    assert _run(_cfg(), server) == []
    # ...and the credentials were proven against the template on the same server.
    assert ("odoo200", "tpl.v200") in server.tried


def test_target_not_created_yet_still_rejects_a_bad_user():
    server = FakeServer({"odoo160", "odoo200"}, {"src.v160", "tpl.v200"})
    problems = _run(_cfg(target_user="admin"), server)
    assert problems == [
        'Target: DB user "admin" does not exist on localhost:5432. '
        "Use the Postgres role Odoo connects as (db_user in odoo.conf), not the Odoo login."
    ]


def test_target_on_another_server_is_probed_via_postgres_db():
    server = FakeServer({"odoo160", "odoo200"}, {"src.v160", "tpl.v200", "postgres"})
    assert _run(_cfg(target_host="other-host"), server) == []
    assert ("odoo200", "postgres") in server.tried


def test_missing_source_database():
    server = FakeServer({"odoo160", "odoo200"}, {"tgt.v200", "tpl.v200"})
    assert _run(_cfg(), server) == [
        'Source: database "src.v160" does not exist on localhost:5432.'
    ]
