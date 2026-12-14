"""Full run: all stages + Finalize in one transaction, kept only when nothing failed."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import src.services.full_run as fr


class FakeTarget:
    def __init__(self):
        self.outcome = None

    @asynccontextmanager
    async def atomic(self):
        try:
            yield "tx"
        except BaseException:
            self.outcome = "rolled back"
            raise
        self.outcome = "committed"


def _result(failed=()):
    d = {"tables_loaded": 3, "rows_inserted": 5, "rows_updated": 1, "fks_rewritten": 0,
         "tables_failed": len(failed), "failed": [{"table": t, "errors": ["boom"]} for t in failed],
         "warned": [], "loaded": [], "skipped": []}
    return SimpleNamespace(to_dict=lambda: d)


def _run(monkeypatch, failing=None, finalize_errors=()):
    calls = {"stages": [], "finalize": 0}

    async def plan(db, project, target):
        maps = {t: SimpleNamespace(source_table=t) for t in ("a", "b", "c")}
        return maps, {}, {"a": 1, "b": 2, "c": 3}, ["a", "b", "c"], []

    async def migrate(db, project, source, tx, **kw):
        assert tx == "tx"  # every stage on the same transaction
        calls["stages"].append((kw["stage"], kw["rehearsal"]))
        return _result(["t"] if kw["stage"] == failing else ())

    async def finalize(project, source, tx, **kw):
        assert tx == "tx"
        calls["finalize"] += 1
        return {"rows_translated": 2, "rows_removed": 0, "errors": list(finalize_errors)}

    monkeypatch.setattr(fr, "stage_plan", plan)
    monkeypatch.setattr(fr, "run_migration", migrate)
    monkeypatch.setattr(fr, "run_finalize", finalize)
    target = FakeTarget()
    report = asyncio.run(fr.run_full(None, SimpleNamespace(), None, target))
    return report, target, calls


def test_clean_run_is_committed_once(monkeypatch):
    report, target, calls = _run(monkeypatch)
    assert report["kept"] and target.outcome == "committed"
    assert calls == {"stages": [(1, False), (2, False), (3, False)], "finalize": 1}


def test_failed_table_rolls_everything_back(monkeypatch):
    report, target, calls = _run(monkeypatch, failing=2)
    assert not report["kept"] and target.outcome == "rolled back"
    # every stage still runs (one pass, all problems); after the failure as a rehearsal
    assert calls["stages"] == [(1, False), (2, False), (3, True)]
    assert calls["finalize"] == 0  # skipped: nothing will be kept
    assert report["failed"] == [{"table": "t", "errors": ["boom"], "stage": 2}]


def test_finalize_error_rolls_back(monkeypatch):
    report, target, _ = _run(monkeypatch, finalize_errors=["mail_message: oops"])
    assert not report["kept"] and target.outcome == "rolled back"
    assert report["failed"][0]["stage"] == "finalize"


def test_log_lines_name_the_stage():
    lines = fr.failed_for_log({"failed": [{"table": "sale_order", "stage": 3, "errors": ["x"]}]})
    assert lines == [{"table": "sale_order (stage 3)", "error": "x"}]
