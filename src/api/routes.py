"""API routes and blueprints."""

from flask import Flask
from src.api.views import (
    index_bp,
    setup_bp,
    project_bp,
    table_bp,
    column_bp
)


def register_routes(app: Flask) -> None:
    """
    Register all application routes.
    
    Args:
        app: Flask application instance
    """
    app.register_blueprint(index_bp)
    app.register_blueprint(setup_bp)
    app.register_blueprint(project_bp, url_prefix='/project')
    app.register_blueprint(table_bp, url_prefix='/project/<int:project_id>/table')
    app.register_blueprint(column_bp, url_prefix='/project/<int:project_id>/table/<int:table_id>/column')
