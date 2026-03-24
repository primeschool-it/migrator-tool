"""Helper functions for UI integration with transformations."""

from typing import Dict, List, Any, Optional
from .registry import get_registry


def get_transformations_for_project(source_version: str, target_version: str) -> List[Dict[str, Any]]:
    """Get list of available transformations for a version pair.
    
    Returns list of dicts with table info and transformation status.
    """
    registry = get_registry()
    tables = registry.get_available_transformations(source_version, target_version)
    
    result = []
    for table in tables:
        transform = registry.get_transformation(source_version, target_version, table)
        if transform:
            fields = transform.get_field_transformations()
            result.append({
                'table': table,
                'has_transformations': bool(fields),
                'fields': list(fields.keys()),
                'source_version': source_version,
                'target_version': target_version,
            })
    
    return result


def preview_transformation(
    source_version: str,
    target_version: str,
    table_name: str,
    sample_row: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """Preview transformation on a sample row.
    
    Returns transformed row or None if no transformation exists.
    """
    registry = get_registry()
    transform = registry.get_transformation(source_version, target_version, table_name)
    
    if not transform:
        return None
    
    try:
        result = transform.transform(sample_row)
        return {
            'input': sample_row,
            'output': result,
            'transformations_applied': list(transform.get_field_transformations().keys())
        }
    except Exception as e:
        return {
            'input': sample_row,
            'error': str(e),
            'transformations_applied': []
        }


def get_field_transformation_info(
    source_version: str,
    target_version: str,
    table_name: str
) -> Dict[str, Dict[str, Any]]:
    """Get detailed info about field transformations for a table.
    
    Returns dict of field_name -> {source_fields, description}
    """
    registry = get_registry()
    transform = registry.get_transformation(source_version, target_version, table_name)
    
    if not transform:
        return {}
    
    fields = transform.get_field_transformations()
    return {
        name: {
            'source_fields': t.source_fields,
            'description': t.description,
            'target_field': t.target_field,
        }
        for name, t in fields.items()
    }
