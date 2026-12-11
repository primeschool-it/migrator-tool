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


def test_key_with_a_translated_record_id_is_used():
    # res_users_settings: UNIQUE (user_id), and the template already has admin's row.
    # The load translates user_id to the target's id before matching, so comparing is
    # safe - target id against target id.
    keys = {"res_users_settings_unique_user_id": ["user_id"]}
    chosen, suggestions = choose_natural_key(keys, {"user_id"}, {"user_id"}, {"user_id"})
    assert chosen == ("res_users_settings_unique_user_id", ["user_id"])
    assert suggestions == []


def test_key_with_an_untranslated_record_id_stays_a_suggestion():
    # company_id translated, partner_id not (its parent loads later in the run).
    keys = {"k": ["company_id", "partner_id"]}
    fks = {"company_id", "partner_id"}
    chosen, suggestions = choose_natural_key(keys, set(fks), fks, {"company_id"})
    assert chosen is None and suggestions == [("k", ["company_id", "partner_id"])]


def test_journals_match_on_code_and_company():
    # v16 journals carry no xmlid (Odoo created them in code); the rule library must
    # recognise them by code within company, unique in every version.
    from defaults_library.matching_rules import DEFAULT_MATCHING_RULES
    rule = next(r for r in DEFAULT_MATCHING_RULES if r.matches_table("account_journal"))
    assert rule.columns == ["code", "company_id"]
    assert rule.on_existing == "update"


def test_payment_method_lines_match_on_journal_and_method():
    # The template's journals have their own Manual in/out lines; journal_id is optional
    # in v20, so they are not "owned" lines - they must be recognised by this pair.
    from defaults_library.matching_rules import DEFAULT_MATCHING_RULES
    rule = next(r for r in DEFAULT_MATCHING_RULES
                if r.matches_table("account_payment_method_line"))
    assert rule.columns == ["journal_id", "payment_method_id"]
