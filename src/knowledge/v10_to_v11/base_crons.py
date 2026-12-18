"""base, 10.0 -> 11.0: a scheduled action runs through its own server action.

In 11.0 ir.cron _inherits ir.actions.server (ir_actions_server_id, required): the cron's
model + function + args become a server action whose code is `model.<function><args>`.
Each cron gets one (name, model, create/write stamps carried over). A cron whose model is
gone (module removed) gets an action on the ir.cron model itself, so the row stays valid;
such a cron only matters if the target has it, and it is matched there by xmlid.

Spec: OpenUpgrade 11.0 base/11.0.1.3 pre/post-migration fill_cron_action_server_pre/_post.
Our SQL. File named base_crons.py: base.py of this step is generated from apriori.
"""

from src.knowledge import Knowledge, none_left
from src.services.version_steps import add_columns, columns

# v10's ir_act_server NOT NULL columns besides the ones set below (their ORM defaults).
FILLERS = {"use_create": "'new'", "use_relational_model": "'base'", "use_write": "'current'",
           "binding_type": "'action'"}


async def crons_to_server_actions(db) -> None:
    cron = await columns(db, "ir_cron")
    if not cron or not {"model", "function"} <= cron:
        return
    await add_columns(db, "ir_cron", [("ir_actions_server_id", "integer")])
    act = await columns(db, "ir_act_server")
    args = "COALESCE(NULLIF(c.args, ''), '()')" if "args" in cron else "'()'"
    vals = {
        "name": "c.name", "type": "'ir.actions.server'", "usage": "'ir_cron'",
        "state": "'code'", "sequence": "10",
        "model_id": "COALESCE(m.id, (SELECT id FROM ir_model WHERE model = 'ir.cron'))",
        "model_name": "COALESCE(m.model, 'ir.cron')",
        "code": f"'model.' || c.function || {args}",
        "create_uid": "c.create_uid", "create_date": "c.create_date",
        "write_uid": "c.write_uid", "write_date": "c.write_date",
        **FILLERS,
    }
    vals = {k: v for k, v in vals.items() if k in act}
    # One action per cron; the cron id rides along in a temporary column to link back.
    await add_columns(db, "ir_act_server", [("x_migrator_cron_id", "integer")])
    await db.execute(f"""
        INSERT INTO ir_act_server ({", ".join(vals)}, x_migrator_cron_id)
        SELECT {", ".join(vals.values())}, c.id
        FROM ir_cron c LEFT JOIN ir_model m ON m.model = c.model
        WHERE c.ir_actions_server_id IS NULL""")
    await db.execute("""
        UPDATE ir_cron c SET ir_actions_server_id = a.id
        FROM ir_act_server a WHERE a.x_migrator_cron_id = c.id
          AND c.ir_actions_server_id IS NULL""")
    await db.execute("ALTER TABLE ir_act_server DROP COLUMN x_migrator_cron_id")


KNOWLEDGE = Knowledge(
    module="base",
    status="draft",
    source="OpenUpgrade 11.0 base/11.0.1.3 (spec only; SQL ours)",
    procedure=crons_to_server_actions,
    ports=["fill_cron_action_server_pre", "fill_cron_action_server_post"],
    checks=[none_left("crons without a server action", "ir_cron", "ir_actions_server_id IS NULL")],
)
