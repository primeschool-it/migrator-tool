"""Foreign Key remapping service.

After migrating parent tables (like account_account), child tables (like account_move)
need their FK columns updated to point to the new destination IDs.

This uses the x_legacy_id tracking to find correct mappings.
"""

from typing import Dict, List, Tuple, Optional, Any
from dataclasses import dataclass


@dataclass
class FKRemapInfo:
    """Info about a foreign key relationship to remap."""
    child_table: str
    fk_column: str
    parent_table: str
    parent_table_legacy_col: str = "x_legacy_id"


class FKRemapper:
    """Remap foreign key columns after parent table migration.
    
    Usage:
        1. Migrate account_account (creates x_legacy_id tracking)
        2. Create remapper: remapper = FKRemapper(target_db)
        3. Remap FKs: await remapper.remap_fk(
               child_table='account_move_line',
               fk_column='account_id', 
               parent_table='account_account'
           )
    """
    
    def __init__(self, db):
        self.db = db
    
    async def get_fk_constraints(self, child_table: str) -> List[Dict[str, Any]]:
        """Get all FK constraints for a table."""
        query = """
            SELECT
                tc.constraint_name,
                kcu.column_name,
                ccu.table_name AS foreign_table_name,
                ccu.column_name AS foreign_column_name
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
                ON tc.constraint_name = kcu.constraint_name
                AND tc.table_schema = kcu.table_schema
            JOIN information_schema.constraint_column_usage AS ccu
                ON ccu.constraint_name = tc.constraint_name
                AND ccu.table_schema = tc.table_schema
            WHERE tc.constraint_type = 'FOREIGN KEY'
            AND tc.table_name = $1
        """
        return await self.db.fetch(query, child_table)
    
    async def remap_fk(
        self,
        child_table: str,
        fk_column: str,
        parent_table: str,
        parent_table_legacy_col: str = "x_legacy_id"
    ) -> Dict[str, int]:
        """
        Remap FK column to point to new parent IDs.
        
        Updates child_table.fk_column to reference the correct parent record
        based on the parent's x_legacy_id.
        
        Returns stats: {'updated': int, 'skipped': int, 'errors': List[str]}
        """
        stats = {'updated': 0, 'skipped': 0, 'errors': []}
        
        try:
            # Build mapping from old parent_id to new parent_id
            # Parent table has: id (new), x_legacy_id (old source id)
            # Child table has: fk_column (points to old parent id)
            
            # Get the mapping: old_parent_id -> new_parent_id
            mapping_rows = await self.db.fetch(
                f'SELECT id, {parent_table_legacy_col} FROM "{parent_table}" WHERE {parent_table_legacy_col} IS NOT NULL'
            )
            
            id_mapping = {}
            for row in mapping_rows:
                new_id = row['id']
                old_id = row[parent_table_legacy_col]
                if old_id is not None:
                    id_mapping[int(old_id)] = new_id
            
            if not id_mapping:
                stats['errors'].append(f"No x_legacy_id found in {parent_table}")
                return stats
            
            # Check if FK column exists in child table
            col_check = await self.db.fetch(
                """SELECT column_name 
                   FROM information_schema.columns 
                   WHERE table_name = $1 AND column_name = $2""",
                child_table, fk_column
            )
            
            if not col_check:
                stats['errors'].append(f"Column {fk_column} not found in {child_table}")
                return stats
            
            # Update child records in batches
            # Use CASE statement for efficient batch update
            case_conditions = []
            old_ids = []
            for old_id, new_id in id_mapping.items():
                case_conditions.append(f"WHEN {old_id} THEN {new_id}")
                old_ids.append(str(old_id))
            
            if not case_conditions:
                return stats
            
            # Build and execute update
            # Handle records that reference old parent IDs
            case_sql = f"CASE {fk_column} " + " ".join(case_conditions) + f" ELSE {fk_column} END"
            
            result = await self.db.execute(
                f'''UPDATE "{child_table}" 
                   SET {fk_column} = {case_sql}
                   WHERE {fk_column} IN ({','.join(old_ids)})
                   AND ({fk_column} != {case_sql})'''
            )
            
            # Get count of affected rows
            count_result = await self.db.fetch(
                f"SELECT COUNT(*) as cnt FROM \"{child_table}\" WHERE {fk_column} = ANY($1::int[])",
                list(id_mapping.values())
            )
            
            stats['updated'] = count_result[0]['cnt'] if count_result else 0
            
        except Exception as e:
            stats['errors'].append(str(e))
        
        return stats
    
    async def remap_all_fks_for_table(
        self,
        parent_table: str,
        child_tables_info: List[FKRemapInfo]
    ) -> Dict[str, Dict[str, int]]:
        """
        Remap all FKs pointing to a parent table.
        
        Args:
            parent_table: The table that was migrated (e.g., 'account_account')
            child_tables_info: List of FKRemapInfo for child tables
        
        Returns:
            Dict mapping child_table -> stats
        """
        results = {}
        
        for info in child_tables_info:
            if info.parent_table == parent_table:
                stats = await self.remap_fk(
                    info.child_table,
                    info.fk_column,
                    info.parent_table
                )
                results[info.child_table] = stats
        
        return results
    
    async def discover_and_remap_fks(self, parent_table: str) -> Dict[str, Dict[str, int]]:
        """
        Auto-discover all FKs pointing to parent_table and remap them.
        
        This finds all tables that have FK columns referencing parent_table.
        """
        results = {}
        
        try:
            # Find all tables with FKs to parent_table
            fk_rows = await self.db.fetch(
                """
                SELECT
                    tc.table_name as child_table,
                    kcu.column_name as fk_column,
                    ccu.table_name as parent_table
                FROM information_schema.table_constraints AS tc
                JOIN information_schema.key_column_usage AS kcu
                    ON tc.constraint_name = kcu.constraint_name
                JOIN information_schema.constraint_column_usage AS ccu
                    ON ccu.constraint_name = tc.constraint_name
                WHERE tc.constraint_type = 'FOREIGN KEY'
                AND ccu.table_name = $1
                """,
                parent_table
            )
            
            for row in fk_rows:
                child_table = row['child_table']
                fk_column = row['fk_column']
                
                stats = await self.remap_fk(
                    child_table=child_table,
                    fk_column=fk_column,
                    parent_table=parent_table
                )
                results[f"{child_table}.{fk_column}"] = stats
        
        except Exception as e:
            results['error'] = {'errors': [str(e)]}
        
        return results


# Predefined FK relationships for common Odoo tables

COMMON_ACCOUNT_FKS = [
    FKRemapInfo('account_move_line', 'account_id', 'account_account'),
    FKRemapInfo('account_move_line', 'tax_line_id', 'account_account'),
    FKRemapInfo('account_journal', 'default_account_id', 'account_account'),
    FKRemapInfo('account_journal', 'suspense_account_id', 'account_account'),
    FKRemapInfo('account_journal', 'profit_account_id', 'account_account'),
    FKRemapInfo('account_journal', 'loss_account_id', 'account_account'),
    FKRemapInfo('account_payment', 'destination_account_id', 'account_account'),
]

COMMON_PARTNER_FKS = [
    FKRemapInfo('account_move', 'partner_id', 'res_partner'),
    FKRemapInfo('account_move_line', 'partner_id', 'res_partner'),
    FKRemapInfo('account_payment', 'partner_id', 'res_partner'),
    FKRemapInfo('sale_order', 'partner_id', 'res_partner'),
    FKRemapInfo('purchase_order', 'partner_id', 'res_partner'),
]

COMMON_PRODUCT_FKS = [
    FKRemapInfo('sale_order_line', 'product_id', 'product_product'),
    FKRemapInfo('purchase_order_line', 'product_id', 'product_product'),
    FKRemapInfo('account_move_line', 'product_id', 'product_product'),
    FKRemapInfo('stock_move', 'product_id', 'product_product'),
]

COMMON_JOURNAL_FKS = [
    FKRemapInfo('account_move', 'journal_id', 'account_journal'),
    FKRemapInfo('account_move_line', 'journal_id', 'account_journal'),
    FKRemapInfo('account_payment', 'journal_id', 'account_journal'),
]


async def remap_after_migration(
    db,
    migrated_table: str,
    related_tables: List[str] = None
) -> Dict[str, Any]:
    """
    Convenience function to remap FKs after migrating a table.
    
    Usage:
        # After migrating account_account:
        results = await remap_after_migration(target_db, 'account_account')
    """
    remapper = FKRemapper(db)
    
    # Use predefined FKs if available
    if migrated_table == 'account_account':
        return await remapper.remap_all_fks_for_table(
            migrated_table, COMMON_ACCOUNT_FKS
        )
    elif migrated_table == 'res_partner':
        return await remapper.remap_all_fks_for_table(
            migrated_table, COMMON_PARTNER_FKS
        )
    elif migrated_table == 'product_product':
        return await remapper.remap_all_fks_for_table(
            migrated_table, COMMON_PRODUCT_FKS
        )
    elif migrated_table == 'account_journal':
        return await remapper.remap_all_fks_for_table(
            migrated_table, COMMON_JOURNAL_FKS
        )
    else:
        # Auto-discover
        return await remapper.discover_and_remap_fks(migrated_table)
