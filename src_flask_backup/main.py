"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

from src.config import get_settings
from src.models import init_db
from src.api.routes import router as api_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan events."""
    # Startup
    print("🚀 Starting up...")
    init_db()
    yield
    # Shutdown
    print("🛑 Shutting down...")


def create_app() -> FastAPI:
    """Create and configure FastAPI application."""
    settings = get_settings()
    
    app = FastAPI(
        title=settings.app_name,
        description="Modern database migration tool for Odoo",
        version="2.0.0",
        debug=settings.debug,
        lifespan=lifespan,
    )
    
    # Session middleware for flash messages
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="migration_session"
    )
    
    # Templates
    templates = Jinja2Templates(directory="templates")
    app.state.templates = templates
    
    # Mount static files if needed
    # app.mount("/static", StaticFiles(directory="static"), name="static")
    
    # Include API routes
    app.include_router(api_router)
    
    # Root redirect
    @app.get("/", response_class=HTMLResponse)
    async def root(request: Request):
        """Redirect to projects page."""
        return RedirectResponse(url="/projects", status_code=302)
    
    return app


# Create app instance
app = create_app()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "src.main:app",
        host="127.0.0.1",
        port=5000,
        reload=True,
        log_level="info"
    )
