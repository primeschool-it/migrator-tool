
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, send_file, jsonify
import os
"""Setup and configuration routes."""
from src.models import DatabaseConfig, SourceTable, TargetTable, TableDataMapping, get_session_local
from src.services.database_service import DatabaseService
from src.utils.validators import validate_hostname, validate_port, validate_database_name
from src.services.prepare_database_service import run_prepare_database


setup_bp = Blueprint('setup', __name__)

# API endpoint to trigger database preparation
@setup_bp.route('/api/prepare_database', methods=['POST'])
def prepare_database_api():
    success, message = run_prepare_database()
    return {"success": success, "message": message}

# Show defaults.py as HTML (must be after setup_bp is defined)
@setup_bp.route('/show-defaults')
def show_defaults():
    file_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../odoo-migration/defaults.py'))
    if not os.path.exists(file_path):
        flash('defaults.py not found!', 'error')
        return redirect(url_for('setup.setup'))
    with open(file_path, 'r', encoding='utf-8') as f:
        defaults_content = f.read()
    return render_template('show_defaults.html', defaults_content=defaults_content)

# Export defaults.py as a download
@setup_bp.route('/export-defaults')
def export_defaults():
    file_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../odoo-migration/defaults.py'))
    if not os.path.exists(file_path):
        flash('defaults.py not found!', 'error')
        return redirect(url_for('setup.setup'))
    return send_file(file_path, as_attachment=True, download_name='defaults.py')


@setup_bp.route('/api/db_config', methods=['GET'])
def get_db_config():
    """Return current DatabaseConfig as JSON (password fields masked)."""
    Session = get_session_local()
    session_db = Session()
    try:
        config = session_db.query(DatabaseConfig).first()
        if not config:
            return jsonify({"has_config": False})
        def mask(value):
            return "***set***" if value else ""
        data = {
            "has_config": True,
            "source_host": config.source_host,
            "source_db": config.source_db,
            "target_host": config.target_host,
            "target_db": config.target_db,
            "template_host": getattr(config, 'template_host', ''),
            "template_db": getattr(config, 'template_db', ''),
            "pg_superuser": getattr(config, 'pg_superuser', ''),
            "pg_superpass": mask(getattr(config, 'pg_superpass', '')),
        }
        return jsonify(data)
    finally:
        session_db.close()


@setup_bp.route('/setup', methods=['GET', 'POST'])
def setup():
    """Database setup and configuration page."""
    form_data = {}
    # Capture optional next redirect
    next_url = request.args.get('next') if request.method == 'GET' else request.form.get('next')
    Session = get_session_local()
    session_db = Session()
    
    # Load existing config
    config = session_db.query(DatabaseConfig).first()
    if config:
        form_data = {
            'source_host': config.source_host,
            'source_port': str(config.source_port),
            'source_db': config.source_db,
            'source_user': config.source_user,
            'source_password': config.source_password,
            'target_host': config.target_host,
            'target_port': str(config.target_port),
            'target_db': config.target_db,
            'target_user': config.target_user,
            'target_password': config.target_password,
            'template_host': getattr(config, 'template_host', ''),
            'template_port': str(getattr(config, 'template_port', '5432')),
            'template_db': getattr(config, 'template_db', ''),
            'template_user': getattr(config, 'template_user', ''),
            'template_password': getattr(config, 'template_password', ''),
            'pg_superuser': getattr(config, 'pg_superuser', ''),
            'pg_superpass': getattr(config, 'pg_superpass', ''),
        }
    session_db.close()
    
    if request.method == 'POST':
        action = request.form.get('action', 'scan')
        # Validate inputs (shared for scan/save)
        errors = []
        source_db = request.form.get('source_db', '').strip()
        target_db = request.form.get('target_db', '').strip()
        template_db = request.form.get('template_db', '').strip()
        pg_superuser = request.form.get('pg_superuser', '').strip()
        pg_superpass = request.form.get('pg_superpass', '').strip()
        print(f"DEBUG: source_db='{source_db}' (len={len(source_db)}), target_db='{target_db}' (len={len(target_db)}), template_db='{template_db}' (len={len(template_db)})", flush=True)

        # Source validation
        is_valid, error = validate_hostname(request.form.get('source_host', ''))
        if not is_valid:
            errors.append(f"Source host: {error}")
        is_valid, error = validate_port(request.form.get('source_port', '5432'))
        if not is_valid:
            errors.append(f"Source port: {error}")
        if not source_db:
            errors.append("Source database is required")

        # Target validation
        is_valid, error = validate_hostname(request.form.get('target_host', ''))
        if not is_valid:
            errors.append(f"Target host: {error}")
        is_valid, error = validate_port(request.form.get('target_port', '5432'))
        if not is_valid:
            errors.append(f"Target port: {error}")
        if not target_db:
            errors.append("Target database is required")

        # Template validation
        is_valid, error = validate_hostname(request.form.get('template_host', ''))
        if not is_valid:
            errors.append(f"Template host: {error}")
        is_valid, error = validate_port(request.form.get('template_port', '5432'))
        if not is_valid:
            errors.append(f"Template port: {error}")
        if not template_db:
            errors.append("Template database is required")

        # Superuser required for this tool's migration/nuke approach
        if not pg_superuser or not pg_superpass:
            errors.append("Postgres superuser and superuser password are required.")

        if errors:
            return render_template('setup.html', errors=errors, form_data=request.form, next_url=next_url)

        # If action is save_config, just persist DatabaseConfig without scanning/testing databases
        if action == 'save_config':
            session_db = Session()
            try:
                config = session_db.query(DatabaseConfig).first()
                if not config:
                    config = DatabaseConfig()
                    session_db.add(config)
                config.source_host = request.form.get('source_host', '')
                config.source_port = int(request.form.get('source_port', '5432'))
                config.source_db = request.form.get('source_db', '')
                config.source_user = request.form.get('source_user', '')
                config.source_password = request.form.get('source_password', '')
                config.target_host = request.form.get('target_host', '')
                config.target_port = int(request.form.get('target_port', '5432'))
                config.target_db = request.form.get('target_db', '')
                config.target_user = request.form.get('target_user', '')
                config.target_password = request.form.get('target_password', '')
                config.template_host = request.form.get('template_host', '')
                config.template_port = int(request.form.get('template_port', '5432'))
                config.template_db = request.form.get('template_db', '')
                config.template_user = request.form.get('template_user', '')
                config.template_password = request.form.get('template_password', '')
                config.pg_superuser = request.form.get('pg_superuser', '')
                config.pg_superpass = request.form.get('pg_superpass', '')
                session_db.commit()
            finally:
                session_db.close()
            flash('Database configuration saved (without scanning).', 'success')
            return redirect(url_for('setup.setup', next=next_url) if next_url else url_for('setup.setup'))

        # Default action: scan/test and rebuild Source/Target tables
        # Build connection URLs
        source_url = (
            f"postgresql://{request.form.get('source_user', '')}:{request.form.get('source_password', '')}"
            f"@{request.form.get('source_host', '')}:{request.form.get('source_port', '5432')}/{request.form.get('source_db', '')}"
        )
        target_url = (
            f"postgresql://{request.form.get('target_user', '')}:{request.form.get('target_password', '')}"
            f"@{request.form.get('target_host', '')}:{request.form.get('target_port', '5432')}/{request.form.get('target_db', '')}"
        )
        template_url = (
            f"postgresql://{request.form.get('template_user', '')}:{request.form.get('template_password', '')}"
            f"@{request.form.get('template_host', '')}:{request.form.get('template_port', '5432')}/{request.form.get('template_db', '')}"
        )

        try:
            # Test connections and scan databases
            source_service = DatabaseService(source_url)
            target_service = DatabaseService(target_url)
            template_service = DatabaseService(template_url)

            # Test source connection
            success, error = source_service.test_connection()
            if not success:
                raise Exception(f"Source database connection failed: {error}")
            # Test target connection
            success, error = target_service.test_connection()
            if not success:
                raise Exception(f"Target database connection failed: {error}")
            # Test template connection
            success, error = template_service.test_connection()
            if not success:
                raise Exception(f"Template database connection failed: {error}")

            # Scan tables
            source_tables = source_service.get_tables()
            target_tables = target_service.get_tables()
            
            # Save configuration to database
            session_db = Session()
            
            # Delete existing configurations
            session_db.query(DatabaseConfig).delete()
            session_db.query(SourceTable).delete()
            session_db.query(TargetTable).delete()
            
            # Create new configuration
            config = DatabaseConfig(
                source_host=request.form.get('source_host', ''),
                source_port=int(request.form.get('source_port', '5432')),
                source_db=request.form.get('source_db', ''),
                source_user=request.form.get('source_user', ''),
                source_password=request.form.get('source_password', ''),
                target_host=request.form.get('target_host', ''),
                target_port=int(request.form.get('target_port', '5432')),
                target_db=request.form.get('target_db', ''),
                target_user=request.form.get('target_user', ''),
                target_password=request.form.get('target_password', ''),
                template_host=request.form.get('template_host', ''),
                template_port=int(request.form.get('template_port', '5432')),
                template_db=request.form.get('template_db', ''),
                template_user=request.form.get('template_user', ''),
                template_password=request.form.get('template_password', ''),
                pg_superuser=request.form.get('pg_superuser', ''),
                pg_superpass=request.form.get('pg_superpass', '')
            )
            session_db.add(config)
            
            # Save tables
            for table in source_tables:
                session_db.add(SourceTable(name=table))
            for table in target_tables:
                session_db.add(TargetTable(name=table))

            # Record baseline row-counts per table so they are available even
            # before any mapping/migration runs. These represent counts "on
            # table scan".
            for table in sorted(set(source_tables) | set(target_tables)):
                src_count = None
                dst_count = None
                try:
                    if table in source_tables:
                        src_count = source_service.get_table_count(table)
                    if table in target_tables:
                        dst_count = target_service.get_table_count(table)
                except Exception:
                    # Ignore count errors during scan; counts are just metadata
                    pass

                tdm = session_db.query(TableDataMapping).filter_by(
                    project_id=1,  # baseline project-agnostic snapshot
                    table_name=table
                ).first()
                if not tdm:
                    tdm = TableDataMapping(project_id=1, table_name=table, mapping_json={})
                    session_db.add(tdm)
                mj = tdm.mapping_json or {}
                if src_count is not None and 'source_count' not in mj:
                    mj['source_count'] = int(src_count)
                if dst_count is not None and 'target_before_count' not in mj and 'target_count' not in mj:
                    mj['target_count'] = int(dst_count)
                    mj['target_before_count'] = int(dst_count)
                tdm.mapping_json = mj

            session_db.commit()
            session_db.close()
            
            # Clean up
            source_service.dispose()
            target_service.dispose()
            
            flash('Database configuration saved successfully!', 'success')
            # Redirect to provided next_url if present and appears safe (relative path)
            if next_url and isinstance(next_url, str) and next_url.startswith('/'):
                return redirect(next_url)
            return redirect(url_for('index.index'))
            
        except Exception as e:
            error_msg = str(e)
            try:
                if session_db:
                    session_db.close()
            finally:
                pass
            return render_template('setup.html', error=error_msg, form_data=request.form, next_url=next_url)

    # GET request or fall-through: render form with any existing config
    return render_template('setup.html', form_data=form_data, next_url=next_url)

# --- Create Target from Template ---
@setup_bp.route('/create-from-template', methods=['POST'])
def create_from_template():
    """Drop and create the target database from the template using config. Returns JSON for AJAX."""
    # Save latest form values if present
    if request.form:
        Session = get_session_local()
        session_db = Session()
        config = session_db.query(DatabaseConfig).first()
        if not config:
            config = DatabaseConfig()
        # Update config with form values
        config.target_host = request.form.get('target_host', '')
        config.target_port = int(request.form.get('target_port', '5432'))
        config.target_db = request.form.get('target_db', '')
        config.target_user = request.form.get('target_user', '')
        config.target_password = request.form.get('target_password', '')
        config.template_host = request.form.get('template_host', '')
        config.template_port = int(request.form.get('template_port', '5432'))
        config.template_db = request.form.get('template_db', '')
        config.template_user = request.form.get('template_user', '')
        config.template_password = request.form.get('template_password', '')
        config.pg_superuser = request.form.get('pg_superuser', '')
        config.pg_superpass = request.form.get('pg_superpass', '')
        pg_superuser = config.pg_superuser
        pg_superpass = config.pg_superpass
        session_db.add(config)
        session_db.commit()
        session_db.close()
    else:
        # Load from DB if not in form
        Session = get_session_local()
        session_db = Session()
        config = session_db.query(DatabaseConfig).first()
        pg_superuser = config.pg_superuser if config else ''
        pg_superpass = config.pg_superpass if config else ''
        session_db.close()
    # Use latest config
    Session = get_session_local()
    session_db = Session()
    config = session_db.query(DatabaseConfig).first()
    session_db.close()
    if not config:
        return jsonify({"success": False, "message": "No configuration found. Please save setup first."})
    # Build psql commands
    template_host = config.template_host
    template_port = config.template_port
    template_db = config.template_db
    template_user = config.template_user
    template_password = config.template_password
    target_db = config.target_db
    target_host = config.target_host
    target_user = config.target_user
    # Set environment variable for password (superuser for drop/create, fallback to template_user)
    import subprocess
    env = os.environ.copy()
    su_user = pg_superuser if pg_superuser else template_user
    su_pass = pg_superpass if pg_superuser else template_password
    env['PGPASSWORD'] = su_pass if su_pass else ''
    # Terminate connections to template and target DBs using superuser
    try:
        subprocess.run([
            "psql", "-h", template_host, "-U", su_user, "-p", str(template_port), "-d", "postgres",
            "-c", f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND datname='{template_db}'"
        ], capture_output=True, text=True, env=env)
        subprocess.run([
            "psql", "-h", target_host, "-U", su_user, "-p", str(template_port), "-d", "postgres",
            "-c", f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND datname='{target_db}'"
        ], capture_output=True, text=True, env=env)
    except Exception as e:
        pass
    # Drop target DB with superuser
    drop_cmd = [
        "dropdb", target_db,
        "-h", target_host,
        "-U", su_user,
        "-p", str(template_port)
    ]
    try:
        drop_result = subprocess.run(drop_cmd, capture_output=True, text=True, env=env)
    except Exception as e:
        drop_result = None
        drop_exception = str(e)
    # Always attempt to create target DB from template (createdb as superuser, -O target_user)
    create_cmd = [
        "createdb", target_db,
        "-T", template_db,
        "-O", target_user,
        "-h", target_host,
        "-U", su_user,
        "-p", str(template_port)
    ]
    try:
        create_result = subprocess.run(create_cmd, capture_output=True, text=True, env=env)
    except Exception as e:
        create_result = None
        create_exception = str(e)
    # Build output message
    msg = f"<b>Drop DB:</b><br>"
    if drop_result:
        msg += f"Output: {drop_result.stdout}<br>Error: {drop_result.stderr}<br>"
    elif 'drop_exception' in locals():
        msg += f"Exception: {drop_exception}<br>"
    else:
        msg += "No drop command executed.<br>"
    msg += f"<b>Create DB:</b><br>"
    if create_result:
        msg += f"Output: {create_result.stdout}<br>Error: {create_result.stderr}<br>"
    elif 'create_exception' in locals():
        msg += f"Exception: {create_exception}<br>"
    else:
        msg += "No create command executed.<br>"
    if create_result and create_result.returncode == 0:
        return jsonify({"success": True, "message": f"Target database '{target_db}' created from template '{template_db}' successfully!<br>{msg}"})
    else:
        return jsonify({"success": False, "message": f"Error creating target database from template.<br>{msg}"})