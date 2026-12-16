"""The Peppol state of an invoice, shown and filtered in the invoice lists."""

from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestPeppolState(AccountTestInvoicingCommon):

    def _message(self, move, direction, state):
        return self.env["edi.message"].sudo().create({
            "name": "%s-%s" % (move.name or "draft", state),
            "provider": "t_state",
            "doc_family": "peppol",
            "direction": direction,
            "state": state,
            "peppol_move_id": move.id,
        })

    def test_an_invoice_without_messages_has_no_peppol_state(self):
        invoice = self.init_invoice("out_invoice", amounts=[100])
        self.assertFalse(invoice.peppol_state)

    def test_a_customer_invoice_follows_its_latest_outbound_message(self):
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        first = self._message(invoice, "out", "error")
        self.assertEqual(invoice.peppol_state, "error")
        second = self._message(invoice, "out", "queued")
        self.assertEqual(invoice.peppol_state, "queued")
        second.state = "done"
        self.assertEqual(invoice.peppol_state, "done")
        # an inbound response on a customer invoice does not count
        self._message(invoice, "in", "received")
        self.assertEqual(invoice.peppol_state, "done")
        self.assertTrue(first)

    def test_a_vendor_bill_follows_its_inbound_message(self):
        bill = self.init_invoice("in_invoice", amounts=[100])
        self._message(bill, "in", "received")
        self.assertEqual(bill.peppol_state, "received")

    def test_the_state_can_be_searched(self):
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        self._message(invoice, "out", "error")
        found = self.env["account.move"].search([("peppol_state", "=", "error")])
        self.assertIn(invoice, found)
