"""Migration API routes with progress tracking."""

import asyncio
import uuid
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_db
from src.repositories.project import ProjectRepository
from src.schemas.mapping import MigrationResult
from src.services.database import ProjectDatabaseService
from src.services.migration import MigrationService, PrepareDatabaseService
from src.core.progress import create_progress, get_progress

router = APIRouter()


@router.post("/prepare/{project_id}")
async def prepare_database(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Prepare target database - returns operation ID for progress tracking."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Create a progress tracker
    operation_id = f"prepare_{project_id}_{uuid.uuid4().hex[:8]}"
    progress = create_progress(operation_id)
    
    # Start the preparation in background
    async def run_preparation():
        try:
            prep = PrepareDatabaseService(
                project,
                project.pg_superuser,
                project.pg_superpass,
                progress_tracker=progress
            )
            
            await prep.recreate_from_template()
            await prep.setup_foreign_key_cascade()
            await prep.create_legacy_id_columns()
            await prep.hold_crons()  # the template's crons are off from the start
            
            progress.set_status("complete", "Database prepared successfully")
            
        except Exception as e:
            progress.set_error(str(e))
    
    # Run in background
    asyncio.create_task(run_preparation())
    
    return {"operation_id": operation_id, "status": "started"}


@router.get("/prepare/{operation_id}/progress")
async def get_prepare_progress(operation_id: str):
    """Get preparation progress."""
    progress = get_progress(operation_id)
    if not progress:
        raise HTTPException(status_code=404, detail="Operation not found")
    
    return progress.to_dict()


@router.get("/prepare/{operation_id}/stream")
async def stream_prepare_progress(operation_id: str):
    """Stream preparation progress via SSE."""
    progress = get_progress(operation_id)
    if not progress:
        raise HTTPException(status_code=404, detail="Operation not found")
    
    async def event_generator():
        last_step_count = 0
        while True:
            progress_tracker = get_progress(operation_id)
            if not progress_tracker:
                yield f"data: {{'status': 'error', 'message': 'Operation not found'}}\n\n"
                break
            
            data = progress_tracker.to_dict()
            yield f"data: {data}\n\n"
            
            # Check if complete or error
            if data['status'] in ['complete', 'error']:
                break
            
            await asyncio.sleep(0.5)  # Poll every 500ms
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
    )


@router.post("/{project_id}/migrate/{table_name}", response_model=MigrationResult)
async def migrate_table(
    project_id: int,
    table_name: str,
    background_tasks: BackgroundTasks = None,
    db: AsyncSession = Depends(get_db)
):
    """Migrate a single table."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Connect to databases
    db_service = ProjectDatabaseService(project)
    await db_service.connect_all()
    
    try:
        # Get mappings
        # TODO: Get from database
        column_map = {}  # Get from ColumnMapping
        id_mapping = {}  # Get from TableMapping
        
        migration = MigrationService(db_service.source, db_service.target)
        result = await migration.migrate_table(
            source_table=table_name,
            target_table=table_name,
            column_map=column_map,
            id_mapping=id_mapping
        )
        
        return MigrationResult(
            table=table_name,
            success=result["success"],
            source_rows=result["source_rows"],
            migrated_rows=result["migrated_rows"],
            message="Migration completed" if result["success"] else "Migration failed",
            duration_seconds=result["duration"]
        )
    finally:
        await db_service.disconnect_all()


@router.post("/{project_id}/auto-map/{table_name}")
async def auto_map_columns(
    project_id: int,
    table_name: str,
    db: AsyncSession = Depends(get_db)
):
    """Auto-map columns for a table."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    db_service = ProjectDatabaseService(project)
    await db_service.connect_all()
    
    try:
        migration = MigrationService(db_service.source, db_service.target)
        mapping = await migration.auto_map_columns(table_name, table_name)
        return {"mapping": mapping}
    finally:
        await db_service.disconnect_all()
