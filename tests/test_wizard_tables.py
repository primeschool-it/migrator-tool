"""Wizard tables are recognised from Odoo's catalog (ir_model.transient), not by name."""

import asyncio

from src.services.system_tables import wizard_tables


class FakeDb:
    async def fetch(self, query, *args):
        if "FROM ir_model WHERE transient" in query:
            return [{"t": "account_merge_wizard", "model": "account.merge.wizard"}]
        if "relation_table" in query:
            return [{"t": "account_account_account_merge_wizard_rel",
                     "wizard": "account.merge.wizard"}]
        return []


def test_wizard_and_its_link_table_are_both_reported():
    found = asyncio.run(wizard_tables(FakeDb()))
    assert set(found) == {"account_merge_wizard", "account_account_account_merge_wizard_rel"}
    assert "transient" in found["account_merge_wizard"]
    assert "account.merge.wizard" in found["account_account_account_merge_wizard_rel"]
