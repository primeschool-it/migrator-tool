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


# --- Map Data: always recompute and save ---
@table_bp.route('/<int:project_id>/map_keys/<table>/recompute', methods=['POST'])
def map_keys_recompute(project_id, table):
    """Recompute and save mapping using auto_map_table."""
    from src.services.migration_service import auto_map_table
    Session = get_session_local()
    session_db = Session()
    try:
        matching_columns_raw = request.form.get('matching_columns', '').strip()
        matching_columns = [col.strip() for col in matching_columns_raw.split(',') if col.strip()]
        if not matching_columns:
            flash('No matching columns selected.', 'error')
            return redirect(url_for('table.map_tables', project_id=project_id, table=table))
        mapping_json, match_count = auto_map_table(session_db, project_id, table, matching_columns)
        flash(f"Mapped {match_count} rows based on columns: {', '.join(matching_columns)}. You can now view or edit the mapping.", 'success')
        return redirect(url_for('table.map_tables', project_id=project_id, table=table))
    except Exception as e:
        session_db.rollback()
        flash(f'Error mapping data: {str(e)}', 'error')
        return redirect(url_for('table.map_tables', project_id=project_id, table=table))
    finally:
        session_db.close()

# --- Save Mapping: only save form data ---
@table_bp.route('/<int:project_id>/map_keys/<table>', methods=['POST'])
def map_keys_save(project_id, table):
    """Save mapping as provided in the form (columns and ID mapping), no auto-mapping."""
    Session = get_session_local()
    session_db = Session()
    try:
        matching_columns_raw = request.form.get('matching_columns', '').strip()
        matching_columns = [col.strip() for col in matching_columns_raw.split(',') if col.strip()]
        if not matching_columns:
            flash('No matching columns selected.', 'error')
            return redirect(url_for('table.map_tables', project_id=project_id, table=table))
        mapping_json_override = request.form.get('mapping_json')
        import json as _json
        matches_override = {}
        if mapping_json_override is not None:
            try:
                matches_override = _json.loads(mapping_json_override)
            except Exception as e:
                flash(f'Warning: Could not parse ID mapping JSON. {str(e)}', 'warning')
                matches_override = {}
        from src.models import TableDataMapping
        mapping_obj = session_db.query(TableDataMapping).filter_by(project_id=project_id, table_name=table).first()
        if mapping_obj and mapping_obj.mapping_json:
            mapping_obj.mapping_json['matches'] = matches_override
            mapping_obj.mapping_json['match_count'] = len(matches_override)
            mapping_obj.mapping_json['matching_columns'] = matching_columns
        else:
            mapping_obj = TableDataMapping(
                project_id=project_id,
                table_name=table,
                mapping_json={
                    'table': table,
                    'matching_columns': matching_columns,
                    'matches': matches_override,
                    'match_count': len(matches_override),
                    'target_count': 0,
                    'source_count': 0
                }
            )
            session_db.add(mapping_obj)
        session_db.commit()
        flash(f"Saved mapping for {len(matches_override)} rows.", 'success')
        return redirect(url_for('table.map_tables', project_id=project_id, table=table))
    except Exception as e:
        session_db.rollback()
        flash(f'Error saving mapping: {str(e)}', 'error')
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

        # Build per-project DB URLs and load tables directly from the
        # project's own source/target databases instead of the global
        # SourceTable/TargetTable registry.
        def build_url(user, password, host, port, db):
            return f"postgresql://{user}:{password}@{host}:{port or 5432}/{db}"

        source_url = None
        target_url = None
        source_tables = []
        all_target_tables = []

        # Source DB tables
        if project.source_db and project.source_user and project.source_password and project.source_host:
            try:
                source_url = build_url(
                    project.source_user,
                    project.source_password,
                    project.source_host,
                    project.source_port,
                    project.source_db,
                )
                src_service = DatabaseService(source_url)
                source_tables = src_service.get_tables() or []
                src_service.dispose()
            except Exception as e:
                flash(f'Warning: could not load source tables: {e}', 'warning')

        # Target DB tables
        if project.target_db and project.target_user and project.target_password and project.target_host:
            try:
                target_url = build_url(
                    project.target_user,
                    project.target_password,
                    project.target_host,
                    project.target_port,
                    project.target_db,
                )
                tgt_service = DatabaseService(target_url)
                all_target_tables = tgt_service.get_tables() or []
                tgt_service.dispose()
            except Exception as e:
                flash(f'Warning: could not load target tables: {e}', 'warning')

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
                                        'required': not col.get('nullable', True),
                                    }
                                    for col in target_service.get_columns(target)
                                ]
                                target_columns = [c['name'] for c in target_columns_info]
                                target_service.dispose()

                            if source_url:
                                source_service = DatabaseService(source_url)
                                source_columns = [
                                    col['name'] for col in source_service.get_columns(source)
                                ]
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
    from flask import jsonify
    debug_log = []
    try:
        debug_log.append(f"Starting migration for table '{table}'...")
        # Get DB config
        config = session_db.query(DatabaseConfig).first()
        if not config:
            msg = 'Database config not found.'
            debug_log.append(msg)
            print(msg)
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify(success=False, message=msg, debug=debug_log), 200
            # Always redirect back to table mapping page
            flash(msg, 'error')
            return redirect(url_for('table.map_tables', project_id=project_id, table=table))
        source_url = (
            f"postgresql://{config.source_user}:{config.source_password}"
            f"@{config.source_host}:{config.source_port}/{config.source_db}"
        )
        target_url = (
            f"postgresql://{config.target_user}:{config.target_password}"
            f"@{config.target_host}:{config.target_port}/{config.target_db}"
        )
        debug_log.append(f"Connecting to source: {config.source_db}@{config.source_host}, target: {config.target_db}@{config.target_host}")
        source_engine = create_engine(source_url)
        target_engine = create_engine(target_url)

        # Get mapping info.
        # Mapping is required only if the destination already has data; if the
        # target table is empty we can safely insert without a precomputed
        # key-mapping (the pandas path will still avoid duplicate IDs).
        mapping_obj = session_db.query(TableDataMapping).filter_by(
            project_id=project_id,
            table_name=table
        ).first()
        mapping_json = mapping_obj.mapping_json if (mapping_obj and mapping_obj.mapping_json) else {}
        matching_columns = mapping_json.get('matching_columns', [])
        if not mapping_json:
            debug_log.append(
                "No key-mapping data found for this table; migration will only "
                "proceed if the target table is currently empty."
            )

        # Get source/target table names
        table_map = session_db.query(MigrationTableMap).filter_by(project_id=project_id, target_table=table).first()
        if not table_map or not table_map.source_table:
            msg = 'Table mapping not found or source table not set.'
            debug_log.append(msg)
            print(msg)
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify(success=False, message=msg, debug=debug_log), 200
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
        debug_log.append(f"Column mapping: {column_map}")

        # Read source data
        src_cols = [src for src in column_map.values() if src]
        if not src_cols:
            msg = 'No source columns mapped for this table.'
            debug_log.append(msg)
            print(msg)
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify(success=False, message=msg, debug=debug_log), 200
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
            debug_log.append(f"Reading source data: {src_query}")
            df = pd.read_sql(src_query, source_engine)
            src_count = pd.read_sql(count_src_query, source_engine).iloc[0,0]
            dst_count_before = pd.read_sql(count_dst_query, target_engine).iloc[0,0]
            debug_log.append(f"Source rows: {src_count}, Destination rows before: {dst_count_before}")

            # If destination already has data but we never computed a
            # TableDataMapping for this table, stop and ask the user to run
            # "Map Data" first so existing rows can be matched safely.
            if dst_count_before > 0 and (not mapping_obj or not mapping_obj.mapping_json):
                msg = (
                    'Destination table is not empty and no mapping data exists for '
                    'this table. Please run "Map Data" for this table before '
                    'migrating so existing rows can be matched safely.'
                )
                debug_log.append(msg)
                print(msg)
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return jsonify(success=False, message=msg, debug=debug_log), 200
                flash(msg, 'error')
                return redirect(url_for('table.map_tables', project_id=project_id, table=table))

            # Exclude rows with IDs that already exist in the destination
            if 'id' in df.columns:
                debug_log.append("Fetching existing IDs from destination table to avoid duplicates...")
                existing_ids = pd.read_sql(f'SELECT id FROM "{target_table}"', target_engine)['id'].tolist()
                before_count = len(df)
                df = df[~df['id'].isin(existing_ids)]
                after_count = len(df)
                debug_log.append(f"Filtered out {before_count - after_count} rows with duplicate IDs. Rows to insert: {after_count}")
            else:
                debug_log.append("No 'id' column found in source data; skipping duplicate check.")
        except Exception as e:
            msg = f'Error reading source or destination table: {str(e)}'
            debug_log.append(msg)
            print(msg)
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify(success=False, message=msg, debug=debug_log), 200
            return render_template('migration_result.html',
                                   project_id=project_id,
                                   table=table,
                                   success=False,
                                   message=msg)

        # Rename columns to match target
        rename_map = {v: k for k, v in column_map.items()}
        debug_log.append(f"Renaming columns: {rename_map}")
        df = df.rename(columns=rename_map)

        # Add default values for missing columns
        for tgt_col, default_val in default_map.items():
            if tgt_col not in df.columns:
                debug_log.append(f"Adding default column {tgt_col}={default_val}")
                df[tgt_col] = default_val

        # Fill NA with default values if specified
        for tgt_col, default_val in default_map.items():
            debug_log.append(f"Filling NA for {tgt_col} with {default_val}")
            df[tgt_col] = df[tgt_col].fillna(default_val)

        # Drop columns not in target
        target_cols = list(column_map.keys())
        debug_log.append(f"Final columns for insert: {target_cols}")
        df = df[target_cols]

        # Insert into target table with triggers temporarily disabled (legacy "nuke" mode)
        # Always require pg_superuser/pg_superpass to alter triggers safely
        def _toggle_triggers(enable: bool):
            import psycopg2
            from psycopg2 import extras
            action = 'ENABLE' if enable else 'DISABLE'
            try:
                pg_superuser = (getattr(config, 'pg_superuser', '') or '').strip()
                pg_superpass = (getattr(config, 'pg_superpass', '') or '').strip()
                if not pg_superuser or not pg_superpass:
                    err_msg = (
                        "pg_superuser/pg_superpass are not configured; "
                        "cannot ALTER TRIGGER. Please set them on the setup page."
                    )
                    debug_log.append(f"WARNING: {err_msg}")
                    return False, err_msg
                user = pg_superuser
                password = pg_superpass
                conn = psycopg2.connect(
                    host=config.target_host,
                    dbname=config.target_db,
                    user=user,
                    password=password
                )
                cr = conn.cursor(cursor_factory=extras.DictCursor)
                cr.execute(f'ALTER TABLE "{target_table}" {action} TRIGGER ALL;')
                conn.commit()
                conn.close()
                debug_log.append(f"{action.capitalize()}D triggers on {target_table} as user '{user}'.")
                return True, None
            except Exception as e:
                err_msg = (
                    f"Failed to {action.lower()} triggers on {target_table} as user '{user}': {e}"
                )
                debug_log.append(f"WARNING: {err_msg}")
                return False, err_msg

        # Always try to disable triggers before insert; if it fails, abort migration
        triggers_disabled, disable_err = _toggle_triggers(False)
        if not triggers_disabled:
            base_msg = f'Could not disable triggers on "{target_table}". Migration aborted.'
            if disable_err:
                msg = base_msg + f" Reason: {disable_err}"
            else:
                msg = base_msg + " Reason: unknown error while altering triggers."
            debug_log.append(msg)
            print(msg)
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify(success=False, message=msg, debug=debug_log), 200
            flash(msg, 'error')
            return redirect(url_for('table.map_tables', project_id=project_id, table=table))

        try:
            debug_log.append(f"Inserting into target table: {target_table}")
            df.to_sql(target_table, target_engine, if_exists='append', index=False, method='multi')
            dst_count_after = pd.read_sql(count_dst_query, target_engine).iloc[0,0]
            debug_log.append(f"Destination rows after: {dst_count_after}")
        except Exception as e:
            msg = f'Error inserting into target table: {str(e)}'
            debug_log.append(msg)
            print(msg)
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify(success=False, message=msg, debug=debug_log), 200
            return render_template('migration_result.html',
                                   project_id=project_id,
                                   table=table,
                                   success=False,
                                   message=msg)
        finally:
            triggers_enabled, enable_err = _toggle_triggers(True)
            if not triggers_enabled:
                warn_msg = (
                    "WARNING: Triggers could not be re-enabled automatically. Please check the table manually."
                )
                if enable_err:
                    warn_msg += f" Reason: {enable_err}"
                debug_log.append(warn_msg)

        inserted = dst_count_after - dst_count_before

        # Persist basic row-count stats in TableDataMapping so the project
        # view can show source / target-before / target-after per table.
        try:
            # Refresh or create TableDataMapping if needed
            if not mapping_obj:
                mapping_obj = TableDataMapping(
                    project_id=project_id,
                    table_name=table,
                    mapping_json={}
                )
                session_db.add(mapping_obj)
                mapping_json = mapping_obj.mapping_json
            if mapping_json is None:
                mapping_json = {}

            # Only set source/target_before if they were never recorded; they
            # represent the baseline snapshot before any migrations.
            mapping_json.setdefault('source_count', int(src_count))
            # Backwards-compatible: keep using existing 'target_count' field
            # as the "target before" snapshot, and also expose a clearer name.
            if 'target_count' not in mapping_json:
                mapping_json['target_count'] = int(dst_count_before)
            if 'target_before_count' not in mapping_json:
                mapping_json['target_before_count'] = int(dst_count_before)

            # Always update the latest "after" count.
            mapping_json['target_after_count'] = int(dst_count_after)
            mapping_obj.mapping_json = mapping_json
            session_db.commit()
        except Exception as stats_err:
            debug_log.append(f"WARNING: Failed to persist row-count stats: {stats_err}")
        # More compact, eye-friendly summary while keeping key numbers
        msg = (
            f'Migration finished for "{table}": '
            f'inserted {inserted} row{"s" if inserted != 1 else ""}. '
            f'(source: {src_count}, target before: {dst_count_before}, '
            f'target after: {dst_count_after})'
        )
        debug_log.append(msg)
        print(msg)
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            # Ensure all debug_log entries are str and all numbers are native Python types
            import numpy as np
            def safe_str(x):
                if isinstance(x, (np.integer,)):
                    return str(int(x))
                return str(x)
            debug_log_safe = [safe_str(line) for line in debug_log]
            return jsonify(
                success=True,
                message=msg,
                src_count=int(src_count) if hasattr(src_count, '__int__') else src_count,
                dst_count_before=int(dst_count_before) if hasattr(dst_count_before, '__int__') else dst_count_before,
                inserted=int(inserted) if hasattr(inserted, '__int__') else inserted,
                dst_count_after=int(dst_count_after) if hasattr(dst_count_after, '__int__') else dst_count_after,
                debug=debug_log_safe
            ), 200
        # Always redirect back to table mapping page after migration
        flash(msg, 'success')
        return redirect(url_for('table.map_tables', project_id=project_id, table=table))
    finally:
        session_db.close()