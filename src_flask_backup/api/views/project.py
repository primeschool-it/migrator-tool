"""Project management routes - FastAPI version."""

from typing import Optional

from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text

from src.models import (
    MigrationProject, MigrationTableMap, MigrationColumnMap,
    DatabaseConfig, TableDataMapping, get_session_local
)
from src.services.database_service import DatabaseService
from src.api.views.index import flash, get_flash_messages

router = APIRouter()

ALLOWED_ODOO_VERSIONS = [
    '8.0', '9.0', '10.0', '11.0', '12.0',
    '13.0', '14.0', '15.0', '16.0', '17.0',
    '18.0', '19.0', '20.0'
]


def get_project_or_404(project_id: int, session):
    """Get project by ID or raise 404."""
    project = session.query(MigrationProject).filter_by(id=project_id).first()
    return project


@router.get("/new", response_class=HTMLResponse)
async def new_project(request: Request):
    """Create new migration project form."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        # Pre-fill from global DatabaseConfig if available
        config = session_db.query(DatabaseConfig).first()
        form_data = {}
        if config:
            form_data = {
                'source_host': getattr(config, 'source_host', 'localhost') or 'localhost',
                'source_port': str(getattr(config, 'source_port', 5432)),
                'source_db': getattr(config, 'source_db', '') or '',
                'source_user': getattr(config, 'source_user', '') or '',
                'source_password': getattr(config, 'source_password', '') or '',
                'target_host': getattr(config, 'target_host', 'localhost') or 'localhost',
                'target_port': str(getattr(config, 'target_port', 5432)),
                'target_db': getattr(config, 'target_db', '') or '',
                'target_user': getattr(config, 'target_user', '') or '',
                'target_password': getattr(config, 'target_password', '') or '',
                'template_host': getattr(config, 'template_host', 'localhost') or 'localhost',
                'template_port': str(getattr(config, 'template_port', 5432)),
                'template_db': getattr(config, 'template_db', '') or '',
                'template_user': getattr(config, 'template_user', '') or '',
                'template_password': getattr(config, 'template_password', '') or '',
                'pg_superuser': getattr(config, 'pg_superuser', '') or '',
                'pg_superpass': getattr(config, 'pg_superpass', '') or '',
            }
        
        return request.app.state.templates.TemplateResponse(
            "project_form.html",
            {
                "request": request,
                "form_data": form_data,
                "project": None,
                "messages": get_flash_messages(request),
                "ALLOWED_ODOO_VERSIONS": ALLOWED_ODOO_VERSIONS
            }
        )
    finally:
        session_db.close()


@router.post("/new")
async def create_project(
    request: Request,
    name: Optional[str] = Form(None),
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
    pg_superpass: str = Form("")
):
    """Create new migration project."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        # Derive project name automatically when left blank
        target_db_name = (target_db or '').strip()
        raw_name = (name or '').strip()
        if not raw_name:
            if source_version and target_version and target_db_name:
                project_name = f"[{source_version} -> {target_version}] {target_db_name}"
            elif target_db_name:
                project_name = target_db_name
            else:
                project_name = 'Migration Project'
        else:
            project_name = raw_name

        # Check if project name already exists
        existing = session_db.query(MigrationProject).filter_by(name=project_name).first()
        if existing:
            flash(request, 'A project with this name already exists.', 'error')
            return request.app.state.templates.TemplateResponse(
                "project_form.html",
                {
                    "request": request,
                    "form_data": {
                        'name': project_name, 'description': description,
                        'source_version': source_version, 'target_version': target_version,
                        'source_host': source_host, 'source_port': source_port,
                        'source_db': source_db, 'source_user': source_user, 'source_password': source_password,
                        'target_host': target_host, 'target_port': target_port,
                        'target_db': target_db, 'target_user': target_user, 'target_password': target_password,
                        'template_host': template_host, 'template_port': template_port,
                        'template_db': template_db, 'template_user': template_user, 'template_password': template_password,
                        'pg_superuser': pg_superuser, 'pg_superpass': pg_superpass
                    },
                    "project": None,
                    "messages": get_flash_messages(request),
                    "ALLOWED_ODOO_VERSIONS": ALLOWED_ODOO_VERSIONS
                },
                status_code=status.HTTP_400_BAD_REQUEST
            )

        if source_version not in ALLOWED_ODOO_VERSIONS or target_version not in ALLOWED_ODOO_VERSIONS:
            flash(request, 'Please select valid source and target Odoo versions.', 'error')
            return request.app.state.templates.TemplateResponse(
                "project_form.html",
                {
                    "request": request,
                    "form_data": {
                        'name': project_name, 'description': description,
                        'source_version': source_version, 'target_version': target_version,
                        'source_host': source_host, 'source_port': source_port,
                        'source_db': source_db, 'source_user': source_user, 'source_password': source_password,
                        'target_host': target_host, 'target_port': target_port,
                        'target_db': target_db, 'target_user': target_user, 'target_password': target_password,
                        'template_host': template_host, 'template_port': template_port,
                        'template_db': template_db, 'template_user': template_user, 'template_password': template_password,
                        'pg_superuser': pg_superuser, 'pg_superpass': pg_superpass
                    },
                    "project": None,
                    "messages": get_flash_messages(request),
                    "ALLOWED_ODOO_VERSIONS": ALLOWED_ODOO_VERSIONS
                },
                status_code=status.HTTP_400_BAD_REQUEST
            )

        # Create project
        project = MigrationProject(
            name=project_name,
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
        session_db.add(project)
        session_db.commit()
        
        flash(request, 'Project created successfully!', 'success')
        return RedirectResponse(
            url=f"/projects/{project.id}",
            status_code=status.HTTP_302_FOUND
        )
        
    except Exception as e:
        session_db.rollback()
        flash(request, f'Error creating project: {str(e)}', 'error')
        return request.app.state.templates.TemplateResponse(
            "project_form.html",
            {
                "request": request,
                "form_data": {
                    'name': name, 'description': description,
                    'source_version': source_version, 'target_version': target_version,
                    'source_host': source_host, 'source_port': source_port,
                    'source_db': source_db, 'source_user': source_user, 'source_password': source_password,
                    'target_host': target_host, 'target_port': target_port,
                    'target_db': target_db, 'target_user': target_user, 'target_password': target_password,
                    'template_host': template_host, 'template_port': template_port,
                    'template_db': template_db, 'template_user': template_user, 'template_password': template_password,
                    'pg_superuser': pg_superuser, 'pg_superpass': pg_superpass
                },
                "project": None,
                "messages": get_flash_messages(request),
                "ALLOWED_ODOO_VERSIONS": ALLOWED_ODOO_VERSIONS
            },
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR
        )
    finally:
        session_db.close()


@router.get("/{project_id}", response_class=HTMLResponse)
async def project_detail(request: Request, project_id: int):
    """Display project details and table mappings."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        project = get_project_or_404(project_id, session_db)
        if not project:
            flash(request, 'Project not found.', 'error')
            return RedirectResponse(url="/projects", status_code=status.HTTP_302_FOUND)

        # Get table mappings
        mappings = {
            tm.target_table: tm
            for tm in session_db.query(MigrationTableMap).filter_by(project_id=project_id).all()
        }

        # Build URLs from project config
        target_url = None
        source_url = None
        if project.target_host and project.target_db and project.target_user and project.target_password:
            target_url = f"postgresql://{project.target_user}:{project.target_password}@{project.target_host}:{project.target_port or 5432}/{project.target_db}"
            if project.source_host and project.source_db and project.source_user and project.source_password:
                source_url = f"postgresql://{project.source_user}:{project.source_password}@{project.source_host}:{project.source_port or 5432}/{project.source_db}"

        # Load tables from target DB
        from types import SimpleNamespace
        target_tables = []
        target_service = None
        source_service = None
        source_tables = set()
        
        try:
            if target_url:
                target_service = DatabaseService(target_url)
                table_names = target_service.get_tables() or []
                
                if source_url:
                    source_service = DatabaseService(source_url)
                    source_tables = set(source_service.get_tables() or [])
                
                target_tables = [SimpleNamespace(name=name) for name in table_names]
        finally:
            if target_service:
                target_service.dispose()
            if source_service:
                source_service.dispose()

        # Calculate dashboard stats
        skipped = 0
        complete = 0
        partial = 0
        unmapped = 0
        total = len(target_tables)
        
        for tt in target_tables:
            mapping = mappings.get(tt.name)
            if mapping:
                if mapping.skip:
                    skipped += 1
                elif mapping.source_table:
                    complete += 1
                else:
                    partial += 1
            else:
                unmapped += 1
        
        dashboard = {
            'skipped': skipped,
            'complete': complete,
            'partial': partial,
            'unmapped': unmapped,
            'missing_source': 0,
            'total': total
        }
        
        return request.app.state.templates.TemplateResponse(
            "project_detail.html",
            {
                "request": request,
                "project": project,
                "target_tables": target_tables,
                "mappings": mappings,
                "dashboard": dashboard,
                "messages": get_flash_messages(request)
            }
        )
    except Exception as e:
        flash(request, f'Error loading project: {str(e)}', 'error')
        return RedirectResponse(url="/projects", status_code=status.HTTP_302_FOUND)
    finally:
        session_db.close()


@router.post("/{project_id}/delete")
async def delete_project(request: Request, project_id: int):
    """Delete a project."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if project:
            project_name = project.name
            session_db.delete(project)
            session_db.commit()
            flash(request, f'Project "{project_name}" deleted successfully.', 'success')
        else:
            flash(request, 'Project not found.', 'error')
    except Exception as e:
        session_db.rollback()
        flash(request, f'Error deleting project: {str(e)}', 'error')
    finally:
        session_db.close()
    
    return RedirectResponse(url="/projects", status_code=status.HTTP_302_FOUND)
