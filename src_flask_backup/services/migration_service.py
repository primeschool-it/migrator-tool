def auto_map_table(session_db, project_id, table, matching_columns):
    """
    Auto-map data between source and target tables based on selected columns and store as JSON in DB.
    Returns mapping_json and match count.
    """
    from src.models import TableDataMapping, DatabaseConfig
    from src.services.database_service import DatabaseService
    from sqlalchemy import text
    config = session_db.query(DatabaseConfig).first()
    if not config:
        raise Exception('Database config not found.')
    source_url = (
        f"postgresql://{config.source_user}:{config.source_password}"
        f"@{config.source_host}:{config.source_port}/{config.source_db}"
    )
    target_url = (
        f"postgresql://{config.target_user}:{config.target_password}"
        f"@{config.target_host}:{config.target_port}/{config.target_db}"
    )
    source_service = DatabaseService(source_url)
    target_service = DatabaseService(target_url)
    matches = {}
    # Always fetch rows for later use
    source_rows = source_service.get_all_rows(table)
    target_rows = target_service.get_all_rows(table)
    # --- XML-ID mapping first ---
    src_xml = {}
    dst_xml = {}
    src_model = table.replace('_', '.')
    dst_model = table.replace('_', '.')
    src_query = text("SELECT name, res_id, id FROM ir_model_data WHERE model = :model")
    dst_query = text("SELECT name, res_id, id FROM ir_model_data WHERE model = :model")
    with source_service.get_connection() as conn:
        for row in conn.execute(src_query, {'model': src_model}):
            src_xml[(row[0], row[1])] = row[2]
    with target_service.get_connection() as conn:
        for row in conn.execute(dst_query, {'model': dst_model}):
            dst_xml[(row[0], row[1])] = row[2]
    # XML-ID matches
    for key in dst_xml:
        if key in src_xml:
            matches[dst_xml[key]] = src_xml[key]
    # --- Fallback: column-based mapping for unmatched target rows ---
    if matching_columns:
        def row_key(row):
            return tuple(row.get(col) for col in matching_columns)
        src_map = {row_key(row): row['id'] for row in source_rows if all(row.get(col) is not None for col in matching_columns) and 'id' in row}
        dst_map = {row_key(row): row['id'] for row in target_rows if all(row.get(col) is not None for col in matching_columns) and 'id' in row}
        # Only map target rows not already matched by XML-ID
        for key, dst_id in dst_map.items():
            if dst_id not in matches:
                src_id = src_map.get(key)
                if src_id is not None:
                    matches[dst_id] = src_id
    source_service.dispose()
    target_service.dispose()
    mapping_obj = session_db.query(TableDataMapping).filter_by(project_id=project_id, table_name=table).first()
    mapping_json = {
        'table': table,
        'matching_columns': matching_columns,
        'matches': matches,
        'match_count': len(matches),
        'target_count': len(target_rows),
        'source_count': len(source_rows)
    }
    if mapping_obj:
        mapping_obj.mapping_json = mapping_json
    else:
        from src.models import TableDataMapping
        mapping_obj = TableDataMapping(
            project_id=project_id,
            table_name=table,
            mapping_json=mapping_json
        )
        session_db.add(mapping_obj)
    session_db.commit()
    return mapping_json, len(matches)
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
