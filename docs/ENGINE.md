# Engine reference

Detailed behaviour of the migration engine, moved out of CLAUDE.md (2026-12-04) so every
session does not have to load it. Read the section for the area you are changing; keep it
current when you change that area. Overview, rules and current state: [CLAUDE.md](../CLAUDE.md).

## The knowledge base — mappings and defaults travel together

The knowledge of how to migrate a version pair lives in three places:

| What | Where | Scope |
|---|---|---|
| table + column mappings | metadata db (`table_mappings`, `column_mappings`) | per project |
| field defaults | `defaults_library/user_defaults.json` | **global**, gitignored |
| matching rules | `defaults_library/user_rules.json` | **global**, gitignored |

Stand the tool up on another PC and you get an empty database and two missing JSON files —
none of it. So they move as one bundle:

```
GET  /api/knowledge-base/projects/{id}/export   -> bundle JSON (commit this)
POST /api/knowledge-base/projects/{id}/import   -> apply to a project
```

A bundle is keyed **entirely by table and column name** and carries **no ids and no
credentials**. That is deliberate and load-bearing: primary keys are project-specific, so a
bundle keyed on ids could not apply to another machine's database at all. It is safe to
commit, diff, and share; `tests/test_knowledge_base.py` pins both properties.

Import fills gaps by default and leaves existing decisions alone; `?overwrite=true` lets the
bundle win. A version-pair mismatch warns rather than blocks.

**Known gap:** the two libraries are global — see the `defaults_library` entry under *Still live*
for what that costs and why it has not bitten yet.


## Skipping Odoo's own tables

The target came from a fresh template, so every table the framework builds for itself is already
present and correct there — copying the source's v12 versions over them is at best a no-op and at
worst destructive. `src/services/system_tables.py` classifies them, and
`POST /api/mappings/projects/{id}/skip-system-tables` (with `dry_run`) marks them skipped. Three
rules in priority order: `KEEP_ALWAYS` (tables that *look* like framework and are not —
`ir_attachment` holds client files, `ir_property` their defaults, `ir_sequence` their numbering)
beats `SKIP_EXACT` beats `SKIP_PATTERNS`. **Unrecognised tables are kept**: a table wrongly skipped
is silent data loss, one wrongly migrated is visible and fixable. For calibration, on a v16 target
carrying `base` + `mail` + one business module it skipped 124 of 199 tables.

**Wizards are recognised from the catalog, not by name** (`system_tables.wizard_tables`, added
2026-12-02): every model with `ir_model.transient = true`, and every many-to-many link table with a
transient model on either side (`account_account_account_merge_wizard_rel`), read from the target.
Skip system tables applies it before the name rules (the dry run gives each table's reason), and
Load both creates wizard tables already skipped, so a new project never sets them to migrate. A link
table also declared by a field between two real models is not treated as a wizard's.

## Reading the two databases

`GET /api/projects/{id}/odoo-report` (UI: "Database Report" on the project page) reports each side's
size, table count, installed modules and estimated rows, and diffs the module lists. Modules
installed in the source and missing from the target are the actionable finding — their tables have
nowhere to go — and it is far easier to read there than to infer from an unmapped table three stages
later. Row counts come from `pg_class.reltuples`, an estimate: exact `count(*)` over hundreds of
tables would scan the whole database on every page load.

## Type coercion — v16 turned translated fields into jsonb

`src/services/pg_coerce.py` reshapes a source value to fit the target column before asyncpg sees
it. The big case: Odoo 16 moved every `translate=True` field from `varchar` + `ir_translation` rows
to a single `jsonb` column keyed by language, so v12's `name = 'Access Rights'` must become
`{"en_US": "Access Rights"}`. Without it `res_groups`, `mail_template`, `mail_message_subtype`,
`mail_activity_type` and `ir_cron` all fail with `invalid input syntax for type json - Token "..."
is invalid`. It also fixes `int` into a `text` column, whose error names an argument position
(`invalid input for query argument $16`) rather than a column. Re-running is safe: a value that
already parses as a JSON *object* is passed through, not double-wrapped.

Only lossless, unambiguous conversions belong there. Anything requiring a decision about *meaning*
— a renamed column, a v12 boolean becoming a v16 rank — is a transformation in `src/transformations/`.

## Stored related fields — followed through the source, from the target's own definition

Newer Odoo stores fields older versions only computed: v17 made
`account_bank_statement_line.journal_id` a stored, required column
(`related='move_id.journal_id'`), which v16 reached through the move. `src/services/related_fields.py`
reads `ir_model_fields.related` from the **target** and follows the same path in the **source** with
`LEFT JOIN`s in the source query, so nothing is configured per table, client or version. The value
read is a *source* id like any copied FK, so the normal remap converts it once the parent is
migrated (parents first). Precedence: operator's source column > operator's default > related path
> library defaults - a related path never overrides an explicit choice. The first step follows the
operator's column mapping (a renamed many-to-one still works) and is expanded through other related
fields when the source lacks it. Unfollowable paths are reported as run warnings and left empty,
never guessed: steps that are not a stored many-to-one in the source, `_inherits` delegation
(`res_users.tz` lives on `res_partner`), and values computed in Python. Only real target columns
count (`store` is also true for attachment-backed `image_*` fields). The column page shows
`↳ move_id.journal_id (related, from Odoo)` and does not flag such a NOT NULL column red.
On 16→20: `account_bank_statement_line.journal_id`/`company_id` and `account_move_line.invoice_date`
are followed; `mail_activity.user_tz` and `product_product.is_favorite` are reported. Pinned by
`tests/test_related_fields.py`.

## No criteria set — the target's own unique key recognises template rows

With no matching criteria, every source row used to be inserted as new and the target's unique key
rejected the ones the template already had (`account_payment_method_name_code_unique`). Now
`table_migrator` falls back to a unique key read from the target (`src/services/natural_keys.py`):
plain unique indexes only (no partial, no expression), every column filled from the source, and
**no column holding an untranslated record id** - FK columns come from both `pg_constraint` and
Odoo's `many2one` fields, because a source id and a target id are different numberings and
`(code, company_id)` could match the wrong row by coincidence. Since 2026-12-09 an FK column the
load translates before matching (single-column FK, parent already in the target) counts as safe:
`res_users_settings` has only `UNIQUE (user_id)` and the template already holds admin's row.
Keys with any other id column are used only for rows where those ids are EMPTY
(`null_only`: an empty id is the same in both numberings - ir_filters' module filters have
no action_id). Since 2026-12-18 an expression index counts when each element is a column,
`COALESCE(col, const)` or `lower(col)`; a COALESCE'd column matches empty = empty
(`null_equal`, taken from any unique index on the same columns - ir_filters has a plain
constraint and the COALESCE index side by side). Narrowest safe key wins; operator criteria
always win. Each run says which key it used. Pinned by `tests/test_natural_keys.py`.

## Ids of new rows (2026-12-11)

A new row keeps its source id when the target does not hold it (sale order 7 stays 7, gaps
included); ids the template uses get a new one. Rows keeping their id are inserted first, then
the id counter is moved past the highest id, then the rest draw new ids - so nothing collides
and Odoo's next record does not either. x_legacy_id is still written (equal to id when kept);
all translation goes through it, never through "same number".

## Finalize - "model + number" links (2026-12-11)

`src/services/finalize.py`, run after the last stage. Finds tables with an integer `res_id`, a
`res_model`/`model` column and `x_legacy_id`. For each migrated row it reads the **source row**
(by x_legacy_id), renames the model (`registry.get_model_renames`), translates `res_id` with the
same chain as FKs (x_legacy_id, xmlid incl. version renames, ISO code), and removes rows whose
model is gone or whose record is not in the target. Never translates a value already in the
target, so running it again is a no-op. One transaction, savepoint per table.

## Lines of matched parents (2026-12-11)

`migrate_table(matched_lines=)`: for a table with an owner column (required, single-column FK,
`ON DELETE CASCADE`, to another table), a parent "has template lines" when the target holds rows
for it with empty `x_legacy_id` that no source row matched in this run. A *new* source line of
such a parent is: written next to them (`add`), not written (`keep_template`), or written after
those template lines are deleted (`replace`). Re-runs behave the same (kept lines stay
unclaimed, replaced ones are gone, migrated lines match by x_legacy_id). Default per table in
`table_types.DEFAULT_MATCHED_LINES`, operator choice on the Tables page wins. The report counts
parents and lines for each case.

## Reference records: not migrated, links translated by ISO code (2026-12-11)

`res_currency`, `res_country`, `res_country_state`, `res_lang` are system tables (the target ships
them). Links into them are translated by `_id_translation`: x_legacy_id, xmlid, then
`reference_keys.code_matches` - currency ISO code (`name`), country ISO `code`, state = **country
ISO code + state code** (the country's id differs per database), language `code`. Case-insensitive;
an ambiguous target code is not used. Covers hand-made records (no module xmlid). On the 16->20
demo pair everything used by data translates; 127 v16 states have no v20 counterpart by xmlid or
code (Odoo re-keyed SA and VN, renamed IN Orissa OR -> Odisha OD, merged IN DD, dropped 2 EG) and
ZWL became ZWG - a link to one of those is left empty and reported. Renames like OR -> OD could be
added as version knowledge when a client needs them.

## xmlids Odoo renamed (version knowledge, 2026-12-11)

`registry.register_xmlid_renames(src, tgt, fn)`; `_xmlid_matches(..., versions)` tries the exact
module.name first, then `fn(module, name, company_map)` candidates, used only when exactly one
exists in the target. Threaded through `_id_translation` and `resolve_pending` so FK translation
finds renamed parents too. 16->20 (`v16_to_v20/xmlids.py`): Odoo 17 moved chart-of-accounts
records from `l10n_*.<company>_X` to `account.<target company>_X`; records shared in 16 (tax
groups, no company) become `account.<company>_X`. On the demo pair: accounts 32/37, taxes 2/2,
tax group 1/1 (the other 5 accounts have no v20 xmlid: matched by code or inserted). Journals: a v16
source has **no journal xmlids** (16 created them in code; 20's `account.1_sale` etc. are new), so
they are matched by the rule library's `code` + `company_id` (unique per company in every
version): 6/7 on the demo pair, the cash journal CSH1 has no v20 counterpart and is inserted. Before this,
taxes matched only because a raw copy of `ir_model_data` had put the source's xmlid into the
target with coincidentally equal ids; `ir_model_data` is now a system table.

## xmlid matching, company-dependent JSON, transformation hooks (2026-12-02)

- **xmlid layer** (`migration_service._xmlid_matches`): after `x_legacy_id` and the saved
  `id_mapping`, before criteria, a source row whose xmlid (`module.name`) also exists in the target
  is matched to that row. Module-shipped records keep their xmlid across databases while ids and
  names differ (`base.main_company`: "YourCompany" vs "My Company" - name criteria would have
  inserted a second company). `__export__`/`__import__` xmlids are per database and ignored.
- **Company-dependent JSON matching** (`_match_keys`): a JSON-object match value compares entry by
  entry, so source `{"1": "101000"}` matches a target `code_store` that holds that entry even if the
  account is shared with other companies. Scalars compare as text, as before.
- **Transformation hooks** (`BaseTransformation`): `prefetch(source, target)` loads lookups once
  and raises to stop the table rather than guess; `after_migrate(source, target, dry_run)` writes
  what rows cannot carry and returns notes; `default_matching_columns` supplies criteria when the
  operator set none (operator criteria win). `src/transformations/lookups.company_map` gives
  source->target company ids (migrated `res_company` first, then the same xmlid).
- **v16_to_v20/account_account**: `code`+`company_id` -> `code_store {target company: code}`,
  `deprecated` -> `active`, a row per account in `account_account_res_company_rel`, criteria
  `code_store`. Never merges accounts across companies. On a v16 demo chart against a v20 template:
  43 source accounts -> 40 matched, 3 inserted. Watch for criteria set to `["id"]` (the "Use ID" preset) - they win over
  the knowledge and match unrelated accounts by number.
- **Suggested criteria come from one place** (`src/services/criteria_suggestion.py`), used by both
  the table page (`suggest-rule`) and Auto-map: version knowledge first, then the rule library, and
  only if every column exists in the target table and none is `id`. The built-in
  `account_account: code + company_id` rule is therefore still offered for 12->16 but not for a v20
  target, where it would have matched nothing and overridden the knowledge. The page says
  "Used automatically" for a knowledge suggestion. The "Use ID" preset was removed, and the two
  `id` rules it had saved into `user_rules.json` (account_account, res_partner) were deleted
  (backup in /tmp, 2026-12-02).

## Units of measure 16 -> 20, and matched rows that keep the target (2026-12-14)

Two kinds of matched row: **overwrite** (the source's values win - partners, journals, taxes)
or **keep target** (the template's configuration stays, only the `x_legacy_id` stamp is written).
`table_types.DEFAULT_ON_MATCH` puts `uom_uom`, `res_groups`, `ir_cron` in the second kind by
default (the operator's choice on the Tables page still wins; the "default" option shows what it
resolves to, `table_migrator.default_on_match_for`).

Why for units: v16 `factor` = "my count per reference unit" (Dozens 1/12), v20 `factor` = computed
"root units per me" (Dozens 12) and `relative_factor`/`relative_uom_id` are new; overwriting gave
Dozens = 1 Unit, kg = 1 g. Units only the source has are converted (`v16_to_v20/uom_uom.py`):
`relative_uom_id` = the v16 category's reference unit (translated), `relative_factor` = 1/factor,
reference units become roots; the v16 `factor` is never copied; `after_migrate` computes v20
`factor` = relative_factor x parent factor and `parent_path` over the whole table, like Odoo
(no-op on a correct template - checked on the v20 template: 0 rows changed). v16 `rounding` has no
v20 column and is dropped. xmlid renames `uom.uom_square_meter` / `uom_square_foot` ->
`uom.product_uom_square_*` (`xmlids.RENAMED`) stop m² / ft² being inserted twice.

## Full run - one transaction, all-or-nothing (2026-12-14)

`services/full_run.py`. Single buttons: each stage is its own transaction and commits without
a failed table. Full run: Recreate target and Map tables first (a database cannot be created
inside a transaction), then stages 1-3 and Finalize on ONE `target_db.atomic()` transaction,
`run_migration(..., tx, stage=n)` per stage exactly as the buttons do. Table savepoints keep the
run going after a failure; from then on `rehearsal=True` (the earlier-stage gate only warns) and
Finalize is skipped; at the end `RollbackRequested` undoes everything if anything failed. Run-log
entries for the stages / Finalize are written only after the commit. Id counters are not rolled
back (rows needing a new id start higher after a rolled-back run).

## Progress and timings inside a table (2026-12-14)

`migrate_table(on_progress=...)` reports through `PhaseClock`: reading the source,
transforming, translating links, matching, writing N / M new rows (after each batch), updating,
linking (references to the same table), restoring constraints, finishing. The runner shows it
as the status line (`[i/n] table: ...`); per-phase seconds land in `TableResult.timings`, and a
table over 5 s gets `- 25s: writing 11s, linking 8s` on its log line. A progress callback that
raises is ignored - progress never stops a migration. Rows are coerced once each before the
INSERT (`coerce_row` per column made wide tables 24-100x slower to prepare).

## Files - the filestore (2026-12-14)

`services/filestore.py`, step 5 on the project page - manual only (the button; Full run does
not copy files, by choice: the operator decides when). Attachment
contents are files under `<data_dir>/filestore/<db name>/`, named by content checksum
(`store_fname`), so migrated rows already name the right file; the target folder only needs
the files. rsync (`--ignore-existing --files-from=-`) copies what the target database references
and lacks - never the whole folder, never replacing a file (the template's wins). Source: local
or SSH (key login, rsync on the remote); target: local. Runs as the tool's user, no Docker.
Recreate target copies the database, not its folder: files from an earlier cycle stay (harmless).

## Version steps - the source brought up one version at a time (2026-12-18)

Knowledge per version **pair** (`transformations/v12_to_v16`, `v16_to_v20`) does not scale:
10->16, 11->17, 12->16... would each repeat the same facts. Version knowledge is now kept per
**single step** and applied to the data **in order**:

    source --copy--> migrator_staging_p<id> --10->11--> --11->12--> ... --15->16-->
                                     then Map tables / stages / Finalize copy it (16 -> 16)

- **Where:** `src/knowledge/v<N>_to_v<N+1>/<module>.py`, each defining `KNOWLEDGE = Knowledge(...)`:
  facts (module/model/table/field/column/xmlid renames, value maps), an optional SQL
  `procedure` for restructurings (merges, splits), `checks`, `status` draft|verified, `source`,
  `notes` (known gaps). `base.py` of each step (module renames/merges) is generated from
  OpenUpgrade's apriori.py by `scripts/knowledge_from_apriori.py`; module files are written by
  hand from OpenUpgrade's migration scripts.
- **OpenUpgrade is the specification, not the code** (it is AGPL-3): facts are read from it,
  SQL is ours, with tests.
- **Runner:** `services/version_steps.py`. A step = one transaction: base's module renames and
  merges, then the facts + procedure of every *installed* module (base always), then the
  checks: `ALWAYS` (partners, attachments, messages, journal debit/credit) plus the module's
  own, measured before and after; any difference or error undoes the whole step and stops.
  `x_migrator_version` in the staging db records the version reached: a rerun continues,
  never repeats. A step with no knowledge still advances (reported as "no knowledge yet" -
  tables changed in it arrive in their old shape).
- **Project step 0, Upgrade source** (`POST /api/workflow/projects/{id}/upgrade-source`): drops
  and re-copies the staging db from the ORIGINAL source every time, runs the steps, and when
  all went through switches `source_db`/`source_version` to the staging copy, keeping
  `original_source_db`/`original_source_version`. A failed rerun switches back to the
  original. The client's source is only read. Then Create target, Map tables, stages as usual.
- **Generated facts:** `scripts/knowledge_from_openupgrade.py <openupgrade dir> <N>` writes
  `v<N-1>_to_v<N>/<module>__openupgrade.py` for every module OpenUpgrade has a script for:
  the literal lists given to rename_models/tables/fields/columns/xmlids, read as data
  (ast), never code. Renames to `old_*` / `*legacy*` are OpenUpgrade setting data aside for
  its own procedure - left out. Every other function of the script is listed in `notes` as
  "not ported"; a hand-written `<module>.py` that ports one says so in `ports`, and each step
  report counts what is still not ported for the installed modules (`gaps`). Clones live in
  /mnt/disk2/work/openupgrade/<branch> (sparse: migration scripts + apriori only).
- **What matters for this client** (`services/knowledge_relevance.py`): during each step,
  before it changes anything, every OpenUpgrade function still not ported is read from the
  clone; the tables it *drives* (after FROM / UPDATE, and model names - not JOINs, which are
  lookups) are counted in the staging copy. needed = some driving table holds client rows;
  skipped = all empty / Odoo furniture / never copied by the project (Map tables typed them
  system/wizard/lookup - NOT "excluded": account_invoice is excluded yet feeds the merge);
  unknown = no table readable. In the step report (`relevance`). A real 10 -> 16 db: 529 not
  ported -> 274 needed, ~half of them only fill stored computed fields (to be covered by one
  Odoo recompute step in the target rather than ported one by one).
- **Order inside a step:** every file's renames first, then every procedure (as
  OpenUpgrade's pre-migration renames precede its procedures). Checks for "nothing left
  without X" use `none_left()`: neutral when the table does not exist.
- **Hand-written ports so far:** 10->11 base_automation, base (crons -> server actions);
  11->12 product, stock, auth_signup, project (own name/partner/company); 12->13 account
  (invoices merged into their moves; drafts/cancelled get amounts + receivable/payable
  line), stock (sequence_code); 13->14 account (renames; payments and statement lines are
  entries; line currency; reconcile amounts per currency; is_reconciled/is_matched);
  14->15 mail (channel followers removed); 15->16 account (`account_type` - xmlid, else
  kind, else group - include_initial_balance, internal_group; `display_type`), analytic
  (plan 'Default' for accounts without one; `fill_analytic_distribution` - json from the
  analytic account + tag distributions, used by account / sale / purchase / hr_expense),
  utm (title).
- **Model rename** rewrites every text column named model/res_model/relation/src_model/
  model_name/res_model_name, translations (`model,field`), and the model's/fields' xmlids.

## Records in use are active (Finalize, 2026-12-18)

`services/in_use.py`: tables not migrated (lookup/system - currencies, routes...) keep the
template's `active`. A row such a table holds that a migrated row points to (single-column
FK) and that is archived is made active - the client's USD invoices need USD usable. Never
an ir_* table, never a migrated one (its `active` came from the source). Reported as
`unarchived` in the Finalize result.

## Crons - off until the operator says so (2026-12-15)

`services/crons.py`. Every `ir_cron` row of the target is inactive from Create / Recreate target
on, and again after each stage and Finalize (a stage inserts the source's jobs active). Before
switching off, the intended state is kept in the target's `x_migrator_cron_hold` (cron_id,
active, origin): source's `active` when the cron came from / matched the source (x_legacy_id ->
source ir_cron.id), the template's otherwise. "Activate crons" (step 6) restores it and moves a
past `nextcall` to now. The table goes with the target on Recreate.

## `on_existing` — when the template's row should win

A matching rule may set `on_existing="skip"` so a source row that matches an existing target row
leaves it alone instead of overwriting it. `ir_config_parameter` and `ir_model_data` use it: their
target values belong to the new version. Note `ir_config_parameter` must match on `key` **alone** —
that is its unique constraint (`ir_config_parameter_key_uniq`). Matching on key+value fails to
recognise a parameter whose value differs and then inserts a duplicate key, which is the exact error
the rule exists to prevent.

## Field defaults — three sources, cheapest first

**Since 2026-12-18 Map tables fills them** (4th call of the button: project-wide
fetch-defaults), and **Odoo itself answers first**: `services/odoo_shell.py` runs a read-only
`odoo shell` in the target version's dev container (`odoo<major>0_dev`, or
MIGRATOR_ODOO_CONTAINER) on the target db and calls `default_get` for every mapped model -
superuser, no login, nothing committed. Needed because the operator's Odoo loads OCA
`rpc_helper` process-wide: it refuses RPC for every user outside `rpc_helper.group_xmlrpc_access`,
even on databases that do not have the module, so XML-RPC as admin fails per model.
Record defaults are stored as `ref:module.xmlid`, dates as text. XML-RPC (project's live Odoo
URL) is the fallback when no container runs; schema and source fill what Odoo did not.
Source reading (`source_defaults.py`) now also knows Odoo's everyday callables (current
company -> `ref:base.main_company`, user -> `ref:base.user_admin`, today/now -> `=today`/`=now`
resolved at load, `x or 'UTC'` -> the literal) and reads the target version's clone in
/mnt/disk2/work/odoo/<version> when the project's own path is not readable here.
A real 10 -> 16 project: 46 required columns without a value -> 9, all version knowledge.


A default may name a record by xmlid - `ref:base.user_admin` - resolved per target from its
`ir_model_data` (`resolve_ref_defaults`); never put a record id in a library default.

`POST /api/mappings/tables/{table}/fetch-defaults` (UI: **🎯 Fetch Defaults** on a table's mapping
page) fills empty `ColumnMapping.default_value` for columns with no source column.

1. `src/services/schema_defaults.py` reads the target's own
   `information_schema.columns.column_default`. Exact, no credentials, works offline, cannot
   disagree with the target. Only fixed literals are used — a `nextval(...)` or `now()` describes
   how to *make* a value and would otherwise be written into a mapping as the literal text.
2. A live Odoo via XML-RPC `default_get`, for defaults computed in Python that never reach the DDL.
   Optional and layered on top; if it is missing or refuses, the schema defaults still apply and the
   reason is reported as `odoo_warning` rather than failing.
3. `src/services/schema_defaults.py`'s counterpart `src/services/source_defaults.py` parses the
   **target version's Odoo source** (`Project.odoo_source_path`, comma-separated addons paths) with
   `ast` — not regex: a field definition spans lines and nests brackets. Only *literal* defaults are
   returned; `default=lambda self: ...` needs a live ORM and is what source 2 is for. Point it at a
   checkout of the **target** version — a v12 checkout answers v12's questions.

Expect little from source 1 on business models — Odoo declares almost all defaults in Python, so
`res_partner` has none in DDL while `ir_module_module` has six. That is exactly the gap source 3
fills: `mail_activity_type.chaining_type` is NOT NULL with no DDL default, and the source says
`default="suggest"`. The endpoint also returns NOT NULL columns with no default at all, which are
the ones that *must* be mapped.

**`OdooDefaultsService` used to swallow every exception and return `{}`**, so a refused RPC call was
indistinguishable from a model with no defaults and the UI reported success having done nothing. It
now raises. Note `rpc_helper` (in `tkopen-tko-apps-private`) refuses all RPC for users who are
neither `SUPERUSER_ID` nor in `rpc_helper.group_xmlrpc_access` — authentication succeeding says
nothing about whether calls will be allowed.

## One process, one loop — and what that costs

The app is a single uvicorn worker and the migration runs as a background task on the same event
loop, so a long run competes with the UI. Two consequences worth knowing before "the UI froze" is
diagnosed as a bug:

- **`reload` is off by default; opt in with `RELOAD=1`.** Saving any file mid-migration makes uvicorn
  begin a graceful shutdown and refuse every request until the run finishes — the whole UI freezes
  with no explanation.
- **Adding workers is not the easy fix.** The operation registry behind the progress bar is an
  in-memory dict, so a second worker would not see the first one's operation and polling would break.
  Moving the run to a worker process means moving that state into Postgres.

Loading is batched: `_bulk_insert`/`_bulk_update` use `executemany` in chunks of
`Project.batch_size` (default 10000, editable per project under *Migration Tuning*). Bigger means
fewer round trips; smaller bounds the memory of one batch and hands the loop back more often. Note
`_drop_constraints`/`_recreate_constraints` take `ACCESS EXCLUSIVE` on the table, so anything else
touching it blocks in Postgres regardless of what Python does.

## Schema changes without alembic

`init_db()` runs `create_all` and then `_add_missing_columns`, which adds model columns the live
tables lack. It handles the only safe case — a **new nullable-or-defaulted column** — and
deliberately does nothing else: no drops, no type changes, no renames, and it skips a NOT NULL
column with no server default rather than failing on existing rows. Anything beyond that still
needs a real migration and a decision about the existing data.

## Ordering constraints — violating these corrupts data

1. Template→target copy precedes everything.
2. `create_legacy_id_columns` must precede migration — nothing can be matched or remapped
   without `x_legacy_id`.
3. **Parents before children**, per `fk_graph.migration_order`. The FK remap of a child
   needs its parent's `x_legacy_id` map to already exist.
