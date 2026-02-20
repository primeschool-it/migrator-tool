# Exported on 2026-02-20T17:16:10.885529
skip_models = ['account_account',
 'ir_act_client',
 'base_import_import',
 'ir_act_report_xml',
 'ir_act_server',
 'ir_act_server_res_partner_rel',
 'ir_act_window',
 'ir_act_window_group_rel',
 'base_import_tests_models_char_required',
 'base_import_tests_models_char_stillreadonly']

default_values = {'account_account_tag': {'values': {'country_id': 1}},
 'account_full_reconcile': {'rename_columns': {'exchange_move_id': 'invoice_id'},
                            'rename_table': 'account_invoice_tax',
                            'values': {'create_uid': 1, 'name': 'toga', 'write_uid': 1}}}
