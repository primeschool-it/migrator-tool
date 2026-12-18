"""What went wrong in a step, kept in the run log - nothing when it went well.

The run log (MigrationWorkflow.run_log) is the log of ONE cycle: Recreate target clears
it. Every step adds one line (its summary). A step that had something to look at also
keeps `problems`, so it can be read after a reload or a server restart:

  failed      tables that failed: the error, what it means, what to do
  warnings    tables that loaded with a real adjustment (a column not written, a link
              left empty...) - routine notes (ROUTINE_NOTES) are left out: they are how
              a good run looks
  unexpected  run-level things: links pointing at records not in the target,
              constraints still not valid, links still waiting, rows Finalize removed

A step that went well has no `problems` key at all.
"""

from typing import Any, Dict, List, Optional

from src.services.table_migrator import NO_COLUMNS

# Notes every good run produces - shown light grey on the page, never "a problem".
# The page reads this list (project_detail.html), so there is one source.
ROUTINE_NOTES = [
    "links translated to the target's ids",
    "matched existing rows on",
    "recognised by their xmlid",
    "filled once their table is loaded",
    "source ids kept on",
    "factor / parent_path computed",
    "link table: ids translated to the target's",
    "the target's values were kept (only linked)",
    "(a related field in the target)",
    "the template's lines kept",
    "saved match(es) pointed at target rows that no longer exist",
    "company link(s) added to",
]

MAX_TABLES = 100   # per list, per step - enough to see the shape of a problem
MAX_TEXT = 500


def is_routine(msg: str) -> bool:
    return any(p in (msg or "") for p in ROUTINE_NOTES)


def _cut(s: Any) -> str:
    s = "" if s is None else str(s)
    return s if len(s) <= MAX_TEXT else s[:MAX_TEXT] + "..."


def _failed(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for f in items[:MAX_TABLES]:
        d = (f.get("error_details") or [{}])[0] or {}
        out.append({
            "table": f.get("table"),
            **({"stage": f["stage"]} if f.get("stage") is not None else {}),
            "error": _cut((f.get("errors") or [""])[0]),
            "title": _cut(d.get("title")),
            "fix": _cut(d.get("fix")),
        })
    return out


def _warnings(warned: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for w in warned:
        real = [_cut(m) for m in w.get("warnings") or [] if not is_routine(m)]
        if real:
            out.append({"table": w.get("table"), "messages": real[:20]})
    return out[:MAX_TABLES]


def stage_problems(d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """From a stage run's RunResult.to_dict() (or a full run's merged lists)."""
    unexpected = []
    if d.get("unmapped_fk_rows"):
        unexpected.append(f"{d['unmapped_fk_rows']} link(s) point at a record that is not in "
                          "the target - left empty")
    for c in (d.get("constraints_still_invalid") or [])[:20]:
        unexpected.append(_cut(f"constraint still not satisfied: {c}"))
    for sk in d.get("skipped") or []:
        if sk.get("skipped_reason") == NO_COLUMNS:
            where = f" (stage {sk['stage']})" if sk.get("stage") is not None else ""
            unexpected.append(f"{sk.get('table')}{where}: {NO_COLUMNS}")
    for r in d.get("remapped") or []:
        for e in r.get("errors") or []:
            unexpected.append(_cut(f"filling links of {r.get('fk')}: {e}"))
    return _pack(_failed(d.get("failed") or []), _warnings(d.get("warned") or []), unexpected)


def finalize_problems(out: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    failed = [{"table": e.split(":", 1)[0], "error": _cut(e)} for e in out.get("errors") or []]
    unexpected = []
    for t in out.get("tables") or []:
        for model, n in (t.get("removed_model_gone") or {}).items():
            unexpected.append(f"{t['table']}: {n} row(s) removed - model {model} does not "
                              "exist in the target")
        for model, n in (t.get("removed_record_missing") or {}).items():
            unexpected.append(f"{t['table']}: {n} row(s) removed - their {model} record is "
                              "not in the target")
    return _pack(failed, [], unexpected[:MAX_TABLES])


def full_run_problems(report: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    merged: Dict[str, Any] = {"failed": report.get("failed") or [],
                              "warned": report.get("warned") or [],
                              "skipped": report.get("skipped") or []}
    unexpected: List[str] = []
    for s in report.get("stages") or []:
        p = stage_problems(s.get("result") or {})
        unexpected += [f"stage {s['stage']}: {u}" for u in (p or {}).get("unexpected", [])]
    base = stage_problems(merged) or {}
    fin = finalize_problems(report["finalize"]) if report.get("finalize") else None
    return _pack(base.get("failed", []), base.get("warnings", []),
                 unexpected + (fin or {}).get("unexpected", []))


def filestore_problems(out: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Files the target uses that the source folder does not have, and copy errors."""
    unexpected = []
    if out.get("not_in_source"):
        sample = ", ".join((out.get("not_in_source_sample") or [])[:5])
        unexpected.append(f"{out['not_in_source']} file(s) the target uses are not in the source "
                          f"folder - those attachments will not open (e.g. {sample})")
    failed = [{"table": "filestore", "error": _cut(e)} for e in out.get("errors") or []]
    return _pack(failed, [], unexpected)


def _pack(failed, warnings, unexpected) -> Optional[Dict[str, Any]]:
    p = {k: v for k, v in (("failed", failed), ("warnings", warnings),
                           ("unexpected", unexpected)) if v}
    return p or None


def _label(e: Dict[str, Any]) -> str:
    kind = e.get("kind")
    name = {"stage": f"Stage {e.get('stage')}", "finalize": "Finalize", "map": "Map tables",
            "full": "Full run", "filestore": "Filestore",
            "crons": "Crons", "upgrade": "Upgrade source"}.get(kind, str(kind))
    return name + (" (dry run - nothing kept)" if e.get("dry_run") else "")


def as_text(project_name: str, started: Optional[str], entries: List[Dict[str, Any]]) -> str:
    """The cycle log as plain text, for a download: problems in full, good steps one line."""
    lines = [f"Cycle log - {project_name}", f"Target created: {started or '-'}", ""]
    for e in entries:
        mark = "OK  " if e.get("ok") and not e.get("problems") else ("WARN" if e.get("ok") else "FAIL")
        label, summary = _label(e), e.get("summary", "") or ""
        if summary.startswith(label.split(" (")[0] + ":"):  # "Stage 1: Stage 1: ..."
            summary = summary.split(":", 1)[1].strip()
        lines.append(f"[{e.get('at', '')}] {mark} {label}: {summary}")
        p = e.get("problems") or {}
        for f in p.get("failed", []):
            where = f" (stage {f['stage']})" if f.get("stage") is not None else ""
            lines.append(f"      FAILED {f.get('table')}{where}: {f.get('title') or f.get('error')}")
            if f.get("fix"):
                lines.append(f"             what to do: {f['fix']}")
            if f.get("title") and f.get("error"):
                lines.append(f"             error: {f['error']}")
        for w in p.get("warnings", []):
            for m in w.get("messages", []):
                lines.append(f"      warning {w.get('table')}: {m}")
        for u in p.get("unexpected", []):
            lines.append(f"      check: {u}")
        if not e.get("ok") and not p and e.get("failed"):
            for f in e["failed"]:
                lines.append(f"      FAILED {f.get('table')}: {f.get('error')}")
    if not entries:
        lines.append("Nothing run since the target was created.")
    return "\n".join(lines) + "\n"
