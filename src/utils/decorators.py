"""Decorator utilities for routes and functions."""

from functools import wraps
from typing import Callable, Any
from flask import session, redirect, url_for, flash


def require_database_setup(f: Callable) -> Callable:
    """
    Decorator to ensure database configuration exists before accessing route.
    
    Args:
        f: Function to decorate
        
    Returns:
        Decorated function
    """
    @wraps(f)
    def decorated_function(*args: Any, **kwargs: Any) -> Any:
        if 'source_db' not in session or 'target_db' not in session:
            flash('Please configure database connections first.', 'warning')
            return redirect(url_for('setup.setup'))
        return f(*args, **kwargs)
    return decorated_function


def handle_database_errors(f: Callable) -> Callable:
    """
    Decorator to handle database connection errors gracefully.
    
    Args:
        f: Function to decorate
        
    Returns:
        Decorated function
    """
    @wraps(f)
    def decorated_function(*args: Any, **kwargs: Any) -> Any:
        try:
            return f(*args, **kwargs)
        except Exception as e:
            flash(f'Database error: {str(e)}', 'error')
            return redirect(url_for('index'))
    return decorated_function


def log_execution(f: Callable) -> Callable:
    """
    Decorator to log function execution.
    
    Args:
        f: Function to decorate
        
    Returns:
        Decorated function
    """
    @wraps(f)
    def decorated_function(*args: Any, **kwargs: Any) -> Any:
        try:
            result = f(*args, **kwargs)
            return result
        except Exception as e:
            raise
    return decorated_function
