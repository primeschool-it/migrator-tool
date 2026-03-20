"""Application configuration using Pydantic Settings."""

from functools import lru_cache
from typing import Optional

from pydantic import Field, PostgresDsn, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )
    
    # Application
    app_name: str = Field(default="Odoo Migration Tool")
    debug: bool = Field(default=False)
    secret_key: str = Field(default="dev-secret-key-change-in-production")
    
    # Database
    database_url: str = Field(
        default="postgresql://postgres:postgres@localhost:5432/migration_tool",
        alias="DATABASE_URL"
    )
    
    # Optional: Redis for Celery
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        alias="REDIS_URL"
    )
    
    @computed_field
    @property
    def async_database_url(self) -> str:
        """Convert PostgreSQL URL to async version."""
        return self.database_url.replace("postgresql://", "postgresql+asyncpg://")


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


# Legacy compatibility
class Config:
    """Legacy config class for backward compatibility."""
    
    def __init__(self):
        self.settings = get_settings()
    
    @property
    def DATABASE_URL(self) -> str:
        return self.settings.database_url
    
    @property
    def DEBUG(self) -> bool:
        return self.settings.debug
    
    @property
    def SECRET_KEY(self) -> str:
        return self.settings.secret_key


def get_config() -> Config:
    """Get legacy config instance."""
    return Config()
