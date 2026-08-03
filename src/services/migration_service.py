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
    stale_id_mappings: int = 0    # Saved matches whose target row no longer exists
    #: Mapped or defaulted columns the target table does not have - left out, not fatal.
    columns_not_in_target: List[str] = field(default_factory=list)
    #: constraint name -> rows adjusted to satisfy a rule the source's version lacked.
    constraint_repairs: Dict[str, int] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    transformations_applied: List[str] = field(default_factory=list)


#: Rows per `executemany` when no project setting says otherwise. Ten thousand is a
#: compromise: large enough that round trips stop dominating, small enough that one
#: batch of a wide table is not a memory problem and the event loop is handed back
#: often enough for the UI to answer during a long load. Override per project.
DEFAULT_BATCH_SIZE = 10_000


class MigrationService:
    """Service for migrating data between databases."""
    
    async def migrate_table(
        self,
        source_db,
        target_db,
        source_table: str,
        target_table: str,
        column_sources: Dict[str, str],  # target_col -> source_col
        defaults: Dict[str, str] = None,  # target_col -> default_value
        id_mapping: Dict[str, int] = None,  # {str(target_id): source_id} - as persisted on TableMapping
        matching_columns: List[str] = None,  # Columns to match existing records (e.g., ['code', 'company_id'])
        update_existing: bool = True,
        dry_run: bool = False,
        source_version: str = None,
        target_version: str = None,
        batch_size: int = DEFAULT_BATCH_SIZE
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
        defaults = defaults or {}

        # A column the target does not have cannot be written to, whatever the mapping
        # says. That happens for ordinary reasons - the column was dropped in the new
        # version, or belongs to a module installed in the source and not in the target
        # (res_partner.customer_rank is the usual one) - and it used to fail the whole
        # table on the first row, losing every other column with it. The right response
        # is to leave that column out and say which, not to abandon the table.
        from src.services.check_conform import conform_row, fetch_check_rules
        from src.services.pg_coerce import fetch_column_types

        # Rules the target enforces that the source's version did not. Read from the
        # target itself, so this needs no knowledge of which tables or versions are
        # involved. See check_conform for what it will and will not act on.
        try:
            check_rules = await fetch_check_rules(target_db, target_table)
        except Exception:  # noqa: BLE001 - a table with no readable constraints migrates
            check_rules = []

        target_types = await fetch_column_types(target_db, target_table)
        if target_types:
            absent = [c for c in column_sources if c not in target_types]
            absent += [c for c in defaults if c not in target_types and c not in absent]
            if absent:
                column_sources = {
                    t: s for t, s in column_sources.items() if t in target_types
                }
                defaults = {t: v for t, v in defaults.items() if t in target_types}
                stats.columns_not_in_target = sorted(absent)

        # Keyed by target column, which is the direction the domain actually runs in: a
        # target column can be filled from exactly one place, while a source column may
        # feed several - a field that was renamed and kept, or split in two. Keyed by
        # source, the second of those pairs overwrote the first and a target column
        # silently stopped being filled. Keyed by target, that cannot be expressed, and
        # neither can its mirror image (two sources fighting over one target).
        pairs: List[Tuple[str, str]] = [(src, tgt) for tgt, src in column_sources.items()]

        # Each source column is read once however many targets it feeds.
        source_cols = list(dict.fromkeys(src for src, _ in pairs))
        target_cols = list(column_sources.keys())
        matching_columns = matching_columns or []
        
        # Check for transformation and get required source fields
        transform = None
        transform_source_fields = set()
        transform_target_fields = set()
        if source_version and target_version:
            from src.transformations.registry import get_registry
            registry = get_registry()
            transform = registry.get_transformation(
                source_version, target_version, target_table
            )
            if transform:
                # Get all source fields needed by transformations
                for field_name, field_trans in transform.get_field_transformations().items():
                    transform_source_fields.update(field_trans.source_fields)
                    # BaseTransformation.transform writes results under the dict key
                    transform_target_fields.add(field_name)
                # Add to source_cols if not already included
                extra_fields = []
                for field in transform_source_fields:
                    if field not in source_cols:
                        source_cols.append(field)
                        extra_fields.append(field)
                if extra_fields:
                    print(f"[Migration] Including extra fields for transformation: {extra_fields}")
        
        # Check if source table has 'id' column (M2M tables don't)
        source_has_id_check = await source_db.fetch(
            """
            SELECT 1 FROM information_schema.columns 
            WHERE table_name = $1 AND column_name = 'id'
            """,
            source_table
        )
        source_has_id_column = len(source_has_id_check) > 0
        
        # 1. Read source records (including fields needed for transformations)
        col_list = ", ".join([f'"{c}"' for c in source_cols])
        
        if source_has_id_column:
            # Regular table with id column
            source_rows = await source_db.fetch(
                f'SELECT id, {col_list} FROM "{source_table}"'
            )
            source_df = [{**row, '_source_id': row['id']} for row in source_rows]
        else:
            # M2M table without id - use hash of values as synthetic id
            source_rows = await source_db.fetch(
                f'SELECT {col_list} FROM "{source_table}"'
            )
            source_df = []
            for row in source_rows:
                # Create synthetic id from hash of all values
                row_values = tuple(row.get(c) for c in source_cols)
                synthetic_id = hash(row_values) % (2**31)  # Keep it positive and int32 range
                source_df.append({**row, '_source_id': synthetic_id})
        
        # Apply transformations if available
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
        
        # Check if target table has an 'id' column (M2M tables don't)
        has_id_check = await target_db.fetch(
            """
            SELECT 1 FROM information_schema.columns 
            WHERE table_name = $1 AND column_name = 'id'
            """,
            target_table
        )
        has_id_column = len(has_id_check) > 0

        # An M2M link table has no `id`, so it never gets an x_legacy_id stamp and
        # nothing records that a row was already migrated. Re-running therefore tried
        # to insert every link again, and only the primary key stopped it - the table
        # failed with "duplicate key value violates unique constraint ..._pkey" instead
        # of being a no-op. But such a row *is* its columns: the pair of foreign keys is
        # the natural key. Matching on all of them makes the run idempotent through the
        # same path regular tables use.
        if not has_id_column and not matching_columns:
            matching_columns = [c for c in target_cols if c != "id"]

        # 2. Read destination records
        target_col_list = ", ".join([f'"{c}"' for c in target_cols if c != "id"])
        
        # Only select x_legacy_id if table has 'id' column
        if has_id_column:
            target_rows = await target_db.fetch(
                f'SELECT id, x_legacy_id, {target_col_list} FROM "{target_table}"'
            )
        else:
            # M2M table - no id, no x_legacy_id
            target_rows = await target_db.fetch(
                f'SELECT {target_col_list} FROM "{target_table}"'
            )
        
        # Build lookup: source_id -> target_id
        target_lookup = {}  # Maps source_id -> target_id
        
        # Method 1: By x_legacy_id (migrated from source in previous runs) - only for tables with id
        if has_id_column:
            for row in target_rows:
                if row.get('x_legacy_id'):
                    target_lookup[row['x_legacy_id']] = row['id']
        
        # Method 2: By stored id_mapping (from matching criteria UI)
        # id_mapping is stored as: {target_id: source_id}
        # We need: target_lookup[source_id] = target_id
        #
        # It was computed against the target as it stood when the operator saved the
        # matching criteria, so some of those target ids may be gone - the database was
        # recreated from the template, or the rows were deleted. A stale entry is worse
        # than no entry: the source row is treated as already present and turned into an
        # UPDATE of an id that does not exist, which changes nothing and reports no
        # error. Only ids the target actually holds are honoured.
        if id_mapping and has_id_column:
            live_ids = {row['id'] for row in target_rows}
            for tgt_id_str, src_id in id_mapping.items():
                tgt_id = int(tgt_id_str)
                if tgt_id in live_ids:
                    target_lookup[src_id] = tgt_id
                else:
                    stats.stale_id_mappings += 1
        
        # Method 3: By matching columns (e.g., code + company_id)
        # Build lookup: tuple(match_values) -> target_id
        match_lookup = {}
        
        # Build reverse mapping: target_col -> source_col
        target_to_source = column_sources
        
        if matching_columns:
            # Build lookup from target records
            for row in target_rows:
                try:
                    match_key = tuple(row.get(col) for col in matching_columns)
                    # Only add if all match columns have values
                    if all(v is not None for v in match_key):
                        # Normalize key types (convert to string for comparison)
                        normalized_key = tuple(str(v) if v is not None else None for v in match_key)
                        # For tables with id, store the id. For M2M without id, store True to indicate existence
                        if has_id_column:
                            match_lookup[normalized_key] = row['id']
                        else:
                            match_lookup[normalized_key] = True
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
            for src_col, tgt_col in pairs:
                if tgt_col != 'id':  # Never map ID column
                    values[tgt_col] = row[src_col]

            # Computed fields from the transformation. These target columns have no
            # source column to map from, so they reach `values` only via this loop.
            # Must precede defaults so a library default cannot clobber a computed value.
            for tgt_col in transform_target_fields:
                if tgt_col != 'id' and tgt_col in row:
                    values[tgt_col] = row[tgt_col]

            # Apply defaults to columns nothing else filled. A mapped column whose
            # source value is NULL counts as unfilled: a default exists precisely so a
            # NOT NULL target column has something to hold, and "the column was mapped"
            # is no help when the row it was mapped from is empty. A default never
            # overrides a value that is actually there.
            for tgt_col, default_val in defaults.items():
                if tgt_col != 'id' and values.get(tgt_col) is None:
                    values[tgt_col] = default_val

            # Last, because it judges the row as it will actually be written: a value
            # that arrives from the source, from a transformation or from a default is
            # equally capable of breaking a rule the source's version never had.
            if check_rules:
                values, repaired = conform_row(values, check_rules)
                for name in repaired:
                    stats.constraint_repairs[name] = stats.constraint_repairs.get(name, 0) + 1

            # Only add x_legacy_id for tables with 'id' column (not M2M)
            if has_id_column:
                values['x_legacy_id'] = source_id
            
            if target_id:
                # Existing record
                if has_id_column:
                    # Regular table - UPDATE
                    if update_existing:
                        to_update.append({
                            'target_id': target_id,
                            'values': values,
                            'source_id': source_id
                        })
                else:
                    # M2M table - record already exists, skip
                    to_skip_duplicate.append({'source_id': source_id})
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
                                existing_match = match_lookup[normalized_key]
                                if has_id_column:
                                    # Regular table - update by id
                                    target_lookup[source_id] = existing_match
                                    to_update.append({
                                        'target_id': existing_match,
                                        'values': values,
                                        'source_id': source_id
                                    })
                                else:
                                    # M2M table - record exists, skip
                                    to_skip_duplicate.append({'source_id': source_id})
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
                await self._bulk_insert(target_db, target_table, to_insert, batch_size)
                stats.inserted = len(to_insert)
            
            # 6. Bulk UPDATE  
            if to_update and update_existing:
                await self._bulk_update(target_db, target_table, to_update, batch_size)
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
    
    async def _bulk_insert(self, db, table: str, records: List[Dict],
                           batch_size: int = DEFAULT_BATCH_SIZE):
        """Insert multiple records."""
        if not records:
            return

        from src.services.pg_coerce import coerce_row, fetch_column_types

        # Read once per table, not per row. Odoo 16 turned every translated field into
        # jsonb, so a v12 varchar value has to be reshaped before asyncpg will send it.
        column_types = await fetch_column_types(db, table)

        # Get columns from first record
        cols = list(records[0]['values'].keys())
        cols_str = ', '.join(f'"{c}"' for c in cols)
        placeholders = ', '.join(f'${i+1}' for i in range(len(cols)))
        sql = f'INSERT INTO "{table}" ({cols_str}) VALUES ({placeholders})'

        # Chunked rather than one giant executemany: it bounds the memory a wide
        # table can take, and the await between chunks hands the event loop back
        # so the UI stays answerable while a large table loads.
        for start in range(0, len(records), batch_size):
            batch = [
                tuple(coerce_row(r['values'], column_types)[c] for c in cols)
                for r in records[start:start + batch_size]
            ]
            await db.executemany(sql, batch)
    
    async def _bulk_update(self, db, table: str, records: List[Dict],
                           batch_size: int = DEFAULT_BATCH_SIZE):
        """Update multiple records."""
        if not records:
            return

        from src.services.pg_coerce import coerce_row, fetch_column_types

        column_types = await fetch_column_types(db, table)

        # Check if table has 'id' column
        id_check = await db.fetch(
            """
            SELECT 1 FROM information_schema.columns 
            WHERE table_name = $1 AND column_name = 'id'
            """,
            table
        )
        has_id = len(id_check) > 0
        
        if not has_id:
            # M2M table - nothing to update by. Matched rows are skipped upstream;
            # re-inserting them is what would duplicate.
            return

        # Get columns from first record
        cols = list(records[0]['values'].keys())
        set_clause = ', '.join([f'"{c}" = ${i+1}' for i, c in enumerate(cols)])
        sql = f'UPDATE "{table}" SET {set_clause} WHERE id = ${len(cols) + 1}'

        for start in range(0, len(records), batch_size):
            batch = []
            for record in records[start:start + batch_size]:
                row = coerce_row(record['values'], column_types)
                batch.append(tuple([row[c] for c in cols] + [record['target_id']]))
            await db.executemany(sql, batch)
