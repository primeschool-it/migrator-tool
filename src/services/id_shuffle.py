"""ID Shuffle Service - Renumber destination records to make room for source IDs.

This implements the legacy migration approach:
1. Match by XML ID (ir_model_data) - PRIMARY method
2. Match by custom criteria (code, company_id, etc.) - FALLBACK
3. For matched records: Update dest PK to match source PK
4. For unmatched records: Move to high ID range to avoid conflicts
5. After shuffle: Insert source records at their original IDs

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
    shuffled: int      # Records moved to temp IDs
    aligned: int       # Records updated to match source IDs
    xml_id_matches: int  # Records matched via XML ID
    criteria_matches: int  # Records matched via custom criteria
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
        self._temp_id_table = None

    async def get_next_temp_id(self, table: str) -> int:
        """Get next available temporary ID for `table`.

        Seeds the counter once per table from the highest existing temp-range id,
        then hands out ids locally — the previous implementation re-queried on every
        call, which cost a round-trip per row.
        """
        if self._temp_id_table != table:
            result = await self.target_db.fetch(
                f'SELECT MAX(id) as max_id FROM "{table}" WHERE id >= $1',
                self.TEMP_ID_START
            )
            current_max = result[0]['max_id'] if result and result[0]['max_id'] is not None else None
            self.temp_id_counter = (current_max + 1) if current_max is not None else self.TEMP_ID_START
            self._temp_id_table = table

        temp_id = self.temp_id_counter
        self.temp_id_counter += 1
        return temp_id
    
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
        result = IDShuffleResult(table=table, shuffled=0, aligned=0, xml_id_matches=0, criteria_matches=0, errors=[])
        
        try:
            # 1. Get all destination IDs
            dest_rows = await self.target_db.fetch(f'SELECT id FROM "{table}"')
            dest_ids = {row['id'] for row in dest_rows}
            print(f"[IDShuffle] Table {table}: {len(dest_ids)} dest records, {len(id_mapping)} matches")
            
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
                        temp_id = await self.get_next_temp_id(table)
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
                            
                        temp_id = await self.get_next_temp_id(table)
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
        matching_columns: List[str] = None
    ) -> Tuple[Dict[int, int], str]:
        """
        Build ID mapping from matching criteria.
        Priority: 1. Custom criteria, 2. XML ID (ir_model_data)
        
        Args:
            matching_columns: If provided, use these columns for matching
                            If None, fall back to XML ID matching
        
        Returns: ({source_id: dest_id}, match_method)
                 match_method is 'criteria' or 'xml_id'
        """
        id_mapping = {}
        match_method = 'none'
        
        # Method 1: Custom criteria (if provided)
        if matching_columns:
            print(f"[IDShuffle] Using criteria matching on {matching_columns} for {source_table} -> {target_table}")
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
            for row in target_rows:
                key = tuple(row.get(c) for c in matching_columns)
                if key in source_lookup:
                    source_id = source_lookup[key]
                    dest_id = row['id']
                    id_mapping[source_id] = dest_id
            
            if id_mapping:
                match_method = 'criteria'
                print(f"[IDShuffle] Criteria matched {len(id_mapping)} records")
            else:
                print(f"[IDShuffle] No criteria matches found")
        
        # Method 2: XML ID matching (fallback or default)
        if not id_mapping:
            print(f"[IDShuffle] Trying XML ID matching...")
            id_mapping = await self.get_id_mapping_from_xml_id(
                source_db, target_db, source_table, target_table
            )
            if id_mapping:
                match_method = 'xml_id'
                print(f"[IDShuffle] XML ID matched {len(id_mapping)} records")
        
        return id_mapping, match_method
    
    async def get_id_mapping_from_xml_id(
        self,
        source_db,
        target_db,
        source_table: str,
        target_table: str
    ) -> Dict[int, int]:
        """
        Build ID mapping from ir_model_data XML IDs.
        
        This matches records that have the same XML ID in both databases.
        Most reliable for standard Odoo records.
        
        Returns: {source_id: dest_id}
        """
        id_mapping = {}
        
        try:
            # Get model name from table (account_account -> account.account)
            model_name = source_table.replace('_', '.')
            
            # Query source ir_model_data
            source_xml_rows = await source_db.fetch(
                """
                SELECT res_id, module || '.' || name as full_xml_id
                FROM ir_model_data
                WHERE model = $1 AND res_id IS NOT NULL
                """,
                model_name
            )
            
            # Build source lookup: xml_id -> source_id
            source_xml_lookup = {
                row['full_xml_id']: row['res_id']
                for row in source_xml_rows
            }
            
            if not source_xml_lookup:
                return id_mapping
            
            # Query target ir_model_data
            target_xml_rows = await target_db.fetch(
                """
                SELECT res_id, module || '.' || name as full_xml_id
                FROM ir_model_data
                WHERE model = $1 AND res_id IS NOT NULL
                """,
                model_name
            )
            
            # Build mapping: source_id -> dest_id (where XML IDs match)
            for row in target_xml_rows:
                xml_id = row['full_xml_id']
                if xml_id in source_xml_lookup:
                    source_id = source_xml_lookup[xml_id]
                    dest_id = row['res_id']
                    id_mapping[source_id] = dest_id
        
        except Exception as e:
            # ir_model_data might not exist or other error
            print(f"XML ID matching failed for {source_table}: {e}")
        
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
        matching_columns = config.get('matching_columns')
        source_table = config.get('source_table', table)
        
        # Build ID mapping (criteria first, XML ID fallback)
        id_mapping, match_method = await shuffler.get_id_mapping_from_matching(
            source_db, target_db,
            source_table, table,
            matching_columns
        )
        
        # Shuffle IDs
        result = await shuffler.shuffle_table_ids(table, id_mapping, dry_run)
        
        # Track match method in result
        if match_method == 'criteria':
            result.criteria_matches = len(id_mapping)
        elif match_method == 'xml_id':
            result.xml_id_matches = len(id_mapping)
        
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
