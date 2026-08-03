"""Rules v16 enforces that v12 never did.

Both of these are CHECK constraints added in v16 against data v12 stored freely, so the
source is not wrong - the rules changed. A single row that predates the rule fails the
whole table, which is how a target ends up holding only the template's own rows with
nothing to say why.

Correcting the value is not a guess in either case: the value being cleared had no
meaning under the new rule.
"""

import pytest

from src.transformations.registry import get_registry


def _transform(table):
    return get_registry().get_transformation("12.0", "16.0", table)


def test_group_public_id_is_kept_on_a_real_channel():
    t = _transform("mail_channel")
    out = t.transform({"channel_type": "channel", "group_public_id": 1})
    assert out["group_public_id"] == 1


def test_group_public_id_is_cleared_on_anything_else():
    # v12 defaults it to the Employee group on every channel, including the `chat`
    # rows Odoo creates for direct messages - OdooBot's own is the first to fail.
    t = _transform("mail_channel")
    for kind in ("chat", "group", "livechat"):
        out = t.transform({"channel_type": kind, "group_public_id": 1})
        assert out["group_public_id"] is None, kind


def test_a_share_user_is_switched_to_email_notifications():
    t = _transform("res_users")
    out = t.transform({"share": True, "notification_type": "inbox"})
    assert out["notification_type"] == "email"


def test_an_internal_user_keeps_their_inbox():
    t = _transform("res_users")
    out = t.transform({"share": False, "notification_type": "inbox"})
    assert out["notification_type"] == "inbox"


def test_a_missing_notification_type_becomes_email():
    # NOT NULL in the target, and email is what v16 defaults to.
    t = _transform("res_users")
    assert t.transform({"share": False, "notification_type": None})["notification_type"] == "email"
