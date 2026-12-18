"""Bring a STAGING copy of the source up to the target version, one version step at a time.

    source db --copy--> staging db --10->11--> --11->12--> ... --15->16--> (v16 shape)
                                                                    |
                         Map tables / stages / Finalize copy it into the clean template

The client's source is never written: the staging copy is (`staging_name(project)`).
Each step is one transaction: the module renames of `base`, then every installed module's
facts (models, tables, fields, columns, xmlids, values), then its procedure; the checks are
measured before and after - a difference, or any error, undoes the whole step and stops.

Where the data is: `x_migrator_version` (one row) in the staging db says which version its
data has reached, so running again continues from there and never applies a step twice.
Knowledge lives in src/knowledge/ (see its docstring and docs/ENGINE.md, "Version steps").
"""

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from src.knowledge import Check, Knowledge, Pair, knowledge_for, major, steps_between

MARKER = "x_migrator_version"
# Columns that hold a model name ("res.partner") - a model rename rewrites them.
MODEL_NAME_COLUMNS = ("model", "res_model", "relation", "src_model", "model_name",
                      "res_model_name")


class StepFailed(Exception):
    pass


@dataclass
class StepReport:
    step: str
    applied: List[str] = field(default_factory=list)     # modules whose knowledge ran
    skipped: List[str] = field(default_factory=list)     # knowledge for modules not installed
    unknown: int = 0          # installed modules with no knowledge for this step
    not_ported: Dict[str, List[str]] = field(default_factory=dict)  # OpenUpgrade procedures
    # of those, which touch tables holding this client's rows (services/knowledge_relevance)
    relevance: Dict[str, Any] = field(default_factory=dict)
    checks: List[str] = field(default_factory=list)
    drafts: List[str] = field(default_factory=list)      # applied knowledge not yet verified
    error: Optional[str] = None

    def summary(self) -> str:
        if self.error:
            return f"{self.step}: FAILED - {self.error}"
        s = f"{self.step}: {len(self.applied)} module(s) applied"
        if self.drafts:
            s += f" ({len(self.drafts)} draft)"
        if not self.applied:
            s = f"{self.step}: no knowledge yet"
        n = sum(len(v) for v in self.not_ported.values())
        if n:
            s += f"; {n} OpenUpgrade procedure(s) not ported yet"
            if self.relevance:
                need = sum(len(v) for v in self.relevance.get("needed", {}).values())
                s += (f" - {need} touch this data, {len(self.relevance.get('unknown', []))} "
                      "to check by hand")
        if self.unknown:
            s += f"; {self.unknown} installed module(s) with no knowledge for this step"
        return s

    def to_dict(self) -> Dict[str, Any]:
        return {**self.__dict__, "summary": self.summary()}


def gaps(knowledge: List[Knowledge], installed: set) -> Dict[str, List[str]]:
    """{module: [OpenUpgrade procedures not ported yet]} for the installed modules of a
    step - read from the generated files' notes, minus what hand-written files `ports`."""
    import re
    ported = {f for k in knowledge for f in k.ports}
    out: Dict[str, List[str]] = {}
    for k in knowledge:
        if k.module != "base" and k.module not in installed:
            continue
        for n in k.notes:
            m = re.search(r"not ported - (.*)", n)
            if m and " uses " not in n:
                todo = [f.strip() for f in m.group(1).split(",") if f.strip() not in ported]
                if todo:
                    out.setdefault(k.module, []).extend(todo)
    return out


def staging_name(project) -> str:
    return f"migrator_staging_p{project.id}"


# --- reading the database ---------------------------------------------------------------

async def data_version(db) -> Optional[str]:
    """The version the data has reached: the marker, else base's installed version."""
    if await db.fetchval(f"SELECT to_regclass('public.{MARKER}') IS NOT NULL"):
        v = await db.fetchval(f"SELECT version FROM {MARKER} LIMIT 1")
        if v:
            return v
    raw = await db.fetchval(
        "SELECT latest_version FROM ir_module_module WHERE name = 'base'")
    return f"{major(raw)}.0" if raw else None


async def installed_modules(db) -> set:
    return {r["name"] for r in await db.fetch(
        "SELECT name FROM ir_module_module WHERE state IN ('installed', 'to upgrade')")}


async def _table_exists(db, table: str) -> bool:
    return bool(await db.fetchval("SELECT to_regclass($1) IS NOT NULL", f'public."{table}"'))


async def _column_exists(db, table: str, column: str) -> bool:
    return bool(await db.fetchval(
        "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name = $1 AND column_name = $2", table, column))


async def _set_marker(db, version: str) -> None:
    await db.execute(f"CREATE TABLE IF NOT EXISTS {MARKER} (version text NOT NULL)")
    await db.execute(f"DELETE FROM {MARKER}")
    await db.execute(f"INSERT INTO {MARKER} (version) VALUES ($1)", version)


# --- facts, applied generically -----------------------------------------------------------

async def rename_module(db, old: str, new: str, merge: bool = False) -> None:
    """A module renamed (or merged into another): its records' xmlids follow it."""
    if not await db.fetchval("SELECT count(*) FROM ir_module_module WHERE name = $1", old):
        return
    # an xmlid both modules have: the new module's wins, the old one is dropped
    await db.execute(
        "DELETE FROM ir_model_data o USING ir_model_data n WHERE o.module = $1 "
        "AND n.module = $2 AND n.name = o.name", old, new)
    await db.execute("UPDATE ir_model_data SET module = $2 WHERE module = $1", old, new)
    if await _column_exists(db, "ir_translation", "module"):
        await db.execute("UPDATE ir_translation SET module = $2 WHERE module = $1", old, new)
    await db.execute(
        "UPDATE ir_module_module_dependency SET name = $2 WHERE name = $1", old, new)
    exists = await db.fetchval("SELECT count(*) FROM ir_module_module WHERE name = $1", new)
    if merge or exists:
        await db.execute("DELETE FROM ir_module_module_dependency WHERE module_id IN "
                         "(SELECT id FROM ir_module_module WHERE name = $1)", old)
        if exists:
            # rows pointing at the old module by id (constraints, relations...) move to
            # the module it merged into before the old one goes
            refs = await db.fetch(
                "SELECT c.conrelid::regclass::text AS tbl, a.attname AS col "
                "FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid "
                " AND a.attnum = c.conkey[1] "
                "WHERE c.contype = 'f' AND c.confrelid = 'ir_module_module'::regclass")
            for r in refs:
                if r["tbl"] == "ir_module_module_dependency":
                    continue  # the old module's own dependencies were dropped above
                await db.execute(
                    f'UPDATE {r["tbl"]} SET "{r["col"]}" = '
                    "(SELECT id FROM ir_module_module WHERE name = $2) "
                    f'WHERE "{r["col"]}" = (SELECT id FROM ir_module_module WHERE name = $1)',
                    old, new)
            await db.execute("DELETE FROM ir_module_module WHERE name = $1", old)
        else:  # merged into a module this database did not have: it is installed now
            await db.execute("UPDATE ir_module_module SET name = $2 WHERE name = $1", old, new)
    else:
        await db.execute("UPDATE ir_module_module SET name = $2 WHERE name = $1", old, new)


async def rename_model(db, old: str, new: str) -> None:
    """Every place a model is named by its dotted name: ir_model, xmlids, attachments,
    messages, followers, field relations, actions... and translations ('model,field')."""
    cols = await db.fetch(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND column_name = ANY($1::text[]) "
        "AND data_type IN ('character varying', 'text')", list(MODEL_NAME_COLUMNS))
    for c in cols:
        await db.execute(
            f'UPDATE "{c["table_name"]}" SET "{c["column_name"]}" = $2 '
            f'WHERE "{c["column_name"]}" = $1', old, new)
    if await _table_exists(db, "ir_translation"):
        await db.execute(
            "UPDATE ir_translation SET name = $2 || substr(name, length($1) + 1) "
            "WHERE name LIKE $1 || ',%'", old, new)
    # model_<name> xmlids of the model record ("base.model_base_action_rule")
    old_x, new_x = "model_" + old.replace(".", "_"), "model_" + new.replace(".", "_")
    await db.execute("UPDATE ir_model_data SET name = $2 WHERE name = $1 AND model = 'ir.model'",
                     old_x, new_x)
    await db.execute(
        "UPDATE ir_model_data SET name = 'field_' || $2 || substr(name, length($1) + 7) "
        "WHERE model = 'ir.model.fields' AND name LIKE 'field_' || $1 || '\\_\\_%'",
        old.replace(".", "_"), new.replace(".", "_"))


async def rename_table(db, old: str, new: str) -> None:
    if not await _table_exists(db, old) or await _table_exists(db, new):
        return
    await db.execute(f'ALTER TABLE "{old}" RENAME TO "{new}"')
    if await db.fetchval("SELECT to_regclass($1) IS NOT NULL", f'public."{old}_id_seq"'):
        await db.execute(f'ALTER SEQUENCE "{old}_id_seq" RENAME TO "{new}_id_seq"')


async def rename_column(db, table: str, old: str, new: str) -> None:
    if await _column_exists(db, table, old) and not await _column_exists(db, table, new):
        await db.execute(f'ALTER TABLE "{table}" RENAME COLUMN "{old}" TO "{new}"')


async def rename_field(db, model: str, old: str, new: str) -> None:
    await rename_column(db, model.replace(".", "_"), old, new)
    await db.execute("UPDATE ir_model_fields SET name = $3 WHERE model = $1 AND name = $2",
                     model, old, new)
    if await _table_exists(db, "ir_translation"):
        await db.execute("UPDATE ir_translation SET name = $2 WHERE name = $1",
                         f"{model},{old}", f"{model},{new}")


async def rename_xmlid(db, old: str, new: str) -> None:
    om, on = old.split(".", 1)
    nm, nn = new.split(".", 1)
    if await db.fetchval("SELECT count(*) FROM ir_model_data WHERE module = $1 AND name = $2",
                         nm, nn):
        return  # already there (run again, or the target name exists): keep it
    await db.execute("UPDATE ir_model_data SET module = $3, name = $4 "
                     "WHERE module = $1 AND name = $2", om, on, nm, nn)


async def columns(db, table: str) -> set:
    return {r["column_name"] for r in await db.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name = $1", table)}


async def add_columns(db, table: str, cols) -> None:
    """[(name, sql type)] - added when missing (a procedure's new v<N+1> columns)."""
    have = await columns(db, table)
    for name, typ in cols:
        if name not in have:
            await db.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {typ}')


async def merge_records(db, old_model: str, new_model: str, id_map_sql: str) -> None:
    """Records of `old_model` became records of `new_model` (an invoice is now its move).

    `id_map_sql` selects (old_id, new_id). Every "model + number" reference follows:
    attachments, messages, followers, activities, xmlids... (any table with a model-name
    column and an integer res_id)."""
    await db.execute("DROP TABLE IF EXISTS x_migrator_id_map")
    await db.execute(f"CREATE TEMP TABLE x_migrator_id_map AS {id_map_sql}")
    refs = await db.fetch(
        "SELECT m.table_name, m.column_name FROM information_schema.columns m "
        "JOIN information_schema.columns r ON r.table_name = m.table_name "
        " AND r.table_schema = m.table_schema AND r.column_name = 'res_id' "
        " AND r.data_type IN ('integer', 'bigint') "
        "WHERE m.table_schema = 'public' AND m.column_name = ANY($1::text[]) "
        "AND m.data_type IN ('character varying', 'text')", list(MODEL_NAME_COLUMNS))
    for r in refs:
        t, c = r["table_name"], r["column_name"]
        await db.execute(
            f'UPDATE "{t}" x SET "{c}" = $2, res_id = m.new_id FROM x_migrator_id_map m '
            f'WHERE x."{c}" = $1 AND x.res_id = m.old_id', old_model, new_model)
    await db.execute("DROP TABLE x_migrator_id_map")


async def map_values(db, table: str, column: str, values: Dict[str, str]) -> None:
    if not await _column_exists(db, table, column):
        return
    for old, new in values.items():
        await db.execute(f'UPDATE "{table}" SET "{column}" = $2 WHERE "{column}" = $1',
                         old, new)


async def apply_facts(db, k: Knowledge) -> None:
    for old, new in k.rename_models:
        await rename_model(db, old, new)
    for old, new in k.rename_tables:
        await rename_table(db, old, new)
    for model, old, new in k.rename_fields:
        await rename_field(db, model, old, new)
    for table, pairs in k.rename_columns.items():
        for old, new in pairs:
            await rename_column(db, table, old, new)
    for old, new in k.rename_xmlids:
        await rename_xmlid(db, old, new)
    for table, column, values in k.map_values:
        await map_values(db, table, column, values)


# --- checks -----------------------------------------------------------------------------

# Measured around every step whatever the modules: a step must not lose or create data.
ALWAYS: List[Check] = [
    Check("partners", "SELECT count(*) FROM res_partner"),
    Check("attachments", "SELECT count(*) FROM ir_attachment"),
    Check("messages", "SELECT count(*) FROM mail_message"),
    # The books: items of POSTED entries. A draft or cancelled invoice gets amounts when
    # it becomes an entry (12 -> 13) without touching the books.
    Check("journal items: debit, credit",
          "SELECT round(coalesce(sum(l.debit), 0), 2)::text || ' / ' || "
          "round(coalesce(sum(l.credit), 0), 2)::text FROM account_move_line l "
          "JOIN account_move m ON m.id = l.move_id WHERE m.state = 'posted'"),
]


async def _measure(db, sql: str):
    """A check's value; None when what it reads does not exist (yet / any more).

    `db` is a TransactionalDb: each statement runs in its own savepoint, so a failing
    read does not abort the step's transaction."""
    try:
        return await db.fetchval(sql)
    except Exception:  # noqa: BLE001 - table not in this database: nothing to compare
        return None


# --- running ----------------------------------------------------------------------------

async def run_step(db, step: Pair, knowledge: List[Knowledge],
                   not_copied: Optional[set] = None) -> StepReport:
    """Apply one step through `db` (a transaction - the caller commits or rolls back)."""
    rep = StepReport(step=f"{step[0]} -> {step[1]}")
    for k in knowledge:  # base first: module renames decide what is installed
        if k.module == "base":
            for old, new in k.rename_modules:
                await rename_module(db, old, new)
            for old, new in k.merge_modules:
                await rename_module(db, old, new, merge=True)
    installed = await installed_modules(db)
    todo = [k for k in knowledge if k.module == "base" or k.module in installed]
    rep.skipped = [k.module for k in knowledge if k not in todo]
    rep.unknown = len(installed - {k.module for k in knowledge})
    rep.not_ported = gaps(knowledge, installed)
    if rep.not_ported:
        try:  # read-only, before the step changes anything: the data has this version's shape
            from src.services.knowledge_relevance import relevance
            rep.relevance = await relevance(db, knowledge, installed, step[1],
                                            not_copied=not_copied)
        except Exception as e:  # noqa: BLE001 - a report, never a reason to stop
            rep.relevance = {"error": str(e)[:300]}

    checks = ALWAYS + [c for k in todo for c in k.checks]
    before = [await _measure(db, c.before_sql) for c in checks]
    # Every rename of the step first, then the procedures - as OpenUpgrade's pre-migration
    # renames come before its procedures. Per file, a hand-written <module>.py (sorted
    # before <module>__openupgrade.py) ran before its own module's renames.
    for k in todo:
        await apply_facts(db, k)
    for k in todo:
        if k.procedure is not None:
            await k.procedure(db)
        rep.applied.append(k.module)
        if k.status != "verified":
            rep.drafts.append(k.module)
    for c, b in zip(checks, before):
        a = await _measure(db, c.after_sql or c.before_sql)
        if b is None and a is None:
            continue
        if str(a) != str(b):
            raise StepFailed(f"check '{c.label}' changed: {b} before, {a} after")
        rep.checks.append(f"{c.label}: {a}")
    await _set_marker(db, step[1])
    return rep


async def upgrade(db, target_version: str, say: Optional[Callable[[str], None]] = None,
                  knowledge: Callable[[Pair], List[Knowledge]] = knowledge_for,
                  not_copied: Optional[set] = None) -> List[StepReport]:
    """Apply every step from the data's version to `target_version`, each in its own
    transaction. `db` is a DatabaseService on the STAGING database. Stops at a failing
    step (undone); the steps before it stay applied and are not repeated next time."""
    current = await data_version(db)
    if current is None:
        raise StepFailed("cannot tell the data's version (no base module in ir_module_module)")
    reports = []
    for step in steps_between(current, target_version):
        if say:
            say(f"Version step {step[0]} -> {step[1]}...")
        try:
            async with db.atomic() as tx:
                rep = await run_step(tx, step, knowledge(step), not_copied)
        except Exception as e:  # noqa: BLE001 - the step is rolled back; say why and stop
            rep = StepReport(step=f"{step[0]} -> {step[1]}", error=str(e)[:500])
            reports.append(rep)
            break
        reports.append(rep)
        if say:
            say(rep.summary())
    return reports


# --- the project step: "Upgrade source" -------------------------------------------------

async def not_copied_tables(project) -> set:
    """Tables Map tables typed system / wizard / lookup for this project (both names)."""
    from sqlalchemy import select

    from src.db.session import AsyncSessionLocal
    from src.models.mapping import TableMapping
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(
            select(TableMapping.source_table, TableMapping.target_table)
            .where(TableMapping.project_id == project.id,
                   TableMapping.table_type.in_(("system", "wizard", "lookup"))))).all()
    return {t for r in rows for t in r if t}


async def upgrade_source(project, say=None) -> Dict[str, Any]:
    """Copy the client's source to the staging db (again, from the original, every time),
    apply the version steps up to the target version, and - when every step went through -
    point the project's source at the staging copy (source_db / source_version), keeping
    the original in original_source_db / original_source_version.

    The caller commits the project. Returns {"steps": [...], "switched": bool, ...}."""
    import asyncpg

    from src.services.database import DatabaseService
    from src.services.pg_admin import copy_database, terminate_sessions

    original = project.original_source_db or project.source_db
    original_version = project.original_source_version or project.source_version
    staging = staging_name(project)
    if major(original_version) >= major(project.target_version):
        return {"steps": [], "switched": False,
                "summary": f"Nothing to upgrade: the source is {original_version}, "
                           f"the target {project.target_version}"}

    su = dict(host=project.source_host, port=project.source_port,
              user=project.pg_superuser or project.source_user,
              password=project.pg_superpass or project.source_password)
    conn = await asyncpg.connect(database="postgres", timeout=30, **su)
    try:
        if say:
            say(f"Copying the source {original} to {staging}...")
        if await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", staging):
            await terminate_sessions(conn, staging)
            await conn.execute(f'DROP DATABASE "{staging}"')
        await copy_database(conn, original, staging)
    finally:
        await conn.close()

    db = DatabaseService(
        f"postgresql://{project.source_user}:{project.source_password}"
        f"@{project.source_host}:{project.source_port}/{staging}")
    await db.connect()
    try:
        reports = await upgrade(db, project.target_version, say=say,
                                not_copied=await not_copied_tables(project))
        reached = await data_version(db)
    finally:
        await db.disconnect()

    ok = bool(reports) and not any(r.error for r in reports) and \
        major(reached or "0") == major(project.target_version)
    if ok:
        project.original_source_db = original
        project.original_source_version = original_version
        project.source_db = staging
        project.source_version = project.target_version
    elif project.original_source_db:
        # an earlier run had switched to the staging copy, which is now only part-way up:
        # read the client's own source again until a run goes through
        project.source_db, project.source_version = original, original_version
        project.original_source_db = project.original_source_version = None
    gaps = [r.step for r in reports if not r.applied and not r.error]
    failed = next((r for r in reports if r.error), None)
    if failed:
        summary = (f"Upgrade source STOPPED at {failed.step}: {failed.error} - the project "
                   f"still reads {project.source_db}")
    else:
        summary = (f"Upgrade source: {original} ({original_version}) -> {staging} "
                   f"({reached}), {len(reports)} step(s)")
        if gaps:
            summary += f"; no knowledge yet for {', '.join(gaps)}"
    return {"steps": [r.to_dict() for r in reports], "switched": ok, "staging": staging,
            "original": original, "reached": reached, "gaps": gaps, "summary": summary}
