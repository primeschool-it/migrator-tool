"""Tests for the FK dependency graph.

Pure logic, no database required: run with `pytest tests/` or directly with
`python tests/test_fk_graph.py`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.services.fk_graph import (  # noqa: E402
    ForeignKey,
    build_dependency_graph,
    fks_referencing,
    migration_order,
)


def fk(child, col, parent):
    return ForeignKey(child_table=child, fk_column=col, parent_table=parent)


def test_parents_come_before_children():
    fks = [
        fk("account_move_line", "move_id", "account_move"),
        fk("account_move_line", "account_id", "account_account"),
        fk("account_move", "journal_id", "account_journal"),
    ]
    order, cycles = migration_order(fks)

    assert cycles == []
    assert order.index("account_account") < order.index("account_move_line")
    assert order.index("account_move") < order.index("account_move_line")
    assert order.index("account_journal") < order.index("account_move")


def test_self_reference_does_not_deadlock():
    # res_partner.parent_id -> res_partner.id. The table must still be orderable;
    # the self-FK is fixed by a post-load remap, not by ordering.
    fks = [fk("res_partner", "parent_id", "res_partner")]
    order, cycles = migration_order(fks)

    assert order == ["res_partner"]
    assert cycles == []


def test_circular_fks_are_reported_not_dropped():
    # res_company <-> res_partner is a real Odoo cycle. Both tables must still
    # appear in the order, and the cycle must be reported.
    fks = [
        fk("res_company", "partner_id", "res_partner"),
        fk("res_partner", "company_id", "res_company"),
        fk("res_users", "company_id", "res_company"),
    ]
    order, cycles = migration_order(fks)

    assert set(order) == {"res_company", "res_partner", "res_users"}
    assert ["res_company", "res_partner"] in cycles


def test_order_is_deterministic():
    fks = [
        fk("b", "a_id", "a"),
        fk("c", "a_id", "a"),
        fk("d", "b_id", "b"),
    ]
    first, _ = migration_order(fks)
    for _ in range(5):
        again, _ = migration_order(list(reversed(fks)))
        assert again == first, "order must not depend on input ordering"
    # Alphabetical within a layer.
    assert first == ["a", "b", "c", "d"]


def test_tables_filter_excludes_unmigrated_parents():
    # If the operator only migrates a subset, FKs to skipped tables must not
    # drag those tables into the order.
    fks = [
        fk("account_move_line", "account_id", "account_account"),
        fk("account_move_line", "ir_thing_id", "ir_thing"),
    ]
    order, _ = migration_order(fks, tables={"account_move_line", "account_account"})

    assert set(order) == {"account_move_line", "account_account"}
    assert "ir_thing" not in order


def test_isolated_tables_are_included():
    order, cycles = migration_order([], tables={"res_lang", "res_currency"})
    assert order == ["res_currency", "res_lang"]
    assert cycles == []


def test_fks_referencing_finds_children_to_remap():
    fks = [
        fk("account_move_line", "account_id", "account_account"),
        fk("account_journal", "default_account_id", "account_account"),
        fk("account_move", "journal_id", "account_journal"),
    ]
    children = fks_referencing(fks, "account_account")

    assert {(c.child_table, c.fk_column) for c in children} == {
        ("account_move_line", "account_id"),
        ("account_journal", "default_account_id"),
    }


def test_build_dependency_graph_records_parents():
    graph = build_dependency_graph([fk("child", "p_id", "parent")])
    assert graph == {"child": {"parent"}, "parent": set()}


if __name__ == "__main__":
    passed = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"  PASS  {name}")
            passed += 1
    print(f"\n{passed} passed")


def test_optional_parent_loads_first_when_nothing_forbids_it():
    # v20 account_tax_repartition_line.tax_id is optional, yet matching template lines
    # needs it translated - so the tax must load first. Alphabetically it came first.
    fks = [ForeignKey("account_tax_repartition_line", "tax_id", "account_tax", is_required=False)]
    order, cycles = migration_order(fks, tables={"account_tax", "account_tax_repartition_line"})
    assert order == ["account_tax", "account_tax_repartition_line"]
    assert cycles == []


def test_cycle_of_optional_fks_is_broken_not_reported():
    fks = [
        ForeignKey("res_partner", "user_id", "res_users", is_required=False),
        ForeignKey("res_users", "partner_id", "res_partner"),
        ForeignKey("account_move", "create_uid", "res_users", is_required=False),
    ]
    order, cycles = migration_order(fks, tables={"res_partner", "res_users", "account_move"})
    # required wins: partner before users; account_move after its optional parent
    assert order.index("res_partner") < order.index("res_users") < order.index("account_move")
    assert cycles == []
