"""One source column feeding two target columns must fill both.

A renamed field that is also kept - `partner_id` in the source becoming both
`partner_id` and `customer_id` in the target - is ordinary in a version migration. The
engine took its column mapping as {source: target}, which cannot hold two entries for
one source, so the second silently replaced the first. The lost column was then filled
with nothing, and if it was NOT NULL the whole table failed on a constraint that named
the column but not the cause.

The mapping is keyed by target column now. That is the direction the domain runs in - a
target column is filled from exactly one place, a source column may fill several - so
the shape itself rules out both this bug and its mirror image.
"""

import pytest

from src.services.migration_service import MigrationService


class FakeDb:
    def __init__(self, rows, columns):
        self._rows = rows
        self._columns = columns
        self.insert_sql = None
        self.inserted = []

    async def fetch(self, query, *args):
        if "column_name = 'id'" in query:
            return [{"1": 1}]
        if "information_schema.columns" in query:
            return [{"column_name": c, "data_type": "integer"} for c in self._columns]
        if "pg_constraint" in query:
            return []
        return self._rows

    async def fetchrow(self, query, *args):
        return {"cnt": len(self._rows)}

    async def execute(self, query, *args):
        pass

    async def executemany(self, query, args_list):
        if query.startswith("INSERT"):
            self.insert_sql = query
            self.inserted.extend(args_list)


@pytest.mark.asyncio
async def test_both_target_columns_are_written():
    source = FakeDb([{"id": 5, "partner_id": 8}], columns=["id", "partner_id"])
    target = FakeDb([], columns=["id", "x_legacy_id", "partner_id", "customer_id"])

    stats = await MigrationService().migrate_table(
        source_db=source,
        target_db=target,
        source_table="faturaqui_saft_invoice",
        target_table="faturaqui_saft_invoice",
        column_sources={"partner_id": "partner_id", "customer_id": "partner_id"},
    )

    assert stats.inserted == 1
    assert "customer_id" in target.insert_sql and "partner_id" in target.insert_sql
    # The one source value reached both columns.
    assert [v for row in target.inserted for v in row].count(8) == 2


@pytest.mark.asyncio
async def test_the_source_column_is_read_once_however_many_targets_it_feeds():
    source = FakeDb([{"id": 5, "partner_id": 8}], columns=["id", "partner_id"])
    target = FakeDb([], columns=["id", "x_legacy_id", "partner_id", "customer_id"])
    seen = []
    original = source.fetch

    async def spy(query, *args):
        seen.append(query)
        return await original(query, *args)

    source.fetch = spy

    await MigrationService().migrate_table(
        source_db=source,
        target_db=target,
        source_table="t",
        target_table="t",
        column_sources={"partner_id": "partner_id", "customer_id": "partner_id"},
    )

    # Columns are qualified with the alias `t` (related-field joins sit beside them).
    select_row = next(q for q in seen if q.strip().startswith("SELECT t.id,"))
    assert select_row.count('"partner_id"') == 1, select_row


@pytest.mark.asyncio
async def test_a_one_to_one_mapping_is_unaffected():
    source = FakeDb([{"id": 5, "partner_id": 8}], columns=["id", "partner_id"])
    target = FakeDb([], columns=["id", "x_legacy_id", "partner_id"])

    stats = await MigrationService().migrate_table(
        source_db=source,
        target_db=target,
        source_table="t",
        target_table="t",
        column_sources={"partner_id": "partner_id"},
    )

    assert stats.inserted == 1
