"""Index and home page routes."""

from flask import Blueprint, render_template, session
from src.models import (
    MigrationProject, DatabaseConfig, SourceTable, 
    TargetTable, get_session_local
)
index_bp = Blueprint('index', __name__)


@index_bp.route('/')
def index():
    """Display home page with list of projects."""
    Session = get_session_local()
    session_db = Session()
    
    try:
        projects = session_db.query(MigrationProject).all()
        return render_template('index.html', projects=projects)
    except Exception as e:
        return render_template('index.html', projects=[], error=str(e))
    finally:
        session_db.close()
