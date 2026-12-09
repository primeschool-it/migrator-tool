"""Foreign-key dependency graph for the target database.

Migration order matters: a child row's FK columns are remapped from its parent's
{x_legacy_id -> id} map, so the parent must already be migrated. Nothing in the
tool enforced that before - it was left to the operator to pick the right order
by hand.

This module reads the FK graph out of the catalog (no hardcoded Odoo knowledge)
and produces a migration order. It is deliberately schema-agnostic: it works on
any PostgreSQL database, which is the point - the tool is not specific to one
pair of Odoo versions.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple


@dataclass(frozen=True)
class ForeignKey:
    """A single FK column: child_table.fk_column -> parent_table.parent_column."""

    child_table: str
    fk_column: str
    parent_table: str
    parent_column: str = "id"
    constraint_name: str = ""
    #: NOT NULL column: a row cannot exist without its parent. Only these order the
    #: migration; optional FKs (create_uid, a partner's salesperson...) are filled by
    #: the id-repair pass after everything is loaded.
    is_required: bool = True

    @property
    def is_self_reference(self) -> bool:
        """True for FKs like res_partner.parent_id -> res_partner.id."""
        return self.child_table == self.parent_table


# Only single-column FKs pointing at a primary key are usable for x_legacy_id
# remapping - a composite FK has no single legacy id to translate.
_FK_QUERY = """
    SELECT
        con.conname                          AS constraint_name,
        child.relname                        AS child_table,
        child_col.attname                    AS fk_column,
        parent.relname                       AS parent_table,
        parent_col.attname                   AS parent_column,
        child_col.attnotnull                 AS is_required
    FROM pg_constraint con
    JOIN pg_class child            ON child.oid = con.conrelid
    JOIN pg_class parent           ON parent.oid = con.confrelid
    JOIN pg_namespace child_ns     ON child_ns.oid = child.relnamespace
    JOIN pg_attribute child_col
        ON child_col.attrelid = con.conrelid
       AND child_col.attnum = con.conkey[1]
    JOIN pg_attribute parent_col
        ON parent_col.attrelid = con.confrelid
       AND parent_col.attnum = con.confkey[1]
    WHERE con.contype = 'f'
      AND child_ns.nspname = 'public'
      AND array_length(con.conkey, 1) = 1
"""


async def fetch_foreign_keys(db) -> List[ForeignKey]:
    """Read every single-column FK in the public schema from the catalog."""
    rows = await db.fetch(_FK_QUERY)
    return [
        ForeignKey(
            child_table=r["child_table"],
            fk_column=r["fk_column"],
            parent_table=r["parent_table"],
            parent_column=r["parent_column"],
            constraint_name=r["constraint_name"],
            is_required=bool(r["is_required"]),
        )
        for r in rows
    ]


def fks_referencing(fks: List[ForeignKey], parent_table: str) -> List[ForeignKey]:
    """Every FK column that points at `parent_table` - i.e. what to remap
    once `parent_table` has been migrated."""
    return [fk for fk in fks if fk.parent_table == parent_table]


def build_dependency_graph(
    fks: List[ForeignKey], tables: Optional[Set[str]] = None
) -> Dict[str, Set[str]]:
    """Map each table to the set of tables it depends on (its parents).

    Self-references are excluded: a table cannot be ordered before itself, and
    a self-FK is resolved by remapping the column after the table is loaded
    rather than by ordering.
    """
    graph: Dict[str, Set[str]] = {}
    for fk in fks:
        # Only required FKs order the load. Counting optional ones (create_uid on
        # every table, res_partner.user_id...) welded 47 Odoo tables into one cycle and
        # put account_move before res_partner and res_groups_users_rel before res_users;
        # with required FKs only, Odoo 20 has no cycle at all. Optional FKs are
        # translated by the id-repair pass once every table is loaded.
        if not fk.is_required:
            if tables is None or fk.child_table in tables:
                graph.setdefault(fk.child_table, set())
            continue
        if tables is not None and (
            fk.child_table not in tables or fk.parent_table not in tables
        ):
            continue
        if fk.is_self_reference:
            graph.setdefault(fk.child_table, set())
            continue
        graph.setdefault(fk.child_table, set()).add(fk.parent_table)
        graph.setdefault(fk.parent_table, set())

    if tables:
        for table in tables:
            graph.setdefault(table, set())
    return graph


def migration_order(
    fks: List[ForeignKey], tables: Optional[Set[str]] = None
) -> Tuple[List[str], List[List[str]]]:
    """Order tables parents-first.

    Returns (ordered_tables, cycles). Odoo's schema genuinely contains circular
    FKs (res_company <-> res_partner is the classic one), so cycles are normal
    and are NOT an error. A cycle is emitted in a stable, deterministic position
    and its members are returned so the caller can tell the operator that those
    tables need a second FK-remap pass after all of them are loaded.

    Ties are broken alphabetically so the same schema always yields the same
    order - a migration that shuffles its table order between runs is
    impossible to debug.
    """
    graph = build_dependency_graph(fks, tables)

    # Optional FKs are preferences: a parent loaded first is translated while the row
    # loads, so criteria on that column can match (account_tax_repartition_line on
    # tax_id - optional in v20 - loaded before account_tax, matched nothing and would
    # have given every tax a second set of lines). Only required FKs are hard; an
    # optional one is broken only inside a cycle of optional FKs (create_uid etc.).
    soft: Dict[str, Set[str]] = {t: set() for t in graph}
    for fk in fks:
        if (not fk.is_required and not fk.is_self_reference
                and fk.child_table in graph and fk.parent_table in graph):
            soft[fk.child_table].add(fk.parent_table)

    ordered: List[str] = []
    done: Set[str] = set()

    # Kahn's algorithm, alphabetical within each layer. When only optional FKs block,
    # release the one table with the fewest unmet optional parents and go on.
    while True:
        hard_ready = sorted(t for t, deps in graph.items() if t not in done and deps <= done)
        if not hard_ready:
            break
        ready = [t for t in hard_ready if soft[t] <= done]
        if not ready:
            ready = [_break_soft_cycle(hard_ready, graph, soft, done)]
        ordered.extend(ready)
        done.update(ready)

    remaining = sorted(t for t in graph if t not in done)
    cycles = _find_cycles(graph, remaining) if remaining else []

    # Everything left is in (or downstream of) a cycle. Emit deterministically.
    ordered.extend(remaining)
    return ordered, cycles


def _break_soft_cycle(candidates, graph, soft, done) -> str:
    """The table to load next when only optional FKs block every candidate.

    Only a table inside the cycle may go early: each of its unmet optional parents
    must, directly or not, be waiting for it. A table merely downstream of the cycle
    (account_move.create_uid -> res_users) waits until the cycle is loaded.
    """
    def reaches(start: str, goal: str) -> bool:
        seen, todo = set(), [start]
        while todo:
            n = todo.pop()
            if n == goal:
                return True
            if n in seen or n in done:
                continue
            seen.add(n)
            todo.extend(graph.get(n, ()))
            todo.extend(soft.get(n, ()))
        return False

    in_cycle = [t for t in candidates if all(reaches(d, t) for d in soft[t] - done)]
    pool = in_cycle or candidates
    return min(pool, key=lambda t: (len(soft[t] - done), t))


def _find_cycles(graph: Dict[str, Set[str]], remaining: List[str]) -> List[List[str]]:
    """Group the un-orderable tables into their strongly-connected components."""
    sub = {t: {d for d in graph[t] if d in set(remaining)} for t in remaining}

    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on_stack: Set[str] = set()
    stack: List[str] = []
    counter = [0]
    components: List[List[str]] = []

    def strongconnect(node: str) -> None:
        index[node] = low[node] = counter[0]
        counter[0] += 1
        stack.append(node)
        on_stack.add(node)

        for dep in sorted(sub.get(node, ())):
            if dep not in index:
                strongconnect(dep)
                low[node] = min(low[node], low[dep])
            elif dep in on_stack:
                low[node] = min(low[node], index[dep])

        if low[node] == index[node]:
            component = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                component.append(w)
                if w == node:
                    break
            if len(component) > 1:
                components.append(sorted(component))

    for node in sorted(sub):
        if node not in index:
            strongconnect(node)

    return sorted(components)
