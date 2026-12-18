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
            
            is_new = target_name not in existing
            if is_new:
                col_map = ColumnMapping(
                    table_mapping_id=mapping.id,
                    target_column=target_name
                )
                db.add(col_map)
            else:
                col_map = existing[target_name]

            # Store target column metadata
            col_map.is_nullable = tcol.get("is_nullable", True)
            col_map.data_type = tcol.get("data_type", "unknown")

            # Auto-match by name, but never overwrite a decision the operator made.
            # Re-syncing used to reset skip on every column: un-skip a column, give it a
            # default, press Refresh from Database, and it was silently skipped again -
            # the mapping on screen no longer matched the one that would run.
            if is_new:
                col_map.source_column = target_name if target_name in source_cols else None
                col_map.skip = target_name not in source_cols
            elif not col_map.source_column and not col_map.default_value:
                # Untouched by the operator: keep following the schema, which may have
                # gained the matching column since the last sync.
                col_map.source_column = target_name if target_name in source_cols else None
                col_map.skip = target_name not in source_cols

            mapped += 1
        
        await db.commit()
        return {"mapped": mapped}
        
    except Exception as e:
        return {"error": str(e)}


# ID Shuffle endpoints (Legacy migration approach)

@router.post("/projects/{project_id}/prepare-database")
async def prepare_database(
    project_id: int,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """
    Prepare the target database for migration.

    Adds the x_legacy_id tracking column (left NULL - it is stamped only when a
    source row is actually written) and reports the FK-safe migration order.

    Note: this no longer shuffles ids. Primary keys are project-specific and the
    target already holds the template's rows, so source ids cannot be reserved.
    Migrated rows get fresh ids, record their origin in x_legacy_id, and their
    children's FK columns are rewritten from that map after each parent lands.
    """
    from src.services.migration import PrepareDatabaseService
    from src.services.fk_graph import fetch_foreign_keys, migration_order
    from src.services.database import DatabaseService

    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Tables the operator intends to migrate.
    result_mappings = await db.execute(
        select(TableMapping.target_table)
        .where(
            TableMapping.project_id == project_id,
            TableMapping.skip == False,
            TableMapping.source_table != None,
            TableMapping.source_table != '',
        )
    )
    eligible = [row.target_table for row in result_mappings.all()]

    if not eligible:
        return {
            "error": "No tables eligible for migration",
            "message": "Tables must be (1) not skipped and (2) have a source table mapped.",
        }

    if not dry_run and project.is_prepared:
        return {
            "warning": "Database was already prepared!",
            "prepared_at": project.prepared_at.isoformat() if project.prepared_at else None,
            "prepared_tables": project.prepared_tables_count,
            "message": "Preparing again is safe but unnecessary. Reset first to force.",
            "can_proceed": False,
        }

    target_conn = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    target_db = DatabaseService(target_conn)

    try:
        await target_db.connect()

        fks = await fetch_foreign_keys(target_db)
        order, cycles = migration_order(fks, tables=set(eligible))

        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "tables_to_prepare": len(eligible),
                "migration_order": order,
                "circular_dependencies": cycles,
                "message": "Dry run - no changes written.",
            }

        # Superuser on the target is required: this ALTERs every table.
        prep = PrepareDatabaseService(
            project,
            superuser=project.pg_superuser or project.target_user,
            superpass=project.pg_superpass or project.target_password,
        )
        await prep.create_legacy_id_columns()

        project.is_prepared = True
        project.prepared_at = datetime.now()
        project.prepared_tables_count = len(eligible)
        await db.commit()

        return {
            "success": True,
            "dry_run": False,
            "tables_prepared": len(eligible),
            "migration_order": order,
            "circular_dependencies": cycles,
            "prepared_at": project.prepared_at.isoformat(),
            "message": (
                "x_legacy_id tracking ready. Migrate tables in the order given; "
                "FKs are remapped from each parent's x_legacy_id map."
                + (
                    f" {len(cycles)} circular FK group(s) need a second remap pass "
                    "once all their tables are loaded."
                    if cycles else ""
                )
            ),
        }

    except Exception as e:
        import traceback
        return {"error": str(e), "traceback": traceback.format_exc()}
    finally:
        try:
            await target_db.disconnect()
        except Exception:
            pass


@router.get("/projects/{project_id}/migration-order")
async def get_migration_order(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """The FK-safe order to migrate this project's tables, from the target catalog."""
    from src.services.fk_graph import fetch_foreign_keys, migration_order
    from src.services.database import DatabaseService

    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    result_mappings = await db.execute(
        select(TableMapping.target_table)
        .where(
            TableMapping.project_id == project_id,
            TableMapping.skip == False,
            TableMapping.source_table != None,
            TableMapping.source_table != '',
        )
    )
    eligible = {row.target_table for row in result_mappings.all()}
    if not eligible:
        return {"migration_order": [], "circular_dependencies": []}

    target_conn = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    target_db = DatabaseService(target_conn)
    try:
        await target_db.connect()
        fks = await fetch_foreign_keys(target_db)
        order, cycles = migration_order(fks, tables=eligible)
        return {"migration_order": order, "circular_dependencies": cycles}
    except Exception as e:
        return {"error": str(e)}
    finally:
        try:
            await target_db.disconnect()
        except Exception:
            pass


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


@router.post("/projects/{project_id}/skip-system-tables")
async def skip_system_tables(
    project_id: int,
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db),
):
    """Mark Odoo's own furniture as skipped, leaving the client's data mapped.

    The target came from a fresh template, so the framework's tables - registry,
    views, actions, module list, test fixtures, transient wizards - are already
    correct there and must not be overwritten with the source's versions.

    Conservative by design: only tables `system_tables.classify` recognises are
    touched, tables already skipped are left alone, and `dry_run=true` returns the
    verdicts without writing. See `src/services/system_tables.py` for the rules and
    the reason attached to each table.
    """
    from src.services.system_tables import classify

    result = await db.execute(
        select(TableMapping).where(TableMapping.project_id == project_id)
    )
    mappings = result.scalars().all()
    if not mappings:
        return {
            "error": "No table mappings for this project",
            "message": "Run Map Sync Tables first",
        }

    # Wizards (transient models) and their link tables, from the target's own catalog -
    # by Odoo's definition rather than by name, so custom modules' wizards are caught.
    from src.models.project import Project
    from src.services.database import DatabaseService
    from src.services.system_tables import wizard_tables

    project = (await db.execute(select(Project).where(Project.id == project_id))).scalar_one()
    target = DatabaseService(
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    try:
        await target.connect()
        wizards = await wizard_tables(target)
    except Exception as e:  # noqa: BLE001 - say so; do not silently skip the rule
        return {"error": f"Cannot read the target's catalog for wizard tables: {e}"}
    finally:
        await target.disconnect()

    decided = []
    for mapping in mappings:
        if mapping.skip:
            continue
        if mapping.target_table in wizards:
            reason = wizards[mapping.target_table]
        else:
            verdict = classify(mapping.target_table)
            if not verdict.skip:
                continue
            reason = verdict.reason
        decided.append({"table": mapping.target_table, "reason": reason})
        if not dry_run:
            mapping.skip = True

    if not dry_run and decided:
        await db.commit()

    kept = len(mappings) - sum(1 for m in mappings if m.skip) - (
        len(decided) if dry_run else 0
    )
    return {
        "dry_run": dry_run,
        "skipped": len(decided),
        "still_mapped": kept,
        "total": len(mappings),
        "tables": decided,
    }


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
        # Choosing a source column is the operator saying "fill this one". Every column
        # with no same-named source starts out skipped, which is precisely the set that
        # needs a hand-picked source - leaving skip set would have accepted the choice,
        # shown it, and quietly left the column out of the migration.
        if col.source_column:
            col.skip = False
    if data.default is not None:
        col.default_value = data.default if data.default else None
        if col.default_value:
            col.skip = False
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
    remember: bool = True,
    db: AsyncSession = Depends(get_db)
):
    """Save matching columns for ID mapping, and remember them for next time.

    `TableMapping.matching_columns` is per project, so choosing "match res_users by
    login" here would otherwise have to be chosen again in every other project. With
    `remember` (the default) the choice is also written to the global matching-rule
    library, keyed on the table name, so auto-map pre-fills it from then on. Pass
    `remember=false` for a one-off that should not become the standing rule.
    """
    from defaults_library.matching_rules import library, MatchingRule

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

    remembered = False
    if remember and data.matching_columns:
        library.add_rule(MatchingRule(
            table_pattern=mapping.target_table,
            columns=data.matching_columns,
            description=(
                f"Match {mapping.target_table} by "
                f"{' + '.join(data.matching_columns)}"
            ),
            priority=100,
        ))
        remembered = True

    return {"matching_columns": mapping.matching_columns, "remembered": remembered}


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
    """Migrate one table.

    Shares migrate_mapped_table with the full run (see migration_runner), so a
    table migrated on its own and the same table migrated as part of "Start
    Migration" go through identical logic.

    Note this does NOT remap foreign keys - the children of this table will still
    hold source ids until a full run's repair phase, or an explicit remap-fks.
    """
    from src.services.database import DatabaseService
    from src.services.table_migrator import migrate_mapped_table

    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id
        )
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")

    result = await db.execute(select(Project).where(Project.id == mapping.project_id))
    project = result.scalar_one()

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

    try:
        await source_db.connect()
        await target_db.connect()
    except Exception as e:
        try:
            await source_db.disconnect()
            await target_db.disconnect()
        except Exception:
            pass
        return {"error": f"Could not connect: {e}"}

    try:
        if dry_run:
            res = await migrate_mapped_table(
                db, project, mapping, source_db, target_db, dry_run=True
            )
        else:
            # One table, one transaction: written completely or not at all.
            from src.services.database import RollbackRequested
            try:
                async with target_db.atomic() as tx:
                    res = await migrate_mapped_table(
                        db, project, mapping, source_db, tx, dry_run=False
                    )
                    if not res.ok and not res.skipped_reason:
                        raise RollbackRequested()
            except RollbackRequested:
                res.warnings.append("rolled back: nothing of this table was kept")
    finally:
        await source_db.disconnect()
        await target_db.disconnect()

    if res.skipped_reason:
        return {"error": f"Table skipped: {res.skipped_reason}"}

    return {
        "success": res.ok,
        "dry_run": dry_run,
        "auto_mapped": res.auto_mapped,
        "mapped_columns": res.mapped_columns,
        "elapsed_seconds": round(res.elapsed, 2),
        "source_count": res.source_count,
        "inserted": res.inserted,
        "updated": res.updated,
        "duplicates_detected": res.duplicates_detected,
        "matching_columns": mapping.matching_columns,
        "errors": res.errors[:10],
        # A table that migrated with a column dropped or a value adjusted is not a
        # failure, but the operator has to be told - a silent gap reads as success.
        "warnings": res.warnings[:10],
    }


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
    
    # Version knowledge first, then the library - and only criteria whose columns the
    # target actually has. Same function Auto-map uses, so the two cannot disagree.
    from src.models.project import Project
    from src.services.criteria_suggestion import suggest_criteria

    project = (await db.execute(select(Project).where(Project.id == project_id))).scalar_one_or_none()
    cols = (await db.execute(
        select(ColumnMapping.target_column).where(ColumnMapping.table_mapping_id == mapping.id)
    )).scalars().all()
    best = suggest_criteria(
        project.source_version if project else None,
        project.target_version if project else None,
        mapping.target_table,
        cols,
    )
    if best:
        return {
            "found": True,
            "rule": {
                "table_pattern": mapping.target_table,
                "columns": best["columns"],
                "description": best["description"],
            },
            "source": best["source"],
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


@router.get("/projects/{project_id}/verify")
async def verify_migration(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Check that every row the source has arrived in the target.

    Read-only arithmetic on both databases: source row count against the number of
    distinct x_legacy_id stamps in the target. A run reporting "inserted 3678" says
    nothing about whether the right rows are there; this does.
    """
    from src.services.database import DatabaseService
    from src.services.verify import VerifyReport, verify_table

    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(TableMapping).where(
            TableMapping.project_id == project_id,
            TableMapping.skip == False,  # noqa: E712
            TableMapping.source_table != None,  # noqa: E711
            TableMapping.source_table != "",
        )
    )
    mappings = result.scalars().all()
    if not mappings:
        return {"error": "No tables are mapped to a source table"}

    source = DatabaseService(
        f"postgresql://{project.source_user}:{project.source_password}"
        f"@{project.source_host}:{project.source_port}/{project.source_db}"
    )
    target = DatabaseService(
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    try:
        await source.connect()
    except Exception as e:
        return {"error": f"Cannot connect to source database: {e}"}
    try:
        await target.connect()
    except Exception as e:
        await source.disconnect()
        return {"error": f"Cannot connect to target database: {e}"}

    report = VerifyReport()
    try:
        for mapping in mappings:
            report.checked.append(
                await verify_table(
                    source, target, mapping.target_table, mapping.source_table
                )
            )
    finally:
        await source.disconnect()
        await target.disconnect()

    return report.to_dict()


@router.get("/projects/{project_id}/verify-references")
async def verify_migration_references(
    project_id: int,
    table: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """Check that migrated rows still point at the same records, by natural key.

    Row counts prove the rows arrived; they say nothing about what the foreign keys
    mean. A parent table that is never migrated keeps whatever ids the new version
    ships, and those are not stable - so the comparison is made on the parent's own
    `code`/`name`, not on the id. Read-only.

    `table` limits the check to one table; without it every mapped table is checked.
    """
    from src.services.database import DatabaseService
    from src.services.verify_refs import summarise, verify_table_references

    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    conditions = [
        TableMapping.project_id == project_id,
        TableMapping.skip == False,  # noqa: E712
        TableMapping.source_table != None,  # noqa: E711
        TableMapping.source_table != "",
    ]
    if table:
        conditions.append(TableMapping.target_table == table)
    result = await db.execute(select(TableMapping).where(*conditions))
    mappings = result.scalars().all()
    if not mappings:
        return {"error": "No tables are mapped to a source table"}

    source = DatabaseService(
        f"postgresql://{project.source_user}:{project.source_password}"
        f"@{project.source_host}:{project.source_port}/{project.source_db}"
    )
    target = DatabaseService(
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    try:
        await source.connect()
    except Exception as e:
        return {"error": f"Cannot connect to source database: {e}"}
    try:
        await target.connect()
    except Exception as e:
        await source.disconnect()
        return {"error": f"Cannot connect to target database: {e}"}

    verdicts = []
    try:
        for mapping in mappings:
            verdicts += await verify_table_references(source, target, mapping.target_table)
    finally:
        await source.disconnect()
        await target.disconnect()

    return summarise(verdicts)


@router.post("/projects/{project_id}/fetch-defaults")
async def fetch_defaults_for_project(
    project_id: int,
    use_odoo: bool = True,
    db: AsyncSession = Depends(get_db)
):
    """Fill defaults for every mapped table in one pass.

    The per-table endpoint is fine for one table and hopeless for two hundred: it
    reopens the target and re-walks the Odoo source each time. This opens the target
    once and reads the source tree once for all the models involved.

    Skipped tables are left alone - they are not being migrated.
    """
    from src.services.database import DatabaseService
    from src.services.schema_defaults import (
        fetch_required_without_default, fetch_schema_defaults,
    )
    from src.services.source_defaults import (
        find_defaults_for_models, model_from_table, split_paths,
    )

    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(TableMapping).where(
            TableMapping.project_id == project_id,
            TableMapping.skip == False,  # noqa: E712
            # A table with no source is not migrated, so its defaults do not matter
            # and its NOT NULL columns are not "missing" anything.
            TableMapping.source_table.isnot(None),
        )
    )
    mappings = result.scalars().all()
    if not mappings:
        return {"error": "No tables to work on", "message": "Map tables first"}

    # One walk of the source tree for every model at once.
    source_defaults = {}
    source_warning = None
    from src.services.source_defaults import source_paths
    paths = source_paths(project)
    if paths:
        import asyncio

        models = [model_from_table(m.target_table) for m in mappings]
        try:
            source_defaults = await asyncio.to_thread(find_defaults_for_models, paths, models)
        except Exception as e:  # noqa: BLE001
            source_warning = str(e)
    else:
        source_warning = (f"No Odoo {project.target_version} source to read defaults from - "
                          "clone it (scripts: see docs/ENGINE.md, Field defaults) or set the "
                          "project's Odoo source path")

    target = DatabaseService(
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    try:
        await target.connect()
    except Exception as e:
        return {"error": f"Cannot connect to target database: {e}"}

    from src.services.related_fields import related_definitions

    tables_touched = 0
    applied_total = 0
    still_missing = []
    odoo_defaults_by_table = {}
    odoo_warning = None
    odoo_errors = {}
    try:
        # Real model names from the target's catalog: guessing dots from underscores
        # breaks on any model whose name itself contains an underscore.
        table_model = {
            r["t"]: r["model"] for r in await target.fetch(
                "SELECT translate(model, '.', '_') AS t, model FROM ir_model"
            )
        }

        # The target version's Odoo itself answers first: every default it would put on a
        # new record, computed ones and custom modules' included. Through `odoo shell` in
        # its dev container (services/odoo_shell.py): superuser, read-only, no login -
        # RPC restrictions (OCA rpc_helper) do not apply. XML-RPC is the fallback.
        from src.services import odoo_shell
        container = await odoo_shell.available(project.target_version) if use_odoo else None
        if container:
            wanted = {
                m.target_table: table_model.get(m.target_table) or model_from_table(m.target_table)
                for m in mappings
            }
            try:
                answer = await odoo_shell.field_defaults(
                    container, project.target_db, list(set(wanted.values())))
                by_model = answer.get("defaults", {})
                odoo_defaults_by_table = {t: by_model.get(mdl, {}) for t, mdl in wanted.items()
                                          if by_model.get(mdl)}
                odoo_errors = {t: answer["errors"][mdl] for t, mdl in wanted.items()
                               if mdl in answer.get("errors", {})}
            except Exception as e:  # noqa: BLE001 - say so, carry on with the others
                odoo_warning = f"Odoo in {container} did not answer: {e}"
        elif use_odoo and project.target_odoo_url:
            import asyncio
            from src.services.odoo_defaults import OdooDefaultsService

            wanted = {
                m.target_table: table_model.get(m.target_table) or model_from_table(m.target_table)
                for m in mappings
            }

            def ask_odoo():
                svc = OdooDefaultsService(
                    url=project.target_odoo_url,
                    db=project.target_odoo_db or project.target_db,
                    username=project.target_odoo_user or "admin",
                    password=project.target_odoo_password or "",
                )
                answers, errors = {}, {}
                for table, model in wanted.items():
                    try:
                        answers[table] = svc.get_field_defaults(model)
                    except Exception as e:  # noqa: BLE001 - per model, reported below
                        errors[table] = str(e)
                return answers, errors

            try:
                odoo_defaults_by_table, odoo_errors = await asyncio.to_thread(ask_odoo)
            except Exception as e:  # noqa: BLE001 - login/URL failure: say so, carry on
                odoo_warning = f"Live Odoo did not answer: {e}"
        elif use_odoo:
            odoo_warning = (f"No Odoo to ask: container {odoo_shell.container_for(project.target_version)} "
                            "is not running and no live Odoo URL is set on the project")

        for mapping in mappings:
            defaults = await fetch_schema_defaults(target, mapping.target_table)
            # Odoo's value wins over the schema's: it is what Odoo itself would write.
            defaults.update(odoo_defaults_by_table.get(mapping.target_table, {}))
            model = table_model.get(mapping.target_table) or model_from_table(mapping.target_table)
            for field, value in source_defaults.get(model, {}).items():
                defaults.setdefault(field, value)

            required = await fetch_required_without_default(target, mapping.target_table)
            related = await related_definitions(target, mapping.target_table)

            result = await db.execute(
                select(ColumnMapping).where(ColumnMapping.table_mapping_id == mapping.id)
            )
            cols = result.scalars().all()
            for col in cols:
                # 'False' was once stored for a selection's default=False (= no value);
                # on anything but a boolean it is text that breaks checks. Cleared.
                if col.default_value == "False" and (col.data_type or "") != "boolean":
                    col.default_value = None
            if defaults:
                applied_here = 0
                for col in cols:
                    # A mapped column gets one too when the target requires it: the engine
                    # uses a default only where the source value is empty, and an old
                    # version often left a now-required column empty (v10 project stages
                    # without legend_blocked, resources without calendar_id).
                    if (col.target_column in defaults
                            and not col.default_value
                            and (not col.source_column or col.target_column in required)):
                        col.default_value = str(defaults[col.target_column])
                        applied_here += 1
                if applied_here:
                    tables_touched += 1
                    applied_total += applied_here

            # Report only what is still unanswered after everything was applied: a
            # column mapped from the source, given a default, or filled through a
            # related path is answered. Counting those made nearly every table look
            # broken and hid the few that really are.
            answered = {
                c.target_column for c in cols
                if (c.source_column and not c.skip) or c.default_value
            }
            unanswered = [
                c for c in required
                if c not in defaults and c not in answered and c not in related
            ]
            if unanswered:
                still_missing.append(
                    {"table": mapping.target_table, "columns": unanswered}
                )
    finally:
        await target.disconnect()

    await db.commit()

    return {
        "success": True,
        "tables_examined": len(mappings),
        "tables_updated": tables_touched,
        "defaults_applied": applied_total,
        "models_answered_by_source": len(source_defaults),
        "models_answered_by_odoo": len(odoo_defaults_by_table),
        "odoo_warning": odoo_warning,
        "odoo_errors": dict(list(odoo_errors.items())[:10]),
        "source_warning": source_warning,
        "still_missing": still_missing,
    }


@router.post("/tables/{table_name}/fetch-defaults")
async def fetch_defaults(
    table_name: str,
    project_id: int,
    use_odoo: bool = True,
    db: AsyncSession = Depends(get_db)
):
    """Fill in field defaults, cheapest and most reliable source first.

    1. The target database's own DDL (`information_schema.columns.column_default`).
       Exact, needs no credentials, works offline, and cannot disagree with the target
       because it comes from it.
    2. A running Odoo via XML-RPC `default_get`, for the defaults Odoo computes in
       Python and which therefore never reach the DDL. Optional: if it is not
       configured, or refuses the call, the schema defaults still apply and the reason
       is reported as a warning rather than failing the request.

    Only fills gaps - a default already set, or a column with a source column mapped,
    is left alone.
    """
    from src.services.database import DatabaseService
    from src.services.schema_defaults import (
        fetch_required_without_default,
        fetch_schema_defaults,
    )

    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(TableMapping).where(
            TableMapping.target_table == table_name,
            TableMapping.project_id == project_id,
        )
    )
    mapping = result.scalar_one_or_none()
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")

    target = DatabaseService(
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port}/{project.target_db}"
    )
    try:
        await target.connect()
    except Exception as e:
        return {"error": f"Cannot connect to target database: {e}"}

    try:
        defaults = await fetch_schema_defaults(target, table_name)
        from_schema = set(defaults)
        required_no_default = await fetch_required_without_default(target, table_name)
    finally:
        await target.disconnect()

    # Layer Odoo on top. Its values win where both know a column: Odoo's is what the
    # ORM would actually write.
    odoo_warning = None
    from_odoo = set()
    if use_odoo and project.target_odoo_url:
        import asyncio

        from src.services.odoo_defaults import OdooDefaultsService

        model_name = table_name.replace("_", ".")

        def ask_odoo():
            svc = OdooDefaultsService(
                url=project.target_odoo_url,
                db=project.target_odoo_db or project.target_db,
                username=project.target_odoo_user or "admin",
                password=project.target_odoo_password or "",
            )
            return svc.get_field_defaults(model_name)

        try:
            odoo_defaults = await asyncio.to_thread(ask_odoo)
            from_odoo = set(odoo_defaults)
            defaults.update(odoo_defaults)
        except Exception as e:  # noqa: BLE001 - degrade to schema-only, but say so
            odoo_warning = str(e)
    elif use_odoo:
        odoo_warning = "No live Odoo configured - schema defaults only"

    # Source #3: the target version's own code. The only source that answers when the
    # schema declares nothing and the ORM cannot be reached - which is the common case
    # for business models, since Odoo keeps their defaults in Python.
    from_source = set()
    source_warning = None
    from src.services.source_defaults import source_paths
    paths = source_paths(project)
    if paths:
        import asyncio

        from src.services.source_defaults import find_model_defaults, model_from_table

        model_name = model_from_table(table_name)
        try:
            # Walking an addons tree is blocking file I/O, not a coroutine.
            found = await asyncio.to_thread(find_model_defaults, paths, model_name)
            from_source = set(found) - set(defaults)
            for field, value in found.items():
                defaults.setdefault(field, value)
        except Exception as e:  # noqa: BLE001 - a bad path must not fail the request
            source_warning = str(e)
    else:
        source_warning = "No target Odoo code path configured (project settings)"

    result = await db.execute(
        select(ColumnMapping).where(ColumnMapping.table_mapping_id == mapping.id)
    )
    applied = 0
    for col in result.scalars().all():
        if col.target_column in defaults and not col.default_value and not col.source_column:
            col.default_value = str(defaults[col.target_column])
            applied += 1
    await db.commit()

    return {
        "success": True,
        "table": table_name,
        "defaults_found": len(defaults),
        "defaults_applied": applied,
        "from_schema": sorted(from_schema),
        "from_odoo": sorted(from_odoo - from_schema),
        "from_source": sorted(from_source),
        "source_warning": source_warning,
        "defaults": defaults,
        "required_no_default": required_no_default,
        "odoo_warning": odoo_warning,
        "warning": (
            f"{len(required_no_default)} column(s) are NOT NULL with no default - "
            "they must be mapped or given a default"
        ) if required_no_default else None,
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
