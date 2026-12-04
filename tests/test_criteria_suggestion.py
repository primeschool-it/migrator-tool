"""Suggested criteria: version knowledge first, then the library, only with columns the
target actually has, never `id`."""

from src.services.criteria_suggestion import suggest_criteria

V20_ACCOUNT_COLUMNS = ["id", "code_store", "name", "account_type", "active"]
V16_ACCOUNT_COLUMNS = ["id", "code", "company_id", "name", "account_type"]


def test_knowledge_wins_on_a_v20_target():
    s = suggest_criteria("16.0", "20.0", "account_account", V20_ACCOUNT_COLUMNS)
    assert s["columns"] == ["code_store"] and s["source"] == "knowledge"


def test_library_rule_with_columns_the_target_lacks_is_not_suggested():
    # The built-in code + company_id rule must not be offered for a v20 account table.
    assert suggest_criteria("16.0", "18.0", "account_account", V20_ACCOUNT_COLUMNS) is None


def test_library_rule_still_applies_where_its_columns_exist():
    s = suggest_criteria("12.0", "16.0", "account_account", V16_ACCOUNT_COLUMNS)
    assert s["columns"] == ["code", "company_id"] and s["source"] == "library"
