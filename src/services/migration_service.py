"""Migration execution service."""

from typing import Dict, List, Optional, Any
from sqlalchemy import text
from src.models import (
    MigrationProject, MigrationTableMap, MigrationColumnMap,
    get_db
)
from src.services.database_service import DatabaseService


class MigrationService:
    """Service for executing database migrations."""
    
    def __init__(
        self,
        source_url: str,
        target_url: str,
        project_id: int,
        batch_size: int = 1000
    ):
        """
        Initialize migration service.
        
        Args:
            source_url: Source database URL
            target_url: Target database URL
            project_id: Migration project ID
            batch_size: Number of rows to process per batch
        """
        self.source_service = DatabaseService(source_url)
        self.target_service = DatabaseService(target_url)
        self.project_id = project_id
        self.batch_size = batch_size
    
    def validate_migration(self) -> Dict[str, Any]:
        """
        Validate migration configuration.
        
        Returns:
            Validation results dictionary
        """
        results = {
            'valid': True,
            'errors': [],
            'warnings': []
        }
        
        # Test connections
        source_ok, source_error = self.source_service.test_connection()
        if not source_ok:
            results['valid'] = False
            results['errors'].append(f"Source database: {source_error}")
        
        target_ok, target_error = self.target_service.test_connection()
        if not target_ok:
            results['valid'] = False
            results['errors'].append(f"Target database: {target_error}")
        
        # Validate table mappings
        db = next(get_db())
        try:
            table_maps = db.query(MigrationTableMap).filter_by(
                project_id=self.project_id,
                skip=False
            ).all()
            
            if not table_maps:
                results['warnings'].append("No table mappings configured")
            
            for table_map in table_maps:
                # Check source table exists
                source_tables = self.source_service.get_tables()
                if table_map.source_table not in source_tables:
                    results['errors'].append(
                        f"Source table '{table_map.source_table}' not found"
                    )
                    results['valid'] = False
                
                # Check target table exists
                target_tables = self.target_service.get_tables()
                if table_map.target_table not in target_tables:
                    results['errors'].append(
                        f"Target table '{table_map.target_table}' not found"
                    )
                    results['valid'] = False
                
                # Check column mappings
                column_maps = db.query(MigrationColumnMap).filter_by(
                    table_map_id=table_map.id,
                    skip=False
                ).all()
                
                if not column_maps:
                    results['warnings'].append(
                        f"No column mappings for table '{table_map.target_table}'"
                    )
        finally:
            db.close()
        
        return results
    
    def get_migration_plan(self) -> List[Dict[str, Any]]:
        """
        Get migration execution plan.
        
        Returns:
            List of migration steps
        """
        plan = []
        db = next(get_db())
        try:
            table_maps = db.query(MigrationTableMap).filter_by(
                project_id=self.project_id,
                skip=False
            ).all()
            
            for table_map in table_maps:
                column_maps = db.query(MigrationColumnMap).filter_by(
                    table_map_id=table_map.id,
                    skip=False
                ).all()
                
                step = {
                    'source_table': table_map.source_table,
                    'target_table': table_map.target_table,
                    'columns': [
                        {
                            'source': cm.source_column,
                            'target': cm.target_column,
                            'transform': cm.transform_code,
                            'default': cm.default_value
                        }
                        for cm in column_maps
                    ]
                }
                plan.append(step)
        finally:
            db.close()
        
        return plan
    
    def execute_migration(
        self,
        dry_run: bool = False,
        table_filter: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        Execute the migration.
        
        Args:
            dry_run: If True, don't actually write data
            table_filter: Optional list of table names to migrate
            
        Returns:
            Migration results dictionary
        """
        results = {
            'success': True,
            'tables_migrated': 0,
            'rows_migrated': 0,
            'errors': []
        }
        
        plan = self.get_migration_plan()
        
        for step in plan:
            if table_filter and step['target_table'] not in table_filter:
                continue
            
            try:
                rows = self._migrate_table(
                    step['source_table'],
                    step['target_table'],
                    step['columns'],
                    dry_run
                )
                results['tables_migrated'] += 1
                results['rows_migrated'] += rows
            except Exception as e:
                error_msg = f"Error migrating {step['source_table']}: {str(e)}"
                results['errors'].append(error_msg)
                results['success'] = False
        
        return results
    
    def _migrate_table(
        self,
        source_table: str,
        target_table: str,
        columns: List[Dict[str, Any]],
        dry_run: bool
    ) -> int:
        """
        Migrate a single table.
        
        Args:
            source_table: Source table name
            target_table: Target table name
            columns: Column mappings
            dry_run: If True, don't write data
            
        Returns:
            Number of rows migrated
        """
        # Build SELECT query
        source_cols = [f'"{col["source"]}"' for col in columns]
        select_query = f'SELECT {", ".join(source_cols)} FROM "{source_table}"'
        
        # Build INSERT query
        target_cols = [f'"{col["target"]}"' for col in columns]
        placeholders = [f":{i}" for i in range(len(columns))]
        insert_query = (
            f'INSERT INTO "{target_table}" ({", ".join(target_cols)}) '
            f'VALUES ({", ".join(placeholders)})'
        )
        
        rows_migrated = 0
        
        # Fetch data from source
        with self.source_service.get_connection() as source_conn:
            result = source_conn.execute(text(select_query))
            
            if not dry_run:
                with self.target_service.get_connection() as target_conn:
                    batch = []
                    for row in result:
                        batch.append({str(i): val for i, val in enumerate(row)})
                        
                        if len(batch) >= self.batch_size:
                            target_conn.execute(text(insert_query), batch)
                            rows_migrated += len(batch)
                            batch = []
                    
                    # Insert remaining rows
                    if batch:
                        target_conn.execute(text(insert_query), batch)
                        rows_migrated += len(batch)
                    
                    target_conn.commit()
            else:
                # In dry run, just count rows
                rows_migrated = sum(1 for _ in result)
        
        return rows_migrated
    
    def cleanup(self) -> None:
        """Clean up database connections."""
        self.source_service.dispose()
        self.target_service.dispose()
