"""Column mapping routes."""

from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from src.models import (
    MigrationTableMap, MigrationColumnMap, DatabaseConfig,
    get_session_local
)
from src.services.database_service import DatabaseService
column_bp = Blueprint('column', __name__)


@column_bp.route('/map_columns', methods=['GET', 'POST'])
def map_columns(project_id, table_id):
    """Map columns between source and target tables."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        table = session_db.query(MigrationTableMap).filter_by(id=table_id).first()
        if not table:
            flash('Table mapping not found.', 'error')
            return redirect(url_for('project.project_detail', project_id=project_id))
        
        # Get database configuration
        config = session_db.query(DatabaseConfig).first()
        
        # Get columns from databases
        target_columns = []
        source_columns = []
        
        target_url = None
        source_url = None
        
        if config:
            source_url = (
                f"postgresql://{config.source_user}:{config.source_password}"
                f"@{config.source_host}:{config.source_port}/{config.source_db}"
            )
            target_url = (
                f"postgresql://{config.target_user}:{config.target_password}"
                f"@{config.target_host}:{config.target_port}/{config.target_db}"
            )
        
        if target_url:
            try:
                target_service = DatabaseService(target_url)
                target_columns = [
                    col['name'] 
                    for col in target_service.get_columns(table.target_table)
                ]
                target_service.dispose()
            except Exception as e:
                flash(f'Error accessing target database: {str(e)}', 'error')
        
        if source_url:
            try:
                source_service = DatabaseService(source_url)
                source_columns = [
                    col['name']
                    for col in source_service.get_columns(table.source_table)
                ]
                source_service.dispose()
            except Exception as e:
                flash(f'Error accessing source database: {str(e)}', 'error')
        
        # Auto-map if no mappings exist
        existing_count = session_db.query(MigrationColumnMap).filter_by(
            table_map_id=table_id
        ).count()
        
        if existing_count == 0 and source_columns and target_columns:
            source_cols_set = set(source_columns)
            for col in target_columns:
                if col in source_cols_set:
                    column_map = MigrationColumnMap(
                        table_map_id=table_id,
                        source_column=col,
                        target_column=col,
                        skip=False
                    )
                    session_db.add(column_map)
            session_db.commit()
        
        if request.method == 'POST':
            for target_col in target_columns:
                source_col = request.form.get(f'source_{target_col}', '').strip()
                skip = f'skip_{target_col}' in request.form
                
                if source_col or skip:
                    existing = session_db.query(MigrationColumnMap).filter_by(
                        table_map_id=table_id,
                        target_column=target_col
                    ).first()
                    
                    if existing:
                        existing.source_column = source_col
                        existing.skip = skip
                    else:
                        column_map = MigrationColumnMap(
                            table_map_id=table_id,
                            source_column=source_col,
                            target_column=target_col,
                            skip=skip
                        )
                        session_db.add(column_map)
            
            session_db.commit()
            flash('Column mappings saved successfully!', 'success')
            return redirect(url_for('table.table_detail', project_id=project_id, table_id=table_id))
        
        # Prepare data for display
        suggestions = {}
        skips = {}
        existing_mappings = {
            cm.target_column: (cm.source_column, cm.skip)
            for cm in session_db.query(MigrationColumnMap).filter_by(
                table_map_id=table_id
            ).all()
        }
        
        source_cols_set = set(source_columns)
        for target_col in target_columns:
            if target_col in existing_mappings:
                suggestions[target_col] = existing_mappings[target_col][0]
                skips[target_col] = existing_mappings[target_col][1]
            elif target_col in source_cols_set:
                suggestions[target_col] = target_col
                skips[target_col] = False
            else:
                suggestions[target_col] = ''
                skips[target_col] = False
        
        # Categorize columns
        mapped = []
        unmapped = []
        skipped_cols = []
        
        for target_col in target_columns:
            if skips[target_col]:
                skipped_cols.append(target_col)
            elif suggestions[target_col]:
                mapped.append(target_col)
            else:
                unmapped.append(target_col)
        
        return render_template(
            'map_columns.html',
            project_id=project_id,
            table_id=table_id,
            source_table=table.source_table,
            target_table=table.target_table,
            mapped=mapped,
            unmapped=unmapped,
            skipped=skipped_cols,
            suggestions=suggestions,
            skips=skips,
            source_columns=source_columns,
            target_columns=target_columns
        )
        
    except Exception as e:
        logger.error(f"Error mapping columns for table {table_id}: {str(e)}", exc_info=True)
        flash(f'Error: {str(e)}', 'error')
        return redirect(url_for('table.table_detail', project_id=project_id, table_id=table_id))
    finally:
        session_db.close()
