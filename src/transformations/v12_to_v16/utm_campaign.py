"""utm_campaign: v12.0 -> v16.0.

v12 has one field, `name` (the campaign name, translatable). Odoo 16 split it:
`title` is the name people see (required, translatable - jsonb) and `name` the
"Campaign Identifier", computed from the title (unique per database). Both come from
v12's `name`. The other new required columns (user_id, stage_id) are not version
knowledge about this table's data - they get library defaults (ref:base.user_admin,
ref:utm.default_utm_stage), resolved per target.
"""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation


@register_transformation
class UtmCampaignTransformation(BaseTransformation):
    source_version = "12.0"
    target_version = "16.0"
    table_name = "utm_campaign"

    def get_field_transformations(self):
        return {
            "title": FieldTransformation(
                target_field="title",
                source_fields=["name"],
                transform_fn=lambda row: row.get("name"),
                description="v16 title (shown name) = v12 name",
            ),
        }
