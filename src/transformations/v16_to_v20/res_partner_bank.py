"""res_partner_bank: v16.0 -> v20.0

Renamed in Odoo 20 (not mapped by name, so the account number arrived empty - and
account_number is NOT NULL):

  acc_number            -> account_number            (required)
  acc_holder_name       -> holder_name               (else the holder's name, as Odoo's
                                                       `_compute_account_holder_name`)
  sanitized_acc_number  -> sanitized_account_number  (recomputed the v20 way:
                                                       `re.sub(r'\\W+', '', n).upper()`)

`res_bank` no longer exists in v20: the bank's details live on the account. From the
v16 bank (`bank_id`): name -> bank_name, bic -> bank_bic, street, street2, zip, city,
state -> state_id (a source state id, translated by country + code).

Two fields new in Odoo 20, both computed in Python (odoo/addons/base/models/
res_partner_bank.py), the second required:

  country_id         = the holder's country, else the company's country
                       (`_compute_country_id`)
  clearing_label_id  = the clearing label of that country ("Routing Number" for the
                       US, "Sort Code" for the UK, "BSB" for Australia...), else the
                       label without a country, `base.clearing_label_all`
                       (`_compute_clearing_label_id`)

A fixed default would give every account the generic label. country_id is written as
a source country id (translated like any link); clearing_label_id is chosen among the
target's labels, so it is a target id (`target_id_fields`).
"""

import re

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation


@register_transformation
class ResPartnerBankTransformation(BaseTransformation):
    source_version = "16.0"
    target_version = "20.0"
    table_name = "res_partner_bank"
    target_id_fields = frozenset({"clearing_label_id"})

    def __init__(self):
        self.partner_country, self.company_country = {}, {}
        self.country_map, self.labels, self.default_label = {}, {}, None
        self.banks, self.partner_name = {}, {}

    async def prefetch(self, source_db, target_db) -> None:
        from src.services.migration_service import _id_translation

        self.partner_country, self.partner_name = {}, {}
        for r in await source_db.fetch("SELECT id, country_id, name FROM res_partner"):
            self.partner_country[r["id"]], self.partner_name[r["id"]] = r["country_id"], r["name"]
        try:
            self.banks = {r["id"]: dict(r) for r in await source_db.fetch(
                "SELECT id, name, bic, street, street2, zip, city, state FROM res_bank")}
        except Exception:  # noqa: BLE001 - no res_bank in this source: nothing to copy
            self.banks = {}
        self.company_country = {r["id"]: r["country_id"] for r in await source_db.fetch(
            "SELECT c.id, p.country_id FROM res_company c JOIN res_partner p ON p.id = c.partner_id")}
        self.country_map = await _id_translation(source_db, target_db, "res_country")
        for r in await target_db.fetch("SELECT id, country_id FROM clearing_label ORDER BY id"):
            if r["country_id"] is None:
                self.default_label = self.default_label or r["id"]
            else:
                self.labels.setdefault(r["country_id"], r["id"])
        if self.default_label is None:
            raise RuntimeError(
                "res_partner_bank: the target has no clearing label without a country "
                "(base.clearing_label_all) - every bank account needs one.")

    def country_id(self, row: dict):
        if row.get("country_id"):
            return row["country_id"]
        return (self.partner_country.get(row.get("partner_id"))
                or self.company_country.get(row.get("company_id")))

    def clearing_label_id(self, row: dict):
        if row.get("clearing_label_id"):
            return row["clearing_label_id"]
        target_country = self.country_map.get(row.get("country_id"))
        return self.labels.get(target_country, self.default_label)

    def _bank(self, row, key):
        return (self.banks.get(row.get("bank_id")) or {}).get(key)

    def get_field_transformations(self):
        def renamed(new, old):
            return FieldTransformation(
                target_field=new, source_fields=[old],
                transform_fn=lambda row: row.get(new) or row.get(old),
                description=f"v16 {old} -> v20 {new}")

        def from_bank(new, key):
            return FieldTransformation(
                target_field=new, source_fields=["bank_id"],
                transform_fn=lambda row: row.get(new) or self._bank(row, key),
                description=f"v16 res_bank.{key} -> v20 res_partner_bank.{new}")

        # country_id first: the label is chosen from it; account_number before its
        # sanitized form.
        return {
            "account_number": renamed("account_number", "acc_number"),
            "sanitized_account_number": FieldTransformation(
                target_field="sanitized_account_number", source_fields=["acc_number"],
                transform_fn=lambda row: re.sub(r"\W+", "", row["account_number"]).upper()
                if row.get("account_number") else None,
                description="v20 sanitized_account_number from account_number"),
            "holder_name": FieldTransformation(
                target_field="holder_name", source_fields=["acc_holder_name", "partner_id"],
                transform_fn=lambda row: row.get("holder_name") or row.get("acc_holder_name")
                or self.partner_name.get(row.get("partner_id")),
                description="v16 acc_holder_name, else the holder's name"),
            "bank_name": from_bank("bank_name", "name"),
            "bank_bic": from_bank("bank_bic", "bic"),
            "street": from_bank("street", "street"),
            "street2": from_bank("street2", "street2"),
            "zip": from_bank("zip", "zip"),
            "city": from_bank("city", "city"),
            "state_id": from_bank("state_id", "state"),
            "country_id": FieldTransformation(
                target_field="country_id", source_fields=["partner_id", "company_id"],
                transform_fn=self.country_id,
                description="v20 country_id: the holder's country, else the company's"),
            "clearing_label_id": FieldTransformation(
                target_field="clearing_label_id", source_fields=["partner_id", "company_id"],
                transform_fn=self.clearing_label_id,
                description="v20 clearing_label_id: the label of that country, else the generic one"),
        }
