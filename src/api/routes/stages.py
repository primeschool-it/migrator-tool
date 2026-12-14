"""Table types and migration stages: classify, change one table, see the plan.

See src/services/table_types.py for what the types and stages mean.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_db
from src.models.mapping import TableMapping
from src.models.project import Project
from src.services.database import DatabaseService

router = APIRouter()


def _url(user, password, host, port, name):
    return f"postgresql://{user}:{password}@{host}:{port}/{name}"


def _source(p: Project) -> DatabaseService:
    return DatabaseService(_url(p.source_user, p.source_password, p.source_host,
                                p.source_port, p.source_db))


def _target(p: Project) -> DatabaseService:
    return DatabaseService(_url(p.target_user, p.target_password, p.target_host,
                                p.target_port, p.target_db))


def _template(p: Project) -> DatabaseService:
    """The template: what a fresh target holds. Falls back to the target."""
    if not p.template_db:
        return _target(p)
    return DatabaseService(_url(
        p.template_user or p.target_user, p.template_password or p.target_password,
        p.template_host or p.target_host, p.template_port or p.target_port, p.template_db,
    ))


async def _project(db: AsyncSession, project_id: int) -> Project:
    project = (await db.execute(select(Project).where(Project.id == project_id))).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.post("/projects/{project_id}/classify")
async def classify(project_id: int, overwrite: bool = False, db: AsyncSession = Depends(get_db)):
    """Give every table a type (and so a stage). Replaces "Skip system tables".

    Fills tables not typed yet; `overwrite=true` re-decides all, including the
    operator's own choices. Keeps `skip` in step with the type, so every older code
    path that reads `skip` agrees.
    """
    from src.services.table_types import NEVER_MIGRATED, classify_tables

    project = await _project(db, project_id)
    mappings = (await db.execute(
        select(TableMapping).where(TableMapping.project_id == project_id)
    )).scalars().all()
    if not mappings:
        return {"error": "No tables yet - run Map tables first"}

    source, template = _source(project), _template(project)
    try:
        await source.connect()
        await template.connect()
        decided = await classify_tables(
            {m.target_table: m.source_table for m in mappings}, source, template
        )
    except Exception as e:  # noqa: BLE001 - say why; do not half-classify
        return {"error": f"Cannot read the source/template catalogs: {e}"}
    finally:
        await source.disconnect()
        await template.disconnect()

    counts, changed = {}, 0
    for m in mappings:
        if m.table_type and not overwrite:
            counts[m.table_type] = counts.get(m.table_type, 0) + 1
            continue
        kind, reason = decided.get(m.target_table, ("data", ""))
        # A table the operator had skipped stays out unless the rules say "system".
        if m.skip and not m.table_type and kind not in NEVER_MIGRATED and not overwrite:
            kind, reason = "excluded", "skipped before types existed"
        m.table_type, m.type_reason = kind, reason
        m.skip = kind in NEVER_MIGRATED
        counts[kind] = counts.get(kind, 0) + 1
        changed += 1
    await db.commit()
    # Map tables is the last call of the "Map tables" button: logged, so the progress
    # banner counts it done for this target only (Recreate target clears the log).
    from src.services.workflow_service import WorkflowService
    await WorkflowService(db).record_run(
        project_id, "map", None, False, True,
        f"{len(mappings)} tables, {changed} newly typed")
    return {"classified": changed, "counts": counts, "total": len(mappings)}


class TableSettings(BaseModel):
    table_type: Optional[str] = None
    on_match: Optional[str] = None
    matched_lines: Optional[str] = None


@router.patch("/projects/{project_id}/tables/{table}")
async def update_table(project_id: int, table: str, body: TableSettings,
                       db: AsyncSession = Depends(get_db)):
    """Change one table's type and/or on-match policy ("" on_match = type default)."""
    from src.services.migration_service import ON_MATCH
    from src.services.table_types import NEVER_MIGRATED, TYPES

    m = (await db.execute(select(TableMapping).where(
        TableMapping.project_id == project_id, TableMapping.target_table == table
    ))).scalar_one_or_none()
    if not m:
        raise HTTPException(status_code=404, detail="Table not found")
    if body.table_type is not None:
        if body.table_type not in TYPES:
            raise HTTPException(status_code=422, detail=f"type must be one of {TYPES}")
        m.table_type = body.table_type
        m.type_reason = "set by the operator"
        m.skip = body.table_type in NEVER_MIGRATED
    if body.on_match is not None:
        if body.on_match and body.on_match not in ON_MATCH:
            raise HTTPException(status_code=422, detail=f"on_match must be one of {ON_MATCH}")
        m.on_match = body.on_match or None
    if body.matched_lines is not None:
        from src.services.table_types import MATCHED_LINES
        if body.matched_lines and body.matched_lines not in MATCHED_LINES:
            raise HTTPException(status_code=422,
                                detail=f"matched_lines must be one of {MATCHED_LINES}")
        m.matched_lines = body.matched_lines or None
    await db.commit()
    return {"table": table, "table_type": m.table_type, "on_match": m.on_match,
            "matched_lines": m.matched_lines, "skip": m.skip}


@router.get("/projects/{project_id}")
async def plan(project_id: int, db: AsyncSession = Depends(get_db)):
    """The stages: which tables, in which order, and which already hold migrated rows."""
    from src.services.migration_runner import stage_plan
    from src.services.table_migrator import on_match_for
    from src.services.table_types import NEVER_MIGRATED, STAGES, TYPE_LABELS

    from src.models.workflow import MigrationWorkflow
    from src.services.progress import mapping_drift, progress_state

    project = await _project(db, project_id)
    all_maps = (await db.execute(
        select(TableMapping).where(TableMapping.project_id == project_id)
    )).scalars().all()
    wf = (await db.execute(
        select(MigrationWorkflow).where(MigrationWorkflow.project_id == project_id)
    )).scalar_one_or_none()
    run_log = list((wf.run_log if wf else None) or [])
    created = bool(wf and wf.db_created_at)
    mapped = sum(1 for m in all_maps if m.source_table)
    unclassified = sum(1 for m in all_maps if not m.table_type)
    target = _target(project)
    try:
        await target.connect()
        mappings, types, stages, order, _fks = await stage_plan(db, project, target)
        loaded = {}
        for t in order:
            try:
                loaded[t] = bool(await target.fetchval(
                    f'SELECT EXISTS (SELECT 1 FROM "{t}" WHERE x_legacy_id IS NOT NULL)'
                ))
            except Exception:  # noqa: BLE001 - no x_legacy_id (link table, or unprepared)
                loaded[t] = None
        drift = None
        try:  # tables Map tables has not seen (module installed since)
            source = _source(project)
            await source.connect()
            try:
                drift = mapping_drift(await source.get_tables(), await target.get_tables(),
                                      all_maps)
            finally:
                await source.disconnect()
        except Exception:  # noqa: BLE001 - source unreachable: no drift check, not an error
            drift = None
        try:
            waiting = await target.fetchval("SELECT count(*) FROM migrator.pending_fk")
        except Exception:  # noqa: BLE001 - nothing waiting yet
            waiting = 0
    except Exception as e:  # noqa: BLE001
        return {"error": f"Cannot read the target: {e}",
                "progress": progress_state(target_created=created, tables_mapped=mapped,
                                           unclassified=unclassified, stages=[], run_log=[])}
    finally:
        await target.disconnect()

    out = []
    for n, (name, desc) in STAGES.items():
        tables = [
            {"table": t, "type": types[t], "source_table": mappings[t].source_table,
             "on_match": on_match_for(mappings[t]), "loaded": loaded.get(t)}
            for t in order if stages[t] == n
        ]
        out.append({
            "stage": n, "name": name, "description": desc, "tables": tables,
            "loaded": sum(1 for t in tables if t["loaded"]),
        })
    not_migrated = {}
    for m in all_maps:
        from src.services.table_types import effective_type
        kind = effective_type(m.target_table, m.table_type, m.skip)
        if kind in NEVER_MIGRATED or not m.source_table:
            key = kind if m.source_table else "no source"
            not_migrated[key] = not_migrated.get(key, 0) + 1
    progress = progress_state(
        target_created=created, tables_mapped=mapped, unclassified=unclassified,
        stages=[{"stage": s["stage"], "tables": len(s["tables"]), "loaded": s["loaded"]}
                for s in out],
        run_log=run_log, drift=drift,
    )
    by_key = {s["key"]: s for s in progress["steps"]}
    for s in out:
        step = by_key.get(f"stage{s['stage']}", {})
        s["last_run"], s["last_dry_run"] = step.get("last_run"), step.get("last_dry_run")
    return {
        "progress": progress,
        "stages": out,
        "not_migrated": not_migrated,
        "unclassified": unclassified,
        "links_waiting": waiting,
        "labels": TYPE_LABELS,
    }


@router.get("/projects/{project_id}/cycle-log")
async def cycle_log(project_id: int, download: bool = False, db: AsyncSession = Depends(get_db)):
    """The log of this cycle (since the last Recreate target): one line per step, the
    details only for steps that had problems. `download=true`: as a text file."""
    from fastapi.responses import PlainTextResponse

    from src.models.workflow import MigrationWorkflow
    from src.services.cycle_report import as_text

    project = await _project(db, project_id)
    wf = (await db.execute(
        select(MigrationWorkflow).where(MigrationWorkflow.project_id == project_id)
    )).scalar_one_or_none()
    entries = list((wf.run_log if wf else None) or [])
    started = wf.db_created_at.isoformat(timespec="seconds") if wf and wf.db_created_at else None
    if download:
        return PlainTextResponse(
            as_text(project.name, started, entries),
            headers={"Content-Disposition":
                     f'attachment; filename="cycle-log-project-{project_id}.txt"'},
        )
    return {"started": started, "entries": entries,
            "with_problems": sum(1 for e in entries if e.get("problems") or not e.get("ok"))}
