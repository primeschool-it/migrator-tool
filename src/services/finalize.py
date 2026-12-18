"""Finalize: links that name a record as "model + number", fixed after every stage ran.

`mail_message (model, res_id)`, `ir_attachment (res_model, res_id)`, `mail_followers`,
`mail_activity`... point at *any* record through the model's name and a plain integer.
That is not a foreign key, so the load copies `res_id` as the source wrote it: a source
id. After the stages it may name another record (partners got new ids because the
template had some), or none at all.

For every migrated row of such a table (x_legacy_id set):

  1. the model name is renamed where the target version renamed it
     (mail.channel -> discuss.channel, version knowledge);
  2. res_id is translated through the named model's table: x_legacy_id, then xmlid,
     then ISO code (the same translation as foreign keys);
  3. a row whose model no longer exists, or whose record is not in the target, is
     removed - it would otherwise hang on nothing, or on a random record. Counted.

Re-run safe: the value translated is always the **source row's** res_id (the row is
found by its x_legacy_id), never the value in the target. Translating a target value
a second time is how "Acme" once became "Globex".

Tables are found from the target's catalog (an integer res_id next to a res_model or
model column), not from a list. Run after the last stage: a record that a later stage
would bring is "not in the target" until then.
"""

from typing import Any, Dict, List, Optional, Tuple

import asyncpg

MODEL_COLUMNS = ("res_model", "model")


async def reference_tables(target_db) -> List[Tuple[str, str]]:
    """[(table, model column)] - tables with an integer res_id and a model-name column,
    that the migration writes into (they have x_legacy_id)."""
    rows = await target_db.fetch(
        """
        SELECT r.table_name, m.column_name AS model_col
        FROM information_schema.columns r
        JOIN information_schema.columns m
          ON m.table_name = r.table_name AND m.table_schema = r.table_schema
         AND m.column_name = ANY($1::text[])
        JOIN information_schema.columns l
          ON l.table_name = r.table_name AND l.table_schema = r.table_schema
         AND l.column_name = 'x_legacy_id'
        WHERE r.table_schema = 'public' AND r.column_name = 'res_id'
          AND r.data_type IN ('integer', 'bigint')
          AND m.data_type IN ('character varying', 'text')
        ORDER BY r.table_name, m.column_name DESC
        """,
        list(MODEL_COLUMNS),
    )
    seen, out = set(), []
    for r in rows:  # res_model preferred over model when a table has both
        if r["table_name"] not in seen:
            seen.add(r["table_name"])
            out.append((r["table_name"], r["model_col"]))
    return out


async def model_name_tables(target_db) -> List[Tuple[str, str]]:
    """[(table, column)] - every migrated table with a model-name column (for renames:
    mail_template.model, mail_activity_type.res_model... have no res_id)."""
    rows = await target_db.fetch(
        """
        SELECT m.table_name, m.column_name
        FROM information_schema.columns m
        JOIN information_schema.columns l
          ON l.table_name = m.table_name AND l.table_schema = m.table_schema
         AND l.column_name = 'x_legacy_id'
        WHERE m.table_schema = 'public' AND m.column_name = ANY($1::text[])
          AND m.data_type IN ('character varying', 'text')
        """,
        list(MODEL_COLUMNS),
    )
    return [(r["table_name"], r["column_name"]) for r in rows]


def _table_of(model: str) -> str:
    return model.replace(".", "_")


class _Translator:
    """source id -> target id per model, built once per model."""

    def __init__(self, source_db, target_db, versions, target_models, target_tables):
        self.source_db, self.target_db, self.versions = source_db, target_db, versions
        self.target_models, self.target_tables = target_models, target_tables
        self.cache: Dict[str, Dict[int, int]] = {}

    async def map_for(self, source_model: str, target_model: str) -> Dict[int, int]:
        if target_model in self.cache:
            return self.cache[target_model]
        from src.services.migration_service import _xmlid_matches
        from src.services.reference_keys import code_matches

        table = _table_of(target_model)
        mapping: Dict[int, int] = {}
        if table in self.target_tables:
            try:
                for r in await self.target_db.fetch(
                    f'SELECT id, x_legacy_id FROM "{table}" WHERE x_legacy_id IS NOT NULL'
                ):
                    mapping[r["x_legacy_id"]] = r["id"]
            except asyncpg.UndefinedColumnError:
                pass  # never prepared: only xmlids can answer
            for s, t in (await _xmlid_matches(
                self.source_db, self.target_db, _table_of(source_model), table, self.versions
            )).items():
                mapping.setdefault(s, t)
            for s, t in (await code_matches(self.source_db, self.target_db, table)).items():
                mapping.setdefault(s, t)
        self.cache[target_model] = mapping
        return mapping


async def run_finalize(project, source_db, target_db, dry_run: bool = False,
                       progress=None, source_tables: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Fix model names and res_id of every migrated "model + number" row. See module doc.

    `source_tables` maps target table -> source table (from the mappings); a table
    without one is read under its own name.
    """
    from src.transformations.registry import get_registry

    versions = (project.source_version, project.target_version)
    renames = get_registry().get_model_renames(*versions)
    target_models = {r["model"] for r in await target_db.fetch("SELECT model FROM ir_model")}
    target_tables = {r["table_name"] for r in await target_db.fetch(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
    tr = _Translator(source_db, target_db, versions, target_models, target_tables)

    def say(msg, pct=None):
        if progress:
            progress.set_status("running", msg)
            if pct is not None:
                progress.percent = pct

    out: Dict[str, Any] = {"dry_run": dry_run, "tables": [], "renamed": {},
                           "rows_translated": 0, "rows_removed": 0, "errors": []}

    # 1. Model names in tables without res_id (templates, activity types, subtypes).
    ref_tables = await reference_tables(target_db)
    ref_names = {t for t, _ in ref_tables}
    for table, col in await model_name_tables(target_db):
        if table in ref_names:
            continue  # done row by row below, from the source value
        for old, new in renames.items():
            n = await target_db.fetchval(
                f'SELECT count(*) FROM "{table}" WHERE "{col}" = $1 AND x_legacy_id IS NOT NULL', old)
            if n:
                out["renamed"][f"{table}.{col}: {old} -> {new}"] = n
                if not dry_run:
                    await target_db.execute(
                        f'UPDATE "{table}" SET "{col}" = $2 WHERE "{col}" = $1 '
                        f'AND x_legacy_id IS NOT NULL', old, new)

    # 2. + 3. Row by row, from the source's values.
    for i, (table, col) in enumerate(ref_tables, start=1):
        say(f"[{i}/{len(ref_tables)}] {table}", 5 + int(90 * i / max(len(ref_tables), 1)))
        rep = {"table": table, "model_column": col, "rows": 0, "translated": 0, "unchanged": 0,
               "renamed": 0, "removed_model_gone": {}, "removed_record_missing": {}}
        legacy = {r["id"]: r["x_legacy_id"] for r in await target_db.fetch(
            f'SELECT id, x_legacy_id FROM "{table}" WHERE x_legacy_id IS NOT NULL')}
        if not legacy:
            continue
        src_table = (source_tables or {}).get(table, table)
        try:
            src_rows = {r["id"]: r for r in await source_db.fetch(
                f'SELECT id, "{col}" AS m, res_id FROM "{src_table}" WHERE id = ANY($1::int[])',
                list(legacy.values()))}
        except asyncpg.PostgresError as e:
            out["errors"].append(f"{table}: cannot read the source ({e})")
            continue
        current = {r["id"]: (r["m"], r["res_id"]) for r in await target_db.fetch(
            f'SELECT id, "{col}" AS m, res_id FROM "{table}" WHERE x_legacy_id IS NOT NULL')}

        updates, removes = [], []
        for tid, sid in legacy.items():
            src = src_rows.get(sid)
            if src is None or not src["m"]:
                continue  # not linked to a record (a message without model)
            rep["rows"] += 1
            model = renames.get(src["m"], src["m"])
            if model != src["m"]:
                rep["renamed"] += 1
            if model not in target_models:
                rep["removed_model_gone"][src["m"]] = rep["removed_model_gone"].get(src["m"], 0) + 1
                removes.append(tid)
                continue
            new_id = src["res_id"]
            if src["res_id"]:  # 0 / NULL = "no record", nothing to translate
                new_id = (await tr.map_for(src["m"], model)).get(src["res_id"])
                if new_id is None:
                    k = model
                    rep["removed_record_missing"][k] = rep["removed_record_missing"].get(k, 0) + 1
                    removes.append(tid)
                    continue
            if current.get(tid) == (model, new_id):
                rep["unchanged"] += 1
            else:
                rep["translated"] += 1
                updates.append((model, new_id, tid))

        if not dry_run and (updates or removes):
            sp = target_db.savepoint() if hasattr(target_db, "savepoint") else None
            try:
                if sp is not None:
                    await sp.start()
                if removes:
                    await target_db.execute(
                        f'DELETE FROM "{table}" WHERE id = ANY($1::int[])', removes)
                if updates:
                    await target_db.executemany(
                        f'UPDATE "{table}" SET "{col}" = $1, res_id = $2 WHERE id = $3', updates)
                if sp is not None:
                    await sp.commit()
            except Exception as e:  # noqa: BLE001 - reported, the others carry on
                if sp is not None:
                    await sp.rollback()
                out["errors"].append(f"{table}: {e} - nothing of this table was changed")
                rep["error"] = str(e)
        out["rows_translated"] += rep["translated"]
        out["rows_removed"] += (sum(rep["removed_model_gone"].values())
                                + sum(rep["removed_record_missing"].values()))
        out["tables"].append(rep)
    from src.services.in_use import unarchive_in_use
    try:
        out["unarchived"] = await unarchive_in_use(target_db, dry_run)
    except Exception as e:  # noqa: BLE001 - reported, Finalize carries on
        out["errors"].append(f"unarchiving records in use: {e}")
    if not dry_run:  # crons stay off until "Activate crons" - see services/crons.py
        from src.services.crons import hold_crons
        try:
            out["crons"] = await hold_crons(target_db, source_db)
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"ir_cron: could not switch the crons off: {e}")
    return out
