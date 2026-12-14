"""uom_uom: v16.0 -> v20.0

Odoo 19 removed unit categories. The two versions describe a unit the opposite way:

  v16   category_id   - the unit's category (Unit, Weight...), one `reference` unit each
        uom_type      - reference | bigger | smaller
        factor        - how many of *me* make one reference unit
                        (Dozens 0.0833 = 1/12, g 1000, t 0.001; reference kg 1)

  v20   relative_uom_id  - the unit I am expressed in (empty for a root unit)
        relative_factor  - 1 of me = relative_factor x relative_uom_id
                           (Dozens 12 x Units, kg 1000 x g, t 1000 x kg)
        factor           - stored, computed: relative_factor x factor of relative_uom_id;
                           a root's is its own relative_factor (g 1, kg 1000, t 1e6)
        parent_path      - "root/.../me/", the relative_uom_id chain

So a v16 unit becomes:  relative_uom_id = its category's reference unit (a source id,
translated like any link),  relative_factor = 1 / factor;  a reference unit becomes a
root (relative_factor 1). Dozens: 1 / 0.0833 = 12 x Units; g: 1 / 1000 = 0.001 x kg.

The v16 `factor` is never copied: written into the v20 column of the same name it means
the opposite (that made Dozens = 1 Unit). v20 `factor` and `parent_path` are computed
after the load from the chain, the way Odoo computes them, for the whole table - a no-op
on rows that were already right.

Odoo's own units are matched (xmlid; m2/ft2 were renamed, see xmlids.py) and keep the
template's values by default (table_types.DEFAULT_ON_MATCH): this conversion is what the
client's own units ("Box of 6", "Pallet") get. v16 `rounding` has no v20 column (unit
precision is the "Product Unit" decimal precision) and is dropped.
"""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation

_PRECISION = 10  # 1 / (1/12) = 12.000000000000002 -> 12.0


def relative_factor(row: dict) -> float:
    if row.get("uom_type") == "reference" or not row.get("factor"):
        return 1.0
    return round(1.0 / float(row["factor"]), _PRECISION)


@register_transformation
class UomUomTransformation(BaseTransformation):
    source_version = "16.0"
    target_version = "20.0"
    table_name = "uom_uom"

    def __init__(self):
        self.reference_of = {}  # category id -> its reference unit (source ids)

    async def prefetch(self, source_db, target_db) -> None:
        # One reference unit per category; an active one first if the data has several.
        rows = await source_db.fetch(
            "SELECT id, category_id FROM uom_uom WHERE uom_type = 'reference' "
            "ORDER BY active DESC, id")
        for r in rows:
            self.reference_of.setdefault(r["category_id"], r["id"])

    def relative_uom_id(self, row: dict):
        if row.get("uom_type") == "reference":
            return None
        ref = self.reference_of.get(row.get("category_id"))
        return None if ref == row.get("id") else ref

    def get_field_transformations(self):
        return {
            "relative_factor": FieldTransformation(
                target_field="relative_factor", source_fields=["uom_type", "factor"],
                transform_fn=relative_factor,
                description="v16 factor (reference units per me) -> v20 relative_factor = 1 / factor"),
            "relative_uom_id": FieldTransformation(
                target_field="relative_uom_id", source_fields=["category_id", "uom_type"],
                transform_fn=self.relative_uom_id,
                description="v16 category's reference unit -> v20 relative_uom_id"),
            "factor": FieldTransformation(
                target_field="factor", source_fields=[], transform_fn=lambda row: None,
                description="v16 factor means the opposite of v20 factor: computed after the load"),
        }

    async def after_migrate(self, source_db, target_db, dry_run: bool) -> list:
        if dry_run:
            return ["factor / parent_path are computed from relative_uom_id after the load"]
        changed = await recompute_chain(target_db)
        return [f"uom_uom: factor / parent_path computed for {changed} unit(s)"] if changed else []


async def recompute_chain(db, table: str = "uom_uom", max_depth: int = 20) -> int:
    """Set factor and parent_path from relative_uom_id, as Odoo computes them. Roots first,
    then one level per pass until nothing changes. Returns the rows changed. Float noise
    (Odoo's 304.79999999999995 for 12 x 25.4) is not a change."""
    differs = ("({f} IS NULL OR abs({f} - {v}) > 1e-9 * greatest(abs({v}), 1) "
               "OR {pp} IS DISTINCT FROM {path})")
    rows = await db.fetch(
        f'UPDATE "{table}" SET factor = relative_factor, parent_path = id || \'/\' '
        f'WHERE relative_uom_id IS NULL AND '
        + differs.format(f="factor", v="relative_factor", pp="parent_path", path="id || '/'")
        + ' RETURNING id')
    changed = len(rows or [])
    for _ in range(max_depth):
        rows = await db.fetch(
            f'UPDATE "{table}" u SET factor = u.relative_factor * p.factor, '
            f'parent_path = p.parent_path || u.id || \'/\' '
            f'FROM "{table}" p WHERE p.id = u.relative_uom_id AND p.parent_path IS NOT NULL '
            f'AND p.factor IS NOT NULL AND '
            + differs.format(f="u.factor", v="u.relative_factor * p.factor",
                             pp="u.parent_path", path="p.parent_path || u.id || '/'")
            + ' RETURNING u.id')
        if not rows:
            break
        changed += len(rows)
    return changed
