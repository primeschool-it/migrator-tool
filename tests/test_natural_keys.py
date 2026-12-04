"""With no criteria, rows the template already has are recognised by the target's unique key.

account_payment_method failed with "already has this row" on a full run although the
target declares UNIQUE (code, payment_type) - exactly the key that recognises it.
"""

from src.services.natural_keys import choose_natural_key

KEYS = {"account_payment_method_name_code_unique": ["code", "payment_type"]}


def test_plain_unique_key_is_used():
    chosen, suggestions = choose_natural_key(KEYS, {"code", "payment_type", "name"}, set())
    assert chosen == ("account_payment_method_name_code_unique", ["code", "payment_type"])
    assert suggestions == []


def test_key_with_a_record_id_is_only_suggested():
    # Source and target ids are different numberings: comparing them can match the
    # wrong row by coincidence.
    keys = {"journal_code_company_uniq": ["code", "company_id"]}
    chosen, suggestions = choose_natural_key(keys, {"code", "company_id"}, {"company_id"})
    assert chosen is None
    assert suggestions == [("journal_code_company_uniq", ["code", "company_id"])]


def test_key_not_filled_from_source_is_ignored():
    chosen, suggestions = choose_natural_key(KEYS, {"code"}, set())
    assert chosen is None and suggestions == []


def test_narrowest_safe_key_wins():
    keys = {"b_wide": ["code", "payment_type", "name"], "a_narrow": ["code", "payment_type"]}
    chosen, _ = choose_natural_key(keys, {"code", "payment_type", "name"}, set())
    assert chosen == ("a_narrow", ["code", "payment_type"])


def test_no_unique_keys_means_no_matching():
    assert choose_natural_key({}, {"code"}, set()) == (None, [])
