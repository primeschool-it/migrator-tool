"""Database connection and schema discovery service."""

from typing import List, Dict, Optional, Tuple
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from contextlib import contextmanager
from src.utils.validators import validate_database_url


class DatabaseService:
    def get_all_rows(self, table_name: str, schema: str = 'public') -> list[dict]:
        """
        Fetch all rows from a table as a list of dictionaries (column:value).
        Args:
            table_name: Name of the table
            schema: Database schema name
        Returns:
            List of rows as dictionaries
        """
        try:
            with self.get_connection() as conn:
                query = text(f'SELECT * FROM "{schema}"."{table_name}"')
                result = conn.execute(query)
                columns = result.keys()
                rows = [dict(zip(columns, row)) for row in result.fetchall()]
                return rows
        except SQLAlchemyError as e:
            raise
    """Service for database operations and schema discovery."""
    
    def __init__(self, database_url: str):
        """
        Initialize database service.
        
        Args:
            database_url: PostgreSQL connection URL
        """
        self.database_url = database_url
        self._engine = None
    
    @property
    def engine(self):
        """Get or create database engine."""
        if self._engine is None:
            is_valid, error = validate_database_url(self.database_url)
            if not is_valid:
                raise ValueError(f"Invalid database URL: {error}")
            
            self._engine = create_engine(
                self.database_url,
                pool_pre_ping=True,
                pool_size=2,
                max_overflow=5
            )
        return self._engine
    
    @contextmanager
    def get_connection(self):
        """
        Get database connection context manager.
        
        Yields:
            Database connection
        """
        conn = self.engine.connect()
        try:
            yield conn
        except Exception as e:
            raise
        finally:
            conn.close()
    
    def test_connection(self) -> Tuple[bool, Optional[str]]:
        """
        Test database connection.
        
        Returns:
            Tuple of (success, error_message)
        """
        try:
            with self.get_connection() as conn:
                conn.execute(text("SELECT 1"))
            return True, None
        except SQLAlchemyError as e:
            error_msg = f"Connection failed: {str(e)}"
            return False, error_msg
        except Exception as e:
            error_msg = f"Connection failed: {str(e)}"
            return False, error_msg
    
    def get_tables(self, schema: str = 'public') -> List[str]:
        """
        Get list of tables from database.
        
        Args:
            schema: Database schema name
            
        Returns:
            List of table names
        """
        try:
            with self.get_connection() as conn:
                query = text("""
                    SELECT table_name 
                    FROM information_schema.tables 
                    WHERE table_schema = :schema 
                    AND table_type = 'BASE TABLE'
                    ORDER BY table_name
                """)
                result = conn.execute(query, {'schema': schema})
                tables = [row[0] for row in result]
                return tables
        except SQLAlchemyError as e:
            raise
    
    def get_columns(self, table_name: str, schema: str = 'public') -> List[Dict[str, str]]:
        """
        Get columns for a table.
        
        Args:
            table_name: Name of the table
            schema: Database schema name
            
        Returns:
            List of column information dictionaries
        """
        try:
            with self.get_connection() as conn:
                query = text("""
                    SELECT 
                        column_name,
                        data_type,
                        is_nullable,
                        column_default,
                        character_maximum_length
                    FROM information_schema.columns
                    WHERE table_schema = :schema
                    AND table_name = :table_name
                    ORDER BY ordinal_position
                """)
                result = conn.execute(query, {'schema': schema, 'table_name': table_name})
                columns = [
                    {
                        'name': row[0],
                        'type': row[1],
                        'nullable': row[2] == 'YES',
                        'default': row[3],
                        'max_length': row[4]
                    }
                    for row in result
                ]
                return columns
        except SQLAlchemyError as e:
            raise
    
    def get_table_count(self, table_name: str, schema: str = 'public') -> int:
        """
        Get row count for a table.
        
        Args:
            table_name: Name of the table
            schema: Database schema name
            
        Returns:
            Number of rows in table
        """
        try:
            with self.get_connection() as conn:
                # Use table name directly - should be validated before calling
                query = text(f'SELECT COUNT(*) FROM "{schema}"."{table_name}"')
                result = conn.execute(query)
                count = result.scalar()
                return count
        except SQLAlchemyError as e:
            raise
    
    def get_primary_keys(self, table_name: str, schema: str = 'public') -> List[str]:
        """
        Get primary key columns for a table.
        
        Args:
            table_name: Name of the table
            schema: Database schema name
            
        Returns:
            List of primary key column names
        """
        try:
            with self.get_connection() as conn:
                query = text("""
                    SELECT a.attname
                    FROM pg_index i
                    JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
                    WHERE i.indrelid = (:schema || '.' || :table_name)::regclass
                    AND i.indisprimary
                """)
                result = conn.execute(query, {'schema': schema, 'table_name': table_name})
                pks = [row[0] for row in result]
                return pks
        except SQLAlchemyError as e:
            return []
    
    def dispose(self) -> None:
        """Dispose of database engine and connections."""
        if self._engine:
            self._engine.dispose()
            self._engine = None

