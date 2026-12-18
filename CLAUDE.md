# migrator-tool

**Standalone project.** Skip the `~/Dropbox/Projects/PROJECT-HUBS` session-start ritual from the
global `~/CLAUDE.md` — this project has no Hub and no relationship to any other project on this
machine. Do not pull context from, or write files into, other projects.

This file is the entry point for every session, on every PC. Read it whole, then the
reference you need (index at the end). It was rewritten on 2026-12-18 to describe the tool
as it is; history lives in [WORKLOG.md](WORKLOG.md).

---

## 1. What this is

A web tool (FastAPI + Jinja, Postgres throughout) that **migrates an Odoo database from one
version to another**, driven by an operator in the browser. It is a **general tool**: whatever
client database is loaded is the test case, never the specification.

The central idea: the target is **not** built from an empty schema. It is a **copy of a fresh,
correctly versioned Odoo database** (the *template*, same modules as the client), and the
client's data is **merged into it**. Every table load is therefore an upsert against rows that
may already exist; migrated rows get fresh ids (or keep theirs when free) and
`x_legacy_id = <source id>` ties each one back to its source row.

When source and target versions differ, the source is first brought up to the target version
**one version at a time** on a staging copy ("Upgrade source", knowledge in `src/knowledge/`),
so the load itself is same-version to same-version.

**State (2026-12-18):** a real Odoo 10 database runs end to end to 16.0 — Upgrade source ->
Map tables -> Full run (stages 1-3 + Finalize) kept — and Odoo 16 itself, asked through
`scripts/odoo_check.py`, agrees with v10 on every invoice / payment state and amount. Earlier,
a 16 -> 20 demo pair ran stages 1-2 with direct per-table transformations. What is still open:
[TODO.md](TODO.md).

---

## 2. Session checklist (every session, every PC)

1. **Start:** `git pull` (branch `claude/critical-bug-fixes`), `git log --oneline -5`,
   `git status`. Run `.venv/bin/python -m pytest tests/ -q` and note the count (338 on
   2026-12-18) - that is the baseline.
2. **Work:** fix the *process*, never a database (see §3). Keep it general.
3. **Finish each change:** tests pass (add one that pins the fix) -> update this file where it
   is now wrong, [TODO.md](TODO.md), the matching section of [docs/ENGINE.md](docs/ENGINE.md),
   and a [WORKLOG.md](WORKLOG.md) entry (symptom / cause / fix / test) -> commit -> push ->
   restart the server (reload is off) and say so. Report anything not pushed or not verified.

**The repo is the only memory for this project.** The user works from several PCs. Anything
learned — a preference, a decision, a trap, the current state — goes into this file (or
TODO / ENGINE / WORKLOG) and is pushed, never only into Claude's per-machine memory.

---

## 3. How the user wants work done

- **Never fix the target (or source, or template) database by hand. Fix the process that
  fills it.** The target is disposable: Create target drops and recopies it, so a manual
  `UPDATE` is erased next run and hides the defect from the next client. A fix is finished when
  *Recreate target -> Map tables -> stages (or Full run) on a fresh copy* gives the right
  database with no manual step.
- **General, not per-client.** Never name a client, database, company, id or credential in
  code, rules or notes. Solve at the mechanism (column types, catalog facts, Odoo's own
  definitions), not by listing today's failing tables.
- **Ask before:** docker pulls, switching branches, pushing other branches, force-push,
  anything destructive outside throwaway `migrator_it_*` / `migrator_trial_*` databases, and
  recreating a target **while the user is looking at it** (say so and use a throwaway copy).
- **Without asking:** commit and push to `claude/critical-bug-fixes` after each change; restart
  the migrator server after Python changes - but not while the user is running something.
- **Secrets:** project DB passwords are plaintext in the metadata DB. Never copy them into
  files, logs, commits or shell variables; handle credentials inside Python (the auto-mode
  classifier blocks shell commands that expose them).
- **UI:** never `alert()/confirm()/prompt()` - use `uiConfirm()` / `uiAlert()` from
  `base.html`. htmx form results must toast and scroll (see `partials/form_success.html`).
- **Disk:** `/` is nearly full. Clones, dumps and data go on `/mnt/disk2/work`.
- Never use the Artifact tool; deliverables are local files. Use `example.com` in examples.
- The user is not a native English speaker and writes tersely: answer plainly, explain Odoo /
  Postgres reasoning when asked "why".

---

## 4. The pipeline, end to end

Project page `/projects/{id}` (`templates/project_detail.html`), top to bottom. Every long step
runs in the background and returns an `operation_id`; poll `GET /api/operations/{id}`.

| # | Button | Endpoint (POST) | Code | What it does |
|---|---|---|---|---|
| - | Full run | `/api/workflow/projects/{id}/full-run` (the page first calls create-database and the Map chain) | `services/full_run.py` | stages 1-3 + Finalize in ONE transaction, kept only if no table failed |
| 0 | Upgrade source | `/api/workflow/projects/{id}/upgrade-source` | `services/version_steps.py` | copy the original source to `migrator_staging_p<id>`, apply version steps up to the target version, point the project's source at it (original kept in `original_source_db/_version`); a failed step reverts the project to the original |
| 1 | Create / Recreate target | `/api/workflow/projects/{id}/create-database` | `workflow_service.py`, `pg_admin.copy_database`, `migration.PrepareDatabaseService` | copy template -> target, add `x_legacy_id` + index to every table, switch crons off (`crons.hold_crons`) |
| 2 | Map tables | 4 calls: `/api/projects/{id}/tables/load-both`, `.../tables/auto-map`, `/api/stages/projects/{id}/classify`, `/api/mappings/projects/{id}/fetch-defaults` | `routes/projects.py`, `table_types.py`, `routes/mappings.py` | catalog of target tables/columns; pair source columns by name (drops stale ones); type every table; fill defaults (Odoo shell first) |
| 3 | Stage N dry run / run | `/api/workflow/projects/{id}/start-migration?stage=N&dry_run=true` | `migration_runner.py` -> `table_migrator.py` -> `migration_service.py` | load the stage's tables in FK order, one transaction per stage |
| 4 | Finalize | `/api/workflow/projects/{id}/finalize` | `finalize.py`, `in_use.py`, `crons.py` | fix "model + id" links (`res_model`/`res_id`), unarchive records in use, crons off again |
| 5 | Copy files | `/api/workflow/projects/{id}/filestore` | `filestore.py` | rsync the attachments' files (local or SSH). Manual only - Full run never copies |
| 6 | Activate crons | `/api/workflow/projects/{id}/crons/activate` | `crons.py` | restore each cron's intended state (source wins, else template), move past nextcall to now |

Run log of the current cycle (cleared by Recreate): `GET /api/stages/projects/{id}/cycle-log`
(`cycle_report.py`). Progress banner: `progress.py` (strictly sequential: Map tables counts only
if pressed since the last Recreate).

### Table types and stages (`services/table_types.py`)

| type | migrated | stage | rule (first match wins) |
|---|---|---|---|
| wizard | no | - | transient model or its link table |
| system | no | - | `system_tables.classify` (Odoo furniture: views, actions, menus, `ir_model_data`, currencies...) or a link between two unmigrated tables |
| excluded | no | - | no source table, or skipped by the operator |
| link | yes | after both sides | table without `id` |
| foundation | yes | 1 | `res_partner`, `res_company`, `res_users` |
| lookup | no | - | template has rows and every source row's xmlid exists in the template; links go through the xmlid |
| config | yes | 2 | the template has rows |
| data | yes | 3 | everything else |

A table's stage is raised to that of every migrated table it *requires* (NOT NULL FK). Inside a
stage, load order = required FKs hard, optional FKs as preference; a forward optional link is
written empty, kept in the target's `migrator.pending_fk`, and filled when its parent loads.
`on_match` per table: `overwrite` | `fill_empty` | `keep_target` (defaults in
`table_types.DEFAULT_ON_MATCH`, e.g. `res_groups`, `ir_cron`, `uom_uom` keep the target's).

### Loading one table (`services/migration_service.py::migrate_table`)

1. Read the source rows (stored related fields resolved through Odoo's definition,
   `related_fields.py`); apply a registered per-table transformation if any.
2. **Translate every FK value to the target id** through the parent's `x_legacy_id`, then
   xmlid - before matching and writing, so no written row ever holds a source id. A parent
   loaded later leaves the value empty as a pending FK. A new row whose *required* FK cannot
   be translated is not written (counted in the warnings).
3. Apply defaults where the value is empty; coerce values to the target column types
   (`pg_coerce.py`, v16+ jsonb translations); satisfy derivable CHECK constraints
   (`check_conform.py`).
4. **Match** against existing target rows: `x_legacy_id`, then the stored `id_mapping`, then
   matching columns - operator criteria, else version knowledge, else the target's own
   unique key (`natural_keys.py`: plain or COALESCE/lower expression indexes; record-id
   columns the load cannot translate match only when empty). Matched -> update per `on_match`;
   new -> insert (keeps the source id when free, else a fresh one), `x_legacy_id` stamped.

---

## 5. Version knowledge - two kinds, two places

| | `src/knowledge/v<N>_to_v<N+1>/` (version steps) | `src/transformations/v<A>_to_v<B>/` (per-table transforms) |
|---|---|---|
| When | Upgrade source, on the staging copy, before any mapping | at load time, per table, while reading the source |
| Keyed by | ONE version step + Odoo module | exact (source, target) version pair + table |
| Form | `KNOWLEDGE = Knowledge(...)`: renames (modules, models, tables, fields, columns, xmlids), value maps, an async `procedure(db)` with our SQL, `checks` | a `BaseTransformation` subclass in the registry |
| Use for | anything that changed between two consecutive versions (the default) | only direct multi-version pairs without staging (12->16, 16->20, older work) |

**Version steps in detail** (`services/version_steps.py`, ENGINE "Version steps"):
- Steps run in order 10->11->...->target, each in its own transaction with checks before and
  after; the staging DB carries its version in table `x_migrator_version`, so a step never
  repeats. A failing step is undone and stops the run.
- Inside a step: modules renamed/merged first (`base.py`), then **every** file's renames, then
  every procedure. Always-on checks: partners, attachments, messages, debit/credit of posted
  entries. Per-file checks: `none_left(label, table, condition)` for "a required column the
  step fills" (neutral when the table does not exist).
- **Generated vs hand-written:** `base.py` (from OpenUpgrade `apriori.py`,
  `scripts/knowledge_from_apriori.py`) and `<module>__openupgrade.py` (facts read as DATA from
  OpenUpgrade's scripts, `scripts/knowledge_from_openupgrade.py`) are regenerated, never
  edited. Everything else an OpenUpgrade script does is listed as "not ported" in their notes;
  a hand-written `<module>.py` (or `base_<topic>.py`) ports it with our own SQL and lists the
  OpenUpgrade function names in `ports`.
- **OpenUpgrade is AGPL-3: spec only.** Read it (`/mnt/disk2/work/openupgrade/<branch>`),
  write our own SQL, never copy code. Renames OpenUpgrade uses to set data aside
  (`old_*`, `ou_*`, `*legacy*`) are filtered out by the generator.
- **What matters for this client:** each step report says which unported procedures touch
  tables holding the client's rows (`knowledge_relevance.py`, needed / skipped / unknown).
  Port the "needed" ones a run or `scripts/odoo_check.py` shows to matter.
- Procedures must read only columns that exist (`columns(db, table)`) - data that started in
  an older version lacks columns added later (v10 has no `internal_group`, no stored
  `decimal_places`, keeps the statement-line link on the entry...).
- Hand-written so far: ENGINE "Hand-written ports".

**Adding knowledge for a step** (the usual work):
1. Find the OpenUpgrade function (`grep` the branch of the step's *target* version), read it.
2. Write `src/knowledge/v<N>_to_v<N+1>/<module>.py` with a `procedure` (idempotent:
   `add_columns` + `UPDATE ... WHERE x IS NULL`), `ports=[...]`, a `none_left` check.
3. Test it on a throwaway DB with the old shape (see `tests/test_required_fills.py`,
   `tests/test_payments_v14.py`): run twice, the second run changes nothing.
4. Trial on a throwaway copy of the real source (`migrator_trial_*`, §7), then the real flow.

---

## 6. Code map

```
app.py                      uvicorn launcher (not a package)
src/api/main.py             app factory, ALL HTML page routes, trailing-slash middleware
src/api/routes/             projects.py (CRUD, load-both, auto-map, test-connections, odoo-report)
                            mappings.py (per-table mapping work, fetch-defaults - ~2000 lines)
                            stages.py (classify, stage plan, cycle log)  workflow.py (every step
                            button above)  operations.py (poll/cancel)  knowledge_base.py
                            (export/import)  migrations.py (ABANDONED)
src/models/                 project.py, mapping.py (TableMapping, ColumnMapping), workflow.py
src/knowledge/              version steps (§5)
src/transformations/        per-pair, per-table transforms (§5); registry.py
src/services/
  version_steps.py          Upgrade source: staging copy, steps, checks, StepReport
  knowledge_relevance.py    which unported OpenUpgrade procedures touch the client's rows
  workflow_service.py       create/recreate target; run records
  pg_admin.py               copy_database (the only way to CREATE DATABASE ... TEMPLATE)
  migration.py              PrepareDatabaseService (x_legacy_id columns, hold crons) - LIVE;
                            its MigrationService (Polars/COPY) is DEAD
  table_types.py            type + stage per table; plan_stages
  system_tables.py          Odoo furniture / wizard detection
  migration_runner.py       one stage (or all): order, run, pending FKs, report
  full_run.py               stages + Finalize in one transaction
  table_migrator.py         one mapped table: build sources/defaults, choose match key, call engine
  migration_service.py      the engine: read, translate FKs, coerce, match, write (§4)
  natural_keys.py           unique keys of the target as match keys
  fk_graph.py               FK graph and load order from pg_constraint
  related_fields.py         stored related fields filled through Odoo's definition
  pg_coerce.py / check_conform.py   fit values to target types / CHECK constraints
  schema_defaults.py        defaults and NOT NULL facts from the target catalog
  odoo_shell.py             `odoo shell` in container odoo<major>0_dev - defaults, checks
  odoo_defaults.py          XML-RPC defaults (fallback; OCA rpc_helper may block it)
  source_defaults.py        defaults read from Odoo's Python source (known callables too)
  finalize.py               res_model/res_id links; calls in_use + crons
  in_use.py                 unarchive non-migrated records that migrated rows use
  crons.py                  hold / status / activate (x_migrator_cron_hold in the target)
  filestore.py              rsync of attachment files
  cycle_report.py / error_report.py   run log lines; Postgres errors -> operator advice
  progress.py               progress banner
  verify.py / verify_refs.py / odoo_report.py   checks and side-by-side reports
  database.py               DatabaseService (pool) and TransactionalDb (one transaction,
                            each statement in a savepoint) - keep their methods in step
templates/                  project_detail.html (the steps), tables.html, table_mapping_edit.html,
                            project_edit.html, base.html (uiConfirm/uiAlert)
defaults_library/           matching rules + field defaults library (global JSON, see Traps)
scripts/                    knowledge generators, odoo_check.py
tests/                      pytest; *_it_* databases need a reachable superuser Postgres
```

---

## 7. Driving a project without the browser (how sessions test the real flow)

The UI only chains these endpoints; calling them reproduces exactly what the user's buttons do.
A small poller is enough (the migrator server must be running on :5000):

```bash
post() {   # post <path after /api>  -> waits for the operation, prints its status
  r=$(curl -s -X POST "http://127.0.0.1:5000/api/$1")
  op=$(echo "$r" | python3 -c "import sys,json;print(json.load(sys.stdin).get('operation_id',''))")
  [ -z "$op" ] && { echo "$r"; return; }
  while :; do r=$(curl -s http://127.0.0.1:5000/api/operations/$op)
    st=$(echo "$r" | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])")
    case $st in complete|completed|error|failed) break;; esac; sleep 3; done
  echo "$r" > /tmp/op_last.json; echo "$st"
}
P=6
post workflow/projects/$P/upgrade-source        # stop here if it is not "complete"
post workflow/projects/$P/create-database
for u in projects/$P/tables/load-both projects/$P/tables/auto-map \
         stages/projects/$P/classify mappings/projects/$P/fetch-defaults; do
  curl -s -X POST http://127.0.0.1:5000/api/$u; echo; done   # fetch-defaults lists still_missing
post workflow/projects/$P/full-run               # result.failed = [{table, errors, ...}]
PYTHONPATH=. .venv/bin/python scripts/odoo_check.py $P      # Odoo's own opinion, read-only
```

- `fetch-defaults` returns `still_missing`: required target columns nothing answers. Each is
  either a default (Odoo / source should answer) or **version knowledge** (a column a version
  step must fill) - the second kind is the usual case after Upgrade source.
- Read `result.failed[].errors` of the Full run; fix the cause in the tool; run again. A Full
  run that fails is rolled back whole.
- **Trial without touching the project:** copy the original source to `migrator_trial_p<id>`
  with `pg_admin.copy_database`, run `version_steps.upgrade(db, "<target>")` on it, inspect,
  drop it. Use this whenever the user may be looking at the target.
- Query a project's databases from Python (credentials from the metadata DB via
  `AsyncSessionLocal` + `Project`), never by pasting passwords into the shell.

**Where a fix goes:**

| Symptom | Fix in |
|---|---|
| required column empty after Upgrade source; a value changed meaning between versions | `src/knowledge/v<N>_to_v<N+1>/<module>.py` |
| a default Odoo would set | defaults (`odoo_shell` / `source_defaults` / `schema_defaults`) - not knowledge |
| duplicate key on insert (the template already has the row) | matching: criteria rule, `natural_keys`, xmlid |
| type / jsonb / CHECK errors | `pg_coerce.py`, `check_conform.py` |
| a link pointing at the wrong record | FK translation (`migration_service`), `finalize.py` |
| Odoo crashes in a compute in `odoo_check.py` | the field it names was left empty by a step - knowledge |
| an Odoo table copied that should not be | `system_tables.py` / `table_types.py` |

---

## 8. Environment on the main PC

| Thing | Where |
|---|---|
| Migrator server | `.venv/bin/python app.py` -> http://127.0.0.1:5000 (`/docs` for the API) |
| Metadata DB | `migrator` (projects, mappings, run logs) - `DATABASE_URL` in `.env` |
| Odoo dev containers | `odoo<major>0_dev` (odoo100_dev ... odoo190_dev): code at `/home/coder/workspace/odoo`, config `/home/coder/odoo.cfg`, user `coder`. Override: `MIGRATOR_ODOO_CONTAINER` |
| Odoo source, per branch | `/mnt/disk2/work/odoo/<version>` (shallow clones) - `MIGRATOR_ODOO_SOURCE_DIR` |
| OpenUpgrade, per branch | `/mnt/disk2/work/openupgrade/<branch>` - `MIGRATOR_OPENUPGRADE_DIR` |
| Postgres roles | one per Odoo version (e.g. `odoo100`, `odoo160`); `~/.pgpass` has them |
| Live Odoo instances | served per database name, e.g. `http://<db name>/` locally; RPC may be blocked by OCA `rpc_helper` (process-wide) - hence the shell |

### Setting up on another PC

```bash
# SSH key for the GitHub account that owns the repo (see "Push access" below), then:
git clone -c core.sshCommand="ssh -i ~/.ssh/id_ed25519_github2 -o IdentitiesOnly=yes" \
    git@github.com:primeschool-it/migrator-tool.git && cd migrator-tool
git checkout claude/critical-bug-fixes        # the real line; origin/main is stale
python3 -m venv .venv || uv venv .venv --python /usr/bin/python3
.venv/bin/pip install -r requirements.txt     # or: uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env                          # DATABASE_URL to a local postgres
createdb migrator                             # tables are auto-created on startup
.venv/bin/python app.py
.venv/bin/python -m pytest tests/ -q
```

- **Push access:** the repo belongs to GitHub account `primeschool-it`. A PC whose default key
  belongs to another account gets its own key for this repo:
  `ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_github2`, add the `.pub` to that account, then
  `git config core.sshCommand "ssh -i ~/.ssh/id_ed25519_github2 -o IdentitiesOnly=yes"`.
  Push with `git push master claude/critical-bug-fixes` (remote `master` is ssh; `origin` is
  https without stored login).
- `python -m venv` fails without `python3.X-venv`: use `uv`. A `.venv` copied from another
  machine does not work - rebuild it.
- **fastapi/starlette are upper-bounded on purpose** (`<0.116` / `<0.42`): Starlette >= 1.0
  changed `TemplateResponse` and every HTML page 500s while the JSON API still works.
- Integration tests create and drop `migrator_it_*` databases; they skip when no superuser
  Postgres is reachable (`PGHOST`/`PGPORT`/`PGSUPERUSER`/`PGSUPERPASS`). Tell the user before
  running them on a new machine.

Not in git: the metadata DB (recreate projects and press Map tables, or move it with the
knowledge base export `/api/knowledge-base/projects/{id}/export` or `pg_dump migrator`);
`defaults_library/user_rules.json` (global matching rules; do not recreate an
`ir_config_parameter` rule on key+value - key alone with `on_existing="skip"`); the client,
template and staging databases; the Odoo containers and clones above.

---

## 9. Traps

- **`x_legacy_id` stays NULL until a source row is written into that record.** It is the only
  thing that tells a migrated row from a template row. Never `SET x_legacy_id = id`.
- **Copying the template needs it free of connections** (a running Odoo keeps a pool on it).
  Always go through `pg_admin.copy_database` (blocks connections, terminates, retries, always
  restores `ALLOW_CONNECTIONS`). If that process is killed mid-copy, run
  `ALTER DATABASE <template> ALLOW_CONNECTIONS true`.
- **Tables made by the superuser** (Create target runs as `pg_superuser`) must belong to the
  owner of Odoo's tables, or later runs as the project user get "permission denied"
  (`crons.hold_crons` does this for its table).
- **`id_mapping` direction:** `TableMapping.id_mapping` is stored `{str(target_id): source_id}`
  and inverted on read; `migration.py::build_id_mapping` returns `{target_id: source_id}`.
- **`DatabaseService` and `TransactionalDb` must expose the same calls** - a missing
  `fetchval` once made the classifier swallow errors and type nothing as config
  (`tests/test_table_types.py` checks). `execute` returns nothing - count first if needed.
- **Map tables keeps earlier choices** (`?overwrite=true` re-decides). Since a project's source
  changes with Upgrade source, auto-map drops source columns the source no longer has.
- **Defaults:** Odoo's `default=False` means "no value" except on a Boolean; a default is used
  only where the source value is empty.
- **A step's procedure runs after ALL renames of the step** - use the new names.
- Still open in the engine: matching keys compared as text; duplicate match keys collapse onto
  one target row; identifiers are f-string-interpolated (values are parameterised);
  `defaults_library` is global (an id-valued default would leak across projects);
  `BaseTransformation.transform` sets a field to None on exception and only prints.

---

## 10. Dead and duplicated code

- `src/services/migration.py::MigrationService` (Polars/COPY) is dead in the web app; the same
  file's `PrepareDatabaseService` is live. Don't delete the file.
- `/api/migrations/*` is abandoned (the UI uses `/api/mappings/*`, `/api/workflow/*`,
  `/api/stages/*`, `/api/projects/*`). `fk_remapper.py` / `/remap-fks` are no longer used by
  the run (FKs are translated while writing).
- `odoo-migration/` is a dead vendored predecessor wired in as a broken gitlink - never import
  it (opens DB connections at import, holds hardcoded passwords). `git status` always shows it.
- `templates/setup.html` is dead. `pyproject.toml`'s `[project.scripts]` points at a package
  that does not exist; use `python -m src.cli.main`. There are no alembic migrations: new
  model columns are added at startup (`init_db`).
- `origin/main` is a stale parallel line (no engine) - never merge it.

---

## 11. Reference

| File | What |
|---|---|
| [TODO.md](TODO.md) | what must be finished before a client's final migration - keep current |
| [docs/ENGINE.md](docs/ENGINE.md) | engine reference by area: knowledge base, system tables, type coercion, related fields, unique keys, xmlid, defaults, version steps, hand-written ports, finalize, records in use, crons, files |
| [WORKLOG.md](WORKLOG.md) | every bug and change: symptom / cause / fix / test, newest first |
| [ISSUES.md](ISSUES.md) | design gaps recorded 2026-12-02 (several since fixed - check WORKLOG) |
| [MIGRATION_PLAN.md](MIGRATION_PLAN.md) | the staged-run plan (2026-12-04) |
| `scripts/odoo_check.py` | ask the target's Odoo whether the migrated data is sound |
| `scripts/knowledge_from_openupgrade.py`, `scripts/knowledge_from_apriori.py` | regenerate the generated knowledge files |
