"""stock, 12.0 -> 13.0: an operation type has a sequence code (required).

13.0 builds the operation type's sequence from warehouse code + sequence_code ('IN',
'OUT'...). Read from the type's existing sequence prefix: 'WH/IN/' -> 'IN' for a type of a
warehouse, the whole prefix otherwise; without a sequence, from the type's kind.

Spec: OpenUpgrade 13.0 stock/13.0.1.1 pre-migration prefill_stock_picking_type_sequence_code,
post-migration fill_stock_picking_type_sequence_code. Our SQL.
"""

from src.knowledge import Knowledge, none_left
from src.services.version_steps import add_columns, columns


async def fill_sequence_code(db) -> None:
    have = await columns(db, "stock_picking_type")
    if not have:
        return
    await add_columns(db, "stock_picking_type", [("sequence_code", "varchar")])
    wh = "spt.warehouse_id IS NOT NULL" if "warehouse_id" in have else "false"
    await db.execute(f"""
        UPDATE stock_picking_type spt SET sequence_code = NULLIF(CASE
            WHEN {wh} THEN substring(s.prefix FROM '^[^/]*/([^/]+)/')
            ELSE s.prefix END, '')
        FROM ir_sequence s
        WHERE s.id = spt.sequence_id AND spt.sequence_code IS NULL""")
    await db.execute("""
        UPDATE stock_picking_type SET sequence_code = CASE code
            WHEN 'incoming' THEN 'IN' WHEN 'outgoing' THEN 'OUT' WHEN 'internal' THEN 'INT'
            ELSE upper(COALESCE(NULLIF(code, ''), 'OP')) END
        WHERE sequence_code IS NULL""")


KNOWLEDGE = Knowledge(
    module="stock",
    status="draft",
    source="OpenUpgrade 13.0 stock/13.0.1.1 (spec only; SQL ours)",
    procedure=fill_sequence_code,
    ports=["prefill_stock_picking_type_sequence_code", "fill_stock_picking_type_sequence_code"],
    checks=[none_left("operation types without sequence_code", "stock_picking_type", "sequence_code IS NULL")],
)
