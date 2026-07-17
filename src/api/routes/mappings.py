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


@router.get("/projects/{project_id}/tables")
async def get_project_tables(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Get all table mappings for a project."""
    result = await db.execute(
        select(TableMapping)
        .where(TableMapping.project_id == project_id)
        .order_by(TableMapping.target_table)
    )
    tables = result.scalars().all()
    return {
        "tables": [
            {
                "id": t.id,
                "target_table": t.target_table,
                "source_table": t.source_table,
                "skip": t.skip,
                "matching_columns": t.matching_columns,
                "is_source_mapped": t.source_table is not None
            }
            for t in tables
        ]
    }


from pydantic import BaseModel

class TableMappingUpdate(BaseModel):
    source_table: Optional[str] = None
    skip: Optional[bool] = None

@router.patch("/tables/{table_name}")
async def update_table_mapping(
    table_name: str,
    project_id: int,
    data: TableMappingUpdate,
    db: AsyncSession = Depends(get_db)
):
    """Update table mapping."""
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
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


@router.post("/tables/{table_name}/auto-map-columns")
async def auto_map_table_columns(
    table_name: str,
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Auto-map columns for a table based on name matching."""
    from src.repositories.project import ProjectRepository
    
    # Get the mapping by table name
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    if not mapping.source_table:
        return {"error": "No source table selected"}
    
    # Get project
    from src.models.project import Project
    result = await db.execute(
        select(Project).where(Project.id == project_id)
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
            select(ColumnMapping).where(ColumnMapping.table_mapping_id == mapping.id)
        )
        existing = {c.target_column: c for c in result.scalars()}
        
        mapped = 0
        for tcol in target_cols:
            target_name = tcol["column_name"]
            
            # Skip x_legacy_id - handled automatically
            if target_name == "x_legacy_id":
                continue
            
            if target_name in existing:
                col_map = existing[target_name]
            else:
                col_map = ColumnMapping(
                    table_mapping_id=mapping.id,
                    target_column=target_name
                )
                db.add(col_map)
            
            # Store target column metadata
            col_map.is_nullable = tcol.get("is_nullable", True)
            col_map.data_type = tcol.get("data_type", "unknown")
            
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


# ID Shuffle endpoints (Legacy migration approach)

@router.post("/tables/{table_name}/shuffle-ids")
async def shuffle_table_ids(
    table_name: str,
    project_id: int,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """
    Shuffle destination IDs to make room for source IDs.
    
    This implements the legacy migration approach:
    1. Matched records: Update dest PK to match source PK
    2. Unmatched records: Move to temp high IDs
    
    After shuffle, migration can insert source records at original IDs.
    """
    from src.services.id_shuffle import IDShuffler
    from src.services.database import DatabaseService
    
    # Get project
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Get mapping
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    if not mapping.matching_columns:
        return {"error": "No matching columns configured. Set matching criteria first."}
    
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
        
        # Build ID mapping from matching criteria
        shuffler = IDShuffler(target_db)
        id_mapping, match_method = await shuffler.get_id_mapping_from_matching(
            source_db, target_db,
            mapping.source_table or table_name,
            table_name,
            mapping.matching_columns
        )
        
        # Shuffle IDs
        result = await shuffler.shuffle_table_ids(table_name, id_mapping, dry_run)
        
        await source_db.disconnect()
        await target_db.disconnect()
        
        return {
            "success": len(result.errors) == 0,
            "dry_run": dry_run,
            "table": result.table,
            "match_method": match_method,
            "matched_records": len(id_mapping),
            "records_aligned": result.aligned,
            "records_shuffled": result.shuffled,
            "errors": result.errors
        }
        
    except Exception as e:
        import traceback
        return {"error": str(e), "traceback": traceback.format_exc()}


@router.post("/projects/{project_id}/prepare-database")
async def prepare_database(
    project_id: int,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """
    Prepare entire database for migration by shuffling IDs for all tables.
    
    This is the legacy migration approach - shuffle all IDs before migrating.
    """
    from src.services.id_shuffle import prepare_database_for_migration, COMMON_TABLE_CONFIGS
    from src.services.database import DatabaseService
    
    # Get project
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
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
        
        # Filter configs to only tables that will be migrated
        # - Not skipped
        # - Has source table mapped
        # - Has matching columns configured
        result_mappings = await db.execute(
            select(TableMapping.target_table, TableMapping.source_table, TableMapping.matching_columns)
            .where(
                TableMapping.project_id == project_id,
                TableMapping.skip == False,  # Not skipped
                TableMapping.source_table != None,  # Has source table
                TableMapping.source_table != '',  # Not empty
                TableMapping.matching_columns != None  # Has matching criteria
            )
        )
        mappings = result_mappings.all()
        
        # Build configs from actual mappings
        configs = []
        skipped_count = 0
        no_source_count = 0
        no_matching_count = 0
        
        for mapping in mappings:
            if mapping.matching_columns and mapping.source_table:
                configs.append({
                    'table': mapping.target_table,
                    'source_table': mapping.source_table,
                    'matching_columns': mapping.matching_columns
                })
        
        # Get counts for info
        all_mappings = await db.execute(
            select(TableMapping.target_table, TableMapping.skip, TableMapping.source_table, TableMapping.matching_columns)
            .where(TableMapping.project_id == project_id)
        )
        all_m = all_mappings.all()
        skipped_tables = [m.target_table for m in all_m if m.skip]
        no_source_tables = [m.target_table for m in all_m if not m.skip and not m.source_table]
        no_matching_tables = [m.target_table for m in all_m if not m.skip and m.source_table and not m.matching_columns]
        
        if not configs:
            return {
                "error": "No tables eligible for shuffling",
                "details": {
                    "skipped_tables": skipped_tables,
                    "no_source_mapped": no_source_tables,
                    "no_matching_criteria": no_matching_tables
                },
                "message": "Tables must be: (1) not skipped, (2) have source table mapped, (3) have matching criteria configured"
            }
        
        # Check if already prepared (only for actual run, not dry run)
        if not dry_run and project.is_prepared:
            return {
                "warning": "Database was already prepared!",
                "prepared_at": project.prepared_at.isoformat() if project.prepared_at else None,
                "prepared_tables": project.prepared_tables_count,
                "message": "Preparing again may cause issues. Consider resetting first or use 'Force Prepare'.",
                "can_proceed": False
            }
        
        # Shuffle all tables
        results = await prepare_database_for_migration(
            source_db, target_db, configs, dry_run
        )
        
        # A table that errored was left half-renumbered - it is not prepared, and
        # marking the project prepared would both lie to the operator and block the
        # retry via the is_prepared guard above.
        failed_results = [r for r in results if r.errors]
        succeeded_results = [r for r in results if not r.errors]

        # Update project status (only for actual run, and only if nothing failed)
        if not dry_run and not failed_results:
            project.is_prepared = True
            project.prepared_at = datetime.now()
            project.prepared_tables_count = len(succeeded_results)
            await db.commit()

        await source_db.disconnect()
        await target_db.disconnect()

        return {
            "success": len(failed_results) == 0,
            "tables_failed": [
                {"table": r.table, "errors": r.errors} for r in failed_results
            ],
            "dry_run": dry_run,
            "tables_processed": len(results),
            "tables_skipped": skipped_tables,
            "tables_no_source": no_source_tables,
            "tables_no_matching": no_matching_tables,
            "project_prepared": not dry_run and project.is_prepared,
            "prepared_at": project.prepared_at.isoformat() if project.prepared_at and not dry_run else None,
            "results": [
                {
                    "table": r.table,
                    "aligned": r.aligned,
                    "shuffled": r.shuffled,
                    "errors": r.errors
                }
                for r in results
            ]
        }
        
    except Exception as e:
        import traceback
        return {"error": str(e), "traceback": traceback.format_exc()}


@router.get("/projects/{project_id}/preparation-status")
async def get_preparation_status(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Check if database has been prepared and get details."""
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Get eligible tables count
    eligible_result = await db.execute(
        select(TableMapping)
        .where(
            TableMapping.project_id == project_id,
            TableMapping.skip == False,
            TableMapping.source_table != None,
            TableMapping.source_table != '',
            TableMapping.matching_columns != None
        )
    )
    eligible_tables = eligible_result.scalars().all()
    
    return {
        "is_prepared": project.is_prepared,
        "prepared_at": project.prepared_at.isoformat() if project.prepared_at else None,
        "prepared_tables_count": project.prepared_tables_count,
        "eligible_tables_count": len(eligible_tables),
        "eligible_tables": [t.target_table for t in eligible_tables],
        "status_message": (
            "✓ Database prepared and ready for migration" if project.is_prepared
            else f"⚠ Database not prepared. {len(eligible_tables)} tables ready to prepare."
        )
    }


@router.post("/projects/{project_id}/reset-preparation")
async def reset_preparation_status(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Reset preparation status (mark as not prepared)."""
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    was_prepared = project.is_prepared
    project.is_prepared = False
    project.prepared_at = None
    project.prepared_tables_count = 0
    await db.commit()
    
    return {
        "success": True,
        "was_prepared": was_prepared,
        "message": "Preparation status reset. You can now prepare the database again."
    }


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

@router.patch("/tables/{table_name}/matching-criteria")
async def save_matching_criteria(
    table_name: str,
    project_id: int,
    data: MatchingCriteriaRequest,
    db: AsyncSession = Depends(get_db)
):
    """Save matching columns for ID mapping."""
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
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

@router.post("/tables/{table_name}/preview-matching")
async def preview_matching(
    table_name: str,
    project_id: int,
    data: PreviewMatchingRequest,
    db: AsyncSession = Depends(get_db)
):
    """Preview ID matching between target and source tables.
    
    If no columns provided, attempts to match by XML ID via ir_model_data.
    """
    from src.repositories.project import ProjectRepository
    from src.services.database import DatabaseService
    
    # Get mapping by table name
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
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
        
        # Check if we should use XML ID matching (no columns provided)
        use_xml_id = len(data.columns) == 0
        
        if use_xml_id:
            # Try to match by XML ID via ir_model_data
            model_name = table_name.replace('_', '.')
            
            # Get source records with XML IDs
            source_xml_ids = await source_db.fetch(
                """
                SELECT d.res_id as id, d.name as xml_id
                FROM ir_model_data d
                WHERE d.model = $1
                AND d.res_id IS NOT NULL
                """,
                model_name
            )
            
            # Get target records with XML IDs
            target_xml_ids = await target_db.fetch(
                """
                SELECT d.res_id as id, d.name as xml_id
                FROM ir_model_data d
                WHERE d.model = $1
                AND d.res_id IS NOT NULL
                """,
                model_name
            )
            
            await source_db.disconnect()
            await target_db.disconnect()
            
            if not source_xml_ids and not target_xml_ids:
                return {
                    "error": f"No XML IDs found in ir_model_data for model '{model_name}'. "
                             "Please select matching columns manually."
                }
            
            # Build lookups by XML ID
            source_by_xml = {row['xml_id']: row['id'] for row in source_xml_ids}
            target_by_xml = {row['xml_id']: row['id'] for row in target_xml_ids}
            
            # Find matches
            matches = []
            unmatched_target = []
            unmatched_source = []
            
            for xml_id, target_id in target_by_xml.items():
                if xml_id in source_by_xml:
                    source_id = source_by_xml[xml_id]
                    matches.append({
                        'target_id': target_id,
                        'target_values': {'xml_id': xml_id},
                        'source_id': source_id,
                        'source_values': {'xml_id': xml_id}
                    })
                else:
                    unmatched_target.append({
                        'id': target_id,
                        'values': {'xml_id': xml_id}
                    })
            
            for xml_id, source_id in source_by_xml.items():
                if xml_id not in target_by_xml:
                    unmatched_source.append({
                        'id': source_id,
                        'values': {'xml_id': xml_id}
                    })
            
            return {
                'match_method': 'xml_id',
                'model': model_name,
                'columns': ['xml_id'],
                'matched_count': len(matches),
                'unmatched_target_count': len(unmatched_target),
                'unmatched_source_count': len(unmatched_source),
                # Not truncated: the UI posts this list straight back as the
                # authoritative id_mapping, so a cap here silently drops matches
                # and every dropped source row is re-inserted as a duplicate.
                'matches': matches,
                'unmatched_source': unmatched_source[:50]
            }
        
        # Use column-based matching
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
            'match_method': 'columns',
            'columns': cols,
            'matched_count': len(matches),
            'unmatched_target_count': len(unmatched_target),
            'unmatched_source_count': len(unmatched_source),
            # Not truncated - see the xml_id branch above for why.
            'matches': matches,
            'unmatched_source': unmatched_source[:50]
        }
        
    except Exception as e:
        return {"error": str(e)}


@router.post("/tables/{table_name}/store-matches")
async def store_matches(
    table_name: str,
    project_id: int,
    data: StoreMatchesRequest,
    db: AsyncSession = Depends(get_db)
):
    """Store ID mappings for migration use."""
    from src.repositories.project import ProjectRepository
    from src.services.database import DatabaseService
    
    # Get mapping by table name
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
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
        elif len(data.columns) == 0:
            # Use XML ID matching via ir_model_data
            model_name = table_name.replace('_', '.')
            
            # Get source records with XML IDs
            source_xml_ids = await source_db.fetch(
                """
                SELECT d.res_id as id, d.name as xml_id
                FROM ir_model_data d
                WHERE d.model = $1
                AND d.res_id IS NOT NULL
                """,
                model_name
            )
            
            # Get target records with XML IDs
            target_xml_ids = await target_db.fetch(
                """
                SELECT d.res_id as id, d.name as xml_id
                FROM ir_model_data d
                WHERE d.model = $1
                AND d.res_id IS NOT NULL
                """,
                model_name
            )
            
            await source_db.disconnect()
            await target_db.disconnect()
            
            # Build lookups by XML ID
            source_by_xml = {row['xml_id']: row['id'] for row in source_xml_ids}
            
            # Build ID mapping: {target_id: source_id}
            id_mapping = {}
            for row in target_xml_ids:
                xml_id = row['xml_id']
                if xml_id in source_by_xml:
                    id_mapping[str(row['id'])] = source_by_xml[xml_id]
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
        mapping.matching_columns = data.columns if data.columns else None
        mapping.id_mapping = id_mapping
        await db.commit()
        
        return {"stored": len(id_mapping), "method": "xml_id" if len(data.columns) == 0 else "columns"}
        
    except Exception as e:
        return {"error": str(e)}


@router.post("/tables/{table_name}/clear-matches")
async def clear_matches(
    table_name: str,
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Clear stored ID mappings."""
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    mapping.id_mapping = None
    mapping.matching_columns = None
    await db.commit()
    
    return {"cleared": True}


@router.post("/tables/{table_name}/migrate")
async def migrate_single_table(
    table_name: str,
    project_id: int,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """Migrate data for a single table using clean dataframe approach."""
    from src.services.migration_service import MigrationService, MigrationStats
    from src.repositories.project import ProjectRepository
    from src.services.database import DatabaseService
    import time
    
    # Get mapping by table name
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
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
                ColumnMapping.table_mapping_id == mapping.id,
                ColumnMapping.skip == False
            )
        )
        col_mappings = result.scalars().all()
        
        # Build column mapping
        source_to_target = {}
        defaults = {}  # target_column -> default_value
        
        if col_mappings:
            # Use existing column mappings
            for cm in col_mappings:
                if cm.source_column:
                    source_to_target[cm.source_column] = cm.target_column
                elif cm.default_value:
                    # Column has default value but no source mapping
                    defaults[cm.target_column] = cm.default_value
        else:
            # Auto-map columns based on name matching
            source_cols_info = await source_db.get_columns(mapping.source_table)
            target_cols_info = await target_db.get_columns(mapping.target_table)
            
            source_col_names = {c["column_name"] for c in source_cols_info}
            target_col_names = {c["column_name"] for c in target_cols_info}
            
            # Map columns with matching names (excluding x_legacy_id)
            for col_name in target_col_names:
                if col_name in source_col_names and col_name != "x_legacy_id":
                    source_to_target[col_name] = col_name
            
            if not source_to_target:
                await source_db.disconnect()
                await target_db.disconnect()
                return {"error": "No matching columns found between source and target tables"}
        
        # Also apply defaults from library (for unmapped columns)
        from defaults_library.field_defaults import defaults_library
        lib_defaults = defaults_library.get_table_defaults(table_name)
        for field, value in lib_defaults.items():
            if field not in source_to_target.values() and field not in defaults:
                defaults[field] = value
        
        if defaults:
            print(f"[Migrate] Defaults for {table_name}: {defaults}")
        
        # Ensure x_legacy_id column exists (only for tables with 'id' column, not M2M)
        has_id_column = False
        try:
            # Check if table has an 'id' column
            id_check = await target_db.fetch(
                """
                SELECT 1 FROM information_schema.columns 
                WHERE table_name = $1 AND column_name = 'id'
                """,
                mapping.target_table
            )
            has_id_column = len(id_check) > 0
            
            if has_id_column:
                await target_db.execute(
                    f'ALTER TABLE "{mapping.target_table}" ADD COLUMN IF NOT EXISTS x_legacy_id INTEGER'
                )
        except Exception:
            pass
        
        # Run migration using service
        service = MigrationService()
        stats = await service.migrate_table(
            source_db=source_db,
            target_db=target_db,
            source_table=mapping.source_table,
            target_table=mapping.target_table,
            column_mapping=source_to_target,
            defaults=defaults,
            id_mapping=mapping.id_mapping or {},
            matching_columns=mapping.matching_columns or [],
            update_existing=True,  # Always update existing for now
            dry_run=dry_run,
            source_version=project.source_version,
            target_version=project.target_version
        )
        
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
            source_rows=stats.source_count,
            migrated_rows=stats.inserted + stats.updated,
            status='complete' if not stats.errors else 'error',
            error_message='; '.join(stats.errors[:5]) if stats.errors else None
        )
        db.add(log)
        await db.commit()
        
        return {
            'success': True,
            'dry_run': dry_run,
            'auto_mapped': not col_mappings,
            'mapped_columns': len(source_to_target),
            'elapsed_seconds': elapsed,
            'source_count': stats.source_count,
            'target_before': stats.target_before_count,
            'target_after': stats.target_after_count,
            'to_insert': stats.to_insert,
            'to_update': stats.to_update,
            'inserted': stats.inserted,
            'updated': stats.updated,
            'skipped': stats.skipped,
            'matched_by_criteria': stats.matched_by_criteria,
            'match_lookup_size': stats.match_lookup_size,
            'matching_columns': mapping.matching_columns,
            'errors': stats.errors[:10]
        }
        
    except Exception as e:
        import traceback
        return {'error': str(e), 'traceback': traceback.format_exc()}


@router.get("/tables/{table_name}/suggest-rule")
async def suggest_matching_rule(
    table_name: str,
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Suggest a matching rule from the library for this table."""
    from defaults_library.matching_rules import library
    
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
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
            ColumnMapping.table_mapping_id == mapping.id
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


@router.post("/tables/{table_name}/apply-rule")
async def apply_matching_rule(
    table_name: str,
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Apply the best matching rule from library to this table."""
    from defaults_library.matching_rules import library
    
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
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


@router.post("/tables/{table_name}/fetch-odoo-defaults")
async def fetch_odoo_defaults(
    table_name: str,
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """
    Fetch default values from target Odoo instance.
    Returns defaults for fields and warns about required fields without defaults.
    """
    from src.services.odoo_defaults import OdooDefaultsService
    from src.models.project import Project
    
    # Get project with Odoo credentials
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Check if Odoo credentials are configured
    if not project.target_odoo_url:
        return {
            "error": "Target Odoo URL not configured. Add Odoo credentials in project settings."
        }
    
    # Get mapping
    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    
    try:
        # Connect to Odoo
        odoo = OdooDefaultsService(
            url=project.target_odoo_url,
            db=project.target_odoo_db or project.target_db,
            username=project.target_odoo_user or "admin",
            password=project.target_odoo_password or ""
        )
        
        # Get model name from table name (Odoo uses . instead of _)
        model_name = table_name.replace('_', '.')
        
        # Fetch defaults
        defaults = odoo.get_field_defaults(model_name)
        required_no_default = odoo.get_required_fields_without_defaults(model_name)
        
        # Apply defaults to column mappings
        result = await db.execute(
            select(ColumnMapping).where(
                ColumnMapping.table_mapping_id == mapping.id
            )
        )
        col_mappings = result.scalars().all()
        
        applied = 0
        for col in col_mappings:
            # Convert column name format (account_type -> account_type, same in Odoo)
            odoo_field = col.target_column
            
            if odoo_field in defaults and not col.default_value and not col.source_column:
                col.default_value = str(defaults[odoo_field])
                applied += 1
        
        await db.commit()
        
        return {
            "success": True,
            "model": model_name,
            "defaults_found": len(defaults),
            "defaults_applied": applied,
            "defaults": defaults,
            "required_no_default": required_no_default,
            "warning": f"{len(required_no_default)} required fields have no defaults - these MUST be mapped!" if required_no_default else None
        }
        
    except Exception as e:
        return {"error": str(e)}


# Transformation API endpoints

@router.get("/transformations/available")
async def get_available_transformations(
    source_version: str,
    target_version: str
):
    """Get list of available transformations for a version pair."""
    from src.transformations.ui_helper import get_transformations_for_project
    
    transformations = get_transformations_for_project(source_version, target_version)
    return {
        "source_version": source_version,
        "target_version": target_version,
        "transformations": transformations
    }


@router.get("/tables/{table_name}/transformation-info")
async def get_transformation_info(
    table_name: str,
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Get transformation info for a specific table."""
    from src.transformations.ui_helper import get_field_transformation_info
    
    # Get project
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Get transformation info
    field_info = get_field_transformation_info(
        project.source_version,
        project.target_version,
        table_name
    )
    
    # Check if transformation exists
    from src.transformations.registry import get_registry
    registry = get_registry()
    has_transform = registry.has_transformation(
        project.source_version,
        project.target_version,
        table_name
    )
    
    return {
        "table": table_name,
        "source_version": project.source_version,
        "target_version": project.target_version,
        "has_transformation": has_transform,
        "field_transformations": field_info
    }


@router.post("/tables/{table_name}/preview-transformation")
async def preview_transformation(
    table_name: str,
    project_id: int,
    sample_data: dict,
    db: AsyncSession = Depends(get_db)
):
    """Preview transformation on sample data."""
    from src.transformations.ui_helper import preview_transformation
    
    # Get project
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Preview transformation
    result = preview_transformation(
        project.source_version,
        project.target_version,
        table_name,
        sample_data
    )
    
    if result is None:
        return {"message": "No transformation available for this table"}
    
    return result


# FK Remapping endpoints

@router.post("/tables/{table_name}/remap-fks")
async def remap_foreign_keys(
    table_name: str,
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """
    Remap foreign keys after migrating a parent table.
    
    After migrating account_account, call this to update account_id
    references in account_move_line, etc.
    """
    from src.services.fk_remapper import remap_after_migration
    from src.services.database import DatabaseService
    
    # Get project
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    try:
        # Connect to target database
        target_conn = (
            f"postgresql://{project.target_user}:{project.target_password}"
            f"@{project.target_host}:{project.target_port}/{project.target_db}"
        )
        
        target_db = DatabaseService(target_conn)
        await target_db.connect()
        
        # Perform FK remapping
        results = await remap_after_migration(target_db, table_name)
        
        await target_db.disconnect()
        
        # Calculate totals
        total_updated = sum(r.get('updated', 0) for r in results.values() if isinstance(r, dict))
        total_errors = [err for r in results.values() if isinstance(r, dict) for err in r.get('errors', [])]
        
        return {
            "success": True,
            "parent_table": table_name,
            "results": results,
            "total_updated": total_updated,
            "total_errors": len(total_errors),
            "errors": total_errors[:10]
        }
        
    except Exception as e:
        return {"error": str(e)}


@router.get("/tables/{table_name}/fk-references")
async def get_fk_references(
    table_name: str,
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Get list of tables that reference this table via foreign keys."""
    from src.services.database import DatabaseService
    
    # Get project
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    try:
        # Connect to target database
        target_conn = (
            f"postgresql://{project.target_user}:{project.target_password}"
            f"@{project.target_host}:{project.target_port}/{project.target_db}"
        )
        
        target_db = DatabaseService(target_conn)
        await target_db.connect()
        
        # Find all FKs pointing to this table
        fk_rows = await target_db.fetch(
            """
            SELECT
                tc.table_name as child_table,
                kcu.column_name as fk_column,
                ccu.table_name as parent_table
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
                ON tc.constraint_name = kcu.constraint_name
            JOIN information_schema.constraint_column_usage AS ccu
                ON ccu.constraint_name = tc.constraint_name
            WHERE tc.constraint_type = 'FOREIGN KEY'
            AND ccu.table_name = $1
            ORDER BY tc.table_name, kcu.column_name
            """,
            table_name
        )
        
        await target_db.disconnect()
        
        return {
            "parent_table": table_name,
            "referencing_tables": [
                {
                    "table": row["child_table"],
                    "column": row["fk_column"]
                }
                for row in fk_rows
            ],
            "count": len(fk_rows)
        }
        
    except Exception as e:
        return {"error": str(e)}
