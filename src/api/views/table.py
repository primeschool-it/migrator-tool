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
        
        # Get database config for column retrieval
        config = session_db.query(DatabaseConfig).first()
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
                        session_db.flush()  # Get the ID
                        existing = table_map
                    
                    # Handle column mappings if single table
                    if single_table and existing and source and not skip:
                        # Get target columns
                        target_columns_info = []
                        target_columns = []
                        source_columns = []
                        
                        try:
                            if target_url:
                                target_service = DatabaseService(target_url)
                                target_columns_info = [
                                    {
                                        'name': col['name'],
                                        'required': not col.get('nullable', True)
                                    }
                                    for col in target_service.get_columns(target)
                                ]
                                target_columns = [c['name'] for c in target_columns_info]
                                target_service.dispose()
                            
                            if source_url:
                                source_service = DatabaseService(source_url)
                                source_columns = [col['name'] for col in source_service.get_columns(source)]
                                source_service.dispose()
                        except Exception as e:
                            flash(f'Warning: Could not load columns: {str(e)}', 'warning')
                        
                        # Save column mappings
                        for target_col in target_columns:
                            source_col = request.form.get(f'col_source_{target_col}', '').strip()
                            default_val = request.form.get(f'col_default_{target_col}', '').strip()
                            skip_col = f'col_skip_{target_col}' in request.form
                            
                            # Always save to allow clearing previous selections
                            existing_col = session_db.query(MigrationColumnMap).filter_by(
                                table_map_id=existing.id,
                                target_column=target_col
                            ).first()
                            
                            if existing_col:
                                existing_col.source_column = source_col
                                existing_col.default_value = default_val
                                existing_col.skip = skip_col
                            else:
                                column_map = MigrationColumnMap(
                                    table_map_id=existing.id,
                                    source_column=source_col,
                                    target_column=target_col,
                                    default_value=default_val,
                                    skip=skip_col
                                )
                                session_db.add(column_map)
            
            session_db.commit()
            flash('Table and column mappings saved successfully!' if single_table else 'Table mappings saved successfully!', 'success')
            if single_table:
                return redirect(url_for('table.map_tables', project_id=project_id, table=single_table))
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
        
        # Get column information if single table mode
        target_columns = []
        target_columns_info = []
        source_columns_list = []
        column_suggestions = {}
        column_skips = {}
        column_defaults = {}
        
        select_query = ''
        if single_table and suggestions.get(single_table):
            source_table_name = suggestions[single_table]
            try:
                if target_url:
                    target_service = DatabaseService(target_url)
                    target_cols_raw = target_service.get_columns(single_table)
                    target_columns_info = [
                        {
                            'name': col['name'],
                            'required': not col.get('nullable', True),
                            'type': col.get('type', '')
                        }
                        for col in target_cols_raw
                    ]
                    target_columns = [c['name'] for c in target_columns_info]
                    target_service.dispose()
                
                source_columns_map = {}
                if source_url and source_table_name:
                    source_service = DatabaseService(source_url)
                    source_cols_raw = source_service.get_columns(source_table_name)
                    source_columns_list = [col['name'] for col in source_cols_raw]
                    source_columns_map = {
                        col['name']: col.get('type', '') for col in source_cols_raw
                    }
                    source_service.dispose()
                
                # Get existing column mappings
                table_mapping = session_db.query(MigrationTableMap).filter_by(
                    project_id=project_id,
                    target_table=single_table
                ).first()
                
                if table_mapping:
                    existing_col_mappings = {
                        cm.target_column: (cm.source_column, cm.skip, cm.default_value)
                        for cm in session_db.query(MigrationColumnMap).filter_by(
                            table_map_id=table_mapping.id
                        ).all()
                    }
                    
                    source_cols_set = set(source_columns_list)
                    for target_col in target_columns:
                        if target_col in existing_col_mappings:
                            column_suggestions[target_col] = existing_col_mappings[target_col][0]
                            column_skips[target_col] = existing_col_mappings[target_col][1]
                            column_defaults[target_col] = existing_col_mappings[target_col][2] or ''
                        elif target_col in source_cols_set:
                            column_suggestions[target_col] = target_col
                            column_skips[target_col] = False
                            column_defaults[target_col] = ''
                        else:
                            column_suggestions[target_col] = ''
                            column_skips[target_col] = False
                            column_defaults[target_col] = ''

                # Build preview select query for mapped columns (exclude skipped)
                mapped_pairs = [
                    (tgt, src)
                    for tgt, src in column_suggestions.items()
                    if src and not column_skips.get(tgt)
                ]
                if mapped_pairs and source_table_name:
                    select_list = ',\n    '.join([
                        f'"{src}" AS "{tgt}"' for tgt, src in mapped_pairs
                    ])
                    select_query = f'SELECT\n    {select_list}\nFROM "{source_table_name}";'
            except Exception as e:
                flash(f'Warning: Could not load columns: {str(e)}', 'warning')
        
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
            source_tables=source_tables,
            target_columns=target_columns,
            source_columns_list=source_columns_list,
            column_suggestions=column_suggestions,
            column_skips=column_skips,
            column_defaults=column_defaults,
            target_columns_info=target_columns_info,
            source_columns_map=source_columns_map,
            select_query=select_query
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
