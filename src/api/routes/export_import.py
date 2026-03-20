"""Export and import mappings API routes."""

import json
from typing import Dict, Any
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from src.db.session import get_db
from src.repositories.project import ProjectRepository
from src.models.mapping import TableMapping, ColumnMapping

router = APIRouter()


@router.get("/projects/{project_id}/export")
async def export_mappings(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Export all mappings for a project as JSON."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Get all table mappings
    result = await db.execute(
        select(TableMapping).where(TableMapping.project_id == project_id)
    )
    table_mappings = result.scalars().all()
    
    export_data = {
        "project": {
            "name": project.name,
            "description": project.description,
            "source_version": project.source_version,
            "target_version": project.target_version,
        },
        "table_mappings": []
    }
    
    for tm in table_mappings:
        # Get column mappings
        col_result = await db.execute(
            select(ColumnMapping).where(ColumnMapping.table_mapping_id == tm.id)
        )
        column_mappings = col_result.scalars().all()
        
        export_data["table_mappings"].append({
            "target_table": tm.target_table,
            "source_table": tm.source_table,
            "skip": tm.skip,
            "matching_columns": tm.matching_columns,
            "column_mappings": [
                {
                    "target_column": cm.target_column,
                    "source_column": cm.source_column,
                    "default_value": cm.default_value,
                    "transformation": cm.transformation,
                    "skip": cm.skip
                }
                for cm in column_mappings
            ]
        })
    
    return JSONResponse(
        content=export_data,
        headers={
            "Content-Disposition": f"attachment; filename=mappings_project_{project_id}.json"
        }
    )


@router.post("/projects/{project_id}/import")
async def import_mappings(
    project_id: int,
    data: Dict[str, Any],
    db: AsyncSession = Depends(get_db)
):
    """Import mappings from JSON."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    imported = 0
    errors = []
    
    try:
        table_mappings = data.get("table_mappings", [])
        
        for tm_data in table_mappings:
            target_table = tm_data.get("target_table")
            source_table = tm_data.get("source_table")
            
            if not target_table:
                continue
            
            # Find existing or create new
            result = await db.execute(
                select(TableMapping).where(
                    TableMapping.project_id == project_id,
                    TableMapping.target_table == target_table
                )
            )
            existing = result.scalar_one_or_none()
            
            if existing:
                # Update existing
                existing.source_table = source_table
                existing.skip = tm_data.get("skip", False)
                existing.matching_columns = tm_data.get("matching_columns")
                table_mapping = existing
            else:
                # Create new
                table_mapping = TableMapping(
                    project_id=project_id,
                    target_table=target_table,
                    source_table=source_table,
                    skip=tm_data.get("skip", False),
                    matching_columns=tm_data.get("matching_columns")
                )
                db.add(table_mapping)
                await db.flush()  # Get ID
            
            # Import column mappings
            for cm_data in tm_data.get("column_mappings", []):
                col_result = await db.execute(
                    select(ColumnMapping).where(
                        ColumnMapping.table_mapping_id == table_mapping.id,
                        ColumnMapping.target_column == cm_data["target_column"]
                    )
                )
                col_existing = col_result.scalar_one_or_none()
                
                if col_existing:
                    col_existing.source_column = cm_data.get("source_column")
                    col_existing.default_value = cm_data.get("default_value")
                    col_existing.transformation = cm_data.get("transformation")
                    col_existing.skip = cm_data.get("skip", False)
                else:
                    col_mapping = ColumnMapping(
                        table_mapping_id=table_mapping.id,
                        target_column=cm_data["target_column"],
                        source_column=cm_data.get("source_column"),
                        default_value=cm_data.get("default_value"),
                        transformation=cm_data.get("transformation"),
                        skip=cm_data.get("skip", False)
                    )
                    db.add(col_mapping)
            
            imported += 1
        
        await db.commit()
        
        return {
            "imported": imported,
            "errors": errors,
            "message": f"Successfully imported {imported} table mappings"
        }
        
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Import failed: {str(e)}")
