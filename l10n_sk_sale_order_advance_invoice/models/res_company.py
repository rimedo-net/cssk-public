# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import api, models

from odoo.addons.sale_order_advance_invoice.tools import apply_advance_invoice_spec


class ResCompany(models.Model):
    _inherit = "res.company"

    @api.model
    def _l10n_sk_advance_invoice_setup(self):
        """Wire every company on the Slovak chart: journal "Faktúry k prijatým
        platbám", clearing account 324001 (created), received advances 324000
        and 475000. Only empty settings are filled; runs on install and upgrade."""
        from .. import SK_CHART_XMLID, SK_SPEC
        apply_advance_invoice_spec(self.env, SK_CHART_XMLID, SK_SPEC)
