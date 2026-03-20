"""Application configuration using Pydantic Settings v2."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, PostgresDsn, computed_field
from pydantic import BaseModel


class Settings(BaseModel):
    """Application settings with validation."""
    
    # App
    app_name: str = "Odoo Migrator Pro"
    app_version: str = "3.0.0"
    debug: bool = Field(default=False)
    
    # Security
    secret_key: str = Field(default="change-me-in-production")
    
    # Database
    database_url: PostgresDsn = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/migrator"
    )
    
    # Connection Pool
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=100)
    
    # Migration
    default_batch_size: int = Field(default=10000, ge=100, le=100000)
    max_workers: int = Field(default=4, ge=1, le=16)
    
    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    structured_logs: bool = Field(default=False)
    
    @computed_field
    @property
    def sync_database_url(self) -> str:
        """Get sync database URL for migrations."""
        return str(self.database_url).replace("+asyncpg", "")
    
    @computed_field
    @property
    def template_dir(self) -> Path:
        """Get templates directory."""
        # Look for templates in project root (where they actually are)
        return Path(__file__).parent.parent.parent / "templates"


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
