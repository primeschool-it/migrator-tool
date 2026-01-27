"""Application configuration."""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables
env_path = Path(__file__).parent.parent / '.env'
load_dotenv(dotenv_path=env_path)


class Config:
    """Base configuration."""
    
    # Application
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-key')
    DEBUG = True
    
    # Database
    DATABASE_URL = os.getenv(
        'DATABASE_URL',
        'postgresql://odoo180:odoo180@localhost:5432/migration_mappings'
    )
    
    # SQLAlchemy
    SQLALCHEMY_DATABASE_URI = DATABASE_URL
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_size': 5,
        'pool_recycle': 3600,
        'pool_pre_ping': True,
    }


def get_config():
    """Get configuration object."""
    return Config()
