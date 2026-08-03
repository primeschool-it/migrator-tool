"""Parsing what Postgres declares as a column default."""

from src.services.schema_defaults import parse_default


def test_boolean_literals():
    assert parse_default("true") is True
    assert parse_default("false") is False


def test_numbers():
    assert parse_default("100") == 100
    assert parse_default("1.5") == 1.5
    assert parse_default("0::integer") == 0


def test_quoted_string_loses_its_cast():
    assert parse_default("'draft'::character varying") == "draft"
    assert parse_default("'note'::text") == "note"


def test_embedded_quote_is_unescaped():
    assert parse_default("'it''s'::text") == "it's"


def test_sequences_are_not_defaults():
    # A sequence describes how to make a value, not a value. Writing the literal
    # text into a mapping would insert "nextval(...)" as data.
    assert parse_default("nextval('res_partner_id_seq'::regclass)") is None


def test_runtime_functions_are_not_defaults():
    assert parse_default("now()") is None
    assert parse_default("CURRENT_TIMESTAMP") is None
    assert parse_default("(now() AT TIME ZONE 'utc'::text)") is None


def test_explicit_null_and_missing():
    assert parse_default("NULL") is None
    assert parse_default(None) is None
    assert parse_default("") is None


def test_unrecognised_expression_offers_nothing():
    # Better to return no default than a fragment of SQL pretending to be data.
    assert parse_default("some_func(1)") is None
