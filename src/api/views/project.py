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
        if config:
            target_url = (
                f"postgresql://{config.target_user}:{config.target_password}"
                f"@{config.target_host}:{config.target_port}/{config.target_db}"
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
                        
                        mapped_cols = session_db.query(MigrationColumnMap).filter_by(
                            table_map_id=mapping.id, skip=False
                        ).all()
                        mapped = sum(1 for cm in mapped_cols if cm.source_column and cm.source_column.strip())
                        
                        column_counts[tt.name] = {
                            'total': total,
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
            column_counts=column_counts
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
