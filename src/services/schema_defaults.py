"""Defaults the target database already declares about itself.

Asking a running Odoo for `default_get` needs a reachable server, a login, and - on
instances running `rpc_helper` or similar - membership of an XML-RPC group. None of that
is needed to learn that `res_partner.active` defaults to `true`: Postgres stores it in
`information_schema.columns.column_default`, in the very database being migrated into.

So this is the first source to try. It is exact (it *is* what the column will do), needs
no credentials, works offline, and cannot disagree with the target because it comes from
the target. What it cannot see are defaults Odoo computes in Python - `company_id` from
the current user, `date` from today - which never reach the DDL. Those are what XML-RPC
is for, layered on top.

Nothing here is Odoo-specific: it reads a Postgres catalog and would work against any
database.
"""

import re
from typing import Any, Dict, List, Optional

# Defaults that describe *how to produce* a value at insert time rather than a value.
# Copying them into a mapping would write the literal text "now()" into a column.
_RUNTIME_DEFAULT = re.compile(
    r"^(nextval|now|current_timestamp|current_date|current_user|clock_timestamp"
    r"|statement_timestamp|transaction_timestamp|gen_random_uuid|uuid_generate)",
    re.IGNORECASE,
)

# 'foo'::character varying  ->  foo
_QUOTED_LITERAL = re.compile(r"^'(?P<value>.*)'(::[a-zA-Z_ \"]+(\[\])?)?$", re.DOTALL)
# 42::integer  ->  42
_BARE_LITERAL = re.compile(r"^(?P<value>[^:]+?)(::[a-zA-Z_ \"]+(\[\])?)?$")


def parse_default(expression: Optional[str]) -> Any:
    """Turn a Postgres `column_default` expression into a Python value.

    Returns `None` for anything that is not a fixed literal - a sequence, a function
    call, an explicit NULL. `None` means "no usable default", not "defaults to null".
    """
    if not expression:
        return None

    expr = expression.strip()
    if _RUNTIME_DEFAULT.match(expr):
        return None
    if expr.upper() == "NULL":
        return None

    match = _QUOTED_LITERAL.match(expr)
    if match:
        # Postgres doubles embedded quotes inside string literals.
        return match.group("value").replace("''", "'")

    match = _BARE_LITERAL.match(expr)
    if not match:
        return None
    value = match.group("value").strip()

    lowered = value.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    # A bare identifier or expression we do not recognise - safer to offer nothing
    # than to write a fragment of SQL into a mapping as if it were data.
    return None


async def fetch_schema_defaults(db, table: str) -> Dict[str, Any]:
    """Column -> declared default, for every column of `table` that has a usable one."""
    rows = await db.fetch(
        """
        SELECT column_name, column_default
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
          AND column_default IS NOT NULL
        ORDER BY column_name
        """,
        table,
    )
    defaults = {}
    for row in rows:
        value = parse_default(row["column_default"])
        if value is not None:
            defaults[row["column_name"]] = value
    return defaults


async def fetch_required_without_default(db, table: str) -> List[str]:
    """NOT NULL columns with no declared default - these must be mapped or defaulted.

    `id` is excluded: it is always NOT NULL and always sequence-backed, and the migrator
    never writes it anyway. `x_legacy_id` is the migrator's own column.
    """
    rows = await db.fetch(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
          AND is_nullable = 'NO'
          AND column_default IS NULL
          AND column_name NOT IN ('id', 'x_legacy_id')
        ORDER BY column_name
        """,
        table,
    )
    return [r["column_name"] for r in rows]
