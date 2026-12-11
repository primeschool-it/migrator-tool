"""Table types decide whether, when and how a table migrates; stages follow required links."""

from src.services.fk_graph import ForeignKey
from src.services.table_types import (
    decide, effective_type, plan_stages, resolve_links,
)


def _d(table, **kw):
    base = dict(has_source=True, is_link=False, system_reason=None, wizard_reason=None,
                template_has_rows=False, source_rows=None, source_rows_shipped=None)
    base.update(kw)
    return decide(table, **base)[0]


def test_order_of_rules():
    assert _d("x", wizard_reason="w", system_reason="s") == "wizard"
    assert _d("x", system_reason="s") == "system"
    assert _d("x", has_source=False) == "excluded"
    assert _d("x_rel", is_link=True) == "link"
    assert _d("res_partner", template_has_rows=True) == "foundation"


def test_lookup_only_when_every_source_row_is_shipped():
    assert _d("res_currency", template_has_rows=True,
              source_rows=168, source_rows_shipped=168) == "lookup"
    # One row the client created: it must be migrated, so the table is config.
    assert _d("res_currency", template_has_rows=True,
              source_rows=169, source_rows_shipped=168) == "config"


def test_config_vs_data_by_template_rows():
    assert _d("account_tax", template_has_rows=True, source_rows=2,
              source_rows_shipped=0) == "config"
    assert _d("account_move", template_has_rows=False) == "data"


def test_link_between_unmigrated_tables_is_system():
    types = {"ir_ui_menu": ("system", ""), "res_groups": ("lookup", ""),
             "ir_ui_menu_group_rel": ("link", ""), "res_users": ("foundation", ""),
             "res_groups_users_rel": ("link", "")}
    out = resolve_links(types, {"ir_ui_menu_group_rel": ["ir_ui_menu", "res_groups"],
                                "res_groups_users_rel": ["res_groups", "res_users"]})
    assert out["ir_ui_menu_group_rel"][0] == "system"
    assert out["res_groups_users_rel"][0] == "link"


def _fk(child, col, parent, required=True):
    return ForeignKey(child, col, parent, "id", f"{child}_{col}_fkey", required)


def test_stage_is_raised_to_required_parents_only():
    types = {"res_partner": "foundation", "res_company": "foundation",
             "account_journal": "config", "account_move": "data",
             "res_company_journal_rel": "link", "weird_config": "config"}
    fks = [
        _fk("res_company", "partner_id", "res_partner"),
        _fk("res_partner", "company_id", "res_company", required=False),
        # optional forward link from stage 1 into stage 2: must not pull company to 2
        _fk("res_company", "default_journal_id", "account_journal", required=False),
        _fk("account_move", "journal_id", "account_journal"),
        _fk("res_company_journal_rel", "company_id", "res_company"),
        _fk("res_company_journal_rel", "journal_id", "account_journal"),
        # a config table that requires business data waits for it
        _fk("weird_config", "move_id", "account_move"),
    ]
    stages, order = plan_stages(types, fks)
    assert stages["res_partner"] == stages["res_company"] == 1
    assert stages["account_journal"] == 2
    assert stages["account_move"] == 3
    assert stages["res_company_journal_rel"] == 2  # after both sides
    assert stages["weird_config"] == 3
    assert order.index("res_partner") < order.index("res_company")


def test_effective_type_keeps_old_projects_working():
    assert effective_type("res_users", None, False) == "foundation"
    assert effective_type("account_move", None, False) == "data"
    assert effective_type("account_move", None, True) == "excluded"
    assert effective_type("account_tax", "config", True) == "excluded"  # skip wins
    assert effective_type("res_country", "lookup", True) == "lookup"


def test_runner_and_stage_routes_import():
    # Nothing else imports these in the unit tests; a broken import only showed at runtime.
    import src.api.routes.stages  # noqa: F401
    from src.services.migration_runner import run_migration, stage_plan  # noqa: F401


def test_plain_and_transactional_db_answer_the_same_calls():
    # classify_tables / stage checks call fetchval on a plain DatabaseService; it was
    # missing there, the AttributeError was swallowed, and no table looked like config.
    from src.services.database import DatabaseService, TransactionalDb
    for name in ("fetch", "fetchrow", "fetchval", "execute", "executemany"):
        assert hasattr(DatabaseService, name) and hasattr(TransactionalDb, name), name


def test_stage_order_ignores_chains_through_other_stages():
    # Stage 2's account_tax reached its own repartition lines through res_company
    # (stage 1) and account_move (stage 3); ordered globally, the lines loaded first
    # and could not match the template's lines on tax_id.
    types = {"res_company": "foundation", "account_tax": "config",
             "account_tax_repartition_line": "config", "account_move": "data",
             "account_move_line": "data"}
    fks = [
        _fk("account_tax", "company_id", "res_company", True),
        _fk("res_company", "account_opening_move_id", "account_move", False),
        _fk("account_move_line", "move_id", "account_move", True),
        _fk("account_move", "line_ref_id", "account_move_line", False),
        _fk("account_move_line", "tax_repartition_line_id", "account_tax_repartition_line", False),
        _fk("account_tax_repartition_line", "tax_id", "account_tax", False),
    ]
    stages, order = plan_stages(types, fks)
    assert stages["account_tax_repartition_line"] == 2
    assert order.index("account_tax") < order.index("account_tax_repartition_line")
    assert order.index("res_company") < order.index("account_tax")


def test_system_list_wins_over_a_stored_type():
    # Project 5 stored ir_model_data as "config" before it joined the system list;
    # Map tables does not re-decide typed tables, so the list itself must win.
    assert effective_type("ir_model_data", "config", False) == "system"
    assert effective_type("ir_ui_view", "data", False) == "system"
    assert effective_type("ir_attachment", "config", False) == "config"  # kept list
