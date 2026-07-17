"""Migration workflow API routes."""

from typing import Optional, List
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from src.db.session import get_db
from src.models.project import Project
from src.models.mapping import TableMapping
from src.services.workflow_service import WorkflowService
from src.services.database import DatabaseService
from src.core.progress import create_progress, get_progress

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

    Returns immediately with an operation_id; poll
    GET /api/workflow/operations/{operation_id} for progress. Copying a template
    database is slow enough that a blocking request just looks frozen.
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

    operation_id = f"create-db-{project_id}-{uuid4().hex[:8]}"
    tracker = create_progress(operation_id)
    tracker.set_status("pending", "Queued...")

    pg_host = project.target_host
    pg_port = project.target_port
    pg_user = project.pg_superuser or project.target_user
    pg_password = project.pg_superpass or project.target_password

    async def run():
        # A fresh session: the request-scoped one from Depends(get_db) is closed
        # as soon as the response is sent, which is before this task runs.
        from src.db.session import get_db_context

        try:
            async with get_db_context() as bg_db:
                service = WorkflowService(bg_db)
                await service.create_database_from_template(
                    project_id=project_id,
                    target_db_name=target_db_name,
                    template_db_name=template_db or None,
                    pg_host=pg_host,
                    pg_port=pg_port,
                    pg_user=pg_user,
                    pg_password=pg_password,
                    progress=tracker,
                )
        except Exception as e:
            tracker.set_error(str(e))

    background_tasks.add_task(run)

    return {
        "success": True,
        "started": True,
        "operation_id": operation_id,
        "message": f"Creating database '{target_db_name}'...",
    }


@router.get("/operations/{operation_id}")
async def get_operation_progress(operation_id: str):
    """Poll progress of a long-running workflow operation."""
    tracker = get_progress(operation_id)
    if not tracker:
        raise HTTPException(status_code=404, detail="Unknown operation")
    return tracker.to_dict()


@router.post("/projects/{project_id}/prepare")
async def prepare_database_step(
    project_id: int,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """
    Step 2: Prepare database - add x_legacy_id tracking and compute FK-safe order.
    """
    # Get project
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        return {"success": False, "error": "Project not found"}
    
    # Prepare only touches the target: it adds the x_legacy_id column and reads
    # the target's FK catalog. The source is not opened here - requiring it would
    # fail this step for a reason that has nothing to do with it.
    target_conn = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    target_db = DatabaseService(target_conn)

    try:
        await target_db.connect()
    except Exception as e:
        return {
            "success": False,
            "error": f"Cannot connect to target database '{project.target_db}': {e}",
            "message": "Check the target connection in project settings.",
        }

    try:
        # Get eligible tables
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
                "message": "Go to table mappings and pick a source table for the tables you want to migrate"
            }
        
        # Build configs
        configs = []
        for mapping in mappings:
            configs.append({
                'table': mapping.target_table,
                'source_table': mapping.source_table,
                'matching_columns': mapping.matching_columns
            })
        
        # Use workflow service
        service = WorkflowService(db)
        result = await service.prepare_database(
            project_id=project_id,
            target_db=target_db,
            tables_config=configs,
            dry_run=dry_run
        )

        return result

    finally:
        await target_db.disconnect()


@router.post("/projects/{project_id}/start-migration")
async def start_migration_step(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Step 3: Mark migration as started."""
    service = WorkflowService(db)
    result = await service.start_migration(project_id)
    return result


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
