"""Project models with SQLAlchemy 2.0."""

from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import ForeignKey, String, Text, Integer, Boolean, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base

if TYPE_CHECKING:
    from src.models.mapping import TableMapping, ColumnMapping
    from src.models.workflow import MigrationWorkflow


class Project(Base):
    """Migration project model."""
    
    __tablename__ = "projects"
    
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), 
        server_default=func.now(),
        onupdate=func.now()
    )
    
    # Version info
    source_version: Mapped[str] = mapped_column(String(10))
    target_version: Mapped[str] = mapped_column(String(10))
    
    # Source database
    source_host: Mapped[str] = mapped_column(String(255), default="localhost")
    source_port: Mapped[int] = mapped_column(Integer, default=5432)
    source_db: Mapped[str] = mapped_column(String(255))
    source_user: Mapped[str] = mapped_column(String(255))
    source_password: Mapped[str] = mapped_column(String(255))
    
    # Target database
    target_host: Mapped[str] = mapped_column(String(255), default="localhost")
    target_port: Mapped[int] = mapped_column(Integer, default=5432)
    target_db: Mapped[str] = mapped_column(String(255))
    target_user: Mapped[str] = mapped_column(String(255))
    target_password: Mapped[str] = mapped_column(String(255))
    
    # Template database
    template_host: Mapped[str] = mapped_column(String(255), default="localhost")
    template_port: Mapped[int] = mapped_column(Integer, default=5432)
    template_db: Mapped[str] = mapped_column(String(255))
    template_user: Mapped[str] = mapped_column(String(255))
    template_password: Mapped[str] = mapped_column(String(255))
    
    # Admin credentials
    pg_superuser: Mapped[str] = mapped_column(String(255))
    pg_superpass: Mapped[str] = mapped_column(String(255))
    
    # Target Odoo credentials (for fetching defaults)
    target_odoo_url: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    target_odoo_db: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    target_odoo_user: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    target_odoo_password: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    
    # How many rows go into one executemany when loading a table. Bigger means
    # fewer round trips and a faster run; smaller means less memory per batch and
    # more points where the event loop is handed back, so the UI stays answerable.
    batch_size: Mapped[int] = mapped_column(Integer, default=10000, server_default="10000")

    # Where the TARGET version's Odoo source lives, for reading field defaults the
    # schema does not declare and a live Odoo cannot be asked for. Comma- or
    # colon-separated addons paths.
    odoo_source_path: Mapped[Optional[str]] = mapped_column(String(1000), default=None)

    # Attachments' files (see services/filestore.py): the source database's filestore
    # folder (on this machine, or over SSH) and the target database's, copied by rsync.
    filestore_source_kind: Mapped[Optional[str]] = mapped_column(String(10), default=None)  # local | ssh
    filestore_source_host: Mapped[Optional[str]] = mapped_column(String(255), default=None)  # user@host[:port]
    filestore_source_path: Mapped[Optional[str]] = mapped_column(String(1000), default=None)
    filestore_target_path: Mapped[Optional[str]] = mapped_column(String(1000), default=None)

    # Upgrade source (services/version_steps.py): the client's real source, kept while
    # source_db / source_version point at the staging copy brought up to the target version.
    original_source_db: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    original_source_version: Mapped[Optional[str]] = mapped_column(String(10), default=None)

    # Database preparation status
    is_prepared: Mapped[bool] = mapped_column(Boolean, default=False)
    prepared_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    prepared_tables_count: Mapped[int] = mapped_column(Integer, default=0)
    
    # Relationships
    table_mappings: Mapped[List["TableMapping"]] = relationship(
        "TableMapping",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin"
    )
    workflow: Mapped[Optional["MigrationWorkflow"]] = relationship(
        "MigrationWorkflow",
        back_populates="project",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="selectin"
    )
    
    def __repr__(self) -> str:
        return f"<Project(id={self.id}, name='{self.name}')>"
