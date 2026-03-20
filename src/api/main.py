"""FastAPI application with clean architecture."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Depends, Form
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.core.logging import configure_logging
from src.db.session import init_db, get_db
from src.api.routes import projects, mappings, migrations, migrate_all, export_import
from src.schemas.project import ProjectCreate
from src.repositories.project import ProjectRepository


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan."""
    # Startup
    configure_logging()
    await init_db()
    yield
    # Shutdown


def create_app() -> FastAPI:
    """Create FastAPI application."""
    settings = get_settings()
    
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        lifespan=lifespan,
        description="""
        Odoo Database Migration Tool API
        
        ## Features
        
        * **Project Management**: Create, edit, delete migration projects
        * **Table Mapping**: Map source tables to target tables
        * **Column Mapping**: Map individual columns with transformations
        * **Migration Execution**: Run full or partial migrations
        * **Progress Tracking**: Real-time progress for long operations
        * **Dry Run**: Preview migrations without writing data
        
        ## Authentication
        
        Currently no authentication required. Run locally or add your own auth.
        """,
        docs_url="/docs",
        redoc_url="/redoc",
    )
    
    # Templates
    templates = Jinja2Templates(directory=str(settings.template_dir))
    app.state.templates = templates
    
    # Mount static files
    # app.mount("/static", StaticFiles(directory="static"), name="static")
    
    # Include routers
    app.include_router(projects.router, prefix="/api/projects", tags=["projects"])
    app.include_router(mappings.router, prefix="/api/mappings", tags=["mappings"])
    app.include_router(migrations.router, prefix="/api/migrations", tags=["migrations"])
    app.include_router(migrate_all.router, prefix="/api", tags=["migrate"])
    app.include_router(export_import.router, prefix="/api", tags=["export-import"])
    
    # Web UI routes
    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        return templates.TemplateResponse(
            "index.html",
            {"request": request}
        )
    
    @app.get("/projects", response_class=HTMLResponse)
    async def projects_page(request: Request):
        return templates.TemplateResponse(
            "projects.html",
            {"request": request}
        )
    
    @app.get("/projects/new", response_class=HTMLResponse)
    async def new_project_page(request: Request):
        return templates.TemplateResponse(
            "project_form.html",
            {"request": request, "project": None}
        )
    
    @app.post("/projects/create")
    async def create_project_form(
        request: Request,
        name: str = Form(...),
        description: str = Form(None),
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
        """Handle form submission and redirect."""
        data = ProjectCreate(
            name=name, description=description,
            source_version=source_version, target_version=target_version,
            source_host=source_host, source_port=source_port,
            source_db=source_db, source_user=source_user, source_password=source_password,
            target_host=target_host, target_port=target_port,
            target_db=target_db, target_user=target_user, target_password=target_password,
            template_host=template_host, template_port=template_port,
            template_db=template_db, template_user=template_user, template_password=template_password,
            pg_superuser=pg_superuser, pg_superpass=pg_superpass
        )
        
        repo = ProjectRepository(db)
        project = await repo.create(data)
        
        return RedirectResponse(url=f"/projects/{project.id}", status_code=303)
    
    @app.get("/projects/{project_id}", response_class=HTMLResponse)
    async def project_detail_page(
        request: Request, 
        project_id: int,
        db: AsyncSession = Depends(get_db)
    ):
        """Project detail page."""
        repo = ProjectRepository(db)
        project = await repo.get_by_id(project_id)
        if not project:
            return templates.TemplateResponse(
                "404.html",
                {"request": request},
                status_code=404
            )
        return templates.TemplateResponse(
            "project_detail.html",
            {"request": request, "project": project}
        )
    
    @app.get("/projects/{project_id}/edit", response_class=HTMLResponse)
    async def edit_project_page(
        request: Request,
        project_id: int,
        db: AsyncSession = Depends(get_db)
    ):
        """Edit project page."""
        repo = ProjectRepository(db)
        project = await repo.get_by_id(project_id)
        if not project:
            return templates.TemplateResponse(
                "404.html",
                {"request": request},
                status_code=404
            )
        return templates.TemplateResponse(
            "project_edit.html",
            {"request": request, "project": project}
        )
    
    @app.post("/projects/{project_id}/edit")
    async def update_project_form(
        request: Request,
        project_id: int,
        name: str = Form(...),
        description: str = Form(None),
        source_version: str = Form(...),
        target_version: str = Form(...),
        source_host: str = Form(...),
        source_port: int = Form(...),
        source_db: str = Form(...),
        source_user: str = Form(...),
        source_password: str = Form(""),
        target_host: str = Form(...),
        target_port: int = Form(...),
        target_db: str = Form(...),
        target_user: str = Form(...),
        target_password: str = Form(""),
        template_host: str = Form(...),
        template_port: int = Form(...),
        template_db: str = Form(...),
        template_user: str = Form(...),
        template_password: str = Form(""),
        admin_password: str = Form(""),
        db: AsyncSession = Depends(get_db)
    ):
        """Handle project edit form submission."""
        from src.schemas.project import ProjectUpdate
        
        repo = ProjectRepository(db)
        existing = await repo.get_by_id(project_id)
        if not existing:
            return templates.TemplateResponse(
                "404.html",
                {"request": request},
                status_code=404
            )
        
        # Build update data - only include password fields if provided
        update_data = {
            "name": name,
            "description": description,
            "source_version": source_version,
            "target_version": target_version,
            "source_host": source_host,
            "source_port": source_port,
            "source_db": source_db,
            "source_user": source_user,
            "target_host": target_host,
            "target_port": target_port,
            "target_db": target_db,
            "target_user": target_user,
            "template_host": template_host,
            "template_port": template_port,
            "template_db": template_db,
            "template_user": template_user,
        }
        
        # Only update passwords if provided
        if source_password:
            update_data["source_password"] = source_password
        if target_password:
            update_data["target_password"] = target_password
        if template_password:
            update_data["template_password"] = template_password
        if admin_password:
            update_data["pg_superpass"] = admin_password  # Map admin_password to pg_superpass
        
        data = ProjectUpdate(**update_data)
        project = await repo.update(existing, data)
        
        # Return success message with redirect button
        templates = request.app.state.templates
        return templates.TemplateResponse(
            "partials/form_success.html",
            {
                "request": request,
                "message": "Project updated successfully!",
                "redirect_url": f"/projects/{project.id}"
            }
        )
    
    @app.get("/projects/{project_id}/tables", response_class=HTMLResponse)
    async def tables_page(
        request: Request,
        project_id: int,
        db: AsyncSession = Depends(get_db)
    ):
        """Table mapping page."""
        from src.repositories.project import ProjectRepository
        from sqlalchemy import select
        from src.models.mapping import TableMapping
        
        repo = ProjectRepository(db)
        project = await repo.get_by_id(project_id)
        if not project:
            return templates.TemplateResponse(
                "404.html",
                {"request": request},
                status_code=404
            )
        
        # Get table mappings
        result = await db.execute(
            select(TableMapping).where(TableMapping.project_id == project_id)
        )
        mappings = result.scalars().all()
        
        # Calculate stats
        stats = {
            "total_source": len([m for m in mappings if m.source_table]),
            "total_target": len(mappings),
            "matched": len([m for m in mappings if m.source_table]),
            "unmatched_target": len([m for m in mappings if not m.source_table and not m.skip]),
            "skipped": len([m for m in mappings if m.skip])
        }
        
        return templates.TemplateResponse(
            "tables.html",
            {"request": request, "project": project, "mappings": mappings, "stats": stats}
        )
    
    @app.get("/projects/{project_id}/tables/{mapping_id}/edit", response_class=HTMLResponse)
    async def edit_table_mapping_page(
        request: Request,
        project_id: int,
        mapping_id: int,
        db: AsyncSession = Depends(get_db)
    ):
        """Edit table mapping page."""
        from src.repositories.project import ProjectRepository
        from src.models.mapping import TableMapping, ColumnMapping
        from src.services.database import DatabaseService
        from sqlalchemy import select
        
        repo = ProjectRepository(db)
        project = await repo.get_by_id(project_id)
        if not project:
            return templates.TemplateResponse("404.html", {"request": request}, status_code=404)
        
        # Get the mapping
        result = await db.execute(
            select(TableMapping).where(
                TableMapping.id == mapping_id,
                TableMapping.project_id == project_id
            )
        )
        mapping = result.scalar_one_or_none()
        if not mapping:
            return templates.TemplateResponse("404.html", {"request": request}, status_code=404)
        
        # Get column mappings
        result = await db.execute(
            select(ColumnMapping).where(ColumnMapping.table_mapping_id == mapping_id)
        )
        column_mappings = result.scalars().all()
        
        # Get source tables for dropdown
        source_tables = []
        try:
            conn_string = (
                f"postgresql://{project.source_user}:{project.source_password}"
                f"@{project.source_host}:{project.source_port}/{project.source_db}"
            )
            source_db = DatabaseService(conn_string)
            await source_db.connect()
            source_tables = await source_db.get_tables()
            await source_db.disconnect()
        except:
            pass
        
        # Get source columns if mapping exists
        source_columns = []
        if mapping.source_table:
            try:
                conn_string = (
                    f"postgresql://{project.source_user}:{project.source_password}"
                    f"@{project.source_host}:{project.source_port}/{project.source_db}"
                )
                source_db = DatabaseService(conn_string)
                await source_db.connect()
                cols = await source_db.get_columns(mapping.source_table)
                source_columns = [c["column_name"] for c in cols]
                await source_db.disconnect()
            except:
                pass
        
        return templates.TemplateResponse(
            "table_mapping_edit.html",
            {
                "request": request,
                "project": project,
                "mapping": mapping,
                "column_mappings": column_mappings,
                "source_tables": source_tables,
                "source_columns": source_columns
            }
        )
    
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.api.main:app",
        host="127.0.0.1",
        port=5000,
        reload=True
    )
