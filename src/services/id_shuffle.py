"""ID Shuffle Service - Renumber destination records to make room for source IDs.

This implements the legacy migration approach:
1. For matched records (existing in both): Update dest PK to match source PK
2. For unmatched dest records: Move to high ID range to avoid conflicts
3. After shuffle: Insert source records at their original IDs

Benefits:
- All FK relationships remain valid (IDs follow the shuffle)
- Source records inserted at original IDs
- No need to remap FKs in child tables
"""

from typing import Dict, List, Tuple, Optional, Any, Set
from dataclasses import dataclass


@dataclass
class IDShuffleResult:
    """Result of ID shuffle operation."""
    table: str
    shuffled: int  # Records moved to temp IDs
    aligned: int   # Records updated to match source IDs
    errors: List[str]


class IDShuffler:
    """Service to shuffle destination IDs before migration.
    
    Usage:
        1. Connect to both databases
        2. Build ID mapping from matching criteria
        3. Call shuffle_table_ids() for each table
        4. Then run migration - source records insert at original IDs
    """
    
    # Temporary ID range for unmapped destination records
    # Use a high range that won't conflict with normal IDs
    TEMP_ID_START = 90_000_000
    
    def __init__(self, target_db):
        self.target_db = target_db
        self.temp_id_counter = self.TEMP_ID_START
    
    async def get_next_temp_id(self) -> int:
        """Get next available temporary ID."""
        # Find max current temp ID
        result = await self.target_db.fetch(
            "SELECT MAX(id) as max_id FROM (SELECT id FROM pg_catalog.pg_tables) t WHERE id >= $1",
            self.TEMP_ID_START
        )
        current_max = result[0]['max_id'] if result and result[0]['max_id'] else self.TEMP_ID_START
        self.temp_id_counter = max(self.temp_id_counter, current_max + 1)
        return self.temp_id_counter
    
    async def get_fk_constraints_to_table(self, table: str) -> List[Dict]:
        """Get all FK constraints that reference this table."""
        query = """
            SELECT
                tc.table_name as child_table,
                kcu.column_name as fk_column,
                tc.constraint_name
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
                ON tc.constraint_name = kcu.constraint_name
            JOIN information_schema.constraint_column_usage AS ccu
                ON ccu.constraint_name = tc.constraint_name
            WHERE tc.constraint_type = 'FOREIGN KEY'
            AND ccu.table_name = $1
            AND ccu.column_name = 'id'
        """
        return await self.target_db.fetch(query, table)
    
    async def drop_fk_constraints(self, table: str) -> List[Dict]:
        """Drop FK constraints referencing this table. Returns constraint info for recreation."""
        constraints = await self.get_fk_constraints_to_table(table)
        dropped = []
        
        for fk in constraints:
            try:
                await self.target_db.execute(
                    f'ALTER TABLE "{fk["child_table"]}" DROP CONSTRAINT IF EXISTS "{fk["constraint_name"]}"'
                )
                dropped.append(fk)
            except Exception as e:
                print(f"Warning: Could not drop FK {fk['constraint_name']}: {e}")
        
        return dropped
    
    async def recreate_fk_constraints(self, constraints: List[Dict], parent_table: str):
        """Recreate FK constraints after shuffle."""
        for fk in constraints:
            try:
                await self.target_db.execute(
                    f'''ALTER TABLE "{fk["child_table"]}" 
                        ADD CONSTRAINT "{fk["constraint_name"]}" 
                        FOREIGN KEY ("{fk["fk_column"]}") 
                        REFERENCES "{parent_table}"(id)'''
                )
            except Exception as e:
                print(f"Warning: Could not recreate FK {fk['constraint_name']}: {e}")
    
    async def shuffle_table_ids(
        self,
        table: str,
        id_mapping: Dict[int, int],  # {source_id: dest_id} from matching
        dry_run: bool = False
    ) -> IDShuffleResult:
        """
        Shuffle destination table IDs to make room for source IDs.
        
        Args:
            table: Table name to shuffle
            id_mapping: Dict mapping {source_id: dest_id} for matched records
            dry_run: If True, don't actually execute
        
        Returns:
            IDShuffleResult with counts
        """
        result = IDShuffleResult(table=table, shuffled=0, aligned=0, errors=[])
        
        try:
            # 1. Get all destination IDs
            dest_rows = await self.target_db.fetch(f'SELECT id FROM "{table}"')
            dest_ids = {row['id'] for row in dest_rows}
            
            # 2. Build sets
            matched_dest_ids = set(id_mapping.values())  # Dest IDs that have a match
            unmatched_dest_ids = dest_ids - matched_dest_ids  # Dest IDs with no match
            
            # 3. For matched records: Update dest ID to match source ID
            # But first, we need to handle conflicts where dest already has that ID
            
            # Find conflicts: source IDs that already exist in dest (unmatched)
            source_ids_set = set(id_mapping.keys())
            conflicting_ids = source_ids_set & unmatched_dest_ids
            
            if not dry_run:
                # Drop FK constraints temporarily
                dropped_fks = await self.drop_fk_constraints(table)
                
                try:
                    # 4. Move conflicting unmatched records to temp IDs
                    temp_id_map = {}  # {old_id: temp_id}
                    for conflict_id in conflicting_ids:
                        temp_id = await self.get_next_temp_id()
                        temp_id_map[conflict_id] = temp_id
                        
                        # Update the record to temp ID
                        await self.target_db.execute(
                            f'UPDATE "{table}" SET id = $1 WHERE id = $2',
                            temp_id, conflict_id
                        )
                        result.shuffled += 1
                    
                    # 5. Move other unmatched records to temp IDs (to keep range clear)
                    other_unmatched = unmatched_dest_ids - conflicting_ids
                    for old_id in other_unmatched:
                        # Skip if already moved (in conflicts)
                        if old_id in temp_id_map:
                            continue
                            
                        temp_id = await self.get_next_temp_id()
                        temp_id_map[old_id] = temp_id
                        
                        await self.target_db.execute(
                            f'UPDATE "{table}" SET id = $1 WHERE id = $2',
                            temp_id, old_id
                        )
                        result.shuffled += 1
                    
                    # 6. Now update matched records to their source IDs
                    for source_id, dest_id in id_mapping.items():
                        # Find current ID (might have been moved to temp)
                        current_id = temp_id_map.get(dest_id, dest_id)
                        
                        if current_id != source_id:
                            await self.target_db.execute(
                                f'UPDATE "{table}" SET id = $1 WHERE id = $2',
                                source_id, current_id
                            )
                            result.aligned += 1
                    
                    # 7. Update x_legacy_id for tracking
                    for source_id in source_ids_set:
                        await self.target_db.execute(
                            f'UPDATE "{table}" SET x_legacy_id = $1 WHERE id = $1',
                            source_id
                        )
                
                finally:
                    # Recreate FK constraints
                    await self.recreate_fk_constraints(dropped_fks, table)
            else:
                # Dry run - just count
                result.shuffled = len(unmatched_dest_ids)
                result.aligned = len(id_mapping)
        
        except Exception as e:
            result.errors.append(str(e))
        
        return result
    
    async def get_id_mapping_from_matching(
        self,
        source_db,
        target_db,
        source_table: str,
        target_table: str,
        matching_columns: List[str]
    ) -> Dict[int, int]:
        """
        Build ID mapping from matching criteria.
        
        Returns: {source_id: dest_id}
        """
        # Get source data
        cols_str = ', '.join(f'"{c}"' for c in matching_columns + ['id'])
        source_rows = await source_db.fetch(
            f'SELECT {cols_str} FROM "{source_table}"'
        )
        
        # Build source lookup: match_key -> source_id
        source_lookup = {}
        for row in source_rows:
            key = tuple(row.get(c) for c in matching_columns)
            if all(v is not None for v in key):
                source_lookup[key] = row['id']
        
        # Get target data
        target_rows = await target_db.fetch(
            f'SELECT {cols_str} FROM "{target_table}"'
        )
        
        # Build mapping: source_id -> dest_id
        id_mapping = {}
        for row in target_rows:
            key = tuple(row.get(c) for c in matching_columns)
            if key in source_lookup:
                source_id = source_lookup[key]
                dest_id = row['id']
                id_mapping[source_id] = dest_id
        
        return id_mapping


async def prepare_database_for_migration(
    source_db,
    target_db,
    tables_config: List[Dict[str, Any]],
    dry_run: bool = False
) -> List[IDShuffleResult]:
    """
    Prepare target database by shuffling IDs for all configured tables.
    
    Args:
        tables_config: List of {
            'table': 'account_account',
            'matching_columns': ['code', 'company_id']
        }
    
    Returns:
        List of shuffle results
    """
    shuffler = IDShuffler(target_db)
    results = []
    
    for config in tables_config:
        table = config['table']
        matching_columns = config['matching_columns']
        source_table = config.get('source_table', table)
        
        # Build ID mapping
        id_mapping = await shuffler.get_id_mapping_from_matching(
            source_db, target_db,
            source_table, table,
            matching_columns
        )
        
        # Shuffle IDs
        result = await shuffler.shuffle_table_ids(table, id_mapping, dry_run)
        results.append(result)
    
    return results


# Predefined configurations for common Odoo tables

COMMON_TABLE_CONFIGS = [
    {
        'table': 'account_account',
        'matching_columns': ['code', 'company_id']
    },
    {
        'table': 'res_partner',
        'matching_columns': ['vat', 'company_id']  # Or email, name, etc.
    },
    {
        'table': 'product_product',
        'matching_columns': ['default_code', 'company_id']
    },
    {
        'table': 'product_template',
        'matching_columns': ['default_code', 'company_id']
    },
    {
        'table': 'account_journal',
        'matching_columns': ['code', 'company_id']
    },
    {
        'table': 'res_users',
        'matching_columns': ['login']
    },
    {
        'table': 'res_company',
        'matching_columns': ['name']
    },
]
