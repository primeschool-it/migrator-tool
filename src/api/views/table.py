"""Table mapping routes."""

from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from src.models import (
    MigrationProject, MigrationTableMap, MigrationColumnMap,
    DatabaseConfig, SourceTable, TargetTable, get_session_local
)
from src.services.database_service import DatabaseService
table_bp = Blueprint('table', __name__)


@table_bp.route('/map_tables', methods=['GET', 'POST'])
def map_tables(project_id):
    """Map source tables to target tables."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash('Project not found.', 'error')
            return redirect(url_for('index.index'))
        
        # Check if we're mapping a single table
        single_table = request.args.get('table')
        
        all_target_tables = [t.name for t in session_db.query(TargetTable).all()]
        source_tables = [t.name for t in session_db.query(SourceTable).all()]
        
        # Filter to single table if specified
        if single_table:
            target_tables = [single_table] if single_table in all_target_tables else []
            if not target_tables:
                flash(f'Table {single_table} not found.', 'error')
                return redirect(url_for('project.project_detail', project_id=project_id))
        else:
            target_tables = all_target_tables
        
        if request.method == 'POST':
            for target in target_tables:
                source = request.form.get(f'source_{target}', '').strip()
                skip = f'skip_{target}' in request.form
                
                if source or skip:
                    # Check if mapping exists
                    existing = session_db.query(MigrationTableMap).filter_by(
                        project_id=project_id,
                        target_table=target
                    ).first()
                    
                    if existing:
                        existing.source_table = source
                        existing.skip = skip
                    else:
                        table_map = MigrationTableMap(
                            project_id=project_id,
                            source_table=source,
                            target_table=target,
                            skip=skip
                        )
                        session_db.add(table_map)
            
            session_db.commit()
            flash('Table mapping saved successfully!' if single_table else 'Table mappings saved successfully!', 'success')
            return redirect(url_for('project.project_detail', project_id=project_id))
        
        # Prepare data for display
        suggestions = {}
        skips = {}
        existing_mappings = {
            tm.target_table: (tm.source_table, tm.skip)
            for tm in session_db.query(MigrationTableMap).filter_by(
                project_id=project_id
            ).all()
        }
        
        source_tables_set = set(source_tables)
        for target in target_tables:
            if target in existing_mappings:
                suggestions[target] = existing_mappings[target][0]
                skips[target] = existing_mappings[target][1]
            elif target in source_tables_set:
                suggestions[target] = target
                skips[target] = False
            else:
                suggestions[target] = ''
                skips[target] = False
        
        # Categorize tables
        mapped = []
        unmapped = []
        skipped = []
        table_ids = {}
        mapped_target_tables = set()
        
        # First, get all existing mappings
        for tm in session_db.query(MigrationTableMap).filter_by(project_id=project_id).all():
            table_ids[tm.target_table] = tm.id
            mapped_target_tables.add(tm.target_table)
            if tm.skip:
                skipped.append(tm.target_table)
            elif tm.source_table:
                mapped.append(tm.target_table)
            else:
                unmapped.append(tm.target_table)
        
        # Add target tables that haven't been mapped yet to unmapped list
        for target in target_tables:
            if target not in mapped_target_tables:
                unmapped.append(target)
        
        return render_template(
            'map_tables.html',
            project=project,
            mapped=mapped,
            unmapped=unmapped,
            skipped=skipped,
            suggestions=suggestions,
            skips=skips,
            table_ids=table_ids,
            single_table=single_table,
            source_tables=source_tables
        )
        
    except Exception as e:
        flash(f'Error: {str(e)}', 'error')
        return redirect(url_for('project.project_detail', project_id=project_id))
    finally:
        session_db.close()


@table_bp.route('/<int:table_id>')
def table_detail(project_id, table_id):
    """Display table mapping details."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        table = session_db.query(MigrationTableMap).filter_by(id=table_id).first()
        if not table:
            flash('Table mapping not found.', 'error')
            return redirect(url_for('project.project_detail', project_id=project_id))
        
        columns = session_db.query(MigrationColumnMap).filter_by(table_map_id=table_id).all()
        
        return render_template(
            'table_detail.html',
            table=table,
            columns=columns,
            project_id=project_id
        )
        
    except Exception as e:
        flash(f'Error: {str(e)}', 'error')
        return redirect(url_for('project.project_detail', project_id=project_id))
    finally:
        session_db.close()
