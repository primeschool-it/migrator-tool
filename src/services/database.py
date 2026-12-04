"""Database service with async support."""

from typing import List, Optional, Dict, Any, AsyncGenerator
from contextlib import asynccontextmanager

import asyncpg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.logging import get_logger

logger = get_logger(__name__)


class DatabaseService:
    """Service for database operations."""
    
    def __init__(self, connection_string: str):
        self.connection_string = connection_string
        self.pool: Optional[asyncpg.Pool] = None
    
    async def connect(self) -> None:
        """Create connection pool."""
        self.pool = await asyncpg.create_pool(
            self.connection_string,
            min_size=2,
            max_size=10,
            command_timeout=60,
        )
        logger.info("Database connected")
    
    async def disconnect(self) -> None:
        """Close connection pool."""
        if self.pool:
            await self.pool.close()
            logger.info("database_disconnected")
    
    async def test_connection(self) -> tuple[bool, Optional[str]]:
        """Test database connection."""
        try:
            async with self.pool.acquire() as conn:
                await conn.fetchval("SELECT 1")
            return True, None
        except Exception as e:
            return False, str(e)
    
    async def get_tables(self, schema: str = "public") -> List[str]:
        """Get list of tables."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT table_name 
                FROM information_schema.tables 
                WHERE table_schema = $1 
                AND table_type = 'BASE TABLE'
                ORDER BY table_name
                """,
                schema
            )
            return [row["table_name"] for row in rows]
    
    async def get_columns(self, table: str, schema: str = "public") -> List[Dict[str, Any]]:
        """Get columns for a table."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT 
                    column_name,
                    data_type,
                    is_nullable = 'YES' as is_nullable,
                    column_default,
                    character_maximum_length
                FROM information_schema.columns
                WHERE table_schema = $1
                AND table_name = $2
                ORDER BY ordinal_position
                """,
                schema, table
            )
            return [dict(row) for row in rows]
    
    async def get_m2m_relation_tables(self) -> set:
        """Get set of many-to-many relation table names from Odoo metadata."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT DISTINCT relation_table 
                FROM ir_model_fields 
                WHERE ttype = 'many2many' 
                AND relation_table IS NOT NULL
                """
            )
            return {row["relation_table"] for row in rows if row["relation_table"]}
    
    async def get_row_count(self, table: str) -> int:
        """Get row count for a table."""
        async with self.pool.acquire() as conn:
            # Use execute for count to avoid issues with quoted table names
            result = await conn.fetchval(f'SELECT COUNT(*) FROM "{table}"')
            return result
    
    async def execute(self, query: str, *args) -> None:
        """Execute query."""
        async with self.pool.acquire() as conn:
            await conn.execute(query, *args)
    
    async def executemany(self, query: str, args_list: List[tuple]) -> None:
        """Run one statement over many argument sets on a single connection.

        The point is the round trips: `execute` in a loop pays one network
        round trip per row and holds the pool connection for the whole run,
        which is what made a large table both slow and able to starve the rest
        of the app. asyncpg prepares the statement once and pipelines the
        arguments.
        """
        if not args_list:
            return
        async with self.pool.acquire() as conn:
            await conn.executemany(query, args_list)

    async def fetch(self, query: str, *args) -> List[asyncpg.Record]:
        """Fetch rows."""
        async with self.pool.acquire() as conn:
            return await conn.fetch(query, *args)
    
    async def fetchrow(self, query: str, *args) -> Optional[asyncpg.Record]:
        """Fetch single row."""
        async with self.pool.acquire() as conn:
            return await conn.fetchrow(query, *args)

    async def fetchval(self, query: str, *args) -> Any:
        """Fetch a single value. TransactionalDb has it too - callers use either."""
        async with self.pool.acquire() as conn:
            return await conn.fetchval(query, *args)

    @asynccontextmanager
    async def transaction(self):
        """Transaction context manager."""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                yield conn

    @asynccontextmanager
    async def atomic(self):
        """`async with target_db.atomic() as tx:` - everything done through `tx` commits
        together at the end of the block, or not at all: an exception,
        RollbackRequested, a killed process or a dropped connection all leave the
        database as it was. `tx` has this class's interface (see TransactionalDb)."""
        async with self.pool.acquire() as conn:
            tr = conn.transaction()
            await tr.start()
            try:
                yield TransactionalDb(conn)
            except BaseException:
                await tr.rollback()
                raise
            else:
                await tr.commit()


class ProjectDatabaseService:
    """Database service for a specific project."""
    
    def __init__(self, project):
        self.project = project
        self.source: Optional[DatabaseService] = None
        self.target: Optional[DatabaseService] = None
        self.template: Optional[DatabaseService] = None
    
    async def connect_all(self) -> Dict[str, tuple[bool, Optional[str]]]:
        """Connect to all databases and return status."""
        results = {}
        
        # Source
        try:
            self.source = DatabaseService(self._source_conn_string)
            await self.source.connect()
            results["source"] = await self.source.test_connection()
        except Exception as e:
            results["source"] = (False, str(e))
        
        # Target
        try:
            self.target = DatabaseService(self._target_conn_string)
            await self.target.connect()
            results["target"] = await self.target.test_connection()
        except Exception as e:
            results["target"] = (False, str(e))
        
        # Template (optional)
        if self.project.template_db:
            try:
                self.template = DatabaseService(self._template_conn_string)
                await self.template.connect()
                results["template"] = await self.template.test_connection()
            except Exception as e:
                results["template"] = (False, str(e))
        
        return results
    
    async def disconnect_all(self) -> None:
        """Disconnect from all databases."""
        if self.source:
            await self.source.disconnect()
        if self.target:
            await self.target.disconnect()
        if self.template:
            await self.template.disconnect()
    
    @property
    def _source_conn_string(self) -> str:
        return (
            f"postgresql://{self.project.source_user}:{self.project.source_password}"
            f"@{self.project.source_host}:{self.project.source_port}/{self.project.source_db}"
        )
    
    @property
    def _target_conn_string(self) -> str:
        return (
            f"postgresql://{self.project.target_user}:{self.project.target_password}"
            f"@{self.project.target_host}:{self.project.target_port}/{self.project.target_db}"
        )
    
    @property
    def _template_conn_string(self) -> str:
        return (
            f"postgresql://{self.project.template_user}:{self.project.template_password}"
            f"@{self.project.template_host}:{self.project.template_port}/{self.project.template_db}"
        )


class RollbackRequested(Exception):
    """Raised inside `DatabaseService.atomic()` to undo the whole block on purpose."""


class TransactionalDb:
    """The DatabaseService interface over ONE connection inside ONE transaction.

    Migration code is written against DatabaseService, whose methods each borrow a
    pool connection - so every statement autocommitted on its own, and a run that died
    halfway left the target holding source ids that mean something else. Passing this
    instead makes the whole block atomic without touching that code.

    Every statement runs in its own savepoint. In Postgres one failed statement aborts
    the entire transaction - including failures the code catches on purpose (a
    constraint that cannot be re-added, a catalog table a non-Odoo database lacks).
    The savepoint confines such a failure to its own statement, so caught errors stay
    harmless exactly as they were in autocommit mode.
    """

    def __init__(self, conn):
        self.conn = conn

    async def _guarded(self, fn, *args):
        async with self.conn.transaction():  # nested: a savepoint
            return await fn(*args)

    async def fetch(self, query: str, *args):
        return await self._guarded(self.conn.fetch, query, *args)

    async def fetchrow(self, query: str, *args):
        return await self._guarded(self.conn.fetchrow, query, *args)

    async def fetchval(self, query: str, *args):
        return await self._guarded(self.conn.fetchval, query, *args)

    async def execute(self, query: str, *args) -> None:
        await self._guarded(self.conn.execute, query, *args)

    async def executemany(self, query: str, args_list) -> None:
        if args_list:
            await self._guarded(self.conn.executemany, query, args_list)

    async def get_columns(self, table: str, schema: str = "public"):
        rows = await self.fetch(
            """
            SELECT column_name, data_type, is_nullable = 'YES' as is_nullable,
                   column_default, character_maximum_length
            FROM information_schema.columns
            WHERE table_schema = $1 AND table_name = $2
            ORDER BY ordinal_position
            """,
            schema, table,
        )
        return [dict(r) for r in rows]

    def savepoint(self):
        """A savepoint the caller starts and then commits or rolls back:
        `sp = tx.savepoint(); await sp.start(); ...; await sp.rollback()`."""
        return self.conn.transaction()

