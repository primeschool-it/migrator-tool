"""Database models."""

from typing import Optional, List
from sqlalchemy import (
    create_engine, Column, Integer, String, Text,
    ForeignKey, Boolean, UniqueConstraint, Index, text
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship, Session as SQLAlchemySession
from src.config import get_config

Base = declarative_base()


class MigrationProject(Base):
    """Migration project model."""
    
    __tablename__ = 'migration_project'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True, index=True)
    description = Column(Text)
    source_version = Column(String(50))
    target_version = Column(String(50))

    # Per-project database configuration (source/target/template + superuser)
    source_host = Column(String(255))
    source_port = Column(Integer, default=5432)
    source_db = Column(String(255))
    source_user = Column(String(255))
    source_password = Column(String(255))

    target_host = Column(String(255))
    target_port = Column(Integer, default=5432)
    target_db = Column(String(255))
    target_user = Column(String(255))
    target_password = Column(String(255))

    template_host = Column(String(255))
    template_port = Column(Integer, default=5432)
    template_db = Column(String(255))
    template_user = Column(String(255))
    template_password = Column(String(255))

    pg_superuser = Column(String(255))
    pg_superpass = Column(String(255))
    
    # Relationships
    table_maps = relationship(
        'MigrationTableMap',
        back_populates='project',
        cascade='all, delete-orphan',
        lazy='dynamic'
    )
    
    def __repr__(self) -> str:
        return f"<MigrationProject(id={self.id}, name='{self.name}')>"


class MigrationTableMap(Base):
    """Table mapping model."""
    
    __tablename__ = 'migration_table_map'
    
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey('migration_project.id', ondelete='CASCADE'), nullable=False, index=True)
    source_table = Column(String(255), nullable=False)
    target_table = Column(String(255), nullable=False)
    skip = Column(Boolean, default=False, nullable=False)
    
    # Relationships
    project = relationship('MigrationProject', back_populates='table_maps')
    column_maps = relationship(
        'MigrationColumnMap',
        back_populates='table_map',
        cascade='all, delete-orphan',
        lazy='dynamic'
    )
    
    # Constraints
    __table_args__ = (
        UniqueConstraint('project_id', 'target_table', name='uq_project_target_table'),
        Index('idx_table_map_project', 'project_id'),
    )
    
    def __repr__(self) -> str:
        return f"<MigrationTableMap(id={self.id}, source='{self.source_table}', target='{self.target_table}')>"


class MigrationColumnMap(Base):
    """Column mapping model."""
    
    __tablename__ = 'migration_column_map'
    
    id = Column(Integer, primary_key=True)
    table_map_id = Column(Integer, ForeignKey('migration_table_map.id', ondelete='CASCADE'), nullable=False, index=True)
    source_column = Column(String(255), nullable=False)
    target_column = Column(String(255), nullable=False)
    transform_code = Column(String(100), ForeignKey('migration_transform.code'))
    default_value = Column(String(500))
    skip = Column(Boolean, default=False, nullable=False)
    
    # Relationships
    table_map = relationship('MigrationTableMap', back_populates='column_maps')
    transform = relationship('MigrationTransform')
    
    # Constraints
    __table_args__ = (
        UniqueConstraint('table_map_id', 'target_column', name='uq_table_target_column'),
        Index('idx_column_map_table', 'table_map_id'),
    )
    
    def __repr__(self) -> str:
        return f"<MigrationColumnMap(id={self.id}, source='{self.source_column}', target='{self.target_column}')>"


class MigrationTransform(Base):
    """Transformation function registry."""
    
    __tablename__ = 'migration_transform'
    
    code = Column(String(100), primary_key=True)
    description = Column(Text, nullable=False)
    function_body = Column(Text)
    
    def __repr__(self) -> str:
        return f"<MigrationTransform(code='{self.code}')>"

from sqlalchemy.types import JSON as SA_JSON

# Store data mapping results as JSON per project/table
class TableDataMapping(Base):
    __tablename__ = 'table_data_mapping'
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey('migration_project.id', ondelete='CASCADE'), nullable=False, index=True)
    table_name = Column(String(255), nullable=False, index=True)
    mapping_json = Column(SA_JSON, nullable=False)
    # Optionally: timestamp, user, etc.
    __table_args__ = (
        UniqueConstraint('project_id', 'table_name', name='uq_project_table_data_mapping'),
    )

class DatabaseConfig(Base):
    """Database configuration model."""
    
    __tablename__ = 'database_config'
    
    id = Column(Integer, primary_key=True)
    source_host = Column(String(255), nullable=False)
    source_port = Column(Integer, default=5432, nullable=False)
    source_db = Column(String(255), nullable=False)
    source_user = Column(String(255), nullable=False)
    source_password = Column(String(255), nullable=False)  # Should be encrypted in production
    target_host = Column(String(255), nullable=False)
    target_port = Column(Integer, default=5432, nullable=False)
    target_db = Column(String(255), nullable=False)
    target_user = Column(String(255), nullable=False)
    target_password = Column(String(255), nullable=False)  # Should be encrypted in production
    
    template_host = Column(String(255), nullable=False, default='')
    template_port = Column(Integer, default=5432, nullable=False)
    template_db = Column(String(255), nullable=False, default='')
    template_user = Column(String(255), nullable=False, default='')
    template_password = Column(String(255), nullable=False, default='')
    pg_superuser = Column(String(255), nullable=True, default='')
    pg_superpass = Column(String(255), nullable=True, default='')

    def __repr__(self) -> str:
        return f"<DatabaseConfig(source={self.source_db}, target={self.target_db}, template={self.template_db})>"


class SourceTable(Base):
    """Source database table registry."""
    
    __tablename__ = 'source_table'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True, index=True)
    
    def __repr__(self) -> str:
        return f"<SourceTable(name='{self.name}')>"


class TargetTable(Base):
    """Target database table registry."""
    
    __tablename__ = 'target_table'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True, index=True)
    
    def __repr__(self) -> str:
        return f"<TargetTable(name='{self.name}')>"


# Database engine and session management
_engine = None
_SessionLocal = None


def get_engine():
    """Get database engine with connection pooling."""
    global _engine
    if _engine is None:
        config = get_config()
        _engine = create_engine(
            config.DATABASE_URL,
            pool_size=5,
            max_overflow=10,
            pool_pre_ping=True,
            echo=config.DEBUG
        )
    return _engine


def get_session_local():
    """Get session factory."""
    global _SessionLocal
    if _SessionLocal is None:
        engine = get_engine()
        _SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return _SessionLocal


def get_db() -> SQLAlchemySession:
    """
    Get database session.
    
    Yields:
        Database session
    """
    SessionLocal = get_session_local()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Initialize database tables."""
    engine = get_engine()
    Base.metadata.create_all(engine)

    # Ensure new columns on existing tables are present (simple auto-migration).
    # SQLAlchemy's create_all() does not ALTER existing tables, so we add
    # the per-project DB config columns for MigrationProject here using
    # idempotent ADD COLUMN IF NOT EXISTS statements.
    with engine.begin() as conn:
        conn.execute(text("""
            ALTER TABLE migration_project
                ADD COLUMN IF NOT EXISTS source_host varchar(255),
                ADD COLUMN IF NOT EXISTS source_port integer,
                ADD COLUMN IF NOT EXISTS source_db varchar(255),
                ADD COLUMN IF NOT EXISTS source_user varchar(255),
                ADD COLUMN IF NOT EXISTS source_password varchar(255),
                ADD COLUMN IF NOT EXISTS target_host varchar(255),
                ADD COLUMN IF NOT EXISTS target_port integer,
                ADD COLUMN IF NOT EXISTS target_db varchar(255),
                ADD COLUMN IF NOT EXISTS target_user varchar(255),
                ADD COLUMN IF NOT EXISTS target_password varchar(255),
                ADD COLUMN IF NOT EXISTS template_host varchar(255),
                ADD COLUMN IF NOT EXISTS template_port integer,
                ADD COLUMN IF NOT EXISTS template_db varchar(255),
                ADD COLUMN IF NOT EXISTS template_user varchar(255),
                ADD COLUMN IF NOT EXISTS template_password varchar(255),
                ADD COLUMN IF NOT EXISTS pg_superuser varchar(255),
                ADD COLUMN IF NOT EXISTS pg_superpass varchar(255);
        """))


# Legacy compatibility
Session = get_session_local
engine = get_engine()

# SQLAlchemy 2.0 compatible async support (optional)
try:
    from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
    from src.config import get_settings
    
    settings = get_settings()
    async_engine = create_async_engine(
        settings.async_database_url,
        pool_size=5,
        max_overflow=10,
        pool_pre_ping=True,
        echo=settings.debug
    )
    AsyncSessionLocal = async_sessionmaker(async_engine, expire_on_commit=False)
    
    async def get_async_db():
        async with AsyncSessionLocal() as session:
            yield session
            
except Exception:
    # Async not available, fall back to sync
    async_engine = None
    AsyncSessionLocal = None
    get_async_db = None
