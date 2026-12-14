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
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict

JSON_TYPES = {"json", "jsonb"}
TEXT_TYPES = {"text", "character varying", "varchar", "character", "char", "name"}
INT_TYPES = {"integer", "bigint", "smallint", "int", "int2", "int4", "int8"}
NUMERIC_TYPES = {"numeric", "decimal"}
FLOAT_TYPES = {"real", "double precision", "float", "float4", "float8"}
DATE_TYPES = {"date"}
TIMESTAMP_TYPES = {
    "timestamp",
    "timestamp without time zone",
    "timestamp with time zone",
    "timestamptz",
}

# Every default the operator types is stored as text, because a text box is what they
# typed it into. So a boolean column is offered "True", a numeric column "0.0" and a
# date column "2020-01-01", and asyncpg - which binds by Python type, not by parsing -
# rejects all three with a message naming an argument position. These are the spellings
# Postgres itself accepts for a boolean, plus Python's own repr, which is what a default
# read from Odoo's source arrives as.
BOOL_TRUE = {"true", "t", "yes", "y", "on", "1"}
BOOL_FALSE = {"false", "f", "no", "n", "off", "0"}

#: Types a string cannot simply be bound to. Text columns are deliberately absent: for
#: them a string is already correct, and '' must stay '' rather than become NULL.
FROM_TEXT_TYPES = NUMERIC_TYPES | FLOAT_TYPES | DATE_TYPES | TIMESTAMP_TYPES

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


#: A default given as an xmlid - `ref:base.user_admin` - is resolved against each
#: target's own ir_model_data (table_migrator.resolve_ref_defaults), the way Odoo's
#: env.ref does: record ids differ per database, xmlids do not. One left unresolved
#: here is reported by default_problem and not used.
REF_PREFIX = "ref:"


def default_problem(value: Any, pg_type: str):
    """Why `value` cannot be a default for a column of `pg_type`, or None if it can.

    Defaults are project settings, checked once before any row is written: a bad one
    (has_phishing_warnings = 'odoo80' on a boolean) otherwise fails the whole table with
    asyncpg's "invalid input for query argument $10", which names no column.
    """
    if value is None or not pg_type:
        return None
    if isinstance(value, str) and value.startswith(REF_PREFIX):
        return "names a record (xmlid) this target does not have"
    t = pg_type.lower()
    v = coerce(value, t)
    if t == "boolean" and not isinstance(v, bool) and v is not None:
        return "is not true/false"
    if t in INT_TYPES and isinstance(v, str):
        return "is not a whole number"
    if t in (NUMERIC_TYPES | FLOAT_TYPES) and isinstance(v, str):
        return "is not a number"
    if t in FROM_TEXT_TYPES - NUMERIC_TYPES - FLOAT_TYPES and isinstance(v, str):
        return "is not a date/time"
    return None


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

    if pg_type == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return bool(value)
        if isinstance(value, str):
            word = value.strip().lower()
            if not word:
                return None
            if word in BOOL_TRUE:
                return True
            if word in BOOL_FALSE:
                return False
        return value

    # Below here: only strings, and only for the types a string cannot be bound to - a
    # source column of the right type already arrives as the right Python object, and a
    # text column must keep '' as '' rather than have it read as "no value". An
    # unparseable value is passed through untouched so Postgres can reject it with a
    # message naming the value, which is more use than one naming an argument position.
    if not isinstance(value, str) or pg_type not in FROM_TEXT_TYPES:
        return value

    text = value.strip()
    if not text:
        return None

    if pg_type in NUMERIC_TYPES:
        try:
            return Decimal(text)
        except InvalidOperation:
            return value

    if pg_type in FLOAT_TYPES:
        try:
            return float(text)
        except ValueError:
            return value

    if pg_type in DATE_TYPES:
        parsed = _parse_datetime(text)
        return parsed.date() if isinstance(parsed, datetime) else (parsed or value)

    if pg_type in TIMESTAMP_TYPES:
        parsed = _parse_datetime(text)
        if parsed is None:
            return value
        return parsed if isinstance(parsed, datetime) else datetime(
            parsed.year, parsed.month, parsed.day
        )

    return value


def _parse_datetime(text: str):
    """Parse the shapes Postgres and Odoo write, or None.

    `fromisoformat` on Python 3.10 rejects a trailing 'Z' and anything with more or
    fewer than 6 fractional digits, both of which turn up in real data.
    """
    cleaned = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        return datetime.fromisoformat(cleaned)
    except ValueError:
        pass
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    return None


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
