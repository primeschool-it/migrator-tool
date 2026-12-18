"""Version knowledge, one Odoo version step at a time (see docs/ENGINE.md, "Version steps").

    src/knowledge/v10_to_v11/base_automation.py   what changed for base_automation in 10 -> 11
    src/knowledge/v12_to_v13/account.py           ... for account in 12 -> 13

A migration 10 -> 16 applies 10->11, 11->12, ... 15->16 IN ORDER to a staging copy of the
source: each step gets the data in the shape the step before left it, so each file only
knows the difference between two neighbouring versions, and every client passing through
a step reuses it.

One file per module per step, defining `KNOWLEDGE = Knowledge(...)`:

  facts       renames (modules, models, tables, columns/fields, xmlids) and value changes -
              applied generically, in that order, by services/version_steps.py
  procedure   async fn(db) for real restructuring (merges, splits), written in SQL, run
              after the facts
  checks      what must not change across the step (invoice totals, balances...): measured
              before and after; a difference undoes the whole step
  status      "draft" (read from a reference, not proven on data) | "verified" (a test or a
              real run proved it). OpenUpgrade (AGPL-3) is used as the SPECIFICATION only -
              facts are taken from it, SQL is our own.

A step applies to a database when the file's `module` is installed there (`base` always).
"""

import importlib
import pkgutil
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

Pair = Tuple[str, str]


@dataclass
class Check:
    """A value that must be the same before and after the step.

    `after_sql` when the step renames what `before_sql` reads (e.g. a table)."""

    label: str
    before_sql: str
    after_sql: Optional[str] = None


def none_left(label: str, table: str, condition: str) -> Check:
    """A check that after the step no row of `table` matches `condition` (a required
    column the step fills). Before: 0 when the table exists, nothing when it does not -
    so a database without the table passes instead of comparing 0 with an error."""
    return Check(label, f"SELECT 0 WHERE to_regclass('public.{table}') IS NOT NULL",
                 f"SELECT count(*) FROM {table} WHERE {condition}")


@dataclass
class Knowledge:
    module: str
    status: str = "draft"                      # draft | verified
    source: str = ""                           # where the facts come from
    rename_modules: List[Pair] = field(default_factory=list)      # base only
    merge_modules: List[Pair] = field(default_factory=list)       # base only: (merged, into)
    rename_models: List[Pair] = field(default_factory=list)
    rename_tables: List[Pair] = field(default_factory=list)
    # (model, old field, new field) - renames the column of the model's table too
    rename_fields: List[Tuple[str, str, str]] = field(default_factory=list)
    # table -> [(old column, new column)] - columns that are not a field of a model
    rename_columns: Dict[str, List[Pair]] = field(default_factory=dict)
    rename_xmlids: List[Pair] = field(default_factory=list)       # "module.name" pairs
    # (table, column, {old value: new value})
    map_values: List[Tuple[str, str, Dict[str, str]]] = field(default_factory=list)
    procedure: Optional[Callable[..., Awaitable[None]]] = None
    checks: List[Check] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)                # known gaps, decisions
    # names of OpenUpgrade functions this (hand-written) knowledge covers - subtracted
    # from the generated files' "not ported" lists (services/version_steps.py: gaps)
    ports: List[str] = field(default_factory=list)


def major(version: str) -> int:
    return int(str(version).split(".")[0])


def steps_between(source_version: str, target_version: str) -> List[Pair]:
    """[("10.0", "11.0"), ("11.0", "12.0"), ...] - every step, even ones with no knowledge."""
    a, b = major(source_version), major(target_version)
    return [(f"{v}.0", f"{v + 1}.0") for v in range(a, b)]


def step_package(step: Pair) -> str:
    return f"v{major(step[0])}_to_v{major(step[1])}"


def knowledge_for(step: Pair) -> List[Knowledge]:
    """Every module's knowledge for one step ([] when nothing is known yet)."""
    name = f"{__name__}.{step_package(step)}"
    try:
        pkg = importlib.import_module(name)
    except ModuleNotFoundError:
        return []
    out = []
    for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda m: m.name):
        mod = importlib.import_module(f"{name}.{info.name}")
        k = getattr(mod, "KNOWLEDGE", None)
        if isinstance(k, Knowledge):
            out.append(k)
    # base first: its module renames decide which other files apply
    return sorted(out, key=lambda k: (k.module != "base", k.module))
