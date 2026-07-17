"""Regression tests for transformation output reaching the written row.

The bug these pin: migrate_table built the row to INSERT purely from
column_mapping (source_col -> target_col). A transformation's computed target
column has no source column by definition - that is the entire point of it - so
its output was dropped and the library default was written instead. Every
migrated account landed as 'asset_current'.

Run with `pytest tests/` or directly with `python tests/test_transformations.py`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.transformations.v12_to_v16.account_account import (  # noqa: E402
    AccountAccountTransformation,
)


def build_values(row, column_mapping, defaults, transform_target_fields):
    """Mirrors the value-building step of MigrationService.migrate_table."""
    values = {}
    for src_col, tgt_col in column_mapping.items():
        if tgt_col != "id":
            values[tgt_col] = row[src_col]
    for tgt_col in transform_target_fields:
        if tgt_col != "id" and tgt_col in row:
            values[tgt_col] = row[tgt_col]
    for tgt_col, default_val in defaults.items():
        if tgt_col != "id" and tgt_col not in values:
            values[tgt_col] = default_val
    return values


COLUMN_MAPPING = {"code": "code", "name": "name", "company_id": "company_id"}
# 'account_type' does not exist in v12, so auto-map marks it skip and it is
# never in column_mapping. The defaults library supplies a fallback.
DEFAULTS = {"account_type": "asset_current"}


def _migrate(source_row):
    transform = AccountAccountTransformation()
    row = transform.transform(source_row)
    fields = set(transform.get_field_transformations().keys())
    return build_values(row, COLUMN_MAPPING, DEFAULTS, fields)


def test_computed_account_type_reaches_written_row():
    values = _migrate(
        {
            "id": 42,
            "_source_id": 42,
            "code": "1200",
            "name": "Debtors",
            "company_id": 1,
            "internal_type": "receivable",
            "internal_group": "asset",
        }
    )
    assert values["account_type"] == "asset_receivable", (
        "transformation output must not be discarded"
    )


def test_transformation_wins_over_library_default():
    values = _migrate(
        {
            "id": 7,
            "_source_id": 7,
            "code": "7000",
            "name": "Sales",
            "company_id": 1,
            "internal_type": "other",
            "internal_group": "income",
        }
    )
    assert values["account_type"] == "income"
    assert values["account_type"] != DEFAULTS["account_type"]


def test_default_still_applies_when_transformation_has_no_opinion():
    # An unmapped (internal_type, internal_group) pair falls back to the
    # transformation's own safe default rather than being left unset.
    values = _migrate(
        {
            "id": 9,
            "_source_id": 9,
            "code": "9999",
            "name": "Odd",
            "company_id": 1,
            "internal_type": "weird",
            "internal_group": "unknown",
        }
    )
    assert values["account_type"] == "asset_current"


def test_mapped_columns_still_copied():
    values = _migrate(
        {
            "id": 1,
            "_source_id": 1,
            "code": "1000",
            "name": "Cash",
            "company_id": 3,
            "internal_type": "liquidity",
            "internal_group": "asset",
        }
    )
    assert values["code"] == "1000"
    assert values["name"] == "Cash"
    assert values["company_id"] == 3
    assert values["account_type"] == "asset_cash"
    assert "id" not in values, "id is never written - rows get fresh target ids"


if __name__ == "__main__":
    passed = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"  PASS  {name}")
            passed += 1
    print(f"\n{passed} passed")
