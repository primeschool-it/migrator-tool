"""mail, 14.0 -> 15.0: a follower is a partner (partner_id required, channel_id gone).

Followers that were channels (partner_id empty) are removed, with their subtype links:
15.0 has no channel followers. Spec: OpenUpgrade 15.0 mail/15.0.1.5 pre-migration
_delete_channel_follower_records.
"""

from src.knowledge import Knowledge, none_left
from src.services.version_steps import columns


async def drop_channel_followers(db) -> None:
    if "partner_id" not in await columns(db, "mail_followers"):
        return
    if "mail_followers_id" in await columns(db, "mail_followers_mail_message_subtype_rel"):
        await db.execute("""
            DELETE FROM mail_followers_mail_message_subtype_rel r
            USING mail_followers f WHERE f.id = r.mail_followers_id AND f.partner_id IS NULL""")
    await db.execute("DELETE FROM mail_followers WHERE partner_id IS NULL")


KNOWLEDGE = Knowledge(
    module="mail",
    status="draft",
    source="OpenUpgrade 15.0 mail/15.0.1.5 pre-migration (spec only; SQL ours)",
    procedure=drop_channel_followers,
    ports=["_delete_channel_follower_records"],
    checks=[none_left("followers without a partner", "mail_followers", "partner_id IS NULL")],
)
