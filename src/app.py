"""Main Flask application."""

from flask import Flask, render_template
from src.config import get_config
from src.models import init_db
from src.api.routes import register_routes


def create_app():
    """Create and configure Flask application."""
    app = Flask(
        __name__,
        template_folder='../templates',
        static_folder='../static'
    )
    
    # Load configuration
    config = get_config()
    app.config.from_object(config)
    
    # Initialize database
    init_db()
    
    # Register routes
    register_routes(app)
    
    # Error handlers
    @app.errorhandler(404)
    def not_found(error):
        return render_template('errors/404.html'), 404
    
    @app.errorhandler(500)
    def internal_error(error):
        return render_template('errors/500.html'), 500
    
    return app


if __name__ == '__main__':
    app = create_app()
    app.run(debug=True, host='127.0.0.1', port=5000)

