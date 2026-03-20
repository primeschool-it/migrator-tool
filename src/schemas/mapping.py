"""Mapping Pydantic schemas."""

from typing import List, Optional, Dict, Any
from pydantic import BaseModel, ConfigDict


class ColumnMappingCreate(BaseModel):
    """Create column mapping."""
    source_column: Optional[str] = None
    target_column: str
    default_value: Optional[str] = None
    transformation: Optional[str] = None
    skip: bool = False


class ColumnMappingResponse(BaseModel):
    """Column mapping response."""
    model_config = ConfigDict(from_attributes=True)
    
    id: int
    source_column: Optional[str]
    target_column: str
    default_value: Optional[str]
    transformation: Optional[str]
    skip: bool


class TableMappingCreate(BaseModel):
    """Create table mapping."""
    source_table: str
    target_table: str
    skip: bool = False
    matching_columns: Optional[List[str]] = None


class TableMappingUpdate(BaseModel):
    """Update table mapping."""
    source_table: Optional[str] = None
    skip: Optional[bool] = None
    matching_columns: Optional[List[str]] = None
    id_mapping: Optional[Dict[str, int]] = None


class TableMappingResponse(BaseModel):
    """Table mapping response."""
    model_config = ConfigDict(from_attributes=True)
    
    id: int
    source_table: str
    target_table: str
    skip: bool
    matching_columns: Optional[List[str]]
    column_mappings: List[ColumnMappingResponse]
    column_progress: Optional[Dict[str, Any]] = None


class TableInfo(BaseModel):
    """Table information from database."""
    name: str
    row_count: Optional[int] = None
    columns: Optional[List[str]] = None


class AutoMapRequest(BaseModel):
    """Request to auto-map tables or columns."""
    matching_columns: Optional[List[str]] = None
    overwrite_existing: bool = False


class MigrationResult(BaseModel):
    """Result of migrating a table."""
    table: str
    success: bool
    source_rows: int = 0
    migrated_rows: int = 0
    message: str
    duration_seconds: float = 0.0
