"""Ask the target version's Odoo itself, through `odoo shell` in its dev container.

    docker exec -i -u coder odoo160_dev python3 odoo-bin shell -c ~/odoo.cfg -d <db> --no-http

A separate, short-lived Odoo process on the same code and database as the running server:
it runs as the superuser (so RPC restrictions such as OCA rpc_helper - which blocks RPC for
everyone outside one group, process-wide - do not apply), needs no login, and never
commits (the script only reads; the shell's transaction is dropped when it exits).

The container is found by the target version: odoo<major>0_dev (odoo160_dev for 16.0), or
MIGRATOR_ODOO_CONTAINER. Inside it, the Odoo checkout and config are at ODOO_DIR / ODOO_CFG.
"""

import asyncio
import json
import os
from typing import Any, Dict, List, Optional

ODOO_DIR = os.environ.get("MIGRATOR_ODOO_DIR_IN_CONTAINER", "/home/coder/workspace/odoo")
ODOO_CFG = os.environ.get("MIGRATOR_ODOO_CFG_IN_CONTAINER", "/home/coder/odoo.cfg")
MARK = "MIGRATOR_JSON:"


class OdooShellError(Exception):
    pass


def container_for(version: str) -> str:
    return os.environ.get("MIGRATOR_ODOO_CONTAINER") or f"odoo{str(version).split('.')[0]}0_dev"


async def container_running(name: str) -> bool:
    proc = await asyncio.create_subprocess_exec(
        "docker", "inspect", "-f", "{{.State.Running}}", name,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    return out.decode().strip() == "true"


async def run_script(container: str, database: str, script: str, timeout: float = 600) -> Any:
    """Run `script` in an Odoo shell on `database`; it must print MARK + json once."""
    proc = await asyncio.create_subprocess_exec(
        "docker", "exec", "-i", "-u", "coder", "-w", ODOO_DIR, container,
        "python3", "odoo-bin", "shell", "-c", ODOO_CFG, "-d", database,
        "--no-http", "--log-level=error",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(script.encode()), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise OdooShellError(f"odoo shell on {database} did not finish in {timeout:.0f}s")
    for line in out.decode(errors="replace").splitlines():
        if line.startswith(MARK):
            return json.loads(line[len(MARK):])
    raise OdooShellError(f"odoo shell on {database} gave no answer: "
                         f"{(err.decode(errors='replace') or out.decode(errors='replace')).strip()[-400:]}")


DEFAULTS_SCRIPT = r'''
import json
models = json.loads(%(models)r)
out, errors = {}, {}
for name in models:
    if name not in env:
        continue
    try:
        Model = env[name]
        wanted = [f for f, fld in Model._fields.items()
                  if fld.store and fld.type not in ("one2many", "many2many")]
        vals = Model.default_get(wanted)
        row = {}
        for f, v in vals.items():
            if v is False or v is None or v == []:
                continue
            fld = Model._fields[f]
            if fld.type == "many2one" and isinstance(v, int):
                x = env["ir.model.data"].search(
                    [("model", "=", fld.comodel_name), ("res_id", "=", v)], limit=1)
                v = f"ref:{x.module}.{x.name}" if x else v
            elif fld.type in ("date", "datetime"):
                v = str(v)
            if isinstance(v, (str, int, float, bool)):
                row[f] = v
        out[name] = row
    except Exception as e:
        errors[name] = str(e)[:300]
env.cr.rollback()
print("%(mark)s" + json.dumps({"defaults": out, "errors": errors}))
'''


async def field_defaults(container: str, database: str, models: List[str]) -> Dict[str, Any]:
    """{"defaults": {model: {field: value}}, "errors": {model: text}} from Odoo itself.

    Record defaults become ref:module.xmlid (resolved per target at load time) when the
    record has one; dates as text; x2many and non-scalar values are left out."""
    script = DEFAULTS_SCRIPT % {"models": json.dumps(sorted(set(models))), "mark": MARK}
    return await run_script(container, database, script)


async def available(version: str) -> Optional[str]:
    name = container_for(version)
    return name if await container_running(name) else None
