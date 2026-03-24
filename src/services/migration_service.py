"""Migration service with clean dataframe-based workflow."""

from typing import List, Dict, Any, Tuple, Optional
from dataclasses import dataclass, field


@dataclass
class MigrationStats:
    source_count: int = 0
    target_before_count: int = 0
    target_after_count: int = 0
    to_insert: int = 0
    to_update: int = 0
    inserted: int = 0
    updated: int = 0
    skipped: int = 0
    duplicates_detected: int = 0  # Records that matched existing by criteria
    matched_by_criteria: int = 0  # Records matched by matching_columns
    match_lookup_size: int = 0    # Size of target match lookup
    errors: List[str] = field(default_factory=list)
    transformations_applied: List[str] = field(default_factory=list)


class MigrationService:
    """Service for migrating data between databases."""
    
    async def migrate_table(
        self,
        source_db,
        target_db,
        source_table: str,
        target_table: str,
        column_mapping: Dict[str, str],  # source_col -> target_col
        id_mapping: Dict[int, int] = None,  # source_id -> target_id
        matching_columns: List[str] = None,  # Columns to match existing records (e.g., ['code', 'company_id'])
        update_existing: bool = True,
        dry_run: bool = False,
        source_version: str = None,
        target_version: str = None
    ) -> MigrationStats:
        """
        Migrate data using dataframe approach.
        
        1. Read source records
        2. Read destination records  
        3. Match based on ID/x_legacy_id OR matching criteria (code, company_id, etc.)
        4. Split into insert/update dataframes
        5. Drop constraints
        6. Bulk migrate
        7. Recreate constraints
        """
        stats = MigrationStats()
        
        # Get column lists
        source_cols = list(column_mapping.keys())
        target_cols = list(column_mapping.values())
        matching_columns = matching_columns or []
        
        # 1. Read source records
        col_list = ", ".join([f'"{c}"' for c in source_cols])
        source_rows = await source_db.fetch(
            f'SELECT id, {col_list} FROM "{source_table}"'
        )
        source_df = [{**row, '_source_id': row['id']} for row in source_rows]
        
        # Apply transformations if available
        if source_version and target_version:
            from src.transformations.registry import get_registry
            registry = get_registry()
            transform = registry.get_transformation(
                source_version, target_version, target_table
            )
            if transform:
                transformed_df = []
                for row in source_df:
                    try:
                        transformed_row = transform.transform(row)
                        transformed_df.append(transformed_row)
                    except Exception as e:
                        stats.errors.append(f"Transform error for row {row['_source_id']}: {e}")
                        transformed_df.append(row)  # Use original on error
                source_df = transformed_df
                stats.transformations_applied = list(transform.get_field_transformations().keys())
        
        stats.source_count = len(source_df)
        
        # 2. Read destination records
        target_col_list = ", ".join([f'"{c}"' for c in target_cols if c != "id"])
        target_rows = await target_db.fetch(
            f'SELECT id, x_legacy_id, {target_col_list} FROM "{target_table}"'
        )
        
        # Build lookup: source_id -> target_id
        target_lookup = {}  # Maps source_id -> target_id
        
        # Method 1: By x_legacy_id (migrated from source in previous runs)
        for row in target_rows:
            if row.get('x_legacy_id'):
                target_lookup[row['x_legacy_id']] = row['id']
        
        # Method 2: By stored id_mapping (from matching criteria UI)
        # id_mapping is stored as: {target_id: source_id}
        # We need: target_lookup[source_id] = target_id
        if id_mapping:
            for tgt_id_str, src_id in id_mapping.items():
                target_lookup[src_id] = int(tgt_id_str)
        
        # Method 3: By matching columns (e.g., code + company_id)
        # Build lookup: tuple(match_values) -> target_id
        match_lookup = {}
        
        # Build reverse mapping: target_col -> source_col
        target_to_source = {tgt: src for src, tgt in column_mapping.items()}
        
        if matching_columns:
            # Build lookup from target records
            for row in target_rows:
                try:
                    match_key = tuple(row.get(col) for col in matching_columns)
                    # Only add if all match columns have values
                    if all(v is not None for v in match_key):
                        # Normalize key types (convert to string for comparison)
                        normalized_key = tuple(str(v) if v is not None else None for v in match_key)
                        match_lookup[normalized_key] = row['id']
                except Exception as e:
                    pass
            
            stats.match_lookup_size = len(match_lookup)
        
        # Match source records using matching columns
        if matching_columns and match_lookup:
            matched_by_criteria = 0
            for row in source_df:
                source_id = row['_source_id']
                # Skip if already matched by x_legacy_id or id_mapping
                if source_id in target_lookup:
                    continue
                
                try:
                    # Build match key from source row using SOURCE column names
                    source_match_key = []
                    for target_col in matching_columns:
                        # Get source column name from mapping
                        source_col = target_to_source.get(target_col, target_col)
                        value = row.get(source_col)
                        source_match_key.append(value)
                    
                    match_key = tuple(source_match_key)
                    if all(v is not None for v in match_key):
                        # Normalize key (convert to string for comparison)
                        normalized_key = tuple(str(v) if v is not None else None for v in match_key)
                        # Find matching target record
                        target_id = match_lookup.get(normalized_key)
                        if target_id:
                            target_lookup[source_id] = target_id
                            matched_by_criteria += 1
                except Exception as e:
                    pass
            
            stats.matched_by_criteria = matched_by_criteria
        
        stats.target_before_count = len(target_rows)
        
        # 3. Split into insert/update
        to_insert = []  # New records
        to_update = []  # Existing records to update
        to_skip_duplicate = []  # Records that would violate unique constraint
        
        for row in source_df:
            source_id = row['_source_id']
            target_id = target_lookup.get(source_id)
            
            # Build value dict (exclude id, include x_legacy_id)
            values = {}
            for src_col, tgt_col in column_mapping.items():
                if tgt_col != 'id':  # Never map ID column
                    values[tgt_col] = row[src_col]
            values['x_legacy_id'] = source_id
            
            if target_id:
                # Existing record - UPDATE
                if update_existing:
                    to_update.append({
                        'target_id': target_id,
                        'values': values,
                        'source_id': source_id
                    })
            else:
                # Check if this would violate unique constraint based on matching columns
                would_duplicate = False
                if matching_columns and match_lookup:
                    try:
                        match_key = []
                        for target_col in matching_columns:
                            source_col = target_to_source.get(target_col, target_col)
                            value = row.get(source_col)
                            match_key.append(value)
                        
                        if all(v is not None for v in match_key):
                            normalized_key = tuple(str(v) if v is not None else None for v in match_key)
                            if normalized_key in match_lookup:
                                # This record matches an existing target by criteria
                                # but wasn't linked - use the matched target_id
                                existing_target_id = match_lookup[normalized_key]
                                target_lookup[source_id] = existing_target_id
                                to_update.append({
                                    'target_id': existing_target_id,
                                    'values': values,
                                    'source_id': source_id
                                })
                                would_duplicate = True
                    except:
                        pass
                
                if not would_duplicate:
                    # New record - INSERT
                    to_insert.append({
                        'values': values,
                        'source_id': source_id
                    })
        
        stats.to_insert = len(to_insert)
        stats.to_update = len(to_update)
        stats.duplicates_detected = len(to_skip_duplicate)
        
        if dry_run:
            return stats
        
        # 4. Drop constraints
        dropped_constraints = await self._drop_constraints(target_db, target_table)
        
        try:
            # 5. Bulk INSERT
            if to_insert:
                await self._bulk_insert(target_db, target_table, to_insert)
                stats.inserted = len(to_insert)
            
            # 6. Bulk UPDATE  
            if to_update and update_existing:
                await self._bulk_update(target_db, target_table, to_update)
                stats.updated = len(to_update)
            
            # 7. Get final count
            count_result = await target_db.fetchrow(
                f'SELECT COUNT(*) as cnt FROM "{target_table}"'
            )
            stats.target_after_count = count_result['cnt'] if count_result else 0
            
        except Exception as e:
            stats.errors.append(str(e))
            raise
        finally:
            # 8. Recreate constraints
            await self._recreate_constraints(target_db, target_table, dropped_constraints)
        
        return stats
    
    async def _drop_constraints(self, db, table: str) -> List[Dict]:
        """Drop all FK constraints and return their definitions."""
        constraints = []
        try:
            rows = await db.fetch(
                """
                SELECT conname, pg_get_constraintdef(oid) as def
                FROM pg_constraint 
                WHERE conrelid = (SELECT oid FROM pg_class WHERE relname = $1)
                AND contype = 'f'
                """,
                table
            )
            
            for row in rows:
                try:
                    await db.execute(
                        f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS "{row["conname"]}"'
                    )
                    constraints.append({'name': row['conname'], 'def': row['def']})
                except Exception:
                    pass
        except Exception:
            pass
        
        return constraints
    
    async def _recreate_constraints(self, db, table: str, constraints: List[Dict]):
        """Recreate dropped constraints."""
        for c in constraints:
            try:
                await db.execute(
                    f'ALTER TABLE "{table}" ADD CONSTRAINT "{c["name"]}" {c["def"]}'
                )
            except Exception:
                pass  # Constraint might fail if data is invalid
    
    async def _bulk_insert(self, db, table: str, records: List[Dict]):
        """Insert multiple records."""
        if not records:
            return
        
        # Get columns from first record
        cols = list(records[0]['values'].keys())
        cols_str = ', '.join(f'"{c}"' for c in cols)
        placeholders = ', '.join(f'${i+1}' for i in range(len(cols)))
        
        for record in records:
            values = [record['values'][c] for c in cols]
            await db.execute(
                f'INSERT INTO "{table}" ({cols_str}) VALUES ({placeholders})',
                *values
            )
    
    async def _bulk_update(self, db, table: str, records: List[Dict]):
        """Update multiple records."""
        if not records:
            return
        
        # Get columns from first record
        cols = list(records[0]['values'].keys())
        
        for record in records:
            set_clause = ', '.join([f'"{c}" = ${i+1}' for i, c in enumerate(cols)])
            values = [record['values'][c] for c in cols]
            values.append(record['target_id'])
            
            await db.execute(
                f'UPDATE "{table}" SET {set_clause} WHERE id = ${len(values)}',
                *values
            )
