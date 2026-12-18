"""auth_signup, 11.0 -> 12.0: the portal/default user templates moved to base.

Spec: OpenUpgrade 12.0 base/12.0.1.3 pre-migration (xmlid_renames).
"""

from src.knowledge import Knowledge

KNOWLEDGE = Knowledge(
    module="auth_signup",
    status="draft",
    source="OpenUpgrade 12.0 base/12.0.1.3 pre-migration",
    rename_xmlids=[
        ("auth_signup.default_template_user", "base.template_portal_user_id"),
        ("auth_signup.default_template_user_config", "base.default_template_user_config"),
    ],
)
