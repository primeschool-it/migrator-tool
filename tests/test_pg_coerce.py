"""The v12 -> v16 value reshaping that asyncpg would otherwise refuse."""

import json
from datetime import date, datetime, timezone
from decimal import Decimal

from src.services.pg_coerce import coerce, coerce_row, to_jsonb


def test_plain_string_becomes_a_translation_dict():
    # Odoo 16 stores translated fields as jsonb keyed by language; v12 stored varchar.
    assert json.loads(to_jsonb("Access Rights")) == {"en_US": "Access Rights"}


def test_already_wrapped_value_is_not_double_wrapped():
    existing = '{"en_US": "Access Rights"}'
    assert json.loads(to_jsonb(existing)) == {"en_US": "Access Rights"}


def test_numeric_looking_string_is_still_a_translation():
    # "5" parses as JSON but is a label, not a translation object.
    assert json.loads(to_jsonb("5")) == {"en_US": "5"}


def test_none_stays_none():
    assert to_jsonb(None) is None
    assert coerce(None, "jsonb") is None


def test_int_into_a_text_column_becomes_a_string():
    # "invalid input for query argument $16: 2 (expected str, got int)"
    assert coerce(2, "text") == "2"
    assert coerce(2, "character varying") == "2"


def test_digit_string_into_an_int_column_becomes_an_int():
    assert coerce("2", "integer") == 2
    assert coerce("", "integer") is None


def test_non_numeric_string_into_int_column_is_left_for_postgres_to_reject():
    assert coerce("abc", "integer") == "abc"


def test_unknown_type_passes_through():
    assert coerce("x", "") == "x"
    assert coerce(7, "numeric") == 7


def test_coerce_row_uses_the_target_column_types():
    row = {"name": "Discussions", "sequence": "3", "code": 12}
    types = {"name": "jsonb", "sequence": "integer", "code": "text"}
    out = coerce_row(row, types)
    assert json.loads(out["name"]) == {"en_US": "Discussions"}
    assert out["sequence"] == 3
    assert out["code"] == "12"


# Every default the operator types is stored as text, so a non-text column is always
# offered a string. asyncpg binds by Python type rather than parsing, so it refuses
# them all with "invalid input for query argument $11 ... a boolean is required
# (got type str)" - an error naming an argument position, not a column or a value.


def test_a_boolean_column_accepts_every_spelling_of_true_and_false():
    for yes in ("True", "true", "t", "TRUE", "yes", "y", "on", "1", " true "):
        assert coerce(yes, "boolean") is True, yes
    for no in ("False", "false", "f", "no", "n", "off", "0"):
        assert coerce(no, "boolean") is False, no


def test_a_boolean_column_keeps_real_booleans_and_reads_ints():
    assert coerce(True, "boolean") is True
    assert coerce(0, "boolean") is False
    assert coerce("", "boolean") is None


def test_a_word_that_is_not_a_boolean_is_left_for_postgres_to_reject():
    # Postgres names the value; guessing here would invent one.
    assert coerce("maybe", "boolean") == "maybe"


def test_numeric_and_float_columns_take_the_typed_string():
    assert coerce("12.30", "numeric") == Decimal("12.30")
    assert coerce("12.3", "double precision") == 12.3
    assert coerce("", "numeric") is None
    assert coerce("abc", "numeric") == "abc"


def test_date_and_timestamp_columns_take_the_typed_string():
    assert coerce("2020-01-01", "date") == date(2020, 1, 1)
    assert coerce("2020-01-01 09:00:00", "timestamp without time zone") == datetime(2020, 1, 1, 9, 0)
    # A trailing Z is real data and Python 3.10's fromisoformat rejects it.
    assert coerce("2020-01-01T09:00:00Z", "timestamp with time zone") == datetime(
        2020, 1, 1, 9, 0, tzinfo=timezone.utc
    )
    assert coerce("not a date", "date") == "not a date"


def test_an_empty_string_stays_empty_in_a_text_column():
    # Only types a string cannot be bound to treat '' as "no value". For text, '' is a
    # value the source may legitimately hold, and turning it into NULL would break a
    # NOT NULL column that was migrating fine.
    assert coerce("", "text") == ""
    assert coerce("", "character varying") == ""
