"""High-performance migration service using Polars."""

import asyncio
import time
from typing import List, Optional, Dict, Any, Callable
from dataclasses import dataclass

import polars as pl
import asyncpg
from tenacity import retry, stop_after_attempt, wait_exponential

from src.core.config import get_settings
from src.core.logging import get_logger
from src.services.database import DatabaseService
from src.services.pg_admin import copy_database

logger = get_logger(__name__)
settings = get_settings()


@dataclass
class MigrationConfig:
    """Configuration for table migration."""
    batch_size: int = 10000
    max_workers: int = 4
    on_conflict: str = "skip"  # skip, update, error


class MigrationService:
    """High-performance migration service."""
    
    def __init__(self, source: DatabaseService, target: DatabaseService):
        self.source = source
        self.target = target
        self.config = MigrationConfig()
    
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True
    )
    async def migrate_table(
        self,
        source_table: str,
        target_table: str,
        column_map: Dict[str, str],  # target_col -> source_col
        defaults: Optional[Dict[str, Any]] = None,
        id_mapping: Optional[Dict[int, int]] = None,
        where_clause: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Migrate a single table using Polars for performance."""
        start_time = time.time()
        logger.info(
            f"Starting migration from {source_table} to {target_table}"
        )
        
        defaults = defaults or {}
        total_migrated = 0
        
        try:
            # Build source query
            columns = list(column_map.values())
            columns_str = ', '.join(f'"{c}"' for c in columns if c)
            
            query = f'SELECT {columns_str} FROM "{source_table}"'
            if where_clause:
                query += f" WHERE {where_clause}"
            
            # Read data from source using Polars
            # Note: Polars doesn't support asyncpg directly, so we use sync connection
            import psycopg2
            
            # Convert asyncpg URL to psycopg2 format
            source_url = self.source.connection_string
            
            # Read with Polars for performance
            df = pl.read_database_uri(query, source_url)
            
            if df.is_empty():
                logger.info(f"No data to migrate from {source_table}")
                return {
                    "success": True,
                    "source_rows": 0,
                    "migrated_rows": 0,
                    "duration": time.time() - start_time
                }
            
            source_count = len(df)
            logger.info(f"Loaded {source_count} rows, {df.shape[1]} columns")
            
            # Transform columns
            rename_map = {v: k for k, v in column_map.items() if v}
            df = df.rename(rename_map)
            
            # Add default values
            for col, val in defaults.items():
                if col not in df.columns:
                    df = df.with_columns(pl.lit(val).alias(col))
            
            # Apply ID mapping if provided
            if id_mapping and "id" in df.columns:
                # Create mapping expression
                mapping_expr = pl.col("id").replace(id_mapping, default=pl.col("id"))
                df = df.with_columns(mapping_expr.alias("id"))
            
            # Write to target in batches
            target_url = self.target.connection_string
            
            # Get column types from target
            target_cols_info = await self.target.get_columns(target_table)
            target_cols = {c["column_name"]: c for c in target_cols_info}
            
            # Filter to only columns that exist in target
            df = df.select([c for c in df.columns if c in target_cols])
            
            # Disable triggers for faster insert
            await self._disable_triggers(target_table)
            
            try:
                # Write using COPY for performance
                await self._bulk_insert(df, target_table, target_url)
                total_migrated = len(df)
            finally:
                await self._enable_triggers(target_table)
            
            duration = time.time() - start_time
            logger.info(
                f"Migration completed: {total_migrated} rows in {duration:.2f}s"
            )
            
            return {
                "success": True,
                "source_rows": source_count,
                "migrated_rows": total_migrated,
                "duration": duration
            }
            
        except Exception as e:
            logger.error(
                f"Migration failed: {str(e)}"
            )
            raise
    
    async def _bulk_insert(self, df: pl.DataFrame, table: str, connection_string: str) -> None:
        """Bulk insert using COPY protocol."""
        import psycopg2
        from io import StringIO
        
        # Convert to CSV
        csv_buffer = StringIO()
        df.write_csv(csv_buffer)
        csv_buffer.seek(0)
        
        conn = psycopg2.connect(connection_string)
        try:
            with conn.cursor() as cursor:
                cursor.copy_expert(
                    f'COPY "{table}" ({",".join(df.columns)}) FROM STDIN WITH (FORMAT CSV, HEADER)',
                    csv_buffer
                )
            conn.commit()
        finally:
            conn.close()
    
    async def _disable_triggers(self, table: str) -> None:
        """Disable triggers on table."""
        try:
            await self.target.execute(f'ALTER TABLE "{table}" DISABLE TRIGGER ALL')
        except Exception as e:
            logger.warning("disable_triggers_failed", table=table, error=str(e))
    
    async def _enable_triggers(self, table: str) -> None:
        """Enable triggers on table."""
        try:
            await self.target.execute(f'ALTER TABLE "{table}" ENABLE TRIGGER ALL')
        except Exception as e:
            logger.warning("enable_triggers_failed", table=table, error=str(e))
    
    async def auto_map_columns(
        self,
        source_table: str,
        target_table: str
    ) -> Dict[str, str]:
        """Auto-map columns by name matching."""
        source_cols = await self.source.get_columns(source_table)
        target_cols = await self.target.get_columns(target_table)
        
        source_names = {c["column_name"] for c in source_cols}
        target_names = {c["column_name"] for c in target_cols}
        
        # Match by name
        mapping = {}
        for tcol in target_names:
            if tcol in source_names:
                mapping[tcol] = tcol
        
        logger.info(
            f"Auto-mapped {len(mapping)}/{len(target_names)} columns"
        )
        
        return mapping
    
    async def build_id_mapping(
        self,
        table: str,
        matching_columns: List[str]
    ) -> Dict[int, int]:
        """Build ID mapping based on matching columns."""
        logger.info(f"Building ID mapping for {table}")
        
        # Get source data
        cols_str = ', '.join(f'"{c}"' for c in matching_columns + ["id"])
        source_query = f'SELECT {cols_str} FROM "{table}" ORDER BY id'
        
        source_url = self.source.connection_string
        target_url = self.target.connection_string
        
        # Read both datasets
        df_source = pl.read_database_uri(source_query, source_url)
        df_target = pl.read_database_uri(
            f'SELECT {cols_str} FROM "{table}" ORDER BY id',
            target_url
        )
        
        # Match rows and build mapping
        mapping = {}
        
        if df_source.is_empty() or df_target.is_empty():
            return mapping
        
        # Join on matching columns
        joined = df_target.join(
            df_source,
            on=matching_columns,
            how="inner",
            suffix="_source"
        )
        
        # Extract mapping
        if "id" in joined.columns and "id_source" in joined.columns:
            mapping = dict(zip(
                joined["id"].to_list(),
                joined["id_source"].to_list()
            ))
        
        logger.info(f"ID mapping built: {len(mapping)} mappings")
        return mapping


class PrepareDatabaseService:
    """Service for preparing target database."""
    
    def __init__(self, project, superuser: str, superpass: str, progress_tracker=None):
        self.project = project
        self.superuser = superuser
        self.superpass = superpass
        self.progress = progress_tracker
    
    async def recreate_from_template(self) -> None:
        """Recreate target database from template."""
        if self.progress:
            self.progress.add_step("Terminating database connections", "running")
            self.progress.set_status("running", "Terminating connections...")
        
        logger.info(
            f"Recreating database {self.project.target_db} from template {self.project.template_db}"
        )
        
        import asyncpg
        
        conn = None
        max_retries = 3
        
        for attempt in range(max_retries):
            try:
                # Connect as superuser to postgres database with timeout
                if self.progress:
                    self.progress.update_step("Terminating database connections", "complete")
                    self.progress.add_step("Connecting to PostgreSQL", "running")
                
                conn = await asyncpg.connect(
                    host=self.project.target_host,
                    port=self.project.target_port,
                    database="postgres",
                    user=self.superuser,
                    password=self.superpass,
                    timeout=30,
                    command_timeout=60
                )
                
                # Forcefully terminate ALL connections to target database
                if self.progress:
                    self.progress.update_step("Connecting to PostgreSQL", "complete")
                    self.progress.add_step("Terminating existing connections", "running")
                
                await conn.execute(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = $1
                    AND pid <> pg_backend_pid()
                    """,
                    self.project.target_db
                )
                
                # Wait for connections to terminate
                await asyncio.sleep(1)
                
                # Check if database exists and force drop
                db_exists = await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = $1)",
                    self.project.target_db
                )
                
                if db_exists:
                    if self.progress:
                        self.progress.update_step("Terminating existing connections", "complete")
                        self.progress.add_step(f"Dropping database '{self.project.target_db}'", "running")
                        self.progress.set_status("running", f"Dropping database...")
                    
                    logger.info(f"Dropping existing database {self.project.target_db}")
                    await conn.execute(f'DROP DATABASE "{self.project.target_db}" WITH (FORCE)')
                    
                    # Wait for drop to complete
                    await asyncio.sleep(0.5)
                
                # Check if template exists
                if self.progress:
                    self.progress.update_step(f"Dropping database '{self.project.target_db}'", "complete")
                    self.progress.add_step(f"Verifying template database", "running")
                
                template_exists = await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = $1)",
                    self.project.template_db
                )
                
                if not template_exists:
                    raise Exception(f"Template database '{self.project.template_db}' does not exist")
                
                # Create from template
                if self.progress:
                    self.progress.update_step(f"Verifying template database", "complete")
                    self.progress.add_step(f"Creating database from template", "running")
                    self.progress.set_status("running", f"Creating database from template...")
                
                logger.info(f"Creating database {self.project.target_db} from template")
                # Clearing the target is not enough: the copy also needs the *template*
                # free of connections, and a running Odoo holds an idle pool on it.
                # copy_database blocks, terminates, copies and unblocks. See pg_admin.
                await copy_database(
                    conn,
                    self.project.template_db,
                    self.project.target_db,
                    owner=self.project.target_user,
                )
                
                if self.progress:
                    self.progress.update_step(f"Creating database from template", "complete")
                    self.progress.percent = 10
                
                logger.info(f"Database {self.project.target_db} recreated successfully")
                break  # Success, exit retry loop
                
            except asyncpg.exceptions.DuplicateDatabaseError:
                if attempt < max_retries - 1:
                    logger.warning(f"Database still exists, retrying... (attempt {attempt + 1})")
                    if self.progress:
                        self.progress.set_status("running", f"Retrying... (attempt {attempt + 1})")
                    await asyncio.sleep(2)  # Wait longer before retry
                    if conn:
                        await conn.close()
                        conn = None
                    continue
                else:
                    raise Exception(f"Failed to drop database after {max_retries} attempts. Database may still be in use.")
                    
            except asyncpg.exceptions.ObjectInUseError:
                if attempt < max_retries - 1:
                    logger.warning(f"Database in use, retrying... (attempt {attempt + 1})")
                    if self.progress:
                        self.progress.set_status("running", f"Database in use, retrying...")
                    await asyncio.sleep(2)
                    if conn:
                        await conn.close()
                        conn = None
                    continue
                else:
                    raise Exception("Database is in use. Please close other connections and try again.")
                    
            except Exception as e:
                raise Exception(f"Failed to recreate database: {str(e)}")
                
            finally:
                if conn:
                    await conn.close()
                    conn = None
    
    async def setup_foreign_key_cascade(self) -> None:
        """Setup ON UPDATE CASCADE for all foreign keys."""
        logger.info("Setting up foreign keys with CASCADE")
        
        if self.progress:
            self.progress.add_step(f"Setting up foreign keys with CASCADE", "running")
            self.progress.set_status("running", f"Setting up foreign keys...")
        
        conn = None
        try:
            # Connect to target with timeout
            conn = await asyncpg.connect(
                host=self.project.target_host,
                port=self.project.target_port,
                database=self.project.target_db,
                user=self.superuser,
                password=self.superpass,
                timeout=30,
                command_timeout=120
            )
            
            # Get all foreign keys
            fks = await conn.fetch(
                """
                SELECT
                    tc.table_name,
                    kcu.column_name,
                    ccu.table_name AS foreign_table_name,
                    ccu.column_name AS foreign_column_name,
                    tc.constraint_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu 
                    ON tc.constraint_name = kcu.constraint_name
                JOIN information_schema.constraint_column_usage ccu 
                    ON ccu.constraint_name = tc.constraint_name
                WHERE tc.constraint_type = 'FOREIGN KEY'
                """
            )
            
            total_fks = len(fks)
            updated = 0
            skipped = []
            
            for fk in fks:
                try:
                    # Drop and recreate with CASCADE
                    await conn.execute(
                        f'ALTER TABLE "{fk["table_name"]}" '
                        f'DROP CONSTRAINT IF EXISTS "{fk["constraint_name"]}"'
                    )
                    await conn.execute(
                        f'ALTER TABLE "{fk["table_name"]}" '
                        f'ADD CONSTRAINT "{fk["constraint_name"]}" '
                        f'FOREIGN KEY ("{fk["column_name"]}") '
                        f'REFERENCES "{fk["foreign_table_name"]}" ("{fk["foreign_column_name"]}") '
                        f'ON UPDATE CASCADE'
                    )
                    updated += 1
                    
                    # Update progress every 100 constraints
                    if updated % 100 == 0:
                        logger.info(f"Progress: {updated}/{total_fks} foreign keys updated")
                        if self.progress:
                            percent = 10 + int((updated / total_fks) * 60)  # 10-70% range
                            self.progress.percent = percent
                            self.progress.set_status("running", f"Updated {updated}/{total_fks} foreign keys...")
                        
                except Exception as e:
                    skipped.append(f"{fk['constraint_name']}: {str(e)[:50]}")
                    continue
            
            if skipped:
                logger.warning(f"Skipped {len(skipped)} foreign keys")
            
            if self.progress:
                self.progress.update_step(f"Setting up foreign keys with CASCADE", "complete")
                self.progress.percent = 70
            
            logger.info(f"Updated {updated}/{total_fks} foreign keys")
            
        finally:
            if conn:
                await conn.close()
    
    async def hold_crons(self) -> dict:
        """Switch every cron of the fresh target off, remembering its state (services/crons.py)."""
        from src.services.crons import hold_crons
        conn = await asyncpg.connect(
            host=self.project.target_host, port=self.project.target_port,
            database=self.project.target_db, user=self.superuser,
            password=self.superpass, timeout=30)
        try:
            held = await hold_crons(conn)
        finally:
            await conn.close()
        if self.progress:
            self.progress.add_step(f"Crons: {held['switched_off']} switched off - "
                                   "Activate crons when the migration is done", "complete")
        return held

    async def create_legacy_id_columns(
        self, percent_start: int = 70, percent_end: int = 100, finish: bool = True
    ) -> None:
        """Add the x_legacy_id tracking column to every table with an id.

        percent_start/percent_end bound the progress this reports, so a caller
        that runs this as one stage of a bigger job and a caller that runs it
        alone can both show a sensible bar.
        """
        logger.info("Creating x_legacy_id columns")
        
        if self.progress:
            self.progress.add_step(f"Creating x_legacy_id columns", "running")
            self.progress.set_status("running", f"Creating legacy ID columns...")
        
        conn = None
        try:
            # Connect with timeout
            conn = await asyncpg.connect(
                host=self.project.target_host,
                port=self.project.target_port,
                database=self.project.target_db,
                user=self.superuser,
                password=self.superpass,
                timeout=30,
                command_timeout=120
            )
            
            # Get all tables
            tables = await conn.fetch(
                """
                SELECT table_name 
                FROM information_schema.tables 
                WHERE table_schema = 'public' 
                AND table_type = 'BASE TABLE'
                ORDER BY table_name
                """
            )
            
            total_tables = len(tables)
            skipped_tables = []
            processed = 0
            
            for table in tables:
                table_name = table["table_name"]
                
                try:
                    # Check if x_legacy_id column already exists
                    exists = await conn.fetchval(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM information_schema.columns 
                            WHERE table_schema = 'public' 
                            AND table_name = $1 
                            AND column_name = 'x_legacy_id'
                        )
                        """,
                        table_name
                    )
                    
                    if exists:
                        continue
                    
                    # Check if table has an 'id' column
                    has_id = await conn.fetchval(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM information_schema.columns 
                            WHERE table_schema = 'public'
                            AND table_name = $1 
                            AND column_name = 'id'
                        )
                        """,
                        table_name
                    )
                    
                    # Add x_legacy_id column.
                    #
                    # It is deliberately left NULL. x_legacy_id means "this row came
                    # from source row N" and is stamped only when a source row is
                    # actually written into it. Seeding it to `id` would make every
                    # pre-existing template row claim to be the source row with the
                    # same id, and migrate_table's lookup
                    # (target_lookup[x_legacy_id] = id) would then match unrelated
                    # source records onto template rows and overwrite them.
                    await conn.execute(
                        f'ALTER TABLE "{table_name}" ADD COLUMN IF NOT EXISTS x_legacy_id INTEGER'
                    )

                    # Lookups are keyed on x_legacy_id for every row of every
                    # migrated table, so the index is not optional.
                    if has_id:
                        await conn.execute(
                            f'CREATE INDEX IF NOT EXISTS "{table_name}_x_legacy_id_idx" '
                            f'ON "{table_name}" (x_legacy_id)'
                        )

                    processed += 1
                    
                    # Progress update every 50 tables
                    if processed % 50 == 0:
                        logger.info(f"Progress: {processed}/{total_tables} tables processed")
                        if self.progress:
                            span = max(percent_end - percent_start, 0)
                            self.progress.percent = percent_start + int(
                                (processed / total_tables) * span
                            )
                            self.progress.set_status("running", f"Processed {processed}/{total_tables} tables...")
                    
                except Exception as e:
                    # Log but don't fail - some system tables may not be alterable
                    skipped_tables.append(f"{table_name}: {str(e)[:50]}")
                    continue
            
            if skipped_tables:
                logger.warning(f"Skipped {len(skipped_tables)} tables: {skipped_tables}")
            
            if self.progress:
                self.progress.update_step(f"Creating x_legacy_id columns", "complete")
                if finish:  # not when it is one part of a bigger job (create target)
                    self.progress.percent = 100
                    self.progress.set_status("complete", "Database prepared successfully")
            
            logger.info(f"Created legacy columns in {processed}/{total_tables} tables")
            
        finally:
            if conn:
                await conn.close()
