"""Saved matches must not survive the target being recreated.

`TableMapping.id_mapping` records {target_id: source_id} pairs the operator confirmed
in the matching UI - res_users by login, and so on. Those target ids belong to the
target as it stood at that moment. Recreate the database from the template and any id
that a previous migration inserted is gone.

A stale entry fails silently, which is the dangerous part: the source row looks matched,
so it becomes an UPDATE of an id that does not exist. Postgres updates nothing, raises
nothing, and the row is simply absent from the target. Verify would later report it
missing with no failure anywhere to explain why.
"""

import pytest

from src.services.migration_service import MigrationService


class FakeDb:
    def __init__(self, rows, columns):
        self._rows = rows
        self._columns = columns
        self.inserted = []
        self.updated = []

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
        (self.inserted if query.startswith("INSERT") else self.updated).extend(args_list)


def _dbs(target_rows):
    source = FakeDb([{"id": 5, "login": "sales"}], columns=["id", "login"])
    target = FakeDb(target_rows, columns=["id", "x_legacy_id", "login"])
    return source, target


async def _run(source, target, id_mapping):
    return await MigrationService().migrate_table(
        source_db=source,
        target_db=target,
        source_table="res_users",
        target_table="res_users",
        column_mapping={"login": "login"},
        id_mapping=id_mapping,
    )


@pytest.mark.asyncio
async def test_a_match_whose_target_row_is_gone_is_ignored_and_counted():
    # 42 was matched before the database was recreated; the fresh copy has no such row.
    source, target = _dbs([{"id": 99, "x_legacy_id": None, "login": "admin"}])

    stats = await _run(source, target, {"42": 5})

    assert stats.stale_id_mappings == 1
    # The source row is migrated rather than quietly lost.
    assert stats.to_insert == 1
    assert stats.to_update == 0


@pytest.mark.asyncio
async def test_a_match_that_still_points_at_a_live_row_is_honoured():
    source, target = _dbs([{"id": 99, "x_legacy_id": None, "login": "admin"}])

    stats = await _run(source, target, {"99": 5})

    assert stats.stale_id_mappings == 0
    assert stats.to_update == 1
    assert stats.to_insert == 0
