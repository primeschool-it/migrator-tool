"""Which tables are Odoo's own furniture, and which hold the client's data.

The target is a *fresh, correctly-versioned Odoo* (the template), so every table the
framework builds for itself is already present and already correct there: the view
registry, the module list, the action definitions, the test fixtures, the transient
wizards. Copying the source's versions of those over the template's is at best a no-op
and at worst destructive - v12 view arch or module rows written into a v16 database
describe a system that does not exist.

What must migrate is what the *client* typed: partners, users, companies, mail, and
the business modules' own tables.

Three rules, in priority order:

1. `KEEP_ALWAYS` wins over everything. These look like framework tables and are not -
   `ir_attachment` holds the client's files, `ir_property` their per-company defaults,
   `ir_sequence` their invoice numbering. Skipping any of them loses real data.
2. `SKIP_EXACT` - named tables, each with the reason it carries nothing worth moving.
3. `SKIP_PATTERNS` - families too large to enumerate (test fixtures, wizards).

Anything not matched is left alone. The default is *migrate*, because a table wrongly
skipped is silent data loss while a table wrongly migrated is visible and fixable.
"""

import re
from typing import Dict, List, NamedTuple

# ---------------------------------------------------------------------------
# 1. Never auto-skip these, whatever the patterns below say.
# ---------------------------------------------------------------------------
KEEP_ALWAYS: Dict[str, str] = {
    "ir_attachment": "the client's files and images live here",
    "ir_property": "per-company field defaults (accounts, pricelists) set by the client",
    "ir_sequence": "invoice/order numbering state - resetting it re-issues numbers",
    "ir_sequence_date_range": "the per-period counters behind ir_sequence",
    "ir_default": "user- and company-level field defaults set in the UI",
    "ir_filters": "saved filters the client created",
    "ir_config_parameter": "system parameters, including client-set ones",
    "ir_mail_server": "outgoing mail servers the client configured",
    "ir_cron": "schedules may carry client-tuned intervals - review rather than assume",
    "res_users_settings": "per-user preferences",
    "res_currency_rate": "the client's own rate history",
}

# ---------------------------------------------------------------------------
# 2. Named tables that Odoo rebuilds for itself on install/upgrade.
# ---------------------------------------------------------------------------
SKIP_EXACT: Dict[str, str] = {
    # -- registry: rebuilt from the code of the *target* version --------------
    "ir_model": "model registry, rebuilt from the target's installed code",
    "ir_model_fields": "field registry, rebuilt from the target's installed code",
    "ir_model_fields_selection": "selection values, rebuilt from code",
    "ir_model_fields_group_rel": "field-level ACL, rebuilt from code",
    "ir_model_relation": "m2m relation registry, rebuilt from code",
    "ir_model_constraint": "SQL constraint registry, rebuilt from code",
    "ir_model_access": "model ACLs, shipped by the target's modules",
    "ir_rule": "record rules, shipped by the target's modules",
    "rule_group_rel": "record-rule/group links, shipped with the rules",
    "ir_asset": "asset bundle declarations, rebuilt from code",
    # Copied as a table, every res_id kept the source's record number: xmlids pointed at
    # other records (tax group "15%" -> "Tax 0%"), and matching then trusted them. The
    # target keeps its own; matching reads the source's from the source. xmlids of
    # migrated records (__export__ ones used by imports) are an open item, ISSUES.md §1.
    "ir_model_data": "XML-id map; the target keeps its own, the source's are read for matching",
    "ir_actions_todo": "one-off configuration steps, meaningless after install",
    "ir_server_object_lines": "server-action field lines, shipped with the actions",
    "rel_server_actions": "server-action links, shipped with the actions",
    "ir_exports": "saved export column lists - UI convenience, not business data",
    "ir_exports_line": "columns of the saved exports above",
    "ir_logging": "log rows written by the old server",
    "ir_profile": "profiler captures from the old server",
    "ir_ui_view_custom": "per-user view customisations against v12 view ids",
    "rel_modules_langexport": "scratch table for the language-export wizard",
    # -- module registry ------------------------------------------------------
    "ir_module_module": "installed-module list; the target's own list is the true one",
    "ir_module_module_dependency": "module dependency graph, rebuilt on install",
    "ir_module_module_exclusion": "module exclusion graph, rebuilt on install",
    "ir_module_category": "module categories, shipped by Odoo",
    # -- shipped reference data ----------------------------------------------
    "res_lang": "languages shipped by Odoo; install them in the target instead",
    "res_lang_install_rel": "language-install links, shipped",
    "res_country": "country list shipped by Odoo",
    "res_country_group": "country groups shipped by Odoo",
    "res_country_res_country_group_rel": "country/group links, shipped",
    "res_country_state": "states shipped by Odoo (re-check if the client added any)",
    "res_currency": "currency list shipped by Odoo (rates are kept - see KEEP_ALWAYS)",
    "res_partner_title": "titles shipped by Odoo",
    "res_partner_industry": "industries shipped by Odoo",
    "decimal_precision": "precision settings shipped by the target's modules",
    "report_layout": "report layouts shipped by Odoo",
    "report_paperformat": "paper formats shipped by Odoo",
    "mail_ice_server": "ICE servers for RTC, infrastructure config",
    "mail_shortcode": "canned shortcodes shipped by Odoo",
    # -- runtime / ephemeral --------------------------------------------------
    "bus_bus": "in-flight notification bus, discarded on restart",
    "bus_presence": "who is currently online",
    "web_tour_tour": "which onboarding tours a user has dismissed",
    "res_users_log": "login timestamps",
    "mail_link_preview": "cached link previews, regenerated on demand",
    "mail_message_schedule": "queued notification timing, transient",
    "ir_cron_trigger": "one-shot cron triggers waiting to fire",
    "ir_demo": "demo-data flag",
    "ir_demo_failure": "demo-data install failures",
    # -- config wizards that persist a row but mean nothing after the fact ----
    "res_config": "configuration wizard base",
    "res_config_installer": "configuration wizard base",
    "res_config_settings": "settings wizard; a row here is a snapshot, not state",
    "base_import_import": "file-import scratch records",
    "base_import_mapping": "remembered import column mappings - convenience only",
    "base_document_layout": "document-layout wizard",
    "base_module_install_request": "module install wizard",
    "base_module_install_review": "module install wizard",
    "base_module_uninstall": "module uninstall wizard",
    "base_module_update": "module update wizard",
    "base_module_upgrade": "module upgrade wizard",
    "base_language_export": "language export wizard",
    "base_language_import": "language import wizard",
    "base_language_install": "language install wizard",
    "base_partner_merge_line": "partner-merge wizard working set",
    "wizard_ir_model_menu_create": "menu-creation wizard",
    "res_users_identitycheck": "password re-entry challenge, transient",
    "res_users_deletion": "queued account deletions",
    "mail_blacklist_remove": "blacklist-removal wizard",
    "phone_blacklist_remove": "blacklist-removal wizard",
    "mail_resend_message": "mail-resend wizard",
    "mail_resend_partner": "mail-resend wizard",
    "mail_notification_mail_resend_message_rel": "links into the mail-resend wizard",
    "mail_template_preview": "template preview wizard",
    "mail_template_reset": "template reset wizard",
    "mail_template_mail_template_reset_rel": "template reset wizard links",
    "privacy_lookup_wizard": "GDPR lookup wizard",
    "privacy_lookup_wizard_line": "GDPR lookup wizard lines",
    "reset_view_arch_wizard": "view reset wizard",
}

# ---------------------------------------------------------------------------
# 3. Families. Kept deliberately narrow - a loose `^ir_` would eat ir_attachment.
# ---------------------------------------------------------------------------
SKIP_PATTERNS: List[tuple] = [
    (re.compile(r"^base_import_tests_models"), "Odoo's own import test fixtures"),
    (re.compile(r"^web_editor_converter_test"), "Odoo's own editor test fixtures"),
    (re.compile(r"_wizard($|_)"), "transient wizard - holds no durable data"),
    (re.compile(r"^ir_act($|_)"), "action definitions, shipped by the target's modules"),
    (re.compile(r"^ir_actions($|_)"), "action definitions, shipped by the target's modules"),
    (re.compile(r"^ir_ui_(view|menu)($|_)"), "views and menus, rebuilt from the target's code"),
    (re.compile(r"^change_password_"), "password-change wizard"),
    (re.compile(r"^portal_(share|wizard)($|_)"), "portal invite/share wizard"),
    (re.compile(r"^mail_compose_message($|_)"), "the compose-mail wizard"),
    (re.compile(r"^base_partner_merge_automatic_wizard"), "partner-merge wizard"),
]


class Verdict(NamedTuple):
    table: str
    skip: bool
    reason: str


def classify(table: str) -> Verdict:
    """Decide whether `table` is Odoo furniture. Unknown tables are kept."""
    if table in KEEP_ALWAYS:
        return Verdict(table, False, f"kept: {KEEP_ALWAYS[table]}")
    if table in SKIP_EXACT:
        return Verdict(table, True, SKIP_EXACT[table])
    for pattern, reason in SKIP_PATTERNS:
        if pattern.search(table):
            return Verdict(table, True, reason)
    return Verdict(table, False, "not recognised as a system table")


def classify_all(tables: List[str]) -> List[Verdict]:
    """Classify every name, returning only the ones that should be skipped."""
    return [v for v in (classify(t) for t in tables) if v.skip]


async def wizard_tables(db) -> Dict[str, str]:
    """Wizard tables of an Odoo database, read from its own catalog: {table: reason}.

    A wizard is a TransientModel (`ir_model.transient = true`): temporary pop-up records
    Odoo deletes by itself. Its table - and every many-to-many link table with a wizard
    on either side (account_account_account_merge_wizard_rel) - holds nothing worth
    migrating. Read from the database rather than matched by name, so it covers every
    module, custom ones included, in every version.

    A link table also used by a field between two *real* models is not reported: it
    holds real data whichever field declared it first.
    """
    out: Dict[str, str] = {}
    for r in await db.fetch(
        "SELECT translate(model, '.', '_') AS t, model FROM ir_model WHERE transient"
    ):
        out[r["t"]] = (
            f"wizard: {r['model']} is a transient model (temporary pop-up records "
            "Odoo deletes itself)"
        )
    for r in await db.fetch(
        """
        SELECT DISTINCT f.relation_table AS t,
               CASE WHEN ma.transient THEN ma.model ELSE mb.model END AS wizard
        FROM ir_model_fields f
        JOIN ir_model ma ON ma.model = f.model
        JOIN ir_model mb ON mb.model = f.relation
        WHERE f.ttype = 'many2many' AND coalesce(f.relation_table, '') <> ''
          AND (ma.transient OR mb.transient)
          AND NOT EXISTS (
              SELECT 1 FROM ir_model_fields g
              JOIN ir_model ga ON ga.model = g.model
              JOIN ir_model gb ON gb.model = g.relation
              WHERE g.ttype = 'many2many' AND g.relation_table = f.relation_table
                AND NOT ga.transient AND NOT gb.transient
          )
        """
    ):
        out.setdefault(r["t"], f"link table of the wizard {r['wizard']}")
    return out
