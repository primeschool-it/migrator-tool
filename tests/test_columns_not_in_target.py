"""Never send the target a column it does not have.

`res_partner.customer_rank` exists in the source and not in the target - the module
that defines it is installed on one side only. The mapping still names it, because the
mapping was built when both schemas were assumed to match, and the defaults library may
add one too.

Sending it failed the entire table on the first row: 1122 rows and 80 correct columns
lost to one column that could never have worked. A column the target does not have
cannot be written whatever the mapping says, so it is left out and named in the result.
"""

import pytest

from src.services.migration_service import MigrationService


class FakeDb:
    def __init__(self, rows, columns):
        self._rows = rows
        self._columns = columns
        self.insert_sql = None

    async def fetch(self, query, *args):
        if "column_name = 'id'" in query:
            return [{"1": 1}]
        if "information_schema.columns" in query:
            return [
                {"column_name": c, "data_type": "text", "table_name": args[0] if args else ""}
                for c in self._columns
            ]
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


async def _run(**kwargs):
    source = FakeDb(
        [{"id": 5, "name": "Acme", "customer_rank": 1}],
        columns=["id", "name", "customer_rank"],
    )
    target = FakeDb([], columns=["id", "x_legacy_id", "name"])
    stats = await MigrationService().migrate_table(
        source_db=source,
        target_db=target,
        source_table="res_partner",
        target_table="res_partner",
        **kwargs,
    )
    return stats, target


@pytest.mark.asyncio
async def test_a_mapped_column_the_target_lacks_is_dropped_and_named():
    stats, target = await _run(
        column_sources={"name": "name", "customer_rank": "customer_rank"}
    )

    assert stats.columns_not_in_target == ["customer_rank"]
    assert stats.errors == []
    assert stats.inserted == 1, "the other columns must still migrate"
    assert "customer_rank" not in target.insert_sql


@pytest.mark.asyncio
async def test_a_default_for_a_column_the_target_lacks_is_dropped_too():
    stats, target = await _run(
        column_sources={"name": "name"}, defaults={"customer_rank": "1"}
    )

    assert stats.columns_not_in_target == ["customer_rank"]
    assert stats.inserted == 1
    assert "customer_rank" not in target.insert_sql


@pytest.mark.asyncio
async def test_nothing_is_dropped_when_every_column_exists():
    stats, _ = await _run(column_sources={"name": "name"})

    assert stats.columns_not_in_target == []
    assert stats.inserted == 1
