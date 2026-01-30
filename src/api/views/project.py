"""Project management routes."""

from flask import Blueprint, render_template, request, redirect, url_for, flash
from sqlalchemy import text
from src.models import (
    MigrationProject, MigrationTableMap, MigrationColumnMap,
    DatabaseConfig, TargetTable, get_session_local
)
from src.services.database_service import DatabaseService
from src.utils.decorators import require_database_setup
project_bp = Blueprint('project', __name__)


@project_bp.route('/new', methods=['GET', 'POST'])
def new_project():
    """Create new migration project."""
    if request.method == 'POST':
        Session = get_session_local()
        session_db = Session()
        
        try:
            # Check if project name already exists
            existing = session_db.query(MigrationProject).filter_by(
                name=request.form['name']
            ).first()
            
            if existing:
                flash('A project with this name already exists.', 'error')
                return render_template('project_form.html', form_data=request.form)
            
            project = MigrationProject(
                name=request.form['name'],
                description=request.form.get('description'),
                source_version=request.form.get('source_version'),
                target_version=request.form.get('target_version')
            )
            session_db.add(project)
            session_db.commit()
            
            project_id = project.id
            session_db.close()
            
            flash('Project created successfully!', 'success')
            return redirect(url_for('project.project_detail', project_id=project_id))
            
        except Exception as e:
            session_db.rollback()
            session_db.close()
            flash(f'Error creating project: {str(e)}', 'error')
            return render_template('project_form.html', form_data=request.form)
    
    return render_template('project_form.html')


@project_bp.route('/<int:project_id>')
def project_detail(project_id):
    """Display project details and table mappings."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash('Project not found.', 'error')
            return redirect(url_for('index.index'))
        
        target_tables = session_db.query(TargetTable).all()
        mappings = {
            tm.target_table: tm 
            for tm in session_db.query(MigrationTableMap).filter_by(
                project_id=project_id
            ).all()
        }
        
        # Compute column progress per table
        column_counts = {}
        config = session_db.query(DatabaseConfig).first()
        target_url = None
        source_url_masked = None
        target_url_masked = None
        if config:
            target_url = (
                f"postgresql://{config.target_user}:{config.target_password}"
                f"@{config.target_host}:{config.target_port}/{config.target_db}"
            )
            # Build masked connection strings for display (hide passwords)
            source_url_masked = (
                f"postgresql://{config.source_user}:***@{config.source_host}:{config.source_port}/{config.source_db}"
            )
            target_url_masked = (
                f"postgresql://{config.target_user}:***@{config.target_host}:{config.target_port}/{config.target_db}"
            )
        
        target_service = None
        try:
            if target_url:
                target_service = DatabaseService(target_url)
                for tt in target_tables:
                    mapping = mappings.get(tt.name)
                    # Only show progress for non-skipped mapped tables
                    if mapping and not mapping.skip:
                        try:
                            cols = target_service.get_columns(tt.name)
                            total = len(cols) if cols else 0
                        except Exception:
                            total = 0
                        
                        # Get all column mappings for this table
                        all_col_maps = session_db.query(MigrationColumnMap).filter_by(
                            table_map_id=mapping.id
                        ).all()
                        
                        # Count skipped columns to subtract from total
                        skipped_count = sum(1 for cm in all_col_maps if cm.skip)
                        adjusted_total = total - skipped_count
                        
                        # Count mapped columns (non-skipped with source column)
                        mapped = sum(1 for cm in all_col_maps 
                                   if not cm.skip and cm.source_column and cm.source_column.strip())
                        
                        column_counts[tt.name] = {
                            'total': adjusted_total,
                            'mapped': mapped
                        }
        finally:
            if target_service:
                target_service.dispose()
        
        return render_template(
            'project_detail.html',
            project=project,
            target_tables=target_tables,
            mappings=mappings,
            column_counts=column_counts,
            db_config=config,
            source_url_masked=source_url_masked,
            target_url_masked=target_url_masked
        )
        
    except Exception as e:
        import traceback
        print(f"ERROR in project_detail: {str(e)}", flush=True)
        traceback.print_exc()
        flash(f'Error loading project: {str(e)}', 'error')
        return redirect(url_for('index.index'))
    finally:
        session_db.close()


@project_bp.route('/<int:project_id>/delete', methods=['POST'])
def delete_project(project_id):
    """Delete a project."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if project:
            project_name = project.name
            session_db.delete(project)
            session_db.commit()
            flash(f'Project "{project_name}" deleted successfully.', 'success')
        else:
            flash('Project not found.', 'error')
    except Exception as e:
        session_db.rollback()
        flash(f'Error deleting project: {str(e)}', 'error')
    finally:
        session_db.close()
    
    return redirect(url_for('index.index'))


@project_bp.route('/<int:project_id>/auto-map-columns')
def auto_map_columns(project_id):
    """Automatically map all columns for all mapped tables in the project."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash('Project not found.', 'error')
            return redirect(url_for('index.index'))
        
        # Get database config
        config = session_db.query(DatabaseConfig).first()
        if not config:
            flash('Database configuration not found. Please run setup first.', 'error')
            return redirect(url_for('project.project_detail', project_id=project_id))
        
        source_url = (
            f"postgresql://{config.source_user}:{config.source_password}"
            f"@{config.source_host}:{config.source_port}/{config.source_db}"
        )
        target_url = (
            f"postgresql://{config.target_user}:{config.target_password}"
            f"@{config.target_host}:{config.target_port}/{config.target_db}"
        )
        
        # Get all mapped tables (non-skipped)
        table_maps = session_db.query(MigrationTableMap).filter_by(
            project_id=project_id,
            skip=False
        ).all()
        
        total_tables = 0
        total_columns_mapped = 0
        errors = []
        
        for table_map in table_maps:
            if not table_map.source_table or not table_map.target_table:
                continue
            
            try:
                # Get columns from both tables
                target_service = DatabaseService(target_url)
                source_service = DatabaseService(source_url)
                
                target_columns = {col['name']: col for col in target_service.get_columns(table_map.target_table)}
                source_columns = {col['name']: col for col in source_service.get_columns(table_map.source_table)}
                
                target_service.dispose()
                source_service.dispose()
                
                # Auto-map matching columns
                mapped_count = 0
                for target_col_name in target_columns.keys():
                    if target_col_name in source_columns:
                        # Check if mapping already exists
                        existing = session_db.query(MigrationColumnMap).filter_by(
                            table_map_id=table_map.id,
                            target_column=target_col_name
                        ).first()
                        
                        if existing:
                            # Update existing mapping
                            existing.source_column = target_col_name
                            existing.skip = False
                        else:
                            # Create new mapping
                            column_map = MigrationColumnMap(
                                table_map_id=table_map.id,
                                source_column=target_col_name,
                                target_column=target_col_name,
                                skip=False
                            )
                            session_db.add(column_map)
                        mapped_count += 1
                
                if mapped_count > 0:
                    total_tables += 1
                    total_columns_mapped += mapped_count
                    
            except Exception as e:
                errors.append(f"{table_map.target_table}: {str(e)}")
        
        session_db.commit()
        
        # Show success message
        if total_columns_mapped > 0:
            flash(f'Successfully auto-mapped {total_columns_mapped} columns across {total_tables} tables.', 'success')
        else:
            flash('No matching columns found to auto-map.', 'info')
        
        if errors:
            flash(f'Errors encountered: {"; ".join(errors[:5])}', 'warning')
        
    except Exception as e:
        session_db.rollback()
        flash(f'Error during auto-mapping: {str(e)}', 'error')
    finally:
        session_db.close()
    
    return redirect(url_for('project.project_detail', project_id=project_id))
