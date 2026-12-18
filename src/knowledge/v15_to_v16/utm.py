"""utm, 15.0 -> 16.0: a campaign has a title (required), its name becomes technical.

Spec: OpenUpgrade 16.0 utm/16.0.1.1 pre-migration (copy name -> title).
"""

from src.knowledge import Knowledge, none_left
from src.services.version_steps import add_columns, columns


async def fill_title(db) -> None:
    have = await columns(db, "utm_campaign")
    if "name" not in have:
        return
    await add_columns(db, "utm_campaign", [("title", "varchar")])
    await db.execute("UPDATE utm_campaign SET title = name WHERE title IS NULL")


KNOWLEDGE = Knowledge(
    module="utm",
    status="draft",
    source="OpenUpgrade 16.0 utm/16.0.1.1 pre-migration (spec only; SQL ours)",
    procedure=fill_title,
    ports=["migrate"],
    checks=[none_left("campaigns without title", "utm_campaign", "title IS NULL")],
)
