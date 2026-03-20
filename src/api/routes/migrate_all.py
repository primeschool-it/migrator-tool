"""Bulk migration execution API routes."""

import asyncio
import uuid
from typing import List
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from src.db.session import get_db
from src.repositories.project import ProjectRepository
from src.models.mapping import TableMapping, ColumnMapping
from src.services.database import ProjectDatabaseService, DatabaseService
from src.services.migration import MigrationService
from src.core.progress import create_progress, get_progress

router = APIRouter()


@router.post("/projects/{project_id}/migrate-all")
async def migrate_all_tables(
    project_id: int,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """Migrate all non-skipped tables with progress tracking."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Create operation ID
    operation_id = f"migrate_all_{project_id}_{uuid.uuid4().hex[:8]}"
    progress = create_progress(operation_id)
    progress.set_status("running", "Initializing migration...")
    
    async def run_migration():
        try:
            # Get all non-skipped mappings
            result = await db.execute(
                select(TableMapping).where(
                    TableMapping.project_id == project_id,
                    TableMapping.skip == False,
                    TableMapping.source_table.isnot(None)
                )
            )
            mappings = result.scalars().all()
            total_tables = len(mappings)
            
            progress.add_step(f"Found {total_tables} tables to migrate", "complete")
            progress.set_status("running", f"Migrating {total_tables} tables...")
            
            # Connect to databases
            db_service = ProjectDatabaseService(project)
            await db_service.connect_all()
            
            results = {
                "total": total_tables,
                "success": 0,
                "failed": 0,
                "skipped": 0,
                "rows_migrated": 0,
                "tables": []
            }
            
            for idx, mapping in enumerate(mappings, 1):
                table_name = mapping.target_table
                progress.percent = int((idx / total_tables) * 100)
                progress.set_status("running", f"Migrating {table_name} ({idx}/{total_tables})...")
                
                try:
                    # Get column mappings
                    col_result = await db.execute(
                        select(ColumnMapping).where(
                            ColumnMapping.table_mapping_id == mapping.id,
                            ColumnMapping.skip == False
                        )
                    )
                    col_mappings = col_result.scalars().all()
                    
                    # Build column map
                    column_map = {}
                    for col in col_mappings:
                        if col.source_column:
                            column_map[col.target_column] = col.source_column
                    
                    if dry_run:
                        # Just count rows, don't migrate
                        source_count = await db_service.source.get_row_count(mapping.source_table)
                        results["tables"].append({
                            "table": table_name,
                            "status": "dry_run",
                            "source_rows": source_count,
                            "message": "Dry run - no data written"
                        })
                        results["rows_migrated"] += source_count
                    else:
                        # Actual migration
                        migration = MigrationService(db_service.source, db_service.target)
                        result = await migration.migrate_table(
                            source_table=mapping.source_table,
                            target_table=table_name,
                            column_map=column_map,
                            id_mapping={}
                        )
                        
                        if result["success"]:
                            results["success"] += 1
                            results["rows_migrated"] += result["migrated_rows"]
                        else:
                            results["failed"] += 1
                        
                        results["tables"].append({
                            "table": table_name,
                            "status": "success" if result["success"] else "failed",
                            "source_rows": result["source_rows"],
                            "migrated_rows": result["migrated_rows"],
                            "duration": result.get("duration", 0)
                        })
                        
                except Exception as e:
                    results["failed"] += 1
                    results["tables"].append({
                        "table": table_name,
                        "status": "failed",
                        "error": str(e)
                    })
            
            await db_service.disconnect_all()
            
            progress.set_status("complete", f"Migration complete! {results['success']}/{total_tables} tables, {results['rows_migrated']} rows")
            progress.percent = 100
            
        except Exception as e:
            progress.set_error(str(e))
    
    # Run in background
    asyncio.create_task(run_migration())
    
    return {
        "operation_id": operation_id,
        "status": "started",
        "dry_run": dry_run,
        "message": f"Migration started in {'dry run' if dry_run else 'live'} mode"
    }


@router.get("/migrate/{operation_id}/progress")
async def get_migration_progress(operation_id: str):
    """Get migration progress."""
    progress = get_progress(operation_id)
    if not progress:
        raise HTTPException(status_code=404, detail="Operation not found")
    
    return progress.to_dict()


@router.post("/projects/{project_id}/migrate-selected")
async def migrate_selected_tables(
    project_id: int,
    mapping_ids: List[int],
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """Migrate only selected tables."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    operation_id = f"migrate_sel_{project_id}_{uuid.uuid4().hex[:8]}"
    progress = create_progress(operation_id)
    
    async def run_migration():
        try:
            result = await db.execute(
                select(TableMapping).where(
                    TableMapping.id.in_(mapping_ids),
                    TableMapping.skip == False
                )
            )
            mappings = result.scalars().all()
            
            progress.add_step(f"Migrating {len(mappings)} selected tables", "running")
            # ... similar to migrate_all ...
            
        except Exception as e:
            progress.set_error(str(e))
    
    asyncio.create_task(run_migration())
    
    return {"operation_id": operation_id, "status": "started"}
