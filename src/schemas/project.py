"""Project Pydantic schemas with v2."""

from datetime import datetime
from typing import List, Optional, Literal

from pydantic import BaseModel, Field, field_validator, ConfigDict


# The one list of Odoo versions. The project forms render their dropdowns from it (it is a
# Jinja global, see src/api/main.py), so adding a version is this line and nothing else.
ALLOWED_VERSIONS = [f"{major}.0" for major in range(8, 23)]  # 8.0 .. 22.0


class DatabaseConfig(BaseModel):
    """Database connection configuration."""
    model_config = ConfigDict(frozen=True)
    
    host: str = Field(default="localhost", min_length=1)
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(..., min_length=1, max_length=255)
    username: str = Field(..., min_length=1, max_length=255)
    password: str = Field(default="", max_length=255)
    
    @property
    def connection_string(self) -> str:
        return f"postgresql://{self.username}:{self.password}@{self.host}:{self.port}/{self.database}"


class ProjectBase(BaseModel):
    """Base project schema."""
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(default=None, max_length=1000)
    source_version: str = Field(...)
    target_version: str = Field(...)
    
    @field_validator("source_version", "target_version")
    @classmethod
    def validate_version(cls, v: str) -> str:
        if v not in ALLOWED_VERSIONS:
            raise ValueError(f"Version must be one of: {', '.join(ALLOWED_VERSIONS)}")
        return v


class ProjectCreate(ProjectBase):
    """Create project request."""
    # Source
    source_host: str = Field(default="localhost")
    source_port: int = Field(default=5432)
    source_db: str = Field(..., min_length=1)
    source_user: str = Field(..., min_length=1)
    source_password: str = Field(default="")
    
    # Target
    target_host: str = Field(default="localhost")
    target_port: int = Field(default=5432)
    target_db: str = Field(..., min_length=1)
    target_user: str = Field(..., min_length=1)
    target_password: str = Field(default="")
    
    # Template
    template_host: str = Field(default="localhost")
    template_port: int = Field(default=5432)
    template_db: str = Field(..., min_length=1)
    template_user: str = Field(..., min_length=1)
    template_password: str = Field(default="")
    
    # Admin
    pg_superuser: str = Field(..., min_length=1)
    pg_superpass: str = Field(default="")


class ProjectUpdate(BaseModel):
    """Update project request - all fields optional."""
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = Field(default=None, max_length=1000)
    source_version: Optional[str] = Field(default=None)
    target_version: Optional[str] = Field(default=None)
    
    # Source
    source_host: Optional[str] = Field(default=None)
    source_port: Optional[int] = Field(default=None)
    source_db: Optional[str] = Field(default=None)
    source_user: Optional[str] = Field(default=None)
    source_password: Optional[str] = Field(default=None)
    
    # Target
    target_host: Optional[str] = Field(default=None)
    target_port: Optional[int] = Field(default=None)
    target_db: Optional[str] = Field(default=None)
    target_user: Optional[str] = Field(default=None)
    target_password: Optional[str] = Field(default=None)
    
    # Template
    template_host: Optional[str] = Field(default=None)
    template_port: Optional[int] = Field(default=None)
    template_db: Optional[str] = Field(default=None)
    template_user: Optional[str] = Field(default=None)
    template_password: Optional[str] = Field(default=None)
    
    # Admin
    pg_superpass: Optional[str] = Field(default=None)

    # Rows per executemany when loading a table
    batch_size: Optional[int] = Field(default=None, ge=1, le=1000000)

    # Live Odoo, used only for the field-defaults lookup
    target_odoo_url: Optional[str] = Field(default=None)
    target_odoo_db: Optional[str] = Field(default=None)
    target_odoo_user: Optional[str] = Field(default=None)
    target_odoo_password: Optional[str] = Field(default=None)

    # Odoo source checkout matching the target version
    odoo_source_path: Optional[str] = Field(default=None)

    # Filestore folders (attachments' files), copied by rsync
    filestore_source_kind: Optional[str] = Field(default=None)
    filestore_source_host: Optional[str] = Field(default=None)
    filestore_source_path: Optional[str] = Field(default=None)
    filestore_target_path: Optional[str] = Field(default=None)

    @field_validator("target_odoo_url", "odoo_source_path", "filestore_source_path",
                     "filestore_target_path")
    @classmethod
    def drop_trailing_slash(cls, v: Optional[str]) -> Optional[str]:
        """'http://x.localhost/' and '/srv/filestore/' are saved without the end slash."""
        return trim_slash(v)


def trim_slash(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    v = v.strip()
    if len(v) > 1 and v.endswith("/") and not v.endswith("://"):
        v = v.rstrip("/") or "/"
    return v or None


class ProjectResponse(ProjectBase):
    """Project response with all data."""
    model_config = ConfigDict(from_attributes=True)
    
    id: int
    created_at: datetime
    updated_at: datetime
    
    # Source
    source_host: str
    source_port: int
    source_db: str
    source_user: str
    
    # Target
    target_host: str
    target_port: int
    target_db: str
    target_user: str
    
    # Template
    template_host: str
    template_port: int
    template_db: str
    template_user: str
    
    # Admin
    pg_superuser: str


class ProjectList(BaseModel):
    """List of projects response."""
    projects: List[ProjectResponse]
    total: int


class DashboardStats(BaseModel):
    """Project dashboard statistics."""
    complete: int = 0
    partial: int = 0
    skipped: int = 0
    unmapped: int = 0
    total: int = 0
    mapping_progress: float = 0.0
    migration_progress: float = 0.0
