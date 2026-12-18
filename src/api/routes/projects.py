"""Project API routes."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_db
from src.repositories.project import ProjectRepository
from src.schemas.project import ProjectCreate, ProjectUpdate, ProjectResponse, ProjectList
from src.services.database import ProjectDatabaseService
from src.core.config import get_settings

_PLAIN_COLUMN = __import__("re").compile(r"^[a-z_][a-z0-9_]*$")


def stale_source_column(source_column, source_names) -> bool:
    """A plain column name the source table no longer has (not an expression/path)."""
    return bool(source_column) and bool(_PLAIN_COLUMN.match(source_column)) \
        and source_column not in source_names

router = APIRouter()
settings = get_settings()


async def get_project_or_404(
    project_id: int,
    repo: ProjectRepository = Depends()
) -> ProjectResponse:
    """Get project or raise 404."""
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.get("/count", response_class=HTMLResponse)
async def count_projects(db: AsyncSession = Depends(get_db)):
    """Project count for the dashboard tile (HTMX loads this as a fragment).

    Must stay declared above `/{project_id}` - otherwise "count" is matched as a
    project id and fails int validation with a 422.
    """
    repo = ProjectRepository(db)
    projects = await repo.get_all()
    return HTMLResponse(content=str(len(projects)))


@router.get("")
async def list_projects(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """List all projects - returns JSON for API, HTML for HTMX."""
    repo = ProjectRepository(db)
    projects = await repo.get_all()
    
    # Check if HTMX request
    if request.headers.get("HX-Request"):
        # Return HTML for HTMX
        from fastapi.templating import Jinja2Templates
        templates = Jinja2Templates(directory=str(settings.template_dir))
        
        if not projects:
            return HTMLResponse(content='<div class="text-center text-slate-500 py-8">No projects yet. <a href="/projects/new" class="text-indigo-600">Create one</a></div>')
        
        from html import escape

        # The whole card is the link (it used to be a small "View" button), with the
        # project id up front so "project 5" is easy to find. Names are escaped.
        html = ""
        for p in projects:
            dbs = ""
            if p.source_db or p.target_db:
                dbs = (f'<span class="text-slate-400">·</span>'
                       f'<span class="font-mono text-xs text-slate-500">{escape(p.source_db or "?")}'
                       f' → {escape(p.target_db or "?")}</span>')
            desc = (f'<p class="text-sm text-slate-500 mt-0.5 truncate">{escape(p.description)}</p>'
                    if p.description else "")
            html += f'''
            <a href="/projects/{p.id}" class="group flex items-center gap-4 bg-white rounded-xl shadow-sm border border-slate-200 px-5 py-3 hover:shadow-md hover:border-indigo-300 transition">
                <span class="flex-shrink-0 w-12 h-12 rounded-lg bg-indigo-50 text-indigo-700 font-bold flex items-center justify-center">#{p.id}</span>
                <div class="min-w-0 flex-1">
                    <div class="font-semibold text-slate-900 group-hover:text-indigo-700 truncate">{escape(p.name or "")}</div>
                    {desc}
                    <div class="flex items-center gap-2 mt-1 text-sm">
                        <span class="text-slate-500">{escape(p.source_version or "")}</span>
                        <span class="text-slate-400">→</span>
                        <span class="font-medium text-green-600">{escape(p.target_version or "")}</span>
                        {dbs}
                    </div>
                </div>
                <svg class="w-5 h-5 text-slate-300 group-hover:text-indigo-500 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7"/>
                </svg>
            </a>
            '''
        return HTMLResponse(content=html)
    
    # Return JSON for API clients
    return ProjectList(
        projects=[ProjectResponse.model_validate(p) for p in projects],
        total=len(projects)
    )


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    name: str = Form(...),
    description: Optional[str] = Form(None),
    source_version: str = Form(...),
    target_version: str = Form(...),
    source_host: str = Form("localhost"),
    source_port: int = Form(5432),
    source_db: str = Form(...),
    source_user: str = Form(...),
    source_password: str = Form(""),
    target_host: str = Form("localhost"),
    target_port: int = Form(5432),
    target_db: str = Form(...),
    target_user: str = Form(...),
    target_password: str = Form(""),
    template_host: str = Form("localhost"),
    template_port: int = Form(5432),
    template_db: str = Form(...),
    template_user: str = Form(...),
    template_password: str = Form(""),
    pg_superuser: str = Form(...),
    pg_superpass: str = Form(""),
    db: AsyncSession = Depends(get_db)
):
    """Create new project from form data."""
    repo = ProjectRepository(db)
    
    data = ProjectCreate(
        name=name,
        description=description,
        source_version=source_version,
        target_version=target_version,
        source_host=source_host,
        source_port=source_port,
        source_db=source_db,
        source_user=source_user,
        source_password=source_password,
        target_host=target_host,
        target_port=target_port,
        target_db=target_db,
        target_user=target_user,
        target_password=target_password,
        template_host=template_host,
        template_port=template_port,
        template_db=template_db,
        template_user=template_user,
        template_password=template_password,
        pg_superuser=pg_superuser,
        pg_superpass=pg_superpass,
    )
    
    # Check name uniqueness
    existing = await repo.get_by_name(data.name)
    if existing:
        raise HTTPException(
            status_code=400,
            detail=f"Project with name '{data.name}' already exists"
        )
    
    project = await repo.create(data)
    return ProjectResponse.model_validate(project)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Get project by ID."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return ProjectResponse.model_validate(project)


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: int,
    data: ProjectUpdate,
    db: AsyncSession = Depends(get_db)
):
    """Update project."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    updated = await repo.update(project, data)
    return ProjectResponse.model_validate(updated)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Delete project."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    await repo.delete(project)
    return None


@router.get("/{project_id}/test-connections")
async def test_connections(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Test all database connections."""
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    db_service = ProjectDatabaseService(project)
    
    results = {
        "source": {"success": False, "error": None},
        "target": {"success": False, "error": None},
        "template": {"success": False, "error": None}
    }
    
    try:
        conn_results = await db_service.connect_all()
        await db_service.disconnect_all()
        
        results["source"] = {"success": conn_results["source"][0], "error": conn_results["source"][1]}
        results["target"] = {"success": conn_results["target"][0], "error": conn_results["target"][1]}
        if "template" in conn_results:
            results["template"] = {"success": conn_results["template"][0], "error": conn_results["template"][1]}
    except Exception as e:
        # Return partial results with error info
        results["error"] = str(e)
    
    return results


@router.get("/{project_id}/test-odoo")
async def test_odoo_connection(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Authenticate against the configured live Odoo and report what answered.

    Separate from `test-connections`, which tests Postgres. This one exists so a
    typo in the URL or login is found on the settings page rather than at the moment
    someone asks for field defaults.
    """
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    if not project.target_odoo_url:
        return {"connected": False, "error": "No Odoo URL configured"}

    from src.services.odoo_defaults import OdooDefaultsService
    import asyncio

    database = project.target_odoo_db or project.target_db
    login = project.target_odoo_user or "admin"

    def connect():
        # xmlrpc is blocking; keep it off the event loop.
        svc = OdooDefaultsService(
            url=project.target_odoo_url,
            db=database,
            username=login,
            password=project.target_odoo_password or "",
        )
        return svc.uid

    try:
        uid = await asyncio.to_thread(connect)
    except Exception as e:  # noqa: BLE001 - report, do not 500 a settings page
        return {"connected": False, "error": str(e), "database": database, "login": login}

    # Authenticating proves nothing: an access-restriction module can refuse every
    # call afterwards, so a green tick here would be a lie. Make one real call.
    from src.services.odoo_access import is_rpc_refusal

    def probe():
        svc = OdooDefaultsService(
            url=project.target_odoo_url, db=database, username=login,
            password=project.target_odoo_password or "",
        )
        return svc.get_field_defaults("res.partner")

    try:
        await asyncio.to_thread(probe)
        return {
            "connected": True, "uid": uid, "database": database, "login": login,
            "can_read_defaults": True,
        }
    except Exception as e:  # noqa: BLE001
        message = str(e)
        result = {
            "connected": True, "uid": uid, "database": database, "login": login,
            "can_read_defaults": False, "error": message,
        }
        if is_rpc_refusal(message):
            result["guidance"] = await diagnose_rpc(project, database)
        return result


async def diagnose_rpc(project, database: str):
    """Why RPC is refused, read from the Odoo database rather than over RPC.

    Only possible when the tool already holds Postgres credentials for the database
    Odoo is being asked about - normally the template or the target.
    """
    from src.services.database import DatabaseService
    from src.services.odoo_access import diagnose

    if database == project.template_db:
        user, password, host, port = (
            project.template_user, project.template_password,
            project.template_host, project.template_port,
        )
    elif database == project.target_db:
        user, password, host, port = (
            project.target_user, project.target_password,
            project.target_host, project.target_port,
        )
    else:
        return {"steps": [
            f"No Postgres credentials are stored for '{database}', so the reason "
            "cannot be looked up. Field defaults still work from the target's schema "
            "and Odoo's source."
        ]}

    svc = DatabaseService(f"postgresql://{user}:{password}@{host}:{port}/{database}")
    try:
        await svc.connect()
    except Exception as e:  # noqa: BLE001
        return {"steps": [f"Could not open '{database}' to diagnose: {e}"]}
    try:
        return await diagnose(svc, project.target_odoo_user or "admin")
    finally:
        await svc.disconnect()


@router.get("/{project_id}/odoo-report")
async def odoo_report(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Read-only report on the source and target: modules, size, tables, rows.

    The question this answers is "can the target actually hold the source's data" -
    a module installed in the source and missing from the target has nowhere to put
    its tables, and that is far easier to read here than to infer from an unmapped
    table three stages later. Nothing is written; no Odoo needs to be running.
    """
    from src.services.database import DatabaseService
    from src.services import odoo_report as report

    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    async def look_at(user, password, host, port, database, label, version):
        svc = DatabaseService(
            f"postgresql://{user}:{password}@{host}:{port}/{database}"
        )
        try:
            await svc.connect()
        except Exception as e:
            return {
                "label": label, "version": version, "database": database,
                "error": f"Cannot connect: {e}", "modules": [], "module_count": 0,
                "tables": 0, "size": None, "total_rows": 0, "biggest_tables": [],
            }
        try:
            summary = await report.summarise(svc, label, version)
            summary["database"] = database
            return summary
        finally:
            await svc.disconnect()

    source = await look_at(
        project.source_user, project.source_password, project.source_host,
        project.source_port, project.source_db, "Source", project.source_version,
    )
    target = await look_at(
        project.target_user, project.target_password, project.target_host,
        project.target_port, project.target_db, "Target", project.target_version,
    )

    return {
        "source": source,
        "target": target,
        "modules": report.compare_modules(source, target),
    }


@router.post("/{project_id}/tables/load")
async def load_source_tables(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Load tables from source database."""
    from src.models.mapping import TableMapping
    from src.services.database import DatabaseService
    from sqlalchemy import select
    
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    try:
        # Build connection string and connect to source
        conn_string = (
            f"postgresql://{project.source_user}:{project.source_password}"
            f"@{project.source_host}:{project.source_port}/{project.source_db}"
        )
        
        source_db = DatabaseService(conn_string)
        
        try:
            await source_db.connect()
        except Exception as e:
            return {"error": f"Cannot connect to source database: {str(e)}"}
        
        # Test connection first
        connected, error = await source_db.test_connection()
        if not connected:
            await source_db.disconnect()
            return {"error": f"Database connection failed: {error}"}
        
        # Get tables
        tables = await source_db.get_tables()
        await source_db.disconnect()
        
        if not tables:
            return {"tables_loaded": 0, "total_tables": 0, "message": "No tables found in source database"}
        
        # Get existing mappings
        result = await db.execute(
            select(TableMapping.source_table).where(TableMapping.project_id == project_id)
        )
        existing = {row[0] for row in result}
        
        # Create new mappings
        created = 0
        for table in tables:
            if table not in existing and not table.startswith('ir_'):
                mapping = TableMapping(
                    project_id=project_id,
                    source_table=table,
                    target_table=table,
                    skip=False
                )
                db.add(mapping)
                created += 1
        
        await db.commit()
        
        return {"tables_loaded": created, "total_tables": len(tables)}
        
    except Exception as e:
        return {"error": str(e)}


@router.post("/{project_id}/tables/load-both")
async def load_both_databases(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Add new tables and columns from database (never delete existing mappings)."""
    from src.models.mapping import TableMapping, ColumnMapping
    from src.services.database import DatabaseService
    from sqlalchemy import select
    
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    try:
        # Connect to target database
        target_conn = (
            f"postgresql://{project.target_user}:{project.target_password}"
            f"@{project.target_host}:{project.target_port}/{project.target_db}"
        )
        
        target_db = DatabaseService(target_conn)
        
        try:
            await target_db.connect()
        except Exception as e:
            return {"error": f"Cannot connect to target database: {str(e)}"}
        
        # Test connection first
        connected, error = await target_db.test_connection()
        if not connected:
            await target_db.disconnect()
            return {"error": f"Database connection failed: {error}"}
        
        # Get current tables and m2m relation tables from target database
        target_tables = await target_db.get_tables()
        m2m_tables = await target_db.get_m2m_relation_tables()
        current_table_set = set(target_tables)
        
        if not target_tables:
            await target_db.disconnect()
            return {"mappings_created": 0, "total_tables": 0, "message": "No tables found in target database"}
        
        # Get existing mappings from our database
        result = await db.execute(
            select(TableMapping).where(TableMapping.project_id == project_id)
        )
        existing_mappings = {m.target_table: m for m in result.scalars().all()}
        existing_table_set = set(existing_mappings.keys())
        
        # Only add NEW tables (don't remove deleted ones)
        tables_to_add = current_table_set - existing_table_set
        # Update existing tables (add new columns only)
        tables_to_update = current_table_set & existing_table_set
        
        created = 0
        columns_added = 0

        # Wizards and their link tables start out skipped: they hold temporary pop-up
        # records and are never worth migrating (read from the target's catalog).
        from src.services.system_tables import wizard_tables
        try:
            wizards = await wizard_tables(target_db)
        except Exception:  # noqa: BLE001 - not an Odoo catalog: nothing is a wizard
            wizards = {}

        # 1. Add new tables
        for table_name in tables_to_add:
            try:
                columns = await target_db.get_columns(table_name)
            except Exception:
                columns = []
            
            # Detect if this is an m2m table (from Odoo's ir_model_fields)
            is_m2m = table_name in m2m_tables
            
            mapping = TableMapping(
                project_id=project_id,
                source_table=None,
                target_table=table_name,
                skip=table_name in wizards,
                is_m2m=is_m2m
            )
            db.add(mapping)
            await db.flush()
            created += 1
            
            # Add all columns (except x_legacy_id - handled automatically)
            for col in columns:
                if col["column_name"] == "x_legacy_id":
                    continue
                col_mapping = ColumnMapping(
                    table_mapping_id=mapping.id,
                    target_column=col["column_name"],
                    source_column=None,
                    default_value=None,
                    skip=True,
                    # The target's own facts. Without them the page shows every column
                    # as type "unknown" and nullable, so a NOT NULL column with no
                    # source (v18's res_partner.autopost_bills) gets no REQ badge and
                    # fails only at migration time.
                    is_nullable=col.get("is_nullable", True),
                    data_type=col.get("data_type"),
                )
                db.add(col_mapping)
        
        # 2. Update existing tables (add new columns, update m2m flag)
        for table_name in tables_to_update:
            mapping = existing_mappings[table_name]
            
            # Update m2m flag from Odoo metadata
            mapping.is_m2m = table_name in m2m_tables
            
            try:
                columns = await target_db.get_columns(table_name)
            except Exception:
                columns = []
            
            current_col_names = {col["column_name"] for col in columns}
            col_facts = {col["column_name"]: col for col in columns}

            # Get existing columns
            result = await db.execute(
                select(ColumnMapping).where(ColumnMapping.table_mapping_id == mapping.id)
            )
            existing_cols = list(result.scalars())
            existing_col_names = {c.target_column for c in existing_cols}

            # Refresh the target's facts on columns we already have. Type and
            # nullability belong to the target schema, not to the operator, so a re-sync
            # may always update them; source/default/skip decisions are left alone.
            for c in existing_cols:
                facts = col_facts.get(c.target_column)
                if facts:
                    c.is_nullable = facts.get("is_nullable", True)
                    c.data_type = facts.get("data_type")
            
            # Add only NEW columns (don't remove deleted ones)
            cols_to_add = current_col_names - existing_col_names
            # Exclude x_legacy_id - handled automatically
            cols_to_add = {c for c in cols_to_add if c != "x_legacy_id"}
            for col_name in cols_to_add:
                col_mapping = ColumnMapping(
                    table_mapping_id=mapping.id,
                    target_column=col_name,
                    source_column=None,
                    default_value=None,
                    skip=True,
                    is_nullable=col_facts[col_name].get("is_nullable", True),
                    data_type=col_facts[col_name].get("data_type"),
                )
                db.add(col_mapping)
                columns_added += 1
        
        await target_db.disconnect()
        await db.commit()

        # Report the resulting state, not only the delta. This endpoint is a
        # re-sync: on every run after the first it legitimately creates nothing,
        # and "0 new tables" alone reads as a failure rather than as "already in
        # step with the target".
        result = await db.execute(
            select(TableMapping).where(TableMapping.project_id == project_id)
        )
        all_mappings = result.scalars().all()

        return {
            "mappings_created": created,
            "columns_added": columns_added,
            "total_tables": len(target_tables),
            "total_mappings": len(all_mappings),
            "with_source": sum(1 for m in all_mappings if m.source_table),
            "skipped": sum(1 for m in all_mappings if m.skip),
        }
        
    except Exception as e:
        return {"error": str(e)}


@router.post("/{project_id}/tables/auto-map")
async def auto_map_tables(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Auto-match source tables by name and update stored mappings."""
    from src.models.mapping import TableMapping, ColumnMapping
    from src.services.database import DatabaseService
    from sqlalchemy import select
    
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    try:
        # Connect to source database to get available source tables
        source_conn = (
            f"postgresql://{project.source_user}:{project.source_password}"
            f"@{project.source_host}:{project.source_port}/{project.source_db}"
        )
        
        source_db = DatabaseService(source_conn)
        
        try:
            await source_db.connect()
        except Exception as e:
            return {"error": f"Cannot connect to source database: {str(e)}"}
        
        # Get source tables for name matching
        source_tables = await source_db.get_tables()
        source_table_names = {t for t in source_tables}
        
        # Get all table mappings that need source matching (no source_table yet)
        result = await db.execute(
            select(TableMapping).where(
                TableMapping.project_id == project_id,
                TableMapping.source_table.is_(None),
                TableMapping.skip == False
            )
        )
        unmapped = result.scalars().all()
        
        # Auto-match source tables by name and update database
        tables_matched = 0
        for mapping in unmapped:
            if mapping.target_table in source_table_names:
                mapping.source_table = mapping.target_table
                tables_matched += 1
        # The session does not autoflush: without this, the query below cannot see the
        # pairs just made, and a table added by this Map tables got its source table but
        # none of its columns - typed "migrated" by classify, it then failed with
        # Postgres' `syntax error at or near ")"` (an empty column list) until Map tables
        # was pressed a second time.
        await db.flush()
        
        # Now auto-map columns for matched tables
        # Get source columns for each matched source table
        result = await db.execute(
            select(TableMapping).where(
                TableMapping.project_id == project_id,
                TableMapping.source_table.isnot(None)
            )
        )
        matched_mappings = result.scalars().all()
        
        columns_mapped = 0
        columns_dropped = 0

        for mapping in matched_mappings:
            if mapping.skip:
                continue
            
            try:
                # Get source columns
                source_cols = await source_db.get_columns(mapping.source_table)
                source_names = {c["column_name"] for c in source_cols}
                
                # Get existing column mappings for this table
                result = await db.execute(
                    select(ColumnMapping).where(
                        ColumnMapping.table_mapping_id == mapping.id
                    )
                )
                col_mappings = result.scalars().all()
                
                # Update column mappings - match by name
                for col_map in col_mappings:
                    if col_map.target_column in source_names:
                        col_map.source_column = col_map.target_column
                        col_map.skip = False
                    elif stale_source_column(col_map.source_column, source_names):
                        # The source no longer has it (Upgrade source renamed it, or the
                        # project now reads another database): reading it would fail the
                        # whole table. A default the operator gave stays.
                        col_map.source_column = None
                        col_map.skip = not col_map.default_value
                        columns_dropped += 1
                    # else: keep as-is (skip=True, no source)
                
                columns_mapped += 1
            except Exception:
                # Skip tables that can't be mapped
                continue
        
        # Pre-fill the matching criteria from the global rule library, so a choice
        # made once ("res_users matches on login") applies to every project after it
        # instead of being re-picked table by table. Only fills gaps: a criterion
        # already chosen for this project always wins.
        # Version knowledge first, then the library; only criteria whose columns
        # all exist in the target table (see src/services/criteria_suggestion.py).
        from src.services.criteria_suggestion import suggest_criteria

        rules_applied = 0
        for mapping in matched_mappings:
            if mapping.skip or mapping.matching_columns:
                continue
            cols = (await db.execute(
                select(ColumnMapping.target_column).where(
                    ColumnMapping.table_mapping_id == mapping.id
                )
            )).scalars().all()
            best = suggest_criteria(
                project.source_version, project.target_version, mapping.target_table, cols
            )
            if best:
                mapping.matching_columns = best["columns"]
                rules_applied += 1

        await source_db.disconnect()
        await db.commit()

        return {
            "tables_matched": tables_matched,
            "columns_mapped": columns_mapped,
            "rules_applied": rules_applied,
            "stale_source_columns_dropped": columns_dropped,
        }
        
    except Exception as e:
        return {"error": str(e)}
