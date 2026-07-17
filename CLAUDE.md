# migrator-tool

**Standalone project.** Skip the `~/Dropbox/Projects/PROJECT-HUBS` session-start ritual from the global `~/CLAUDE.md` — this project has no Hub and no relationship to any other project on this machine. Everything you need is here. Do not pull context from, or write files into, other projects.

## What this is

A web tool for **migrating an Odoo database from one version to another**. It is a FastAPI + Jinja app driven by a human operator, interactively, one table at a time — not a batch job.

It is a **general** tool: it is not tied to one database or one version pair. Version-specific knowledge belongs in `src/transformations/` (registry keyed by `(source_ver, target_ver, table)`), and everything else — FK discovery, ordering, remapping — is derived from the catalog at runtime. `v12_to_v16` is currently the only implemented pair, but nothing outside `transformations/` may assume it.

Assumes **superuser on the destination** (it creates databases and ALTERs every table). The source is read-only.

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
(and no alembic, despite the dependency). CLI: `python -m src.cli.main`
(`init`, `list-projects`, `create`, `prepare <id>`, `migrate <id> -t <table>`).
Do **not** use the `migrator` script in `pyproject.toml` — it points at a package that
does not exist.

`.env` holds only `DATABASE_URL` and `DEBUG`. Everything per-migration — the source,
target and template connections, and the destination superuser — is entered in the UI and
stored **per project**. That is why moving machines only costs you the metadata db, and why
the knowledge base below is worth exporting.

**Superuser on the destination is required** (it runs `CREATE DATABASE ... TEMPLATE`,
`DROP DATABASE ... WITH (FORCE)`, and `ALTER TABLE` on every table). The source is only ever
read.

### Verify the machine can actually run a migration

```bash
pytest tests/                                    # 27 tests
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

**Known gap:** the two libraries are still global — no `project_id`, and library defaults are
applied to every project at migrate time (`mappings.py`). Shipped values are all scalars, so
this is latent. But `add_default` takes free text, so the first ID-valued default
(`company_id = 1`) silently leaks into every other project. IDs are project-specific;
scoping these per project is the outstanding fix.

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

> **`FASTAPI_MIGRATION.md`, `NEW_ARCHITECTURE.md`, and `readme.md` are stale and actively misleading.** They document an `app/` package that does not exist, a `src/api/views/` that does not exist, Flask config that was deleted, `pytest tests/` that does not exist, and `migrator ...` commands that cannot run. Every path and command in them is wrong. Trust `src/`. If you touch these docs, fixing them is a favour to everyone.

### The migration algorithm

Primary keys are **project-specific** and the target already holds the template's
rows, so source ids can never be reserved or preserved. Migrated rows therefore
get **fresh target ids**, and `x_legacy_id` is what ties a target row back to the
source row it came from. That column is the identity spine of the whole system.

1. **Create target from template** — `CREATE DATABASE ... TEMPLATE`. Unconditionally
   destructive. (`PrepareDatabaseService.recreate_from_template`.)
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

**Still live:**
- **No transactions.** Every statement autocommits on its own pooled connection; a mid-table
  failure leaves rows committed and unrollbackable. `DatabaseService.transaction()` exists and
  is used by nothing.
- `_bulk_insert`/`_bulk_update` are **not bulk** — one round-trip per row.
- `_recreate_constraints` **swallows failures**; FK-violating data leaves the FK dropped silently.
- M2M tables re-insert on every run (synthetic `_source_id` uses per-process-salted `hash()`),
  and cannot be FK-remapped (no `x_legacy_id`).
- Duplicate match keys collapse many source rows onto one target row, last-write-wins.
- Matching keys are compared **as strings** in `migration_service.py`.
- `BaseTransformation.transform` sets a field to `None` on exception and only `print`s.
- Identifiers are f-string-interpolated into SQL (values are parameterised; identifiers are not).
- `defaults_library` / matching-rule `library` are **global** JSON files with no `project_id`,
  applied to every project. Shipped values are all scalars so this is latent — but `add_default`
  takes free text, so the first ID-valued default (`company_id = 1`) silently leaks across
  projects. IDs are project-specific; this violates that.
- `OdooDefaultsService` is synchronous XML-RPC called from async routes, and needs a live Odoo.

## Dead and duplicated code

- **`src/services/migration.py::MigrationService` (Polars/`COPY`) is dead in the web app** — superseded by `migration_service.py` and semantically incompatible with it (writes `id`, no upsert, no `x_legacy_id`, no transformations, no M2M). Reachable only via the CLI and the unused `/api/migrations/*` router. **But `PrepareDatabaseService` in that same file is live and essential** — it owns steps 1–2. Don't delete the file.
- **`/api/migrations/*` is abandoned.** The UI only calls `/api/mappings/*` and `/api/workflow/*`. Prepare-database and auto-map/migrate each exist in *three* routers.
- **`odoo-migration/` is a dead vendored predecessor** — the old script-based tool from a different org (`gitlab.com/tkopen/odoo-migration`), imported by nothing. It's wired in as a **broken gitlink with no `.gitmodules`**, so a fresh clone gets an empty directory and `git status` shows it permanently dirty. **Never import it**: its `config.py` opens Postgres connections at import time and contains hardcoded superuser passwords. Do not confuse it with the live top-level `defaults_library/`.
- `pyproject.toml` is broken: `[project.scripts] migrator = "app.cli.main:app"` points at a non-existent package (should be `src.cli.main:app`), hatchling has no packages config, and `pytest`/`alembic` are declared but **there are no tests and no alembic migrations**. Schema changes have no migration path.
- `server.log` is tracked in git despite being gitignored (ignore rules don't apply to already-tracked files).

## Working here

- Declarative over imperative: mappings describe *what* to migrate; Python does the migrating. Keep logic in Python, not in DB fields.
- Validation belongs in the UI; execution in Python.
- Explicit SQL over dynamic cleverness.
- There are no tests. Verify changes by driving the actual UI flow against a real source/target/template trio.
- Secrets: project DB passwords are stored **in plaintext** in the tool's own database, and in `odoo-migration/config.py`. Don't propagate them into logs, commits, or new files.
