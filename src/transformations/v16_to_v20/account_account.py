"""account_account: v16.0 -> v20.0

What changed (read from both catalogs, 2026-12-02):

  v16                              v20
  code         (char)              code is no longer stored. code_store (jsonb) holds one
  company_id   (many2one)          code per company: {"<company id>": "101000"}
                                   company_id is gone; company_ids (many2many) lives in
                                   account_account_res_company_rel (account, company)
  deprecated   (bool)              active (bool) - the opposite
  name         (char)              name (jsonb per language) - handled by pg_coerce
  account_type                     same values; v20 adds equity_retained, expense_other
  group_id, root_id, internal_group, include_initial_balance, is_off_balance
                                   gone (computed in v20) - left out automatically

So one v16 account (code 101000, company 1) becomes, in v20:
  code_store = {"<t>": "101000"}   where t is company 1 translated to the target
  a row (account, t) in account_account_res_company_rel
  active = not deprecated

Matching: v20 has no unique key on accounts (code uniqueness is a Python check), so
this supplies the criteria - code_store, compared entry by entry (see
migration_service._match_keys): a source {"t": "101000"} matches the target account
whose code_store holds that entry, even if it is shared with other companies.

Never merges accounts across companies: v16 has one row per company, and sharing one
v20 account between companies is a business decision, not a migration step.

A company that cannot be translated stops the table with a message (prefetch) - an
account in the wrong company is silent damage, so it is never guessed.
"""

import json

from ..base import BaseTransformation, FieldTransformation
from ..lookups import company_map
from ..registry import register_transformation

LINK_TABLE = "account_account_res_company_rel"


@register_transformation
class AccountAccountTransformation(BaseTransformation):
    source_version = "16.0"
    target_version = "20.0"
    table_name = "account_account"

    default_matching_columns = ["code_store"]

    def __init__(self):
        self.companies = {}

    async def prefetch(self, source_db, target_db) -> None:
        self.companies = await company_map(source_db, target_db)
        used = {
            r["company_id"]
            for r in await source_db.fetch("SELECT DISTINCT company_id FROM account_account")
            if r["company_id"] is not None
        }
        missing = sorted(used - set(self.companies))
        if missing:
            raise RuntimeError(
                f"account_account: source company id(s) {missing} have no company in the "
                "target yet. Migrate res_company first (the main company is recognised by "
                "its xmlid base.main_company; others are created by migrating res_company)."
            )

    # -- per row -------------------------------------------------------------------

    def code_store(self, row: dict):
        code, company = row.get("code"), row.get("company_id")
        if code is None or company is None:
            return None
        return json.dumps({str(self.companies[company]): code})

    @staticmethod
    def active(row: dict) -> bool:
        return not row.get("deprecated")

    def get_field_transformations(self):
        return {
            "code_store": FieldTransformation(
                target_field="code_store",
                source_fields=["code", "company_id"],
                transform_fn=self.code_store,
                description="v16 code + company -> v20 code_store {company: code}",
            ),
            "active": FieldTransformation(
                target_field="active",
                source_fields=["deprecated"],
                transform_fn=self.active,
                description="v16 deprecated -> v20 active (inverse)",
            ),
        }

    # -- after the rows are written ---------------------------------------------------

    async def after_migrate(self, source_db, target_db, dry_run: bool) -> list:
        """Give every migrated account its company in the link table."""
        src_company = {
            r["id"]: r["company_id"]
            for r in await source_db.fetch("SELECT id, company_id FROM account_account")
        }
        migrated = await target_db.fetch(
            "SELECT id, x_legacy_id FROM account_account WHERE x_legacy_id IS NOT NULL"
        )
        existing = {
            (r["account_account_id"], r["res_company_id"])
            for r in await target_db.fetch(
                f"SELECT account_account_id, res_company_id FROM {LINK_TABLE}"
            )
        }
        wanted = {
            (r["id"], self.companies[src_company[r["x_legacy_id"]]])
            for r in migrated
            if src_company.get(r["x_legacy_id"]) in self.companies
        }
        new = sorted(wanted - existing)
        if dry_run:
            return [
                f"{len(new)} company link(s) would be added to {LINK_TABLE} for accounts "
                "already migrated; accounts inserted by this run get theirs on the real run"
            ] if new else []
        if new:
            await target_db.executemany(
                f"INSERT INTO {LINK_TABLE} (account_account_id, res_company_id) "
                "VALUES ($1, $2) ON CONFLICT DO NOTHING",
                new,
            )
        return [f"{len(new)} company link(s) added to {LINK_TABLE}"] if new else []
