"""Ask the target version's Odoo whether a migrated target is sound (read-only).

    PYTHONPATH=. .venv/bin/python scripts/odoo_check.py <project id>

Runs an `odoo shell` in the target version's dev container (services/odoo_shell.py) on the
project's target database and prints JSON:

  moves / payments           migrated records (x_legacy_id set) Odoo sees
  payment_state              invoices per (type / state / payment state) - compare with
                             the source version's invoice states
  stored_vs_computed         invoices whose stored total / open amount differ from what
                             Odoo recomputes (should be empty)
  unbalanced                 entries whose debit != credit (should be empty)
  payment_flags_differ       payments whose stored is_reconciled / is_matched differ from
                             Odoo's own compute (should be empty)
  read_errors                models whose records Odoo cannot read

Nothing is written: the shell's transaction is rolled back. A crash inside Odoo (a
TypeError on None in a compute...) is itself the finding - it names the field that the
migration left empty. Not yet a step of the tool (TODO.md "Odoo check as a tool step").
"""

import asyncio
import json
import sys

from sqlalchemy import select

from src.db.session import AsyncSessionLocal
from src.models.project import Project
from src.services import odoo_shell

SCRIPT = r'''
import json
from collections import Counter
out = {}
def legacy(model, table):
    env.cr.execute(f"SELECT id FROM {table} WHERE x_legacy_id IS NOT NULL")
    return env[model].browse([r[0] for r in env.cr.fetchall()])
M = legacy("account.move", "account_move")
out["moves"] = len(M)
inv = M.filtered(lambda m: m.move_type in ("out_invoice", "in_invoice", "out_refund", "in_refund"))
out["payment_state"] = {f"{k[0]}/{k[1]}/{k[2]}": v for k, v in
                        Counter((m.move_type, m.state, m.payment_state) for m in inv).items()}
out["stored_vs_computed"] = []
for m in inv:
    stored = (m.amount_total, m.amount_residual)
    m._compute_amount()
    if abs(stored[0] - m.amount_total) > 0.01 or abs(stored[1] - m.amount_residual) > 0.01:
        out["stored_vs_computed"].append([m.name, stored, (m.amount_total, m.amount_residual)])
out["unbalanced"] = [m.name for m in M if abs(sum(m.line_ids.mapped("debit"))
                                              - sum(m.line_ids.mapped("credit"))) > 0.01]
P = legacy("account.payment", "account_payment")
out["payments"] = len(P)
out["payment_without_move"] = len(P.filtered(lambda p: not p.move_id))
stored = {p.id: (p.is_reconciled, p.is_matched) for p in P}
P._compute_reconciliation_status()
out["payment_flags_differ"] = [(p.name, stored[p.id], (p.is_reconciled, p.is_matched))
                               for p in P if stored[p.id] != (p.is_reconciled, p.is_matched)][:20]
errs = []
for model in ("res.partner", "res.users", "account.account", "account.journal",
              "account.tax", "product.template", "product.product", "sale.order",
              "purchase.order", "project.project", "project.task", "stock.picking",
              "account.analytic.account", "stock.picking.type", "hr.employee"):
    if model not in env:
        continue
    try:
        recs = env[model].with_context(active_test=False).search([])
        recs.read([f for f, fld in recs._fields.items() if fld.store][:60])
    except Exception as e:
        errs.append(f"{model}: {e}"[:300])
out["read_errors"] = errs
env.cr.rollback()
print("MIGRATOR_JSON:" + json.dumps(out, default=str))
'''


async def main(project_id: int) -> None:
    async with AsyncSessionLocal() as s:
        p = (await s.execute(select(Project).where(Project.id == project_id))).scalar_one()
    container = await odoo_shell.available(p.target_version)
    if not container:
        sys.exit(f"container {odoo_shell.container_for(p.target_version)} is not running")
    r = await odoo_shell.run_script(container, p.target_db, SCRIPT)
    print(json.dumps(r, indent=1, default=str))


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1])))
