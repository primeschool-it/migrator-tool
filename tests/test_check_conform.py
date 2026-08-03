"""Satisfying the target's own rules, without being told about any table.

Every constraint below is copied verbatim from a real Odoo 16 database. The two the
module acts on are the two that broke real tables here; the rest it must decline, and
declining is the point - a guess that silently changes data is worse than an error
naming a constraint.
"""

import pytest

from src.services.check_conform import conform_row, fetch_check_rules, parse_check

MAIL_CHANNEL = "CHECK ((((channel_type)::text = 'channel'::text) OR (group_public_id IS NULL)))"
RES_USERS = "CHECK ((((notification_type)::text = 'email'::text) OR (NOT share)))"
IR_UI_VIEW = "CHECK ((((type)::text <> 'qweb'::text) OR (key IS NOT NULL)))"
IR_RULE = ("CHECK (((perm_read <> false) OR (perm_write <> false) OR "
           "(perm_create <> false) OR (perm_unlink <> false)))")
RES_PARTNER = ("CHECK (((((type)::text = 'contact'::text) AND (name IS NOT NULL)) OR "
               "((type)::text <> 'contact'::text)))")
MAIL_NOTIFICATION = ("CHECK ((((notification_type)::text <> ALL ((ARRAY['email'::character "
                     "varying, 'inbox'::character varying])::text[])) OR (res_partner_id "
                     "IS NOT NULL)))")
EITHER_OR = ("CHECK ((((partner_id IS NOT NULL) AND (guest_id IS NULL)) OR "
             "((partner_id IS NULL) AND (guest_id IS NOT NULL))))")


def _conform(row, definition, name="c"):
    return conform_row(dict(row), [parse_check(name, definition)])


def test_a_value_the_rule_forbids_is_cleared():
    # v12 sets group_public_id on every channel; v16 allows it only on a 'channel'.
    row, repaired = _conform({"channel_type": "chat", "group_public_id": 1}, MAIL_CHANNEL)
    assert row["group_public_id"] is None
    assert repaired == ["c"]


def test_a_row_that_already_satisfies_the_rule_is_untouched():
    row, repaired = _conform({"channel_type": "channel", "group_public_id": 1}, MAIL_CHANNEL)
    assert row["group_public_id"] == 1
    assert repaired == []


def test_the_literal_the_rule_names_is_written_when_that_is_the_only_way():
    # A share user has no inbox, so v16 requires email. The rule names the value.
    row, repaired = _conform({"notification_type": "inbox", "share": True}, RES_USERS)
    assert row["notification_type"] == "email"
    assert repaired == ["c"]


def test_an_internal_user_keeps_their_inbox():
    row, _ = _conform({"notification_type": "inbox", "share": False}, RES_USERS)
    assert row["notification_type"] == "inbox"


def test_a_boolean_is_never_flipped_to_satisfy_a_rule():
    # Making the user internal would satisfy the constraint and reclassify the record.
    row, _ = _conform({"notification_type": "inbox", "share": True}, RES_USERS)
    assert row["share"] is True


def test_a_rule_that_would_need_a_value_invented_is_declined():
    # `... OR key IS NOT NULL` - there is no derivable key.
    rule = parse_check("c", IR_UI_VIEW)
    assert rule is None or not any(a.assignment for a in rule.atoms)


@pytest.mark.parametrize("definition", [IR_RULE, RES_PARTNER, MAIL_NOTIFICATION, EITHER_OR])
def test_expressions_that_are_not_plain_disjunctions_are_not_parsed(definition):
    assert parse_check("c", definition) is None


def test_a_column_the_row_does_not_carry_makes_the_rule_unjudgeable():
    # The column takes the table's own default, which is not knowable here. Repairing
    # on a guess could break a row that would have been fine.
    row, repaired = _conform({"channel_type": "chat"}, MAIL_CHANNEL)
    assert repaired == []
    assert "group_public_id" not in row


def test_a_null_never_looks_like_a_violation():
    # NULL = 'channel' is NULL, which a CHECK treats as satisfied.
    row, repaired = _conform({"channel_type": None, "group_public_id": None}, MAIL_CHANNEL)
    assert repaired == []


class FakeDb:
    def __init__(self, rows):
        self._rows = rows

    async def fetch(self, query, *args):
        return self._rows


@pytest.mark.asyncio
async def test_only_actionable_rules_are_collected_from_the_database():
    rules = await fetch_check_rules(
        FakeDb([
            {"conname": "mail_channel_group_public_id_check", "def": MAIL_CHANNEL},
            {"conname": "ir_ui_view_qweb_required_key", "def": IR_UI_VIEW},
            {"conname": "ir_rule_no_access_rights", "def": IR_RULE},
        ]),
        "mail_channel",
    )
    assert [r.name for r in rules] == ["mail_channel_group_public_id_check"]


NO_SPACES = "CHECK (((name)::text !~~ '% %'::text))"


# v13 forbade spaces in an external id's name: it is referenced as `module.name`, so a
# space breaks the reference. The constraint names no replacement value, but the value
# it objects to is still the value to keep - minus the character it forbids. Applies to
# any table with such a constraint, not to ir_model_data by name.


def test_a_space_is_removed_from_the_value_the_rule_forbids():
    row, repaired = _conform({"name": "state_mx_q roo"}, NO_SPACES, "nospaces")
    assert row["name"] == "state_mx_qroo"
    assert repaired == ["nospaces"]


def test_a_leading_space_is_removed_too():
    row, _ = _conform({"name": " access_faturaqui_series"}, NO_SPACES)
    assert row["name"] == "access_faturaqui_series"


def test_a_value_with_no_space_is_untouched():
    row, repaired = _conform({"name": "access_faturaqui_series"}, NO_SPACES)
    assert row["name"] == "access_faturaqui_series"
    assert repaired == []


def test_a_null_is_not_a_violation_of_a_nospaces_rule():
    row, repaired = _conform({"name": None}, NO_SPACES)
    assert row["name"] is None
    assert repaired == []


def test_the_rule_is_read_from_any_column_of_any_table():
    rule = parse_check("c", "CHECK ((code NOT LIKE '% %'))")
    assert rule.atoms[0].column == "code"
    row, _ = conform_row({"code": "a b c"}, [rule])
    assert row["code"] == "abc"


def test_a_single_atom_check_with_no_derivable_repair_is_still_declined():
    # `CHECK (amount > 0)` states a condition and no way to reach it.
    assert parse_check("c", "CHECK ((amount > (0)::numeric))") is None
