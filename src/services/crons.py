"""Scheduled actions (ir_cron) stay OFF in the target until the operator says so.

A migrated target can be served by an Odoo straight away, and its jobs would run against
half-migrated data (send mails, fetch bank statements, post entries...). So:

  hold      after Recreate target and after every stage / Finalize: every cron is set
            inactive. What it SHOULD be is remembered first, in the target itself
            (table x_migrator_cron_hold - gone with the target when it is recreated):
              - a cron that came from the source, or exists in both (x_legacy_id set):
                the source's `active` (the client's choice);
              - a cron only the template has: the template's `active`.
  activate  the "Activate crons" button: each held cron gets its remembered state back;
            one that was off stays off. A next run date in the past is moved to now, so a
            job runs once instead of catching up every missed run (doall).

Crons the target gains later (a module installed after the migration) are not touched.
"""

from typing import Any, Dict, Optional

HOLD = "x_migrator_cron_hold"


async def _has_cron(db) -> bool:
    return bool(await db.fetchval("SELECT to_regclass('public.ir_cron') IS NOT NULL"))


async def hold_crons(target_db, source_db=None) -> Dict[str, Any]:
    """Remember each cron's intended state, then switch every cron off."""
    if not await _has_cron(target_db):
        return {"held": 0, "switched_off": 0}
    await target_db.execute(
        f"CREATE TABLE IF NOT EXISTS {HOLD} (cron_id integer PRIMARY KEY, "
        "active boolean NOT NULL, origin text NOT NULL)")
    # Create target makes it as the superuser; the stages and Finalize write to it as the
    # project's database user. It belongs to whoever owns ir_cron, as Odoo's tables do.
    owner = await target_db.fetchval(
        "SELECT tableowner FROM pg_tables WHERE schemaname = 'public' AND tablename = 'ir_cron'")
    mine = await target_db.fetchval(
        "SELECT tableowner FROM pg_tables WHERE schemaname = 'public' AND tablename = $1", HOLD)
    if owner and mine and owner != mine:
        await target_db.execute(f'ALTER TABLE {HOLD} OWNER TO "{owner}"')
    has_legacy = bool(await target_db.fetchval(
        "SELECT count(*) FROM information_schema.columns WHERE table_name = 'ir_cron' "
        "AND column_name = 'x_legacy_id'"))
    legacy = "x_legacy_id" if has_legacy else "NULL::integer"
    # First sight of a cron: its current state is the intended one (the template's, or
    # the source's for a row just inserted from the source).
    await target_db.execute(
        f"INSERT INTO {HOLD} (cron_id, active, origin) "
        f"SELECT id, coalesce(active, false), "
        f"CASE WHEN {legacy} IS NULL THEN 'template' ELSE 'source' END FROM ir_cron "
        f"ON CONFLICT (cron_id) DO NOTHING")
    # A template cron the source also has (matched, kept the template's row): the
    # source's on/off wins - it is the client's choice.
    if source_db is not None and has_legacy:
        try:
            src = await source_db.fetch("SELECT id, active FROM ir_cron")
        except Exception:  # noqa: BLE001 - no ir_cron in the source: template states stay
            src = []
        if src:
            ids = [r["id"] for r in src]
            act = [bool(r["active"]) for r in src]
            await target_db.execute(
                f"UPDATE {HOLD} h SET active = s.active, origin = 'source' "
                "FROM ir_cron c, unnest($1::int[], $2::bool[]) AS s(id, active) "
                "WHERE c.id = h.cron_id AND c.x_legacy_id = s.id AND h.origin = 'template'",
                ids, act)
    off = await target_db.fetchval(
        "WITH u AS (UPDATE ir_cron SET active = false WHERE active RETURNING 1) "
        "SELECT count(*) FROM u")
    held = await target_db.fetchval(f"SELECT count(*) FROM {HOLD}")
    return {"held": int(held or 0), "switched_off": int(off or 0)}


async def cron_status(target_db) -> Dict[str, Any]:
    if not await _has_cron(target_db):
        return {"held": 0, "to_activate": 0, "active_now": 0}
    active_now = await target_db.fetchval("SELECT count(*) FROM ir_cron WHERE active")
    if not await target_db.fetchval(f"SELECT to_regclass('public.{HOLD}') IS NOT NULL"):
        return {"held": 0, "to_activate": 0, "active_now": int(active_now)}
    row = await target_db.fetchrow(
        f"SELECT count(*) AS held, count(*) FILTER (WHERE h.active AND NOT c.active) AS todo "
        f"FROM {HOLD} h JOIN ir_cron c ON c.id = h.cron_id")
    return {"held": int(row["held"]), "to_activate": int(row["todo"]),
            "active_now": int(active_now)}


async def activate_crons(target_db) -> Dict[str, Any]:
    """Give each held cron its remembered state; past run dates move to now."""
    if not await _has_cron(target_db) or not await target_db.fetchval(
            f"SELECT to_regclass('public.{HOLD}') IS NOT NULL"):
        return {"activated": 0, "kept_off": 0}
    n = await target_db.fetchval(
        f"WITH u AS (UPDATE ir_cron c SET active = true, "
        f"nextcall = greatest(c.nextcall, (now() AT TIME ZONE 'UTC')) "
        f"FROM {HOLD} h WHERE h.cron_id = c.id AND h.active AND NOT c.active RETURNING 1) "
        f"SELECT count(*) FROM u")
    off = await target_db.fetchval(f"SELECT count(*) FROM {HOLD} WHERE NOT active")
    return {"activated": int(n or 0), "kept_off": int(off or 0)}


def summary(kind: str, d: Dict[str, Any]) -> str:
    if kind == "activate":
        return (f"Crons: {d['activated']} activated (as in the source / template); "
                f"{d['kept_off']} kept off (off there too)")
    return f"Crons: {d['switched_off']} switched off - press Activate crons when ready"
