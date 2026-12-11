"""Mapping models with SQLAlchemy 2.0."""

from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import ForeignKey, String, Text, Boolean, JSON, DateTime, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base

if TYPE_CHECKING:
    from src.models.project import Project


class TableMapping(Base):
    """Table to table mapping."""
    
    __tablename__ = "table_mappings"
    
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    
    source_table: Mapped[Optional[str]] = mapped_column(String(255), default=None, nullable=True)
    target_table: Mapped[str] = mapped_column(String(255))
    skip: Mapped[bool] = mapped_column(Boolean, default=False)
    
    # Table type detection
    is_m2m: Mapped[bool] = mapped_column(Boolean, default=False)  # Many-to-many linking table

    # What kind of table this is - decides whether, in which stage and how it migrates.
    # See src/services/table_types.py. NULL = not classified yet (old behaviour).
    table_type: Mapped[Optional[str]] = mapped_column(String(20), default=None, nullable=True)
    type_reason: Mapped[Optional[str]] = mapped_column(Text, default=None, nullable=True)
    # A source row matching an existing target row: overwrite / fill_empty / keep_target.
    # NULL = the type's default.
    on_match: Mapped[Optional[str]] = mapped_column(String(20), default=None, nullable=True)
    # Rows owned by a parent (payment term lines) whose parent matched a template row
    # that already has its own lines: add / keep_template / replace. NULL = default
    # (table_types.default_matched_lines).
    matched_lines: Mapped[Optional[str]] = mapped_column(String(20), default=None, nullable=True)

    # Matching columns for ID mapping
    matching_columns: Mapped[Optional[List[str]]] = mapped_column(JSON, default=None)
    id_mapping: Mapped[Optional[dict]] = mapped_column(JSON, default=None)  # {target_id: source_id}
    
    # Relationships
    project: Mapped["Project"] = relationship("Project", back_populates="table_mappings")
    column_mappings: Mapped[List["ColumnMapping"]] = relationship(
        "ColumnMapping",
        back_populates="table_mapping",
        cascade="all, delete-orphan",
        lazy="selectin"
    )
    
    def __repr__(self) -> str:
        return f"<TableMapping({self.source_table} -> {self.target_table})>"


class ColumnMapping(Base):
    """Column to column mapping within a table."""
    
    __tablename__ = "column_mappings"
    
    id: Mapped[int] = mapped_column(primary_key=True)
    table_mapping_id: Mapped[int] = mapped_column(ForeignKey("table_mappings.id", ondelete="CASCADE"))
    
    source_column: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    target_column: Mapped[str] = mapped_column(String(255))
    default_value: Mapped[Optional[str]] = mapped_column(Text, default=None)
    transformation: Mapped[Optional[str]] = mapped_column(String(100), default=None)
    skip: Mapped[bool] = mapped_column(Boolean, default=False)
    
    # Target column metadata
    is_nullable: Mapped[Optional[bool]] = mapped_column(Boolean, default=True)
    data_type: Mapped[Optional[str]] = mapped_column(String(100), default=None)
    
    # Relationships
    table_mapping: Mapped["TableMapping"] = relationship("TableMapping", back_populates="column_mappings")
    
    def __repr__(self) -> str:
        return f"<ColumnMapping({self.source_column or 'NULL'} -> {self.target_column})>"


class MigrationLog(Base):
    """Log of migration runs."""
    
    __tablename__ = "migration_logs"
    
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    table_name: Mapped[str] = mapped_column(String(255))
    
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    
    source_rows: Mapped[int] = mapped_column(Integer, default=0)
    migrated_rows: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending, running, complete, error
    error_message: Mapped[Optional[str]] = mapped_column(Text, default=None)
