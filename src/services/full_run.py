"""Full run: every stage, then Finalize, in ONE transaction - kept whole or not at all.

The single buttons stay as they are (each stage its own transaction, a failed table
undone on its own and the stage committed without it). The full run is stricter:

  - stages 1, 2, 3 and Finalize share one transaction on the target;
  - each table still has its own savepoint, so a failing table does not stop the
    run: every problem of every stage is reported in one pass;
  - once a table has failed, the remaining stages run as a rehearsal (the earlier-
    stage gate only warns) and Finalize is skipped - nothing of it will be kept;
  - any failed table (or Finalize error) -> the whole transaction is rolled back and
    the target is still the clean copy of the template; otherwise it is committed once.

Recreate target and Map tables come before it (the page chains them: creating a
database cannot be inside a transaction, and does not need to be - the target is a
throwaway copy). Postgres id counters are not rolled back: after a rolled-back run,
rows that get a *new* id start higher; rows keeping their source id are unaffected.
"""

from typing import Any, Dict, List, Optional

from src.services.database import RollbackRequested
from src.services.finalize import run_finalize
from src.services.migration_runner import run_migration, stage_plan


def stage_summary(n: int, d: Dict[str, Any]) -> str:
    s = (f"Stage {n}: {d['tables_loaded']} tables loaded, {d['rows_inserted']} rows inserted, "
         f"{d['rows_updated']} updated, {d['fks_rewritten']} links filled after loading")
    if d["tables_failed"]:
        s += f" - {d['tables_failed']} table(s) FAILED"
    return s


async def run_full(db, project, source_db, target_db, progress=None) -> Dict[str, Any]:
    """{"kept", "stages": [{stage, summary, result}], "finalize", "failed", "warned"}.

    Raises only for what stops the run itself (no connection, no x_legacy_id...); the
    transaction is rolled back then too.
    """
    mappings, _types, stages, order, _fks = await stage_plan(db, project, target_db)
    numbers = sorted({stages[t] for t in order if t in stages})
    sources = {t: m.source_table for t, m in mappings.items() if m.source_table}
    report: Dict[str, Any] = {"kept": False, "stages": [], "finalize": None,
                              "failed": [], "warned": [], "skipped": []}

    def note(msg: str, status: str = "complete"):
        if progress:
            progress.add_step(msg, status)

    try:
        async with target_db.atomic() as tx:
            failed = False
            for n in numbers:
                note(f"Full run - stage {n}" + (
                    " (rehearsal: a table already failed, nothing will be kept)" if failed else ""))
                out = (await run_migration(
                    db, project, source_db, tx, dry_run=False, progress=progress,
                    workflow_service=None, stage=n, rehearsal=failed,
                )).to_dict()
                report["stages"].append({"stage": n, "summary": stage_summary(n, out),
                                         "result": _slim(out)})
                report["failed"] += [{**f, "stage": n} for f in out.get("failed") or []]
                report["warned"] += [{**w, "stage": n} for w in out.get("warned") or []]
                report["skipped"] += [{"table": k.get("table"), "skipped_reason": k.get("skipped_reason"),
                                       "stage": n} for k in out.get("skipped") or []]
                failed = failed or bool(out["tables_failed"])
            if failed:
                note("Finalize skipped - a table failed, nothing will be kept", "error")
            else:
                note("Full run - Finalize")
                fin = await run_finalize(project, source_db, tx, dry_run=False,
                                         progress=progress, source_tables=sources)
                report["finalize"] = fin
                if fin.get("errors"):
                    failed = True
                    report["failed"] += [{"table": e.split(":", 1)[0], "stage": "finalize",
                                          "errors": [e]} for e in fin["errors"]]
            if failed:
                raise RollbackRequested()
        report["kept"] = True
    except RollbackRequested:
        report["kept"] = False
    return report


def _slim(d: Dict[str, Any]) -> Dict[str, Any]:
    """A stage's numbers without the per-table lists (those are in failed / warned)."""
    return {k: v for k, v in d.items() if k not in ("loaded", "skipped", "failed", "warned")}


def failed_for_log(report: Dict[str, Any]) -> List[Dict[str, Optional[str]]]:
    return [{"table": f"{f.get('table')} (stage {f.get('stage')})",
             "error": ((f.get("errors") or [""])[0] or "")[:500]}
            for f in report.get("failed") or []]
