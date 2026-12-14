"""What kind of table each target table is - and therefore whether, when and how it migrates.

One classification answers three questions that used to be spread over a skip flag,
a name list and the operator's memory:

  type        migrated?  stage  what it is
  ----------  ---------  -----  -------------------------------------------------------
  system      no         -      framework furniture the template rebuilt (system_tables)
  wizard      no         -      transient model, or a link table of one
  excluded    no         -      the operator chose not to migrate it
  lookup      no         -      every source row is a record Odoo ships (same xmlid in
                                the template): countries, currencies... Never copied;
                                links to it are translated through the xmlid.
  foundation  yes        1      who and which company: partners, companies, users
  config      yes        2      the template already has rows: match them, overwrite or
                                fill them, insert what is missing (taxes, journals...)
  data        yes        3      everything else - rows only the source has
  link        yes        >= 1   many2many rows: after both sides (stage from parents)

A table's stage is raised to the stage of any table it *requires* (NOT NULL FK), so a
configuration table pointing at business data waits for it, and a stage never needs a
later one. Optional links pointing forward are kept aside and filled when their parent's
stage loads (see migration_runner).

Classified from the template's and the source's catalogs - no table names beyond the
generic foundation trio, so it works for any database and version.
"""

from typing import Dict, Iterable, List, Optional, Set, Tuple

TYPES = ("system", "wizard", "excluded", "lookup", "foundation", "config", "data", "link")
NEVER_MIGRATED = {"system", "wizard", "excluded", "lookup"}
BASE_STAGE = {"foundation": 1, "config": 2, "data": 3, "link": 1}
STAGES = {
    1: ("Foundation", "partners, companies, users - everything else points at them"),
    2: ("Configuration", "tables the template already has: matched, then overwritten or "
                         "completed; missing rows inserted"),
    3: ("Business data", "rows only the source has: moves, payments, orders, messages..."),
}

#: Odoo's identity tables. The only names here: every database has them, and every
#: other table refers to them, so they go first whatever they hold.
FOUNDATION = ("res_partner", "res_company", "res_users")

#: Columns of a table_types decision the UI explains.
TYPE_LABELS = {
    "system": "System (not migrated)",
    "wizard": "Wizard (not migrated)",
    "excluded": "Excluded (not migrated)",
    "lookup": "Lookup - template's rows used (not copied)",
    "foundation": "Foundation (stage 1)",
    "config": "Configuration (stage 2)",
    "data": "Business data (stage 3)",
    "link": "Many2many link (after both sides)",
}


def effective_type(table: str, table_type: Optional[str], skip: bool) -> str:
    """The type to act on for a mapping, classified or not.

    An unclassified table keeps the old behaviour: skipped means not migrated,
    otherwise it is data - except the foundation trio, which is always first.

    A table on the system list (`system_tables.SKIP_EXACT` / patterns) is never
    migrated, whatever type the project stored: a type saved before the table joined
    the list (ir_model_data, 2026-12-11) must not bring it back.
    """
    from src.services.system_tables import classify as classify_system

    if table_type not in NEVER_MIGRATED and classify_system(table).skip:
        return "system"
    if skip:
        return table_type if table_type in NEVER_MIGRATED else "excluded"
    if table_type in TYPES and table_type not in NEVER_MIGRATED:
        return table_type
    if table_type in NEVER_MIGRATED:
        return table_type
    return "foundation" if table in FOUNDATION else "data"


# Lines owned by a parent (required FK, ON DELETE CASCADE) whose parent matched a
# template row that has lines of its own. The template's lines already describe the
# record in the new version's terms, so for these the source's are not added:
# payment term lines doubled every matched term's schedule; the standard calendar got a
# second week of attendances. (A journal's payment method lines are not owned - journal_id
# is optional in v20 - they match on journal + method instead: matching_rules.)
# Any other owned table keeps "add" (crm_team_member: the source's members are real
# data) and the run report says when lines were added next to the template's.
MATCHED_LINES = ("add", "keep_template", "replace")
DEFAULT_MATCHED_LINES = {
    "account_payment_term_line": "keep_template",
    "resource_calendar_attendance": "keep_template",
    "account_reconcile_model_line": "keep_template",
}


def default_matched_lines(table: str) -> str:
    return DEFAULT_MATCHED_LINES.get(table, "add")


# Matched rows fall in two kinds: the source's values win (overwrite - partners, journals,
# taxes: the client's data), or the target's configuration stays and the row only gets
# its x_legacy_id stamp (keep_target). These tables are of the second kind whatever their
# type: their meaning is defined by the new version, and v16 values written into v20
# columns of the same name mean something else.
#   uom_uom    - v16 `factor` is "reference units per me", v20 `factor` the opposite, and
#                v20 `relative_factor` has no v16 column: overwriting made Dozens = 1 Unit.
#   res_groups - Odoo 20 redesigned groups (privileges); v16 implied groups and names
#                would be written over the new set.
#   ir_cron    - jobs belong to the installed modules' code; v16 intervals, models and
#                code references are not the new version's.
# Records only the source has are still inserted (client-made units are converted by the
# version knowledge: v16_to_v20/uom_uom.py).
DEFAULT_ON_MATCH = {
    "uom_uom": "keep_target",
    "res_groups": "keep_target",
    "ir_cron": "keep_target",
}


def default_on_match(table_type: str, table: Optional[str] = None) -> str:
    if table in DEFAULT_ON_MATCH:
        return DEFAULT_ON_MATCH[table]
    return "keep_target" if table_type == "lookup" else "overwrite"


def decide(
    table: str,
    *,
    has_source: bool,
    is_link: bool,
    system_reason: Optional[str],
    wizard_reason: Optional[str],
    template_has_rows: bool,
    source_rows: Optional[int],
    source_rows_shipped: Optional[int],
) -> Tuple[str, str]:
    """(type, reason) for one non-link-resolved table. Pure - see classify_tables.

    source_rows_shipped: source rows whose xmlid (not __export__/__import__) also
    exists in the template - records a module ships, recognisable in both.
    """
    if wizard_reason:
        return "wizard", wizard_reason
    if system_reason:
        return "system", system_reason
    if not has_source:
        return "excluded", "no source table mapped"
    if is_link:
        return "link", "many2many rows - migrated after both of its tables"
    if table in FOUNDATION:
        return "foundation", "identity table: everything else points at it"
    if (
        template_has_rows and source_rows
        and source_rows_shipped is not None and source_rows_shipped >= source_rows
    ):
        return "lookup", (
            f"all {source_rows} source row(s) are records Odoo ships, already in the "
            "template under the same xmlid - linked to, not copied"
        )
    if template_has_rows:
        return "config", "the template already has rows: match, then update or insert"
    return "data", "rows only the source has"


def resolve_links(
    types: Dict[str, Tuple[str, str]], link_parents: Dict[str, Iterable[str]]
) -> Dict[str, Tuple[str, str]]:
    """A link table between tables that are not migrated is not migrated either
    (ir_ui_menu_group_rel: both sides are the template's)."""
    out = dict(types)
    for table, parents in link_parents.items():
        if out.get(table, ("",))[0] != "link":
            continue
        parents = [p for p in parents if p != table]
        migrated = [
            p for p in parents
            if out.get(p, ("data",))[0] not in NEVER_MIGRATED
        ]
        if parents and not migrated:
            out[table] = ("system", "links tables that are not migrated ("
                          + ", ".join(sorted(parents)) + ")")
    return out


def plan_stages(types: Dict[str, str], fks) -> Tuple[Dict[str, int], List[str]]:
    """({table: stage}, load order) for every migrated table.

    `fks` are fk_graph.ForeignKey items. A table's stage is at least that of every
    migrated table it requires, so a stage never waits for a later one.
    """
    from src.services.fk_graph import migration_order

    migrated = {t for t, ty in types.items() if ty in BASE_STAGE}
    order, _cycles = migration_order(fks, tables=migrated)
    order = [t for t in order if t in migrated]
    stage = {t: BASE_STAGE[types[t]] for t in migrated}
    required: Dict[str, Set[str]] = {}
    for fk in fks:
        if (fk.child_table in migrated and fk.parent_table in migrated
                and fk.child_table != fk.parent_table and getattr(fk, "is_required", True)):
            required.setdefault(fk.child_table, set()).add(fk.parent_table)
    for t in order:  # parents before children, so one pass settles it
        for p in required.get(t, ()):
            stage[t] = max(stage[t], stage[p])
    # The load order, one stage at a time. Within a stage, optional FKs order too
    # (fk_graph: a parent loaded first is translated in time for matching); tables of
    # other stages are left out, since they are loaded already or come later anyway.
    # Ordered globally, account_tax waited on a chain through res_company (stage 1)
    # and account_move (stage 3) and loaded after its own repartition lines.
    order = []
    for n in sorted(set(stage.values())):
        part, _cycles = migration_order(fks, tables={t for t in migrated if stage[t] == n})
        order += [t for t in part if t in migrated]
    return stage, order


async def classify_tables(
    tables: Dict[str, Optional[str]],
    source_db,
    template_db,
) -> Dict[str, Tuple[str, str]]:
    """{target table: (type, reason)} for {target table: source table or None}.

    Reads the template (what a fresh target holds) and the source. Use the template,
    not the target: after stage 1 the target has rows everywhere it migrated.
    """
    from src.services.migration_service import _link_columns
    from src.services.system_tables import classify as classify_system
    from src.services.system_tables import wizard_tables

    try:
        wizards = await wizard_tables(template_db)
    except Exception:  # noqa: BLE001 - not an Odoo catalog: no wizards to find
        wizards = {}

    with_id = {
        r["table_name"] for r in await template_db.fetch(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'id'"
        )
    }

    # Which tables the template already fills. EXISTS per table: exact and cheap,
    # where pg_class estimates are -1 on a never-analysed copy.
    template_has_rows: Dict[str, bool] = {}
    for t in tables:
        try:
            template_has_rows[t] = bool(
                await template_db.fetchval(f'SELECT EXISTS (SELECT 1 FROM "{t}")')
            )
        except Exception:  # noqa: BLE001 - table missing in the template
            template_has_rows[t] = False

    shipped = await _shipped_counts(source_db, template_db)

    out: Dict[str, Tuple[str, str]] = {}
    link_parents: Dict[str, List[str]] = {}
    for t, src in tables.items():
        sys_v = classify_system(t)
        is_link = t not in with_id
        source_rows = shipped_rows = None
        if (src and not is_link and template_has_rows.get(t) and src in shipped
                and t not in FOUNDATION and not sys_v.skip and t not in wizards):
            try:
                source_rows = await source_db.fetchval(f'SELECT COUNT(*) FROM "{src}"')
                if source_rows and source_rows <= 100_000:
                    # Ids of rows that exist: ir_model_data keeps xmlids of deleted rows.
                    ids = {r["id"] for r in await source_db.fetch(f'SELECT id FROM "{src}"')}
                    shipped_rows = len(ids & shipped[src])
            except Exception:  # noqa: BLE001
                source_rows = shipped_rows = None
        out[t] = decide(
            t,
            has_source=bool(src),
            is_link=is_link,
            system_reason=sys_v.reason if sys_v.skip else None,
            wizard_reason=wizards.get(t),
            template_has_rows=template_has_rows.get(t, False),
            source_rows=source_rows,
            source_rows_shipped=shipped_rows,
        )
        if out[t][0] == "link":
            try:
                link_parents[t] = list((await _link_columns(template_db, t)).values())
            except Exception:  # noqa: BLE001
                link_parents[t] = []
    return resolve_links(out, link_parents)


async def _shipped_counts(source_db, template_db) -> Dict[str, Set[int]]:
    """{source table: source ids whose xmlid also exists in the template}."""
    query = """
        SELECT translate(model, '.', '_') AS t, res_id, module || '.' || name AS xmlid
        FROM ir_model_data
        WHERE res_id IS NOT NULL AND module NOT IN ('__export__', '__import__')
    """
    try:
        src = await source_db.fetch(query)
        tpl = await template_db.fetch(query)
    except Exception:  # noqa: BLE001 - no ir_model_data: nothing is "shipped"
        return {}
    known: Dict[str, Set[str]] = {}
    for r in tpl:
        known.setdefault(r["t"], set()).add(r["xmlid"])
    ids: Dict[str, Set[int]] = {}
    for r in src:
        if r["xmlid"] in known.get(r["t"], ()):
            ids.setdefault(r["t"], set()).add(r["res_id"])
    return ids
