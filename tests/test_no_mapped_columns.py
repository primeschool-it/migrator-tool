"""A migrated table with no mapped column is skipped and listed to check - not a SQL syntax error.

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
    # nothing to copy: skipped (a failure would roll a Full run back), not silent
    assert res.skipped_reason == tm.NO_COLUMNS and not res.errors


def test_no_column_skip_is_listed_to_check():
    from src.services.cycle_report import stage_problems

    p = stage_problems({"skipped": [
        {"table": "team_favorite_user_rel", "skipped_reason": tm.NO_COLUMNS},
        {"table": "base_import_tests", "skipped_reason": "wizard"},  # routine skip: not listed
    ]})
    assert p == {"unexpected": [f"team_favorite_user_rel: {tm.NO_COLUMNS}"]}


def test_insert_with_no_columns_is_refused_in_plain_words():
    from src.services.migration_service import MigrationService

    class Db:
        async def fetch(self, *a):
            return []

        async def executemany(self, sql, batch):
            raise AssertionError("must not reach Postgres: " + sql)

    try:
        asyncio.run(MigrationService()._bulk_insert(Db(), "t", [{"values": {}}]))
    except ValueError as e:
        assert "no column to write" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_library_defaults_only_for_columns_the_target_has(monkeypatch):
    """sale_stock's res_company.picking_policy is knowledge for targets with stock; a
    target without it gets no default - and so no "column left out" warning."""
    import src.services.related_fields as rf

    async def no_related(db, table):
        return {}

    monkeypatch.setattr(rf, "related_definitions", no_related)

    class Res:
        def scalars(self):
            return self

        def all(self):
            return [SimpleNamespace(target_column="name", source_column="name",
                                    skip=False, default_value=None)]

    class Db:
        async def execute(self, *a):
            return Res()

    class Target:
        async def get_columns(self, table):
            return [{"column_name": c} for c in ("id", "name", "security_lead")]

    mapping = SimpleNamespace(id=1, target_table="res_company", source_table="res_company")
    built = asyncio.run(tm.build_column_mapping(Db(), mapping, None, Target()))
    assert built["defaults"] == {"security_lead": "0"}   # picking_policy, horizon_days: absent
