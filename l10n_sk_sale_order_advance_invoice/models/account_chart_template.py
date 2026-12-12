# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import models


class AccountChartTemplate(models.Model):
    _inherit = "account.chart.template"

    def _load(self, company):
        """A company that gets the Slovak chart later is wired as well."""
        res = super()._load(company)
        from .. import SK_CHART_XMLID, SK_SPEC
        if self == self.env.ref(SK_CHART_XMLID, raise_if_not_found=False):
            company.with_company(company)._apply_advance_invoice_setup(SK_SPEC)
        return res
