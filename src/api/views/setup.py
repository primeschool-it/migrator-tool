
from flask import send_file
import os
"""Setup and configuration routes."""

from flask import Blueprint, render_template, request, redirect, url_for, session, flash
from src.models import DatabaseConfig, SourceTable, TargetTable, get_session_local
from src.services.database_service import DatabaseService
from src.utils.validators import validate_hostname, validate_port, validate_database_name


setup_bp = Blueprint('setup', __name__)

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
        }
    session_db.close()
    
    if request.method == 'POST':
        # Validate inputs
        errors = []
        source_db = request.form.get('source_db', '').strip()
        target_db = request.form.get('target_db', '').strip()
        print(f"DEBUG: source_db='{source_db}' (len={len(source_db)}), target_db='{target_db}' (len={len(target_db)})", flush=True)

        # Source validation
        is_valid, error = validate_hostname(request.form.get('source_host', ''))
        if not is_valid:
            errors.append(f"Source host: {error}")

        is_valid, error = validate_port(request.form.get('source_port', '5432'))
        if not is_valid:
            errors.append(f"Source port: {error}")

        # Temporarily skip database name validation to debug
        if not source_db:
            errors.append("Source database is required")
        if not target_db:
            errors.append("Target database is required")

        # Target validation
        is_valid, error = validate_hostname(request.form.get('target_host', ''))
        if not is_valid:
            errors.append(f"Target host: {error}")

        is_valid, error = validate_port(request.form.get('target_port', '5432'))
        if not is_valid:
            errors.append(f"Target port: {error}")

        if errors:
            return render_template('setup.html', errors=errors, form_data=request.form, next_url=next_url)

        # Build connection URLs
        source_url = (
            f"postgresql://{request.form.get('source_user', '')}:{request.form.get('source_password', '')}"
            f"@{request.form.get('source_host', '')}:{request.form.get('source_port', '5432')}/{request.form.get('source_db', '')}"
        )
        target_url = (
            f"postgresql://{request.form.get('target_user', '')}:{request.form.get('target_password', '')}"
            f"@{request.form.get('target_host', '')}:{request.form.get('target_port', '5432')}/{request.form.get('target_db', '')}"
        )
        
        try:
            # Test connections and scan databases
            source_service = DatabaseService(source_url)
            target_service = DatabaseService(target_url)
            
            # Test source connection
            success, error = source_service.test_connection()
            if not success:
                raise Exception(f"Source database connection failed: {error}")
            
            # Test target connection
            success, error = target_service.test_connection()
            if not success:
                raise Exception(f"Target database connection failed: {error}")
            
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
                target_password=request.form.get('target_password', '')
            )
            session_db.add(config)
            
            # Save tables
            for table in source_tables:
                session_db.add(SourceTable(name=table))
            for table in target_tables:
                session_db.add(TargetTable(name=table))
            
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
