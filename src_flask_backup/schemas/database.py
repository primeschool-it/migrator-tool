"""Database configuration schemas."""

from pydantic import BaseModel, Field


class DatabaseConfigSchema(BaseModel):
    """Database connection configuration."""
    host: str = Field(default="localhost")
    port: int = Field(default=5432)
    database: str = Field(..., min_length=1)
    username: str = Field(..., min_length=1)
    password: str = Field(default="")


class DatabaseTestResult(BaseModel):
    """Result of database connection test."""
    success: bool
    message: str
    database_type: str  # 'source', 'target', or 'template'
