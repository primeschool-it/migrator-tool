"""Database session management with async support."""

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

from src.core.config import get_settings
from src.core.logging import get_logger

logger = get_logger(__name__)

settings = get_settings()

# Create async engine
engine = create_async_engine(
    str(settings.database_url),
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_pre_ping=True,
    echo=settings.debug,
    future=True,
)

# Create session factory
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Get database session for dependency injection."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


@asynccontextmanager
async def get_db_context() -> AsyncGenerator[AsyncSession, None]:
    """Get database session as context manager."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


def _add_missing_columns(conn) -> list:
    """Add model columns that the live tables do not have yet. Returns what it added.

    `create_all` only creates tables that are absent; it never touches one that
    already exists. With no alembic in the project, adding a field to a model would
    otherwise leave every query selecting a column that is not there. This closes
    that gap for the only safe case - a **new, nullable-or-defaulted column**.

    Deliberately does nothing else: no drops, no type changes, no renames. Those
    need a real migration and a decision about the existing rows.
    """
    from sqlalchemy import inspect
    from sqlalchemy.schema import CreateColumn

    from src.db.base import Base

    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())
    added = []

    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue  # create_all just made it, with every column
        present = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in present:
                continue
            if not column.nullable and column.server_default is None:
                # Would fail on any existing row. Left for a real migration.
                logger.warning(
                    "Skipping NOT NULL column without a default: %s.%s",
                    table.name, column.name,
                )
                continue
            ddl = CreateColumn(column).compile(dialect=conn.dialect)
            conn.exec_driver_sql(f'ALTER TABLE "{table.name}" ADD COLUMN {ddl}')
            added.append(f"{table.name}.{column.name}")

    return added


async def init_db() -> None:
    """Initialize database tables."""
    from src.db.base import Base

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        added = await conn.run_sync(_add_missing_columns)
        if added:
            logger.info("Added missing columns: %s", ", ".join(added))


async def drop_db() -> None:
    """Drop all tables (use with caution)."""
    from src.db.base import Base
    
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
