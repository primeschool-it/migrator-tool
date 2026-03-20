"""Project schemas."""

from typing import Optional
from pydantic import BaseModel, Field, field_validator


ALLOWED_ODOO_VERSIONS = [
    '8.0', '9.0', '10.0', '11.0', '12.0',
    '13.0', '14.0', '15.0', '16.0', '17.0',
    '18.0', '19.0', '20.0'
]


class DatabaseConfigBase(BaseModel):
    """Base database configuration."""
    host: str = Field(default="localhost")
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(..., min_length=1)
    username: str = Field(..., min_length=1)
    password: str = Field(default="")
    
    @property
    def connection_string(self) -> str:
        return f"postgresql://{self.username}:{self.password}@{self.host}:{self.port}/{self.database}"


class ProjectBase(BaseModel):
    """Base project schema."""
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(default=None, max_length=1000)
    source_version: str = Field(...)
    target_version: str = Field(...)
    
    @field_validator('source_version', 'target_version')
    @classmethod
    def validate_version(cls, v: str) -> str:
        if v not in ALLOWED_ODOO_VERSIONS:
            raise ValueError(f"Version must be one of: {', '.join(ALLOWED_ODOO_VERSIONS)}")
        return v


class ProjectCreate(ProjectBase):
    """Schema for creating a new project."""
    # Source DB
    source_host: str = Field(default="localhost")
    source_port: int = Field(default=5432)
    source_db: str = Field(..., min_length=1)
    source_user: str = Field(..., min_length=1)
    source_password: str = Field(default="")
    
    # Target DB
    target_host: str = Field(default="localhost")
    target_port: int = Field(default=5432)
    target_db: str = Field(..., min_length=1)
    target_user: str = Field(..., min_length=1)
    target_password: str = Field(default="")
    
    # Template DB
    template_host: str = Field(default="localhost")
    template_port: int = Field(default=5432)
    template_db: str = Field(..., min_length=1)
    template_user: str = Field(..., min_length=1)
    template_password: str = Field(default="")
    
    # Postgres Admin
    pg_superuser: str = Field(..., min_length=1)
    pg_superpass: str = Field(default="")
    
    @field_validator('name')
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Project name cannot be empty")
        return v.strip()


class ProjectUpdate(ProjectBase):
    """Schema for updating a project."""
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    source_version: Optional[str] = Field(default=None)
    target_version: Optional[str] = Field(default=None)
    
    # All fields are optional for updates
    source_host: Optional[str] = Field(default=None)
    source_port: Optional[int] = Field(default=None)
    source_db: Optional[str] = Field(default=None)
    source_user: Optional[str] = Field(default=None)
    source_password: Optional[str] = Field(default=None)
    
    target_host: Optional[str] = Field(default=None)
    target_port: Optional[int] = Field(default=None)
    target_db: Optional[str] = Field(default=None)
    target_user: Optional[str] = Field(default=None)
    target_password: Optional[str] = Field(default=None)
    
    template_host: Optional[str] = Field(default=None)
    template_port: Optional[int] = Field(default=None)
    template_db: Optional[str] = Field(default=None)
    template_user: Optional[str] = Field(default=None)
    template_password: Optional[str] = Field(default=None)
    
    pg_superuser: Optional[str] = Field(default=None)
    pg_superpass: Optional[str] = Field(default=None)


class ProjectResponse(ProjectBase):
    """Schema for project response."""
    id: int
    source_host: str
    source_port: int
    source_db: str
    source_user: str
    target_host: str
    target_port: int
    target_db: str
    target_user: str
    template_host: str
    template_port: int
    template_db: str
    template_user: str
    pg_superuser: str
    
    class Config:
        from_attributes = True
