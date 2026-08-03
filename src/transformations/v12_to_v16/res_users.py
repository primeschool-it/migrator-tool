"""Transformations for res_users: v12.0 -> v16.0."""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation


@register_transformation
class ResUsersTransformation(BaseTransformation):
    """v16 rules about res_users that v12 did not enforce.

    v16 adds:

        CHECK (notification_type = 'email' OR NOT share)

    A shared user - portal, public, anyone outside the Employee group - has no Odoo
    inbox to receive anything in, so v16 requires their notifications to go by email.
    v12 had no such rule and happily stored `share = true, notification_type = 'inbox'`
    for real portal users. Copied across, the first one fails the check and the whole
    table with it, which is how a database ends up with only the template's five users
    and none of the customer's.

    Nothing is lost by correcting it: 'inbox' on a share user was already a setting
    with no effect, and v16 would have shown it as 'email' anyway.
    """

    source_version = "12.0"
    target_version = "16.0"
    table_name = "res_users"

    def get_field_transformations(self):
        return {
            "notification_type": FieldTransformation(
                target_field="notification_type",
                source_fields=["notification_type", "share"],
                transform_fn=self.email_for_share_users,
                description=(
                    "v16 requires notification_type='email' for share users; v12 "
                    "allowed 'inbox'"
                ),
            ),
        }

    def email_for_share_users(self, row: dict) -> str:
        if row.get("share"):
            return "email"
        return row.get("notification_type") or "email"
