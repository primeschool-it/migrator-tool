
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


ALLOWED_ODOO_VERSIONS = [
    '8.0', '9.0', '10.0', '11.0', '12.0',
    '13.0', '14.0', '15.0', '16.0', '17.0',
    '18.0', '19.0', '20.0'
]


@project_bp.route('/new', methods=['GET', 'POST'])
def new_project():
    """Create new migration project."""
    if request.method == 'POST':
        Session = get_session_local()
        session_db = Session()
        
        try:
            # Derive project name automatically when left blank
            source_version = request.form.get('source_version')
            target_version = request.form.get('target_version')
            target_db_name = (request.form.get('target_db') or '').strip()
            raw_name = (request.form.get('name') or '').strip()
            if not raw_name:
                if source_version and target_version and target_db_name:
                    project_name = f"[{source_version} -> {target_version}] {target_db_name}"
                elif target_db_name:
                    project_name = target_db_name
                else:
                    project_name = 'Migration Project'
            else:
                project_name = raw_name

            # Check if project name already exists
            existing = session_db.query(MigrationProject).filter_by(
                name=project_name
            ).first()
            
            if existing:
                flash('A project with this name already exists.', 'error')
                form_data = request.form.to_dict(flat=True)
                form_data['name'] = project_name
                return render_template('project_form.html', form_data=form_data)

            if source_version not in ALLOWED_ODOO_VERSIONS or target_version not in ALLOWED_ODOO_VERSIONS:
                flash('Please select valid source and target Odoo versions.', 'error')
                return render_template('project_form.html', form_data=request.form)

            # Basic DB config validation – require core fields so the project is usable
            required_fields = {
                'source_db': 'Source database',
                'source_user': 'Source user',
                'source_password': 'Source password',
                'target_db': 'Target database',
                'target_user': 'Target user',
                'target_password': 'Target password',
                'template_db': 'Template database',
                'template_user': 'Template user',
                'template_password': 'Template password',
                'pg_superuser': 'Postgres superuser',
                'pg_superpass': 'Postgres superuser password',
            }
            missing = [label for field, label in required_fields.items() if not request.form.get(field)]
            if missing:
                flash('Please fill all required database fields: ' + ', '.join(missing) + '.', 'error')
                form_data = request.form.to_dict(flat=True)
                form_data['name'] = project_name
                return render_template('project_form.html', form_data=form_data)

            # Per-project DB configuration fields (default host=localhost, port=5432 when omitted)
            project = MigrationProject(
                name=project_name,
                description=request.form.get('description'),
                source_version=source_version,
                target_version=target_version,
                source_host=request.form.get('source_host') or 'localhost',
                source_port=int(request.form.get('source_port') or 5432),
                source_db=request.form.get('source_db') or None,
                source_user=request.form.get('source_user') or None,
                source_password=request.form.get('source_password') or None,
                target_host=request.form.get('target_host') or 'localhost',
                target_port=int(request.form.get('target_port') or 5432),
                target_db=request.form.get('target_db') or None,
                target_user=request.form.get('target_user') or None,
                target_password=request.form.get('target_password') or None,
                template_host=request.form.get('template_host') or 'localhost',
                template_port=int(request.form.get('template_port') or 5432),
                template_db=request.form.get('template_db') or None,
                template_user=request.form.get('template_user') or None,
                template_password=request.form.get('template_password') or None,
                pg_superuser=request.form.get('pg_superuser') or None,
                pg_superpass=request.form.get('pg_superpass') or None,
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
    # GET: pre-fill from global DatabaseConfig (setup page) if available,
    # so the user doesn't have to retype all DB details.
    Session = get_session_local()
    session_db = Session()
    form_data = {}
    try:
        config = session_db.query(DatabaseConfig).first()
        if config:
            form_data = {
                'source_host': config.source_host or 'localhost',
                'source_port': str(config.source_port or 5432),
                'source_db': config.source_db or '',
                'source_user': config.source_user or '',
                'source_password': config.source_password or '',
                'target_host': config.target_host or 'localhost',
                'target_port': str(config.target_port or 5432),
                'target_db': config.target_db or '',
                'target_user': config.target_user or '',
                'target_password': config.target_password or '',
                'template_host': getattr(config, 'template_host', '') or 'localhost',
                'template_port': str(getattr(config, 'template_port', 5432)),
                'template_db': getattr(config, 'template_db', '') or '',
                'template_user': getattr(config, 'template_user', '') or '',
                'template_password': getattr(config, 'template_password', '') or '',
                'pg_superuser': getattr(config, 'pg_superuser', '') or '',
                'pg_superpass': getattr(config, 'pg_superpass', '') or '',
            }
    finally:
        session_db.close()

    return render_template('project_form.html', form_data=form_data)


@project_bp.route('/<int:project_id>/edit', methods=['GET', 'POST'])
def edit_project(project_id):
    """Edit an existing migration project (including versions)."""
    Session = get_session_local()
    session_db = Session()

    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash('Project not found.', 'error')
            return redirect(url_for('index.index'))

        if request.method == 'POST':
            # Ensure project name stays unique across projects
            existing = (
                session_db.query(MigrationProject)
                .filter(MigrationProject.name == request.form['name'],
                        MigrationProject.id != project_id)
                .first()
            )
            if existing:
                flash('A project with this name already exists.', 'error')
                return render_template('project_form.html', form_data=request.form, project=project)

            source_version = request.form.get('source_version')
            target_version = request.form.get('target_version')

            if source_version not in ALLOWED_ODOO_VERSIONS or target_version not in ALLOWED_ODOO_VERSIONS:
                flash('Please select valid source and target Odoo versions.', 'error')
                return render_template('project_form.html', form_data=request.form, project=project)

            # Require core non-password DB fields on edit; for passwords,
            # allow leaving them blank to keep existing stored values.
            required_fields = {
                'source_db': 'Source database',
                'source_user': 'Source user',
                'target_db': 'Target database',
                'target_user': 'Target user',
                'template_db': 'Template database',
                'template_user': 'Template user',
                'pg_superuser': 'Postgres superuser',
            }
            missing = [label for field, label in required_fields.items() if not request.form.get(field)]
            if missing:
                flash('Please fill all required database fields: ' + ', '.join(missing) + '.', 'error')
                return render_template('project_form.html', form_data=request.form, project=project)

            project.name = request.form['name']
            project.description = request.form.get('description')
            project.source_version = source_version
            project.target_version = target_version

            # Update per-project DB configuration if fields are present in the form
            project.source_host = request.form.get('source_host') or project.source_host
            source_port_val = request.form.get('source_port')
            if source_port_val:
                try:
                    project.source_port = int(source_port_val)
                except ValueError:
                    pass
            project.source_db = request.form.get('source_db') or project.source_db
            project.source_user = request.form.get('source_user') or project.source_user
            if 'source_password' in request.form and request.form.get('source_password'):
                project.source_password = request.form.get('source_password')

            project.target_host = request.form.get('target_host') or project.target_host
            target_port_val = request.form.get('target_port')
            if target_port_val:
                try:
                    project.target_port = int(target_port_val)
                except ValueError:
                    pass
            project.target_db = request.form.get('target_db') or project.target_db
            project.target_user = request.form.get('target_user') or project.target_user
            if 'target_password' in request.form and request.form.get('target_password'):
                project.target_password = request.form.get('target_password')

            project.template_host = request.form.get('template_host') or project.template_host
            template_port_val = request.form.get('template_port')
            if template_port_val:
                try:
                    project.template_port = int(template_port_val)
                except ValueError:
                    pass
            project.template_db = request.form.get('template_db') or project.template_db
            project.template_user = request.form.get('template_user') or project.template_user
            if 'template_password' in request.form and request.form.get('template_password'):
                project.template_password = request.form.get('template_password')

            project.pg_superuser = request.form.get('pg_superuser') or project.pg_superuser
            if 'pg_superpass' in request.form and request.form.get('pg_superpass'):
                project.pg_superpass = request.form.get('pg_superpass')

            session_db.commit()
            flash('Project updated successfully!', 'success')
            return redirect(url_for('project.project_detail', project_id=project.id))

        # GET: render form with existing project data
        return render_template('project_form.html', project=project)

    except Exception as e:
        session_db.rollback()
        flash(f'Error updating project: {str(e)}', 'error')
        return redirect(url_for('project.project_detail', project_id=project_id))
    finally:
        session_db.close()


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

        # All table mappings for this project (per target table)
        mappings = {
            tm.target_table: tm
            for tm in session_db.query(MigrationTableMap).filter_by(
                project_id=project_id
            ).all()
        }

        # Compute column progress and row counts per table
        column_counts = {}
        row_counts = {}

        # Build URLs and masked strings from per-project configuration
        config = None  # kept for backward-compat in templates; project now owns config
        target_url = None
        source_url = None
        source_url_masked = None
        target_url_masked = None
        if project.target_host and project.target_db and project.target_user and project.target_password:
            target_url = (
                f"postgresql://{project.target_user}:{project.target_password}"
                f"@{project.target_host}:{project.target_port or 5432}/{project.target_db}"
            )
            if project.source_host and project.source_db and project.source_user and project.source_password:
                source_url = (
                    f"postgresql://{project.source_user}:{project.source_password}"
                    f"@{project.source_host}:{project.source_port or 5432}/{project.source_db}"
                )
                source_url_masked = (
                    f"postgresql://{project.source_user}:***@{project.source_host}:{project.source_port or 5432}/{project.source_db}"
                )
            target_url_masked = (
                f"postgresql://{project.target_user}:***@{project.target_host}:{project.target_port or 5432}/{project.target_db}"
            )

        # Load table names directly from the project's own target DB
        from types import SimpleNamespace
        target_tables = []
        target_service = None
        source_service = None
        source_tables = set()
        try:
            table_names = []
            if target_url:
                target_service = DatabaseService(target_url)
                try:
                    table_names = target_service.get_tables() or []
                except Exception:
                    table_names = []

            if source_url:
                source_service = DatabaseService(source_url)
                try:
                    source_tables = set(source_service.get_tables() or [])
                except Exception:
                    source_tables = set()

            target_tables = [SimpleNamespace(name=name) for name in table_names]

            # For each target table, compute column mapping completeness and row counts
            for tt in target_tables:
                mapping = mappings.get(tt.name)
                # Only show progress for non-skipped mapped tables
                if mapping and not mapping.skip and target_service:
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
                    mapped_cols = sum(
                        1
                        for cm in all_col_maps
                        if not cm.skip and cm.source_column and cm.source_column.strip()
                    )
                    column_counts[tt.name] = {
                        'total': adjusted_total,
                        'mapped': mapped_cols,
                    }

                    # Get stored source/target counts from TableDataMapping when available
                    tdm = session_db.query(TableDataMapping).filter_by(
                        project_id=project_id,
                        table_name=tt.name,
                    ).first()
                    # Fallback to baseline project_id=1 snapshot created at scan time
                    if not tdm:
                        tdm = session_db.query(TableDataMapping).filter_by(
                            project_id=1,
                            table_name=tt.name,
                        ).first()
                    if tdm and tdm.mapping_json:
                        rc = {
                            'source': tdm.mapping_json.get('source_count'),
                            'target_before': tdm.mapping_json.get('target_before_count')
                            if tdm.mapping_json.get('target_before_count') is not None
                            else tdm.mapping_json.get('target_count'),
                            'target_after': tdm.mapping_json.get('target_after_count'),
                        }
                        src = rc.get('source')
                        before = rc.get('target_before')
                        after = rc.get('target_after')
                        migrated = None
                        percent = None
                        try:
                            if src is not None and src > 0:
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


@project_bp.route('/<int:project_id>/run_fixes', methods=['POST'])
def run_fixes(project_id):
    """Run any version-specific fixes registered in the fixes service.

    This does not use the legacy standalone scripts; instead it calls
    Python fix functions that have been registered for the project's
    (source_version, target_version) pair.
    """
    Session = get_session_local()
    session_db = Session()
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash('Project not found.', 'error')
            return redirect(url_for('index.index'))
        from src.services.fixes_service import run_fixes_for_project

        success, msg, logs = run_fixes_for_project(project, session_db)
        category = 'success' if success else 'warning'
        flash(msg, category)
        # Surface detailed logs in the existing Logs & Messages block via flashes,
        # without changing the page flow.
        if logs:
            combined = "\n".join(str(line) for line in logs)
            flash(combined, 'info')
        return redirect(url_for('project.project_detail', project_id=project_id))
    finally:
        session_db.close()


@project_bp.route('/<int:project_id>/test-connections', methods=['POST'])
def test_connections(project_id):
    """Test source/target/template DB connections for this project and report via flashes."""
    Session = get_session_local()
    session_db = Session()
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if not project:
            flash('Project not found.', 'error')
            return redirect(url_for('index.index'))

        messages = []

        # Build URLs from project config
        def build_url(user, password, host, port, db):
            return f"postgresql://{user}:{password}@{host}:{port or 5432}/{db}"

        # Source
        try:
            src_url = build_url(project.source_user, project.source_password, project.source_host, project.source_port, project.source_db)
            src_service = DatabaseService(src_url)
            ok, err = src_service.test_connection()
            src_service.dispose()
            if ok:
                messages.append('Source connection OK.')
            else:
                messages.append(f'Source connection FAILED: {err}')
        except Exception as e:
            messages.append(f'Source connection FAILED: {e}')

        # Target
        try:
            tgt_url = build_url(project.target_user, project.target_password, project.target_host, project.target_port, project.target_db)
            tgt_service = DatabaseService(tgt_url)
            ok, err = tgt_service.test_connection()
            tgt_service.dispose()
            if ok:
                messages.append('Target connection OK.')
            else:
                messages.append(f'Target connection FAILED: {err}')
        except Exception as e:
            messages.append(f'Target connection FAILED: {e}')

        # Template (optional but usually provided)
        if project.template_db and project.template_user:
            try:
                tpl_url = build_url(project.template_user, project.template_password, project.template_host, project.template_port, project.template_db)
                tpl_service = DatabaseService(tpl_url)
                ok, err = tpl_service.test_connection()
                tpl_service.dispose()
                if ok:
                    messages.append('Template connection OK.')
                else:
                    messages.append(f'Template connection FAILED: {err}')
            except Exception as e:
                messages.append(f'Template connection FAILED: {e}')

        # Decide overall status
        if all('OK.' in m for m in messages if 'connection' in m):
            flash('All database connections successful.', 'success')
        else:
            flash('Database connection test finished with errors.', 'warning')
        for m in messages:
            flash(m, 'info')

        return redirect(url_for('project.project_detail', project_id=project_id))
    finally:
        session_db.close()


# API endpoint to trigger database preparation for a project (project_id is not used by logic, but included for RESTful consistency)

@project_bp.route('/<int:project_id>/prepare_database', methods=['POST'])
def prepare_database_project_api(project_id):
    from src.services.prepare_database_service import run_prepare_database
    # Run prepare for this specific project using its per-project DB config
    success, logs = run_prepare_database(project_id=project_id)

    # Surface outcome and logs via flashes, then reuse the standard
    # project_detail route so all derived values (including
    # migration_summary) are built in one place.
    flash(
        'Database preparation completed successfully.' if success
        else 'Database preparation finished with errors. See logs below.',
        'success' if success else 'warning',
    )
    if logs:
        combined = "\n".join(str(line) for line in logs)
        flash(combined, 'info')

    return redirect(url_for('project.project_detail', project_id=project_id))


@project_bp.route('/<int:project_id>/delete', methods=['POST'])
def delete_project(project_id):
    """Delete a project."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        project = session_db.query(MigrationProject).filter_by(id=project_id).first()
        if project:
            # First, delete all mappings and per-table data that belong to
            # this project so nothing is left orphaned.
            table_maps = session_db.query(MigrationTableMap).filter_by(
                project_id=project_id
            ).all()
            table_map_ids = [tm.id for tm in table_maps]
            if table_map_ids:
                session_db.query(MigrationColumnMap).filter(
                    MigrationColumnMap.table_map_id.in_(table_map_ids)
                ).delete(synchronize_session=False)

            from src.models import TableDataMapping
            session_db.query(TableDataMapping).filter_by(project_id=project_id).delete(
                synchronize_session=False
            )

            session_db.query(MigrationTableMap).filter_by(project_id=project_id).delete(
                synchronize_session=False
            )

            # Clean up any legacy linkage rows that still reference this project
            # but are not represented in the ORM models, such as
            # migration_project_conn (which has a FK to migration_project.id
            # without ON DELETE CASCADE).
            try:
                session_db.execute(
                    text("DELETE FROM migration_project_conn WHERE project_id = :pid"),
                    {"pid": project_id},
                )
            except Exception:
                # If the table doesn't exist or delete fails, ignore; the
                # database will still enforce referential integrity.
                pass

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
            session_db.query(MigrationColumnMap).filter(
                MigrationColumnMap.table_map_id.in_(table_map_ids)
            ).delete(synchronize_session=False)

        # Delete all table maps for this project
        session_db.query(MigrationTableMap).filter_by(project_id=project_id).delete(
            synchronize_session=False
        )

        # Delete any per-table data mappings for this project
        from src.models import TableDataMapping
        session_db.query(TableDataMapping).filter_by(project_id=project_id).delete(
            synchronize_session=False
        )

        session_db.commit()
        flash('Project scan data has been fully reset. All mappings and per-table data for this project deleted.', 'success')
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