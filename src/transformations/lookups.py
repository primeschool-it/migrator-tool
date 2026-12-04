"""Lookups transformations need from the databases, loaded in their `prefetch` hook."""

from typing import Dict

import asyncpg


async def company_map(source_db, target_db) -> Dict[int, int]:
    """{source company id: target company id}.

    Two sources, the first wins:
      1. res_company rows already migrated/matched (target x_legacy_id) - the normal
         case once res_company has run, multi-company included;
      2. the same xmlid in both databases (base.main_company) - so the main company is
         known even before res_company has been migrated, whatever it is named.
    A company found by neither is simply absent: callers must refuse rows for it rather
    than guess, because an account or a property in the wrong company is silent damage.
    """
    mapping: Dict[int, int] = {}
    try:
        for r in await target_db.fetch(
            "SELECT id, x_legacy_id FROM res_company WHERE x_legacy_id IS NOT NULL"
        ):
            mapping[r["x_legacy_id"]] = r["id"]
    except asyncpg.UndefinedColumnError:
        pass  # target not prepared yet: no x_legacy_id - fall through to xmlids

    src = await source_db.fetch(
        "SELECT res_id, module, name FROM ir_model_data "
        "WHERE model = 'res.company' AND module NOT IN ('__export__', '__import__')"
    )
    tgt = await target_db.fetch(
        "SELECT res_id, module, name FROM ir_model_data WHERE model = 'res.company'"
    )
    by_name = {(r["module"], r["name"]): r["res_id"] for r in tgt}
    for r in src:
        key = (r["module"], r["name"])
        if key in by_name:
            mapping.setdefault(r["res_id"], by_name[key])
    return mapping
