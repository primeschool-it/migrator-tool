"""Counting whether the source's rows actually reached the target."""

import pytest

from src.services.verify import VerifyReport, verify_table


class CountingDb:
    """Answers the three questions verify_table asks."""

    def __init__(self, rows=0, stamped=0, columns=("id", "x_legacy_id")):
        self._rows = rows
        self._stamped = stamped
        self._columns = columns

    async def fetchrow(self, sql):
        return {"n": self._stamped if "DISTINCT x_legacy_id" in sql else self._rows}

    async def fetch(self, sql, *args):
        return [{"column_name": c} for c in self._columns if c in ("id", "x_legacy_id")]


@pytest.mark.asyncio
async def test_a_fully_migrated_table_is_complete():
    source = CountingDb(rows=28)
    target = CountingDb(rows=40, stamped=28)
    v = await verify_table(source, target, "res_partner", "res_partner")
    assert v.exact and v.ok
    assert v.missing == 0
    # The target legitimately holds more rows than the source: the template's own.
    assert v.target_rows == 40


@pytest.mark.asyncio
async def test_a_table_that_failed_reports_every_row_as_missing():
    source = CountingDb(rows=1122)
    target = CountingDb(rows=3, stamped=0)
    v = await verify_table(source, target, "mail_followers", "mail_followers")
    assert not v.ok
    assert v.missing == 1122


@pytest.mark.asyncio
async def test_a_partially_migrated_table_reports_the_shortfall():
    source = CountingDb(rows=100)
    target = CountingDb(rows=80, stamped=73)
    v = await verify_table(source, target, "t", "t")
    assert v.missing == 27


@pytest.mark.asyncio
async def test_a_link_table_is_counted_but_not_claimed_to_be_exact():
    # No `id`, so migrate_table never stamps it - counting stamps would say zero
    # however many links arrived. Row counts are all that can honestly be compared.
    source = CountingDb(rows=28)
    target = CountingDb(rows=41, stamped=0, columns=("x_legacy_id",))
    v = await verify_table(source, target, "res_groups_users_rel", "res_groups_users_rel")
    assert not v.exact
    assert v.missing == 0  # 41 >= 28
    assert v.ok


@pytest.mark.asyncio
async def test_an_unreadable_table_is_reported_not_raised():
    class Broken(CountingDb):
        async def fetchrow(self, sql):
            raise RuntimeError('relation "gone" does not exist')

    v = await verify_table(Broken(), CountingDb(), "gone", "gone")
    assert not v.ok
    assert "does not exist" in v.error


@pytest.mark.asyncio
async def test_the_report_totals_across_tables():
    report = VerifyReport()
    report.checked.append(await verify_table(CountingDb(10), CountingDb(10, 10), "a", "a"))
    report.checked.append(await verify_table(CountingDb(10), CountingDb(2, 2), "b", "b"))
    d = report.to_dict()
    assert d["tables_checked"] == 2
    assert d["tables_complete"] == 1
    assert d["missing_rows"] == 8
    assert [t["table"] for t in d["incomplete"]] == ["b"]
