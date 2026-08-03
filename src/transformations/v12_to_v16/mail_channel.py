"""Transformations for mail_channel: v12.0 -> v16.0.

v16 added a rule v12 never had:

    CHECK (channel_type = 'channel' OR group_public_id IS NULL)

In v12 `group_public_id` is a plain many2one to res.groups that defaults to the
Employee group, so it is set on channels of every kind - including the `chat` rows
Odoo creates for direct messages, and including OdooBot's own. Copied across
unchanged, the first such row fails the check and takes the whole table with it.

The value carries no meaning outside a real channel: v16 only consults it to decide
who may join a `channel`, and for any other `channel_type` it must be absent. So the
faithful translation of "a chat with group_public_id set" is "a chat", and the column
is cleared for everything that is not a channel.

This is a decision about meaning, which is why it lives here and not in pg_coerce.
"""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation


@register_transformation
class MailChannelTransformation(BaseTransformation):
    source_version = "12.0"
    target_version = "16.0"
    table_name = "mail_channel"

    def get_field_transformations(self):
        return {
            "group_public_id": FieldTransformation(
                target_field="group_public_id",
                source_fields=["group_public_id", "channel_type"],
                transform_fn=self.clear_unless_channel,
                description=(
                    "v16 forbids group_public_id on anything but a 'channel'; v12 set "
                    "it on every kind of channel"
                ),
            ),
        }

    def clear_unless_channel(self, row: dict):
        if (row.get("channel_type") or "") != "channel":
            return None
        return row.get("group_public_id")
