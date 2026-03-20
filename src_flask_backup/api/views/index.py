"""Index and home page routes - FastAPI version."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from src.models import MigrationProject, get_session_local

router = APIRouter()


def get_flash_messages(request: Request):
    """Get and clear flash messages from session."""
    messages = request.session.get("_flashes", [])
    request.session.pop("_flashes", None)
    return messages


def flash(request: Request, message: str, category: str = "info"):
    """Add flash message to session."""
    if "_flashes" not in request.session:
        request.session["_flashes"] = []
    request.session["_flashes"].append({"message": message, "category": category})


@router.get("/projects", response_class=HTMLResponse)
async def index(request: Request):
    """Display home page with list of projects."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        projects = session_db.query(MigrationProject).all()
        return request.app.state.templates.TemplateResponse(
            "index.html",
            {
                "request": request,
                "projects": projects,
                "messages": get_flash_messages(request)
            }
        )
    except Exception as e:
        return request.app.state.templates.TemplateResponse(
            "index.html",
            {
                "request": request,
                "projects": [],
                "error": str(e),
                "messages": get_flash_messages(request)
            }
        )
    finally:
        session_db.close()


@router.get("/", response_class=HTMLResponse)
async def root_redirect(request: Request):
    """Redirect root to projects."""
    return RedirectResponse(url="/projects", status_code=302)
