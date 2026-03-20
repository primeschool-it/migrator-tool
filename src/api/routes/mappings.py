"""Mapping API routes."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from src.db.session import get_db
from src.models.mapping import TableMapping, ColumnMapping
from src.services.database import DatabaseService

router = APIRouter()


from pydantic import BaseModel

class TableMappingUpdate(BaseModel):
    source_table: Optional[str] = None
    skip: Optional[bool] = None

@router.patch("/tables/{mapping_id}")
async def update_table_mapping(
    mapping_id: int,
    data: TableMappingUpdate,
    db: AsyncSession = Depends(get_db)
):
    """Update table mapping."""
    result = await db.execute(
        select(TableMapping).where(TableMapping.id == mapping_id)
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    if data.source_table is not None:
        mapping.source_table = data.source_table if data.source_table else None
    if data.skip is not None:
        mapping.skip = data.skip
    
    await db.commit()
    await db.refresh(mapping)
    
    return {"id": mapping.id, "source_table": mapping.source_table, "target_table": mapping.target_table, "skip": mapping.skip}


@router.post("/tables/{mapping_id}/auto-map-columns")
async def auto_map_table_columns(
    mapping_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Auto-map columns for a table based on name matching."""
    from src.repositories.project import ProjectRepository
    
    # Get the mapping
    result = await db.execute(
        select(TableMapping).where(TableMapping.id == mapping_id)
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    if not mapping.source_table:
        return {"error": "No source table selected"}
    
    # Get project
    result = await db.execute(
        select(TableMapping).where(TableMapping.id == mapping_id)
    )
    mapping = result.scalar_one()
    
    from src.models.project import Project
    result = await db.execute(
        select(Project).where(Project.id == mapping.project_id)
    )
    project = result.scalar_one()
    
    try:
        # Connect to both databases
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
        
        # Get columns from both
        source_cols = {c["column_name"]: c for c in await source_db.get_columns(mapping.source_table)}
        target_cols = await target_db.get_columns(mapping.target_table)
        
        await source_db.disconnect()
        await target_db.disconnect()
        
        # Get existing column mappings
        result = await db.execute(
            select(ColumnMapping).where(ColumnMapping.table_mapping_id == mapping_id)
        )
        existing = {c.target_column: c for c in result.scalars()}
        
        mapped = 0
        for tcol in target_cols:
            target_name = tcol["column_name"]
            
            if target_name in existing:
                col_map = existing[target_name]
            else:
                col_map = ColumnMapping(
                    table_mapping_id=mapping_id,
                    target_column=target_name
                )
                db.add(col_map)
            
            # Auto-match by name
            if target_name in source_cols:
                col_map.source_column = target_name
                col_map.skip = False
            else:
                col_map.skip = True
            
            mapped += 1
        
        await db.commit()
        return {"mapped": mapped}
        
    except Exception as e:
        return {"error": str(e)}


class ColumnMappingUpdate(BaseModel):
    source: Optional[str] = None
    default: Optional[str] = None
    skip: Optional[bool] = None

class BulkSkipRequest(BaseModel):
    mapping_ids: List[int]
    skip: bool = True

@router.post("/tables/bulk-skip")
async def bulk_skip_tables(
    data: BulkSkipRequest,
    db: AsyncSession = Depends(get_db)
):
    """Skip or unskip multiple tables at once."""
    result = await db.execute(
        select(TableMapping).where(TableMapping.id.in_(data.mapping_ids))
    )
    mappings = result.scalars().all()
    
    for mapping in mappings:
        mapping.skip = data.skip
    
    await db.commit()
    return {"updated": len(mappings)}


@router.patch("/columns/{column_id}")
async def update_column_mapping(
    column_id: int,
    data: ColumnMappingUpdate,
    db: AsyncSession = Depends(get_db)
):
    """Update column mapping."""
    result = await db.execute(
        select(ColumnMapping).where(ColumnMapping.id == column_id)
    )
    col = result.scalar_one_or_none()
    if not col:
        raise HTTPException(status_code=404, detail="Column mapping not found")
    
    if data.source is not None:
        col.source_column = data.source if data.source else None
    if data.default is not None:
        col.default_value = data.default if data.default else None
    if data.skip is not None:
        col.skip = data.skip
    
    await db.commit()
    await db.refresh(col)
    
    return {"id": col.id, "source_column": col.source_column, "target_column": col.target_column, "skip": col.skip}
