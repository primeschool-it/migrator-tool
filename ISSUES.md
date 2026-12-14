# Open issues — what the tool does not handle yet

Recorded 2026-12-02 from a review of the code (searches over `src/` and `defaults_library/`,
not a full read) plus Odoo knowledge of the 12 → 16 changes. **Each entry is a lead to confirm
against the code and a real run before you build on it.** When one is fixed, move it to
"Fixed" in `CLAUDE.md` › Traps, add a `WORKLOG.md` entry, and delete it here.

Ordered by how much damage it does silently. "Silently" is what counts: an error you can
see gets fixed, a wrong reference ships to the client.

Everything here follows the rule in `CLAUDE.md` › Working here: fix the mechanism, not the
database in front of you. Each section says which of the three layers the fix belongs in:

| Layer | Where | For |
|---|---|---|
| Mechanism | `src/services/` | how Odoo works in every version |
| Version knowledge | `src/transformations/<pair>/` | what changed between two versions |
| Operator decision | rules / defaults, exported in the knowledge-base bundle | a choice about one table or column |

---

## 1. Polymorphic references are not remapped — *mechanism*

`fk_graph` / `FKRemapper` only see real foreign keys from `pg_constraint`. A large part of
Odoo references records through a **model name plus an integer** that has no constraint:

| Table | Columns |
|---|---|
| `ir_attachment` | `res_model`, `res_id` |
| `mail_message` | `model`, `res_id` |
| `mail_followers` | `res_model`, `res_id` |
| `mail_activity` | `res_model`, `res_id` (and `res_model_id`, see 2) |
| `ir_model_data` | `model`, `res_id` |
| `rating_rating` | `res_model`, `res_id`, `parent_res_model`, `parent_res_id` |
| `ir_property` | `res_id` and `value_reference` as text: `'res.partner,42'` |
| `mail_tracking_value` | via `mail_message_id`, plus old/new `*_integer` values for many2one fields |

There is no handling of `res_id` / `res_model` / `value_reference` anywhere in `src/`. After a
migration these still hold **source** ids, so attachments and chatter hang off the wrong
record, or off nothing. Row-count verification and Verify References both pass, because
neither looks at these columns.

**Fix shape:** discover these pairs generically. Columns named `res_id`/`model`/`res_model`
are a convention, and `ir_model_fields` (ttype `many2one_reference`, `model_field`) declares
them where the ORM knows. Then rewrite `res_id` through the `{x_legacy_id → id}` map of the
table that `model` names (`res.partner` → `res_partner`). Same guard as `FKRemapper`: only
touch rows with `x_legacy_id IS NOT NULL`. Parse and rebuild `'model,id'` strings for
`ir_property`. Extend `verify_refs` to check them.

**xmlids of migrated records (added 2026-12-11).** `ir_model_data` is no longer migrated as a
table (copied raw, every `res_id` kept the source's record number and xmlids pointed at other
records). The target keeps its own xmlids; matching reads the source's from the source. Still
missing: an xmlid for each *migrated* record that had one in the source (`__export__` ids used by
imports, custom modules' data), written with `res_id` translated - same mechanism as this item.

## 2. References into tables the target already owns — *mechanism*

The broken `external_report_layout_id` found on 2026-08-03 (WORKLOG) is one instance of a
general problem. A FK into a table that is **skipped** (template-owned) keeps the source's
id, which in the target means a different record. Likely candidates: `ir_model`
(`res_model_id` columns — model ids differ between versions), `ir_ui_view`, `res_groups`,
`uom_uom`, `res_currency`, `res_lang`, `account_account_tag`, `account_tax_group`,
`mail_activity_type`, `ir_actions_*`.

`FKRemapper` only remaps through `x_legacy_id`, which these parents never get because they
are not migrated. `verify_refs` *detects* this but nothing *repairs* it.

**Fix shape:** for a FK whose parent is not migrated, translate through the **xmlid**:
source `id → ir_model_data(module, name)` → target `ir_model_data → id`. Every record a
module ships has one, and it is stable across versions. Fall back to the natural keys
`verify_refs._natural_key` already uses (`code`, `key`, `login`, `name`) only when there is
no xmlid. Report rows that resolve to nothing instead of leaving the source id in place.

## 3. Version changes 12 → 16 with no transformation — *version knowledge*

`src/transformations/v12_to_v16/` has only `account_account` and `res_users`. The jump
spans four Odoo releases, so each item below is one transformation (or a fan-out), with all
four steps combined into it:

- **v13 — `account_invoice` merged into `account_move`.** The largest single item. Invoice
  header → `account_move` (`move_type` out_invoice/in_invoice/out_refund/in_refund),
  `account_invoice_line` → `account_move_line` (product lines alongside the journal
  lines; v13–15 used `exclude_from_invoice_tab`, v16 uses `display_type`),
  `account_invoice_tax` disappears into tax lines. v12 invoices already have a `move_id`
  to an `account_move`, so it is a **merge into an existing move**, not an insert.
- **v13 — partner flags.** `res_partner.customer` / `supplier` (bool) → `customer_rank` /
  `supplier_rank` (int).
- **v14 — payments.** `account_payment` gets its own `move_id` and becomes a thin layer
  over `account_move`. Reconciliation (`account_partial_reconcile`,
  `account_full_reconcile`) follows.
- **v16 — translations in other languages are dropped.** `pg_coerce` wraps a value as
  `{"en_US": value}` only. v12 keeps every other language in `ir_translation`, which no
  longer exists in v16. So Portuguese (and every non-English) product names, terms and
  templates are lost. Fix: for each translated jsonb column, add the `ir_translation`
  rows (`name = 'model,field'`, `res_id`, `lang`, `value`) as extra keys in the same object.
  Keep `en_US` from the source column. Note the `res_id` here is a *source* id (see 1).
- Others to check per installed module: stock (`stock_move_line` quantities, v16
  `quantity` fields), product variants, analytic accounting (v16 replaced
  `analytic_account_id`/tags on lines with `analytic_distribution` jsonb), `mail_channel`
  members (v15 `mail_channel_partner` → `mail_channel_member`).

### 3a. What exists today is thin, and `account_account` is partly wrong

`v12_to_v16/` holds two files. `res_users.py` is intentionally empty: its old rule moved to
`check_conform`, which applies to every table. The `mail_channel` `.pyc` in `__pycache__`
is a leftover; its source was removed the same way. `account_account.py` is the only real
transformation, and its mapping does not match v12's data:

- It keys on `(internal_type, internal_group)`. In v12 both are stored related copies of
  `user_type_id` (`account_account_type`). `internal_type` is one of
  `other/receivable/payable/liquidity` and `internal_group` one of
  `equity/asset/liability/income/expense`. The keys `view`, `fixed`, `non_current`,
  `income_other` and `expense_depreciation` are **not v12 values**, so those entries never match.
- As a result, fixed assets, non-current assets and liabilities, prepayments, other income,
  depreciation, direct costs and current-year earnings all collapse into
  `asset_current`/`liability_current`/`income`/`expense`/`equity`. The balance sheet and
  P&L classification are wrong without any error.
- Unaffected earnings matters most. v16 requires exactly one `equity_unaffected` account per
  company, and this mapping can never produce one.
- `view` is not a v16 `account_type` (and v12 has no view accounts).
- An unknown combination silently becomes `asset_current` instead of being reported.
- `post_transform_row` lists fields to remove and then removes nothing.
- `compute_account_type_simple` at the bottom is a second, divergent copy of the mapping.

The correct source of the answer is the **xmlid of `user_type_id`**. OpenUpgrade maps it the
same way: `account.data_account_type_receivable` → `asset_receivable`,
`..._fixed_assets` → `asset_fixed`, `..._non_current_assets` → `asset_non_current`,
`..._prepayments` → `asset_prepayments`, `..._liquidity` → `asset_cash`,
`..._credit_card` → `liability_credit_card`, `..._payable` → `liability_payable`,
`..._current_liabilities` → `liability_current`, `..._non_current_liabilities` →
`liability_non_current`, `..._equity` → `equity`, `data_unaffected_earnings` →
`equity_unaffected`, `..._revenue` → `income`, `..._other_income` → `income_other`,
`..._expenses` → `expense`, `..._depreciation` → `expense_depreciation`,
`..._direct_costs` → `expense_direct_cost`, `..._current_assets` → `asset_current`. Keep
`(internal_type, internal_group)` only as a fallback for custom types with no `account.` xmlid,
and report those.

**This needs an API change first.** `BaseTransformation.transform(source_row)` gets only the
row, with no database access, so it cannot resolve `user_type_id` → xmlid. Most real
12→16 transformations need lookups like this (invoice → move needs the invoice's lines;
translations need `ir_translation`). Add a per-table **prepare hook**, e.g.
`async def prefetch(self, source_db, target_db) -> None`, called once before the rows are
read. It loads the lookup dicts it needs, so `transform` stays a pure per-row function and
stays unit-testable. `tests/test_transformations.py` currently pins the old mapping's
outputs (`income`, `asset_cash`, `asset_receivable`); extend it with the xmlid cases.

**How to collect this without guessing:** OCA **OpenUpgrade** publishes, per version step
and per module, an analysis file of renamed / removed / retyped fields and models, and the
scripts that convert the data. Use it as a checklist for 12→13, 13→14, 14→15 and 15→16,
limited to the modules the Database Report shows as installed in the source. Do not run
OpenUpgrade itself: it upgrades in place one version at a time, a different approach.

## 4. Document numbering restarts — *mechanism*

`ir_sequence` is `KEEP_ALWAYS` and migrated with fresh ids. A sequence with
`implementation = 'standard'` keeps its counter in a **Postgres sequence named
`ir_sequence_<id>`** (zero-padded to 3), and `ir_sequence_date_range` likewise uses
`ir_sequence_<id>_<range_id>`. When the id changes, the name no longer matches, so numbering restarts
or collides with the template's sequence of that id. There is no `setval` anywhere in
`src/`. For invoices this is a legal problem (gapless numbering, SAF-T).

**Fix shape:** after `ir_sequence` / `ir_sequence_date_range` migrate, for each migrated
standard row, create the target-named PG sequence if it is missing and `setval` it from the source's
`ir_sequence_<legacy_id>` `last_value`. Verify that the next number in the target equals the
next in the source.

## 5. Filestore is not copied — *mechanism* — DONE 2026-12-14 (Files step, `services/filestore.py`)

`ir_attachment` rows with `store_fname` point to files under
`<data_dir>/filestore/<dbname>/`, not in the database. Nothing handles `store_fname` or the
filestore. The rows migrate, the files do not, and every PDF, image and attachment 404s in the
target Odoo. Needs a configured path to each side's filestore (per project, like
`odoo_source_path`) and a copy of the referenced files. Files are content-addressed
(sha1), so copying is idempotent.

## 6. Matching rules worth revisiting — *operator decision*

- **`res_partner` matches on `email + name`.** This rule ships in `DEFAULT_MATCHING_RULES`
  and is repeated in `user_rules.json`. Partners with no email and the same name (generic
  "Consumidor Final", contacts at one company) collapse onto one target row, last write wins
  (see Traps › Still live, "Duplicate match keys"). Partners mostly do not exist in the
  template, so matching should probably be limited to those that do (the company
  partners, admin, public user). Those are best found by xmlid (see 2), and everything else
  inserted.
- **`user_rules.json` has `ir_config_parameter` on `key + value`, `on_existing: update`.**
  This contradicts the shipped rule (`key` only, `skip`) and the reasoning in `CLAUDE.md` ›
  `on_existing`. On load it is currently **shadowed**: static rules load first and the sort
  is stable, so at equal priority the shipped rule wins `find_rule`. But it is a trap. Saving
  any `ir_config_parameter` rule through `add_rule` drops the shipped one, and a project whose
  `TableMapping.matching_columns` already stored `key,value` keeps it. Delete the user entry
  and check existing projects' stored criteria.

## 7. No post-migration step and no business checks — *mechanism*

- The result must be opened by Odoo with `odoo -u all -d <target>` (or at least the
  migrated modules) so stored computed fields are recomputed and views/assets rebuilt.
  The tool neither runs nor tells the operator to run it. At minimum, document it as stage 4
  in the operator sequence.
- Verification is row counts plus references. Add invariants that catch wrong data, not
  just missing data:
  - every `account_move` balances (sum debit = sum credit)
  - trial balance per account and per fiscal year equals the source's
  - invoice `amount_total` per partner equals the source's
  - stock on hand per product/location equals the source's
  - no target row references a non-existent record via `res_id` (see 1)

---

## Suggested order

1. Section 6 — minutes, and stops wrong matches today.
2. Section 2 (xmlid resolution), then section 1 (polymorphic remap). Both are mechanisms,
   so each fixes whole classes of tables at once and helps every version pair, not just 12→16.
3. Section 3a (prefetch hook, then fix `account_account`), then section 3, `account_invoice` → `account_move`. Largest single item, and the one a real
   client database cannot do without.
4. Sections 4, 3 (translations), 5, 7.

## How to work an item

1. Drop the target; run create → map → prepare → migrate on a fresh template copy.
2. Run Verify and Verify References (and the checks from 7 once they exist).
3. Put the fix in the right layer from the table at the top. No table, database, company
   or id names outside `src/transformations/`.
4. Add a test under `tests/`, export the knowledge-base bundle, commit.
5. Repeat until a clean run gives a correct database with no manual step.

---

## 8. Knowledge is keyed by exact version pair — *design* (added 2026-12-02)

The transformation registry matches `(source_version, target_version, table)` exactly, so
`v16_to_v20/account_reconcile_model.py` does nothing for a 16→18 or 15→20 project, and a fix
written for one pair has to be copied into every other. Planned shape:

- **Key each change by the Odoo version that introduced it** and the module it belongs to,
  e.g. `knowledge/account/17.0.yaml` (declarative: renames, value maps, defaults by xmlid) and
  `src/transformations/changes/` (Python for what YAML cannot say). A migration applies every
  change whose version lies in `(source, target]`.
- **Three layers, most specific wins:** project override (metadata db) > global knowledge
  (repo files, reviewed) > derived from the databases (catalog, `ir_model_fields`, unique keys).
  The column page shows which layer supplied each value.
- **Defaults by xmlid** (`base.clearing_label_all`), resolved against the target's
  `ir_model_data` at run time, so a global default never carries a database-specific id.
- A "make global for this Odoo version" action on the column page writes the entry.

## 9. Open 16→20 findings (v16 source → v20 template, 2026-12-02)

Done 2026-12-02: `account_account` (v16_to_v20 transformation + xmlid / company-dependent matching).
Already handled generically: stored related fields (`account_bank_statement_line.journal_id`
etc.), template rows recognised by unique key, Python defaults via live Odoo,
`account_reconcile_model` (transformation).

Still open:
- **Wizard (transient) tables are mapped for migration** — 44 on a v16 database with account + sale installed. Skip every model with
  `ir_model.transient = true`, read from the target.
- **Source-side related/delegated fields:** v16 `account_payment.date/journal_id/company_id/state`
  lived on the payment's move (`_inherits`; the v16 catalog records them as
  `related = 'move_id.date'`, `store = false`). Follow the *source's* related definitions too.
  Same for `res_users.tz` → `partner_id.tz` (fixes `mail_activity.user_tz`).
- **Value changes:** `account_payment.state` (v16 move states → v20 payment states),
  `res_partner_bank.acc_number` → `account_number`, `uom_uom` redesign (`factor`/`category_id` →
  `relative_factor`/`relative_uom_id`), `payment_method_id` on payment transactions and tokens,
  `product_supplierinfo.uom_id`, `account_tax_group.company_id`.
- **Fields computed in Python with no default** (`res_partner_bank.clearing_label_id`): default by
  xmlid now; Odoo recompute in a finalize stage later.
- **FK constraints dropped and never restored** when the recreate fails (`res_users_partner_id_fkey`
  after migrating `res_users` before `res_partner`). See CLAUDE.md › Traps › Still live; fix: re-add
  as `NOT VALID`, report, validate after remap; enforce parent-first order per table.
