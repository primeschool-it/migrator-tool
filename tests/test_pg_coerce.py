"""The v12 -> v16 value reshaping that asyncpg would otherwise refuse."""

import json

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
