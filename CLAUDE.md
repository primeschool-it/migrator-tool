# migrator-tool

**Standalone project.** Skip the `~/Dropbox/Projects/PROJECT-HUBS` session-start ritual from the global `~/CLAUDE.md` — this project has no Hub and no relationship to any other project on this machine. Everything you need is here. Do not pull context from, or write files into, other projects.

## Session checklist (every session, every PC)

1. **Start:** `git pull` (branch `claude/critical-bug-fixes`), then `git log --oneline -5` and
   `git status`. Read "Start here" below. Run `.venv/bin/python -m pytest tests/ -q` and note the
   count - it is the baseline.
2. **Work:** fix the *process*, never the target database; keep it general (no client/database
   names, ids or credentials in code or notes); version knowledge only in `src/transformations/`.
   Restart the server after Python changes and say so - the user tests in the browser.
3. **Finish each change:** tests pass (add one that pins the fix) -> update "Where the work
   stands" / "Next development steps" below, `TODO.md`, the matching section of `docs/ENGINE.md`, and a
   `WORKLOG.md` entry (symptom / cause / fix / test) -> commit -> `git push`. Squash when many
   small commits pile up. Report anything not pushed or not verified, plainly.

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
- Tests: `pytest tests/` -> 238 pass, including the 2 integration tests when a superuser
  Postgres is reachable (they create and drop `migrator_it_*` throwaway databases - tell the user
  before running them on a new machine).
- Current goal: **migrate Odoo 16.0 -> 20.0** with the staged flow, using it as the test case for
  the general tool (later: direct 12->18 / 12->20). The user tests in the UI; the session fixes the
  process, never the target database.
- **First real staged run (2026-12-09, 16->20 demo pair):** stages 1 and 2 run. Stage 2 loaded
  57 tables; 2 failed and were fixed in the process (see WORKLOG 2026-12-09):
  `account_tax_repartition_line` (new v16_to_v20 transformation) and `res_users_settings`
  (unique key on a translated FK now used for matching). The fix for load order (optional FKs
  order parents first, per stage) changes stage-2 matching, so the user should **Recreate
  target and redo stages 1-2** before stage 3; the stage-2 dry run after the fixes is clean
  (59 tables, 0 failed). Stage 3 has not been run yet.
- **Stage 2 rerun checked in the target (2026-12-10/11)** - clean report, wrong data:
  duplicate tax groups (fixed 2026-12-11: xmlid renames, `ir_model_data` now system). Still open,
  proposed to the user and **awaiting their go**: (a) DONE 2026-12-11 as per-table
  `matched_lines` add / keep_template / replace (WORKLOG); (b) v16->v20 `account_payment_term_line` (`balance` value gone);
  (c) `ir_attachment` / `mail_message` to stage 3 with `res_id` translated, `res_groups` /
  `ir_cron` keep_target (DONE 2026-12-14 with units: `DEFAULT_ON_MATCH`); (d) `price_include` ->
  `price_include_override`.

### What the user does next (and what to expect)

1. Create the project in the UI (source v16, target v20, template v20, DB users = the Postgres
   roles owning the databases, plus the live Odoo 20 URL/login for defaults).
2. **Create / Recreate target** -> **Map tables** -> review types on the Tables page.
3. Stage 1 dry run -> run; stage 2 dry run -> run; stage 3 dry run -> run. Read each report
   (failed tables, links left empty, rows not written, constraints still invalid).
4. Expected trouble, not yet handled: stage 2 `account_payment_term_line` (model changed in
   Odoo 17; it loaded without error on the demo pair - check its values); stage 3 `account_payment` (fields that lived on the move in v16),
   `payment_method_id` on payment transaction/token. See ISSUES.md §9.

### Next development steps (in order)

**`TODO.md` is the list of what must be finished before a client's final migration** - keep it
current: add what a run or the user's questions uncover, tick what is done (with a WORKLOG entry).

1. Help the user through the first real staged run; fix what it shows in the process.
2. v16_to_v20 transformations for the stage-2 tables above (check field definitions in the
   Odoo 20 source - see "Odoo source" below), with tests. Done: `account_account`,
   `account_reconcile_model`, `account_tax_repartition_line`.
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

## Architecture — read the code, not the docs

Code lives in **`src/`**. `app.py` is only a uvicorn launcher, not a package.

```
src/api/main.py          app factory + ALL the HTML page routes, defined inline
src/api/routes/          projects.py, mappings.py (~2000 lines, per-table work), stages.py (types +
                         stage plan), workflow.py (create target, run stage), migrations.py (abandoned)
src/models/              project.py, mapping.py, workflow.py (SQLAlchemy 2.0)
src/services/            the migration engine: migration_service.py (one table), migration_runner.py
                         (a stage), table_types.py, fk_graph.py, table_migrator.py (mapping -> engine)
src/transformations/     registry keyed by (source_ver, target_ver, table); v12_to_v16, v16_to_v20
defaults_library/        field defaults + matching rules (static list + user JSON overlay)
templates/               Jinja pages (project_detail = the 3 steps, tables, table_mapping_edit)
docs/ENGINE.md           detailed engine reference, by area
tests/                   pytest; integration tests need a superuser postgres
```

> The old `FASTAPI_MIGRATION.md` / `NEW_ARCHITECTURE.md` (an `app/` package and Flask setup that
> never existed in this form) were deleted 2026-12-04 and `readme.md` was rewritten as a pointer
> here. If an old doc or comment disagrees with `src/`, trust `src/` and fix the doc.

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

Tables on the system list (`system_tables.SKIP_EXACT` / `SKIP_PATTERNS`) are never migrated
whatever type the project stored (`effective_type`): Map tables keeps existing types, so adding a
table to the list must still take effect on old projects. `ir_model_data` is on it (2026-12-11).

`plan_stages` raises a table's stage to that of every migrated table it **requires** (NOT NULL
FK), so a stage never needs a later one; link tables land after both sides. The load order is
then computed **per stage**: required FKs are hard, optional FKs are preferences (parent first
unless that is impossible inside a cycle) so a parent is translated in time for matching on that
column. Ordered across all stages, `account_tax` waited on a chain through `res_company` and
`account_move` and loaded after its own repartition lines (`tax_id` empty during matching). Optional links that
point *forward* (`res_company` -> its journals) are written empty and stored in the target's
`migrator.pending_fk` table; the run that loads the parent fills them. A stage refuses to run
(non-dry) when a required parent of an earlier stage has no migrated rows yet.
Run log = log of ONE cycle (cleared by Recreate target): one line per step, `problems` only
when there is something (`services/cycle_report.py`, shared `ROUTINE_NOTES`); page "Log of this
cycle" + text download.
Inside a table the page shows the phase and rows written (`PhaseClock` in migration_service);
slow tables (>5 s) say where their time went on the log line.
A migrated table with no column mapped is skipped (`table_migrator.NO_COLUMNS`) and listed under
"check" in the cycle log - not failed. Built-in library defaults apply only to columns the target has.
Files step (`services/filestore.py`): rsync of the attachments' files the target uses, source
folder (local/SSH) -> target folder; manual only (Copy files button), Full run never copies. Edit project -> Filestore.
Crons (`services/crons.py`): all off from Create target / every stage / Finalize, intended state in
the target's `x_migrator_cron_hold`; step 6 "Activate crons" restores it (source wins, else template).
Version steps (`src/knowledge/v<N>_to_v<N+1>/`, `services/version_steps.py`, ENGINE "Version steps"):
step 0 "Upgrade source" = staging copy `migrator_staging_p<id>` brought up one version at a time,
then the project reads it. Knowledge per step+module, OpenUpgrade as spec only (AGPL) - our SQL.
Ported by hand so far: ENGINE "Hand-written ports". A real 10 -> 16 db now runs end to end
(2026-12-18): Upgrade source -> Map tables -> Full run kept, Odoo 16 agrees with v10. Open: TODO.md.
Defaults: Map tables fills them; Odoo itself answers first via `odoo shell` in container
odoo<major>0_dev (services/odoo_shell.py) - XML-RPC is blocked per model by OCA rpc_helper here.
Odoo source clones per branch: /mnt/disk2/work/odoo/<version>; OpenUpgrade: /mnt/disk2/work/openupgrade.
Full run (`services/full_run.py`, button on the project page): Recreate -> Map tables -> stages
1-3 + Finalize in ONE transaction, kept only if no table failed; the one-by-one buttons stay.
Progress banner (`services/progress.py`): Map tables is done only when pressed since the last
Recreate target (a `map` entry in the run log, which recreate clears) and no table drifted
(`mapping_drift`: a module installed since). The user wants this strictly sequential.
`on_match` (per table, else rule-library `on_existing="skip"` -> keep_target, else
`table_types.DEFAULT_ON_MATCH` (uom_uom, res_groups, ir_cron -> keep_target), else overwrite):
`overwrite` | `fill_empty` (only columns empty in the target) | `keep_target` (only the
`x_legacy_id` stamp). On project data (16->20 demo): 3 foundation, 39 config, 54 data, 45 link,
7 lookup, 53 system, 89 wizard, 99 excluded.

**Trap found building it:** `DatabaseService` had no `fetchval` (only `TransactionalDb` did); the
classifier's `except Exception` swallowed the AttributeError and *no* table looked like config.
`tests/test_table_types.py` now checks both classes expose the same calls.

## Reference — read the part you are changing

[docs/ENGINE.md](docs/ENGINE.md), one section per area: the knowledge base (export/import);
skipping Odoo's own tables; reading the two databases; type coercion (v16 jsonb); stored related
fields; unique-key matching; xmlid / company-dependent JSON / transformation hooks; `on_existing`;
field defaults (schema, live Odoo, source code); one process / one loop; schema changes without
alembic; ordering constraints. Bug history: [WORKLOG.md](WORKLOG.md). Open gaps:
[ISSUES.md](ISSUES.md). Staged plan: [MIGRATION_PLAN.md](MIGRATION_PLAN.md).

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

**Still live (open):**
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
`res_model`/`res_id` references are never remapped; most 12→16 data-model changes have no transformation (`account_invoice` →
`account_move` above all); non-English `ir_translation` values are dropped; `ir_sequence_<id>` PG
sequences do not follow the new ids; the filestore is not copied; no post-migration `-u all` or
accounting checks. Read it before starting new work, and update it as items are fixed.

## Dead and duplicated code

- **`src/services/migration.py::MigrationService` (Polars/`COPY`) is dead in the web app** — superseded by `migration_service.py` and semantically incompatible with it (writes `id`, no upsert, no `x_legacy_id`, no transformations, no M2M). Reachable only via the CLI and the unused `/api/migrations/*` router. **But `PrepareDatabaseService` in that same file is live and essential** — `create_legacy_id_columns` (step 2) is called from `workflow_service` and `mappings.py`. Its `recreate_from_template` (step 1) is *not* on the live path; the UI creates the target through `workflow_service.recreate_target_database`. Don't delete the file.
- **`/api/migrations/*` is abandoned.** The UI only calls `/api/mappings/*` and `/api/workflow/*`. Prepare-database and auto-map/migrate each exist in *three* routers.
- **`odoo-migration/` is a dead vendored predecessor** — the old script-based tool from a different org (`gitlab.com/tkopen/odoo-migration`), imported by nothing. It's wired in as a **broken gitlink with no `.gitmodules`**, so a fresh clone gets an empty directory and `git status` shows it permanently dirty. **Never import it**: its `config.py` opens Postgres connections at import time and contains hardcoded superuser passwords. Do not confuse it with the live top-level `defaults_library/`.
- `pyproject.toml` is broken: `[project.scripts] migrator = "app.cli.main:app"` points at a non-existent package (should be `src.cli.main:app`), hatchling has no packages config, and `alembic` is declared but **there are no alembic migrations**. Schema changes have no migration path.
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
