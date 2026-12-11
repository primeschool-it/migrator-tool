"""xmlids Odoo renamed between 16.0 and 20.0.

Odoo 17 rewrote how a chart of accounts is installed. In 16 the records a
localisation creates for a company (accounts, taxes, tax groups, fiscal positions,
journals...) belong to the localisation module:

    l10n_generic_coa.1_sale_tax_template      (company 1's copy of a template record)
    l10n_generic_coa.tax_group_15             (tax groups had no company in 16)

From 17 on they all belong to `account`, named after the company that owns them:

    account.1_sale_tax_template
    account.1_tax_group_15

Compared exactly, none of them match, so a matched tax pointed at a newly inserted
duplicate tax group. The rename was verified on a v16 demo database against a v20
template; it dates from 17, so other pairs across 16 -> 17 likely need the same rule -
check against the Odoo source before registering it for them.

Candidates are only names; a candidate counts when the target has it, and only one.
"""

import re
from typing import Dict, List, Tuple

from ..registry import get_registry

_COMPANY_PREFIX = re.compile(r"^(\d+)_(.+)$")


def chart_xmlid_candidates(module: str, name: str, company_map: Dict[int, int]) -> List[Tuple[str, str]]:
    """Where a v16 xmlid lives in v20. [] when the record was not renamed."""
    if not module.startswith("l10n_"):
        return []
    m = _COMPANY_PREFIX.match(name)
    if m:
        # Company copy of a template record: same name, target company's id.
        target_company = company_map.get(int(m.group(1)))
        return [("account", f"{target_company}_{m.group(2)}")] if target_company else []
    # Shared in 16 (tax groups): one record per company in 20.
    return [("account", f"{c}_{name}") for c in sorted(set(company_map.values()))]


get_registry().register_xmlid_renames("16.0", "20.0", chart_xmlid_candidates)
