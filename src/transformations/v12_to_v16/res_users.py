"""Transformations for res_users table: v12.0 -> v16.0"""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation


@register_transformation
class ResUsersTransformation(BaseTransformation):
    """Transformation for res_users from Odoo 12.0 to 16.0."""
    
    source_version = "12.0"
    target_version = "16.0"
    table_name = "res_users"
    
    def get_field_transformations(self):
        """Define field transformations for res_users."""
        return {
            # Example: If you need to transform something in res_users
            # 'new_field': FieldTransformation(
            #     target_field='new_field',
            #     source_fields=['old_field'],
            #     transform_fn=lambda row: row.get('old_field', '').upper(),
            # ),
        }
