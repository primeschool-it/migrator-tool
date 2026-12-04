"""Stored related fields are followed through the source, from the target's definition.

v17 made account.bank.statement.line.journal_id a stored, required column
(related='move_id.journal_id'); v16 had no such column. Without following the path
the table failed on NOT NULL; with a constant default every line of a multi-journal
database would land in one journal.
"""

from src.services.related_fields import plan_related

# A v16-shaped source catalog.
COLUMNS = {
    "account_bank_statement_line": {"id", "move_id", "statement_id", "amount"},
    "account_move": {"id", "journal_id", "company_id", "name"},
    "account_journal": {"id", "company_id", "name"},
    "account_bank_statement": {"id", "journal_id"},
}
M2O = {
    ("account_bank_statement_line", "move_id"): "account_move",
    ("account_bank_statement_line", "statement_id"): "account_bank_statement",
    ("account_move", "journal_id"): "account_journal",
    ("account_bank_statement", "journal_id"): "account_journal",
}
LINE = "account_bank_statement_line"


def test_one_step_path_becomes_one_join():
    plan = plan_related({"journal_id": "move_id.journal_id"}, LINE, {}, COLUMNS, M2O)
    assert plan.unresolved == {}
    assert plan.joins == ['LEFT JOIN "account_move" r1 ON r1.id = t."move_id"']
    assert plan.selects == {"__rel__journal_id": 'r1."journal_id"'}
    assert plan.sources == {"journal_id": "__rel__journal_id"}


def test_paths_through_the_same_step_share_a_join():
    plan = plan_related(
        {"journal_id": "move_id.journal_id", "company_id": "move_id.company_id"},
        LINE, {}, COLUMNS, M2O,
    )
    assert len(plan.joins) == 1
    assert plan.selects == {
        "__rel__company_id": 'r1."company_id"',
        "__rel__journal_id": 'r1."journal_id"',
    }


def test_two_step_path():
    plan = plan_related({"company_id": "move_id.journal_id.company_id"}, LINE, {}, COLUMNS, M2O)
    assert plan.joins == [
        'LEFT JOIN "account_move" r1 ON r1.id = t."move_id"',
        'LEFT JOIN "account_journal" r2 ON r2.id = r1."journal_id"',
    ]
    assert plan.selects == {"__rel__company_id": 'r2."company_id"'}


def test_first_step_follows_the_operators_rename():
    # The target's move_id is mapped from a differently named source column.
    columns = {**COLUMNS, LINE: {"id", "entry_id"}}
    m2o = {**M2O, (LINE, "entry_id"): "account_move"}
    plan = plan_related(
        {"journal_id": "move_id.journal_id"}, LINE, {"move_id": "entry_id"}, columns, m2o
    )
    assert plan.joins == ['LEFT JOIN "account_move" r1 ON r1.id = t."entry_id"']


def test_first_step_that_is_itself_new_and_related_is_expanded():
    # Target: company_id = journal_id.company_id, journal_id = move_id.journal_id.
    # The source has neither on the line; it has move_id.
    defs = {"journal_id": "move_id.journal_id", "company_id": "journal_id.company_id"}
    plan = plan_related({"company_id": defs["company_id"]}, LINE, {}, COLUMNS, M2O, all_defs=defs)
    assert plan.unresolved == {}
    assert plan.paths == {"company_id": "move_id.journal_id.company_id"}


def test_missing_first_step_is_reported_not_guessed():
    plan = plan_related({"x": "partner_id.name"}, LINE, {}, COLUMNS, M2O)
    assert plan.sources == {}
    assert plan.unresolved == {"x": "partner_id is not a column of the source table"}


def test_step_that_is_not_a_many2one_is_reported():
    plan = plan_related({"x": "amount.name"}, LINE, {}, COLUMNS, M2O)
    assert plan.unresolved == {"x": f"{LINE}.amount is not a many-to-one in the source"}


def test_last_step_missing_in_source_is_reported():
    plan = plan_related({"x": "move_id.ref"}, LINE, {}, COLUMNS, M2O)
    assert plan.unresolved == {"x": "account_move.ref is not a column in the source"}


def test_expansion_cycle_is_bounded():
    defs = {"a": "b.x", "b": "a.y"}
    plan = plan_related({"a": "b.x"}, LINE, {}, COLUMNS, M2O, all_defs=defs)
    assert "nest more than" in plan.unresolved["a"]
