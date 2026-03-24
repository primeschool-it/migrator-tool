"""Mapping API routes."""

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from src.db.session import get_db
from src.models.mapping import TableMapping, ColumnMapping, MigrationLog
from src.models.project import Project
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


class MatchingCriteriaRequest(BaseModel):
    matching_columns: List[str]

@router.patch("/tables/{mapping_id}/matching-criteria")
async def save_matching_criteria(
    mapping_id: int,
    data: MatchingCriteriaRequest,
    db: AsyncSession = Depends(get_db)
):
    """Save matching columns for ID mapping."""
    result = await db.execute(
        select(TableMapping).where(TableMapping.id == mapping_id)
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    mapping.matching_columns = data.matching_columns
    await db.commit()
    
    return {"matching_columns": mapping.matching_columns}


class PreviewMatchingRequest(BaseModel):
    columns: List[str]

class StoreMatchesRequest(BaseModel):
    columns: List[str]
    id_mapping: Optional[dict] = None  # Manual override

@router.post("/tables/{mapping_id}/preview-matching")
async def preview_matching(
    mapping_id: int,
    data: PreviewMatchingRequest,
    db: AsyncSession = Depends(get_db)
):
    """Preview ID matching between target and source tables."""
    from src.repositories.project import ProjectRepository
    from src.services.database import DatabaseService
    
    # Get mapping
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
        
        # Use same columns for both target and source
        cols = data.columns
        cols_str = ', '.join(f'"{c}"' for c in cols)
        
        # Get target data
        target_rows = await target_db.fetch(
            f'SELECT id, {cols_str} FROM "{mapping.target_table}"'
        )
        
        # Get source data
        source_rows = await source_db.fetch(
            f'SELECT id, {cols_str} FROM "{mapping.source_table}"'
        )
        
        await source_db.disconnect()
        await target_db.disconnect()
        
        # Build lookup dictionaries
        target_lookup = {}
        for row in target_rows:
            key = tuple(row[c] for c in cols)
            target_lookup[key] = {
                'id': row['id'],
                'values': {c: row[c] for c in cols}
            }
        
        source_lookup = {}
        for row in source_rows:
            key = tuple(row[c] for c in cols)
            source_lookup[key] = {
                'id': row['id'],
                'values': {c: row[c] for c in cols}
            }
        
        # Find matches
        matches = []
        unmatched_target = []
        unmatched_source = []
        
        for key, target_data in target_lookup.items():
            if key in source_lookup:
                matches.append({
                    'target_id': target_data['id'],
                    'target_values': target_data['values'],
                    'source_id': source_lookup[key]['id'],
                    'source_values': source_lookup[key]['values']
                })
            else:
                unmatched_target.append(target_data)
        
        for key, source_data in source_lookup.items():
            if key not in target_lookup:
                unmatched_source.append(source_data)
        
        return {
            'columns': cols,
            'matched_count': len(matches),
            'unmatched_target_count': len(unmatched_target),
            'unmatched_source_count': len(unmatched_source),
            'matches': matches[:100],  # Limit preview
            'unmatched_source': unmatched_source[:50]
        }
        
    except Exception as e:
        return {"error": str(e)}


@router.post("/tables/{mapping_id}/store-matches")
async def store_matches(
    mapping_id: int,
    data: StoreMatchesRequest,
    db: AsyncSession = Depends(get_db)
):
    """Store ID mappings for migration use."""
    from src.repositories.project import ProjectRepository
    from src.services.database import DatabaseService
    
    # Get mapping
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
        
        # Use manual mapping if provided, otherwise calculate from criteria
        if data.id_mapping:
            # Use manually provided mapping
            id_mapping = {str(k): v for k, v in data.id_mapping.items()}
            await source_db.disconnect()
            await target_db.disconnect()
        else:
            # Calculate from matching criteria
            cols = data.columns
            cols_str = ', '.join(f'"{c}"' for c in cols)
            
            # Get target data
            target_rows = await target_db.fetch(
                f'SELECT id, {cols_str} FROM "{mapping.target_table}"'
            )
            
            # Get source data
            source_rows = await source_db.fetch(
                f'SELECT id, {cols_str} FROM "{mapping.source_table}"'
            )
            
            await source_db.disconnect()
            await target_db.disconnect()
            
            # Build source lookup
            source_lookup = {}
            for row in source_rows:
                key = tuple(row[c] for c in cols)
                source_lookup[key] = row['id']
            
            # Build ID mapping: {target_id: source_id}
            id_mapping = {}
            for row in target_rows:
                key = tuple(row[c] for c in cols)
                if key in source_lookup:
                    id_mapping[str(row['id'])] = source_lookup[key]
        
        # Store in mapping
        mapping.matching_columns = data.columns
        mapping.id_mapping = id_mapping
        await db.commit()
        
        return {"stored": len(id_mapping)}
        
    except Exception as e:
        return {"error": str(e)}


@router.post("/tables/{mapping_id}/clear-matches")
async def clear_matches(
    mapping_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Clear stored ID mappings."""
    result = await db.execute(
        select(TableMapping).where(TableMapping.id == mapping_id)
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    mapping.id_mapping = None
    mapping.matching_columns = None
    await db.commit()
    
    return {"cleared": True}


@router.post("/tables/{mapping_id}/migrate")
async def migrate_single_table(
    mapping_id: int,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """Migrate data for a single table."""
    from src.repositories.project import ProjectRepository
    from src.services.database import DatabaseService
    from sqlalchemy import text
    import time
    
    # Get mapping
    result = await db.execute(
        select(TableMapping).where(TableMapping.id == mapping_id)
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    if not mapping.source_table:
        return {"error": "No source table mapped"}
    
    if mapping.skip:
        return {"error": "Table is marked as skipped"}
    
    # Get project
    result = await db.execute(
        select(Project).where(Project.id == mapping.project_id)
    )
    project = result.scalar_one()
    
    start_time = time.time()
    
    try:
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
        
        # Get column mappings (non-skipped)
        result = await db.execute(
            select(ColumnMapping).where(
                ColumnMapping.table_mapping_id == mapping_id,
                ColumnMapping.skip == False
            )
        )
        col_mappings = result.scalars().all()
        
        if not col_mappings:
            await source_db.disconnect()
            await target_db.disconnect()
            return {"error": "No column mappings configured"}
        
        # Build column mapping
        source_to_target = {}
        for cm in col_mappings:
            if cm.source_column:
                source_to_target[cm.source_column] = cm.target_column
        
        # Check for x_legacy_id column in target, create if missing
        target_cols = await target_db.get_columns(mapping.target_table)
        target_col_names = {c['column_name'] for c in target_cols}
        has_legacy_id = 'x_legacy_id' in target_col_names
        
        if not has_legacy_id and not dry_run:
            # Auto-create the x_legacy_id column
            try:
                await target_db.execute(
                    f'ALTER TABLE "{mapping.target_table}" ADD COLUMN x_legacy_id INTEGER'
                )
                has_legacy_id = True
            except Exception as e:
                # Column might already exist or other error - continue without it
                pass
        
        # Get source data
        source_cols_str = ', '.join(f'"{c}"' for c in source_to_target.keys())
        source_rows = await source_db.fetch(
            f'SELECT id, {source_cols_str} FROM "{mapping.source_table}"'
        )
        
        # Get ID mapping if exists
        id_mapping = mapping.id_mapping or {}
        
        # Migration stats
        stats = {
            'inserted': 0,
            'updated': 0,
            'skipped': 0,
            'errors': []
        }
        
        # Drop FK constraints before migration (for circular dependencies)
        dropped_constraints = []
        if not dry_run:
            try:
                # Get all FK constraints for this table
                fk_rows = await target_db.fetch(
                    """
                    SELECT conname, pg_get_constraintdef(oid) as def
                    FROM pg_constraint 
                    WHERE conrelid = (SELECT oid FROM pg_class WHERE relname = $1)
                    AND contype = 'f'
                    """,
                    mapping.target_table
                )
                
                # Drop each FK constraint
                for fk in fk_rows:
                    try:
                        await target_db.execute(
                            f'ALTER TABLE "{mapping.target_table}" DROP CONSTRAINT IF EXISTS "{fk["conname"]}"'
                        )
                        dropped_constraints.append({'name': fk['conname'], 'def': fk['def']})
                    except Exception as e:
                        stats['warnings'] = stats.get('warnings', []) + [f"Could not drop constraint {fk['conname']}: {str(e)[:80]}"]
                
                if dropped_constraints:
                    stats['constraints_dropped'] = len(dropped_constraints)
                    
            except Exception as e:
                stats['warnings'] = stats.get('warnings', []) + [f"Could not get constraints: {str(e)[:80]}"]
        
        # Build a lookup of existing target records by x_legacy_id
        existing_by_legacy_id = {}
        existing_by_id = {}
        if not dry_run:
            try:
                if has_legacy_id:
                    # Query by x_legacy_id
                    legacy_rows = await target_db.fetch(
                        f'SELECT id, x_legacy_id FROM "{mapping.target_table}" WHERE x_legacy_id IS NOT NULL'
                    )
                    existing_by_legacy_id = {row['x_legacy_id']: row['id'] for row in legacy_rows}
                    stats['existing_by_legacy'] = len(existing_by_legacy_id)
                
                # Also get all target IDs
                target_id_rows = await target_db.fetch(
                    f'SELECT id FROM "{mapping.target_table}"'
                )
                existing_by_id = {row['id']: row['id'] for row in target_id_rows}
                stats['existing_total'] = len(existing_by_id)
            except Exception as e:
                stats['warnings'] = stats.get('warnings', []) + [f"Could not check existing records: {str(e)[:80]}"]
        
        # Process each source row
        if not dry_run:
            for row in source_rows:
                try:
                    source_id = row['id']
                    
                    # Determine target_id using multiple methods (in order of priority):
                    # 1. Check stored ID mapping (from matching criteria)
                    # 2. Check x_legacy_id lookup
                    # 3. Check if target with same ID exists
                    target_id = None
                    match_method = None
                    
                    # Method 1: Stored ID mapping
                    if str(source_id) in id_mapping:
                        target_id = int(id_mapping[str(source_id)])
                        match_method = 'id_mapping'
                    
                    # Method 2: x_legacy_id lookup
                    if target_id is None and source_id in existing_by_legacy_id:
                        target_id = existing_by_legacy_id[source_id]
                        match_method = 'legacy_id'
                    
                    # Method 3: Direct ID match
                    if target_id is None and source_id in existing_by_id:
                        target_id = source_id
                        match_method = 'direct_id'
                    
                    # Build value mapping (exclude 'id' column - we handle it separately)
                    values = {}
                    for src_col, tgt_col in source_to_target.items():
                        if tgt_col != 'id':  # Never include ID in values
                            values[tgt_col] = row[src_col]
                    
                    # Add x_legacy_id if column exists
                    if has_legacy_id:
                        values['x_legacy_id'] = source_id
                    
                    if target_id:
                        # UPDATE existing record
                        if values:
                            set_clause = ', '.join([f'"{k}" = ${i+1}' for i, k in enumerate(values.keys())])
                            params = list(values.values()) + [target_id]
                            
                            await target_db.execute(
                                f'UPDATE "{mapping.target_table}" SET {set_clause} WHERE id = ${len(params)}',
                                *params
                            )
                        stats['updated'] += 1
                        
                    else:
                        # INSERT new record - DB will auto-assign ID
                        if values:
                            cols = ', '.join([f'"{k}"' for k in values.keys()])
                            placeholders = ', '.join([f'${i+1}' for i in range(len(values))])
                            
                            await target_db.execute(
                                f'INSERT INTO "{mapping.target_table}" ({cols}) VALUES ({placeholders})',
                                *list(values.values())
                            )
                            stats['inserted'] += 1
                        
                except Exception as e:
                    # Keep the full database error message for clarity
                    error_msg = str(e)
                    stats['errors'].append(f"Row {row.get('id')}: {error_msg}")
                    stats['skipped'] += 1
        else:
            # Dry run - just count
            for row in source_rows:
                source_id = row['id']
                target_id = None
                for tid, sid in id_mapping.items():
                    if sid == source_id:
                        target_id = int(tid)
                        break
                
                if target_id:
                    stats['updated'] += 1
                else:
                    stats['inserted'] += 1
        
        # Recreate FK constraints after migration
        if dropped_constraints and not dry_run:
            recreated = 0
            failed = []
            for fk in dropped_constraints:
                try:
                    await target_db.execute(
                        f'ALTER TABLE "{mapping.target_table}" ADD CONSTRAINT "{fk["name"]}" {fk["def"]}'
                    )
                    recreated += 1
                except Exception as e:
                    failed.append(f"{fk['name']}: {str(e)[:80]}")
            
            stats['constraints_recreated'] = recreated
            if failed:
                stats['warnings'] = stats.get('warnings', []) + [f"Failed to recreate constraints: {', '.join(failed[:3])}"]
        
        await source_db.disconnect()
        await target_db.disconnect()
        
        elapsed = round(time.time() - start_time, 2)
        
        # Create migration log
        from src.models.mapping import MigrationLog
        log = MigrationLog(
            project_id=project.id,
            table_name=mapping.target_table,
            started_at=datetime.now(),
            completed_at=datetime.now(),
            source_rows=len(source_rows),
            migrated_rows=stats['inserted'] + stats['updated'],
            status='complete' if not stats['errors'] else 'error',
            error_message='; '.join(stats['errors'][:5]) if stats['errors'] else None
        )
        db.add(log)
        await db.commit()
        
        return {
            'success': True,
            'dry_run': dry_run,
            'elapsed_seconds': elapsed,
            'source_rows': len(source_rows),
            'inserted': stats['inserted'],
            'updated': stats['updated'],
            'skipped': stats['skipped'],
            'errors': stats['errors'][:10]  # Limit errors in response
        }
        
    except Exception as e:
        return {'error': str(e)}


@router.get("/tables/{mapping_id}/suggest-rule")
async def suggest_matching_rule(
    mapping_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Suggest a matching rule from the library for this table."""
    from defaults_library.matching_rules import library
    
    result = await db.execute(
        select(TableMapping).where(TableMapping.id == mapping_id)
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    # Check if we have a rule in the library
    rule = library.find_rule(mapping.target_table)
    
    if rule:
        return {
            "found": True,
            "rule": {
                "table_pattern": rule.table_pattern,
                "columns": rule.columns,
                "description": rule.description
            },
            "source": "library"
        }
    
    # Try to suggest based on column names
    # Get target columns
    result = await db.execute(
        select(ColumnMapping.target_column).where(
            ColumnMapping.table_mapping_id == mapping_id
        )
    )
    target_columns = [row[0] for row in result]
    
    suggested = library.suggest_rule(mapping.target_table, target_columns)
    
    if suggested:
        return {
            "found": False,
            "suggestion": {
                "table_pattern": suggested.table_pattern,
                "columns": suggested.columns,
                "description": suggested.description
            },
            "source": "auto"
        }
    
    return {"found": False, "suggestion": None}


class SaveRuleRequest(BaseModel):
    table_pattern: str
    columns: List[str]
    description: str

@router.post("/matching-rules")
async def save_matching_rule(
    data: SaveRuleRequest,
    db: AsyncSession = Depends(get_db)
):
    """Save a matching rule to the library for reuse."""
    from defaults_library.matching_rules import library, MatchingRule
    
    rule = MatchingRule(
        table_pattern=data.table_pattern,
        columns=data.columns,
        description=data.description,
        priority=100  # User rules get high priority
    )
    
    library.add_rule(rule)
    
    return {"saved": True, "pattern": data.table_pattern}


@router.get("/matching-rules")
async def list_matching_rules():
    """List all available matching rules in the library."""
    from defaults_library.matching_rules import library
    
    rules = library.list_rules()
    
    return {
        "rules": [
            {
                "table_pattern": r.table_pattern,
                "columns": r.columns,
                "description": r.description,
                "priority": r.priority
            }
            for r in rules
        ]
    }


@router.post("/tables/{mapping_id}/apply-rule")
async def apply_matching_rule(
    mapping_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Apply the best matching rule from library to this table."""
    from defaults_library.matching_rules import library
    
    result = await db.execute(
        select(TableMapping).where(TableMapping.id == mapping_id)
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    rule = library.find_rule(mapping.target_table)
    
    if not rule:
        return {"applied": False, "error": "No rule found for this table"}
    
    # Apply the rule
    mapping.matching_columns = rule.columns
    await db.commit()
    
    return {
        "applied": True,
        "rule": {
            "table_pattern": rule.table_pattern,
            "columns": rule.columns,
            "description": rule.description
        }
    }
