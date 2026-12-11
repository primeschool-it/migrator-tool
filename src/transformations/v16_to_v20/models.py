"""Models Odoo renamed between 16.0 and 20.0.

Data that names a model as text - `mail_message.model`, `ir_attachment.res_model`,
`mail_followers.res_model`, `mail_activity.res_model`, `mail_template.model` - must use
the target's name, or the row points at a model that does not exist.

Verified on a v16 demo database against a v20 template (ir_model of both). Odoo 17 moved
the chat channels from mail to the new discuss module.
"""

from ..registry import get_registry

MODEL_RENAMES = {
    "mail.channel": "discuss.channel",
    "mail.channel.member": "discuss.channel.member",
    "mail.channel.rtc.session": "discuss.channel.rtc.session",
}

get_registry().register_model_renames("16.0", "20.0", MODEL_RENAMES)
