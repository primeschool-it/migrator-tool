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


def test_expression_index_with_coalesce_and_lower_is_a_key():
    """ir_filters: (model_id, COALESCE(user_id, -1), COALESCE(action_id, -1), lower(name))."""
    from src.services.natural_keys import coalesced_columns, index_columns
    d = ("CREATE UNIQUE INDEX ir_filters_name_model_uid_unique_action_index ON public.ir_filters "
         "USING btree (model_id, COALESCE(user_id, '-1'::integer), "
         "COALESCE(action_id, '-1'::integer), lower((name)::text))")
    assert index_columns(d) == ["model_id", "user_id", "action_id", "name"]
    assert coalesced_columns(d) == {"user_id", "action_id"}
    assert index_columns("CREATE UNIQUE INDEX x ON public.t USING btree (md5(body))") is None


def test_empty_values_match_only_where_the_key_coalesces():
    from src.services.migration_service import _match_keys
    assert _match_keys(["m", None, "n"]) == []
    assert _match_keys(["m", None, "n"], {1}) == _match_keys(["m", None, "n"], {1}) != []


def test_untranslated_id_matches_only_when_empty():
    from src.services.migration_service import _match_keys
    # action_id (position 2) is a record id the load cannot translate
    assert _match_keys(["account.invoice.report", None, None, "By Salespersons"],
                       {1, 2}, {2}) != []
    assert _match_keys(["project.task", 1, 143, "Stage"], {1, 2}, {2}) == []
