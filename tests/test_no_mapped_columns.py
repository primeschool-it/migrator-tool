"""A migrated table with no mapped column fails with a clear message, not a SQL syntax error.

It happened to tables added by Map tables: auto-map paired the table but not its columns
(unflushed session), classify typed it "link", and the stage sent Postgres an empty
column list - `syntax error at or near ")"`. Auto-map now flushes; this is the backstop.
"""

import asyncio
from types import SimpleNamespace

import src.services.table_migrator as tm


def test_table_without_columns_says_what_to_do(monkeypatch):
    async def built(*a, **kw):
        return {"column_sources": {}, "defaults": {}, "related": {}, "related_defs": {},
                "auto_mapped": False}

    monkeypatch.setattr(tm, "build_column_mapping", built)
    mapping = SimpleNamespace(target_table="team_favorite_user_rel",
                              source_table="team_favorite_user_rel", table_type="link",
                              skip=False, matching_columns=None)
    project = SimpleNamespace(source_version="12.0", target_version="16.0", id=1)
    res = asyncio.run(tm.migrate_mapped_table(None, project, mapping, None, None,
                                              write_log=False))
    assert not res.ok
    assert "press Map tables" in res.errors[0]
