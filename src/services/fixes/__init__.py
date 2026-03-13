"""Container for version-specific fix modules.

Any module in this package whose name starts with ``fixes_`` will be
imported automatically when :mod:`src.services.fixes` is imported. This
ensures their ``@register_fix`` decorators run and populate the global
registry in ``src.services.fixes_service``.

Example naming convention
-------------------------

For a migration from Odoo 12.0 to 16.0, you can create a module named
``fixes_120_160.py`` in this package and register fixes inside it using
``@register_fix("12.0", "16.0")``.
"""

from __future__ import annotations

import importlib
import pkgutil

# Discover and import all modules named ``fixes_*`` within this package.
package_name = __name__

for _finder, module_name, ispkg in pkgutil.iter_modules(__path__):  # type: ignore[name-defined]
    if ispkg:
        continue
    if not module_name.startswith("fixes_"):
        continue
    importlib.import_module(f"{package_name}.{module_name}")
