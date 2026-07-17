# migrator-tool

**Standalone project.** Skip the `~/Dropbox/Projects/PROJECT-HUBS` session-start ritual from the global `~/CLAUDE.md` — this project has no Hub and no relationship to any other project on this machine. Everything you need is here. Do not pull context from, or write files into, other projects.

## What this is

A web tool for **migrating an Odoo database from an old version to a new one** (v12 → v16 is the only implemented path). It is a FastAPI + Jinja app used by a human operator, interactively, one table at a time — not a batch job.

The central idea: you do **not** build an empty target schema. You take a **fresh, correctly-versioned Odoo database** (the *template*), copy it, and then *merge* the old data into it. So every table migration is an **upsert against records that already exist**, not a fresh load. That premise explains nearly every design decision below.

Each project stores three Postgres connections: **source** (old Odoo), **target** (being built), **template** (clean new-version Odoo).

- Repo: `github.com/primeschool-it/migrator-tool` (remotes `origin` https + `master` ssh — same repo, confusingly named)
- Stack: FastAPI, SQLAlchemy 2.0 async, asyncpg, Jinja2, Typer CLI. Postgres throughout.

## Run it

```bash
python app.py     # → uvicorn src.api.main:app on http://127.0.0.1:5000 (reload=True)
```
`/docs` and `/redoc` are live. CLI: `python -m src.cli.main` (commands: `init`, `list-projects`, `create`, `prepare <id>`, `migrate <id> -t <table>`).

`.env` holds `DATABASE_URL` (the tool's *own* metadata DB — currently pointed at the `postgres` database itself) and `DEBUG`. Tables are auto-created at startup via `init_db()`.

**This checkout is not currently runnable as-is.** No virtualenv exists, `fastapi`/`sqlalchemy` are not installed for any interpreter here, and nothing is listening on `:5432`. `PATH`'s `python3` is 3.7.17 (a venv shim) — too old; the real 3.10.12 is at `/usr/bin/python3.10`, which matches the committed `.pyc` files. `pyproject.toml` claims `>=3.11`, but 3.10 is what it has actually run on. `server.log` was produced on a different machine (watch dir `/home/ubuntu/...`); this checkout was relocated. Set up a venv and a Postgres before expecting anything to boot.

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

1. **Create target from template** — `CREATE DATABASE ... TEMPLATE`. Always drops and recreates, unconditionally destructive. (`WorkflowService.create_database_from_template`, and the richer `PrepareDatabaseService.recreate_from_template` in `migration.py` — the two duplicate each other; the `migration.py` one has FORCE + retries.)
2. **Prepare** (`PrepareDatabaseService`, `src/services/migration.py`):
   - `setup_foreign_key_cascade` — drops and recreates *every* FK in the DB with `ON UPDATE CASCADE`. **This is the load-bearing step that makes the ID shuffle possible**: renumbering a parent PK then propagates to children automatically.
   - `create_legacy_id_columns` — adds `x_legacy_id INTEGER` to every table with an `id`, seeded to `id`.
3. **ID shuffle** (`IDShuffler.shuffle_table_ids`) — renumber *target* PKs so that source IDs are free, and records that exist in both DBs end up sharing an ID. Matches on criteria columns first, falling back to XML-ID via `ir_model_data`. Unmatched target rows get moved to a temp range at `90_000_000+`.
4. **Migrate a table** (`MigrationService.migrate_table`, `src/services/migration_service.py`) — reads source, applies any registered transformation, builds a `{source_id → target_id}` lookup from three layers in order (`x_legacy_id`, the UI-stored `id_mapping`, then `matching_columns`), then splits rows into inserts vs updates. `id` is never written; `x_legacy_id = source_id` is stamped on every row.
5. **FK remap** (`FKRemapper`) — *only* for tables migrated without a shuffle. Reads `{x_legacy_id → id}` from the parent and rewrites children.

**Shuffle+CASCADE and FKRemapper are alternative strategies, not partners.** If the shuffle worked, FKs never needed remapping.

`x_legacy_id` is the identity spine of the whole system: it survives re-runs, drives FK remapping, and is how "have I already migrated this row?" is answered.

### Ordering constraints — violating these corrupts data

1. Template→target copy precedes everything.
2. `setup_foreign_key_cascade` **must** precede any ID shuffle. Without `ON UPDATE CASCADE`, shuffling silently orphans every child FK.
3. `create_legacy_id_columns` must precede migration.
4. **Parent tables must be migrated before children. Nothing enforces this — there is no dependency sort anywhere.** It's on the operator.

## Traps

**The `id_mapping` direction is inverted between subsystems.** This is the top footgun:
- `IDShuffler.get_id_mapping_from_matching` returns `{source_id: dest_id}`
- `TableMapping.id_mapping` is persisted as `{str(target_id): source_id}` and inverted on read in `migration_service.py`
- `migration.py::build_id_mapping` returns `{target_id: source_id}`

Passing a mapping from one into another silently corrupts data. Check the direction every single time.

**Fixed (2026-07, verified in source before and after):**
- `IDShuffler.get_next_temp_id` queried `SELECT id FROM pg_catalog.pg_tables` — no `id` column, so it always raised, was swallowed into `result.errors`, and **every table with unmatched target rows failed its shuffle silently** while the endpoint returned `success: True`. Now queries the real table and seeds the counter once per table instead of a round-trip per row.
- The transformation registry's output was **discarded entirely**. `values` was built only from `column_mapping`, so a computed target column with no source column (the whole point — e.g. v16 `account_type`) never reached the INSERT, and the library default overwrote it. Every migrated account got `account_type='asset_current'`. Now computed fields are injected before defaults are applied.
- `preview_matching` truncated to `matches[:100]`, and the UI posts that list straight back as the authoritative `id_mapping` — so past 100 matches, the rest were re-inserted as **duplicate records**. Cap removed.
- `shuffle-ids` and `prepare-database` returned `success: True` over failed operations, and `prepare` set `is_prepared = True` (showing "✓ ready", blocking retry) even when every table errored. Both now report honestly; `is_prepared` requires zero failures.

**Still live:**
- `migration.py` `create_legacy_id_columns` logs `len(skipped)` where the variable is `skipped_tables` → `NameError` whenever any table is skipped.
- `GET /api/projects/count` → 422. No such route exists, so it falls into `/{project_id:int}` and fails validation. The dashboard calls it on every load.
- **The shuffle drops the FKs it depends on.** `shuffle_table_ids` calls `drop_fk_constraints` before renumbering, so the `ON UPDATE CASCADE` that `setup_foreign_key_cascade` installs can never fire — children keep stale parent ids and get silently re-pointed at the wrong rows when the FKs are recreated. Needs a design decision (see below), not a patch.
- **Inserts never write `id`** (`if tgt_col != 'id'`), so rows land at sequence-assigned ids — which defeats the entire purpose of the shuffle.
- **No transactions.** Every statement autocommits on its own pooled connection; a mid-table failure leaves rows committed and unrollbackable.
- M2M tables re-insert on every run (synthetic `_source_id` uses per-process-salted `hash()`).
- Duplicate match keys collapse many source rows onto one target row, last-write-wins.

**Other things that will bite:**
- Matching keys are compared **as strings** in `migration_service.py` but as **raw tuples** in `id_shuffle.py`. `company_id=1` vs `"1"` matches in one and not the other.
- M2M tables have no `id`; a synthetic `_source_id` is built from Python's `hash()`, which is **salted per-process**. Valid within one call only — never persist or compare it across runs. M2M rows are never updated, only inserted or skipped.
- `_bulk_insert`/`_bulk_update` are **not bulk** — one round-trip per row. Fine for config tables, painful for `account_move_line`.
- `_recreate_constraints` **swallows failures**. Inserting FK-violating data leaves the FK permanently dropped with no error surfaced.
- `BaseTransformation.transform` sets a field to `None` on exception and only `print`s — a failing transform silently NULLs a column.
- Identifiers (table/column names) are f-string-interpolated into SQL everywhere. Values are parameterized; identifiers are not. Input comes from the mapping UI.
- `WorkflowService` has no state-machine guards — every step "works from any state". But `record_table_migration` silently no-ops unless `current_step == MIGRATING`, so results vanish if the step wasn't set.
- `OdooDefaultsService` is synchronous XML-RPC called from async routes — blocks the event loop, and needs a *live Odoo server*, not just a DB.
- `defaults_library` / matching-rule `library` are module-level singletons loaded at import; JSON edits need a restart unless made through `add_default`/`add_rule`.
- `registry.auto_discover` hardcodes `from . import v12_to_v16`. New version pairs need a manual edit there.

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
