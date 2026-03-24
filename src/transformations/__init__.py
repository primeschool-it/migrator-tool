"""Odoo data transformation system for migrations.

This package contains version-specific transformation logic.
Each module represents a migration path (e.g., v12_to_v16).
"""

from .registry import TransformationRegistry, get_registry
from .base import BaseTransformation, FieldTransformation

__all__ = ['TransformationRegistry', 'get_registry', 'BaseTransformation', 'FieldTransformation']
