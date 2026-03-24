"""Migration workflow service."""

import asyncpg
from typing import Optional, List, Dict, Any
from datetime import datetime

from src.models.workflow import MigrationWorkflow, MigrationStep


class WorkflowService:
    """Service for managing migration workflows."""
    
    def __init__(self, db):
        self.db = db
    
    async def get_or_create_workflow(self, project_id: int) -> MigrationWorkflow:
        """Get existing workflow or create new one."""
        from sqlalchemy import select
        
        result = await self.db.execute(
            select(MigrationWorkflow).where(MigrationWorkflow.project_id == project_id)
        )
        workflow = result.scalar_one_or_none()
        
        if not workflow:
            workflow = MigrationWorkflow(project_id=project_id)
            self.db.add(workflow)
            await self.db.commit()
            await self.db.refresh(workflow)
        
        return workflow
    
    async def create_database_from_template(
        self,
        project_id: int,
        target_db_name: str,
        template_db_name: Optional[str] = None,
        drop_if_exists: bool = False,
        pg_host: str = "localhost",
        pg_port: int = 5432,
        pg_user: str = "postgres",
        pg_password: str = ""
    ) -> Dict[str, Any]:
        """
        Step 1: Create target database from template.
        
        Args:
            target_db_name: Name for the new database
            template_db_name: Template database (None for empty DB)
            drop_if_exists: If True, drop existing database before creating
        """
        workflow = await self.get_or_create_workflow(project_id)
        
        try:
            # Connect to postgres to create DB
            conn = await asyncpg.connect(
                host=pg_host,
                port=pg_port,
                user=pg_user,
                password=pg_password,
                database="postgres"
            )
            
            # Check if target DB exists
            existing = await conn.fetch(
                "SELECT 1 FROM pg_database WHERE datname = $1",
                target_db_name
            )
            
            if existing:
                if drop_if_exists:
                    # Terminate existing connections and drop
                    await conn.execute(
                        f"""
                        SELECT pg_terminate_backend(pid) 
                        FROM pg_stat_activity 
                        WHERE datname = '{target_db_name}'
                        """
                    )
                    await conn.execute(f'DROP DATABASE "{target_db_name}"')
                else:
                    await conn.close()
                    return {
                        "success": False,
                        "error": f"Database '{target_db_name}' already exists",
                        "suggestion": "Use a different name or enable 'drop if exists'"
                    }
            
            # Create database
            if template_db_name:
                # From template
                await conn.execute(
                    f'CREATE DATABASE "{target_db_name}" TEMPLATE "{template_db_name}"'
                )
            else:
                # Empty database
                await conn.execute(f'CREATE DATABASE "{target_db_name}"')
            
            await conn.close()
            
            # Update workflow
            workflow.advance_step(MigrationStep.DB_CREATED)
            workflow.source_db_name = target_db_name
            workflow.template_db_used = template_db_name
            await self.db.commit()
            
            return {
                "success": True,
                "database": target_db_name,
                "template": template_db_name,
                "message": f"Database '{target_db_name}' created successfully"
            }
            
        except Exception as e:
            workflow.last_error = str(e)
            workflow.last_error_step = MigrationStep.DB_CREATED
            await self.db.commit()
            return {"success": False, "error": str(e)}
    
    async def prepare_database(
        self,
        project_id: int,
        source_db,
        target_db,
        tables_config: List[Dict[str, Any]],
        dry_run: bool = False
    ) -> Dict[str, Any]:
        """
        Step 2: Prepare database by shuffling IDs.
        """
        from src.services.id_shuffle import IDShuffler
        
        workflow = await self.get_or_create_workflow(project_id)
        
        # Validate workflow state
        if workflow.current_step not in [MigrationStep.DB_CREATED, MigrationStep.FAILED]:
            return {
                "success": False,
                "error": f"Cannot prepare database from state: {workflow.current_step}",
                "current_step": workflow.current_step,
                "message": "Database must be created first"
            }
        
        try:
            shuffler = IDShuffler(target_db)
            results = []
            prepared_tables = []
            
            for config in tables_config:
                table = config['table']
                matching_columns = config.get('matching_columns')
                source_table = config.get('source_table', table)
                
                # Build ID mapping
                id_mapping, match_method = await shuffler.get_id_mapping_from_matching(
                    source_db, target_db,
                    source_table, table,
                    matching_columns
                )
                
                # Shuffle IDs
                result = await shuffler.shuffle_table_ids(table, id_mapping, dry_run)
                
                if match_method == 'criteria':
                    result.criteria_matches = len(id_mapping)
                elif match_method == 'xml_id':
                    result.xml_id_matches = len(id_mapping)
                
                results.append(result)
                prepared_tables.append(table)
            
            if not dry_run:
                # Update workflow
                workflow.advance_step(MigrationStep.DB_PREPARED)
                workflow.prepared_tables = prepared_tables
                workflow.total_tables = len(tables_config)
                await self.db.commit()
            
            return {
                "success": True,
                "dry_run": dry_run,
                "tables_processed": len(results),
                "results": [
                    {
                        "table": r.table,
                        "aligned": r.aligned,
                        "shuffled": r.shuffled,
                        "errors": r.errors
                    }
                    for r in results
                ]
            }
            
        except Exception as e:
            workflow.last_error = str(e)
            workflow.last_error_step = MigrationStep.DB_PREPARED
            await self.db.commit()
            return {"success": False, "error": str(e)}
    
    async def start_migration(self, project_id: int) -> Dict[str, Any]:
        """Step 3a: Mark migration as started."""
        workflow = await self.get_or_create_workflow(project_id)
        
        if workflow.current_step != MigrationStep.DB_PREPARED:
            return {
                "success": False,
                "error": "Database must be prepared before migration",
                "current_step": workflow.current_step
            }
        
        workflow.advance_step(MigrationStep.MIGRATING)
        workflow.migrated_tables = []
        workflow.failed_tables = {}
        await self.db.commit()
        
        return {
            "success": True,
            "message": "Migration started",
            "total_tables": workflow.total_tables
        }
    
    async def record_table_migration(
        self,
        project_id: int,
        table_name: str,
        success: bool,
        error: Optional[str] = None
    ):
        """Step 3b: Record individual table migration result."""
        workflow = await self.get_or_create_workflow(project_id)
        
        if workflow.current_step != MigrationStep.MIGRATING:
            return
        
        if success:
            if workflow.migrated_tables is None:
                workflow.migrated_tables = []
            workflow.migrated_tables.append(table_name)
            workflow.completed_tables += 1
        else:
            if workflow.failed_tables is None:
                workflow.failed_tables = {}
            workflow.failed_tables[table_name] = error or "Unknown error"
        
        await self.db.commit()
    
    async def complete_migration(self, project_id: int) -> Dict[str, Any]:
        """Step 3c: Mark migration as completed."""
        workflow = await self.get_or_create_workflow(project_id)
        
        if workflow.current_step != MigrationStep.MIGRATING:
            return {
                "success": False,
                "error": "Migration not in progress",
                "current_step": workflow.current_step
            }
        
        workflow.advance_step(MigrationStep.COMPLETED)
        await self.db.commit()
        
        return {
            "success": True,
            "message": "Migration completed",
            "tables_migrated": len(workflow.migrated_tables or []),
            "tables_failed": len(workflow.failed_tables or {})
        }
    
    async def reset_workflow(self, project_id: int) -> Dict[str, Any]:
        """Reset workflow to initial state."""
        workflow = await self.get_or_create_workflow(project_id)
        workflow.reset()
        await self.db.commit()
        
        return {
            "success": True,
            "message": "Workflow reset to initial state"
        }
    
    async def get_workflow_status(self, project_id: int) -> Dict[str, Any]:
        """Get full workflow status."""
        workflow = await self.get_or_create_workflow(project_id)
        return workflow.to_dict()
