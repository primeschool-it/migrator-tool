"""Currencies, countries, states, languages are not migrated, but links to them are
translated by ISO code where the xmlid finds nothing (hand-made or re-keyed records)."""

import asyncio

from src.services.reference_keys import code_matches


class _Db:
    def __init__(self, rows):
        self.rows = rows  # [(id, key)]

    async def fetch(self, sql, *args):
        return [{"id": i, "k": k} for i, k in self.rows]


def _run(src, tgt, table):
    return asyncio.run(code_matches(_Db(src), _Db(tgt), table))


def test_state_is_country_code_plus_state_code():
    # Same state code in two countries must not be confused: the key carries the country.
    src = [(10, "US/CA"), (11, "ES/CA")]
    tgt = [(500, "ES/CA"), (501, "US/CA")]
    assert _run(src, tgt, "res_country_state") == {10: 501, 11: 500}


def test_currency_by_iso_code():
    assert _run([(1, "EUR"), (2, "ZWL")], [(9, "EUR"), (8, "ZWG")], "res_currency") == {1: 9}


def test_ambiguous_target_code_is_not_used():
    assert _run([(1, "XX")], [(5, "XX"), (6, "XX")], "res_country") == {}


def test_other_tables_have_no_code_key():
    assert _run([(1, "A")], [(1, "A")], "res_partner") == {}
