"""Draft knowledge FACTS for one version step, read from OpenUpgrade's migration scripts.

    python scripts/knowledge_from_openupgrade.py /mnt/disk2/work/openupgrade 15

reads branch 15.0 (step 14 -> 15) and writes, per module that has renames,
src/knowledge/v14_to_v15/<module>__openupgrade.py. Also refreshes base.py from apriori.py.

Facts only, read as DATA (ast.literal_eval of the literal lists given to
openupgrade.rename_models / rename_tables / rename_fields / rename_columns / rename_xmlids):
no OpenUpgrade code is copied (it is AGPL-3). Everything else a script does - its SQL,
value mappings, new fields - is listed in the file's `notes` as "not ported", so the gaps
are visible: a hand-written <module>.py next to it ports what matters, with tests.

Generated files are overwritten on every run; never edit them by hand.
"""

import ast
import pathlib
import subprocess
import sys
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parents[1]
FACT_CALLS = {"rename_models", "rename_tables", "rename_fields", "rename_columns",
              "rename_xmlids"}
NOTED_CALLS = {"map_values", "copy_columns", "add_fields", "merge_models", "m2o_to_x2m",
               "convert_field_to_html", "delete_records_safely_by_xml_id",
               "update_module_names"}


def script_dirs(branch: pathlib.Path, major: int):
    """{module: [migration folder of version <major>.x]} for old (addons/*/migrations)
    and new (openupgrade_scripts/scripts) branch layouts."""
    out = defaultdict(list)
    for base in (branch / "openupgrade_scripts" / "scripts", branch / "addons",
                 branch / "odoo" / "addons"):
        if not base.is_dir():
            continue
        for mod in sorted(p for p in base.iterdir() if p.is_dir()):
            mig = mod / "migrations" if (mod / "migrations").is_dir() else mod
            for d in sorted(mig.glob(f"{major}.0*")):
                if d.is_dir():
                    out[mod.name].append(d)
    return out


def _literal(node, names):
    if isinstance(node, ast.Name) and node.id in names:
        return names[node.id]
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001 - not a literal: reported as not ported
        return None


def _items(node, names):
    """Literal elements of a list/tuple node (non-literal elements skipped)."""
    if isinstance(node, ast.Name) and node.id in names:
        return list(names[node.id]) if isinstance(names[node.id], (list, tuple)) else []
    if isinstance(node, (ast.List, ast.Tuple)):
        out = []
        for e in node.elts:
            v = _literal(e, names)
            if v is not None:
                out.append(v)
        return out
    return []


# A rename to one of these is OpenUpgrade setting data aside for its own procedure to
# rebuild (account_invoice_payment_rel -> old_...), not a change of the data's shape:
# applied alone it would only hide the table. Left out, and said in the notes.
SET_ASIDE = ("old_", "openupgrade_legacy", "ou_legacy")


def _set_aside(name) -> bool:
    return isinstance(name, str) and name.split(".")[-1].startswith(SET_ASIDE)


def read_script(path: pathlib.Path, facts: dict, notes: list) -> None:
    tree = ast.parse(path.read_text())
    names = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
            v = _literal(n.value, {})
            if v is not None:
                names[n.targets[0].id] = v
    funcs = [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name != "migrate"]
    noted = set()
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
            continue
        fn = n.func.attr
        if fn in NOTED_CALLS:
            noted.add(fn)
        if fn not in FACT_CALLS or len(n.args) < 2:
            continue
        arg = n.args[1]
        if fn == "rename_columns":
            d = _literal(arg, names)
            if isinstance(d, dict):
                for table, pairs in d.items():
                    for old, new in pairs:
                        if new and not _set_aside(new):  # None/legacy: retired, not renamed
                            facts["rename_columns"].setdefault(table, []).append((old, new))
            continue
        for it in _items(arg, names):
            if isinstance(it, (list, tuple)) and it and _set_aside(it[-1]):
                notes.append(f"{path.parent.name}/{path.name}: {fn} {tuple(it)} sets data "
                             "aside for an OpenUpgrade procedure - not applied")
                continue
            if fn == "rename_fields" and len(it) == 4 and it[3]:
                facts["rename_fields"].append((it[0], it[2], it[3]))
            elif fn in ("rename_models", "rename_tables", "rename_xmlids") and len(it) == 2 \
                    and it[0] and it[1]:
                facts[fn].append((it[0], it[1]))
    rel = path.parent.name + "/" + path.name
    if funcs:
        notes.append(f"{rel}: not ported - {', '.join(funcs)}")
    if noted:
        notes.append(f"{rel}: uses {', '.join(sorted(noted))} - not ported")


def render(module, major, sources, facts, notes, commit) -> str:
    def pairs(ps):
        return "".join(f"        {tuple(p)!r},\n" for p in dict.fromkeys(map(tuple, ps)))
    cols = "".join(f"        {t!r}: [\n{pairs(ps).replace('        (', '            (')}        ],\n"
                   for t, ps in sorted(facts["rename_columns"].items()))
    note_lines = "".join(f"        {n!r},\n" for n in notes)
    return f'''"""{module}, {major - 1}.0 -> {major}.0 - facts read from OpenUpgrade (generated).

Generated by scripts/knowledge_from_openupgrade.py from OpenUpgrade {major}.0
({commit}): {", ".join(sources)}.
Do not edit - regenerate. Port what `notes` lists in {module}.py (hand-written, tested).
"""

from src.knowledge import Knowledge

KNOWLEDGE = Knowledge(
    module={module!r},
    status="draft",
    source="OpenUpgrade {major}.0 {commit} (facts read as data)",
    rename_models=[
{pairs(facts["rename_models"])}    ],
    rename_tables=[
{pairs(facts["rename_tables"])}    ],
    rename_fields=[
{pairs(facts["rename_fields"])}    ],
    rename_columns={{
{cols}    }},
    rename_xmlids=[
{pairs(facts["rename_xmlids"])}    ],
    notes=[
{note_lines}    ],
)
'''


def main(root: str, major: int) -> None:
    branch = pathlib.Path(root) / f"{major}.0"
    commit = subprocess.run(["git", "-C", str(branch), "rev-parse", "--short", "HEAD"],
                            capture_output=True, text=True).stdout.strip() or "?"
    pkg = ROOT / "src" / "knowledge" / f"v{major - 1}_to_v{major}"
    pkg.mkdir(parents=True, exist_ok=True)
    if not (pkg / "__init__.py").exists():
        (pkg / "__init__.py").write_text(
            f'"""Odoo {major - 1}.0 -> {major}.0, per module (see src/knowledge)."""\n')
    for old in pkg.glob("*__openupgrade.py"):
        old.unlink()
    written = 0
    for module, dirs in sorted(script_dirs(branch, major).items()):
        facts = {k: [] for k in FACT_CALLS}
        facts["rename_columns"] = {}
        notes, sources = [], []
        for d in dirs:
            for name in ("pre-migration.py", "post-migration.py", "end-migration.py"):
                f = d / name
                if f.exists():
                    sources.append(f"{module}/{d.name}/{name}")
                    read_script(f, facts, notes)
        if not sources:
            continue
        (pkg / f"{module}__openupgrade.py").write_text(
            render(module, major, sources, facts, notes, commit))
        written += 1
    print(f"{pkg}: {written} module file(s)")


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
