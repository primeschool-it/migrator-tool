"""Migration workflow API routes."""

from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from src.db.session import get_db
from src.models.project import Project
from src.models.mapping import TableMapping
from src.services.workflow_service import WorkflowService
from src.services.database import DatabaseService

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
    target_db_name: str,
    template_db: Optional[str] = None,
    drop_if_exists: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """
    Step 1: Create target database from template.
    
    Args:
        target_db_name: Name for the new database
        template_db: Template database name (optional)
        drop_if_exists: If True, drops existing database before creating
    """
    # Get project for PG credentials
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    service = WorkflowService(db)
    result = await service.create_database_from_template(
        project_id=project_id,
        target_db_name=target_db_name,
        template_db_name=template_db,
        drop_if_exists=drop_if_exists,
        pg_host=project.target_host,
        pg_port=project.target_port,
        pg_user=project.pg_superuser or project.target_user,
        pg_password=project.pg_superpass or project.target_password
    )
    
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result.get("error", "Unknown error"))
    
    return result


@router.post("/projects/{project_id}/prepare")
async def prepare_database_step(
    project_id: int,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """
    Step 2: Prepare database by shuffling IDs.
    """
    from src.services.id_shuffle import IDShuffler
    
    # Get project
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Connect to databases
    source_conn = (
        f"postgresql://{project.source_user}:{project.source_password}"
        f"@{project.source_host}:{project.source_port}/{project.source_db}"
    )
    target_conn = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    
    source_db = DatabaseService(source_conn)
    target_db = DatabaseService(target_conn)
    
    await source_db.connect()
    await target_db.connect()
    
    try:
        # Get eligible tables
        result_mappings = await db.execute(
            select(TableMapping)
            .where(
                TableMapping.project_id == project_id,
                TableMapping.skip == False,
                TableMapping.source_table != None,
                TableMapping.source_table != '',
                TableMapping.matching_columns != None
            )
        )
        mappings = result_mappings.scalars().all()
        
        if not mappings:
            return {
                "error": "No tables eligible for preparation",
                "message": "Tables must have source mapped and matching criteria configured"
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
            source_db=source_db,
            target_db=target_db,
            tables_config=configs,
            dry_run=dry_run
        )
        
        return result
        
    finally:
        await source_db.disconnect()
        await target_db.disconnect()


@router.post("/projects/{project_id}/start-migration")
async def start_migration_step(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Step 3: Mark migration as started."""
    service = WorkflowService(db)
    result = await service.start_migration(project_id)
    
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result.get("error"))
    
    return result


@router.post("/projects/{project_id}/complete")
async def complete_migration_step(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Complete migration workflow."""
    service = WorkflowService(db)
    result = await service.complete_migration(project_id)
    
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result.get("error"))
    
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
