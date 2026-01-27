"""Input validation utilities."""

import re
from typing import Optional, Tuple
from urllib.parse import urlparse


def validate_database_name(db_name: str) -> Tuple[bool, Optional[str]]:
    """
    Validate database name.
    
    Args:
        db_name: Database name to validate
        
    Returns:
        Tuple of (is_valid, error_message)
    """
    db_name = db_name.strip() if db_name else ""
    
    if not db_name:
        return False, "Database name is required"
    
    if len(db_name) > 63:
        return False, "Database name must be 63 characters or less"
    
    # PostgreSQL allows letters, digits, underscores, and hyphens in unquoted identifiers
    # Must start with letter or underscore
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_-]*$', db_name):
        return False, "Database name must start with a letter or underscore and contain only alphanumeric characters, underscores, and hyphens"
    
    return True, None


def validate_hostname(hostname: str) -> Tuple[bool, Optional[str]]:
    """
    Validate hostname or IP address.
    
    Args:
        hostname: Hostname to validate
        
    Returns:
        Tuple of (is_valid, error_message)
    """
    if not hostname:
        return False, "Hostname is required"
    
    # Check if it's an IP address
    ip_pattern = r'^(\d{1,3}\.){3}\d{1,3}$'
    if re.match(ip_pattern, hostname):
        parts = hostname.split('.')
        if all(0 <= int(part) <= 255 for part in parts):
            return True, None
        return False, "Invalid IP address"
    
    # Check if it's a valid hostname
    hostname_pattern = r'^[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?)*$'
    if re.match(hostname_pattern, hostname):
        return True, None
    
    return False, "Invalid hostname format"


def validate_port(port: int) -> Tuple[bool, Optional[str]]:
    """
    Validate port number.
    
    Args:
        port: Port number to validate
        
    Returns:
        Tuple of (is_valid, error_message)
    """
    if not isinstance(port, int):
        try:
            port = int(port)
        except (ValueError, TypeError):
            return False, "Port must be a number"
    
    if port < 1 or port > 65535:
        return False, "Port must be between 1 and 65535"
    
    return True, None


def validate_database_url(url: str) -> Tuple[bool, Optional[str]]:
    """
    Validate PostgreSQL database URL.
    
    Args:
        url: Database URL to validate
        
    Returns:
        Tuple of (is_valid, error_message)
    """
    if not url:
        return False, "Database URL is required"
    
    try:
        parsed = urlparse(url)
        
        if parsed.scheme not in ['postgresql', 'postgres']:
            return False, "URL must use postgresql:// scheme"
        
        if not parsed.hostname:
            return False, "Hostname is required in URL"
        
        if not parsed.path or parsed.path == '/':
            return False, "Database name is required in URL"
        
        return True, None
    except Exception as e:
        return False, f"Invalid URL format: {str(e)}"


def sanitize_table_name(table_name: str) -> str:
    """
    Sanitize table name for SQL queries.
    
    Args:
        table_name: Table name to sanitize
        
    Returns:
        Sanitized table name
    """
    # Remove any characters that aren't alphanumeric or underscore
    sanitized = re.sub(r'[^a-zA-Z0-9_]', '', table_name)
    return sanitized


def sanitize_column_name(column_name: str) -> str:
    """
    Sanitize column name for SQL queries.
    
    Args:
        column_name: Column name to sanitize
        
    Returns:
        Sanitized column name
    """
    # Remove any characters that aren't alphanumeric or underscore
    sanitized = re.sub(r'[^a-zA-Z0-9_]', '', column_name)
    return sanitized
