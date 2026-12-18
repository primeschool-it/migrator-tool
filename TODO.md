# Before the final migration

What must be finished (or consciously decided) before a client database is migrated for real.
Found on the 16.0 -> 20.0 test pair; the fixes must stay generic. Tick an item only when it is
built, tested, noted in WORKLOG.md, and checked on a fresh Recreate target -> Map tables ->
stages run. Details and history: WORKLOG.md, ISSUES.md, docs/ENGINE.md.

## Open

- [x] **Version steps - knowledge, layer 2 (facts extractor)** (2026-12-18):
  `scripts/knowledge_from_openupgrade.py`, 10 -> 16 generated (~1,400 renames).
- [ ] **Recompute step in the target (Odoo itself):** after the copy, recompute the stored
  computed fields of the migrated models with the target version's Odoo (odoo1x0_dev
  container) - covers the ~half of OpenUpgrade's procedures that are only fast "fill"s.
- [ ] **Port OpenUpgrade procedures that matter for real data.** Step reports now list them
  (`relevance`: needed / skipped / unknown). Each step report counts the
  ones not ported for the installed modules (a real 10 -> 16 db: ~530 over 10 -> 16, many about data it
  does not have). Order by what the client's data uses: payments 13->14, analytic 15->16,
  mail 14->15, project, sale.
- [ ] **Own analysis (diff of empty vN / vN+1 databases)** - knowledge where OpenUpgrade has none.
- [x] **12 -> 13: invoices merged into account_move** (2026-12-18, draft knowledge,
  `src/knowledge/v12_to_v13/account.py`). Open in it: v10 layout categories -> section lines;
  ir_property 'account.invoice,ID' values. Draft/cancelled invoices balanced (2026-12-18).
- [x] **13 -> 14: payments become journal entries** (2026-12-18): move_id both ways,
  transfers split, entries for payments without one, statement lines, line currency,
  reconciliation amounts per currency, is_reconciled / is_matched.
- [x] **15 -> 16: move line `display_type`** product/tax/payment_term (2026-12-18, draft).
- [x] **15 -> 16: `account_type`** replaces user_type_id (+ include_initial_balance,
  internal_group) - 2026-12-18, draft; custom types by kind/group, not all off_balance.
- [x] **15 -> 16: analytic_distribution** (json) from analytic account + tag distributions
  (2026-12-18): move lines, reconcile model lines, sale / purchase lines, expenses.
- [x] **Required v16 columns empty after Upgrade source** (2026-12-18): cron server action
  10->11, project name 11->12, sequence_code 12->13, payments 13->14, channel followers
  14->15, analytic plan + campaign title 15->16. A real 10 -> 16 db: Full run kept, Odoo 16
  agrees with v10 on every invoice/payment state and amount.
- [ ] **Bank statement lines without an entry** (13 -> 14, OpenUpgrade
  fill_statement_lines_with_no_move): not ported - the 10 -> 16 db had no statement lines.
- [ ] **Odoo check as a tool step**: `scripts/odoo_check.py <project>` (2026-12-18: odoo
  shell in the target - invoice totals / payment flags recomputed vs stored, balanced
  entries, models readable) should run after Finalize and show on the project page.
- [ ] **base_automation 10 -> 11:** each rule needs its delegated ir.actions.server.

- [ ] **b) Payment term lines, 16 -> 20 conversion** (`account_payment_term_line`). v16 `value =
  'balance'` no longer exists in v20 (explicit percentages), day settings changed. Lines of
  *matched* terms are already handled (template's kept); still needed for terms that exist only
  in the source.
- [x] **c1) Attachments and chatter: `res_id` translated** - done as step 4 Finalize (2026-12-11).
  Was: `ir_attachment`,
  `mail_message` (and `mail_followers`, `mail_activity`, `rating_rating`...) point at "any record"
  through `res_model`/`model` + `res_id`, which is not a foreign key, so the engine does not
  translate it. Today they load in stage 2 and hang on the wrong records, or on records that come
  in stage 3. Translate `res_id` through the named model's `x_legacy_id` / xmlid; load after the
  records they point at. (ISSUES §1.)
- [ ] **Renamed model tables are not paired** (v16 `mail_channel` -> v20 `discuss_channel`,
  `mail_channel_member` -> `discuss_channel_member`...): Map tables pairs by table name, so the
  channels were never migrated and Finalize removed their 4 messages. Pair through the model
  renames knowledge (`v16_to_v20/models.py`).
- [ ] **Validate the first full run in the Odoo 20 UI** (invoices, orders + chatter, contacts,
  bank accounts, taxes/journals/payment terms).
- [ ] **Stock (installed 2026-12-14 in the v20 template; to install in the v16 demo too).**
  Expected 16 -> 20 changes to confirm in the Odoo source before writing them: product type
  `'product'` -> `'consu'` + `is_storable` (note: the built-in default `product_template.type =
  'product'` in field_defaults.py is a 12->16 relic, invalid in v20; harmless while the source has
  the column), move quantities (`quantity_done` / `qty_done` -> `quantity` + `picked`), stock
  valuation, warehouse sequences. `sale_order.warehouse_id` stays empty on orders from a source
  without stock (nullable). Check: stock per product and location equal in source and target.
- [ ] **Groups only the source has** (proposed, awaiting the user's go): v16 groups Odoo's own
  modules made and v20 removed were inserted (10 on the demo: Tax display B2B, Access to Private
  Addresses...). Proposal: insert only client-made groups; skip module-made ones, report them
  with their user counts.
- [ ] **Check units, groups, cron on the next fresh run** (built 2026-12-14): Dozens = 12 Units,
  kg = 1000 g, one m² / ft²; groups and scheduled jobs as in the template.
- [ ] **d) Tax-included prices.** v16 `account_tax.price_include` -> v20 `price_include_override`;
  not mapped, so a tax-included tax would silently become tax-excluded.
- [ ] **e) Per-company values in `ir_property`** (v16) -> v20 JSON columns on the record
  (`res_partner.property_payment_term_id = {"<company>": <id>}`). `ir_property` does not exist in
  v20 and nothing converts it, so partners lose their customer/vendor payment terms,
  receivable/payable accounts, pricelists; products their income/expense accounts. Translate
  record, company and value (`'account.payment.term,4'`).
- [ ] **xmlids of migrated records.** `ir_model_data` is not copied any more (it pointed at
  wrong records). Records that had an xmlid in the source (`__export__` ones used by imports,
  custom modules' data) need one written in the target with `res_id` translated.
- [ ] **Stage 3 on real client data.** Demo pair: 0 failed. Not covered by the demo (0 rows):
  `account_payment` (fields that lived on the move in v16, state values), `payment_method_id`
  on payment transactions/tokens (ISSUES §9).
- [ ] **Faster writes with `COPY`** (optional): inserts use `executemany`; `copy_records_to_table`
  measured 9.7 s -> 5.4 s on 225k mail_message rows. Same codecs, so coerced values fit; keep
  the per-table savepoint. Worth it before stage 3 on large client data (account_move_line).
- [ ] **Document numbering, post-migration checks** (ISSUES §4, §7): sequences continue from the
  source, business checks (balances, open items). Filestore: done (Files step, 2026-12-14) -
  run it on the real client with folders the tool can read/write.

## Check by hand on the real client data

- [ ] Account 110200: v16 `stock_in` matches v20 `stock_variation` by code - same meaning?
- [ ] States / currencies that Odoo 20 renamed or removed (127 v16 states, ZWL): links to them
  are left empty and reported; add renames (e.g. India `OR` -> `OD`) if the client uses them.
- [ ] Hand-made states/countries/currencies (no xmlid): matched by ISO code - confirm none are
  left empty in the report.
- [ ] Tables reported as "source lines added to records that already had template lines": choose
  keep template's / replace on the Tables page.

## Done

- [x] Units of measure: matched units keep the template's values, client-made units converted
  (`relative_uom_id` / `relative_factor`, `factor` + `parent_path` computed), m² / ft² xmlid
  renames; `res_groups` / `ir_cron` keep target too (c2) (2026-12-14).

- [x] Dry run = real run rolled back (catches database rules); stage 3 fields new in v20
  (`document_tax_mode` x2, supplierinfo `uom_id`, bank `clearing_label_id`/`country_id`), bank
  account columns renamed + `res_bank` folded in, bad defaults reported (2026-12-11).
- [x] Journal payment method lines matched on journal + method; owned-lines rule only for
  parents a migration claimed (2026-12-11).
- [x] a) Lines of matched parents: add / keep template / replace, per table (2026-12-11).
- [x] Chart-of-accounts xmlids renamed in 17 (`l10n_*` -> `account.<company>_`) (2026-12-11).
- [x] `ir_model_data` never migrated, whatever a project stored (2026-12-11).
- [x] Currencies, countries, states (country + code), languages matched by ISO code (2026-12-11).
- [x] Tax repartition lines 16 -> 20; unique keys on translated FKs; load order per stage (2026-12-09).
