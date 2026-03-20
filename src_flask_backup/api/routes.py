"""API routes and router registration."""

from fastapi import APIRouter

from src.api.views import index, project, table

# Create main router
router = APIRouter()

# Include sub-routers
router.include_router(index.router, prefix="", tags=["index"])
router.include_router(project.router, prefix="/projects", tags=["projects"])
router.include_router(table.router, prefix="/projects", tags=["tables"])
