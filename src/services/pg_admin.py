"""PostgreSQL admin helpers for copying whole databases.

`CREATE DATABASE ... TEMPLATE x` fails with "source database is being accessed
by other users" if anything at all is connected to x. A running Odoo keeps a
pool of idle connections open per database, so the template is almost never
idle by itself, and terminating its sessions is not enough on its own: the pool
reconnects within milliseconds and the copy loses the race.

So the sequence here is block new connections, terminate the existing ones,
copy, then always unblock again.
"""

import asyncio
from contextlib import asynccontextmanager

import asyncpg

from src.core.logging import get_logger

logger = get_logger(__name__)

# The copy is retried because blocking connections needs database-owner rights;
# where we lack them, terminate-and-race is the only option left.
COPY_ATTEMPTS = 5
COPY_RETRY_SECONDS = 1.0


async def terminate_sessions(conn, db_name: str) -> int:
    """Disconnect every other session on `db_name`. Returns how many were hit.

    Non-superusers may only signal backends belonging to their own role, which
    is the normal case here (the tool and Odoo share a database user).
    """
    rows = await conn.fetch(
        """
        SELECT pg_terminate_backend(pid)
        FROM pg_stat_activity
        WHERE datname = $1 AND pid <> pg_backend_pid()
        """,
        db_name,
    )
    return len(rows)


async def describe_sessions(conn, db_name: str) -> str:
    """One-line summary of what is still connected, for error messages.

    A bare "30 other sessions" tells the operator nothing they can act on;
    naming the applications tells them which server to stop.
    """
    rows = await conn.fetch(
        """
        SELECT coalesce(nullif(application_name, ''), 'unknown') AS app,
               count(*) AS n
        FROM pg_stat_activity
        WHERE datname = $1 AND pid <> pg_backend_pid()
        GROUP BY 1
        ORDER BY n DESC
        """,
        db_name,
    )
    if not rows:
        return "no sessions"
    return ", ".join(f"{r['app']} ({r['n']})" for r in rows)


async def _set_allow_connections(conn, db_name: str, allowed: bool) -> bool:
    """Toggle ALLOW_CONNECTIONS on `db_name`. False if we are not allowed to.

    Requires ownership of the database (or superuser). When it is refused we
    carry on without it rather than failing the run.
    """
    state = "true" if allowed else "false"
    try:
        await conn.execute(f'ALTER DATABASE "{db_name}" WITH ALLOW_CONNECTIONS {state}')
        return True
    except asyncpg.InsufficientPrivilegeError:
        logger.warning(
            f"Not allowed to set ALLOW_CONNECTIONS {state} on '{db_name}'; "
            f"continuing without it"
        )
        return False


@asynccontextmanager
async def quiesced(conn, db_name: str):
    """Hold `db_name` free of client connections for the duration of the block.

    Yields the number of sessions terminated. The unblock in `finally` is what
    makes this safe to use on a database other people need: if it is skipped -
    e.g. the process is killed mid-copy - the database stays unreachable until
    someone runs ALTER DATABASE ... ALLOW_CONNECTIONS true by hand.
    """
    blocked = await _set_allow_connections(conn, db_name, False)
    try:
        terminated = await terminate_sessions(conn, db_name)
        if terminated:
            logger.info(f"Disconnected {terminated} session(s) from '{db_name}'")
        yield terminated
    finally:
        if blocked:
            await _set_allow_connections(conn, db_name, True)


async def copy_database(
    conn,
    template_db: str,
    target_db: str,
    owner: str | None = None,
    attempts: int = COPY_ATTEMPTS,
) -> None:
    """Create `target_db` as a copy of `template_db`, clearing the source first.

    `target_db` must not exist. Raises a message naming the blocking sessions
    if the source cannot be freed.

    With no explicit `owner`, the copy gets the **template's owner**. Postgres
    otherwise makes the role running the statement the owner - the superuser the
    tool connects as - and Odoo only lists databases owned by its own role
    (`datdba = current_user`). The copy was then invisible to the Odoo that
    serves the template: `/web/login` redirected to the database selector. The
    template is by definition a database the operator's Odoo already serves, so
    its owner is the right one whatever that role is called.
    """
    if owner is None:
        owner = await conn.fetchval(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1",
            template_db,
        )

    sql = f'CREATE DATABASE "{target_db}" TEMPLATE "{template_db}"'
    if owner:
        sql += f' OWNER "{owner}"'

    async with quiesced(conn, template_db):
        for attempt in range(1, attempts + 1):
            try:
                await conn.execute(sql)
                return
            except asyncpg.ObjectInUseError:
                # Something reconnected between the terminate and the copy.
                if attempt == attempts:
                    holders = await describe_sessions(conn, template_db)
                    raise Exception(
                        f"Template database '{template_db}' is still in use after "
                        f"{attempts} attempts to clear it: {holders}. Stop the server "
                        f"using it and run this step again."
                    ) from None
                logger.info(
                    f"'{template_db}' busy, retrying copy ({attempt}/{attempts})"
                )
                await asyncio.sleep(COPY_RETRY_SECONDS)
                await terminate_sessions(conn, template_db)
