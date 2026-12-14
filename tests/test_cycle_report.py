"""The cycle log keeps only what needs a look; a step that went well has no problems."""

from src.services.cycle_report import as_text, finalize_problems, stage_problems


def test_good_stage_has_no_problems():
    d = {"failed": [], "unmapped_fk_rows": 0, "warned": [
        {"table": "res_partner", "warnings": ["source ids kept on 36 new row(s)",
                                              "links translated to the target's ids: country_id (36)"]},
        {"table": "x_rel", "warnings": ["link table: ids translated to the target's for a (b)"]}]}
    assert stage_problems(d) is None


def test_real_warning_and_failure_are_kept():
    d = {"unmapped_fk_rows": 2,
         "failed": [{"table": "sale_order", "errors": ["null value in picking_policy"],
                     "error_details": [{"title": "Required value missing", "fix": "set a default"}]}],
         "warned": [{"table": "ir_cron", "warnings": [
             "links translated to the target's ids: user_id (12)",
             "2 new row(s) NOT written: ir_actions_server_id is required"]}]}
    p = stage_problems(d)
    assert p["failed"][0]["table"] == "sale_order" and p["failed"][0]["fix"] == "set a default"
    assert p["warnings"] == [{"table": "ir_cron",
                              "messages": ["2 new row(s) NOT written: ir_actions_server_id is required"]}]
    assert "2 link(s)" in p["unexpected"][0]


def test_finalize_removed_rows_are_reported():
    p = finalize_problems({"errors": [], "tables": [
        {"table": "mail_message", "removed_model_gone": {"mail.channel": 4}, "removed_record_missing": {}}]})
    assert p == {"unexpected": ["mail_message: 4 row(s) removed - model mail.channel does not exist in the target"]}


def test_text_download():
    txt = as_text("demo", "2026-12-14T12:00:00", [
        {"kind": "stage", "stage": 1, "dry_run": False, "ok": True, "summary": "5 tables", "at": "t1"},
        {"kind": "stage", "stage": 3, "dry_run": False, "ok": False, "summary": "1 FAILED", "at": "t2",
         "problems": {"failed": [{"table": "sale_order", "error": "boom", "title": "", "fix": ""}]}}])
    assert "OK   Stage 1: 5 tables" in txt and "FAILED sale_order: boom" in txt
