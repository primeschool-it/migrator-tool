# migrator-tool

**Standalone project.** Skip the `~/Dropbox/Projects/PROJECT-HUBS` session-start ritual from the global `~/CLAUDE.md` — this project has no Hub and no relationship to any other project on this machine. Everything you need is here. Do not pull context from, or write files into, other projects.

## What this is

A web tool for **migrating an Odoo database from one version to another**. It is a FastAPI + Jinja app driven by a human operator, interactively, one table at a time — not a batch job.

It is a **general** tool: it is not tied to one database or one version pair. Version-specific knowledge belongs in `src/transformations/` (registry keyed by `(source_ver, target_ver, table)`), and everything else — FK discovery, ordering, remapping — is derived from the catalog at runtime. `v12_to_v16` is currently the only implemented pair, but nothing outside `transformations/` may assume it.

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
pytest tests/                                    # 57 tests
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
src/transformations/     registry keyed by (source_ver, target_ver, table); only v12_to_v16 exists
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
2. **Prepare** — `create_legacy_id_columns` adds `x_legacy_id INTEGER` (nullable) plus
   an index to every table with an `id`. **It is deliberately left NULL**; see Traps.
3. **Migrate a table** (`MigrationService.migrate_table`, `src/services/migration_service.py`)
   — read source, apply any registered transformation, build a `{source_id → target_id}`
   lookup from three layers in order (`x_legacy_id`, the UI-stored `id_mapping`, then
   `matching_columns`), then split rows into inserts vs updates. `id` is never written;
   `x_legacy_id = source_id` is stamped on every migrated row.
4. **Remap FKs** (`FKRemapper.discover_and_remap_fks`) — a child copied from source still
   holds the *source's* parent ids. Rewrite them from the parent's `{x_legacy_id → id}`
   map. FKs are discovered from the catalog (`src/services/fk_graph.py`); no table is
   special-cased.

`src/services/fk_graph.py` derives the FK-safe **migration order** (parents first) from
`pg_constraint`. Odoo has genuine FK cycles (`res_company ↔ res_partner`), so cycles are
reported rather than treated as errors — their members need a second remap pass once all
are loaded.

**There is no ID shuffle.** It was deleted (2026-07). It renumbered target PKs so source
ids could be inserted verbatim, which cannot work when ids are project-specific — and it
dropped the very FK constraints whose `ON UPDATE CASCADE` it depended on. If you find a
reference to it, it is stale.

### The operator sequence — four stages, and mapping is one of them

`/projects/{id}` drives the run: **0 Create Target Database → 1 Map Tables → 2 Prepare Database →
3 Migrate Data**. Mapping is not optional tidying: `prepare` derives the FK-safe order from the
`TableMapping` rows and returns `No tables mapped to a source table` when there are none, so a
project that skips it cannot be prepared. Stage 1 is `POST .../tables/load-both` (compare the two
catalogs, create mapping rows) followed by `POST .../tables/auto-map` (match by name); the full
editor is `/projects/{id}/tables`.

Note the asymmetry: `create_legacy_id_columns` ALTERs **every** table in the target regardless of
what is mapped, so only the ordering half of prepare actually needs the mappings. The gate is
therefore stricter than the work — worth remembering before concluding the error is wrong.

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

**Still live:**
- **No transactions.** Every statement autocommits on its own pooled connection; a mid-table
  failure leaves rows committed and unrollbackable. `DatabaseService.transaction()` exists and
  is used by nothing.
- `_bulk_insert`/`_bulk_update` are **not bulk** — one round-trip per row.
- `_recreate_constraints` **swallows failures**; FK-violating data leaves the FK dropped silently.
- M2M tables still cannot be FK-remapped (no `x_legacy_id`), and their synthetic `_source_id` uses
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
- `tests/` holds 57 tests (`pytest tests/`). They cover the engine's pure logic — fk graph, remapper,
  transformations, knowledge base, operations, progress, type coercion, schema defaults — plus two
  integration tests that skip unless a superuser Postgres is reachable. Nothing covers the HTML routes
  or the UI, so changes there still have to be verified by driving the actual flow against a real
  source/target/template trio.
- Secrets: project DB passwords are stored **in plaintext** in the tool's own database, and in `odoo-migration/config.py`. Don't propagate them into logs, commits, or new files.
