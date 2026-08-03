"""Why a live Odoo refused an RPC call, and what to do about it.

`RPC call on res.partner is not allowed` is a true statement that helps nobody. It
comes from an access-restriction module - `rpc_helper` (Camptocamp) is the common one -
which patches `odoo.service.model.execute_cr` and refuses every call from a user who is
neither the superuser nor a member of its XML-RPC access group.

Two things make that hard to diagnose from the outside. The patch is **process-global**:
it is applied when the module is loaded for *any* database the server hosts, so a
database that does not have the module installed is still gated by it - and then the
group it checks does not exist there, so the check can never pass. And authentication
still succeeds, so a connection test says everything is fine right up until the first
real call.

The answer is not reachable over RPC (that is what is blocked), but it is sitting in
the Odoo database itself, which this tool already has Postgres credentials for. So the
diagnosis reads `ir_module_module` and the group's membership directly.
"""

import re
from typing import Any, Dict, List, Optional

#: Recognises the refusal regardless of which model it names.
RPC_REFUSED = re.compile(r"RPC call on (?P<model>[\w.]+) is not allowed")

#: The module known to produce that message. Others may exist; the guidance below is
#: written to still be useful when this one is not the culprit.
GATE_MODULE = "rpc_helper"
GATE_GROUP = "group_xmlrpc_access"


def is_rpc_refusal(message: str) -> bool:
    return bool(message and RPC_REFUSED.search(str(message)))


async def diagnose(db, login: str) -> Dict[str, Any]:
    """Look in the Odoo database for why RPC is gated, and how to ungate it.

    `db` is a DatabaseService connected to the **Odoo** database being called (usually
    the template). Returns `steps` - what the operator should do, in order.
    """
    report: Dict[str, Any] = {
        "gate_module": GATE_MODULE,
        "module_state": None,
        "group_exists": False,
        "user_in_group": False,
        "login": login,
        "steps": [],
    }

    try:
        row = await db.fetchrow(
            "SELECT state FROM ir_module_module WHERE name = $1", GATE_MODULE
        )
        report["module_state"] = row["state"] if row else None

        group = await db.fetchrow(
            """
            SELECT res_id FROM ir_model_data
            WHERE module = $1 AND model = 'res.groups' AND name = $2
            """,
            GATE_MODULE, GATE_GROUP,
        )
        report["group_exists"] = group is not None

        if group is not None and login:
            member = await db.fetchrow(
                """
                SELECT 1 FROM res_users u
                JOIN res_groups_users_rel r ON r.uid = u.id
                WHERE u.login = $1 AND r.gid = $2
                """,
                login, group["res_id"],
            )
            report["user_in_group"] = member is not None
    except Exception as e:  # noqa: BLE001 - a diagnosis must not fail the request
        report["error"] = str(e)
        report["steps"] = [
            "Could not inspect the Odoo database to work out why RPC is blocked: "
            f"{e}. Field defaults will come from the target's schema and Odoo's "
            "source instead."
        ]
        return report

    report["steps"] = _steps(report)
    return report


def _steps(report: Dict[str, Any]) -> List[str]:
    state = report["module_state"]
    login = report["login"] or "the configured user"

    if state is None:
        return [
            f"'{GATE_MODULE}' is not present in this database, so something else is "
            "gating RPC. Check which modules the Odoo server has loaded - the patch "
            "applies to every database that server hosts, not only the one that "
            "installed it.",
            "Field defaults still work without RPC: they come from the target's own "
            "schema and from Odoo's source (set the Odoo source path).",
        ]

    if state != "installed":
        return [
            f"'{GATE_MODULE}' is {state} in this database, but the server it runs on "
            "has the patch loaded, so RPC is still gated - and the access group does "
            "not exist here, so no user can ever pass the check.",
            f"Install '{GATE_MODULE}' in this database (Apps → search {GATE_MODULE} → "
            "Install), then add the login below to its XML-RPC access group.",
            f"Then: Settings → Users → {login} → tick the XML-RPC access group.",
        ]

    if not report["group_exists"]:
        return [
            f"'{GATE_MODULE}' is installed but its access group is missing. Upgrade "
            "the module so its data is reloaded.",
        ]

    if not report["user_in_group"]:
        return [
            f"'{GATE_MODULE}' is installed and {login} is not in its XML-RPC access "
            "group, which is why every call is refused.",
            f"Settings → Users → {login} → tick the XML-RPC access group, with "
            "developer mode on. Only the superuser is exempt, and you cannot log in "
            "as it over RPC.",
        ]

    return [
        f"{login} is in the XML-RPC access group, so the block is per model: the "
        "module can disable RPC for specific models. Check its configuration for the "
        "model named in the error.",
    ]


def guidance(message: str, report: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Package a refusal and its diagnosis for the UI."""
    match = RPC_REFUSED.search(str(message))
    return {
        "blocked": True,
        "model": match.group("model") if match else None,
        "message": str(message),
        "steps": (report or {}).get("steps", []),
        "diagnosis": report,
    }
