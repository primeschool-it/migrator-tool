# Worklog

What changed, why, and how to tell it worked. Newest first. Every entry follows the
same shape: **symptom** (what you saw), **cause** (what the code actually did),
**fix** (what it does now), **test** (what stops it coming back).

The standing rule behind all of it: never repair the destination database by hand. If
a row is wrong, the process that wrote it is wrong. A fix counts only when
`create → map → prepare → migrate` on a *fresh* copy of the template produces the
right database with no manual step.

---

## 2026-12-18 — 15 -> 16: analytic_distribution

- **Symptom:** 160 journal items of a real v10 db had an analytic account; in v16 they had
  none (v16 keeps it as json `analytic_distribution`).
- **Fix:** `v15_to_v16/analytic.py fill_analytic_distribution` (account 100% + tags with an
  active distribution, summed per account), called for account_move_line and
  account_reconcile_model_line (account.py), sale_order_line, purchase_order_line,
  hr_expense (new sale.py / purchase.py / hr_expense.py).
- **Test:** test_analytic_distribution. Trial on a throwaway copy of the v10 db: every step
  passes, 161 of 491 lines carry {"<account>": 100} - all that had an analytic account.

## 2026-12-18 — A real 10 -> 16 database runs end to end (Upgrade source -> Full run kept)

Driven on a real v10 db until the Full run was kept and Odoo 16 itself agreed with v10.
Each symptom below came from a run; each fix is in the tool, with a test.

- **Required v16 columns empty** (stage 2/3 NOT NULL): ported from OpenUpgrade as spec -
  cron -> server action (10->11 `base_crons.py`), project name/partner/company from its
  analytic account (11->12), picking type sequence_code from the sequence prefix (12->13),
  payments: move_id both ways, transfers, entries for moveless payments, statement lines
  (v10 link on the entry), line currency + amount_currency, partial reconcile amounts per
  currency, is_reconciled/is_matched (13->14), channel followers removed (14->15),
  analytic plan 'Default' + campaign title (15->16). Tests: test_payments_v14,
  test_required_fills.
- **A step ran a module's procedure before its own renames** (`analytic.py` sorts before
  `analytic__openupgrade.py`): a step now applies every rename first, then the procedures.
- **Checks failed on databases without the table** (0 vs error): `none_left()` helper.
- **`ou_sale_order_line_invoice_rel`**: OpenUpgrade sets the table aside under `ou_`; the
  generator now treats `ou_` as set-aside (regenerated 12->13 sale).
- **Stale column mapping** (`currency_id` mapped from when the project read the v10 db;
  13->14 renamed it): auto-map drops a source column the source no longer has
  (`stale_source_column`). Test: test_stale_source_column.
- **Required column mapped from the source but empty there** (v10 legend_blocked,
  resource calendar_id): Map tables now gives required mapped columns a default too - the
  engine uses it only where the source value is empty.
- **`display_type = 'False'`** (selection `default=False` read from source as text) broke
  sale_order_line's check: False is no value except on a Boolean; stored 'False' on
  non-boolean columns is cleared at Map tables. Test in test_source_defaults.
- **ir_filters duplicate** (Odoo renamed the filter's xmlid in 13.0): unique keys may now be
  expression indexes using COALESCE(col, const) / lower(col); COALESCE'd columns match empty
  = empty (also across a plain index on the same columns); a key holding record ids the
  load cannot translate is used only for rows where those ids are empty. Tests in
  test_natural_keys.
- **Finalize: permission denied on x_migrator_cron_hold** (made by the superuser at Create
  target): the hold table now belongs to the owner of ir_cron. Test in test_crons.
- **Odoo 16 crashed recomputing** (partial reconcile without amount_currency; draft invoice
  without receivable line - unbalanced; tax lines of drafts without company currency):
  13->14 fills the reconcile amounts; 12->13 builds draft/cancelled invoices' amounts and
  their receivable/payable line in SQL (decimals from `rounding` when `decimal_places` is
  not stored, as in v10). The books check now counts posted entries only.
- **Archived currencies in use** (the client's USD/INR archived in the template):
  Finalize unarchives rows of non-migrated tables that migrated rows point to
  (`services/in_use.py`, never ir_* or migrated tables). Test: test_in_use.
- **Result:** Full run kept; 147 invoices, 45 payments, 487 journal items, debit = credit
  = v10's; in Odoo 16 (odoo shell, read-only): payment states 96 open / 26 paid / 19+1
  bills / 1 draft / 4 cancelled as in v10, recomputed totals = stored, no unbalanced entry,
  payment flags = Odoo's own compute, every model reads.

## 2026-12-18 — 15 -> 16: account_type from the old account types

- **Symptom:** after Upgrade source 10 -> 16, Map tables still had `account_account.account_type`
  (required in v16) with no value on 543 accounts - stage 2 would fail on NOT NULL.
- **Cause:** v16 dropped `account_account_type`; the kind lives on the account. Our 15 -> 16
  account knowledge did not fill it (only listed as "not ported").
- **Fix:** `v15_to_v16/account.py fill_account_type` (account + template tables): by the old
  type's xmlid (OpenUpgrade's table as spec), else by the type's `type` (receivable / payable /
  liquidity), else its `internal_group`, else off_balance - whichever columns the data has
  (data from v10 has no internal_group). Also include_initial_balance (old type) and
  internal_group (from account_type). Check: no account without account_type.
- **Test:** `tests/test_account_type_v16.py` (Odoo types, custom types, templates, v10-shaped
  type table). Trial on a throwaway copy of a real v10 db: all steps 10 -> 16 pass, every
  account typed as its old type said.

## 2026-12-18 — Defaults filled at Map tables, answered by Odoo itself

- **symptom (user, project 6 stage 1):** res_company: null value in column
  "layout_background" violates not-null - and "always check with live odoo".
- **cause:** defaults were only filled by a per-table button; the source reader needed a path
  the tool could read (the v16 source is in a root-only docker volume); XML-RPC as admin is
  refused per model by OCA rpc_helper, loaded process-wide by the operator's Odoo.
- **fix:** Map tables calls project-wide fetch-defaults; Odoo answers first through `odoo shell`
  in the target version's container (`services/odoo_shell.py`, superuser, read-only);
  many2one defaults stored as ref:xmlid; source reader knows the common callables and reads
  the shallow clone /mnt/disk2/work/odoo/16.0.
- **result:** 46 -> 9 required columns without a value (the 9 are version knowledge).
- **test:** `tests/test_source_defaults_callables.py`, `tests/test_source_defaults.py` updated.

## 2026-12-18 — Which unported procedures matter for this client's data

- **ask (user):** are we stuck with the knowledge? -> build a filter.
- **fix:** `services/knowledge_relevance.py`, run inside each step (read-only, before any
  change): tables each unported OpenUpgrade function drives, counted in the staging copy;
  tables the project never copies (system/wizard/lookup) ignored. Step reports carry
  `relevance` {needed, skipped, unknown}.
- **result (a real 10 -> 16 db):** 529 -> 274 needed (first try counted JOINs too: 319); of
  those ~126 only fill stored computed fields -> plan one Odoo recompute step instead.
- **test:** `tests/test_knowledge_relevance.py`.

## 2026-12-18 — Facts for every step 10 -> 16 generated from OpenUpgrade

- **ask (user):** 14 -> 15 had nothing; do it.
- **fix:** `scripts/knowledge_from_openupgrade.py` reads the rename lists of every OpenUpgrade
  migration script as data and writes `<module>__openupgrade.py` per step; base.py (module
  renames/merges) for 13->16 from apriori too. Notes list the script functions not ported;
  `Knowledge.ports` marks what hand-written files cover; step reports count the rest.
- **found on the way:** OpenUpgrade renames tables to `old_*` to set them aside for its own
  SQL (account_invoice_payment_rel) - applied alone it undid our invoice merge's remap: such
  renames are left out.
- **real data (scratch copy of a real v10 db, 10 -> 16):** all steps pass their checks with ~1,400
  facts applied; 529 procedures listed as not ported for its installed modules.

## 2026-12-18 — 12 -> 13 invoice merge, 13 -> 14 renames, 15 -> 16 display_type

- **why:** an Odoo 10/12 source keeps invoices in account_invoice*; from 13 an invoice is its
  account_move. Without this, the 147 invoices of the real v10 db would not reach v16.
- **fix:** `src/knowledge/v12_to_v13/account.py` (our SQL, OpenUpgrade 13.0 as spec; reads only
  columns the db has - v10 lacks several v12 ones), `v13_to_v14/account.py` (renames from
  OpenUpgrade 14.0), `v15_to_v16/account.py` (display_type). Runner: merged modules' id
  references (ir_model_constraint...) move to the module they merged into; `merge_records`
  moves "model + number" references; `add_columns`, `columns` helpers.
- **real data (scratch copy of a real v10 db, 10 -> 16):** every step passes its checks; 147
  invoices, totals and open amounts per type, 252 invoice lines, journal debit/credit
  unchanged; every invoice's lines add up to its untaxed amount; 46 payment links, 516
  messages moved. First trial found: identical invoice lines all matched one move line ->
  now paired one to one in order (strict with description, strict, loose).
- **test:** `tests/test_invoice_merge.py`.

## 2026-12-18 — Version steps: the source upgraded one version at a time (framework)

- **ask (user):** migrate a real Odoo 10 database to 16; knowledge applied step by step
  (10->11->...->16), not per version pair.
- **design:** see ENGINE "Version steps". Staging copy of the source, steps applied in order
  inside one transaction each, checks before/after, version marker, project step 0.
- **knowledge so far (draft, from OpenUpgrade as spec):** base module renames/merges for
  10->11, 11->12, 12->13 (generated); base_automation 10->11; product (uom, attributes),
  stock (procurement rule, incoterms), auth_signup 11->12.
- **test:** `tests/test_version_steps.py` (real Postgres: v10 -> v12 with the real files; a step
  that deletes a partner is undone and stops; rerun repeats nothing).
- **next:** facts extractor for the module scripts; 12->13 invoice merge; 13->14 payments.

## 2026-12-18 — A trailing slash never loses a save

- **symptom:** `POST /api/projects/` (end slash) got a 307 redirect; a client that does not
  repeat the POST lost the project. User: "while saving you should always fix it if someone
  writes trailing slash".
- **fix:** middleware in `api/main.py` drops a trailing slash before routing (no route ends in
  one). Saved Odoo URL / Odoo source folder / filestore folders are stored without the end
  slash (`schemas/project.py::trim_slash`, also used by the edit form).
- **test:** `tests/test_trailing_slash.py`.

## 2026-12-15 — Crons: off during the migration, "Activate crons" turns them on

- **ask (user):** crons must come over inactive - they could do things they should not on a
  half-migrated database; one button activates them, as the source / template had them.
- **fix:** `services/crons.py`. `hold_crons` remembers each cron's intended state in the target
  (`x_migrator_cron_hold`: the source's `active` for crons from the source or in both, the
  template's for template-only ones) and switches every cron off. Called by Create / Recreate
  target (also the CLI's prepare), at the end of every stage run and of Finalize. Step 6 on the
  project page: "Activate crons" (`POST /api/workflow/projects/{id}/crons/activate`) restores
  the remembered state; a past `nextcall` moves to now (no catch-up of missed runs, `doall`).
  Banner: Crons is the last step. Crons added later by a module install are not touched.
- **test:** `tests/test_crons.py` (real Postgres: off from create, source wins on a match,
  restore exact, past run dates moved, idempotent).

## 2026-12-15 — Files: manual only, Full run no longer copies

- **ask (user):** keep the filestore button to copy manually.
- **fix:** the Full run hook that ran `sync_filestore` after a kept run is removed; files are
  copied only by step 5's Check / Copy files buttons. The banner's "Files" step still shows
  until a copy has run.
- **test:** `tests/test_filestore.py::test_full_run_does_not_copy_files`.

## 2026-12-14 — Files: Stop button, one copy at a time

- **symptom (user):** "copy is running but no way to interrupt?"
- **fix:** `ProgressTracker.cancellable / request_cancel()` + `POST /api/operations/{id}/cancel`
  (generic; only work that checks it can stop - for now the Files copy). Stop terminates the
  running rsync (SIGTERM: it removes its half-written file) and starts no further batch; files
  copied stay, "Copy files" again continues (`--ignore-existing`). A second copy for the same
  project is refused while one runs; after a page reload the page follows the running copy
  (`GET .../filestore/running`) and shows Stop.
- **test:** `test_stop_ends_the_copy_and_keeps_what_was_copied`,
  `test_a_finished_operation_cannot_be_stopped`.

## 2026-12-14 — Files step: copy the filestore with rsync

- **request (user):** "how do I migrate the attachments?" - they give the source filestore
  folder (local or SSH) and the tool copies into the target's; rsync; on a conflict keep the
  target's (template's) file; no Docker / extra images.
- **how:** `services/filestore.py`. Project settings (Edit project -> Filestore):
  `filestore_source_kind` (local | ssh), `filestore_source_host` (user@host[:port], key login),
  `filestore_source_path`, `filestore_target_path` (local). Copies only the files the target
  database references (`ir_attachment.store_fname`, a content checksum - same name in every
  version) and its folder lacks: `rsync -a --ignore-existing --files-from=- --mkpath`, in chunks
  of 5,000 for progress. Reports files already there, copied, and **not in the source folder**
  (those attachments will not open - listed under "check" in the cycle log). Runs as the tool's
  user: a root-only Docker volume is refused with a plain message.
- **page:** step 5 "Files (filestore)" - Check / Copy files; banner step "Files"; Full run copies
  last, only when kept (not part of the DB transaction - extra files are harmless).
- **found on the 12->16 project (by hand, before the step existed):** 81,037 files referenced;
  80,987 in the v12 filestore (251 of them only in a second copy of it), 19 in the template's
  folder - which Recreate target does not copy (the user chose source -> target only).
- **test:** `tests/test_filestore.py` (real rsync on temp folders: only used files, template
  file wins, re-run copies nothing, check-only, SSH command, bad input).

## 2026-12-14 — utm_campaign 12 -> 16; defaults by xmlid (`ref:`)

- **symptom:** every run of a 12->16 project stopped on `utm_campaign`: null `user_id`
  (a Full run rolled back whole). v12 campaigns have only `name`; v16 requires `user_id`,
  `stage_id` and `title` too.
- **fix:**
  - Defaults can name a record by xmlid: `ref:base.user_admin` is resolved against each
    target's own `ir_model_data` (`table_migrator.resolve_ref_defaults`), like Odoo's
    `env.ref`. That keeps record ids out of the knowledge base (they differ per database). An
    unresolved ref is reported ("names a record this target does not have") and not written.
  - Library defaults: `utm_campaign.user_id = ref:base.user_admin` (user's choice: the admin),
    `stage_id = ref:utm.default_utm_stage` ("New").
  - `v12_to_v16/utm_campaign.py`: v16 `title` (shown name, translatable) = v12 `name`.
  - Project 3 had a project default `user_id = 1` (`__system__`, inactive in v16) overriding
    it. Cleared, as the user asked for the admin.
- **verified:** utm_campaign alone, real write, rolled back: 4 campaigns, user admin, stage
  New, title = name.
- **test:** `tests/test_ref_defaults.py`.

## 2026-12-14 — Progress banner stuck on Map tables (wizard tables counted as drift)

- **symptom (user):** during a Full run the banner still said "Map tables": "8 source table(s)
  appeared since the last Map tables (crm_lead2opportunity_partner...) - a module was installed?"
- **cause:** `mapping_drift` counted every unpaired mapping whose table exists in the source.
  Wizard (and system) tables are never paired - Map tables skips them - so a source with
  crm's pop-up wizards was "drift" forever. Checked project 3: the only 8 such tables are
  all wizards; nothing real was unpaired.
- **fix:** wizard / system mappings are not drift; an *excluded* table whose source appeared
  still is (a module installed in the source).
- **test:** `test_wizard_tables_in_the_source_are_not_drift`.

## 2026-12-14 — Map tables: new tables got no columns until pressed twice

- **symptom (user):** stage 1 after Recreate + Map tables: `digest_digest_res_users_rel`,
  `team_favorite_user_rel` FAILED `syntax error at or near ")"`; a later Full run passed them.
- **cause:** the tool's session has `autoflush=False`. Auto-map set `source_table` on tables
  that load-both had just added, then selected "tables with a source table" to pair columns:
  the unflushed pairs were not in that result, so the new tables kept every column
  "skip / no source". Classify typed them link (migrated); the run built an empty column list.
  The next Map tables paired the columns - so it came and went.
- **fix:** `db.flush()` after pairing tables in auto-map. A migrated table with no mapped
  column, default or related field is **skipped** (user: "if no column it shouldn't have
  migrated" - and a failure would roll a Full run back), with `NO_COLUMNS` as reason, listed
  under "check" in the cycle log (rows may be left behind). `_bulk_insert` refuses an empty
  column list in plain words (was Postgres' `INSERT INTO t () VALUES ()` -> `syntax error at
  or near ")"`).
- **also:** built-in library defaults (picking_policy, horizon_days, customer_rank...) apply
  only to columns the target has - a target without stock no longer warns "horizon_days is
  not a column of the target - left out" on every run.
- **verified:** deleted the two mappings of the project, one Map tables press -> both link
  tables have their 2 columns paired.
- **test:** `tests/test_no_mapped_columns.py` (skip + check line, empty insert, library
  defaults; auto-map itself needs live databases - verified by hand).

## 2026-12-14 — Big tables: 3x faster inserts, live progress inside a table

- **symptom (user):** stage 2 of a 12->16 project "seems stuck": the page sat on
  "[11/18] Loading mail_message" for 78 s (226,480 rows); the stage took 1 min 42 s.
- **cause:** `_bulk_insert` built each row as `tuple(coerce_row(row)[c] for c in cols)` -
  the whole row converted once **per column** (24x for mail_message, 60-100x for wide
  tables), since the v16 jsonb coercion (2026-07-31). Measured on the real rows: converting
  59 s, the INSERTs themselves 10 s. Updates were not affected. And progress only moved when a
  table finished, so one big table looked frozen.
- **fix:** converted once per row. `migration_service.PhaseClock`: `migrate_table` reports its
  phase to the page (`[11/18] mail_message: writing 120,000 / 226,480 new rows`, matching,
  linking...) and keeps seconds per phase in `stats.timings` / `TableResult.timings`; a table
  over 5 s says where its time went on its log line (`- 25s: writing 11s, linking 8s`).
- **measured (same project, fresh target):** stage 2 1 min 42 s -> 33 s; mail_message 78 s ->
  25 s (writing 11, linking parent_id of 173k rows 8). `COPY` instead of `executemany` would
  save ~45% of the writing (bench: 9.7 s -> 5.4 s for 225k rows) - not done yet.
- **test:** `tests/test_load_speed_progress.py`.

## 2026-12-14 — Log of this cycle: only what needs a look

- **symptom (user):** the run report pasted from the page was ~360 lines ("is all good, or do I
  need to focus on something?") - almost all routine notes; the full report was also lost on
  reload/restart, and `migration_logs` kept every cycle since 2 Dec (3,373 rows).
- **fix:** `services/cycle_report.py`: one shared `ROUTINE_NOTES` list (page + log, extended
  with the phrasings from that report); each run-log entry keeps `problems` (failed tables with
  the explanation and fix, real warnings, unexpected: links left empty, constraints not valid,
  rows Finalize removed) only when there is something; good steps are one line. Project page:
  "Log of this cycle" (since the last Recreate target) + Download as text
  (`GET /api/stages/projects/{id}/cycle-log`). Run reports list only tables to check, the rest is
  counted. Recreate target clears `migration_logs` too. `mail_followers` "lines added next to the
  template's" no longer warns: when the match key includes the parent column, doubles cannot
  happen.
- **on the user's report:** 360 lines -> 16; nothing to fix in the data. 6 column defaults of
  project 5 hold 'odoo80' (refused or unused - nothing reached the target; to clear).
- **test:** `tests/test_cycle_report.py`, `tests/test_integration_matched_lines.py`.

## 2026-12-14 — Full run: all stages + Finalize in one transaction, all-or-nothing

- **asked (user):** keep the one-by-one buttons, and add a full run - "only if it can handle
  database transactions".
- **built:** `services/full_run.run_full` + `POST /api/workflow/projects/{id}/full-run`; the page's
  **Full run** button chains Recreate target -> Map tables -> that route. Stages 1-3 and Finalize
  share ONE transaction; each table keeps its savepoint so all problems of all stages come in one
  pass; after the first failed table the remaining stages run as a rehearsal and Finalize is
  skipped; any failure -> everything rolled back (target = clean template copy), else committed
  once. Stage / Finalize entries go into the run log only when kept (banner never counts a
  rolled-back run); a `full` entry either way with the failed tables.
- **checked:** the user's one-by-one round with stock in the target: orders 20 (ids 1-20,
  picking_policy direct), lines 44, totals 24,880.50 / 143,831.77, balance 0.00, Dozens 12, one m².
- **test:** `tests/test_full_run.py` (commit when clean, rollback on a failed table or a Finalize
  error, rehearsal after a failure, Finalize skipped). Not yet run end-to-end on the demo pair.

## 2026-12-14 — Map tables after every Recreate target; module defaults in the knowledge

- **symptom (user):** after Recreate target (stock now installed in the template) the banner said
  "Map tables done, next stage 1" - the mappings were from before stock (480 target tables, 0
  stock tables mapped), so stage runs would have skipped stock silently. Then stage 3 failed:
  `sale_order.picking_policy` NOT NULL (sale_stock in the target, not in the source).
- **fix:** (1) sequential workflow (user's choice): Map tables logs a `map` run; Recreate target
  clears the log, so Map tables is "next" again after every recreate (mappings and choices are
  kept). (2) `progress.mapping_drift`: target tables with no mapping, or a source table that
  appeared for a mapping that had none, also keep Map tables "next" with the table names.
  (3) built-in field defaults (`defaults_library/field_defaults.py`): `sale_order.picking_policy`
  = direct, `res_company.picking_policy` = direct, `security_lead` = 0, `horizon_days` = 365 -
  Odoo's own defaults (checked on the fresh v20 template's company). Defaults for columns a
  target lacks are dropped before the insert, so they are safe for every version pair.
- **test:** `tests/test_project_progress.py` (drift, map after recreate),
  `tests/test_module_defaults.py`.

## 2026-12-14 — units of measure: matched units keep the template; client units converted

- **symptom:** after stage 2 the target's units were wrong without any error: Dozens = 1 Unit,
  kg = 1 g, t = 1 kg, L = 1 ml (relative_factor 1, factor 0.0833 / 1 / 0.001); m² twice.
- **cause:** matched units were *overwritten*: the v16 `factor` (Dozens 1/12, "my count per
  reference unit") was written into v20 `factor` (Dozens 12, the opposite), and v20
  `relative_factor` has no v16 column so it fell to its default 1. m² / ft² xmlids were renamed in
  v20 so they did not match. The source and the template were both right; the copy was wrong.
- **fix:** (1) two kinds of match, per table: overwrite, or keep target (only the `x_legacy_id`
  stamp); `uom_uom`, `res_groups`, `ir_cron` default to keep target (`DEFAULT_ON_MATCH`, user's
  choice: only these three); the Tables page shows what "default" means per table. (2)
  `v16_to_v20/uom_uom.py`: units only the source has get `relative_uom_id` = category reference
  unit, `relative_factor` = 1/factor; v20 `factor` and `parent_path` computed after the load.
  (3) xmlid renames for m² / ft².
- **checked:** on the v20 template in a rolled-back transaction: recompute changes 0 template
  rows; a broken kg is repaired to 1000 x g; "Box of 6" (v16 1/6) -> 6 x Units, factor 6.
- **test:** `tests/test_v16_to_v20_uom.py`. Seen on the next fresh Recreate target -> Map tables
  -> stages run (project 5's three tables are on "default").

## 2026-12-11 — new rows keep their source id when it is free

- **symptom (user):** sale orders 1-20 came out as 47-66 although the table was empty -
  Postgres id counters do not roll back, and every rolled-back dry run used up 20 ids. "I would
  have liked the same id if it was not occupied."
- **fix:** `migrate_table(keep_source_ids=True)`: a new row gets its source id when the target
  does not hold it (gaps included), otherwise a new one; rows keeping their id are written first,
  then the counter is set past the highest id (`_sync_id_sequence`), then the rest. Reported as a
  routine note "source ids kept on N new row(s)".
- **test:** `tests/test_integration_keep_ids.py`.

## 2026-12-11 — first full run (16 -> 20 demo pair): stages 1-3 + Finalize, no failures

- **checked against the source:** partners 41/41, products 29/29, sale orders 20/20 (lines
  44/44), invoices 15/15 (lines 39/39), invoice total 153,841.80 and order total 24,880.50 equal,
  debit - credit 0.00; followers of S00001-S00004 and partner attachments on the same records.
- **ids:** target sale orders are 47-66 (each rolled-back dry run used up 20 ids) - links by
  "model + number" would all have been wrong without Finalize (51 followers, 12 activities, 157
  messages, 313 attachments translated).
- **Finalize removed 107:** models gone in v20 (`account.account.template` 37 messages,
  `payment.icon` 60 + `spreadsheet.dashboard` 3 attachments), 2 menu attachments, **4 channel
  messages** (v16 `mail_channel` not paired with v20 `discuss_channel`: tables with different
  names are not mapped - TODO), 1 message on a reconcile model not in the target.
- **not yet validated in the Odoo 20 UI** by the user.

## 2026-12-11 — stage 3: dry run that hits the database; fields new in v20

- **dry run = real run, rolled back** (`run_migration(rehearsal=True)`, `RollbackRequested`):
  the old dry run planned writes without sending them, so stage 3 reported 0 failures where the
  real run had 4. Now the database's own rules answer and nothing is kept (sequences do advance:
  ids skip numbers, harmless). Verified: target counts identical before/after.
- **new in v20, computed in Python, required** - transformations copying Odoo 20's compute
  (read in the Odoo 20 source):
  `account_move.document_tax_mode` (invoice types: company `account_price_include`),
  `sale_order.document_tax_mode`, `product_supplierinfo.uom_id` (v16 purchase unit),
  `res_partner_bank.country_id` + `clearing_label_id` (label of the country, else
  `base.clearing_label_all`; a target id: new `BaseTransformation.target_id_fields`).
- **`res_partner_bank` renamed** (`acc_number` -> `account_number`, NOT NULL; `acc_holder_name`
  -> `holder_name`; `sanitized_acc_number` -> `sanitized_account_number`) and `res_bank` gone:
  bank name/BIC/address copied onto the account. Account numbers would have arrived empty.
- **bad defaults** (project setting `has_phishing_warnings = 'odoo80'` on a boolean): checked
  once per table (`pg_coerce.default_problem`), not used, reported by column and value -
  instead of asyncpg's "invalid input for query argument $10".
- **result:** stage 3 rolled-back dry run on the demo pair: 77 tables, 0 failed.
- **test:** `tests/test_v16_to_v20_account_move.py`, `tests/test_v16_to_v20_new_required_fields.py`.

## 2026-12-11 — project page says where you are; run log kept; routine notes lighter

- **symptom (user):** "I don't remember where I was and what is next". Run reports lived only in
  the server's memory, so a restart lost them (stage 3's 4 failed tables were lost that way).
- **fix:** `MigrationWorkflow.run_log` (every stage / Finalize run: dry or real, ok, summary,
  failed tables with their first error; cleared by Recreate target); `src/services/progress.py`
  decides the next step (runs before the log count by migrated rows); the project page shows a
  "Next: ..." banner, a step row, and per stage "Last run / Last dry run" with failed tables.
  Run notes that only report normal work ("links translated...", "matched existing rows on...")
  are shown light grey.
- **test:** `tests/test_project_progress.py`.
- **found:** a dry run does not send writes, so database rules (check constraints, NOT NULL)
  only fail in a real run - stage 3 dry run: 0 failed, real run: 4. Proposed: dry run = real
  run in a transaction, rolled back (TODO).

## 2026-12-11 — Finalize: "model + number" links translated (step 4)

- **problem:** `mail_message (model, res_id)`, `ir_attachment`, `mail_followers`, `mail_activity`
  name their record as model + integer - not a foreign key, so the load copied source ids.
  Partners shifted (template had 5: source 29 -> target 7), id gaps shift empty tables too;
  `mail.channel` is `discuss.channel` from 17; `payment.icon`, `account.account.template` gone.
- **fix (user's design):** `src/services/finalize.py`, `POST /api/workflow/projects/{id}/finalize`,
  step 4 on the project page. Tables found from the catalog (integer `res_id` + `res_model`/`model`
  + `x_legacy_id`). Per migrated row: model renamed (version knowledge `register_model_renames`,
  `v16_to_v20/models.py`), `res_id` translated from the **source row's** value (found by
  x_legacy_id) through x_legacy_id / xmlid / ISO code - re-run safe; rows whose model or record is
  not in the target removed and counted. Plain model-name columns (`mail_template.model`) renamed
  too. Real run refused until every stage loaded something.
- **test:** `tests/test_integration_finalize.py` (shifted ids, gap, rename, gone model, missing
  record, dry run, twice = same).

## 2026-12-11 — stage 2 rerun checked; payment method lines; owner noise

- **checked in the target** after Recreate + stages 1-2: no copied xmlids, one "Tax 15%" group
  (template's, by xmlid) used by both taxes, payment terms keep the template's lines (10 source
  lines skipped, 3 lines of the 2 source-only terms written), standard calendar 5 rows.
- **still doubled:** journal BNK1's Manual in/out payment method lines. v20
  `account_payment_method_line.journal_id` is optional (`ON DELETE SET NULL`), so not an owned
  line. **fix:** library rule `journal_id` + `payment_method_id` (applied by Map tables).
- **noise:** "lines added to records that already had template lines" on `ir_default`
  (owner: a field definition) and `mail_alias` (owner: a model). **fix:** only parents a
  migration claimed (`x_legacy_id` set) count.
- **test:** `tests/test_natural_keys.py::test_payment_method_lines_match_on_journal_and_method`.

## 2026-12-11 — lines of matched parents: add / keep template / replace

- **symptom:** after stage 2 every matched payment term had the template's lines *and* the
  source's (a 30/70 term with 4 lines); the standard calendar 15 attendances; a journal its
  manual payment methods twice.
- **cause:** the parent matched a template row; its source lines matched nothing and were
  inserted next to the template's own lines.
- **fix (user's design):** per-table `matched_lines` (`TableMapping`, Tables page select,
  `PATCH /api/stages/...`): `add` | `keep_template` (source lines of such parents not written) |
  `replace` (the parent's unclaimed template lines deleted, source lines inserted; plain DELETE
  so anything pointing at them fails the table instead of cascading). Owner = required
  single-column `ON DELETE CASCADE` FK. Defaults `keep_template` for payment term lines, calendar
  attendances, reconcile model lines (`table_types.DEFAULT_MATCHED_LINES`);
  every other table `add`, with a run warning when lines were added next to template lines
  (`crm_team_member`'s members are real data - not skipped by default).
- **test:** `tests/test_integration_matched_lines.py` (all three modes, dry run deletes nothing).

## 2026-12-11 — currencies, countries, states, languages matched by ISO code

- **ask (user):** these differ between databases and are never migrated, but links to them must
  map by code - currency by code, country by code, state by country + code.
- **before:** only x_legacy_id and xmlid; a hand-made state or currency (no module xmlid) left
  every link to it empty.
- **fix:** `src/services/reference_keys.py`, used by `_id_translation` after the xmlid.
- **test:** `tests/test_reference_keys.py`.

## 2026-12-11 — chart-of-accounts xmlids renamed in Odoo 17; ir_model_data not copied

- **symptom:** after stage 2 the target had two "Tax 15%" tax groups; the migrated taxes pointed
  at the inserted copy. Taxes themselves "matched by xmlid".
- **cause:** v16 `l10n_generic_coa.tax_group_15` is v20 `account.1_tax_group_15` - never equal.
  The taxes matched only by accident: `ir_model_data` (migrated earlier in the stage) had been
  copied with source record numbers, so the source's xmlid sat in the target on ids that happened
  to be equal. The same copy pointed `l10n_generic_coa.tax_group_15` at "Tax 0%".
- **fix:** version knowledge for renamed xmlids (`v16_to_v20/xmlids.py`, registry
  `register_xmlid_renames`, used by matching and FK translation); `ir_model_data` moved to
  `SKIP_EXACT` (system). Writing xmlids for migrated records is open (ISSUES §1).
  Map tables does not re-decide tables that already have a type, so a project classified
  earlier kept `ir_model_data` as config: `effective_type` now lets the system list win over any
  stored type that would migrate.
- **test:** `tests/test_v16_to_v20_xmlids.py`,
  `tests/test_table_types.py::test_system_list_wins_over_a_stored_type`.

## 2026-12-09 — first real stage 2: two failed tables, and the load order

### account_tax_repartition_line: "document_type is required and arrived empty"
- **cause:** v16 hangs a line on its tax by `invoice_tax_id` or `refund_tax_id`; Odoo 17+ has
  `tax_id` + `document_type` (invoice/refund). Nothing filled the new columns.
- **fix:** `src/transformations/v16_to_v20/account_tax_repartition_line.py` merges them and
  matches template lines on `tax_id, document_type, repartition_type, sequence`. Columns produced
  by a transformation now go through FK translation like mapped ones (`migration_service`).
- **test:** `tests/test_v16_to_v20_tax_repartition.py`.

### res_users_settings: duplicate key `res_users_settings_unique_user_id`
- **cause:** the template already has admin's settings row; the unique-key fallback refused
  `UNIQUE (user_id)` because it holds a record id - a rule from before FKs were translated at
  load time.
- **fix:** `natural_keys.choose_natural_key(..., translated)`: FK columns the load translates
  before matching count as safe.
- **test:** `tests/test_natural_keys.py`.

### Repartition lines loaded before their taxes
- **symptom:** after the two fixes the dry run passed, but `tax_id` was reported "filled once
  their table is loaded" - empty during matching, so a real run would have given every tax a
  second set of lines.
- **cause:** the order followed required FKs only (`tax_id` is optional in v20), across all
  stages at once; `account_tax` also sat behind a chain through `res_company` (stage 1) and
  `account_move` (stage 3).
- **fix:** `fk_graph.migration_order` treats optional FKs as preferences (broken only inside a
  cycle, releasing a table of the cycle, not one downstream of it); `plan_stages` orders each
  stage on its own.
- **test:** `tests/test_fk_graph.py` (optional parent first, optional cycle),
  `tests/test_table_types.py::test_stage_order_ignores_chains_through_other_stages`.

## 2026-12-04 — staged migration; foreign keys translated while writing

### A repaired link was repaired again
- **symptom:** integration test: an invoice line's partner moved from Acme to Globex.
- **cause:** the after-the-fact repair (`FKRemapper`) rewrote every migrated row whose FK value
  equalled some legacy id. Values already translated (or a default such as `company_id = 1`,
  which is a target id) were translated a second time. It cannot tell a source id from a
  target id.
- **fix:** `migrate_table` translates each FK from the value as read, before matching and
  writing; parents loaded later are written empty and filled once (`resolve_pending`, kept
  across stages in `migrator.pending_fk`). The repair pass is no longer used by the run.
- **test:** `tests/test_integration_migration_run.py` (load only, then check links and counts).

### One button-press migrated everything, or nothing could be checked step by step
- **fix:** table types + three stages (`table_types.py`, `/api/stages`, `start-migration?stage=`),
  `on_match` per table, a gate on earlier stages, Prepare folded into Create target, a 3-step
  project page. **test:** `tests/test_table_types.py`.

### No table looked like configuration
- **cause:** `DatabaseService` had no `fetchval`; the classifier's broad `except` swallowed the
  AttributeError. **fix:** added it. **test:** both DB classes must expose the same calls.

## 2026-12-02 — 16.0 -> 20.0: matching, transformations, transactions

Target owned by the template's role (Odoo could not see it); DB user checked on save; related
fields followed through the source; xmlid and unique-key matching; v16_to_v20 `account_account`
(code_store per company) and `account_reconcile_model`; wizard tables skipped; many2many rows
translated before matching; the whole run in one transaction with savepoints; order by
required FKs (no cycles); constraints re-added NOT VALID and validated. Details: the
"Fixes recorded in CLAUDE.md" section at the end of this file, and docs/ENGINE.md.

## 2026-08-03 — three tables that could never have succeeded

### `'True'` is not a boolean

**Symptom** — `mail_channel`: *invalid input for query argument $11 ... a boolean is
required (got type str)*.

**Cause** — every default is stored as text, because a text box is what you typed it
into. `mail_channel.active` held the default `True`, and asyncpg binds by Python type
rather than parsing, so the string never reached the column. (`'t'`/`'f'` is Postgres's
*text* spelling — correct in a dump or in psql, still a string as far as asyncpg is
concerned. What has to arrive is a Python `bool`.)

**Fix** — [pg_coerce.py](src/services/pg_coerce.py) now converts a typed string to the
column's type: booleans in every spelling Postgres accepts plus Python's own `True` /
`False`, `numeric`, `real`/`double precision`, `date` and `timestamp` (including a
trailing `Z`, which Python 3.10 rejects). A value it cannot parse is passed through so
Postgres can reject it naming the *value* rather than an argument position. Text columns
are deliberately excluded: there `''` is a value, not "no value".

This surfaced now because defaults on skipped columns had never been applied before.

### Writing a column the target does not have

**Symptom** — `res_partner has no column customer_rank in the target`, and the whole
table failed: 28 rows and 80 correct columns lost to one column that could never work.

**Cause** — the mapping named a column the target's `res_partner` does not have. That
happens for ordinary reasons: the column was dropped in the new version, or belongs to a
module installed in the source and not the target.

**Fix** — the engine reads the target's columns and leaves out anything the target does
not have, mapped or defaulted, then reports it. A run now shows a **Migrated with
adjustments** panel naming the column and the table, so the gap is visible instead of
being discovered later in the data.

**Test** — [test_columns_not_in_target.py](tests/test_columns_not_in_target.py)

### Rules v16 enforces that v12 never did — read from the target, not hard-coded

Two CHECK constraints, both added in v16, both against data v12 stored freely. The
source is not wrong — the rules changed. One row that predates the rule failed the
entire table.

- `mail_channel`: `CHECK (channel_type = 'channel' OR group_public_id IS NULL)`. v12
  defaults `group_public_id` to the Employee group on *every* channel, including the
  `chat` rows Odoo creates for direct messages — OdooBot's own is the first to fail.
- `res_users`: `CHECK (notification_type = 'email' OR NOT share)`. A share user has no
  Odoo inbox to receive anything in. v12 allowed `share = true, notification_type =
  'inbox'` and one real portal user had exactly that.

I first wrote one transformation per table. That answers two tables in one database and
nothing else, so it was replaced by [check_conform.py](src/services/check_conform.py),
which derives the answer from the constraint itself. A row that fails `CHECK (A OR B)`
has both sides false; the repair is whichever side is a **direct assignment**:

    ... OR X IS NULL       ->  set X to NULL
    ... OR X = 'literal'   ->  set X to that literal

Both are safe in the only way that matters: the value being replaced has no meaning
under the new rule. What it will **not** do is as important:

    ... OR X IS NOT NULL   -  would mean inventing a value
    ... OR NOT flag        -  would reclassify the record (a share user is not made
                              internal to satisfy a notification rule)
    ... OR X <> 'literal'  -  a thousand values would satisfy it; none is *the* answer
    AND, ANY(ARRAY[...]), function calls  -  not parsed at all

Those still fail, and should. Checked against every OR-constraint in a real v16
database: it acts on the two above and declines `ir_ui_view`, `ir_rule`, `res_partner`,
`mail_notification`, `mail_channel_member`, `bus_presence` and the rest.

Repairs are counted per constraint and reported — *"1 row(s) adjusted to satisfy
res_users_notification_type, a rule the source's version did not have"* — never applied
silently.

**Note a default cannot fix either case**: a default fills what is empty, and `'inbox'`
is not empty. Overriding a real source value is a different instruction, and not one
you would want applied to the rows that are already correct.

**Test** — [test_check_conform.py](tests/test_check_conform.py), including that a
boolean is never flipped and that an unparseable constraint is left alone.

**Verified on the real databases** — `res_users` went from *nothing migrated* (the
target held only the template's five users, none stamped) to all **14** source users
present and stamped: 9 inserted, 5 matched by login and updated, `jpaquete` switched to
`email`. `mail_channel`: 3 rows, no errors. `res_partner`: 28 rows, no errors.

---

## 2026-08-03 — the mapping was right and the column still came out empty

Four separate defects were in the way of one ordinary request: *fill
`faturaqui_saft_invoice.customer_id` from `partner_id`, and use a constant when the
source is empty.* Each one failed silently, which is why the screen looked correct.

### 1. One source column could only fill one target column

**Symptom** — `customer_id` was mapped to `partner_id`, `partner_id` was mapped to
`partner_id`, and the insert failed with
`null value in column "customer_id" violates not-null constraint`.

**Cause** — the engine took its column mapping as a `{source_column: target_column}`
dictionary. A dictionary cannot hold two entries under one key, so the second pair
overwrote the first and one of the two target columns quietly dropped out of the
migration. Nothing reported it: from the engine's point of view that column had never
been mapped.

A source column feeding two target columns is not exotic. A field that was renamed and
kept, or split in two, produces exactly this.

**Fix** — the mapping is keyed by **target** column: `{target_column: source_column}`.
That is the direction the domain runs in — a target column is filled from exactly one
place, a source column may fill several — so the shape itself rules out this bug *and*
its mirror image (two sources fighting over one target, which pairs or a list would
still let you express and would resolve silently, last one wins). The older engine in
[migration.py](src/services/migration.py) was already keyed this way; the two now agree.
Each source column is still read once however many target columns it feeds.
[table_migrator.py](src/services/table_migrator.py) returns `column_sources`;
`migrate_table` takes `column_sources`.

**Test** — [test_fan_out_columns.py](tests/test_fan_out_columns.py): both columns are
written, and the source column appears once in the `SELECT`.

**Verified on the real databases** — `faturaqui_saft_invoice`, 1094 source rows, 0
errors, all 1094 stamped. 1084 rows took `customer_id` from `partner_id`; the 10 rows
whose `partner_id` is NULL took the default `3`; `customer_account_id` — the column the
sync had marked skipped — holds its default `/` on every row. All three fixes below are
visible in that one result.

### 2. A default on a skipped column was thrown away

**Symptom** — a required column with no source. You type a default, it saves, the page
shows it, and the table still fails on not-null.

**Cause** — syncing a table's columns marks every target column with no same-named
source column as **skipped**. That is precisely the population that needs a constant.
And the code that built the migration's column list filtered skipped columns out
*before* it looked at their defaults. So the only way to fill such a column was also
the way guaranteed to do nothing.

**Fix** — `skip` now means "do not copy the source into this column". It no longer
means "leave the column out of the insert": a `default_value` always applies.
Additionally, choosing a source column or typing a default now clears `skip`
server-side, so the contradiction cannot be stored in the first place — the browser
used to try this and gave up if it could not read the row's styling.

**Test** — [test_column_defaults.py](tests/test_column_defaults.py).

### 3. A default did not fill a mapped column whose value was NULL

**Symptom** — column mapped, default set, row still NULL.

**Cause** — the default applied only to target columns that no source column was mapped
to. A mapped column counted as filled even when the value it was filled with was NULL.

**Fix** — a default fills any column that would otherwise be NULL, mapped or not. It
never overrides a value that is actually there. This is what makes
"use `partner_id`, fall back to the constant" work as one instruction.

**Test** — [test_column_defaults.py](tests/test_column_defaults.py), both directions.

### 4. Re-syncing a table silently undid your column decisions

**Cause** — the sync reset `skip` on every column it saw, existing rows included. Un-skip
a column, give it a source, press **Refresh from Database**, and it was skipped again.
The mapping on screen was no longer the mapping that would run.

**Fix** — the sync only decides `skip` for columns it has just created, or for columns
with neither a source nor a default (still untouched, so still following the schema —
which may have gained a matching column since the last sync). Anything you set is left
alone. [mappings.py](src/api/routes/mappings.py)

---

## 2026-08-03 — recreating the target left stale state behind

### Prepare refused the fresh database

**Symptom** — recreate the target, press **Prepare Database**, get *"Database was already
prepared!"* and have to find **Reset Preparation** before you can continue.

**Cause** — prepared state is recorded in two places. Recreating cleared the workflow's
copy but not the project's, and the project's is the one Prepare checks.

**Fix** — recreating clears both. [workflow_service.py](src/services/workflow_service.py)

### Saved matches pointed at rows that no longer existed

**Symptom** — none. That is the problem.

**Cause** — `id_mapping` records `{target_id: source_id}` pairs you confirmed in the
matching UI (res_users by login, and so on). Those target ids belong to the target as it
stood at that moment. Recreate the database and any id a previous migration inserted is
gone. A stale entry makes the source row look matched, so it becomes an `UPDATE` of an id
that does not exist: Postgres updates nothing, raises nothing, and the row is simply
absent. Verify would later report it missing with no failure anywhere to explain why.

**Fix** — only ids the target actually holds are honoured; the rest are counted as
`stale_id_mappings`.

**Test** — [test_stale_id_mapping.py](tests/test_stale_id_mapping.py)

### Does recreating lose my mappings?

**No.** Table mappings, column mappings, matching criteria and defaults live in the
tool's own database (`migrator`), not in the database being built. They describe the two
schemas, so they survive any number of recreates. What is reset is state that describes
the copy you just threw away: prepared flags, migrated/failed table lists, the last
error, and stale entries in the saved id matches.

---

## Earlier

- **Blocked RPC is diagnosed, not repeated.** `RPC call on X is not allowed` is answered
  by reading the Odoo database over Postgres — is `rpc_helper` installed here, does its
  access group exist, is your login in it — and turning that into steps.
  [odoo_access.py](src/services/odoo_access.py)
- **Verify.** Counts source rows against distinct `x_legacy_id` in the target, per table.
  Link tables have no stamp, so they are compared by row count and labelled as
  indicative rather than exact. [verify.py](src/services/verify.py)
- **Field defaults from three sources**, in order: the target's own schema, a live Odoo
  over XML-RPC, and Odoo's source code. [schema_defaults.py](src/services/schema_defaults.py),
  [source_defaults.py](src/services/source_defaults.py)
- **Failures are explained**, not pasted: not-null, missing column, check constraint,
  unique violation, FK violation, json syntax and argument type each get a cause and a
  suggested fix. [error_report.py](src/services/error_report.py)
- **Templates are copied without stopping Odoo.** `ALLOW_CONNECTIONS false`, terminate,
  copy, always unblock. No SQL by hand. [pg_admin.py](src/services/pg_admin.py)
- **Odoo's own tables are skipped** by rule, not by name-by-name choice.
  [system_tables.py](src/services/system_tables.py)
- **Batch size is a project setting**, default 10,000 rows per `executemany`.

---

## 2026-08-03 — verifying what a reference *means*, not what id it holds

**Verify References** (on the tables page) follows every foreign key of every migrated
row and compares what it points at — by the parent's own `code`, `login`, `key` or
`name`, never by id.

**Why id comparison is worthless here.** A parent table nobody migrates keeps whatever
ids the new version ships, and those move. Measured on the real pair:

```
res_country_state    v12: 709 rows     v16: 1667 rows
ids present in both: 709
  identical:                     633
  SAME id, DIFFERENT state:       76      (~11%)
```

v16 inserted three Papua provinces at ids 637–639 and every Indonesian state after them
slid along — `id 640` was Sulawesi Tengah and is now Riau. A partner carried across with
`state_id = 640` is silently in the wrong country: no error, no constraint violated, and
a row-count verification passes.

**What it found on the first run.** `res_partner`, 15 foreign key columns, 175 rows
followed:

```
OK  company_id      -> res_company.name          51 rows
OK  country_id      -> res_country.code          36 rows
OK  state_id        -> res_country_state.code    15 rows   <- Lisboa and Madeira, correct
OK  parent_id       -> res_partner.name          13 rows
!!  external_report_layout_id -> ir_ui_view.key  51 of 51 wrong
        source row 54: 'web.external_layout_standard' -> 'web.benchmark_suite'
```

Every migrated partner's report layout points at a completely unrelated view. Nothing
would ever have reported it.

It is a check, not a repair: what it finds needs a decision — remap the column, migrate
the parent table too, or accept it — and that decision is the operator's.

**Test** — [test_verify_refs.py](tests/test_verify_refs.py), including that `code` wins
over `name` (names are translated and became jsonb in v16), that a v16 `{"en_US": ...}`
compares equal to a v12 string, and that a parent with no natural key is skipped rather
than guessed at.

---

## Fixes recorded in CLAUDE.md up to 2026-12-04 (moved here verbatim)

**Fixed (2026-07, verified in source before and after):**
- Prepare seeded `x_legacy_id = id` on every template row — the false-match corruption above.
- The transformation registry's output was **discarded entirely**: the written row was built
  only from `column_mapping`, so a computed target column with no source column (the whole
  point — e.g. v16 `account_type`) never reached the INSERT and the library default overwrote
  it. Every migrated account got `asset_current`.
- `preview_matching` truncated to `matches[:100]` while the UI posts that list back as the
  authoritative `id_mapping` — past 100 matches the rest were re-inserted as duplicates.
- `shuffle-ids`/`prepare-database` returned `success: True` over failed operations, and
  prepare set `is_prepared = True` (showing "✓ ready", blocking retry) when every table errored.
- `create_legacy_id_columns` raised `NameError` (`len(skipped)` vs `skipped_tables`).
- `GET /api/projects/count` → 422; the route now exists and is declared above `/{project_id}`.
- `POST /projects/{id}/edit` 500'd with `UnboundLocalError: templates` for any missing project. The
  handler rebound `templates = request.app.state.templates` near its end, which made the name local
  for the *whole* function, so the earlier 404 branch referenced it before assignment. The route
  functions are nested inside `create_app` and already close over `templates` — never rebind it.
- Create/Recreate Database died on `source database "..." is being accessed by other users` whenever
  an Odoo was running against the template. `pg_admin.py` had been written to solve exactly this but
  was imported by nothing; both callers now use it. Verified against a template with 30 live Odoo
  sessions: the copy succeeds and the template is left accepting connections again.
- (2026-12-02) The target created by Create/Recreate Database was **owned by the superuser** that ran
  the copy, so the Odoo serving the template could not see it - Odoo lists only databases owned by
  its own role, and `/web/login` redirected to the database selector. `copy_database` now defaults
  `OWNER` to the template's owner (an explicit `owner=` still wins). Pinned by
  `tests/test_pg_admin_owner.py`.
- (2026-12-02) A wrong DB user was **accepted on save** and only failed stages later - typically the
  Odoo login (`admin`) typed where the Postgres role belongs. Saving (create and edit) now runs
  `src/services/connection_check.py` and refuses to store a project whose source, template or
  target connection fails, naming which and why. A target that does not exist yet is fine (stage 0
  creates it); then only its credentials are checked, against the template db on the same server or
  `postgres`. Recreate Database also checks the target DB user exists *before* dropping anything.
  The form field is labelled **DB User** with a hint. Note: where `pg_hba` trusts localhost, a wrong
  *password* is still accepted - only the role is checked. Pinned by `tests/test_connection_check.py`.
- (2026-12-02) **Load both** (`projects.py` `load-both`) created column mappings without the target's
  `data_type` / `is_nullable`, so every target-only column showed as type "unknown" and nullable - a
  NOT NULL column with no source (v18+ `res_partner.autopost_bills`) got no REQ badge and failed only
  at INSERT. It now stores both, and a re-run refreshes them on existing columns (schema facts only;
  source/default/skip decisions are untouched). The column table also shows a required column with
  no source and no default in red **even when skipped** - skipping does not exempt it from NOT NULL.

**Fixed 2026-12-02 (were listed under "Still live"):**
- (Fixed 2026-12-02) **Transactions.** The full run (load + id repair + validation) is one
  transaction (`DatabaseService.atomic()` -> `TransactionalDb`), committed only at the end; each
  table is a savepoint, rolled back alone if it fails. The per-table Migrate is one transaction too.
  Every statement runs in its own savepoint, because one failed statement aborts a Postgres
  transaction even when the code catches it on purpose. Consequence: other connections (the UI's
  counts) see a full run's rows only when it finishes; per-table outcomes are recorded only then.
- (Fixed 2026-12-02) `_recreate_constraints` swallowed failures, so an FK whose rows still held
  source ids was dropped for good. It now re-adds such a constraint `NOT VALID`; the run validates
  every NOT VALID FK after the id repair and reports what still fails ("lost" only if even NOT
  VALID fails).
- (Fixed 2026-12-02) **Order by required FKs only** (`fk_graph`, `ForeignKey.is_required` from
  `attnotnull`). Counting optional FKs (`create_uid` on every table) put 47 Odoo tables in one cycle
  and their order was arbitrary (`account_move` before `res_partner`). With required FKs only,
  Odoo 20 has no cycle. Optional FKs are translated by the repair pass, which now also translates
  links into tables the template owns (not migrated) through their xmlid (phase 2b).
- (Fixed 2026-12-02) M2M link rows are now **translated before matching**: each FK column's source id
  becomes the target id through the parent's `x_legacy_id`, then its xmlid (template-owned parents:
  groups, tags...). Rows with an id that has no counterpart are left out and counted, never written
  with source ids. Before this, `account_account_account_tag` inserted 8 links on the wrong accounts
  and treated 5 as "already there" by coincidence of numbers. Still true: the remapper skips link
  tables (no `x_legacy_id`), so a link table migrated *before* its parents loses those rows - parents
  first. And their synthetic `_source_id` uses
  per-process-salted `hash()` so it means nothing across runs. Re-inserting is fixed: with no `id`
  column, the mapped columns *are* the natural key, so `migrate_table` matches on all of them and a
  second run recognises existing links instead of failing on the primary key.
