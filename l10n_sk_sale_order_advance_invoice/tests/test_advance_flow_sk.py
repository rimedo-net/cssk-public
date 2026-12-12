# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo.tests import tagged

from odoo.addons.sale_order_advance_invoice.tests import test_advance_flow


@tagged("post_install", "-at_install")
class TestAdvanceFlowSK(test_advance_flow.TestAdvanceFlow):
    """The whole advance flow on the Slovak chart, wired by this module."""

    @classmethod
    def setUpClass(cls, chart_template_ref="l10n_sk.sk_chart_template"):
        super().setUpClass(chart_template_ref=chart_template_ref)

    def test_00_slovak_wiring(self):
        company = self.company
        self.assertEqual(company.advance_invoice_journal_id.code, "TDADV")
        self.assertEqual(company.advance_invoice_journal_id.type, "sale")
        self.assertEqual(company.advance_received_account_id.code, "324001")
        self.assertTrue(company.advance_received_account_id.reconcile)
        self.assertEqual(company.advance_tax_doc_account_id.code, "324000")
        self.assertEqual(company.advance_tax_doc_account_lt_id.code, "475000")
