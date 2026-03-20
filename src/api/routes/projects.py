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
        
        html = ""
        for p in projects:
            html += f'''
            <div class="bg-white rounded-xl shadow-sm border border-slate-200 p-6 hover:shadow-md transition-shadow">
                <div class="flex items-start justify-between">
                    <div>
                        <h3 class="text-lg font-semibold text-slate-900">{p.name}</h3>
                        <p class="text-sm text-slate-500 mt-1">{p.description or ""}</p>
                        <div class="flex items-center gap-4 mt-3 text-sm">
                            <span class="flex items-center gap-1 text-green-600">
                                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 10l7-7m0 0l7 7m-7-7v18"/>
                                </svg>
                                {p.source_version}
                            </span>
                            <span class="text-slate-400">→</span>
                            <span class="flex items-center gap-1 text-amber-600">
                                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 14l-7 7m0 0l-7-7m7 7V3"/>
                                </svg>
                                {p.target_version}
                            </span>
                        </div>
                    </div>
                    <div class="flex items-center gap-2">
                        <a href="/projects/{p.id}" class="px-3 py-1.5 text-sm font-medium text-indigo-600 hover:bg-indigo-50 rounded-lg">
                            View
                        </a>
                    </div>
                </div>
            </div>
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


@router.post("/{project_id}/tables/auto-map")
async def auto_map_tables(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Auto-map columns for all tables."""
    from src.models.mapping import TableMapping, ColumnMapping
    from src.services.database import DatabaseService
    from sqlalchemy import select
    
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    try:
        # Get all table mappings
        result = await db.execute(
            select(TableMapping).where(TableMapping.project_id == project_id)
        )
        mappings = result.scalars().all()
        
        if not mappings:
            return {"error": "No table mappings found. Load tables first."}
        
        # Build connection strings
        source_conn = (
            f"postgresql://{project.source_user}:{project.source_password}"
            f"@{project.source_host}:{project.source_port}/{project.source_db}"
        )
        target_conn = (
            f"postgresql://{project.target_user}:{project.target_password}"
            f"@{project.target_host}:{project.target_port}/{project.target_db}"
        )
        
        # Connect to databases
        source_db = DatabaseService(source_conn)
        target_db = DatabaseService(target_conn)
        
        try:
            await source_db.connect()
            await target_db.connect()
        except Exception as e:
            return {"error": f"Cannot connect to database: {str(e)}"}
        
        mapped_count = 0
        
        for mapping in mappings:
            if mapping.skip:
                continue
                
            # Get source and target columns
            try:
                source_cols = await source_db.get_columns(mapping.source_table)
                target_cols = await target_db.get_columns(mapping.target_table)
                
                source_names = {c["column_name"] for c in source_cols}
                
                # Get existing column mappings
                existing_result = await db.execute(
                    select(ColumnMapping.target_column).where(
                        ColumnMapping.table_mapping_id == mapping.id
                    )
                )
                existing = {row[0] for row in existing_result}
                
                # Create column mappings
                for tcol in target_cols:
                    target_name = tcol["column_name"]
                    if target_name in existing:
                        continue
                    
                    if target_name in source_names:
                        # Direct match
                        col_map = ColumnMapping(
                            table_mapping_id=mapping.id,
                            source_column=target_name,
                            target_column=target_name,
                            skip=False
                        )
                    else:
                        # No match - will use default or skip
                        col_map = ColumnMapping(
                            table_mapping_id=mapping.id,
                            source_column=None,
                            target_column=target_name,
                            skip=True
                        )
                    db.add(col_map)
                
                mapped_count += 1
            except Exception as e:
                # Skip tables that can't be mapped
                continue
        
        await source_db.disconnect()
        await target_db.disconnect()
        await db.commit()
        
        return {"mapped": mapped_count}
        
    except Exception as e:
        return {"error": str(e)}


@router.get("/{project_id}/tables/row-counts")
async def get_table_row_counts(
    project_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Get row counts for all mapped tables."""
    from src.models.mapping import TableMapping
    from src.services.database import DatabaseService
    from sqlalchemy import select
    
    repo = ProjectRepository(db)
    project = await repo.get_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    try:
        # Get all mappings with source tables
        result = await db.execute(
            select(TableMapping).where(
                TableMapping.project_id == project_id,
                TableMapping.source_table.isnot(None),
                TableMapping.skip == False
            )
        )
        mappings = result.scalars().all()
        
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
        
        # Get row counts (limit to prevent timeout)
        counts = {}
        for mapping in mappings[:100]:
            try:
                source_count = await source_db.get_row_count(mapping.source_table)
                target_count = await target_db.get_row_count(mapping.target_table)
                counts[mapping.target_table] = {
                    "source": source_count,
                    "target": target_count,
                    "mapping_id": mapping.id,
                    "status": "pending" if target_count == 0 else "partial" if target_count < source_count else "complete"
                }
            except Exception as e:
                counts[mapping.target_table] = {
                    "source": 0, 
                    "target": 0, 
                    "mapping_id": mapping.id,
                    "status": "error",
                    "error": str(e)
                }
        
        await source_db.disconnect()
        await target_db.disconnect()
        
        # Calculate totals
        total_source = sum(c["source"] for c in counts.values())
        total_target = sum(c["target"] for c in counts.values())
        
        return {
            "tables": counts,
            "totals": {
                "source_rows": total_source,
                "target_rows": total_target,
                "progress": round((total_target / total_source * 100), 2) if total_source > 0 else 0
            }
        }
        
    except Exception as e:
        return {"error": str(e)}
