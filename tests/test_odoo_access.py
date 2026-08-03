"""Turning "RPC call on X is not allowed" into steps the operator can follow."""

import pytest

from src.services.odoo_access import diagnose, guidance, is_rpc_refusal


class FakeOdooDb:
    """Stands in for the Odoo database the RPC call was aimed at."""

    def __init__(self, module_state=None, group_id=None, members=()):
        self._module_state = module_state
        self._group_id = group_id
        self._members = set(members)

    async def fetchrow(self, sql, *args):
        if "ir_module_module" in sql:
            return {"state": self._module_state} if self._module_state else None
        if "ir_model_data" in sql:
            return {"res_id": self._group_id} if self._group_id else None
        if "res_groups_users_rel" in sql:
            login = args[0]
            return {"1": 1} if login in self._members else None
        return None


def test_recognises_the_refusal_for_any_model():
    assert is_rpc_refusal("<Fault 2: 'RPC call on res.partner is not allowed'>")
    assert is_rpc_refusal("RPC call on mail.activity.type is not allowed")
    assert not is_rpc_refusal("Connection refused")
    assert not is_rpc_refusal("")


def test_guidance_names_the_model_that_was_refused():
    g = guidance("<Fault 2: 'RPC call on res.partner is not allowed'>")
    assert g["blocked"] is True
    assert g["model"] == "res.partner"


@pytest.mark.asyncio
async def test_module_absent_says_something_else_is_gating_it():
    report = await diagnose(FakeOdooDb(module_state=None), "admin")
    assert report["module_state"] is None
    assert "not present" in report["steps"][0]
    # And it must still tell the operator defaults work without RPC.
    assert any("source" in s for s in report["steps"])


@pytest.mark.asyncio
async def test_module_uninstalled_explains_the_process_wide_patch():
    # The case that is genuinely confusing: uninstalled here, still enforced,
    # and the group does not exist so nobody can ever pass.
    report = await diagnose(FakeOdooDb(module_state="uninstalled"), "admin")
    assert report["module_state"] == "uninstalled"
    assert any("Install" in s for s in report["steps"])
    assert any("every database that server hosts" in s or "still gated" in s
               for s in report["steps"])


@pytest.mark.asyncio
async def test_installed_but_user_not_in_group_gives_the_exact_click_path():
    report = await diagnose(
        FakeOdooDb(module_state="installed", group_id=42, members=()), "admin"
    )
    assert report["group_exists"] is True
    assert report["user_in_group"] is False
    assert any("Settings" in s and "admin" in s for s in report["steps"])


@pytest.mark.asyncio
async def test_user_already_in_group_points_at_per_model_configuration():
    report = await diagnose(
        FakeOdooDb(module_state="installed", group_id=42, members=("admin",)), "admin"
    )
    assert report["user_in_group"] is True
    assert "per model" in report["steps"][0]


@pytest.mark.asyncio
async def test_group_missing_after_install_says_upgrade():
    report = await diagnose(FakeOdooDb(module_state="installed", group_id=None), "admin")
    assert report["group_exists"] is False
    assert any("Upgrade" in s for s in report["steps"])


@pytest.mark.asyncio
async def test_an_unreadable_database_does_not_raise():
    class Broken:
        async def fetchrow(self, sql, *args):
            raise RuntimeError("permission denied")

    report = await diagnose(Broken(), "admin")
    assert "error" in report
    assert report["steps"], "must still tell the operator what to do"
