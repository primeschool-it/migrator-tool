"""Transformations for res_users table: v12.0 -> v16.0"""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation


@register_transformation
class ResUsersTransformation(BaseTransformation):
    """Transformation for res_users from Odoo 12.0 to 16.0.

    Nothing here yet. v16's `notification_type = 'email' OR NOT share` rule used to be
    handled by a field transformation on this table, but a CHECK constraint states its
    own remedy, so `check_conform` derives it from the target for every table instead of
    this doing it for one. Meaning changes that the constraint cannot express - a
    renamed column, a value computed from two others - still belong here.
    """

    source_version = "12.0"
    target_version = "16.0"
    table_name = "res_users"

    def get_field_transformations(self):
        return {}
