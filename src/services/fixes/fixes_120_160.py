"""Example fix module for Odoo 12.0 -> 16.0 migrations.

You can add as many functions as you like here, all decorated with
``@register_fix("12.0", "16.0")``. They will be picked up automatically
when the fixes service runs.
"""

from __future__ import annotations

from src.services.fixes_service import register_fix
from src.services.database_service import DatabaseService
from sqlalchemy import text


@register_fix("12.0", "16.0")
def fix_res_partner(source: DatabaseService, target: DatabaseService) -> None:
    """Example fix for the ``res_partner`` table.

    This shows how to write a simple data-fix using the target
    DatabaseService. It updates every partner so that the ``function``
    field contains a string based on that partner's database id.

    Adjust the WHERE clause if you only want to touch rows where the
    function is empty or NULL. For real projects, keep one
    function per table and name it ``fix_<model_name>``.
    """
    sql = text(
        """
        UPDATE res_partner
        SET function = 'function: ' || id
        -- Uncomment the next line if you only want to set it when empty/NULL
        -- WHERE (function IS NULL OR function = '')
        """
    )

    # Use an explicit transaction so changes are committed.
    with target.engine.begin() as conn:
        conn.execute(sql)

@register_fix("12.0", "16.0")
def fix_res_users(source: DatabaseService, target: DatabaseService) -> None:
    """Example fix for the ``res_partner`` table.

    This shows how to write a simple data-fix using the target
    DatabaseService. It updates every partner so that the ``function``
    field contains a string based on that partner's database id.

    Adjust the WHERE clause if you only want to touch rows where the
    function is empty or NULL. For real projects, keep one
    function per table and name it ``fix_<model_name>``.
    """
    sql = text(
        """
        UPDATE res_partner
        SET function = 'function: ' || id
        -- Uncomment the next line if you only want to set it when empty/NULL
        -- WHERE (function IS NULL OR function = '')
        """
    )

    # Use an explicit transaction so changes are committed.
    with target.engine.begin() as conn:
        conn.execute(sql)