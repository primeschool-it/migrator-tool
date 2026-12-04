# migrator-tool

**Standalone project.** Skip the `~/Dropbox/Projects/PROJECT-HUBS` session-start ritual from the global `~/CLAUDE.md` — this project has no Hub and no relationship to any other project on this machine. Everything you need is here. Do not pull context from, or write files into, other projects.

## Start here — handoff for a new session / another PC (written 2026-12-04)

Read this section first, then the rest of this file, then [MIGRATION_PLAN.md](MIGRATION_PLAN.md)
and [ISSUES.md](ISSUES.md). Update this section whenever the state below changes.

**One brain for every PC.** The user works on this project from several computers and wants
every session to think the same way. So **the repo is the only memory for this project**:
anything learned - a preference, a decision, a trap, the current state - goes into this file
(or ISSUES.md / MIGRATION_PLAN.md) and is committed and pushed, never only into Claude's
per-machine memory (`~/.claude/.../memory`), which other PCs cannot see. At the start of a
session: `git pull` first, so you read what another PC learned. At the end of a change: note,
commit, push. If a machine-local memory about this project exists, move its content here.

### Where the work stands

- Branch **`claude/critical-bug-fixes`** is the real line (not `origin/main`, see Repo below).
  Commits of 2026-12-04: `d320e77` (16->20 matching, transformations, transactions) and
  `5246d57` (table types, stages, FK translation at load time, 3-step UI).
- **Pushed** to GitHub on 2026-12-04 (`git pull` on any PC gets everything).
- **Push access per PC:** the repo belongs to the GitHub account `primeschool-it`. A PC whose
  default SSH key belongs to another account (the first PC's is `yk2kus`, no write access) gets
  its own key for this repo only:
  `ssh-keygen -t ed25519 -C "<pc name>" -f ~/.ssh/id_ed25519_github2`, add the `.pub` at
  github.com/settings/ssh/new while signed in as `primeschool-it`, then in the repo
  `git config core.sshCommand "ssh -i ~/.ssh/id_ed25519_github2 -o IdentitiesOnly=yes"`.
  Check with `ssh -i ~/.ssh/id_ed25519_github2 -o IdentitiesOnly=yes -T git@github.com`
  ("Hi primeschool-it!"). Push with `git push master claude/critical-bug-fixes` - remote
  `master` is ssh; `origin` is https and has no stored login.
- Tests: `pytest tests/` -> 186 pass, including the 2 integration tests when a superuser
  Postgres is reachable (they create and drop `migrator_it_*` throwaway databases - tell the user
  before running them on a new machine).
- Current goal: **migrate Odoo 16.0 -> 20.0** with the staged flow, using it as the test case for
  the general tool (later: direct 12->18 / 12->20). The user tests in the UI; the session fixes the
  process, never the target database.
- The staged flow is built but **not yet run for real end to end**. Last verified: classification
  of a 16->20 demo pair (3 foundation, 39 config, 54 data, 45 link, 7 lookup, rest not migrated)
  and a stage-1 dry run, which failed only because that target predated the automatic
  `x_legacy_id` (now: the run stops up front and says "Recreate target").

### What the user does next (and what to expect)

1. Create the project in the UI (source v16, target v20, template v20, DB users = the Postgres
   roles owning the databases, plus the live Odoo 20 URL/login for defaults).
2. **Create / Recreate target** -> **Map tables** -> review types on the Tables page.
3. Stage 1 dry run -> run; stage 2 dry run -> run; stage 3 dry run -> run. Read each report
   (failed tables, links left empty, rows not written, constraints still invalid).
4. Expected trouble, not yet handled: stage 2 `account_tax_repartition_line` and
   `account_payment_term_line` (their models changed in Odoo 17 - need v16_to_v20
   transformations); stage 3 `account_payment` (fields that lived on the move in v16),
   `uom_uom` redesign, `payment_method_id` on payment transaction/token. See ISSUES.md §9.

### Next development steps (in order)

1. Help the user through the first real staged run; fix what it shows in the process.
2. v16_to_v20 transformations for the stage-2 tables above (check field definitions in the
   Odoo 20 source - see "Odoo source" below), with tests.
3. MIGRATION_PLAN.md item 9 remainder; ISSUES.md §9 items; then §1 (polymorphic
   `res_model`/`res_id`), §4 (sequences), §5 (filestore), §7 (post-migration checks).
4. Design debt: knowledge keyed by exact version pair (ISSUES §8); `user_rules.json` is global
   and unversioned; the old `FKRemapper` / `/remap-fks` endpoint and Prepare endpoints still
   exist but the UI no longer uses them.

### How the user wants work done (these were session memories on the first PC - they do not travel)

- **Ask before** side-effectful or scope-defining actions: docker pulls, switching branches,
  choosing what to test against, anything destructive outside throwaway test databases.
- **After each development or fix:** write it into these notes (this file; ISSUES.md /
  MIGRATION_PLAN.md where relevant), then **commit and push** to `claude/critical-bug-fixes`
  without asking each time; squash when many small commits pile up. Never force-push or push
  other branches without asking. If the push is denied, say so plainly.
- Never use the Artifact tool; deliverables are local files. Use `example.com` placeholders in
  examples, never the user's real emails/domains. Project DB passwords live in the metadata DB in
  plaintext - never copy them into files, logs or commits.
- Restart the server after every Python change (reload is off); the user tests in the browser.
- The user is not a native English speaker and writes tersely; answer plainly, explain Odoo /
  Postgres reasoning when asked "why", and keep the tool general (see "Working here").

### Setting up on another PC

```bash
# first set up an SSH key for primeschool-it (see "Push access per PC" above), then:
git clone -c core.sshCommand="ssh -i ~/.ssh/id_ed25519_github2 -o IdentitiesOnly=yes" \
    git@github.com:primeschool-it/migrator-tool.git && cd migrator-tool
git checkout claude/critical-bug-fixes        # the real line; origin/main is stale
python3 -m venv .venv || uv venv .venv --python /usr/bin/python3
.venv/bin/pip install -r requirements.txt     # or: uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env                          # set DATABASE_URL to a local postgres
createdb migrator                             # the tool's own metadata db; tables are auto-created
.venv/bin/python app.py                       # http://127.0.0.1:5000
.venv/bin/python -m pytest tests/ -q
```

What does **not** come with git, and what to do about it:

| Thing | Where it lived | On a new PC |
|---|---|---|
| Projects, table/column mappings, types, criteria | metadata db `migrator` | Recreate the project in the UI and press Map tables (types, criteria suggestions and defaults are re-derived). To carry decisions: Knowledge base export/import (`/api/knowledge-base/projects/{id}/export`), or `pg_dump` the `migrator` db. |
| Global matching rules | `defaults_library/user_rules.json` (gitignored) | Held 3 rules: `res_users` by `login` (keep), `ir_config_parameter` by `key`+`value` (**wrong**: should be `key` alone with `on_existing="skip"`, see below - don't recreate it), and one rule for a client-specific module table (recreate only if that client is migrated). |
| Global field defaults | `defaults_library/user_defaults.json` | Did not exist; nothing to carry. |
| Source/target/template databases | local Postgres + Odoo containers | Needed: a v16 source db, a v20 **template** db (fresh Odoo 20 with the same modules), a superuser login, and a running Odoo 20 for live defaults (XML-RPC `default_get`). |
| Odoo 20 source code | first PC: inside the Odoo 20 docker container (host volume unreadable) | Only needed to read field definitions/defaults; set `Project.odoo_source_path` ("Target Odoo code path") to an addons path if available. |
| Claude memories | `~/.claude/...` | Summarised in the section above. |

## What this is

A web tool for **migrating an Odoo database from one version to another**. It is a FastAPI + Jinja app driven by a human operator, interactively, one table at a time — not a batch job.

It is a **general** tool: it is not tied to one database or one version pair. Version-specific knowledge belongs in `src/transformations/` (registry keyed by `(source_ver, target_ver, table)`), and everything else — FK discovery, ordering, remapping — is derived from the catalog at runtime. Implemented pairs: `v12_to_v16` and `v16_to_v20` (started 2026-12-02: `account_reconcile_model`, whose `rule_type` values and new required `trigger` changed meaning). Nothing outside `transformations/` may assume a pair. The registry matches the exact pair, so a 16→18 project does not get v16_to_v20's rules - see ISSUES.md for keying knowledge by the version that changed it instead.

Assumes **superuser on the destination** — it runs `CREATE DATABASE ... TEMPLATE`,
`DROP DATABASE ... WITH (FORCE)` and `ALTER TABLE` on every table. The source is only ever read.

The central idea: you do **not** build an empty target schema. You take a **fresh, correctly-versioned Odoo database** (the *template*), copy it, and then *merge* the old data into it. So every table migration is an **upsert against records that already exist**, not a fresh load. That premise explains nearly every design decision below.

Each project stores three Postgres connections: **source** (old Odoo), **target** (being built), **template** (clean new-version Odoo).

- Repo: `github.com/primeschool-it/migrator-tool` (remotes `origin` https + `master` ssh — same repo, confusingly named).
  **`origin/main` is a stale parallel line** forked 2026-03-06: it has no migration engine (no matching, no remapping, no transformations) and still carries dead Flask code. Do not merge it. The real work is the local line.
- Stack: FastAPI, SQLAlchemy 2.0 async, asyncpg, Jinja2, Typer CLI. Postgres throughout.

## Run it on any PC

Nothing here is machine-specific. You need **Python 3.10+** and a **PostgreSQL you are superuser on**.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then edit DATABASE_URL
createdb migrator             # the tool's OWN metadata db - not a db being migrated
python app.py                 # -> http://127.0.0.1:5000  (/docs, /redoc)
```

If `python -m venv` fails with `ensurepip is not available` (Debian/Ubuntu without the
`python3.X-venv` package) and you have no sudo, use uv:
`uv venv .venv --python /usr/bin/python3 && uv pip install --python .venv/bin/python -r requirements.txt`.
A `.venv` copied from another machine does not work: its `pyvenv.cfg` points at the
other machine's interpreter, so `.venv/bin/python` is missing. Rebuild it, don't copy it.
Note `pyproject.toml` declares `requires-python >=3.11` while this file says 3.10+; the app
and all tests run on 3.10.12 (verified 2026-12-02), so the pyproject bound is the stale one.

Tables are auto-created on startup by `init_db()`; there is no migration step to run
(see Dead code for what `alembic` in the dependencies is worth). CLI: `python -m src.cli.main`
(`init`, `list-projects`, `create`, `prepare <id>`, `migrate <id> -t <table>`).
Do **not** use the `migrator` script in `pyproject.toml` — it points at a package that
does not exist.

`.env` holds only `DATABASE_URL` and `DEBUG`. Everything per-migration — the source,
target and template connections, and the destination superuser — is entered in the UI and
stored **per project**. That is why moving machines only costs you the metadata db, and why
the knowledge base below is worth exporting.

### Verify the machine can actually run a migration

```bash
pytest tests/                                    # 186 tests (2026-12-04); the 2 integration ones need superuser postgres
pytest tests/test_integration_new_project.py -v  # needs a real postgres superuser
```

The integration test is the preflight: it builds a throwaway template db, creates a target
from it, re-runs that over a live connection, prepares it, and derives the migration order
from the real catalog. **If it passes, this machine can start a new project.** It *skips*
rather than fails when no superuser Postgres is reachable, so the unit tests still run
anywhere. Point it elsewhere with `PGHOST` / `PGPORT` / `PGSUPERUSER` / `PGSUPERPASS`.

**fastapi/starlette are upper-bounded on purpose** (`<0.116` / `<0.42`). Starlette >=1.0 removed
the `TemplateResponse(name, {"request": ...})` signature this app uses everywhere, so an
unpinned install resolves to a stack where **every HTML page 500s** with
`TypeError: unhashable type: 'dict'` while the JSON API still works. Verified good:
fastapi 0.115.6 / starlette 0.41.3. Also note fastapi >=0.13x registers included routers
lazily, so `app.routes` stops listing them — introspect via `app.openapi()["paths"]`.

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

## Architecture — read the code, not the docs

Code lives in **`src/`**. `app.py` is only a uvicorn launcher, not a package.

```
src/api/main.py          app factory + ALL the HTML page routes, defined inline
src/api/routes/          projects.py, mappings.py (~1500 lines, the real one), migrations.py, workflow.py
src/models/              project.py, mapping.py, workflow.py (SQLAlchemy 2.0)
src/services/            the migration engine — see below
src/transformations/     registry keyed by (source_ver, target_ver, table); v12_to_v16, v16_to_v20
defaults_library/        field defaults + matching rules (static list + user JSON overlay)
templates/               Jinja pages
```

> **`FASTAPI_MIGRATION.md`, `NEW_ARCHITECTURE.md`, and `readme.md` are stale and actively misleading.** They document an `app/` package that does not exist, a `src/api/views/` that does not exist, Flask config that was deleted, and `migrator ...` commands that cannot run. Every path and command in them is wrong. Trust `src/`. If you touch these docs, fixing them is a favour to everyone.

### The migration algorithm

Primary keys are **project-specific** and the target already holds the template's
rows, so source ids can never be reserved or preserved. Migrated rows therefore
get **fresh target ids**, and `x_legacy_id` is what ties a target row back to the
source row it came from. That column is the identity spine of the whole system.

1. **Create target from template** — `CREATE DATABASE ... TEMPLATE`. Unconditionally
   destructive. The **live** path is `workflow_service.recreate_target_database` (what the UI
   button calls); `PrepareDatabaseService.recreate_from_template` does the same job but is only
   reachable through the abandoned `/api/migrations/*` router. Never issue that statement
   directly from either: go through `pg_admin.copy_database`, which owns the quiescing
   described in Traps.
2. **Prepare** (now part of step 1) — `create_legacy_id_columns` adds `x_legacy_id INTEGER`
   (nullable) plus an index to every table with an `id`. **It is deliberately left NULL**; see Traps.
3. **Migrate a table** (`MigrationService.migrate_table`, `src/services/migration_service.py`)
   — read source, apply any registered transformation, build a `{source_id → target_id}`
   lookup from three layers in order (`x_legacy_id`, the UI-stored `id_mapping`, then
   `matching_columns`), then split rows into inserts vs updates. `id` is never written;
   `x_legacy_id = source_id` is stamped on every migrated row.
4. **Translate FKs while writing** (2026-12-04, in `migrate_table`) — each FK column's source
   value becomes the target id through the parent's `_id_translation` (`x_legacy_id`, then
   xmlid) *before* matching and writing, so criteria on an FK compare target ids and no
   written row ever holds a source id. A parent loaded later (later in the run, a later
   stage, or the table itself) leaves the value empty and returns it as `pending_fks`;
   `resolve_pending` fills it once the parent is in. A parent row that does not exist:
   empty on insert, the target's value kept on update, and a new row whose **required** FK
   cannot be translated is not written (counted in the warnings). Defaults apply *after*
   translation, so a default `company_id = 1` is a target id and is never translated.
   The old after-the-fact repair (`FKRemapper`, phase 2/2b) is no longer used by the run:
   it could not tell a source id from a target id and translated some values twice - the
   integration test caught exactly that (a line moved from Acme to Globex).

`src/services/fk_graph.py` derives the FK-safe **migration order** (parents first) from
`pg_constraint`, ordering by **required** FKs only - with those, Odoo 20 has no cycle.
Optional back-links (`res_partner.company_id`) wait as pending FKs and are filled at the end.

**There is no ID shuffle.** It was deleted (2026-07). It renumbered target PKs so source
ids could be inserted verbatim, which cannot work when ids are project-specific — and it
dropped the very FK constraints whose `ON UPDATE CASCADE` it depended on. If you find a
reference to it, it is stale.

### The operator sequence — three steps, the last one in stages (2026-12-04)

`/projects/{id}`: **1 Target database → 2 Map tables → 3 Migrate, stage by stage.**

1. **Create / Recreate target** copies the template *and* adds `x_legacy_id` everywhere
   (`create_legacy_id_columns(finish=False)` inside `create_database_from_template`). There is
   no separate Prepare step any more: it needed nothing but the fresh copy, and a copy without
   it is useless. A run against an unprepared target stops up front with that instruction.
2. **Map tables** = `load-both` + `auto-map` + `POST /api/stages/projects/{id}/classify`, one
   button (project page and Tables page). Earlier choices are kept; `?overwrite=true` re-decides.
3. **Stages** (`GET /api/stages/projects/{id}`, `start-migration?stage=N`): each stage is one
   transaction with its own report; Dry run then Run. See *Table types and stages* below.

Removed from the UI: Prepare (both pages), Skip System Tables, Auto-Map as its own button,
Complete/Reset. The old endpoints still exist.

### Table types and stages (2026-12-04)

`src/services/table_types.py`. `TableMapping.table_type` (+ `type_reason`, `on_match`) replaces the
bare skip flag as the decision; `skip` is kept in step with it so older code paths agree.

| type | migrated | stage | rule (first match wins) |
|---|---|---|---|
| wizard | no | - | transient model or its link table (`wizard_tables`) |
| system | no | - | `system_tables.classify`, or a link table between two unmigrated tables |
| excluded | no | - | no source table, or skipped by the operator |
| link | yes | after both sides | table without `id` |
| foundation | yes | 1 | `res_partner`, `res_company`, `res_users` |
| lookup | no | - | template has rows and **every** source row's xmlid exists in the template (ids checked against the source table: `ir_model_data` keeps xmlids of deleted rows) - links to it go through the xmlid |
| config | yes | 2 | the **template** has rows (classified from the template, not the target) |
| data | yes | 3 | everything else |

`plan_stages` raises a table's stage to that of every migrated table it **requires** (NOT NULL
FK), so a stage never needs a later one; link tables land after both sides. Optional links that
point *forward* (`res_company` -> its journals) are written empty and stored in the target's
`migrator.pending_fk` table; the run that loads the parent fills them. A stage refuses to run
(non-dry) when a required parent of an earlier stage has no migrated rows yet.
`on_match` (per table, else rule-library `on_existing="skip"` -> keep_target, else overwrite):
`overwrite` | `fill_empty` (only columns empty in the target) | `keep_target` (only the
`x_legacy_id` stamp). On project data (16->20 demo): 3 foundation, 39 config, 54 data, 45 link,
7 lookup, 53 system, 89 wizard, 99 excluded.

**Trap found building it:** `DatabaseService` had no `fetchval` (only `TransactionalDb` did); the
classifier's `except Exception` swallowed the AttributeError and *no* table looked like config.
`tests/test_table_types.py` now checks both classes expose the same calls.

### Skipping Odoo's own tables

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

### Reading the two databases

`GET /api/projects/{id}/odoo-report` (UI: "Database Report" on the project page) reports each side's
size, table count, installed modules and estimated rows, and diffs the module lists. Modules
installed in the source and missing from the target are the actionable finding — their tables have
nowhere to go — and it is far easier to read there than to infer from an unmapped table three stages
later. Row counts come from `pg_class.reltuples`, an estimate: exact `count(*)` over hundreds of
tables would scan the whole database on every page load.

### Type coercion — v16 turned translated fields into jsonb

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

### Stored related fields — followed through the source, from the target's own definition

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

### No criteria set — the target's own unique key recognises template rows

With no matching criteria, every source row used to be inserted as new and the target's unique key
rejected the ones the template already had (`account_payment_method_name_code_unique`). Now
`table_migrator` falls back to a unique key read from the target (`src/services/natural_keys.py`):
plain unique indexes only (no partial, no expression), every column filled from the source, and
**no column holding a record id** - FK columns come from both `pg_constraint` and Odoo's `many2one`
fields, because a source id and a target id are different numberings and `(code, company_id)` could
match the wrong row by coincidence. Such keys are only suggested in the run warnings. Narrowest safe
key wins; operator criteria always win. Each run says which key it used. Pinned by
`tests/test_natural_keys.py`.

### xmlid matching, company-dependent JSON, transformation hooks (2026-12-02)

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

### `on_existing` — when the template's row should win

A matching rule may set `on_existing="skip"` so a source row that matches an existing target row
leaves it alone instead of overwriting it. `ir_config_parameter` and `ir_model_data` use it: their
target values belong to the new version. Note `ir_config_parameter` must match on `key` **alone** —
that is its unique constraint (`ir_config_parameter_key_uniq`). Matching on key+value fails to
recognise a parameter whose value differs and then inserts a duplicate key, which is the exact error
the rule exists to prevent.

### Field defaults — three sources, cheapest first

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

### One process, one loop — and what that costs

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

### Schema changes without alembic

`init_db()` runs `create_all` and then `_add_missing_columns`, which adds model columns the live
tables lack. It handles the only safe case — a **new nullable-or-defaulted column** — and
deliberately does nothing else: no drops, no type changes, no renames, and it skips a NOT NULL
column with no server default rather than failing on existing rows. Anything beyond that still
needs a real migration and a decision about the existing data.

### Ordering constraints — violating these corrupts data

1. Template→target copy precedes everything.
2. `create_legacy_id_columns` must precede migration — nothing can be matched or remapped
   without `x_legacy_id`.
3. **Parents before children**, per `fk_graph.migration_order`. The FK remap of a child
   needs its parent's `x_legacy_id` map to already exist.

## Traps

**`x_legacy_id` must stay NULL until a source row is written into that record.** It is the
only thing distinguishing a migrated row from a template row. Prepare used to run
`UPDATE <table> SET x_legacy_id = id`, which made every template row claim to be the source
row with the same id — `migrate_table` then matched unrelated source records onto template
rows and overwrote them. Same reason `FKRemapper` guards every UPDATE with
`x_legacy_id IS NOT NULL`: a template row's FK already holds a valid target id that may
coincide with some source row's legacy id, and rewriting it would re-point it at the wrong
parent. M2M tables have no `id`, so they never get stamped — the remapper **refuses** them
rather than guessing.

**The copy needs the *template* free of connections, not just the target.** `CREATE DATABASE ...
TEMPLATE t` fails with `source database "t" is being accessed by other users` if anything at all is
connected to `t`, and a running Odoo holds an idle pool open on it — so in practice the template is
never idle. Terminating its backends is not enough either: the pool reconnects within milliseconds
and the copy loses the race. `src/services/pg_admin.py` is the answer — `copy_database` sets
`ALLOW_CONNECTIONS false`, terminates, copies with retries, and **always** restores the flag in a
`finally`. Both live callers (`workflow_service.recreate_target_database` and
`PrepareDatabaseService.recreate_from_template`) go through it. Two consequences: if that process is
killed mid-copy the template stays unreachable until someone runs
`ALTER DATABASE ... ALLOW_CONNECTIONS true`; and blocking requires database-owner or superuser
rights, so without them it degrades to terminate-and-retry rather than failing.

**The `id_mapping` direction is inverted between subsystems:**
- `TableMapping.id_mapping` is persisted as `{str(target_id): source_id}` and inverted on
  read in `migration_service.py`.
- `migration.py::build_id_mapping` returns `{target_id: source_id}`.

Check the direction every single time.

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

**Still live:**
- (Fixed 2026-12-02) **Transactions.** The full run (load + id repair + validation) is one
  transaction (`DatabaseService.atomic()` -> `TransactionalDb`), committed only at the end; each
  table is a savepoint, rolled back alone if it fails. The per-table Migrate is one transaction too.
  Every statement runs in its own savepoint, because one failed statement aborts a Postgres
  transaction even when the code catches it on purpose. Consequence: other connections (the UI's
  counts) see a full run's rows only when it finishes; per-table outcomes are recorded only then.
- `_bulk_insert`/`_bulk_update` are **not bulk** — one round-trip per row.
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
- Duplicate match keys collapse many source rows onto one target row, last-write-wins.
- Matching keys are compared **as strings** in `migration_service.py`.
- `BaseTransformation.transform` sets a field to `None` on exception and only `print`s.
- Identifiers are f-string-interpolated into SQL (values are parameterised; identifiers are not).
- `defaults_library` / matching-rule `library` are **global** JSON files with no `project_id`,
  applied to every project. Shipped values are all scalars so this is latent — but `add_default`
  takes free text, so the first ID-valued default (`company_id = 1`) silently leaks across
  projects. IDs are project-specific; this violates that.
- `OdooDefaultsService` is synchronous XML-RPC. The live callers (`projects.test-odoo`,
  `mappings.fetch-defaults`) push it onto `asyncio.to_thread`; the older
  `mappings.fetch-odoo-defaults` still blocks the event loop.

**Staged runs: built 2026-12-04** (see *Table types and stages*; plan and what is still open in
[MIGRATION_PLAN.md](MIGRATION_PLAN.md)).

**Not handled yet — see [ISSUES.md](ISSUES.md)** (recorded 2026-12-02): polymorphic
`res_model`/`res_id` references are never remapped; FKs into template-owned tables keep source ids
(no xmlid resolution); most 12→16 data-model changes have no transformation (`account_invoice` →
`account_move` above all); non-English `ir_translation` values are dropped; `ir_sequence_<id>` PG
sequences do not follow the new ids; the filestore is not copied; no post-migration `-u all` or
accounting checks. Read it before starting new work, and update it as items are fixed.

## Dead and duplicated code

- **`src/services/migration.py::MigrationService` (Polars/`COPY`) is dead in the web app** — superseded by `migration_service.py` and semantically incompatible with it (writes `id`, no upsert, no `x_legacy_id`, no transformations, no M2M). Reachable only via the CLI and the unused `/api/migrations/*` router. **But `PrepareDatabaseService` in that same file is live and essential** — `create_legacy_id_columns` (step 2) is called from `workflow_service` and `mappings.py`. Its `recreate_from_template` (step 1) is *not* on the live path; the UI creates the target through `workflow_service.recreate_target_database`. Don't delete the file.
- **`/api/migrations/*` is abandoned.** The UI only calls `/api/mappings/*` and `/api/workflow/*`. Prepare-database and auto-map/migrate each exist in *three* routers.
- **`odoo-migration/` is a dead vendored predecessor** — the old script-based tool from a different org (`gitlab.com/tkopen/odoo-migration`), imported by nothing. It's wired in as a **broken gitlink with no `.gitmodules`**, so a fresh clone gets an empty directory and `git status` shows it permanently dirty. **Never import it**: its `config.py` opens Postgres connections at import time and contains hardcoded superuser passwords. Do not confuse it with the live top-level `defaults_library/`.
- `pyproject.toml` is broken: `[project.scripts] migrator = "app.cli.main:app"` points at a non-existent package (should be `src.cli.main:app`), hatchling has no packages config, and `alembic` is declared but **there are no alembic migrations**. Schema changes have no migration path.
- `server.log` is tracked in git despite being gitignored (ignore rules don't apply to already-tracked files).
- **`templates/setup.html` is dead** — nothing in `src/` renders it. It carries its own Source /
  Target / Template connection blocks, so it looks like a live page when you grep for form fields.
  The two live pages with those blocks are `project_edit.html` (`/projects/{id}/edit`, editable) and
  `project_detail.html` (`/projects/{id}`, read-only cards).

## Working here

- **Never fix the destination database. Fix the process that fills it.** When a migration fails or
  produces something wrong, the repair belongs in the pipeline — a transformation, a coercion, a
  matching rule, a skip rule, a default — never a hand-written `UPDATE`, `INSERT` or `ALTER` against
  the target. The target is disposable by design: step 1 drops it and recreates it from the
  template, so any manual repair is erased on the next run and, worse, hides the defect until the
  same migration is run against a real client database where nobody knows to repeat the patch. The
  test of a fix is: **drop the target, run create → map → prepare → migrate on a fresh copy of the
  template, and get a correct database with no manual step.** If that is not true, the fix is not
  finished. The same applies to the source and template: the source is read-only, and editing the
  template to dodge a migration bug moves the problem rather than solving it.
- **This is a tool for migrating databases, not the migration of one database.** Whatever project
  is loaded while you work — FaturAqui, a v12→v16 pair, one client's data — is the case being
  driven, never the specification. Fixing a failure by naming the table, database, company or id in
  front of you looks like progress and is a regression: the next database hits the same failure
  under a different name, with a special case now in the way. Solve at the level of the mechanism.
  A jsonb column takes a wrapped value because *v16 stores translated fields as jsonb* — read the
  target's column types and coerce; do not enumerate the five tables that failed today. Rules are
  keyed on **table and column names only**: no ids, no database names, no credentials — that is
  what makes the knowledge base portable between machines. Version-specific behaviour lives in
  `src/transformations/` and nowhere else. Prefer defaults that degrade safely on an unfamiliar
  database: unrecognised tables are migrated rather than skipped, unknown types pass through
  untouched.
- Declarative over imperative: mappings describe *what* to migrate; Python does the migrating. Keep logic in Python, not in DB fields.
- Validation belongs in the UI; execution in Python.
- **Never use `alert()` / `confirm()` / `prompt()`.** `base.html` defines `uiConfirm()` and
  `uiAlert()` - one styled modal for the whole app, promise-returning so callers stay `await`-shaped,
  with tones (danger / warning / info / success), Esc to cancel and Enter to confirm. Pass `items:
  [{label, note}]` for a list of records: the identifier renders in mono and its explanation in
  quieter prose underneath, which stays readable past a handful of entries where `detail` free text
  does not.
- Matching criteria are remembered. `TableMapping.matching_columns` is per project, so
  `PATCH .../matching-criteria` also writes the choice to the global rule library
  (`defaults_library/matching_rules.py` + `user_rules.json`) unless `remember=false`, and auto-map
  fills any empty criteria from that library. Choosing "res_users matches on login" once makes it
  the default in every project after it.
- HTML forms post via htmx (`hx-post` + `hx-target="#form-result"`), so a successful save swaps a
  partial in and **nothing else on the page changes** — no reload, no field reset. On the long
  connection forms that reads as "the button does nothing". `partials/form_success.html` therefore
  fires `showToast()` and scrolls itself into view; keep that when adding new form results.
- Explicit SQL over dynamic cleverness.
- `tests/` holds 186 tests (`pytest tests/`, 2026-12-04; integration ones run when a superuser postgres is reachable, and they did on this machine). They cover the engine's pure logic — fk graph, remapper,
  transformations, knowledge base, operations, progress, type coercion, schema defaults — plus two
  integration tests that skip unless a superuser Postgres is reachable. Nothing covers the HTML routes
  or the UI, so changes there still have to be verified by driving the actual flow against a real
  source/target/template trio.
- Secrets: project DB passwords are stored **in plaintext** in the tool's own database, and in `odoo-migration/config.py`. Don't propagate them into logs, commits, or new files.
