# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import SUPERUSER_ID, api

from . import models, wizard

REPORT_FILENAME = "object._get_saleorder_report_filename()"


def _force_saleorder_report_filename(env):
    """print_report_name is translated and core sale ships per-language
    expressions ("Objednávka - %s" …): force the method call for every
    installed language, so an advance prints as an advance."""
    report = env.ref("sale.action_report_saleorder", raise_if_not_found=False)
    if not report:
        return
    for lang_code, _name in env["res.lang"].get_installed():
        report.with_context(lang=lang_code).print_report_name = REPORT_FILENAME


def post_init_hook(cr, registry):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _force_saleorder_report_filename(env)


def uninstall_hook(cr, registry):
    """Give core sale its own action domains and report filename back: ours
    name a field and a method that leave with the module."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    domains = {
        "sale.action_quotations": False,
        "sale.action_quotations_with_onboarding": False,
        "sale.action_orders": "[('state', 'not in', ('draft', 'sent', 'cancel'))]",
    }
    for xmlid, domain in domains.items():
        action = env.ref(xmlid, raise_if_not_found=False)
        if action:
            action.domain = domain
    report = env.ref("sale.action_report_saleorder", raise_if_not_found=False)
    if report:
        expression = (
            "(object.state in ('draft', 'sent') and 'Quotation - %s' % (object.name)) "
            "or 'Order - %s' % (object.name)")
        for lang_code, _name in env["res.lang"].get_installed():
            report.with_context(lang=lang_code).print_report_name = expression
