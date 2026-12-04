"""account_reconcile_model: v16.0 -> v20.0

Odoo redesigned reconciliation models after 16, and the *meaning* of the values
changed, so neither a default nor a related path can express it:

  v16 rule_type: invoice_matching | writeoff_suggestion | writeoff_button
  v20 rule_type: matching_rule    | reco_model

  v16 auto_reconcile (bool)  ->  v20 trigger: manual | auto_reconcile (required)

Copied as-is, rule_type would land in v20 with values Odoo 20 does not know (Postgres
does not check selection values), and trigger would fail NOT NULL.

Mapping:
  invoice_matching            -> matching_rule   (matches transactions to invoices/bills)
  writeoff_suggestion/button  -> reco_model      (writes off a difference)
  trigger = auto_reconcile when the v16 model reconciled automatically, else manual.
  A writeoff_button model is applied by hand by definition, so it is always manual.
  Anything whose meaning cannot be determined gets the stored fallbacks below
  (trigger manual, rule_type reco_model) instead of failing or being guessed.

v20's own compute (`_compute_trigger`) would set every matching_rule to auto_reconcile;
we keep the source's explicit choice instead - the operator turned automation off for a
reason, and silently turning it on would reconcile bank lines nobody asked to reconcile.
"""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation

RULE_TYPE_V16_TO_V20 = {
    "invoice_matching": "matching_rule",
    "writeoff_suggestion": "reco_model",
    "writeoff_button": "reco_model",
}

# Fallbacks: used only when the source's meaning cannot be determined (an unknown or
# custom rule_type, a missing auto_reconcile). Both are the safe choice, decided once
# here for every 16->20 migration rather than per project:
#  - trigger: manual. Nothing is reconciled automatically that the operator did not
#    clearly ask for; turning it on by guess would reconcile bank lines unasked.
#  - rule_type: reco_model, Odoo 20's own field default.
TRIGGER_FALLBACK = "manual"
RULE_TYPE_FALLBACK = "reco_model"

# v16 rule types whose auto_reconcile flag means "reconcile automatically" in v20.
# writeoff_button is applied by hand by definition, so it is not here.
AUTOMATABLE_V16 = {"invoice_matching", "writeoff_suggestion"}


def map_rule_type(row: dict) -> str:
    value = row.get("rule_type")
    if value in RULE_TYPE_V16_TO_V20.values():
        return value  # already a v20 value (re-run on transformed data)
    return RULE_TYPE_V16_TO_V20.get(value, RULE_TYPE_FALLBACK)


def compute_trigger(row: dict) -> str:
    # Precise where the meaning is known; the stored fallback everywhere else.
    if row.get("rule_type") in AUTOMATABLE_V16 and row.get("auto_reconcile") is True:
        return "auto_reconcile"
    return TRIGGER_FALLBACK


@register_transformation
class AccountReconcileModelTransformation(BaseTransformation):
    source_version = "16.0"
    target_version = "20.0"
    table_name = "account_reconcile_model"

    def get_field_transformations(self):
        # Order matters: trigger reads the *v16* rule_type, so it is computed first.
        return {
            "trigger": FieldTransformation(
                target_field="trigger",
                source_fields=["auto_reconcile", "rule_type"],
                transform_fn=compute_trigger,
                description="v16 auto_reconcile -> v20 trigger (manual / auto_reconcile)",
            ),
            "rule_type": FieldTransformation(
                target_field="rule_type",
                source_fields=["rule_type"],
                transform_fn=map_rule_type,
                description="v16 rule_type values -> v20 matching_rule / reco_model",
            ),
        }
