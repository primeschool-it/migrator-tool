"""v16 chart-of-accounts xmlids (l10n_*) are found under their v20 names (account.<company>_).

A stage-2 run matched no tax group: v16 `l10n_generic_coa.tax_group_15` is v20
`account.1_tax_group_15`, so both groups were inserted again and the migrated taxes
pointed at the duplicates.
"""

import asyncio

from src.services.migration_service import _xmlid_matches
from src.transformations.registry import get_registry
from src.transformations.v16_to_v20.xmlids import chart_xmlid_candidates, xmlid_candidates


def test_company_copy_gets_the_target_company_id():
    assert chart_xmlid_candidates("l10n_generic_coa", "1_sale_tax_template", {1: 3}) == [
        ("account", "3_sale_tax_template")]


def test_record_shared_in_16_is_looked_up_per_company():
    assert chart_xmlid_candidates("l10n_generic_coa", "tax_group_15", {1: 1, 2: 5}) == [
        ("account", "1_tax_group_15"), ("account", "5_tax_group_15")]


def test_other_modules_are_not_renamed():
    assert chart_xmlid_candidates("account", "tax_group_taxes", {1: 1}) == []
    assert chart_xmlid_candidates("base", "main_company", {1: 1}) == []


def test_unknown_company_gives_no_candidate():
    assert chart_xmlid_candidates("l10n_be", "2_a100", {1: 1}) == []


def test_registered_for_16_to_20_only():
    assert get_registry().get_xmlid_renames("16.0", "20.0") is xmlid_candidates
    assert get_registry().get_xmlid_renames("12.0", "16.0") is None


class _Db:
    def __init__(self, xmlids):
        self.xmlids = xmlids  # model -> [(res_id, module, name)]

    async def fetch(self, sql, *args):
        if "res.company" in sql:
            return [{"res_id": 1, "module": "base", "name": "main_company"}]
        if "x_legacy_id" in sql:
            return []
        return [{"res_id": i, "module": m, "name": n} for i, m, n in self.xmlids]


def test_matching_uses_the_rename_only_with_the_version_pair():
    source = _Db([(2, "l10n_generic_coa", "tax_group_15"), (1, "account", "tax_group_taxes")])
    target = _Db([(1, "account", "1_tax_group_15"), (2, "account", "1_tax_group_0")])
    run = lambda v: asyncio.run(_xmlid_matches(
        source, target, "account_tax_group", "account_tax_group", v))
    assert run(("16.0", "20.0")) == {2: 1}   # "Taxes" has no v20 counterpart: inserted
    assert run(None) == {}
