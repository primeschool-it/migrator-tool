"""Which of the OpenUpgrade procedures not ported yet matter for THIS client's data?

A generated knowledge file lists the functions of OpenUpgrade's scripts that we have not
ported ("not ported - f1, f2" in its notes). Most touch data a given client does not have
(stock moves, website pages, payment providers) or Odoo's own furniture (views, menus,
actions - the clean template has the new version's). This reads each function's source in
the local OpenUpgrade clone, collects the tables it drives (SQL after FROM / UPDATE - not
JOINs, which are lookups - and model names like 'account.payment'), follows the calls it makes to other
functions of the same file, and counts the client's rows in those tables - in the staging
copy, while its data has the shape of that step's version.

  needed   function -> {table: rows}: some table it touches holds client data - port it
  skipped  every table it touches is empty, missing, Odoo furniture (system_tables), or
           one the project's final copy never takes (system / wizard / lookup in Map tables;
           NOT "excluded" - account_invoice is excluded yet feeds the invoice merge)
  unknown  no table could be read from its source - look at it by hand

Only reads. The OpenUpgrade clone is read from MIGRATOR_OPENUPGRADE_DIR
(default /mnt/disk2/work/openupgrade); without it, everything is "unknown".
"""

import ast
import os
import pathlib
import re
from typing import Dict, List, Optional, Set

from src.knowledge import Knowledge, major
from src.services.system_tables import classify

OPENUPGRADE_DIR = pathlib.Path(os.environ.get("MIGRATOR_OPENUPGRADE_DIR",
                                              "/mnt/disk2/work/openupgrade"))
# The DRIVING tables only: rows read (FROM) or changed (UPDATE, DELETE FROM). A JOIN is a
# lookup (products, accounts...) and INSERT INTO's rows come from its own SELECT's FROM:
# counting those made every procedure that glances at product_product "matter".
SQL_TABLE = re.compile(r"\b(?:FROM|UPDATE)\s+(?:ONLY\s+)?\"?([a-z_][a-z0-9_]*)\"?",
                       re.IGNORECASE)
MODEL_NAME = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$")
NOT_PORTED = re.compile(r"^([^:]+): not ported - (.*)$")
SQL_WORDS = {"select", "set", "where", "values", "public", "only", "lateral", "unnest",
             "the", "a", "an", "if", "exists", "not", "column", "constraint", "index"}


def script_path(step_to: str, module: str, rel: str,
                root: pathlib.Path = OPENUPGRADE_DIR) -> Optional[pathlib.Path]:
    """`rel` is '15.0.1.2/pre-migration.py' as the generated notes say it."""
    branch = root / f"{major(step_to)}.0"
    for base in (branch / "openupgrade_scripts" / "scripts" / module,
                 branch / "addons" / module / "migrations",
                 branch / "odoo" / "addons" / module / "migrations"):
        p = base / rel
        if p.exists():
            return p
    return None


def function_tables(path: pathlib.Path, func: str) -> Set[str]:
    """Tables named by `func` and the same-file functions it calls."""
    tree = ast.parse(path.read_text())
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    seen, todo, tables = set(), [func], set()
    while todo:
        name = todo.pop()
        if name in seen or name not in funcs:
            continue
        seen.add(name)
        for n in ast.walk(funcs[name]):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                for t in SQL_TABLE.findall(n.value):
                    if t.lower() not in SQL_WORDS:
                        tables.add(t.lower())
                if MODEL_NAME.match(n.value):
                    tables.add(n.value.replace(".", "_"))
            elif isinstance(n, ast.Call):
                f = n.func
                callee = f.id if isinstance(f, ast.Name) else None
                if callee in funcs:
                    todo.append(callee)
    return tables


async def _rows(db, table: str) -> Optional[int]:
    if not await db.fetchval("SELECT to_regclass($1) IS NOT NULL", f'public."{table}"'):
        return None
    return await db.fetchval(f'SELECT count(*) FROM (SELECT 1 FROM "{table}" LIMIT 100000) x')


async def relevance(db, knowledge: List[Knowledge], installed: set, step_to: str,
                    root: pathlib.Path = OPENUPGRADE_DIR,
                    not_copied: Optional[Set[str]] = None) -> Dict:
    """`not_copied`: tables the project's final copy never takes (Map tables typed them
    system / wizard / lookup) - reshaping them in a step changes nothing for this client."""
    not_copied = not_copied or set()
    ported = {f for k in knowledge for f in k.ports}
    needed: Dict[str, Dict[str, Dict[str, int]]] = {}
    skipped: List[str] = []
    unknown: List[str] = []
    counts: Dict[str, Optional[int]] = {}
    for k in knowledge:
        if k.module != "base" and k.module not in installed:
            continue
        for note in k.notes:
            m = NOT_PORTED.match(note)
            if not m:
                continue
            rel, funcs = m.group(1), [f.strip() for f in m.group(2).split(",") if f.strip()]
            path = script_path(step_to, k.module, rel, root)
            for func in funcs:
                if func in ported:
                    continue
                key = f"{k.module}.{func}"
                tables = function_tables(path, func) if path else set()
                data = {t for t in tables if not classify(t).skip and t not in not_copied}
                if not tables:
                    unknown.append(key)
                    continue
                with_rows = {}
                for t in sorted(data):
                    if t not in counts:
                        counts[t] = await _rows(db, t)
                    if counts[t]:
                        with_rows[t] = counts[t]
                if with_rows:
                    needed.setdefault(k.module, {})[func] = with_rows
                else:
                    skipped.append(key)
    return {"needed": needed, "skipped": skipped, "unknown": unknown}
