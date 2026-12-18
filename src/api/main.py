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
from src.api.routes import (
    projects, mappings, migrations, workflow, knowledge_base, operations, stages
)
from src.schemas.project import ProjectCreate
from src.services.table_types import TYPE_LABELS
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
    )
    
    # "/api/projects/" and "/api/projects" are the same address. No route ends in "/", so
    # a trailing slash is dropped before routing - otherwise FastAPI answers a POST with
    # a 307 redirect and a client that does not repeat the POST loses the save.
    @app.middleware("http")
    async def drop_trailing_slash(request: Request, call_next):
        path = request.scope["path"]
        if len(path) > 1 and path.endswith("/"):
            request.scope["path"] = path.rstrip("/") or "/"
            request.scope["raw_path"] = request.scope["path"].encode()
        return await call_next(request)

    # Templates
    templates = Jinja2Templates(directory=str(settings.template_dir))
    app.state.templates = templates
    from src.schemas.project import ALLOWED_VERSIONS
    templates.env.globals["odoo_versions"] = ALLOWED_VERSIONS
    
    # Mount static files
    # app.mount("/static", StaticFiles(directory="static"), name="static")
    
    # Include routers
    app.include_router(projects.router, prefix="/api/projects", tags=["projects"])
    app.include_router(mappings.router, prefix="/api/mappings", tags=["mappings"])
    app.include_router(migrations.router, prefix="/api/migrations", tags=["migrations"])
    app.include_router(workflow.router, prefix="/api/workflow", tags=["workflow"])
    app.include_router(
        knowledge_base.router, prefix="/api/knowledge-base", tags=["knowledge-base"]
    )
    app.include_router(operations.router, prefix="/api/operations", tags=["operations"])
    app.include_router(stages.router, prefix="/api/stages", tags=["stages"])
    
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
        form = {
            "name": name, "description": description,
            "source_version": source_version, "target_version": target_version,
            "source_host": source_host, "source_port": source_port, "source_db": source_db,
            "source_user": source_user, "source_password": source_password,
            "target_host": target_host, "target_port": target_port, "target_db": target_db,
            "target_user": target_user, "target_password": target_password,
            "template_host": template_host, "template_port": template_port,
            "template_db": template_db, "template_user": template_user,
            "template_password": template_password,
            "pg_superuser": pg_superuser, "pg_superpass": pg_superpass,
        }
        # Refuse a project whose connections do not work, instead of finding out
        # stages later. See src/services/connection_check.py.
        from src.services.connection_check import check_connections
        problems = await check_connections(form)
        if problems:
            return templates.TemplateResponse(
                "project_form.html",
                {"request": request, "project": form, "errors": problems},
                status_code=422,
            )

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
            {"request": request, "project": project,
             "routine_notes": __import__("src.services.cycle_report",
                                         fromlist=["ROUTINE_NOTES"]).ROUTINE_NOTES}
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
        batch_size: int = Form(10000),
        target_odoo_url: str = Form(""),
        target_odoo_db: str = Form(""),
        target_odoo_user: str = Form(""),
        target_odoo_password: str = Form(""),
        odoo_source_path: str = Form(""),
        filestore_source_kind: str = Form("local"),
        filestore_source_host: str = Form(""),
        filestore_source_path: str = Form(""),
        filestore_target_path: str = Form(""),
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
            "batch_size": batch_size,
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

        # Live-Odoo settings. Blank URL/db/login clear the setting (they are optional and
        # the operator must be able to unset them); a blank password keeps the stored one,
        # like every other password on this form.
        from src.schemas.project import trim_slash
        update_data["target_odoo_url"] = trim_slash(target_odoo_url)
        update_data["target_odoo_db"] = target_odoo_db or None
        update_data["target_odoo_user"] = target_odoo_user or None
        update_data["odoo_source_path"] = trim_slash(odoo_source_path)
        update_data["filestore_source_kind"] = "ssh" if filestore_source_kind == "ssh" else "local"
        update_data["filestore_source_host"] = (filestore_source_host.strip() or None
                                                if filestore_source_kind == "ssh" else None)
        update_data["filestore_source_path"] = trim_slash(filestore_source_path)
        update_data["filestore_target_path"] = trim_slash(filestore_target_path)
        if target_odoo_password:
            update_data["target_odoo_password"] = target_odoo_password
        
        # Refuse settings whose connections do not work, instead of finding out stages
        # later. A blank password means "keep the stored one", so check with that.
        from src.services.connection_check import check_connections
        check_cfg = dict(update_data)
        for role in ("source", "target", "template"):
            check_cfg.setdefault(f"{role}_password", getattr(existing, f"{role}_password"))
        problems = await check_connections(check_cfg)
        if problems:
            return templates.TemplateResponse(
                "partials/form_errors.html",
                {"request": request, "problems": problems},
            )

        data = ProjectUpdate(**update_data)
        project = await repo.update(existing, data)
        
        # Return success message with redirect button.
        # Do NOT rebind `templates` here: assigning it anywhere in this function makes
        # every reference to it local, so the 404 branch above dies with UnboundLocalError.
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
        """Table mapping page - reads from stored database mappings."""
        from src.repositories.project import ProjectRepository
        from sqlalchemy import select, func
        from src.models.mapping import TableMapping, ColumnMapping, MigrationLog
        from src.services.database import DatabaseService
        
        repo = ProjectRepository(db)
        project = await repo.get_by_id(project_id)
        if not project:
            return templates.TemplateResponse(
                "404.html",
                {"request": request},
                status_code=404
            )
        
        # Get all table mappings with their columns from database
        result = await db.execute(
            select(TableMapping)
            .where(TableMapping.project_id == project_id)
            .order_by(TableMapping.target_table)
        )
        mappings = result.scalars().all()
        
        # Get migration logs for progress tracking
        result = await db.execute(
            select(MigrationLog)
            .where(MigrationLog.project_id == project_id)
            .order_by(MigrationLog.completed_at.desc())
        )
        migration_logs = result.scalars().all()
        
        # Build migration progress lookup {table_name: {source_rows, migrated_rows, percentage}}
        migration_progress = {}
        for log in migration_logs:
            if log.table_name not in migration_progress:
                migration_progress[log.table_name] = {
                    "source_rows": log.source_rows,
                    "migrated_rows": log.migrated_rows,
                    "percentage": round((log.migrated_rows / log.source_rows * 100), 1) if log.source_rows > 0 else 0,
                    "status": log.status
                }
        
        # Get actual database table counts
        source_db_count = 0
        target_db_count = 0
        try:
            source_conn = (
                f"postgresql://{project.source_user}:{project.source_password}"
                f"@{project.source_host}:{project.source_port}/{project.source_db}"
            )
            source_db_service = DatabaseService(source_conn)
            await source_db_service.connect()
            source_tables = await source_db_service.get_tables()
            source_db_count = len(source_tables)
            await source_db_service.disconnect()
        except Exception:
            pass
        
        try:
            target_conn = (
                f"postgresql://{project.target_user}:{project.target_password}"
                f"@{project.target_host}:{project.target_port}/{project.target_db}"
            )
            target_db_service = DatabaseService(target_conn)
            await target_db_service.connect()
            target_tables_live = await target_db_service.get_tables()
            target_db_count = len(target_tables_live)
            await target_db_service.disconnect()
        except Exception:
            pass
        
        # Calculate stats - exclude M2M from regular counts
        regular_mappings = [m for m in mappings if not m.is_m2m]
        m2m_mappings = [m for m in mappings if m.is_m2m]
        
        # Calculate migration percentage
        tables_with_source = [m for m in regular_mappings if m.source_table]
        tables_migrated = len([m for m in tables_with_source if m.target_table in migration_progress])
        total_mappable = len(tables_with_source)
        migration_percent = round((tables_migrated / total_mappable * 100), 1) if total_mappable > 0 else 0
        
        stats = {
            "total_source": source_db_count,   # Actual source DB table count (all tables)
            "total_target": target_db_count,   # Actual target DB table count (all tables)
            "regular_count": len(regular_mappings),  # Non-M2M tables
            "matched": len([m for m in regular_mappings if m.source_table]),
            "unmatched_target": len([m for m in regular_mappings if not m.source_table and not m.skip]),
            "m2m_count": len(m2m_mappings),    # M2M tables only
            "skipped": len([m for m in regular_mappings if m.skip]),
            "migration_percent": migration_percent,
            "tables_migrated": tables_migrated,
            "tables_total": total_mappable
        }
        
        # Fetch row counts for all mapped tables
        table_row_counts = {}
        try:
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
            
            for mapping in mappings:
                if mapping.source_table:
                    try:
                        source_result = await source_db.fetch(
                            f'SELECT COUNT(*) as count FROM "{mapping.source_table}"'
                        )
                        source_count = source_result[0]['count'] if source_result else 0
                    except:
                        source_count = None
                    
                    try:
                        target_result = await target_db.fetch(
                            f'SELECT COUNT(*) as count FROM "{mapping.target_table}"'
                        )
                        target_count = target_result[0]['count'] if target_result else 0
                    except:
                        target_count = None
                    
                    table_row_counts[mapping.target_table] = {
                        "source": source_count,
                        "target": target_count
                    }
            
            await source_db.disconnect()
            await target_db.disconnect()
        except Exception:
            pass
        
        from src.services.table_migrator import default_on_match_for
        return templates.TemplateResponse(
            "tables.html",
            {"request": request, "project": project, "mappings": mappings, "stats": stats, 
             "migration_progress": migration_progress, "table_row_counts": table_row_counts,
             "table_type_labels": TYPE_LABELS,
             "on_match_defaults": {m.target_table: default_on_match_for(m) for m in mappings}}
        )
    
    @app.get("/api/projects/{project_id}/table-counts")
    async def get_table_counts(
        project_id: int,
        table: str,
        db: AsyncSession = Depends(get_db)
    ):
        """Get record counts for source and target tables."""
        from src.repositories.project import ProjectRepository
        from src.models.mapping import TableMapping
        from src.services.database import DatabaseService
        from sqlalchemy import select
        
        repo = ProjectRepository(db)
        project = await repo.get_by_id(project_id)
        if not project:
            return {"error": "Project not found"}
        
        # Get mapping for this table
        result = await db.execute(
            select(TableMapping).where(
                TableMapping.target_table == table,
                TableMapping.project_id == project_id
            )
        )
        mapping = result.scalar_one_or_none()
        
        counts = {
            "source_count": None,
            "target_count": None,
            "migrated_count": None
        }
        
        # Connect to databases
        try:
            source_conn = (
                f"postgresql://{project.source_user}:{project.source_password}"
                f"@{project.source_host}:{project.source_port}/{project.source_db}"
            )
            target_conn = (
                f"postgresql://{project.target_user}:{project.target_password}"
                f"@{project.target_host}:{project.target_port}/{project.target_db}"
            )
            
            # Get source count
            if mapping and mapping.source_table:
                try:
                    source_db = DatabaseService(source_conn)
                    await source_db.connect()
                    result = await source_db.fetch(
                        f'SELECT COUNT(*) as count FROM "{mapping.source_table}"'
                    )
                    counts["source_count"] = result[0]['count'] if result else 0
                    await source_db.disconnect()
                except Exception as e:
                    counts["source_error"] = str(e)
            
            # Get target count
            try:
                target_db = DatabaseService(target_conn)
                await target_db.connect()
                result = await target_db.fetch(
                    f'SELECT COUNT(*) as count FROM "{table}"'
                )
                counts["target_count"] = result[0]['count'] if result else 0
                
                # Get migrated count (records with x_legacy_id)
                try:
                    result = await target_db.fetch(
                        f'SELECT COUNT(*) as count FROM "{table}" WHERE x_legacy_id IS NOT NULL'
                    )
                    counts["migrated_count"] = result[0]['count'] if result else 0
                except:
                    counts["migrated_count"] = 0
                
                await target_db.disconnect()
            except Exception as e:
                counts["target_error"] = str(e)
                
        except Exception as e:
            return {"error": str(e)}
        
        return counts
    
    @app.get("/projects/{project_id}/tables/{table_name}/edit", response_class=HTMLResponse)
    async def edit_table_mapping_page(
        request: Request,
        project_id: int,
        table_name: str,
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
        
        # Get the mapping by table name
        result = await db.execute(
            select(TableMapping).where(
                TableMapping.target_table == table_name,
                TableMapping.project_id == project_id
            )
        )
        mapping = result.scalar_one_or_none()
        if not mapping:
            return templates.TemplateResponse("404.html", {"request": request}, status_code=404)
        
        # Get column mappings (exclude x_legacy_id - handled automatically)
        result = await db.execute(
            select(ColumnMapping).where(ColumnMapping.table_mapping_id == mapping.id)
        )
        column_mappings = [cm for cm in result.scalars().all() if cm.target_column != "x_legacy_id"]
        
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
        
        # Get target columns (exclude x_legacy_id - handled automatically)
        target_columns = []
        related_defs = {}
        try:
            conn_string = (
                f"postgresql://{project.target_user}:{project.target_password}"
                f"@{project.target_host}:{project.target_port}/{project.target_db}"
            )
            target_db = DatabaseService(conn_string)
            await target_db.connect()
            cols = await target_db.get_columns(mapping.target_table)
            target_columns = [c["column_name"] for c in cols if c["column_name"] != "x_legacy_id"]
            # Stored related fields the target declares, so the page can show that a
            # column with no source and no default will be filled through its path.
            from src.services.related_fields import related_definitions
            related_defs = await related_definitions(target_db, mapping.target_table)
            await target_db.disconnect()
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
                "source_columns": source_columns,
                "target_columns": target_columns,
                "related_defs": related_defs,
            }
        )
    
    @app.get("/projects/{project_id}/wizard", response_class=HTMLResponse)
    async def migration_wizard_page(
        request: Request,
        project_id: int,
        db: AsyncSession = Depends(get_db)
    ):
        """Migration wizard page with step-by-step workflow."""
        from src.repositories.project import ProjectRepository
        
        repo = ProjectRepository(db)
        project = await repo.get_by_id(project_id)
        if not project:
            return templates.TemplateResponse("404.html", {"request": request}, status_code=404)
        
        return templates.TemplateResponse(
            "migration_wizard.html",
            {
                "request": request,
                "project": project
            }
        )
    
    # Defaults Library API
    @app.get("/api/defaults-library")
    async def list_defaults_library():
        """List all field defaults in the library."""
        from defaults_library.field_defaults import defaults_library
        defaults = defaults_library.list_defaults()
        return {
            "defaults": [
                {
                    "table_pattern": d.table_pattern,
                    "field_name": d.field_name,
                    "default_value": d.default_value,
                    "description": d.description
                }
                for d in defaults
            ]
        }
    
    @app.post("/api/defaults-library")
    async def add_default_to_library(
        table_pattern: str,
        field_name: str,
        default_value: str,
        description: str = ""
    ):
        """Add a new field default to the library."""
        from defaults_library.field_defaults import FieldDefault, defaults_library
        default = FieldDefault(
            table_pattern=table_pattern,
            field_name=field_name,
            default_value=default_value,
            description=description
        )
        defaults_library.add_default(default)
        return {"success": True, "message": f"Default for {table_pattern}.{field_name} added"}
    
    @app.delete("/api/defaults-library")
    async def remove_default_from_library(
        table_pattern: str,
        field_name: str
    ):
        """Remove a field default from the library."""
        from defaults_library.field_defaults import defaults_library
        defaults_library.remove_default(table_pattern, field_name)
        return {"success": True, "message": f"Default for {table_pattern}.{field_name} removed"}
    
    @app.get("/api/defaults-library/{table_name}")
    async def get_table_defaults_from_library(table_name: str):
        """Get all defaults for a specific table."""
        from defaults_library.field_defaults import defaults_library
        defaults = defaults_library.get_table_defaults(table_name)
        return {"table": table_name, "defaults": defaults}
    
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
