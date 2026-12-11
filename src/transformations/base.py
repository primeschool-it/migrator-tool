"""Base classes for transformations."""

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional, Callable
from dataclasses import dataclass


@dataclass
class FieldTransformation:
    """Defines a transformation for a single field."""
    target_field: str
    source_fields: list  # Fields needed from source
    transform_fn: Callable  # Function(row) -> value
    description: str = ""
    
    def apply(self, row: Dict[str, Any]) -> Any:
        """Apply transformation to a row."""
        return self.transform_fn(row)


class BaseTransformation(ABC):
    """Base class for table transformations.
    
    Subclass this for each table+version combination that needs custom logic.
    
    Example:
        class AccountAccountTransformation(BaseTransformation):
            source_version = "12.0"
            target_version = "16.0"
            table_name = "account_account"
            
            def get_field_transformations(self):
                return {
                    'account_type': FieldTransformation(
                        target_field='account_type',
                        source_fields=['internal_type', 'internal_group'],
                        transform_fn=self.compute_account_type,
                        description='Compute account_type from v12 fields'
                    )
                }
            
            def compute_account_type(self, row):
                mapping = {...}
                return mapping.get((row['internal_type'], row['internal_group']), 'asset_current')
    """
    
    # Override these in subclasses
    source_version: str = ""
    target_version: str = ""
    table_name: str = ""
    
    #: Matching criteria to use when the operator has set none for this table. The
    #: operator's own criteria always win. Empty means "no opinion".
    default_matching_columns: list = []
    # Outputs that are already ids of the *target* (a record chosen in the target, such
    # as v20 res_partner_bank.clearing_label_id, which v16 does not have). Every other
    # output that is a foreign key is a source id and is translated like a mapped one.
    target_id_fields: frozenset = frozenset()

    async def prefetch(self, source_db, target_db) -> None:
        """Load lookups once, before any row is transformed (company map, ...).

        `transform` stays a pure per-row function; anything that needs the databases
        is read here. Raise to stop the table with a clear message when the data the
        transformation needs is not there yet - never let rows be guessed at.
        """

    async def after_migrate(self, source_db, target_db, dry_run: bool) -> list:
        """Write what the rows themselves cannot carry (link-table rows, ...).

        Runs after the table's inserts/updates, and in a dry run too (then it must
        write nothing and only report). Returns notes shown to the operator.
        """
        return []

    def get_field_transformations(self) -> Dict[str, FieldTransformation]:
        """Return dict of field_name -> FieldTransformation."""
        return {}
    
    def pre_transform_row(self, row: Dict[str, Any]) -> Dict[str, Any]:
        """Modify entire row before field transformations."""
        return row
    
    def post_transform_row(self, row: Dict[str, Any]) -> Dict[str, Any]:
        """Modify entire row after field transformations."""
        return row
    
    def transform(self, source_row: Dict[str, Any]) -> Dict[str, Any]:
        """Apply all transformations to a source row."""
        row = dict(source_row)
        
        # Pre-transform
        row = self.pre_transform_row(row)
        
        # Apply field transformations
        for field_name, transformation in self.get_field_transformations().items():
            try:
                row[field_name] = transformation.apply(row)
            except Exception as e:
                # Log error but continue with other fields
                print(f"Error transforming {field_name}: {e}")
                row[field_name] = None
        
        # Post-transform
        row = self.post_transform_row(row)
        
        return row


# Common utility transformations

def map_values(mapping: Dict[Any, Any], default: Any = None) -> Callable:
    """Create a transform function that maps values."""
    def transform(row: Dict[str, Any], field: str) -> Any:
        return mapping.get(row.get(field), default)
    return transform


def concatenate_fields(*fields: str, separator: str = " ") -> Callable:
    """Create a transform that concatenates multiple fields."""
    def transform(row: Dict[str, Any]) -> str:
        values = [str(row.get(f, '')) for f in fields if row.get(f)]
        return separator.join(values)
    return transform


def conditional_value(condition_field: str, true_value: Any, false_value: Any) -> Callable:
    """Return true_value if condition_field is truthy, else false_value."""
    def transform(row: Dict[str, Any]) -> Any:
        return true_value if row.get(condition_field) else false_value
    return transform
