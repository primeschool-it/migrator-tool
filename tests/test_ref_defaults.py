"""Defaults given as an xmlid (ref:module.name) resolve to the record's id in each target."""

import asyncio

from src.services.pg_coerce import default_problem
from src.services.table_migrator import resolve_ref_defaults
from src.transformations.registry import get_registry


class Target:
    async def fetchval(self, sql, module, name):
        return {("base", "user_admin"): 2, ("utm", "default_utm_stage"): 7}.get((module, name))


def test_refs_become_this_targets_ids():
    out = asyncio.run(resolve_ref_defaults(Target(), {
        "user_id": "ref:base.user_admin", "stage_id": "ref:utm.default_utm_stage",
        "color": "3"}))
    assert out == {"user_id": "2", "stage_id": "7", "color": "3"}


def test_unknown_ref_is_reported_not_written():
    out = asyncio.run(resolve_ref_defaults(Target(), {"user_id": "ref:base.nobody"}))
    assert out == {"user_id": "ref:base.nobody"}
    assert "xmlid" in default_problem(out["user_id"], "integer")


def test_library_has_utm_campaign_refs_not_ids():
    from defaults_library.field_defaults import defaults_library
    d = defaults_library.get_table_defaults("utm_campaign")
    assert d["user_id"] == "ref:base.user_admin" and d["stage_id"] == "ref:utm.default_utm_stage"


def test_v12_name_fills_v16_title():
    t = get_registry().get_transformation("12.0", "16.0", "utm_campaign")
    assert t.get_field_transformations()["title"].apply({"name": "Sale"}) == "Sale"
