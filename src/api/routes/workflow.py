"""Migration workflow API routes."""

from typing import Optional, List
from src.services.cycle_report import filestore_problems
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from src.db.session import get_db
from src.models.project import Project
from src.models.mapping import TableMapping
from src.services.workflow_service import WorkflowService
from src.services.database import DatabaseService
from src.core.operations import start_operation

router = APIRouter(tags=["workflow"])


@router.get("/projects/{project_id}/status")
async def get_workflow_status(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Get current workflow status for a project."""
    service = WorkflowService(db)
    status = await service.get_workflow_status(project_id)
    return status


@router.post("/projects/{project_id}/create-database")
async def create_database_step(
    project_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db)
):
    """
    Step 1: Create the target database from its template. Drops it if it exists.

    The target and template names come from the PROJECT's configuration - they are
    not accepted from the caller. This operation DROPs the target, so the name it
    drops must be the configured one and nothing else; taking it as a parameter
    means a stale page or a bad link can destroy the wrong database.

    Returns an operation_id; poll GET /api/operations/{operation_id}.
    """
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return {"success": False, "error": "Project not found"}

    target_db_name = (project.target_db or "").strip()
    template_db = (project.template_db or "").strip() or None

    if not target_db_name:
        return {
            "success": False,
            "error": "No target database configured for this project.",
            "message": "Set the target database in project settings.",
        }

    pg_host = project.target_host
    pg_port = project.target_port
    pg_user = project.pg_superuser or project.target_user
    pg_password = project.pg_superpass or project.target_password

    async def work(progress, bg_db):
        service = WorkflowService(bg_db)
        outcome = await service.create_database_from_template(
            project_id=project_id,
            target_db_name=target_db_name,
            template_db_name=template_db,
            pg_host=pg_host,
            pg_port=pg_port,
            pg_user=pg_user,
            pg_password=pg_password,
            target_user=(project.target_user or "").strip() or None,
            progress=progress,
        )
        if not outcome.get("success"):
            # The service records the error on the tracker; don't mask it.
            if progress.status != "error":
                progress.set_error(outcome.get("error", "Failed"))
            return
        progress.set_result(outcome)

    return start_operation(
        background_tasks,
        f"create-db-{project_id}",
        work,
        start_message=f"Creating database '{target_db_name}'...",
    )


@router.post("/projects/{project_id}/prepare")
async def prepare_database_step(
    project_id: int,
    background_tasks: BackgroundTasks,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """
    Step 2: Prepare the target - add x_legacy_id tracking and compute FK-safe order.

    Runs in the background like create-database: this ALTERs every table in the
    database, which is hundreds of statements and not something to block on.
    Returns an operation_id; poll GET /api/operations/{operation_id}.
    """
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return {"success": False, "error": "Project not found"}

    result_mappings = await db.execute(
        select(TableMapping)
        .where(
            TableMapping.project_id == project_id,
            TableMapping.skip == False,
            TableMapping.source_table != None,
            TableMapping.source_table != '',
        )
    )
    mappings = result_mappings.scalars().all()
    if not mappings:
        return {
            "success": False,
            "error": "No tables mapped to a source table",
            "message": "Go to table mappings and pick a source table for the tables you want to migrate",
        }

    configs = [
        {
            "table": m.target_table,
            "source_table": m.source_table,
            "matching_columns": m.matching_columns,
        }
        for m in mappings
    ]

    target_conn = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )

    async def work(progress, bg_db):
        # Prepare only touches the target: it adds x_legacy_id and reads the
        # target's FK catalog. The source is never opened here.
        msg = f"Connecting to target '{project.target_db}'"
        progress.add_step(msg, "running")
        progress.set_status("running", msg)
        target_db = DatabaseService(target_conn)
        try:
            await target_db.connect()
        except Exception as e:
            progress.set_error(
                f"Cannot connect to target database '{project.target_db}': {e}"
            )
            return
        progress.update_step(msg, "complete")

        try:
            service = WorkflowService(bg_db)
            outcome = await service.prepare_database(
                project_id=project_id,
                target_db=target_db,
                tables_config=configs,
                dry_run=dry_run,
                progress=progress,
            )
            if not outcome.get("success"):
                if progress.status != "error":
                    progress.set_error(outcome.get("error", "Failed"))
                return
            progress.set_result(outcome)
        finally:
            await target_db.disconnect()

    return start_operation(
        background_tasks,
        f"prepare-{project_id}",
        work,
        start_message="Preparing database..." if not dry_run else "Analyzing...",
    )


async def _record(service, project_id, kind, stage, dry_run, ok, summary, failed=None,
                  problems=None):
    """Keep the run in the project's run log; never let bookkeeping fail a run."""
    try:
        await service.record_run(project_id, kind, stage, dry_run, ok, summary, failed,
                                 problems)
    except Exception:  # noqa: BLE001
        try:
            await service.db.rollback()
        except Exception:  # noqa: BLE001
            pass


@router.post("/projects/{project_id}/start-migration")
async def start_migration_step(
    project_id: int,
    background_tasks: BackgroundTasks,
    dry_run: bool = False,
    stage: Optional[int] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Step 3: Run the migration - one stage (1 foundation, 2 configuration, 3 business
    data), or all of them when `stage` is not given. See table_types / migration_runner.

    Previously this only set the workflow status to MIGRATING and returned
    "Migration started", which migrated nothing and showed nothing.

    Returns an operation_id; poll GET /api/operations/{operation_id}.
    """
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return {"success": False, "error": "Project not found"}

    source_conn = (
        f"postgresql://{project.source_user}:{project.source_password}"
        f"@{project.source_host}:{project.source_port}/{project.source_db}"
    )
    target_conn = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    source_name, target_name = project.source_db, project.target_db

    async def work(progress, bg_db):
        from src.services.migration_runner import run_migration

        source_db = DatabaseService(source_conn)
        target_db = DatabaseService(target_conn)

        msg = f"Connecting to source '{source_name}'"
        progress.add_step(msg, "running")
        progress.set_status("running", msg)
        try:
            await source_db.connect()
        except Exception as e:
            progress.set_error(f"Cannot connect to source database '{source_name}': {e}")
            return
        progress.update_step(msg, "complete")

        msg = f"Connecting to target '{target_name}'"
        progress.add_step(msg, "running")
        progress.set_status("running", msg)
        try:
            await target_db.connect()
        except Exception as e:
            await source_db.disconnect()
            progress.set_error(f"Cannot connect to target database '{target_name}': {e}")
            return
        progress.update_step(msg, "complete")

        service = WorkflowService(bg_db)
        try:
            if not dry_run:
                await service.start_migration(project_id)

            proj = await service._get_project(project_id)
            if dry_run:
                # The real run, rolled back: the database itself says what it would
                # refuse. See run_migration(rehearsal=True).
                from src.services.database import RollbackRequested

                out = None
                try:
                    async with target_db.atomic() as tx:
                        out = await run_migration(
                            bg_db, proj, source_db, tx,
                            dry_run=False, progress=progress, workflow_service=None,
                            stage=stage, rehearsal=True,
                        )
                        raise RollbackRequested()
                except RollbackRequested:
                    pass
            else:
                # The whole run - loading every table and repairing the ids - is one
                # transaction, committed only when it has finished. A crash, a killed
                # process or a restart midway leaves the target exactly as it was,
                # instead of half-loaded with source ids that mean something else.
                # Other connections (the UI's row counts) see the result at the end.
                async with target_db.atomic() as tx:
                    out = await run_migration(
                        bg_db, proj, source_db, tx,
                        dry_run=False, progress=progress, workflow_service=service,
                        stage=stage,
                    )

            payload = out.to_dict()
            payload["dry_run"] = dry_run
            progress.set_result(payload)

            if not dry_run:
                await service.complete_migration(project_id)

            summary = (
                (f"Stage {stage}: " if stage else "")
                + f"{payload['tables_loaded']} tables loaded, "
                f"{payload['rows_inserted']} rows inserted, "
                f"{payload['rows_updated']} updated, "
                f"{payload['fks_rewritten']} links filled after loading"
            )
            if payload["tables_failed"]:
                summary += f" - {payload['tables_failed']} table(s) FAILED"
            if payload["unmapped_fk_rows"]:
                summary += (
                    f" - {payload['unmapped_fk_rows']} row(s) reference a parent "
                    f"that was never migrated"
                )
            progress.percent = 100
            progress.set_status("complete", summary)
            from src.services.cycle_report import stage_problems
            await _record(service, project_id, "stage", stage, dry_run,
                          not payload["tables_failed"], summary,
                          [{"table": t.get("table"), "error": (t.get("errors") or [""])[0][:500]}
                           for t in payload.get("failed") or []],
                          stage_problems(payload))
        except Exception as e:
            progress.set_error(str(e))
            await _record(service, project_id, "stage", stage, dry_run, False, str(e))
        finally:
            await source_db.disconnect()
            await target_db.disconnect()

    return start_operation(
        background_tasks,
        f"migrate-{project_id}",
        work,
        start_message="Dry run..." if dry_run else "Migrating...",
    )


@router.post("/projects/{project_id}/finalize")
async def finalize_step(
    project_id: int,
    background_tasks: BackgroundTasks,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """Step 4: fix "model + number" links (res_model/res_id) once every stage ran.

    See src/services/finalize.py. One transaction; a dry run counts what it would do.
    """
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return {"success": False, "error": "Project not found"}

    source_conn = (
        f"postgresql://{project.source_user}:{project.source_password}"
        f"@{project.source_host}:{project.source_port}/{project.source_db}"
    )
    target_conn = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )

    async def work(progress, bg_db):
        from src.services.finalize import run_finalize
        from src.services.migration_runner import stage_plan

        source_db = DatabaseService(source_conn)
        target_db = DatabaseService(target_conn)
        try:
            await source_db.connect()
            await target_db.connect()
        except Exception as e:
            progress.set_error(f"Cannot connect: {e}")
            return
        try:
            proj = await WorkflowService(bg_db)._get_project(project_id)
            mappings, _types, stages, _order, _fks = await stage_plan(bg_db, proj, target_db)
            # A record a stage has not brought yet is "not in the target": its
            # attachments and messages would be removed. Every stage first.
            not_run = []
            for n in sorted(set(stages.values())):
                tables = [t for t, s in stages.items() if s == n]
                loaded = False
                for t in tables:
                    try:
                        if await target_db.fetchval(
                            f'SELECT EXISTS (SELECT 1 FROM "{t}" WHERE x_legacy_id IS NOT NULL)'
                        ):
                            loaded = True
                            break
                    except Exception:  # noqa: BLE001 - table missing: not loaded
                        continue
                if not loaded:
                    not_run.append(str(n))
            if not_run and not dry_run:
                raise Exception(
                    f"Run stage(s) {', '.join(not_run)} first - Finalize removes links to "
                    "records that are not in the target, and those stages bring records."
                )
            sources = {t: m.source_table for t, m in mappings.items() if m.source_table}
            if dry_run:
                out = await run_finalize(proj, source_db, target_db, dry_run=True,
                                         progress=progress, source_tables=sources)
            else:
                async with target_db.atomic() as tx:
                    out = await run_finalize(proj, source_db, tx, dry_run=False,
                                             progress=progress, source_tables=sources)
            if not_run:
                out["warning"] = f"stage(s) {', '.join(not_run)} not run yet"
            progress.set_result(out)
            progress.percent = 100
            summary = (
                ("Dry run: " if dry_run else "")
                + f"{out['rows_translated']} link(s) translated, {out['rows_removed']} row(s) "
                + ("would be " if dry_run else "") + "removed"
                + (f" - {len(out['errors'])} table(s) FAILED" if out["errors"] else "")
            )
            progress.set_status("complete", summary)
            from src.services.cycle_report import finalize_problems
            await _record(WorkflowService(bg_db), project_id, "finalize", None, dry_run,
                          not out["errors"], summary, None, finalize_problems(out))
        except Exception as e:
            progress.set_error(str(e))
            await _record(WorkflowService(bg_db), project_id, "finalize", None, dry_run,
                          False, str(e))
        finally:
            await source_db.disconnect()
            await target_db.disconnect()

    return start_operation(
        background_tasks, f"finalize-{project_id}", work,
        start_message="Dry run..." if dry_run else "Finalizing...",
    )


@router.get("/projects/{project_id}/filestore/running")
async def filestore_running(project_id: int):
    """The copy in progress for this project, if any - the page follows it after a reload."""
    from src.core.progress import running
    t = running(f"filestore-{project_id}")
    return {"operation_id": t.operation_id if t else None}


@router.post("/projects/{project_id}/filestore")
async def filestore_step(
    project_id: int,
    background_tasks: BackgroundTasks,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """Copy the attachments' files the target uses, source folder -> target folder (rsync).

    `dry_run`: count only (what is there, what would be copied, what the source lacks).
    See src/services/filestore.py. Files only - the databases are not touched.
    """
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return {"success": False, "error": "Project not found"}
    target_conn = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )

    from src.core.progress import running
    if running(f"filestore-{project_id}"):
        return {"success": False, "error": "A copy is already running for this project - "
                                           "wait for it or press Stop"}

    async def work(progress, bg_db):
        from src.services.filestore import FilestoreError, sync_filestore

        progress.cancellable = True
        target_db = DatabaseService(target_conn)
        try:
            await target_db.connect()
        except Exception as e:
            progress.set_error(f"Cannot connect: {e}")
            return
        try:
            proj = await WorkflowService(bg_db)._get_project(project_id)
            rep = await sync_filestore(proj, target_db, dry_run=dry_run, progress=progress)
            out = rep.to_dict()
            progress.set_result(out)
            progress.percent = 100
            progress.set_status("complete", ("Check: " if dry_run else "") + rep.summary())
            await _record(WorkflowService(bg_db), project_id, "filestore", None, dry_run,
                          not rep.errors and not rep.stopped, rep.summary(), None,
                          filestore_problems(out))
        except FilestoreError as e:
            progress.set_error(str(e))
            await _record(WorkflowService(bg_db), project_id, "filestore", None, dry_run,
                          False, f"Filestore: {e}")
        except Exception as e:  # noqa: BLE001 - reported, never raised into the page
            progress.set_error(f"{type(e).__name__}: {e}")
            await _record(WorkflowService(bg_db), project_id, "filestore", None, dry_run,
                          False, f"Filestore: {e}")
        finally:
            await target_db.disconnect()

    return start_operation(
        background_tasks, f"filestore-{project_id}", work,
        start_message="Checking the filestore..." if dry_run else "Copying files...",
    )


@router.post("/projects/{project_id}/upgrade-source")
async def upgrade_source_step(project_id: int, background_tasks: BackgroundTasks,
                              db: AsyncSession = Depends(get_db)):
    """Staging copy of the source, brought up to the target version step by step
    (services/version_steps.py). The client's source is only read."""
    result = await db.execute(select(Project).where(Project.id == project_id))
    if not result.scalar_one_or_none():
        return {"success": False, "error": "Project not found"}

    async def work(progress, bg_db):
        from src.services.version_steps import upgrade_source
        service = WorkflowService(bg_db)
        try:
            proj = await service._get_project(project_id)
            out = await upgrade_source(proj, say=lambda m: progress.set_status("running", m))
            await bg_db.commit()
            failed = [s for s in out["steps"] if s.get("error")]
            problems = None
            if failed or out.get("gaps"):
                problems = {k: v for k, v in (
                    ("failed", [{"table": s["step"], "error": s["error"]} for s in failed]),
                    ("unexpected", [f"{g}: no knowledge yet - tables changed in this step "
                                    "arrive in their old shape" for g in out.get("gaps", [])]),
                ) if v}
            await _record(service, project_id, "upgrade", None, False,
                          not failed and out["switched"], out["summary"], None, problems)
            progress.set_result(out)
            progress.percent = 100
            if failed:
                progress.set_error(out["summary"])
            else:
                progress.set_status("complete", out["summary"])
        except Exception as e:  # noqa: BLE001
            progress.set_error(f"{type(e).__name__}: {e}")
            await _record(service, project_id, "upgrade", None, False, False,
                          f"Upgrade source: {e}")

    return start_operation(background_tasks, f"upgrade-{project_id}", work,
                           start_message="Upgrading a copy of the source...")


async def _target_db(db, project_id):
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return None
    return DatabaseService(
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}")


@router.get("/projects/{project_id}/crons")
async def crons_state(project_id: int, db: AsyncSession = Depends(get_db)):
    """How many crons are held off, and how many Activate crons would turn on."""
    from src.services.crons import cron_status
    target_db = await _target_db(db, project_id)
    if target_db is None:
        return {"success": False, "error": "Project not found"}
    try:
        await target_db.connect()
        return {"success": True, **await cron_status(target_db)}
    except Exception as e:  # noqa: BLE001
        return {"success": False, "error": str(e)}
    finally:
        await target_db.disconnect()


@router.post("/projects/{project_id}/crons/activate")
async def crons_activate(project_id: int, db: AsyncSession = Depends(get_db)):
    """Turn the crons back on as the source / template had them (services/crons.py)."""
    from src.services.crons import activate_crons, summary
    target_db = await _target_db(db, project_id)
    if target_db is None:
        return {"success": False, "error": "Project not found"}
    try:
        await target_db.connect()
        out = await activate_crons(target_db)
        text = summary("activate", out)
        await _record(WorkflowService(db), project_id, "crons", None, False, True, text)
        return {"success": True, **out, "summary": text}
    except Exception as e:  # noqa: BLE001
        return {"success": False, "error": str(e)}
    finally:
        await target_db.disconnect()


@router.post("/projects/{project_id}/full-run")
async def full_run_step(
    project_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db)
):
    """Stages 1-3 + Finalize in ONE transaction: kept only if no table failed.

    See src/services/full_run.py. The page runs Recreate target and Map tables first.
    The run log gets the stage / Finalize entries only when the run was kept, so the
    progress banner never counts a rolled-back run as done; a "full" entry either way.
    """
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return {"success": False, "error": "Project not found"}

    source_conn = (
        f"postgresql://{project.source_user}:{project.source_password}"
        f"@{project.source_host}:{project.source_port}/{project.source_db}"
    )
    target_conn = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )

    async def work(progress, bg_db):
        from src.services.full_run import failed_for_log, run_full

        source_db = DatabaseService(source_conn)
        target_db = DatabaseService(target_conn)
        try:
            await source_db.connect()
            await target_db.connect()
        except Exception as e:
            progress.set_error(f"Cannot connect: {e}")
            return
        service = WorkflowService(bg_db)
        try:
            await service.start_migration(project_id)
            proj = await service._get_project(project_id)
            report = await run_full(bg_db, proj, source_db, target_db, progress=progress)
            from src.services.cycle_report import (finalize_problems, full_run_problems,
                                                   stage_problems)
            fin = report.get("finalize")
            if report["kept"]:
                warned_by_stage = {}
                for w in report.get("warned") or []:
                    warned_by_stage.setdefault(w.get("stage"), []).append(w)
                for s in report["stages"]:
                    await _record(service, project_id, "stage", s["stage"], False, True,
                                  s["summary"], None, stage_problems(
                                      {**s["result"], "warned": warned_by_stage.get(s["stage"], []),
                                       "skipped": [k for k in report.get("skipped") or []
                                                   if k.get("stage") == s["stage"]]}))
                if fin is not None:
                    await _record(service, project_id, "finalize", None, False, True,
                                  f"{fin['rows_translated']} link(s) translated, "
                                  f"{fin['rows_removed']} row(s) removed", None,
                                  finalize_problems(fin))
                await service.complete_migration(project_id)
                summary = ("Full run kept: " + "; ".join(s["summary"] for s in report["stages"])
                           + (f"; Finalize: {fin['rows_translated']} link(s) translated"
                              if fin else ""))
            else:
                summary = (f"Full run rolled back - {len(report['failed'])} table(s) failed, "
                           "nothing was kept; the target is the clean template copy")
            await _record(service, project_id, "full", None, False, report["kept"], summary,
                          failed_for_log(report), full_run_problems(report))
            progress.set_result(report)
            progress.percent = 100
            progress.set_status("complete", summary)
        except Exception as e:
            progress.set_error(f"{e} - nothing was kept")
            await _record(service, project_id, "full", None, False, False,
                          f"Full run stopped: {e} - nothing was kept")
        finally:
            await source_db.disconnect()
            await target_db.disconnect()

    return start_operation(
        background_tasks, f"migrate-{project_id}", work, start_message="Full run...",
    )


@router.post("/projects/{project_id}/complete")
async def complete_migration_step(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Complete migration workflow."""
    service = WorkflowService(db)
    result = await service.complete_migration(project_id)
    return result


@router.post("/projects/{project_id}/reset")
async def reset_workflow(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Reset workflow to initial state."""
    service = WorkflowService(db)
    result = await service.reset_workflow(project_id)
    return result


@router.post("/projects/{project_id}/record-table/{table_name}")
async def record_table_migration(
    project_id: int,
    table_name: str,
    success: bool,
    error: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """Record result of individual table migration."""
    service = WorkflowService(db)
    await service.record_table_migration(project_id, table_name, success, error)
    return {"recorded": True}


@router.get("/projects/{project_id}/wizard")
async def get_wizard_state(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """
    Get wizard UI state with current step and available actions.
    """
    service = WorkflowService(db)
    status = await service.get_workflow_status(project_id)
    
    # Get project for additional info
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    
    # Get eligible tables
    eligible_result = await db.execute(
        select(TableMapping)
        .where(
            TableMapping.project_id == project_id,
            TableMapping.skip == False,
            TableMapping.source_table != None,
            TableMapping.matching_columns != None
        )
        .order_by(TableMapping.target_table)
    )
    eligible_tables = eligible_result.scalars().all()
    eligible_table_names = [t.target_table for t in eligible_tables]
    
    return {
        "workflow": status,
        "project": {
            "id": project.id,
            "name": project.name,
            "source_db": project.source_db,
            "target_db": project.target_db
        },
        "eligible_tables": len(eligible_tables),
        "eligible_tables_list": eligible_table_names,
        "wizard_steps": [
            {
                "number": 1,
                "id": "create_database",
                "title": "Create Database",
                "description": "Create target database from template",
                "status": "completed" if status["steps"]["db_created"]["completed"] else "pending",
                "can_execute": status["current_step"] == "not_started"
            },
            {
                "number": 2,
                "id": "prepare_database",
                "title": "Prepare Database",
                "description": "Shuffle IDs to align with source",
                "status": "completed" if status["steps"]["db_prepared"]["completed"] else "pending",
                "can_execute": status["current_step"] == "db_created"
            },
            {
                "number": 3,
                "id": "migrate_data",
                "title": "Migrate Data",
                "description": "Transfer data from source to target",
                "status": "completed" if status["steps"]["migrating"]["completed"] else "pending",
                "can_execute": status["current_step"] == "db_prepared",
                "in_progress": status["steps"]["migrating"]["in_progress"]
            }
        ]
    }
