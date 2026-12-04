"""Check a project's three Postgres connections before the project is saved.

A wrong DB user used to be accepted silently and only surfaced stages later -
`role "admin" does not exist` from Prepare, after the target had already been
dropped and recreated. The usual cause is entering the Odoo *login* where the
form wants the Postgres role Odoo connects as (`db_user` in odoo.conf). So the
save handlers call `check_connections` and refuse to store a project whose
connections do not work, with a message that says which one and why.

The target is special: stage 0 creates it, so on a new project it legitimately
does not exist yet. Then only the credentials are checked, by connecting the same
user to the template database (same server) or to `postgres`.
"""

from typing import Awaitable, Callable, Dict, List, Optional

import asyncpg

CONNECT_TIMEOUT = 10

ROLE_HINT = (
    "Use the Postgres role Odoo connects as (db_user in odoo.conf), not the Odoo login."
)

Connect = Callable[..., Awaitable]


async def _try(connect: Connect, host, port, user, password, database) -> Optional[Exception]:
    try:
        conn = await connect(
            host=host, port=port, user=user, password=password or None,
            database=database, timeout=CONNECT_TIMEOUT,
        )
    except Exception as e:  # noqa: BLE001 - every failure is reported, none is fatal here
        return e
    await conn.close()
    return None


def _explain(label: str, user: str, host, port, database: str, err: Exception) -> str:
    text = str(err).strip() or type(err).__name__
    where = f"{host}:{port}/{database}"
    if isinstance(err, asyncpg.InvalidAuthorizationSpecificationError) and "does not exist" in text:
        return f'{label}: DB user "{user}" does not exist on {host}:{port}. {ROLE_HINT}'
    if isinstance(err, asyncpg.InvalidPasswordError):
        return f'{label}: wrong password for DB user "{user}" on {host}:{port}.'
    if isinstance(err, asyncpg.InvalidCatalogNameError):
        return f'{label}: database "{database}" does not exist on {host}:{port}.'
    if isinstance(err, (OSError, TimeoutError)):
        return f"{label}: cannot reach {host}:{port} ({text})."
    return f"{label}: cannot connect to {where} as \"{user}\": {text}"


async def check_connections(cfg: Dict, connect: Connect = asyncpg.connect) -> List[str]:
    """Return one human-readable problem per broken connection; empty means all good.

    `cfg` holds the form's fields: {source,target,template}_{host,port,db,user,password}.
    `connect` is injectable for tests.
    """
    problems: List[str] = []

    for role, label in (("source", "Source"), ("template", "Template")):
        args = [cfg[f"{role}_{k}"] for k in ("host", "port", "user", "password", "db")]
        err = await _try(connect, *args)
        if err:
            host, port, user, _, db = args
            problems.append(_explain(label, user, host, port, db, err))

    host, port = cfg["target_host"], cfg["target_port"]
    user, password, db = cfg["target_user"], cfg["target_password"], cfg["target_db"]
    err = await _try(connect, host, port, user, password, db)
    if isinstance(err, asyncpg.InvalidCatalogNameError):
        # Not created yet - stage 0 does that. Prove the credentials elsewhere on the
        # same server: the template if it lives there, else the maintenance db.
        same_server = (cfg["template_host"], str(cfg["template_port"])) == (host, str(port))
        probe_db = cfg["template_db"] if same_server else "postgres"
        err = await _try(connect, host, port, user, password, probe_db)
        if err:
            problems.append(_explain("Target", user, host, port, probe_db, err))
    elif err:
        problems.append(_explain("Target", user, host, port, db, err))

    return problems
