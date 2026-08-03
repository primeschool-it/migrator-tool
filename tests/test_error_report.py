"""Postgres errors, translated into something an operator can act on."""

from src.services.error_report import explain


def test_not_null_names_the_column_and_points_at_defaults():
    r = explain(
        'null value in column "customer_id" of relation "faturaqui_saft_invoice" '
        "violates not-null constraint\nDETAIL:  Failing row contains (1, null, 1)"
    )
    assert r["kind"] == "missing-required-value"
    assert r["column"] == "customer_id"
    assert r["table"] == "faturaqui_saft_invoice"
    assert "Fetch Defaults" in r["fix"]


def test_missing_column_points_at_the_module_report():
    r = explain('column "customer_rank" of relation "res_partner" does not exist')
    assert r["kind"] == "column-not-in-target"
    assert r["column"] == "customer_rank"
    assert "Database Report" in r["fix"]


def test_check_constraint_points_at_a_transformation():
    r = explain(
        'new row for relation "res_users" violates check constraint '
        '"res_users_notification_type"'
    )
    assert r["kind"] == "check-constraint"
    assert r["constraint"] == "res_users_notification_type"
    assert "transformations" in r["fix"]


def test_duplicate_key_names_the_columns_to_match_on():
    r = explain(
        'duplicate key value violates unique constraint "res_groups_users_rel_pkey"\n'
        "DETAIL:  Key (gid, uid)=(3, 2) already exists."
    )
    assert r["kind"] == "duplicate"
    assert r["column"] == "gid, uid"
    assert "matching criteria" in r["fix"]


def test_foreign_key_violation():
    r = explain(
        'insert or update on table "mail_message" violates foreign key constraint '
        '"mail_message_author_id_fkey"'
    )
    assert r["kind"] == "foreign-key"
    assert r["table"] == "mail_message"


def test_json_and_type_mismatch_are_recognised():
    assert explain('invalid input syntax for type json')["kind"] == "json-shape"
    r = explain("invalid input for query argument $16: 2 (expected str, got int)")
    assert r["kind"] == "type-mismatch"
    assert "16" in r["detail"]


def test_unknown_errors_still_produce_a_title():
    r = explain("something nobody predicted\nwith a second line")
    assert r["kind"] == "other"
    assert r["title"] == "something nobody predicted"
    assert r["raw"].startswith("something")


def test_exception_attributes_win_over_the_message():
    class FakeError(Exception):
        column_name = "server_type"
        table_name = "fetchmail_server"
        constraint_name = None

        def __str__(self):
            return (
                'null value in column "server_type" of relation "fetchmail_server" '
                "violates not-null constraint"
            )

    r = explain(FakeError())
    assert r["column"] == "server_type"
    assert r["table"] == "fetchmail_server"
