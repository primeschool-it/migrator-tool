"""A migrated row must still point at the same thing, not at the same id.

The ids of a table nobody migrates are not stable across versions. res_country_state
went from 709 rows in v12 to 1667 in v16 and 76 shared ids name a different state - v16
inserted three Papua provinces and everything after them slid along. A partner carried
over with state_id = 640 was in Sulawesi Tengah and is now in Riau, with no error
anywhere and a row count that balances perfectly.

The only honest comparison is on something that means the same in both databases: the
parent's own natural key.
"""

import pytest

from src.services.verify_refs import _text, summarise, verify_reference


class FakeDb:
    """Answers the three shapes verify_reference asks for."""

    def __init__(self, columns=None, rows=None):
        self._columns = columns or {}
        self._rows = rows or []

    async def fetch(self, query, *args):
        if "information_schema.columns" in query:
            return [{"column_name": c} for c in self._columns.get(args[0], [])]
        return self._rows


def _dbs(source_rows, target_rows, parent_columns=("id", "code", "name")):
    columns = {
        "res_country_state": list(parent_columns),
        "res_partner": ["id", "name", "state_id", "x_legacy_id"],
    }
    return FakeDb(columns, source_rows), FakeDb(columns, target_rows)


@pytest.mark.asyncio
async def test_a_reference_that_still_means_the_same_state_passes():
    source, target = _dbs(
        [{"legacy": 41, "k": "11"}, {"legacy": 42, "k": "30"}],
        [{"legacy": 41, "k": "11"}, {"legacy": 42, "k": "30"}],
    )
    v = await verify_reference(source, target, "res_partner", "state_id", "res_country_state")
    assert v.key_column == "code"
    assert v.checked == 2
    assert v.ok


@pytest.mark.asyncio
async def test_the_same_id_naming_a_different_state_is_caught():
    # id 640: 'ST' Sulawesi Tengah in v12, 'RI' Riau in v16.
    source, target = _dbs([{"legacy": 41, "k": "ST"}], [{"legacy": 41, "k": "RI"}])
    v = await verify_reference(source, target, "res_partner", "state_id", "res_country_state")
    assert not v.ok
    assert v.mismatched == 1
    assert v.examples == [{"source_row": 41, "source": "ST", "target": "RI"}]


@pytest.mark.asyncio
async def test_an_id_pointing_at_nothing_is_reported_separately():
    # The FK is satisfiable in the target only because the row exists; here the join
    # finds no parent, which is a different problem from pointing at the wrong one.
    source, target = _dbs([{"legacy": 41, "k": "ST"}], [{"legacy": 41, "k": None}])
    v = await verify_reference(source, target, "res_partner", "state_id", "res_country_state")
    assert v.unresolved == 1
    assert v.mismatched == 0
    assert not v.ok


@pytest.mark.asyncio
async def test_code_is_preferred_over_name():
    # Names are translated, and v16 moved them to jsonb. A code is a code.
    source, target = _dbs([], [], parent_columns=("id", "name", "code"))
    v = await verify_reference(source, target, "res_partner", "state_id", "res_country_state")
    assert v.key_column == "code"


@pytest.mark.asyncio
async def test_a_parent_with_no_natural_key_is_skipped_not_guessed_at():
    source, target = _dbs([], [], parent_columns=("id", "sequence"))
    v = await verify_reference(source, target, "res_partner", "state_id", "res_country_state")
    assert v.key_column is None
    assert "nothing to compare" in v.note


@pytest.mark.asyncio
async def test_a_row_the_source_no_longer_has_is_not_counted():
    source, target = _dbs([], [{"legacy": 999, "k": "RI"}])
    v = await verify_reference(source, target, "res_partner", "state_id", "res_country_state")
    assert v.checked == 0


def test_a_v16_translation_is_compared_against_the_v12_string():
    # v16 stores name as {"en_US": "Lisboa"}; v12 stores 'Lisboa'. Same value.
    assert _text({"en_US": "Lisboa"}) == "Lisboa"
    assert _text('{"en_US": "Lisboa"}') == "Lisboa"
    assert _text("Lisboa") == "Lisboa"
    assert _text(None) is None


@pytest.mark.asyncio
async def test_the_summary_separates_problems_from_clean_and_skipped():
    source, target = _dbs([{"legacy": 1, "k": "A"}], [{"legacy": 1, "k": "B"}])
    bad = await verify_reference(source, target, "res_partner", "state_id", "res_country_state")
    source, target = _dbs([{"legacy": 1, "k": "A"}], [{"legacy": 1, "k": "A"}])
    good = await verify_reference(source, target, "res_partner", "country_id", "res_country_state")

    s = summarise([bad, good])
    assert s["references_checked"] == 2
    assert s["mismatched"] == 1
    assert [p["column"] for p in s["problems"]] == ["state_id"]
    assert [c["column"] for c in s["clean"]] == ["country_id"]
