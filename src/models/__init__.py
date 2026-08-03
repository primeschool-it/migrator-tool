"""SQLAlchemy models."""

from src.db.base import Base
from src.models.project import Project
from src.models.mapping import TableMapping, ColumnMapping, MigrationLog

# Project relates to MigrationWorkflow by name, and SQLAlchemy resolves that name
# against the models it has seen. Leaving it out of this package meant any code path
# that imported the models without also importing the workflow module failed at mapper
# configuration - "expression 'MigrationWorkflow' failed to locate a name" - rather
# than at the import that was actually missing.
from src.models.workflow import MigrationWorkflow, MigrationStep

__all__ = [
    "Base",
    "Project",
    "TableMapping",
    "ColumnMapping",
    "MigrationLog",
    "MigrationWorkflow",
    "MigrationStep",
]
