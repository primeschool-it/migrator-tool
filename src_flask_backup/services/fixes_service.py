"""Version-aware post-migration fixes service.

This module provides a small registry for version-specific fixes and a
single helper to run all fixes registered for a given project.

Usage pattern (you add the actual fixes)::

    from src.services.fixes_service import register_fix
    from src.services.database_service import DatabaseService

    @register_fix("12.0", "14.0")
    def fix_mail_alias(source: DatabaseService, target: DatabaseService) -> None:
        # Example: adjust mail_alias foreign keys after 12 -> 14 migration.
        with target.get_connection() as conn:
            conn.execute("UPDATE mail_alias SET ...")

You can define as many such functions as you need in this file or in
modules that import register_fix; when this module is imported, the
registry will be populated via the decorator.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Tuple

from src.models import MigrationProject
from src.services.database_service import DatabaseService

# Signature of a fix function: receives source and target DatabaseService
FixFn = Callable[[DatabaseService, DatabaseService], None]

# Registry: (source_version, target_version) -> list of fix callables
FIX_REGISTRY: Dict[Tuple[str, str], List[FixFn]] = {}


def register_fix(source_version: str, target_version: str) -> Callable[[FixFn], FixFn]:
    """Decorator to register a fix for a specific version pair.

    Versions are stored exactly as given here, so they should match the
    values you store on MigrationProject.source_version / target_version.
    """

    def decorator(fn: FixFn) -> FixFn:
        key = (source_version, target_version)
        FIX_REGISTRY.setdefault(key, []).append(fn)
        return fn

    return decorator


def run_fixes_for_project(project: MigrationProject, session_db) -> tuple[bool, str, List[str]]:
    """Run all registered fixes for the given project.

    Returns (success, message, logs).
    """

    logs: List[str] = []
    # Lazy import to avoid circulars
    from src.models import MigrationProject  # noqa: F401

    src_ver = (getattr(project, "source_version", "") or "").strip()
    dst_ver = (getattr(project, "target_version", "") or "").strip()

    if not src_ver or not dst_ver:
        msg = "Project source/target version not set; cannot select fixes."
        logs.append(msg)
        return False, msg, logs

    key = (src_ver, dst_ver)
    fixes = FIX_REGISTRY.get(key, [])
    if not fixes:
        msg = f"No fixes registered for {src_ver} → {dst_ver}."
        logs.append(msg)
        return False, msg, logs

    # Build DB URLs from per-project configuration
    if not (
        project.source_host and project.source_db and project.source_user and project.source_password and
        project.target_host and project.target_db and project.target_user and project.target_password
    ):
        msg = "Project database configuration is incomplete; cannot run fixes."
        logs.append(msg)
        return False, msg, logs

    source_url = (
        f"postgresql://{project.source_user}:{project.source_password}"
        f"@{project.source_host}:{project.source_port or 5432}/{project.source_db}"
    )
    target_url = (
        f"postgresql://{project.target_user}:{project.target_password}"
        f"@{project.target_host}:{project.target_port or 5432}/{project.target_db}"
    )

    src_service = DatabaseService(source_url)
    dst_service = DatabaseService(target_url)

    try:
        logs.append(f"Running {len(fixes)} fixes for {src_ver} → {dst_ver}...")
        for fn in fixes:
            name = getattr(fn, "__name__", str(fn))
            logs.append(f"- {name} ...")
            fn(src_service, dst_service)
            logs.append(f"  {name} done.")
        msg = "All registered fixes completed successfully."
        logs.append(msg)
        return True, msg, logs
    except Exception as e:  # pragma: no cover - defensive
        err = f"Error while running fixes: {e}"
        logs.append(err)
        return False, err, logs
    finally:
        src_service.dispose()
        dst_service.dispose()


# Import all concrete fix modules under src.services.fixes so that their
# @register_fix decorators run and populate FIX_REGISTRY. Modules should be
# named like `fixes_120_160.py` for a 12.0 -> 16.0 migration, etc.
try:  # pragma: no cover - defensive import
    from src.services import fixes as _all_fixes  # noqa: F401
except Exception:
    # If fixes package or modules are missing, we simply have an empty registry
    # and run_fixes_for_project will report that no fixes are registered.
    pass
