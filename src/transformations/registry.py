"""Transformation registry - manages all available transformations."""

from typing import Callable, Dict, Optional, Type, List
import importlib
import pkgutil

from .base import BaseTransformation


class TransformationRegistry:
    """Registry for table transformations.
    
    Automatically discovers and registers transformations from
    version-specific modules (e.g., v12_to_v16).
    """
    
    def __init__(self):
        self._transformations: Dict[str, Dict[str, Type[BaseTransformation]]] = {}
        # Structure: {(source_ver, target_ver): {table_name: TransformationClass}}
        # {(source_ver, target_ver): fn(module, name, company_map) -> [(module, name)]}
        # Where the target version renamed records the source shipped (v17 moved
        # chart-of-accounts xmlids from l10n_* to account.<company>_...).
        self._xmlid_renames: Dict[tuple, Callable] = {}
        # {(source_ver, target_ver): {old model: new model}} - Odoo renamed models
        # (mail.channel -> discuss.channel in 17). Used where a model is named in data
        # (mail_message.model, ir_attachment.res_model...).
        self._model_renames: Dict[tuple, Dict[str, str]] = {}

    def register_model_renames(self, source_version: str, target_version: str, renames: Dict[str, str]) -> None:
        self._model_renames.setdefault((source_version, target_version), {}).update(renames)

    def get_model_renames(self, source_version, target_version) -> Dict[str, str]:
        return dict(self._model_renames.get((source_version, target_version), {}))

    def register_xmlid_renames(self, source_version: str, target_version: str, fn: Callable) -> None:
        self._xmlid_renames[(source_version, target_version)] = fn

    def get_xmlid_renames(self, source_version, target_version) -> Optional[Callable]:
        return self._xmlid_renames.get((source_version, target_version))
    
    def register(self, transformation_class: Type[BaseTransformation]) -> None:
        """Register a transformation class."""
        key = (transformation_class.source_version, transformation_class.target_version)
        table = transformation_class.table_name
        
        if key not in self._transformations:
            self._transformations[key] = {}
        
        self._transformations[key][table] = transformation_class
        print(f"Registered transformation: {key[0]} -> {key[1]} / {table}")
    
    def get_transformation(
        self, 
        source_version: str, 
        target_version: str, 
        table_name: str
    ) -> Optional[BaseTransformation]:
        """Get transformation instance for a specific migration path."""
        key = (source_version, target_version)
        
        if key not in self._transformations:
            return None
        
        transform_class = self._transformations[key].get(table_name)
        if transform_class:
            return transform_class()
        
        return None
    
    def get_available_transformations(
        self, 
        source_version: str, 
        target_version: str
    ) -> List[str]:
        """Get list of tables with transformations for a version pair."""
        key = (source_version, target_version)
        if key not in self._transformations:
            return []
        return list(self._transformations[key].keys())
    
    def has_transformation(
        self,
        source_version: str,
        target_version: str,
        table_name: str
    ) -> bool:
        """Check if a transformation exists."""
        key = (source_version, target_version)
        return key in self._transformations and table_name in self._transformations[key]
    
    def auto_discover(self) -> None:
        """Auto-discover transformations from version modules."""
        from . import v12_to_v16  # Import to trigger registration
        from . import v16_to_v20
        # Add more version modules as needed


# Global registry instance
_registry: Optional[TransformationRegistry] = None


def get_registry() -> TransformationRegistry:
    """Get the global transformation registry."""
    global _registry
    if _registry is None:
        _registry = TransformationRegistry()
        _registry.auto_discover()
    return _registry


def register_transformation(cls: Type[BaseTransformation]) -> Type[BaseTransformation]:
    """Decorator to register a transformation class."""
    get_registry().register(cls)
    return cls
