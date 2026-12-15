"""CLI for Odoo Migrator using Typer and Rich."""

import asyncio
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table
from rich.progress import Progress, SpinnerColumn, TextColumn

from src.db.session import init_db, get_db_context
from src.repositories.project import ProjectRepository
from src.schemas.project import ProjectCreate
from src.services.database import ProjectDatabaseService
from src.services.migration import MigrationService, PrepareDatabaseService

app = typer.Typer(help="Odoo Database Migration Tool")
console = Console()


@app.command()
def init():
    """Initialize database."""
    async def _init():
        await init_db()
        console.print("[green]✓[/green] Database initialized")
    
    asyncio.run(_init())


@app.command()
def list_projects():
    """List all projects."""
    async def _list():
        async with get_db_context() as db:
            repo = ProjectRepository(db)
            projects = await repo.get_all()
            
            table = Table(title="Migration Projects")
            table.add_column("ID", style="cyan")
            table.add_column("Name", style="magenta")
            table.add_column("Source", style="green")
            table.add_column("Target", style="yellow")
            table.add_column("DBs", style="blue")
            
            for p in projects:
                table.add_row(
                    str(p.id),
                    p.name,
                    f"{p.source_version} ({p.source_db})",
                    f"{p.target_version} ({p.target_db})",
                    f"{p.source_db} → {p.target_db}"
                )
            
            console.print(table)
    
    asyncio.run(_list())


@app.command()
def create(
    name: str = typer.Option(..., prompt=True),
    source_db: str = typer.Option(..., prompt="Source database"),
    target_db: str = typer.Option(..., prompt="Target database"),
    template_db: str = typer.Option(..., prompt="Template database"),
    source_version: str = typer.Option("12.0", prompt="Source Odoo version"),
    target_version: str = typer.Option("16.0", prompt="Target Odoo version"),
    host: str = typer.Option("localhost", prompt="Database host"),
    port: int = typer.Option(5432, prompt="Port"),
    user: str = typer.Option("odoo", prompt="Database user"),
    password: str = typer.Option(..., prompt="Password", hide_input=True),
    superuser: str = typer.Option("postgres", prompt="Postgres superuser"),
    superpass: str = typer.Option(..., prompt="Superuser password", hide_input=True),
):
    """Create a new migration project."""
    async def _create():
        async with get_db_context() as db:
            repo = ProjectRepository(db)
            
            data = ProjectCreate(
                name=name,
                source_version=source_version,
                target_version=target_version,
                source_host=host,
                source_port=port,
                source_db=source_db,
                source_user=user,
                source_password=password,
                target_host=host,
                target_port=port,
                target_db=target_db,
                target_user=user,
                target_password=password,
                template_host=host,
                template_port=port,
                template_db=template_db,
                template_user=user,
                template_password=password,
                pg_superuser=superuser,
                pg_superpass=superpass,
            )
            
            project = await repo.create(data)
            console.print(f"[green]✓[/green] Created project: {project.name} (ID: {project.id})")
    
    asyncio.run(_create())


@app.command()
def prepare(
    project_id: int = typer.Argument(..., help="Project ID")
):
    """Prepare target database."""
    async def _prepare():
        async with get_db_context() as db:
            repo = ProjectRepository(db)
            project = await repo.get_by_id(project_id)
            
            if not project:
                console.print(f"[red]✗[/red] Project {project_id} not found")
                raise typer.Exit(1)
            
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                console=console
            ) as progress:
                prep = PrepareDatabaseService(
                    project,
                    project.pg_superuser,
                    project.pg_superpass
                )
                
                task = progress.add_task("Recreating database...", total=None)
                await prep.recreate_from_template()
                
                progress.update(task, description="Setting up foreign keys...")
                await prep.setup_foreign_key_cascade()
                
                progress.update(task, description="Creating legacy columns...")
                await prep.create_legacy_id_columns()
                await prep.hold_crons()  # crons off until "Activate crons"
            
            console.print(f"[green]✓[/green] Database prepared for {project.target_db}")
    
    asyncio.run(_prepare())


@app.command()
def migrate(
    project_id: int = typer.Argument(..., help="Project ID"),
    table: str = typer.Option(..., "--table", "-t", help="Table to migrate"),
):
    """Migrate a table."""
    async def _migrate():
        async with get_db_context() as db:
            repo = ProjectRepository(db)
            project = await repo.get_by_id(project_id)
            
            if not project:
                console.print(f"[red]✗[/red] Project {project_id} not found")
                raise typer.Exit(1)
            
            db_service = ProjectDatabaseService(project)
            await db_service.connect_all()
            
            try:
                migration = MigrationService(db_service.source, db_service.target)
                
                # Auto-map if no mapping exists
                column_map = await migration.auto_map_columns(table, table)
                
                with Progress(console=console) as progress:
                    task = progress.add_task(f"Migrating {table}...", total=None)
                    
                    result = await migration.migrate_table(
                        source_table=table,
                        target_table=table,
                        column_map=column_map
                    )
                    
                    progress.update(task, completed=True)
                
                console.print(f"[green]✓[/green] Migrated {result['migrated_rows']} rows in {result['duration']:.2f}s")
            finally:
                await db_service.disconnect_all()
    
    asyncio.run(_migrate())


if __name__ == "__main__":
    app()
