"""Standard codes that identify Odoo's reference records across databases.

Currencies, countries, states and languages are never migrated: the target ships its
own (system tables). But records that link to them must find the right target row, and
the two databases can differ - ids always, xmlids sometimes (a state renamed or
removed between versions, a currency or state the client created by hand, which has no
module xmlid at all). Their ISO codes do not differ, so after x_legacy_id and the xmlid,
a link is translated by:

    res_currency       ISO code               (name: 'EUR')
    res_country        ISO code               (code: 'US')
    res_country_state  country ISO code + state code ('US' + 'CA') - the country's id
                       differs per database, its code does not
    res_lang           language code          (code: 'en_US')

Codes are compared case-insensitively; a code held by more than one target row is
ambiguous and is not used. Nothing here depends on a version pair.
"""

from typing import Dict

import asyncpg

KEY_SQL: Dict[str, str] = {
    "res_currency": "SELECT id, upper(name) AS k FROM res_currency",
    "res_country": "SELECT id, upper(code) AS k FROM res_country",
    "res_country_state": (
        "SELECT s.id, upper(c.code) || '/' || upper(s.code) AS k "
        "FROM res_country_state s JOIN res_country c ON c.id = s.country_id"
    ),
    "res_lang": "SELECT id, code AS k FROM res_lang",
}


async def _keys(db, table: str) -> Dict[str, list]:
    out: Dict[str, list] = {}
    for r in await db.fetch(KEY_SQL[table]):
        if r["k"]:
            out.setdefault(r["k"], []).append(r["id"])
    return out


async def code_matches(source_db, target_db, table: str) -> Dict[int, int]:
    """{source id: target id} by standard code; {} for tables without one."""
    if table not in KEY_SQL:
        return {}
    try:
        src, tgt = await _keys(source_db, table), await _keys(target_db, table)
    except (asyncpg.PostgresError, KeyError):
        return {}  # column missing in one version: no code to compare
    return {
        sid: tgt[k][0]
        for k, sids in src.items() if len(tgt.get(k, ())) == 1
        for sid in sids
    }
