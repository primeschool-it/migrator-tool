"""v16 accounts become v20 accounts: code per company in code_store, company link rows,
active = not deprecated; and matching compares company-dependent JSON entry by entry."""

import asyncio
import json

import pytest

from src.services.migration_service import _match_keys
from src.transformations.registry import get_registry


def _t(companies=None):
    t = get_registry().get_transformation("16.0", "20.0", "account_account")
    assert t is not None
    t.companies = companies or {1: 1}
    return t


def test_code_and_company_become_code_store():
    row = _t({1: 1}).transform({"code": "101000", "company_id": 1, "deprecated": False})
    assert json.loads(row["code_store"]) == {"1": "101000"}
    assert row["active"] is True


def test_company_is_translated_not_copied():
    # Source company 3 became target company 7: the key must be the target's id.
    row = _t({3: 7}).transform({"code": "101000", "company_id": 3, "deprecated": True})
    assert json.loads(row["code_store"]) == {"7": "101000"}
    assert row["active"] is False


def test_matching_is_criteria_supplied_by_the_knowledge():
    assert _t().default_matching_columns == ["code_store"]


# -- matching ---------------------------------------------------------------------

def test_scalar_keys_compare_as_text_as_before():
    assert _match_keys([5, "abc"]) == [("5", "abc")]
    assert _match_keys([None, "abc"]) == []


def test_json_object_matches_entry_by_entry():
    source = _match_keys(['{"1": "101000"}'])
    target_shared = _match_keys(['{"1": "101000", "2": "1010"}'])
    assert set(source) & set(target_shared)


def test_same_code_other_company_does_not_match():
    assert not set(_match_keys(['{"2": "101000"}'])) & set(_match_keys(['{"1": "101000"}']))


# -- prefetch refuses what it cannot translate -------------------------------------

class FakeDb:
    def __init__(self, answers):
        self.answers = answers

    async def fetch(self, query, *args):
        for needle, rows in self.answers.items():
            if needle in query:
                return rows
        return []


def test_unknown_company_stops_the_table():
    t = get_registry().get_transformation("16.0", "20.0", "account_account")
    source = FakeDb({
        "DISTINCT company_id": [{"company_id": 1}, {"company_id": 2}],
        "ir_model_data": [{"res_id": 1, "module": "base", "name": "main_company"}],
    })
    target = FakeDb({
        "x_legacy_id": [],
        "ir_model_data": [{"res_id": 1, "module": "base", "name": "main_company"}],
    })
    with pytest.raises(RuntimeError, match=r"company id\(s\) \[2\]"):
        asyncio.run(t.prefetch(source, target))
