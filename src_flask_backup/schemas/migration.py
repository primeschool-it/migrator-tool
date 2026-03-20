"""Migration-related schemas."""

from typing import Optional, Dict, Any
from pydantic import BaseModel, Field


class TableMappingSchema(BaseModel):
    """Schema for table mapping."""
    source_table: str
    target_table: str
    skip: bool = False


class ColumnMappingSchema(BaseModel):
    """Schema for column mapping."""
    source_column: Optional[str] = None
    target_column: str
    default_value: Optional[str] = None
    skip: bool = False


class MigrationStatus(BaseModel):
    """Migration progress status."""
    project_id: int
    table_name: str
    status: str  # 'pending', 'running', 'complete', 'error'
    source_rows: Optional[int] = None
    migrated_rows: Optional[int] = None
    percent: float = 0.0
    message: Optional[str] = None


class DashboardStats(BaseModel):
    """Dashboard statistics."""
    complete: int = 0
    partial: int = 0
    skipped: int = 0
    unmapped: int = 0
    missing_source: int = 0
    total: int = 0


class MigrationSummary(BaseModel):
    """Overall migration summary."""
    source_rows: int = 0
    migrated_rows: int = 0
    percent: float = 0.0
