"""Tests for the portable knowledge-base bundle.

The bundle is what lets the mapping work move to another machine. These pin the
properties that make that safe:

  - no credentials ever leave the project row
  - mappings are matched by NAME, so a bundle applies to a database whose
    primary keys are completely different (ids are project-specific)
  - defaults and matching rules travel in the same file as the mappings

Run with `pytest tests/` or directly with `python tests/test_knowledge_base.py`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.api.routes.knowledge_base import (  # noqa: E402
    BUNDLE_VERSION,
    ColumnMappingBundle,
    KnowledgeBundle,
    TableMappingBundle,
)


def sample_bundle():
    return KnowledgeBundle(
        source_version="12.0",
        target_version="16.0",
        tables=[
            TableMappingBundle(
                target_table="account_account",
                source_table="account_account",
                matching_columns=["code", "company_id"],
                columns=[
                    ColumnMappingBundle(target_column="code", source_column="code"),
                    ColumnMappingBundle(
                        target_column="account_type",
                        source_column=None,
                        default_value="asset_current",
                        transformation="account_account_v12_v16",
                    ),
                ],
            )
        ],
        field_defaults=[
            {
                "table_pattern": "account_journal",
                "field_name": "invoice_reference_type",
                "default_value": "invoice",
                "description": "",
            }
        ],
        matching_rules=[
            {
                "table_pattern": "account_account",
                "columns": ["code", "company_id"],
                "description": "Accounts are unique by code per company",
                "priority": 10,
            }
        ],
    )


def test_bundle_carries_mappings_defaults_and_rules_together():
    """The whole point: one file, not three scattered sources."""
    b = sample_bundle()
    assert b.tables and b.field_defaults and b.matching_rules
    assert b.bundle_version == BUNDLE_VERSION


def test_bundle_round_trips_through_json():
    b = sample_bundle()
    restored = KnowledgeBundle.model_validate_json(b.model_dump_json())

    assert restored.tables[0].target_table == "account_account"
    assert restored.tables[0].matching_columns == ["code", "company_id"]
    assert restored.tables[0].columns[1].transformation == "account_account_v12_v16"
    assert restored.field_defaults == b.field_defaults
    assert restored.matching_rules == b.matching_rules


def _all_keys(obj):
    """Every field name appearing anywhere in a nested structure."""
    keys = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(k)
            keys |= _all_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            keys |= _all_keys(item)
    return keys


def test_bundle_contains_no_credentials_or_hosts():
    """A bundle is meant to be committed and shared - it must never carry secrets.

    Checks field names, not substrings: 'exported_at' contains 'port'.
    """
    keys = _all_keys(sample_bundle().model_dump())
    forbidden = {
        "source_password",
        "target_password",
        "template_password",
        "pg_superpass",
        "pg_superuser",
        "source_host",
        "target_host",
        "template_host",
        "source_port",
        "target_port",
        "source_user",
        "target_user",
        "target_odoo_password",
    }
    leaked = keys & forbidden
    assert not leaked, f"bundle must not carry credentials/hosts, found: {leaked}"


def test_bundle_carries_no_primary_keys():
    """Ids are project-specific. A bundle keyed on ids could not apply to another
    machine's database at all - everything must be keyed by name."""
    blob = sample_bundle().model_dump()
    table = blob["tables"][0]
    assert "id" not in table
    assert "project_id" not in table
    for col in table["columns"]:
        assert "id" not in col
        assert "table_mapping_id" not in col


def test_bundle_records_the_version_pair_it_describes():
    """Applying a v12->v16 bundle to a v13 project is a mistake worth warning about."""
    b = sample_bundle()
    assert b.source_version == "12.0"
    assert b.target_version == "16.0"


if __name__ == "__main__":
    passed = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"  PASS  {name}")
            passed += 1
    print(f"\n{passed} passed")
