
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, send_file
import os
import io
import datetime
from sqlalchemy import text

from src.models import (
    MigrationProject,
    MigrationTableMap,
    MigrationColumnMap,
    DatabaseConfig,
    TargetTable,
    TableDataMapping,
    get_session_local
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
        
        # Compute column progress and row counts per table
        column_counts = {}
        row_counts = {}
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
        source_service = None
        source_tables = set()
        try:
            if target_url and config:
                target_service = DatabaseService(target_url)
                source_url = (
                    f"postgresql://{config.source_user}:{config.source_password}"
                    f"@{config.source_host}:{config.source_port}/{config.source_db}"
                )
                source_service = DatabaseService(source_url)
                # Get all source tables once for existence check
                try:
                    source_tables = set(source_service.get_tables())
                except Exception:
                    source_tables = set()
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
                        # Get stored source/target counts from TableDataMapping when available
                        tdm = session_db.query(TableDataMapping).filter_by(
                            project_id=project_id,
                            table_name=tt.name
                        ).first()
                        # Fallback to baseline project_id=1 snapshot created at scan time
                        if not tdm:
                            tdm = session_db.query(TableDataMapping).filter_by(
                                project_id=1,
                                table_name=tt.name
                            ).first()
                        if tdm and tdm.mapping_json:
                            rc = {
                                'source': tdm.mapping_json.get('source_count'),
                                'target_before': tdm.mapping_json.get('target_before_count')
                                                   if tdm.mapping_json.get('target_before_count') is not None
                                                   else tdm.mapping_json.get('target_count'),
                                'target_after': tdm.mapping_json.get('target_after_count')
                            }
                            # Derive migration progress based on total target rows
                            # relative to source rows, regardless of whether a
                            # migration has already run:
                            #   progress = min(target_current, source) / source
                            src = rc.get('source')
                            before = rc.get('target_before')
                            after = rc.get('target_after')
                            migrated = None
                            percent = None
                            try:
                                if src is not None and src > 0:
                                    # Prefer "after" snapshot when available; otherwise
                                    # fall back to the "before"/baseline target count.
                                    current = after if after is not None else before
                                    if current is not None:
                                        migrated = int(current)
                                        if migrated < 0:
                                            migrated = 0
                                        if migrated > int(src):
                                            migrated = int(src)
                                        percent = round(migrated / float(src) * 100, 1)
                            except Exception:
                                migrated = None
                                percent = None
                            rc['migrated'] = migrated
                            rc['percent'] = percent
                            row_counts[tt.name] = rc
        finally:
            if target_service:
                target_service.dispose()
            if source_service:
                source_service.dispose()
        
        # Dashboard analytics (column-mapping focused)
        skipped = 0
        complete = 0
        partial = 0
        unmapped = 0
        missing_source = 0
        total_progress = 0
        for tt in target_tables:
            mapping = mappings.get(tt.name)
            counts = column_counts.get(tt.name, {})
            status = "unmapped"
            if mapping:
                if mapping.skip:
                    status = "skipped"
                elif mapping.source_table and mapping.source_table.strip():
                    if counts.get("total"):
                        status = "complete" if counts.get("mapped", 0) == counts.get("total", 0) else "partial"
            tt.status = status
            tt.mapping = mapping
            tt.counts = counts
            tt.row_counts = row_counts.get(tt.name, {})
            # Dashboard analytics (unchanged)
            if mapping and mapping.skip:
                skipped += 1
                continue  # Exclude skipped from all progress
            if mapping and mapping.source_table and mapping.source_table.strip():
                total_progress += 1
                if mapping.source_table not in source_tables:
                    missing_source += 1
                elif counts and counts.get('total', 0) > 0:
                    if counts.get('mapped', 0) == counts.get('total', 0):
                        complete += 1
                    else:
                        partial += 1
                else:
                    complete += 1
            elif mapping:
                total_progress += 1
                unmapped += 1
            else:
                total_progress += 1
                unmapped += 1
        dashboard = {
            'skipped': skipped,
            'complete': complete,
            'partial': partial,
            'unmapped': unmapped,
            'missing_source': missing_source,
            'total': total_progress
        }

        # Project-level migration analytics based on row_counts
        total_source_rows = 0
        total_migrated_rows = 0
        for tt in target_tables:
            rc = row_counts.get(tt.name)
            if not rc:
                continue
            src = rc.get('source')
            mig = rc.get('migrated')
            if src is None or mig is None:
                continue
            try:
                src_i = max(0, int(src))
                mig_i = max(0, int(mig))
            except Exception:
                continue
            if src_i == 0:
                continue
            total_source_rows += src_i
            # Cap migrated rows at source rows
            total_migrated_rows += min(mig_i, src_i)
        migration_percent = 0.0
        if total_source_rows > 0:
            migration_percent = round(total_migrated_rows / float(total_source_rows) * 100, 1)
        migration_summary = {
            'source_rows': total_source_rows,
            'migrated_rows': total_migrated_rows,
            'percent': migration_percent
        }
        return render_template(
            'project_detail.html',
            project=project,
            target_tables=target_tables,
            mappings=mappings,
            column_counts=column_counts,
            row_counts=row_counts,
            db_config=config,
            source_url_masked=source_url_masked,
            target_url_masked=target_url_masked,
            dashboard=dashboard,
            migration_summary=migration_summary
        )
    except Exception as e:
        import traceback
        print(f"ERROR in project_detail: {str(e)}", flush=True)
        traceback.print_exc()
        flash(f'Error loading project: {str(e)}', 'error')
        return redirect(url_for('index.index'))
    finally:
        session_db.close()


# API endpoint to trigger database preparation for a project (project_id is not used by logic, but included for RESTful consistency)

@project_bp.route('/<int:project_id>/prepare_database', methods=['POST'])
def prepare_database_project_api(project_id):
    from src.services.prepare_database_service import run_prepare_database
    success, logs = run_prepare_database()

    # Reload all project detail context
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
            source_url_masked = (
                f"postgresql://{config.source_user}:***@{config.source_host}:{config.source_port}/{config.source_db}"
            )
            target_url_masked = (
                f"postgresql://{config.target_user}:***@{config.target_host}:{config.target_port}/{config.target_db}"
            )
        target_service = None
        source_service = None
        source_tables = set()
        try:
            if target_url and config:
                target_service = DatabaseService(target_url)
                source_url = (
                    f"postgresql://{config.source_user}:{config.source_password}"
                    f"@{config.source_host}:{config.source_port}/{config.source_db}"
                )
                source_service = DatabaseService(source_url)
                try:
                    source_tables = set(source_service.get_tables())
                except Exception:
                    source_tables = set()
                for tt in target_tables:
                    mapping = mappings.get(tt.name)
                    if mapping and not mapping.skip:
                        try:
                            cols = target_service.get_columns(tt.name)
                            total = len(cols) if cols else 0
                        except Exception:
                            total = 0
                        all_col_maps = session_db.query(MigrationColumnMap).filter_by(
                            table_map_id=mapping.id
                        ).all()
                        skipped_count = sum(1 for cm in all_col_maps if cm.skip)
                        adjusted_total = total - skipped_count
                        mapped = sum(1 for cm in all_col_maps 
                                   if not cm.skip and cm.source_column and cm.source_column.strip())
                        column_counts[tt.name] = {
                            'total': adjusted_total,
                            'mapped': mapped
                        }
        finally:
            if target_service:
                target_service.dispose()
            if source_service:
                source_service.dispose()
        skipped = 0
        complete = 0
        partial = 0
        unmapped = 0
        missing_source = 0
        total_progress = 0
        for tt in target_tables:
            mapping = mappings.get(tt.name)
            counts = column_counts.get(tt.name, {})
            status = "unmapped"
            if mapping:
                if mapping.skip:
                    status = "skipped"
                elif mapping.source_table and mapping.source_table.strip():
                    if counts.get("total"):
                        status = "complete" if counts.get("mapped", 0) == counts.get("total", 0) else "partial"
            tt.status = status
            tt.mapping = mapping
            tt.counts = counts
            if mapping and mapping.skip:
                skipped += 1
                continue
            if mapping and mapping.source_table and mapping.source_table.strip():
                total_progress += 1
                if mapping.source_table not in source_tables:
                    missing_source += 1
                elif counts and counts.get('total', 0) > 0:
                    if counts.get('mapped', 0) == counts.get('total', 0):
                        complete += 1
                    else:
                        partial += 1
                else:
                    complete += 1
            elif mapping:
                total_progress += 1
                unmapped += 1
            else:
                total_progress += 1
                unmapped += 1
        dashboard = {
            'skipped': skipped,
            'complete': complete,
            'partial': partial,
            'unmapped': unmapped,
            'missing_source': missing_source,
            'total': total_progress
        }
        return render_template(
            'project_detail.html',
            project=project,
            target_tables=target_tables,
            mappings=mappings,
            column_counts=column_counts,
            db_config=config,
            source_url_masked=source_url_masked,
            target_url_masked=target_url_masked,
            dashboard=dashboard,
            logs=logs
        )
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
def _parse_default_value(val):
    try:
        if isinstance(val, str):
            if val.lower() == 'true':
                return True
            if val.lower() == 'false':
                return False
            if val.isdigit():
                return int(val)
            try:
                return float(val)
            except Exception:
                return val
        return val
    except Exception:
        return val



# --- Export defaults as Python dict (view in browser) ---
@project_bp.route('/<int:project_id>/export-defaults')
def export_project_defaults(project_id):
    Session = get_session_local()
    session_db = Session()
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash('Project not found.', 'error')
            return redirect(url_for('index.index'))
        table_maps = session_db.query(MigrationTableMap).filter_by(project_id=project_id).all()
        # Build dict in defaults.py format
        defaults = {}
        skip_models = []
        for tm in table_maps:
            entry = {}
            # Table rename: only if target_table != source_table
            if tm.target_table and tm.source_table and tm.target_table != tm.source_table:
                entry['rename_table'] = tm.target_table
            col_renames = {}
            values = {}
            if tm.skip:
                skip_models.append(tm.target_table)
            for cm in tm.column_maps:
                if cm.skip:
                    continue
                if cm.default_value is not None and cm.default_value != '':
                    values[cm.target_column] = _parse_default_value(cm.default_value)
                elif cm.target_column != cm.source_column and cm.source_column:
                    col_renames[cm.target_column] = cm.source_column
            if values:
                entry['values'] = values
            if col_renames:
                entry['rename_columns'] = col_renames
            if entry:
                defaults[tm.target_table] = entry
                if tm.target_table != tm.source_table:
                    entry['rename_table'] = tm.source_table
        # Render as Python dict
        output = io.StringIO()
        output.write(f"# Exported on {datetime.datetime.now().isoformat()}\n")
        output.write("skip_models = ")
        import pprint
        pprint.pprint(skip_models, stream=output, width=120)
        output.write("\ndefault_values = ")
        pprint.pprint(defaults, stream=output, width=120)
        content = output.getvalue()
        output.close()
        return render_template('show_defaults.html', defaults_content=content, project_id=project_id)
    finally:
        session_db.close()

# --- Download defaults as file ---
@project_bp.route('/<int:project_id>/download-defaults')
def download_project_defaults(project_id):
    Session = get_session_local()
    session_db = Session()
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash('Project not found.', 'error')
            return redirect(url_for('index.index'))
        table_maps = session_db.query(MigrationTableMap).filter_by(project_id=project_id).all()
        defaults = {}
        for tm in table_maps:
            entry = {}
            if tm.target_table and tm.source_table and tm.target_table != tm.source_table:
                entry['rename_table'] = tm.source_table
            col_renames = {}
            values = {}
            for cm in tm.column_maps:
                if cm.skip:
                    continue
                if cm.default_value is not None and cm.default_value != '':
                    values[cm.target_column] = _parse_default_value(cm.default_value)
                elif cm.target_column != cm.source_column and cm.source_column:
                    col_renames[cm.target_column] = cm.source_column
            if values:
                entry['values'] = values
            if col_renames:
                entry['rename_columns'] = col_renames
            if entry:
                defaults[tm.target_table] = entry
        output = io.StringIO()
        output.write(f"# Exported on {datetime.datetime.now().isoformat()}\n")
        output.write("default_values = ")
        import pprint
        pprint.pprint(defaults, stream=output, width=120)
        content = output.getvalue()
        output.close()
        # Save to file in defaults_library
        src = project.source_version or 'src'
        tgt = project.target_version or 'tgt'
        filename = f"defaults_{src}_{tgt}.py"
        lib_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'defaults_library')
        os.makedirs(lib_dir, exist_ok=True)
        file_path = os.path.join(lib_dir, filename)
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(content)
        return send_file(file_path, as_attachment=True)
    finally:
        session_db.close()

@project_bp.route('/<int:project_id>/defaults-library')
def defaults_library(project_id):
    lib_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'defaults_library')
    os.makedirs(lib_dir, exist_ok=True)
    files = [f for f in os.listdir(lib_dir) if f.endswith('.py')]
    return render_template('defaults_library.html', defaults_files=files, project_id=project_id)

@project_bp.route('/defaults-library/download/<filename>')
def download_defaults_file(filename):
    lib_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'defaults_library')
    file_path = os.path.join(lib_dir, filename)
    return send_file(file_path, as_attachment=True)

@project_bp.route('/<int:project_id>/apply-defaults', methods=['POST'])
def apply_defaults_file(project_id):
    filename = request.form.get('filename')
    lib_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'defaults_library')
    file_path = os.path.join(lib_dir, filename)
    Session = get_session_local()
    session_db = Session()
    try:
        # Load skip_models and default_values from file (safe eval)
        skip_models = []
        default_values = {}
        with open(file_path, 'r', encoding='utf-8') as f:
            code = f.read()
        # Use a safe namespace for exec
        ns = {}
        exec(code, {}, ns)
        skip_models = ns.get('skip_models', [])
        default_values = ns.get('default_values', {})

        # Apply skip_models
        table_maps = session_db.query(MigrationTableMap).filter_by(project_id=project_id).all()
        for tm in table_maps:
            if tm.target_table in skip_models or tm.source_table in skip_models:
                tm.skip = True
            else:
                tm.skip = False

        # Apply default_values (renames, values)
        for tgt_table, entry in default_values.items():
            # Find or create table map for this target table
            tm = session_db.query(MigrationTableMap).filter_by(project_id=project_id, target_table=tgt_table).first()
            if not tm:
                # Try to find by source_table if rename_table present
                src_table = entry.get('rename_table')
                if src_table:
                    tm = session_db.query(MigrationTableMap).filter_by(project_id=project_id, source_table=src_table).first()

                    # ...existing imports...

                    project_bp = Blueprint('project', __name__)

                    # ...existing routes...


                    cm = MigrationColumnMap(table_map_id=tm.id, target_column=tgt_col, source_column=src_col, skip=False)
                    session_db.add(cm)
                else:
                    cm.source_column = src_col
                    cm.skip = False
            # Apply default values
            for tgt_col, val in values.items():
                cm = col_maps.get(tgt_col)
                if not cm:
                    cm = MigrationColumnMap(table_map_id=tm.id, target_column=tgt_col, source_column=tgt_col, skip=False)
                    session_db.add(cm)
                cm.default_value = str(val)
                cm.skip = False

        session_db.commit()
        flash(f'Applied defaults from {filename}.', 'success')
    except Exception as e:
        session_db.rollback()
        flash(f'Error applying defaults: {str(e)}', 'danger')
    finally:
        session_db.close()
    return redirect(url_for('project.project_detail', project_id=project_id))

@project_bp.route('/<int:project_id>/defaults-library-list')
def defaults_library_list(project_id):
    lib_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'defaults_library')
    os.makedirs(lib_dir, exist_ok=True)
    files = [f for f in os.listdir(lib_dir) if f.endswith('.py')]
    return jsonify({'files': files})

@project_bp.route('/<int:project_id>/save-defaults', methods=['POST'])
def save_project_defaults(project_id):
    Session = get_session_local()
    session_db = Session()
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash('Project not found.', 'error')
            return redirect(url_for('index.index'))
        table_maps = session_db.query(MigrationTableMap).filter_by(project_id=project_id).all()
        defaults = {}
        skip_models = []
        for tm in table_maps:
            entry = {}
            if tm.target_table and tm.source_table and tm.target_table != tm.source_table:
                entry['rename_table'] = tm.target_table
            col_renames = {}
            values = {}
            if tm.skip:
                skip_models.append(tm.target_table)
            for cm in tm.column_maps:
                if cm.skip:
                    continue
                if cm.default_value is not None and cm.default_value != '':
                    values[cm.target_column] = _parse_default_value(cm.default_value)
                elif cm.target_column != cm.source_column and cm.source_column:
                    col_renames[cm.target_column] = cm.source_column
            if values:
                entry['values'] = values
            if col_renames:
                entry['rename_columns'] = col_renames
            if entry:
                defaults[tm.target_table] = entry
                if tm.target_table != tm.source_table:
                    entry['rename_table'] = tm.source_table
        output = io.StringIO()
        output.write(f"# Exported on {datetime.datetime.now().isoformat()}\n")
        output.write("skip_models = ")
        import pprint
        pprint.pprint(skip_models, stream=output, width=120)
        output.write("\ndefault_values = ")
        pprint.pprint(defaults, stream=output, width=120)
        content = output.getvalue()
        output.close()
        # Save to file in defaults_library
        src = project.source_version or 'src'
        tgt = project.target_version or 'tgt'
        filename = f"defaults_{src}_{tgt}.py"
        lib_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'defaults_library')
        os.makedirs(lib_dir, exist_ok=True)
        file_path = os.path.join(lib_dir, filename)
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(content)
        flash(f'Saved as {filename} in defaults_library.', 'success')
        return redirect(url_for('project.project_detail', project_id=project_id))
    finally:
        session_db.close()


@project_bp.route('/<int:project_id>/toggle-skip-table', methods=['POST'])
def toggle_skip_table(project_id):
    data = request.get_json()
    table = data.get('table')
    skip = data.get('skip', False)
    Session = get_session_local()
    session_db = Session()
    try:
        tm = session_db.query(MigrationTableMap).filter_by(project_id=project_id, target_table=table).first()
        if tm:
            tm.skip = bool(skip)
            session_db.commit()
            return jsonify({'success': True})
        return jsonify({'success': False, 'error': 'Table not found'}), 404
    except Exception as e:
        session_db.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        session_db.close()
# Save defaults to file in defaults_library (no download)

@project_bp.route('/<int:project_id>/reset', methods=['POST'])
def reset_project(project_id):
    """Reset a project: delete all scanned tables, columns, and mappings for this project."""
    Session = get_session_local()
    session_db = Session()
    try:
        # Delete all column maps for this project's table maps
        table_maps = session_db.query(MigrationTableMap).filter_by(project_id=project_id).all()
        table_map_ids = [tm.id for tm in table_maps]
        if table_map_ids:
            session_db.query(MigrationColumnMap).filter(MigrationColumnMap.table_map_id.in_(table_map_ids)).delete(synchronize_session=False)
        # Delete all table maps for this project
        session_db.query(MigrationTableMap).filter_by(project_id=project_id).delete(synchronize_session=False)
        # Delete all scanned tables (global for now, as SourceTable/TargetTable are not project-specific)
        session_db.query(TargetTable).delete(synchronize_session=False)
        session_db.query(SourceTable).delete(synchronize_session=False)
        session_db.commit()
        flash('Project scan data has been fully reset. All mappings, columns, and scanned tables deleted.', 'success')
    except Exception as e:
        session_db.rollback()
        flash(f'Error resetting project: {str(e)}', 'error')
    finally:
        session_db.close()
    return redirect(url_for('project.project_detail', project_id=project_id))

@project_bp.route('/<int:project_id>/save-skip-states', methods=['POST'])
def save_skip_states(project_id):
    Session = get_session_local()
    session_db = Session()
    try:
        table_maps = session_db.query(MigrationTableMap).filter_by(project_id=project_id).all()
        for tm in table_maps:
            skip_field = f"skip_{tm.target_table}"
            tm.skip = skip_field in request.form
        session_db.commit()
        flash('Skip states saved successfully.', 'success')
    except Exception as e:
        session_db.rollback()
        flash(f'Error saving skip states: {str(e)}', 'danger')
    finally:
        session_db.close()
    return redirect(url_for('project.project_detail', project_id=project_id))