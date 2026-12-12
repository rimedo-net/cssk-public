# Copyright Data Dance s.r.o.
# Copyright 2026 rimedo s.r.o (backport to 16.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
{
    "name": "Sale Order Advance Invoice",
    "version": "16.0.2.8.1",
    "category": "Sales/Sales",
    "summary": "Advance invoices (proforma) with tax documents on received payments",
    "author": "Data Dance s.r.o., rimedo s.r.o",
    "website": "https://github.com/rimedo-net/cssk-public",
    "license": "AGPL-3",
    "depends": ["sale", "sale_management", "account_payment"],
    "data": [
        "security/ir.model.access.csv",
        "data/ir_sequence_data.xml",
        "data/account_journal_data.xml",
        "wizard/sale_make_invoice_advance_views.xml",
        "wizard/sale_advance_invoice_wizard_views.xml",
        "wizard/account_move_link_advance_invoice_wizard_views.xml",
        "wizard/sale_order_manual_payment_wizard_views.xml",
        "wizard/sale_order_manual_transfer_link_wizard_views.xml",
        "report/ir_actions_report.xml",
        "report/report_saleorder_templates.xml",
        "report/report_invoice_templates.xml",
        "views/account_move_views.xml",
        "views/sale_order_views.xml",
        "views/sale_advance_invoice_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
    "application": False,
}
