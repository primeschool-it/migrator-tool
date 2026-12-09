# Staged migration plan

> **Status 2026-12-04:** items 1-8 below are built (table types, stages, gate, load-time FK
> translation, forward links kept in `migrator.pending_fk`, on_match, dry-run report). Item 9
> (16->20 knowledge for repartition / payment-term lines, tax criteria) is open; repartition
> lines are done (2026-12-09). Lookup tables
> are not run at all (links go through the xmlid) rather than run with keep_target.

The full run loads every mapped table in one go. That is hard to follow and hard to
debug: one problem in an invoice table means re-running partners and companies too.
This plan splits a migration into **stages** that are run, checked and committed one at
a time. Each stage is atomic; a later stage can be re-run without touching an earlier one
(rows already loaded are recognised by `x_legacy_id`).

Generic for any Odoo version pair; examples are 16.0 -> 20.0.

---

## Stage 0 - Prepare (exists today)

1. Recreate the target from the template.
2. Prepare (adds `x_legacy_id`, records constraints).
3. Skip system tables + wizard tables.
4. Review the stage assignment (below) and the criteria of stage 1 and 2 tables.

## Stage 1 - Foundation: who and which company

Order is forced by **required** foreign keys, so it is not a choice:

| # | Table | Why here | Matching |
|---|-------|----------|----------|
| 1 | `res_currency` | `res_company.currency_id` is required | template-owned: xmlid / `name`, never insert duplicates |
| 2 | `res_partner` | `res_company.partner_id` and `res_users.partner_id` are required | xmlid (main company partner, admin, public...), then operator criteria |
| 3 | `res_company` | `res_users.company_id` is required | xmlid (`base.main_company`), then `name` |
| 4 | `res_users` | needs partner + company | xmlid (admin, public, portal template users), then `login` |
| 5 | `res_company_users_rel`, `res_groups_users_rel` | link tables, both sides now exist | ids translated; groups are template-owned (xmlid) |

Optional links inside the stage (`res_partner.company_id`, `user_id`, `create_uid`,
`write_uid`, `parent_id`) are loaded empty and repaired at the end of the stage.

Check before moving on: the companies and users in the target are the ones expected,
logins work in the live Odoo, no duplicate admin / main company.

## Stage 2 - Configuration that the template already has

Tables where the template ships rows (chart of accounts, taxes, journals, payment
terms...). We can not drop those rows: Odoo's own data and xmlids point at them. For
each table: **match** source rows to template rows, **overwrite** the match according to a
policy, **insert** what has no match.

Order (parents first, all inside the stage):

1. `account_account_tag`, `account_tax_group`
2. `account_account` (transformation exists: code per company)
3. `account_tax`, then `account_tax_repartition_line`
4. `account_journal`
5. `account_payment_method`, `account_payment_method_line`
6. `account_payment_term`, `account_payment_term_line`
7. `account_fiscal_position` (+ its tax / account maps)
8. `account_reconcile_model` (+ lines) (transformation exists)
9. `res_bank`, `res_partner_bank`
10. Other modules' configuration the same way: `product_category`, `uom_*`,
    `product_pricelist`, `stock_warehouse`, `stock_location`, `stock_picking_type`...

Per table the operator sees and can change:

- **Criteria** - how a source row recognises its template row. Pre-filled from the
  version knowledge (e.g. journal: `code` + company; tax: `name` + `type_tax_use` +
  `amount` + company). Foreign-key columns in criteria (company) are compared **after
  translating** the source id to the target id.
- **On match** - one of:
  - `overwrite` - source values replace the template's (default for business config);
  - `fill empty` - only columns that are empty in the target are written;
  - `keep target` - only map the id (for template-owned data like currencies, units).
- **Insert missing** - on by default.
- A dry run lists *matched / will update / will insert / ambiguous* per table before
  anything is written.

Check before moving on: no duplicate journals / taxes / accounts, invoices could be
created by hand in the live Odoo with the migrated config.

## Stage 3 - Business data

Everything else that is mapped and not skipped: moves and lines, payments, statements,
sales, purchases, stock, mail messages... ordered by required FKs, link tables after
both sides. Then the existing end-of-run phases: repair optional FKs, translate links into
template-owned parents by xmlid, validate constraints, report what is still invalid.

These tables have no template rows, so matching is only `x_legacy_id` (re-runs).

## Never migrated

- system / framework tables: `ir_*` metadata, views, menus, assets, sessions, caches,
  logs, queues, `bus_*` (the `skip system tables` rules);
- wizard tables (transient models) and their link tables;
- tables owned entirely by the template whose rows are only referenced (countries,
  states, languages, groups): these are matched, not copied.

---

## What the tool needs for this

| # | Change | Where |
|---|--------|-------|
| 1 | `stage` on each table mapping (1 / 2 / 3 / skip), auto-assigned, editable | `table_mappings`, Tables page |
| 2 | Auto-assignment: stage 1 = the foundation list; stage 2 = mapped tables where the **template already has rows**; stage 3 = the rest | new `src/services/stages.py` |
| 3 | Run one stage: same runner, limited to that stage's tables, own transaction, own report | `migration_runner.run_migration(tables=...)`, workflow route |
| 4 | Gate: a stage refuses to run while a required parent belongs to a later or not-yet-run stage | runner, before phase 1 |
| 5 | FK repair also follows parents loaded **by an earlier stage** (look up `x_legacy_id` in the target, not only this run's tables) | runner phase 2 |
| 6 | `on_match` policy per table (`overwrite` / `fill_empty` / `keep_target`). Half exists: matching rules carry `on_existing="skip"` (= keep target) and `migrate_table` has `update_existing`; add `fill_empty` and make it a per-table setting on the page | `table_mappings`, `migrate_table` |
| 7 | Translate FK columns in criteria (e.g. `company_id`) before comparing | `migrate_table` matching |
| 8 | Stage-2 dry-run report: matched / update / insert / ambiguous per table | runner report, Workflow page |
| 9 | 16->20 knowledge for stage 2 tables: `account_tax_repartition_line` (per-tax `invoice_tax_id`/`refund_tax_id` became `tax_id` + `document_type` in 17), `account_payment_term_line` (line model reworked in 17), criteria for tax / journal / payment term | `src/transformations/v16_to_v20/` - verify each against the Odoo 20 code |

Build order: 1-4 (stages runnable) -> 5, 7 (correctness across stages) -> 6, 8 (stage 2
control) -> 9 (version knowledge, table by table while running stage 2).
