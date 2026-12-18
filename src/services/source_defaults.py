"""Field defaults read from Odoo's Python source.

The third and last source of defaults, and the only one that works when the schema
does not declare them and a live Odoo cannot be reached. `mail.activity.type` is the
case that motivates it: `chaining_type` is NOT NULL with no DDL default, so a v12 row
lands with nothing in it, and the answer sits in plain sight in the target version's
code::

    chaining_type = fields.Selection([...], required=True, default="suggest")

Parsed with `ast`, not regex: a field definition spans lines, nests brackets, and
contains strings that look like other field definitions. The parser reads the class
body, which is the only way to know which model a field belongs to.

**Literal defaults, and the few callables every Odoo writes the same way** (`known_callable`):
the current company -> `ref:base.main_company`, the current user -> `ref:base.user_admin`,
today / now -> `=today` / `=now` (resolved at load time, like `ref:`), and `x or 'UTC'` ->
its literal fallback. Any other callable (`_get_default_x`, a lambda doing real work) needs
a live ORM - the XML-RPC source; returning its text would be worse than nothing.

Point it at the checkout matching the **target** version. A v12 checkout answers v12's
questions, which is exactly wrong when filling a v16 column.
"""

import ast
import os
import re
from typing import Dict, Iterable, List, Optional

#: Files bigger than this are not Odoo model definitions worth parsing.
_MAX_FILE_BYTES = 2_000_000


def model_from_table(table: str) -> str:
    """`mail_activity_type` -> `mail.activity.type`.

    Odoo's own convention: the table name is the model with dots replaced by
    underscores. It is not reversible in general (a model with an underscore in a
    part would collide) but it is what Odoo itself does when it builds the table.
    """
    return table.replace("_", ".")


def _literal(node: ast.AST) -> Optional[object]:
    """The value of `node` if it is a literal, else None."""
    try:
        value = ast.literal_eval(node)
    except (ValueError, SyntaxError, TypeError):
        return None
    return value if isinstance(value, (str, int, float, bool)) else None


COMPANY = "ref:base.main_company"
ADMIN = "ref:base.user_admin"
TODAY, NOW = "=today", "=now"
_KNOWN = [  # (pattern on the unparsed default, value) - first match wins
    (re.compile(r"(self\.env\.company|self\.env\.user\.company_id|_company_default_get|"
                r"env\['res\.company'\]\._company_default_get)(\.id)?(\(.*\))?$"), COMPANY),
    (re.compile(r"self\.env\.(user|uid)(\.id)?$|self\._uid$|self\.env\.user\.id$"), ADMIN),
    (re.compile(r"fields\.Date\.(context_today|today)(\(.*\))?$"), TODAY),
    (re.compile(r"fields\.Datetime\.now(\(\))?$"), NOW),
]


def known_callable(node: ast.AST) -> Optional[object]:
    """The value Odoo's own common callables give, without running Odoo."""
    body = node.body if isinstance(node, ast.Lambda) else node
    # `self._context.get('tz') or self.env.user.tz or 'UTC'`: the literal fallback
    if isinstance(body, ast.BoolOp) and isinstance(body.op, ast.Or):
        last = _literal(body.values[-1])
        if last is not None:
            return last
    try:
        text = ast.unparse(body).replace('"', "'").replace(" ", "")
    except Exception:  # noqa: BLE001
        return None
    for pattern, value in _KNOWN:
        if pattern.search(text):
            return value
    return None


def _class_models(node: ast.ClassDef) -> List[str]:
    """Which Odoo models a class defines or extends."""
    models = []
    for statement in node.body:
        if not isinstance(statement, ast.Assign):
            continue
        for target in statement.targets:
            if not isinstance(target, ast.Name) or target.id not in ("_name", "_inherit"):
                continue
            try:
                value = ast.literal_eval(statement.value)
            except (ValueError, SyntaxError):
                continue
            if isinstance(value, str):
                models.append(value)
            elif isinstance(value, (list, tuple)):
                models.extend(v for v in value if isinstance(v, str))
    return models


def _field_defaults(node: ast.ClassDef) -> Dict[str, object]:
    """Literal `default=` values of `fields.X(...)` assignments in a class body."""
    defaults = {}
    for statement in node.body:
        if not isinstance(statement, ast.Assign) or not isinstance(statement.value, ast.Call):
            continue
        call = statement.value
        # fields.Selection(...) / fields.Char(...)
        if not (isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "fields"):
            continue
        for keyword in call.keywords:
            if keyword.arg != "default":
                continue
            value = _literal(keyword.value)
            if value is None:
                value = known_callable(keyword.value)
            if value is None:
                continue  # any other callable - needs a live ORM
            if value is False and call.func.attr != "Boolean":
                # Odoo's "no value" for a selection / char / many2one: NULL, not the
                # text 'False' (a selection line with display_type 'False' broke
                # sale_order_line's check constraint).
                continue
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    defaults[target.id] = value
    return defaults


def _python_files(paths: Iterable[str]) -> Iterable[str]:
    for root_path in paths:
        if not root_path or not os.path.isdir(root_path):
            continue
        for dirpath, dirnames, filenames in os.walk(root_path):
            # Nothing under these ever defines a model.
            dirnames[:] = [
                d for d in dirnames
                if d not in ("__pycache__", ".git", "static", "i18n", "tests", "node_modules")
            ]
            for name in filenames:
                if name.endswith(".py"):
                    yield os.path.join(dirpath, name)


def find_model_defaults(paths: Iterable[str], model: str) -> Dict[str, object]:
    """Literal defaults declared for `model` anywhere under `paths`.

    A model is usually defined once and extended by other modules; later
    definitions override earlier ones, which is what `_inherit` means. Files that do
    not mention the model at all are skipped without parsing - the substring check is
    far cheaper than an AST over an addons tree.
    """
    needle_single = f"'{model}'"
    needle_double = f'"{model}"'
    defaults: Dict[str, object] = {}

    for path in _python_files(paths):
        try:
            if os.path.getsize(path) > _MAX_FILE_BYTES:
                continue
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue

        if needle_single not in text and needle_double not in text:
            continue

        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue  # a file for another Python version; not ours to fix

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and model in _class_models(node):
                defaults.update(_field_defaults(node))

    return defaults


def find_defaults_for_models(
    paths: Iterable[str], models: Iterable[str]
) -> Dict[str, Dict[str, object]]:
    """Defaults for many models in **one** walk of the tree.

    `find_model_defaults` re-walks the addons path per model, which is fine for one
    table and hopeless for a project-wide sweep of a couple of hundred. This reads
    each file once and attributes what it finds to whichever models the class names.
    """
    wanted = set(models)
    found: Dict[str, Dict[str, object]] = {m: {} for m in wanted}

    for path in _python_files(paths):
        try:
            if os.path.getsize(path) > _MAX_FILE_BYTES:
                continue
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue

        # One cheap scan decides whether the file is worth parsing at all.
        if not any(f"'{m}'" in text or f'"{m}"' in text for m in wanted):
            continue

        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            declared = _field_defaults(node)
            if not declared:
                continue
            for model in _class_models(node):
                if model in wanted:
                    found[model].update(declared)

    return {model: values for model, values in found.items() if values}


def split_paths(raw: Optional[str]) -> List[str]:
    """Split a comma- or colon-separated addons path setting."""
    if not raw:
        return []
    parts: List[str] = []
    for chunk in raw.split(","):
        parts.extend(p.strip() for p in chunk.split(":") if p.strip())
    return [p for p in parts if p]


#: Shallow clones of github.com/odoo/odoo, one folder per branch (16.0, 17.0...).
ODOO_SOURCE_DIR = os.environ.get("MIGRATOR_ODOO_SOURCE_DIR", "/mnt/disk2/work/odoo")


def source_paths(project) -> List[str]:
    """The addons paths to read the TARGET version's defaults from: the project's setting
    where those folders exist here, else the local clone for the target version
    (ODOO_SOURCE_DIR/<version>/addons and odoo/addons). A path that only exists inside a
    container is no use to this process and is skipped."""
    own = [p for p in split_paths(getattr(project, "odoo_source_path", None)) if os.path.isdir(p)]
    if own:
        return own
    root = os.path.join(ODOO_SOURCE_DIR, str(project.target_version))
    return [p for p in (os.path.join(root, "addons"), os.path.join(root, "odoo", "addons"))
            if os.path.isdir(p)]
