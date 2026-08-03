"""An M2M link table must be a no-op on the second run.

It has no `id`, so it never gets an x_legacy_id stamp and nothing records that a link
was already migrated. The natural key is the row itself - its foreign keys - so
`migrate_table` falls back to matching on every mapped column when the table has no id.
"""

import pytest

from src.services.migration_service import MigrationService


class FakeDb:
    """Just enough of DatabaseService for migrate_table's read path."""

    def __init__(self, rows, has_id, columns):
        self._rows = rows
        self._has_id = has_id
        self._columns = columns
        self.inserted = []
        self.updated = []

    async def fetch(self, query, *args):
        if "column_name = 'id'" in query:
            return [{"1": 1}] if self._has_id else []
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
        (self.inserted if query.startswith("INSERT") else self.updated).extend(args_list)


@pytest.mark.asyncio
async def test_second_run_inserts_nothing_for_an_m2m_table():
    link = {"gid": 3, "uid": 2}
    source = FakeDb([link], has_id=False, columns=["gid", "uid"])
    target = FakeDb([link], has_id=False, columns=["gid", "uid"])

    stats = await MigrationService().migrate_table(
        source_db=source,
        target_db=target,
        source_table="res_groups_users_rel",
        target_table="res_groups_users_rel",
        column_mapping={"gid": "gid", "uid": "uid"},
    )

    # The link already exists in the target: recognised, not re-inserted.
    assert stats.to_insert == 0
    assert stats.duplicates_detected == 1
    assert target.inserted == []


@pytest.mark.asyncio
async def test_a_link_the_target_does_not_have_is_still_inserted():
    source = FakeDb([{"gid": 3, "uid": 2}], has_id=False, columns=["gid", "uid"])
    target = FakeDb([{"gid": 1, "uid": 1}], has_id=False, columns=["gid", "uid"])

    stats = await MigrationService().migrate_table(
        source_db=source,
        target_db=target,
        source_table="res_groups_users_rel",
        target_table="res_groups_users_rel",
        column_mapping={"gid": "gid", "uid": "uid"},
    )

    assert stats.to_insert == 1
    assert stats.duplicates_detected == 0
