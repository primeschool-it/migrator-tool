"""A default the operator typed must actually reach the insert.

Two things conspired against that. Every target column with no same-named source column
is marked skipped when the mapping is synced - which is exactly the population that
needs a constant - and building the migration's column list dropped skipped columns
before it looked at their defaults. So the only way to fill a required column that the
source has no answer for was also the way guaranteed not to work: the value saved, the
UI showed it, and the table still failed with a not-null violation.

The rule is now: skip suppresses copying *the source column*; a default_value always
applies.
"""

import pytest

from src.models import ColumnMapping, TableMapping
from src.services.migration_service import MigrationService
from src.services.table_migrator import build_column_mapping


class FakeSession:
    """Returns the column mappings build_column_mapping asks for."""

    def __init__(self, columns):
        self._columns = columns

    async def execute(self, stmt):
        columns = self._columns

        class Result:
            def scalars(self):
                class Scalars:
                    def all(self_inner):
                        return columns
                return Scalars()

        return Result()


def _mapping():
    m = TableMapping(target_table="faturaqui_saft_invoice", source_table="faturaqui_saft_invoice")
    m.id = 1
    return m


@pytest.mark.asyncio
async def test_a_skipped_column_still_contributes_its_default():
    # customer_account_id: required in the target, absent from the source, so the sync
    # marked it skipped. The default is the only thing that can fill it.
    columns = [
        ColumnMapping(target_column="number", source_column="number", skip=False),
        ColumnMapping(target_column="customer_account_id", default_value="1", skip=True),
    ]

    built = await build_column_mapping(FakeSession(columns), _mapping(), None, None)

    assert built["defaults"]["customer_account_id"] == "1"
    # ...and skip still does its real job: no source column is copied into it.
    assert built["pairs"] == [("number", "number")]


@pytest.mark.asyncio
async def test_a_skipped_column_with_no_default_stays_out_entirely():
    columns = [
        ColumnMapping(target_column="number", source_column="number", skip=False),
        ColumnMapping(target_column="legacy_note", source_column="legacy_note", skip=True),
    ]

    built = await build_column_mapping(FakeSession(columns), _mapping(), None, None)

    assert "legacy_note" not in built["defaults"]
    assert "legacy_note" not in [tgt for _, tgt in built["pairs"]]


@pytest.mark.asyncio
async def test_one_source_column_can_fill_two_target_columns():
    # partner_id was kept and also renamed: both target columns must be filled. Keyed
    # by source, the second pair replaced the first and one column stayed empty - with
    # no error, because nothing knew a column had gone missing.
    columns = [
        ColumnMapping(target_column="partner_id", source_column="partner_id", skip=False),
        ColumnMapping(target_column="customer_id", source_column="partner_id", skip=False),
    ]

    built = await build_column_mapping(FakeSession(columns), _mapping(), None, None)

    assert sorted(built["pairs"]) == [("partner_id", "customer_id"), ("partner_id", "partner_id")]


class FakeDb:
    def __init__(self, rows, columns):
        self._rows = rows
        self._columns = columns
        self.inserted = []

    async def fetch(self, query, *args):
        if "column_name = 'id'" in query:
            return [{"1": 1}]
        if "information_schema.columns" in query:
            return [{"column_name": c, "data_type": "text"} for c in self._columns]
        if "pg_constraint" in query:
            return []
        return self._rows

    async def fetchrow(self, query, *args):
        return {"cnt": len(self._rows)}

    async def execute(self, query, *args):
        pass

    async def executemany(self, query, args_list):
        if query.startswith("INSERT"):
            self.inserted.extend(args_list)


@pytest.mark.asyncio
async def test_a_default_fills_a_mapped_column_whose_source_value_is_null():
    # The column is mapped, so it is "filled" - with NULL, which a NOT NULL target
    # rejects. A default exists for exactly this.
    source = FakeDb([{"id": 5, "account_id": None}], columns=["id", "account_id"])
    target = FakeDb([], columns=["id", "x_legacy_id", "account_id"])

    stats = await MigrationService().migrate_table(
        source_db=source,
        target_db=target,
        source_table="t",
        target_table="t",
        column_mapping={"account_id": "account_id"},
        defaults={"account_id": "1"},
        dry_run=True,
    )

    assert stats.to_insert == 1
    assert stats.errors == []


@pytest.mark.asyncio
async def test_a_default_never_overrides_a_real_source_value():
    source = FakeDb([{"id": 5, "account_id": "7"}], columns=["id", "account_id"])
    target = FakeDb([], columns=["id", "x_legacy_id", "account_id"])

    await MigrationService().migrate_table(
        source_db=source,
        target_db=target,
        source_table="t",
        target_table="t",
        column_mapping={"account_id": "account_id"},
        defaults={"account_id": "1"},
    )

    assert [v for row in target.inserted for v in row if v == "7"], target.inserted
    assert not [v for row in target.inserted for v in row if v == "1"]
