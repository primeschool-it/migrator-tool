"""Make a source value fit the target column's type.

asyncpg is strict: it will not send a Python `int` to a `text` column or a bare string
to `jsonb`, and the error it raises names an argument position rather than a column
("invalid input for query argument $16"). Between two Odoo versions those mismatches
are routine rather than exceptional, so they are handled here once instead of as a
per-table transformation each time one surfaces.

The big one is **translated fields**. Odoo 16 moved every `translate=True` field from a
`varchar` column plus rows in `ir_translation` to a single `jsonb` column keyed by
language: v12's `name = 'Access Rights'` becomes `{"en_US": "Access Rights"}`. Sending
the v12 string straight across fails with `invalid input syntax for type json - Token
"Access" is invalid`, which is what `res_groups`, `mail_template`, `mail_message_subtype`,
`mail_activity_type` and `ir_cron` all hit.

Only lossless, unambiguous conversions belong here. Anything requiring a decision about
*meaning* - a renamed column, a v12 boolean becoming a v16 rank - is a transformation in
`src/transformations/`, not a coercion.
"""

import json
from typing import Any, Dict

JSON_TYPES = {"json", "jsonb"}
TEXT_TYPES = {"text", "character varying", "varchar", "character", "char", "name"}
INT_TYPES = {"integer", "bigint", "smallint", "int", "int2", "int4", "int8"}

# The language key v16 writes for an untranslated value. Odoo falls back to it, so a
# single-key dict is the correct shape for data arriving from a pre-16 database.
DEFAULT_LANG = "en_US"


def to_jsonb(value: Any) -> Any:
    """Render `value` as JSON text suitable for a json/jsonb column.

    A plain string is treated as a v12 translated field and wrapped as
    `{"en_US": value}`. A string that already parses as a JSON *object* is passed
    through unchanged - re-running a migration must not double-wrap.
    """
    if value is None:
        return None
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return json.dumps({DEFAULT_LANG: value})
        # "5" and "true" parse as JSON but are not translations; only an existing
        # object means the value has already been through this.
        if isinstance(parsed, dict):
            return value
        return json.dumps({DEFAULT_LANG: value})
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return json.dumps({DEFAULT_LANG: str(value)})


def coerce(value: Any, pg_type: str) -> Any:
    """Convert `value` to something asyncpg will accept for a column of `pg_type`."""
    if value is None or not pg_type:
        return value

    pg_type = pg_type.lower()

    if pg_type in JSON_TYPES:
        return to_jsonb(value)

    if pg_type in TEXT_TYPES and not isinstance(value, str):
        # bool first: str(True) is "True", but Postgres text columns holding Odoo
        # booleans conventionally read "t"/"f" only in dumps, never in the ORM.
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    if pg_type in INT_TYPES and isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            return int(stripped)
        except ValueError:
            return value  # let Postgres reject it with a message about the real value

    if pg_type == "boolean" and isinstance(value, int) and not isinstance(value, bool):
        return bool(value)

    return value


def coerce_row(values: Dict[str, Any], column_types: Dict[str, str]) -> Dict[str, Any]:
    """Coerce every value in a row against the target table's column types."""
    return {
        col: coerce(val, column_types.get(col, ""))
        for col, val in values.items()
    }


async def fetch_column_types(db, table: str) -> Dict[str, str]:
    """Map column name -> postgres type name for `table`, read once per migration."""
    rows = await db.fetch(
        """
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
        """,
        table,
    )
    return {r["column_name"]: r["data_type"] for r in rows}
