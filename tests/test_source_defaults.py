"""Reading field defaults out of Odoo's Python source."""

import textwrap

from src.services.source_defaults import (
    find_model_defaults,
    model_from_table,
    split_paths,
)


def write(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(textwrap.dedent(body))
    return path


def test_table_name_becomes_a_model_name():
    assert model_from_table("mail_activity_type") == "mail.activity.type"


def test_reads_a_literal_default_from_a_multiline_field(tmp_path):
    # The shape that motivated this: NOT NULL, no DDL default, answer in the code.
    write(tmp_path, "mail_activity_type.py", """
        from odoo import fields, models

        class MailActivityType(models.Model):
            _name = 'mail.activity.type'

            chaining_type = fields.Selection([
                ('suggest', 'Suggest Next Activity'), ('trigger', 'Trigger Next Activity')
            ], string="Chaining Type", required=True, default="suggest")
            sequence = fields.Integer(default=10)
            active = fields.Boolean(default=True)
    """)
    found = find_model_defaults([str(tmp_path)], "mail.activity.type")
    assert found == {"chaining_type": "suggest", "sequence": 10, "active": True}


def test_common_callables_are_read_others_left_out(tmp_path):
    # Odoo's everyday callables have a known meaning (source_defaults.known_callable);
    # any other one needs a live ORM - the text of a lambda is worse than nothing.
    write(tmp_path, "m.py", """
        from odoo import fields, models

        class Thing(models.Model):
            _name = 'a.thing'

            company_id = fields.Many2one(default=lambda self: self.env.company)
            date = fields.Date(default=fields.Date.today)
            state = fields.Selection(default='draft')
            code = fields.Char(default=lambda self: self._next_code())
    """)
    assert find_model_defaults([str(tmp_path)], "a.thing") == {
        "company_id": "ref:base.main_company", "date": "=today", "state": "draft"}


def test_fields_of_other_models_in_the_same_file_are_not_mixed_in(tmp_path):
    write(tmp_path, "two.py", """
        from odoo import fields, models

        class One(models.Model):
            _name = 'model.one'
            colour = fields.Char(default='red')

        class Two(models.Model):
            _name = 'model.two'
            colour = fields.Char(default='blue')
    """)
    assert find_model_defaults([str(tmp_path)], "model.one") == {"colour": "red"}
    assert find_model_defaults([str(tmp_path)], "model.two") == {"colour": "blue"}


def test_an_inheriting_module_overrides_the_base_default(tmp_path):
    write(tmp_path, "a_base.py", """
        from odoo import fields, models

        class Base(models.Model):
            _name = 'res.partner'
            lang = fields.Char(default='en_US')
    """)
    write(tmp_path, "b_extension.py", """
        from odoo import fields, models

        class Extension(models.Model):
            _inherit = 'res.partner'
            lang = fields.Char(default='pt_PT')
    """)
    assert find_model_defaults([str(tmp_path)], "res.partner")["lang"] == "pt_PT"


def test_unknown_model_and_missing_path_are_quiet(tmp_path):
    assert find_model_defaults([str(tmp_path)], "nothing.here") == {}
    assert find_model_defaults(["/no/such/directory"], "res.partner") == {}


def test_a_file_that_does_not_parse_is_skipped(tmp_path):
    write(tmp_path, "broken.py", "class Nope(  :\n")
    write(tmp_path, "fine.py", """
        from odoo import fields, models

        class Fine(models.Model):
            _name = 'fine.model'
            x = fields.Char(default='ok')
    """)
    assert find_model_defaults([str(tmp_path)], "fine.model") == {"x": "ok"}


def test_paths_split_on_commas_and_colons():
    assert split_paths("/a, /b:/c") == ["/a", "/b", "/c"]
    assert split_paths(None) == []
    assert split_paths("") == []


def test_default_false_is_no_value_except_on_a_boolean(tmp_path):
    # display_type = Selection(default=False) stored as the text 'False' broke
    # sale_order_line's check constraint (display_type IS NULL or ...).
    write(tmp_path, "sale_order_line.py", """
        from odoo import fields, models

        class SaleOrderLine(models.Model):
            _name = 'sale.order.line'

            display_type = fields.Selection([('line_section', 'Section')], default=False)
            is_downpayment = fields.Boolean(default=False)
    """)
    assert find_model_defaults([str(tmp_path)], "sale.order.line") == {"is_downpayment": False}
