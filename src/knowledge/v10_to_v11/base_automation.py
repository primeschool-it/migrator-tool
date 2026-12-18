"""base_automation (was base_action_rule), 10.0 -> 11.0.

The module was renamed (base.py of this step does that first); its model and table follow.
Spec: OpenUpgrade 11.0 base_automation/11.0.1.0 pre-migration.
"""

from src.knowledge import Knowledge

KNOWLEDGE = Knowledge(
    module="base_automation",
    status="draft",
    source="OpenUpgrade 11.0 base_automation/11.0.1.0 pre-migration",
    rename_models=[("base.action.rule", "base.automation")],
    rename_tables=[("base_action_rule", "base_automation")],
    rename_xmlids=[("base_automation.ir_cron_crm_action",
                    "base_automation.ir_cron_data_base_automation_check")],
    notes=[
        "v11 runs each rule through a delegated ir.actions.server (action_server_id): "
        "not created here yet - automated actions arrive without their server action",
    ],
)
