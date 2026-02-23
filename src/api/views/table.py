from flask import Blueprint, render_template, request, redirect, url_for, flash, session, send_file, make_response
import json
from src.models import (
    MigrationProject, MigrationTableMap, MigrationColumnMap,
    DatabaseConfig, SourceTable, TargetTable, get_session_local
)
from src.services.database_service import DatabaseService
table_bp = Blueprint('table', __name__)


@table_bp.route('/<int:project_id>/table/<int:table_id>')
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

@table_bp.route('/<int:project_id>/map_keys/<table>', methods=['POST'])
def map_keys(project_id, table):
    """Map data between source and target tables based on selected columns and store as JSON in DB."""
    from src.models import TableDataMapping
    Session = get_session_local()
    session_db = Session()
    try:
        # Accept comma-separated columns from text field
        matching_columns_raw = request.form.get('matching_columns', '').strip()
        matching_columns = [col.strip() for col in matching_columns_raw.split(',') if col.strip()]
        if not matching_columns:
            flash('No matching columns selected.', 'error')
            return redirect(url_for('table.map_tables', project_id=project_id, table=table))

        config = session_db.query(DatabaseConfig).first()
        if not config:
            flash('Database config not found.', 'error')
            return redirect(url_for('table.map_tables', project_id=project_id, table=table))
        source_url = (
            f"postgresql://{config.source_user}:{config.source_password}"
            f"@{config.source_host}:{config.source_port}/{config.source_db}"
        )
        target_url = (
            f"postgresql://{config.target_user}:{config.target_password}"
            f"@{config.target_host}:{config.target_port}/{config.target_db}"
        )
        source_service = DatabaseService(source_url)
        target_service = DatabaseService(target_url)

        from sqlalchemy import text
        matches = {}
        # Always fetch rows for later use
        source_rows = source_service.get_all_rows(table)
        target_rows = target_service.get_all_rows(table)

        # --- XML-ID mapping first ---
        src_xml = {}
        dst_xml = {}
        src_model = table.replace('_', '.')
        dst_model = table.replace('_', '.')
        src_query = text("SELECT name, res_id, id FROM ir_model_data WHERE model = :model")
        dst_query = text("SELECT name, res_id, id FROM ir_model_data WHERE model = :model")
        with source_service.get_connection() as conn:
            for row in conn.execute(src_query, {'model': src_model}):
                src_xml[(row[0], row[1])] = row[2]
        with target_service.get_connection() as conn:
            for row in conn.execute(dst_query, {'model': dst_model}):
                dst_xml[(row[0], row[1])] = row[2]
        # XML-ID matches
        for key in dst_xml:
            if key in src_xml:
                matches[dst_xml[key]] = src_xml[key]

        # --- Fallback: column-based mapping for unmatched target rows ---
        if matching_columns:
            def row_key(row):
                return tuple(row.get(col) for col in matching_columns)
            src_map = {row_key(row): row['id'] for row in source_rows if all(row.get(col) is not None for col in matching_columns) and 'id' in row}
            dst_map = {row_key(row): row['id'] for row in target_rows if all(row.get(col) is not None for col in matching_columns) and 'id' in row}
            # Only map target rows not already matched by XML-ID
            for key, dst_id in dst_map.items():
                if dst_id not in matches:
                    src_id = src_map.get(key)
                    if src_id is not None:
                        matches[dst_id] = src_id
        source_service.dispose()
        target_service.dispose()

        mapping_obj = session_db.query(TableDataMapping).filter_by(project_id=project_id, table_name=table).first()
        mapping_json = {
            'table': table,
            'matching_columns': matching_columns,
            'matches': matches,
            'match_count': len(matches),
            'target_count': len(target_rows),
            'source_count': len(source_rows)
        }
        if mapping_obj:
            mapping_obj.mapping_json = mapping_json
        else:
            mapping_obj = TableDataMapping(
                project_id=project_id,
                table_name=table,
                mapping_json=mapping_json
            )
            session_db.add(mapping_obj)
        session_db.commit()
        flash(f"Mapped {len(matches)} rows based on columns: {', '.join(matching_columns)}. You can now view or edit the mapping.", 'success')
        return redirect(url_for('table.map_tables', project_id=project_id, table=table))
    except Exception as e:
        session_db.rollback()
        flash(f'Error mapping data: {str(e)}', 'error')
        return redirect(url_for('table.map_tables', project_id=project_id, table=table))
    finally:
        session_db.close()

# --- Edit Data Mapping JSON ---
@table_bp.route('/<int:project_id>/edit_data_mapping/<table>', methods=['GET', 'POST'])
def edit_data_mapping(project_id, table):
    from src.models import TableDataMapping
    Session = get_session_local()
    session_db = Session()
    try:
        mapping_obj = session_db.query(TableDataMapping).filter_by(project_id=project_id, table_name=table).first()
        if not mapping_obj:
            flash('No mapping data found for this table.', 'error')
            return redirect(url_for('table.map_tables', project_id=project_id, table=table))
        if request.method == 'POST':
            try:
                new_json = request.form.get('mapping_json')
                mapping_obj.mapping_json = json.loads(new_json)
                session_db.commit()
                flash('Mapping JSON updated successfully.', 'success')
            except Exception as e:
                session_db.rollback()
                flash(f'Error updating mapping JSON: {str(e)}', 'error')
        # Show editable JSON in textarea
        pretty_json = json.dumps(mapping_obj.mapping_json, indent=2, ensure_ascii=False)
        return render_template('edit_data_mapping.html',
                              project_id=project_id,
                              table=table,
                              mapping_json=pretty_json)
    finally:
        session_db.close()
"""Table mapping routes."""



@table_bp.route('/<int:project_id>/map_tables', methods=['GET', 'POST'])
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
        mapping_key = None
        existing_mappings = {
            tm.target_table: (tm.source_table, tm.skip)
            for tm in session_db.query(MigrationTableMap).filter_by(
                project_id=project_id
            ).all()
        }
        # Get mapping key from TableDataMapping if exists
        if single_table:
            from src.models import TableDataMapping
            mapping_obj = session_db.query(TableDataMapping).filter_by(project_id=project_id, table_name=single_table).first()
            if mapping_obj and mapping_obj.mapping_json and 'matching_columns' in mapping_obj.mapping_json:
                mapping_key = ','.join(mapping_obj.mapping_json['matching_columns'])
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
        source_columns_map = {}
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
            select_query=select_query,
            mapping_key=mapping_key,
            mapping_obj=mapping_obj if single_table else None
        )
        
    except Exception as e:
        flash(f'Error: {str(e)}', 'error')
        return redirect(url_for('project.project_detail', project_id=project_id))
    finally:
        session_db.close()
# --- Migrate Single Table ---
@table_bp.route('/<int:project_id>/migrate/<table>', methods=['POST'])
def migrate_table(project_id, table):
    """Migrate a single table for the given project using pandas, following legacy logic."""
    import pandas as pd
    from sqlalchemy import create_engine, text
    from src.models import TableDataMapping
    Session = get_session_local()
    session_db = Session()
    try:
        # Get DB config
        config = session_db.query(DatabaseConfig).first()
        if not config:
            msg = 'Database config not found.'
            print(msg)
            return render_template('migration_result.html',
                                   project_id=project_id,
                                   table=table,
                                   success=False,
                                   message=msg)
        source_url = (
            f"postgresql://{config.source_user}:{config.source_password}"
            f"@{config.source_host}:{config.source_port}/{config.source_db}"
        )
        target_url = (
            f"postgresql://{config.target_user}:{config.target_password}"
            f"@{config.target_host}:{config.target_port}/{config.target_db}"
        )
        source_engine = create_engine(source_url)
        target_engine = create_engine(target_url)

        # Get mapping info
        mapping_obj = session_db.query(TableDataMapping).filter_by(project_id=project_id, table_name=table).first()
        if not mapping_obj or not mapping_obj.mapping_json:
            msg = 'No mapping data found for this table.'
            print(msg)
            return render_template('migration_result.html',
                                   project_id=project_id,
                                   table=table,
                                   success=False,
                                   message=msg)
        mapping_json = mapping_obj.mapping_json
        matching_columns = mapping_json.get('matching_columns', [])

        # Get source/target table names
        table_map = session_db.query(MigrationTableMap).filter_by(project_id=project_id, target_table=table).first()
        if not table_map or not table_map.source_table:
            msg = 'Table mapping not found or source table not set.'
            print(msg)
            return render_template('migration_result.html',
                                   project_id=project_id,
                                   table=table,
                                   success=False,
                                   message=msg)
        source_table = table_map.source_table
        target_table = table_map.target_table

        # Get column mapping (target -> source)
        col_maps = session_db.query(MigrationColumnMap).filter_by(table_map_id=table_map.id).all()
        column_map = {cm.target_column: cm.source_column for cm in col_maps if cm.source_column and not cm.skip}
        default_map = {cm.target_column: cm.default_value for cm in col_maps if cm.default_value and not cm.skip}

        # Read source data
        src_cols = [src for src in column_map.values() if src]
        if not src_cols:
            msg = 'No source columns mapped for this table.'
            print(msg)
            return render_template('migration_result.html',
                                   project_id=project_id,
                                   table=table,
                                   success=False,
                                   message=msg)
        col_list = ', '.join([f'"{col}"' for col in src_cols])
        src_query = f'SELECT {col_list} FROM "{source_table}"'
        count_src_query = f'SELECT COUNT(*) FROM "{source_table}"'
        count_dst_query = f'SELECT COUNT(*) FROM "{target_table}"'
        try:
            df = pd.read_sql(src_query, source_engine)
            src_count = pd.read_sql(count_src_query, source_engine).iloc[0,0]
            dst_count_before = pd.read_sql(count_dst_query, target_engine).iloc[0,0]
        except Exception as e:
            msg = f'Error reading source or destination table: {str(e)}'
            print(msg)
            return render_template('migration_result.html',
                                   project_id=project_id,
                                   table=table,
                                   success=False,
                                   message=msg)

        # Rename columns to match target
        rename_map = {v: k for k, v in column_map.items()}
        df = df.rename(columns=rename_map)

        # Add default values for missing columns
        for tgt_col, default_val in default_map.items():
            if tgt_col not in df.columns:
                df[tgt_col] = default_val

        # Fill NA with default values if specified
        for tgt_col, default_val in default_map.items():
            df[tgt_col] = df[tgt_col].fillna(default_val)

        # Drop columns not in target
        target_cols = list(column_map.keys())
        df = df[target_cols]

        # Insert into target table
        try:
            df.to_sql(target_table, target_engine, if_exists='append', index=False, method='multi')
            dst_count_after = pd.read_sql(count_dst_query, target_engine).iloc[0,0]
        except Exception as e:
            msg = f'Error inserting into target table: {str(e)}'
            print(msg)
            return render_template('migration_result.html',
                                   project_id=project_id,
                                   table=table,
                                   success=False,
                                   message=msg)

        inserted = dst_count_after - dst_count_before
        msg = (f'Migration complete for table "{table}". '
               f'Source rows: {src_count}, '
               f'Destination before: {dst_count_before}, '
               f'Inserted: {inserted}, '
               f'Destination after: {dst_count_after}.')
        print(msg)
        return render_template('migration_result.html',
                              project_id=project_id,
                              table=table,
                              success=True,
                              message=msg,
                              src_count=src_count,
                              dst_count_before=dst_count_before,
                              inserted=inserted,
                              dst_count_after=dst_count_after)
    finally:
        session_db.close()