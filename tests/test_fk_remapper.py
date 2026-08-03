"""Tests for FK remapping safety rules.

These use a fake db that records the SQL it is handed, so they run without a
Postgres instance. They pin the behaviours that silently corrupt data when they
regress - not the exact SQL text.

Run with `pytest tests/` or directly with `python tests/test_fk_remapper.py`.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.services.fk_remapper import FKRemapper  # noqa: E402


class FakeDB:
    """Minimal stand-in for DatabaseService."""

    def __init__(self, columns=None, parent_rows=None):
        # {(table, column)} that exist
        self.columns = columns if columns is not None else set()
        self.parent_rows = parent_rows if parent_rows is not None else []
        self.queries = []

    async def fetch(self, query, *args):
        self.queries.append((" ".join(query.split()), args))
        q = query.lower()

        if "information_schema.columns" in q:
            table, column = args[0], args[1]
            return [{"1": 1}] if (table, column) in self.columns else []
        if "as legacy_id" in q:  # the parent's {x_legacy_id -> id} map
            return self.parent_rows
        if "unnest" in q:  # the remapping UPDATE ... RETURNING
            return [{"?column?": 1} for _ in range(3)]  # 3 rows updated
        if "count(*)" in q:
            return [{"cnt": 0}]
        return []

    async def execute(self, query, *args):
        self.queries.append((" ".join(query.split()), args))


def run(coro):
    """Drive one coroutine to completion on a loop of its own.

    `asyncio.get_event_loop()` only works here while nothing else has run: once
    pytest-asyncio has opened and closed a loop for another test file, it raises
    "there is no current event loop" and these tests fail for a reason that has
    nothing to do with FK remapping. Owning the loop keeps them independent of what
    ran before them.
    """
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_only_migrated_rows_are_remapped():
    """The guard that stops template rows being re-pointed at the wrong parent.

    A template row's FK already holds a valid target id which may coincide with
    some source row's legacy id. Only rows with x_legacy_id set came from source.
    """
    db = FakeDB(
        columns={
            ("account_move_line", "account_id"),
            ("account_move_line", "x_legacy_id"),
        },
        parent_rows=[{"id": 101, "legacy_id": 5}],
    )
    stats = run(
        FKRemapper(db).remap_fk("account_move_line", "account_id", "account_account")
    )

    update = next(q for q, _ in db.queries if q.lower().startswith("update"))
    assert "c.x_legacy_id IS NOT NULL" in update, (
        "UPDATE must be restricted to migrated rows, or template rows get corrupted"
    )
    assert stats["errors"] == []
    assert stats["updated"] == 3


def test_refuses_when_child_has_no_x_legacy_id():
    """Without the marker, migrated and template rows are indistinguishable.

    M2M tables have no id, so x_legacy_id is never stamped. Refusing is correct;
    guessing would silently corrupt.
    """
    db = FakeDB(
        columns={("res_groups_users_rel", "gid")},  # no x_legacy_id
        parent_rows=[{"id": 101, "legacy_id": 5}],
    )
    stats = run(FKRemapper(db).remap_fk("res_groups_users_rel", "gid", "res_groups"))

    assert stats["updated"] == 0
    assert any("x_legacy_id" in e for e in stats["errors"])
    assert not any(q.lower().startswith("update") for q, _ in db.queries), (
        "must not issue an UPDATE it cannot do safely"
    )


def test_unmigrated_parent_is_reported_not_silently_skipped():
    db = FakeDB(
        columns={("child", "parent_id"), ("child", "x_legacy_id")},
        parent_rows=[],  # parent never migrated -> no x_legacy_id values
    )
    stats = run(FKRemapper(db).remap_fk("child", "parent_id", "parent"))

    assert stats["updated"] == 0
    assert any("migrate it before" in e for e in stats["errors"])


def test_missing_fk_column_is_reported():
    db = FakeDB(columns={("child", "x_legacy_id")}, parent_rows=[{"id": 1, "legacy_id": 2}])
    stats = run(FKRemapper(db).remap_fk("child", "nonexistent_id", "parent"))

    assert any("not found" in e for e in stats["errors"])


def test_id_values_are_parameterised_not_inlined():
    """Ids must travel as bind parameters - the old CASE-per-id built SQL text
    that grew with the row count."""
    db = FakeDB(
        columns={("child", "parent_id"), ("child", "x_legacy_id")},
        parent_rows=[{"id": 101, "legacy_id": 5}, {"id": 102, "legacy_id": 6}],
    )
    run(FKRemapper(db).remap_fk("child", "parent_id", "parent"))

    update, args = next(
        (q, a) for q, a in db.queries if q.lower().startswith("update")
    )
    assert args == ([5, 6], [101, 102]), "old/new ids must be bind parameters"
    assert "CASE" not in update
    assert "101" not in update, "ids must not be inlined into SQL text"


if __name__ == "__main__":
    passed = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"  PASS  {name}")
            passed += 1
    print(f"\n{passed} passed")
