"""The matching criteria a table should start with - one answer for the page and Auto-map.

Order, first usable wins:
  1. Version knowledge: the transformation for this project's version pair declares how
     the table's rows are recognised (v16->v20 account_account: code_store, per company).
  2. The rule library (built-in + user rules).

A suggestion is only usable if **every column exists in the target table**. The built-in
`account_account: code + company_id` rule was written for targets that had those
columns; on a v20 target neither exists, so pre-filling it made matching look for
nothing, find nothing, and insert every account as a duplicate - while, being the
operator's criteria, it also overrode the knowledge that would have worked.
"""

from typing import Dict, Iterable, Optional


def suggest_criteria(
    source_version: Optional[str],
    target_version: Optional[str],
    target_table: str,
    target_columns: Iterable[str],
) -> Optional[Dict]:
    """{"columns", "description", "source": "knowledge"|"library"} or None."""
    from defaults_library.matching_rules import library
    from src.transformations.registry import get_registry

    cols = set(target_columns)

    if source_version and target_version:
        t = get_registry().get_transformation(source_version, target_version, target_table)
        if t and t.default_matching_columns and set(t.default_matching_columns) <= cols:
            return {
                "columns": list(t.default_matching_columns),
                "description": (
                    f"From the {source_version} → {target_version} knowledge for "
                    f"{target_table}"
                ),
                "source": "knowledge",
            }

    rule = library.find_rule(target_table)
    if rule and rule.columns and set(rule.columns) <= cols and "id" not in rule.columns:
        return {"columns": list(rule.columns), "description": rule.description, "source": "library"}
    return None
