# Worklog

What changed, why, and how to tell it worked. Newest first. Every entry follows the
same shape: **symptom** (what you saw), **cause** (what the code actually did),
**fix** (what it does now), **test** (what stops it coming back).

The standing rule behind all of it: never repair the destination database by hand. If
a row is wrong, the process that wrote it is wrong. A fix counts only when
`create → map → prepare → migrate` on a *fresh* copy of the template produces the
right database with no manual step.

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
