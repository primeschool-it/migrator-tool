"""Migration workflow service."""

import asyncpg
from typing import Optional, List, Dict, Any
from datetime import datetime

from src.models.workflow import MigrationWorkflow, MigrationStep
from src.services.pg_admin import copy_database, describe_sessions


class WorkflowService:
    """Service for managing migration workflows."""
    
    def __init__(self, db):
        self.db = db

    async def _get_project(self, project_id: int):
        """Load the project row (connection details, superuser credentials)."""
        from sqlalchemy import select

        from src.models.project import Project

        result = await self.db.execute(select(Project).where(Project.id == project_id))
        project = result.scalar_one_or_none()
        if not project:
            raise ValueError(f"Project {project_id} not found")
        return project

    async def record_run(self, project_id: int, kind: str, stage, dry_run: bool,
                         ok: bool, summary: str, failed=None, problems=None) -> None:
        """Append one step to the project's run log - the log of this cycle (Recreate
        target clears it). `problems`: what to look at, only when there is something
        (services/cycle_report.py)."""
        workflow = await self.get_or_create_workflow(project_id)
        log = list(workflow.run_log or [])
        log.append({"kind": kind, "stage": stage, "dry_run": dry_run, "ok": ok,
                    "summary": (summary or "")[:300], "at": datetime.now().isoformat(timespec="seconds"),
                    # [{table, error}] - the report itself lives only in memory.
                    "failed": list(failed or [])[:50],
                    **({"problems": problems} if problems else {})})
        workflow.run_log = log[-200:]
        await self.db.commit()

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
        pg_host: str = "localhost",
        pg_port: int = 5432,
        pg_user: str = "postgres",
        pg_password: str = "",
        target_user: Optional[str] = None,
        progress=None,
    ) -> Dict[str, Any]:
        """
        Step 1: Create the target database, optionally from a template.

        Always drops and recreates - the operator asked for a fresh database.

        Reports progress through `progress` (a ProgressTracker) if given: this
        drops and copies a whole database and can take a while, so the UI needs
        to show what is happening rather than freezing on one log line.
        """
        workflow = await self.get_or_create_workflow(project_id)

        def step(message: str, percent: int):
            if progress:
                progress.add_step(message, "running")
                progress.percent = percent
                progress.set_status("running", message)

        def done(message: str):
            if progress:
                progress.update_step(message, "complete")

        conn = None
        try:
            msg = f"Connecting to PostgreSQL at {pg_host}:{pg_port}"
            step(msg, 5)
            conn = await asyncpg.connect(
                host=pg_host,
                port=pg_port,
                user=pg_user,
                password=pg_password,
                database="postgres",
                timeout=30,
            )
            done(msg)

            # Fail early with a clear message: CREATE DATABASE ... TEMPLATE on a
            # missing template gives a cryptic error, and the template is the
            # single most common thing to get wrong.
            if template_db_name:
                msg = f"Checking template database '{template_db_name}'"
                step(msg, 15)
                template_exists = await conn.fetchval(
                    "SELECT 1 FROM pg_database WHERE datname = $1", template_db_name
                )
                if not template_exists:
                    raise Exception(
                        f"Template database '{template_db_name}' does not exist on "
                        f"{pg_host}:{pg_port}. Check the template setting in project settings."
                    )
                done(msg)

            # The project's DB user is what every later stage connects as. Check it
            # exists *before* dropping anything: a wrong one (typically the Odoo login
            # typed where the Postgres role belongs) otherwise surfaces only at Prepare,
            # after the target has already been dropped and recreated.
            if target_user:
                msg = f"Checking DB user '{target_user}'"
                step(msg, 20)
                role_exists = await conn.fetchval(
                    "SELECT 1 FROM pg_roles WHERE rolname = $1", target_user
                )
                if not role_exists:
                    raise Exception(
                        f'Target DB user "{target_user}" does not exist on {pg_host}:{pg_port}. '
                        f"Use the Postgres role Odoo connects as (db_user in odoo.conf), "
                        f"not the Odoo login. Fix it in project settings. Nothing was dropped."
                    )
                done(msg)

            msg = f"Checking whether '{target_db_name}' already exists"
            step(msg, 25)
            existing = await conn.fetchval(
                "SELECT 1 FROM pg_database WHERE datname = $1", target_db_name
            )
            done(msg)
            was_recreated = bool(existing)

            if existing:
                msg = f"Disconnecting other sessions from '{target_db_name}'"
                step(msg, 35)
                terminated = await conn.fetch(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = $1 AND pid <> pg_backend_pid()
                    """,
                    target_db_name,
                )
                done(msg)

                msg = f"Dropping existing database '{target_db_name}'"
                step(msg, 45)
                if progress and terminated:
                    progress.set_status(
                        "running", f"{msg} ({len(terminated)} session(s) disconnected)"
                    )
                # FORCE so a reconnecting client cannot block the drop.
                await conn.execute(f'DROP DATABASE "{target_db_name}" WITH (FORCE)')
                done(msg)

            if template_db_name:
                # A running Odoo keeps a pool of idle connections open on the template,
                # and CREATE DATABASE ... TEMPLATE refuses to copy a database anything is
                # connected to. Terminating those sessions is not enough on its own - the
                # pool reconnects within milliseconds - so copy_database blocks new
                # connections for the duration, clears the existing ones, retries the copy,
                # and always unblocks afterwards. The operator never has to stop the
                # server or run SQL by hand.
                msg = f"Clearing sessions on template '{template_db_name}'"
                step(msg, 55)
                if progress:
                    holders = await describe_sessions(conn, template_db_name)
                    progress.set_status("running", f"{msg}: {holders}")
                done(msg)

                msg = f"Copying '{template_db_name}' into '{target_db_name}'"
                step(msg, 60)
                if progress:
                    progress.set_status(
                        "running", f"{msg} - this can take a while for a large template"
                    )
                await copy_database(conn, template_db_name, target_db_name)
                done(msg)
            else:
                msg = f"Creating empty database '{target_db_name}'"
                step(msg, 60)
                await conn.execute(f'CREATE DATABASE "{target_db_name}"')
                done(msg)

            # What "Prepare" used to be, as its own step and button: add x_legacy_id to
            # every table. It needs nothing but the fresh copy, and a fresh copy is
            # useless without it, so it is part of creating the target.
            from src.services.migration import PrepareDatabaseService

            project = await self._get_project(project_id)
            prep = PrepareDatabaseService(
                project, superuser=pg_user, superpass=pg_password, progress_tracker=progress,
            )
            await prep.create_legacy_id_columns(percent_start=65, percent_end=88, finish=False)
            # The template's crons are off from the start; "Activate crons" turns them
            # back on when the migration is done (services/crons.py).
            await prep.hold_crons()

            msg = "Recording workflow state"
            step(msg, 90)
            workflow.current_step = MigrationStep.DB_PREPARED
            workflow.db_created_at = datetime.now()
            workflow.source_db_name = target_db_name
            workflow.template_db_used = template_db_name

            # The target we just built is a fresh copy of the template: it has no
            # x_legacy_id columns and none of the rows any previous run wrote. Leaving
            # db_prepared_at set would have the UI report a prepared database that does
            # not exist, and Migrate would run against a target with no identity spine.
            workflow.db_prepared_at = datetime.now()
            workflow.prepared_tables = None
            workflow.migrated_tables = []
            workflow.failed_tables = {}
            workflow.run_log = []  # runs on the old target say nothing about this one
            # The per-table log too: one cycle only, the old target's rows are gone.
            from sqlalchemy import delete as _delete
            from src.models.mapping import MigrationLog
            await self.db.execute(_delete(MigrationLog).where(MigrationLog.project_id == project_id))
            workflow.last_error = None
            workflow.last_error_step = None

            # Prepared state is recorded in two places and both must be cleared. The
            # project's flag is the one Prepare itself checks: left set, it refuses the
            # fresh database with "already prepared" and the operator has to hunt for
            # Reset Preparation before they can go on. The table and column mappings are
            # deliberately left alone - they describe the two schemas, not this copy.
            project.is_prepared = True
            project.prepared_at = datetime.now()

            await self.db.commit()
            done(msg)

            verb = "recreated" if was_recreated else "created"
            final = (
                f"Database '{target_db_name}' {verb}"
                + (f" from template '{template_db_name}'" if template_db_name else "")
                + " and ready to migrate into"
            )
            if progress:
                progress.percent = 100
                progress.set_status("complete", final)

            return {
                "success": True,
                "database": target_db_name,
                "template": template_db_name,
                "message": final,
                "recreated": was_recreated,
            }

        except Exception as e:
            if progress:
                progress.set_error(str(e))
            workflow.last_error = str(e)
            workflow.last_error_step = MigrationStep.DB_CREATED
            await self.db.commit()
            return {"success": False, "error": str(e)}
        finally:
            if conn is not None:
                try:
                    await conn.close()
                except Exception:
                    pass

    async def prepare_database(
        self,
        project_id: int,
        target_db,
        tables_config: List[Dict[str, Any]],
        dry_run: bool = False,
        progress=None,
    ) -> Dict[str, Any]:
        """
        Step 2: Prepare the target database. Does not touch the source.

        Adds the x_legacy_id tracking column (left NULL) and computes the FK-safe
        migration order. Ids are not shuffled: primary keys are project-specific
        and the target already holds template rows, so source ids cannot be
        reserved. Rows get fresh ids, are tied back to their origin via
        x_legacy_id, and their children's FKs are remapped from that map.

        Reports through `progress` if given - this ALTERs every table.
        """
        from src.services.fk_graph import fetch_foreign_keys, migration_order
        from src.services.migration import PrepareDatabaseService

        workflow = await self.get_or_create_workflow(project_id)
        tables = [c['table'] for c in tables_config]

        def step(message: str, percent: int):
            if progress:
                progress.add_step(message, "running")
                progress.percent = percent
                progress.set_status("running", message)

        def done(message: str):
            if progress:
                progress.update_step(message, "complete")

        try:
            msg = "Reading foreign keys from the target catalog"
            step(msg, 10)
            fks = await fetch_foreign_keys(target_db)
            done(msg)

            msg = f"Working out migration order for {len(tables)} tables"
            step(msg, 20)
            order, cycles = migration_order(fks, tables=set(tables))
            done(msg)

            if dry_run:
                if progress:
                    progress.percent = 100
                    progress.set_status(
                        "complete", f"Dry run: would prepare {len(tables)} tables"
                    )
                return {
                    "success": True,
                    "dry_run": True,
                    "tables_processed": len(tables),
                    "tables": order,
                    "migration_order": order,
                    "circular_dependencies": cycles,
                }

            project = await self._get_project(project_id)
            msg = "Adding x_legacy_id tracking column to every table"
            step(msg, 30)
            prep = PrepareDatabaseService(
                project,
                superuser=project.pg_superuser or project.target_user,
                superpass=project.pg_superpass or project.target_password,
                progress_tracker=progress,
            )
            await prep.create_legacy_id_columns(percent_start=30, percent_end=95)
            done(msg)

            msg = "Recording workflow state"
            step(msg, 95)
            workflow.current_step = MigrationStep.DB_PREPARED
            workflow.db_prepared_at = datetime.now()
            workflow.prepared_tables = order
            workflow.total_tables = len(tables_config)
            await self.db.commit()
            done(msg)

            final = f"Prepared {len(tables)} tables with x_legacy_id tracking"
            if cycles:
                final += f" ({len(cycles)} circular FK group(s) need a second remap pass)"
            if progress:
                progress.percent = 100
                progress.set_status("complete", final)

            return {
                "success": True,
                "dry_run": False,
                "tables_processed": len(tables),
                "tables": order,
                "migration_order": order,
                "circular_dependencies": cycles,
                "message": final,
            }

        except Exception as e:
            if progress:
                progress.set_error(str(e))
            workflow.last_error = str(e)
            workflow.last_error_step = MigrationStep.DB_PREPARED
            await self.db.commit()
            return {"success": False, "error": str(e)}

    async def start_migration(self, project_id: int) -> Dict[str, Any]:
        """Step 3a: Mark migration as started. Works from any state."""
        workflow = await self.get_or_create_workflow(project_id)
        
        workflow.current_step = MigrationStep.MIGRATING
        workflow.migrated_tables = []
        workflow.failed_tables = {}
        await self.db.commit()
        
        return {
            "success": True,
            "message": "Migration started",
            "total_tables": workflow.total_tables or 0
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
        """Step 3c: Mark migration as completed. Works from any state."""
        workflow = await self.get_or_create_workflow(project_id)
        
        workflow.current_step = MigrationStep.COMPLETED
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
