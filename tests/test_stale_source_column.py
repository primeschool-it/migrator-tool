"""Map tables drops a column mapping whose source column the source no longer has
(src/api/routes/projects.py auto-map). Seen after Upgrade source: a project first mapped
on the v10 database kept statement line currency_id, which 13 -> 14 renamed - and reading
it failed the whole table."""

from src.api.routes.projects import stale_source_column


def test_gone_plain_column_is_stale():
    assert stale_source_column("currency_id", {"foreign_currency_id", "amount"})


def test_present_or_empty_or_expression_is_not():
    assert not stale_source_column("amount", {"amount"})
    assert not stale_source_column(None, {"amount"})
    assert not stale_source_column("move_id.date", {"amount"})
