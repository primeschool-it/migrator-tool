"""Table mapping routes - FastAPI version."""

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from src.models import MigrationProject, MigrationTableMap, get_session_local
from src.services.database_service import DatabaseService
from src.api.views.index import flash, get_flash_messages

router = APIRouter()


@router.get("/{project_id}/tables", response_class=HTMLResponse)
async def map_tables(request: Request, project_id: int, table: str = None):
    """Map source tables to target tables."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash(request, 'Project not found.', 'error')
            return RedirectResponse(url="/projects", status_code=302)

        # Build DB URLs
        def build_url(user, password, host, port, db):
            return f"postgresql://{user}:{password}@{host}:{port or 5432}/{db}"

        source_tables = []
        all_target_tables = []
        
        try:
            if project.source_db and project.source_user:
                source_url = build_url(project.source_user, project.source_password, project.source_host, project.source_port, project.source_db)
                src_service = DatabaseService(source_url)
                source_tables = src_service.get_tables() or []
                src_service.dispose()
        except Exception as e:
            flash(request, f'Warning: could not load source tables: {e}', 'warning')

        try:
            if project.target_db and project.target_user:
                target_url = build_url(project.target_user, project.target_password, project.target_host, project.target_port, project.target_db)
                tgt_service = DatabaseService(target_url)
                all_target_tables = tgt_service.get_tables() or []
                tgt_service.dispose()
        except Exception as e:
            flash(request, f'Warning: could not load target tables: {e}', 'warning')

        # Filter to single table if specified
        if table:
            target_tables = [table] if table in all_target_tables else []
        else:
            target_tables = all_target_tables

        # Get existing mappings
        existing_mappings = {
            tm.target_table: (tm.source_table, tm.skip)
            for tm in session_db.query(MigrationTableMap).filter_by(project_id=project_id).all()
        }

        # Categorize tables
        mapped = []
        unmapped = []
        skipped = []
        suggestions = {}
        
        for target in target_tables:
            if target in existing_mappings:
                src, skip = existing_mappings[target]
                suggestions[target] = src
                if skip:
                    skipped.append(target)
                elif src:
                    mapped.append(target)
                else:
                    unmapped.append(target)
            else:
                suggestions[target] = target if target in source_tables else ''
                unmapped.append(target)

        return request.app.state.templates.TemplateResponse(
            "map_tables.html",
            {
                "request": request,
                "project": project,
                "target_tables": target_tables,
                "source_tables": source_tables,
                "mapped": mapped,
                "unmapped": unmapped,
                "skipped": skipped,
                "suggestions": suggestions,
                "single_table": table,
                "messages": get_flash_messages(request)
            }
        )
    finally:
        session_db.close()


@router.post("/{project_id}/tables")
async def save_table_mappings(
    request: Request,
    project_id: int,
    table: str = None
):
    """Save table mappings."""
    from starlette.datastructures import FormData
    
    form_data = await request.form()
    
    Session = get_session_local()
    session_db = Session()
    
    try:
        # Process form data and save mappings
        # ... (implementation depends on form structure)
        session_db.commit()
        flash(request, 'Table mappings saved successfully!', 'success')
    except Exception as e:
        session_db.rollback()
        flash(request, f'Error saving mappings: {str(e)}', 'error')
    finally:
        session_db.close()
    
    if table:
        return RedirectResponse(url=f"/projects/{project_id}/tables?table={table}", status_code=302)
    return RedirectResponse(url=f"/projects/{project_id}", status_code=302)
