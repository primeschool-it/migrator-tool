"""Project repository pattern."""

from typing import Optional, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.project import Project
from src.schemas.project import ProjectCreate, ProjectUpdate


class ProjectRepository:
    """Repository for Project operations."""
    
    def __init__(self, session: AsyncSession):
        self.session = session
    
    async def get_by_id(self, project_id: int) -> Optional[Project]:
        """Get project by ID."""
        result = await self.session.execute(
            select(Project).where(Project.id == project_id)
        )
        return result.scalar_one_or_none()
    
    async def get_by_name(self, name: str) -> Optional[Project]:
        """Get project by name."""
        result = await self.session.execute(
            select(Project).where(Project.name == name)
        )
        return result.scalar_one_or_none()
    
    async def get_all(self) -> List[Project]:
        """Get all projects."""
        result = await self.session.execute(select(Project))
        return result.scalars().all()
    
    async def create(self, data: ProjectCreate) -> Project:
        """Create new project."""
        project = Project(
            name=data.name,
            description=data.description,
            source_version=data.source_version,
            target_version=data.target_version,
            source_host=data.source_host,
            source_port=data.source_port,
            source_db=data.source_db,
            source_user=data.source_user,
            source_password=data.source_password,
            target_host=data.target_host,
            target_port=data.target_port,
            target_db=data.target_db,
            target_user=data.target_user,
            target_password=data.target_password,
            template_host=data.template_host,
            template_port=data.template_port,
            template_db=data.template_db,
            template_user=data.template_user,
            template_password=data.template_password,
            pg_superuser=data.pg_superuser,
            pg_superpass=data.pg_superpass,
        )
        self.session.add(project)
        await self.session.commit()
        await self.session.refresh(project)
        return project
    
    async def update(self, project: Project, data: ProjectUpdate) -> Project:
        """Update project."""
        update_data = data.model_dump(exclude_unset=True)
        
        for field, value in update_data.items():
            setattr(project, field, value)
        
        await self.session.commit()
        await self.session.refresh(project)
        return project
    
    async def delete(self, project: Project) -> None:
        """Delete project."""
        await self.session.delete(project)
        await self.session.commit()
