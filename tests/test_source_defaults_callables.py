"""Defaults Odoo computes with its common callables, read from source without running Odoo."""

import ast
import asyncio
from types import SimpleNamespace

from src.services.source_defaults import (ADMIN, COMPANY, NOW, TODAY, _field_defaults,
                                          known_callable, source_paths)
from src.services.table_migrator import resolve_ref_defaults

SRC = '''
class ResCompany(models.Model):
    _name = "res.company"
    layout_background = fields.Selection([("Blank", "Blank")], default="Blank", required=True)
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    old_company = fields.Many2one("res.company", default=lambda self: self.env['res.company']._company_default_get('x'))
    user_id = fields.Many2one("res.users", default=lambda self: self.env.user)
    uid2 = fields.Many2one("res.users", default=lambda self: self.env.uid)
    date = fields.Date(default=fields.Date.context_today)
    date2 = fields.Date(default=lambda self: fields.Date.today())
    stamp = fields.Datetime(default=fields.Datetime.now)
    tz = fields.Selection(_tz_get, default=lambda self: self._context.get("tz") or self.env.user.tz or "UTC")
    code = fields.Char(default=lambda self: self._compute_code())
'''


def test_known_callables_and_literals():
    cls = next(n for n in ast.walk(ast.parse(SRC)) if isinstance(n, ast.ClassDef))
    d = _field_defaults(cls)
    assert d == {"layout_background": "Blank", "company_id": COMPANY, "old_company": COMPANY,
                 "user_id": ADMIN, "uid2": ADMIN, "date": TODAY, "date2": TODAY,
                 "stamp": NOW, "tz": "UTC"}            # code: real work - left out
    assert known_callable(ast.parse("lambda self: self._compute_code()").body[0].value) is None


def test_today_and_now_resolve_at_load_time():
    class Db:
        async def fetchval(self, *a):
            return 1
    out = asyncio.new_event_loop().run_until_complete(
        resolve_ref_defaults(Db(), {"d": "=today", "t": "=now", "c": "ref:base.main_company",
                                    "x": "Blank"}))
    assert len(out["d"]) == 10 and out["d"][4] == "-"
    assert len(out["t"]) == 19 and out["c"] == "1" and out["x"] == "Blank"


def test_source_paths_skip_folders_this_process_cannot_see(tmp_path, monkeypatch):
    import src.services.source_defaults as sd
    (tmp_path / "16.0" / "addons").mkdir(parents=True)
    (tmp_path / "16.0" / "odoo" / "addons").mkdir(parents=True)
    monkeypatch.setattr(sd, "ODOO_SOURCE_DIR", str(tmp_path))
    in_container = SimpleNamespace(odoo_source_path="/home/coder/workspace/odoo/addons",
                                   target_version="16.0")
    assert source_paths(in_container) == [str(tmp_path / "16.0" / "addons"),
                                          str(tmp_path / "16.0" / "odoo" / "addons")]
    own = SimpleNamespace(odoo_source_path=str(tmp_path / "16.0" / "addons"), target_version="16.0")
    assert source_paths(own) == [str(tmp_path / "16.0" / "addons")]
