"""Sending a customer e-invoice without EDI rights, and again after a refusal."""

from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestSendAgain(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Message = cls.env["edi.message"]
        Message.PROVIDER_CONNECTOR_MAP["t_again"] = "edi.connector.mixin"
        Message.PROVIDER_DISPATCH_MAP["t_again"] = "cron"
        cls.addClassCleanup(Message.PROVIDER_CONNECTOR_MAP.pop, "t_again", None)
        cls.addClassCleanup(Message.PROVIDER_DISPATCH_MAP.pop, "t_again", None)
        cls.env.company.write({
            "peppol_send_enabled": True, "peppol_scope": "addressable"})
        address = {"peppol_eas": "0245", "peppol_endpoint": "2020000004"}
        cls.env.company.partner_id.write(address)
        # core's test partner is set to "manual", a choice that wins over the scope
        cls.partner_a.write(dict(
            address, peppol_endpoint="2021111114", invoice_sending_method=False))
        cls.biller = new_test_user(
            cls.env, login="again_biller", name="Fakturant",
            groups="base.group_user,account.group_account_invoice",
            company_id=cls.env.company.id,
        )

    def setUp(self):
        super().setUp()
        Move = type(self.env["account.move"])
        self.ubl = "<Invoice>1</Invoice>"
        self.startPatcher(patch.object(
            Move, "_peppol_provider", lambda move: "t_again"))
        self.startPatcher(patch.object(
            Move, "_peppol_generate_ubl",
            lambda move: (self.ubl.encode(), "F.xml")))
        self.startPatcher(patch.object(
            Move, "_peppol_send", lambda move, msg: msg._enqueue_send()))

    def _out(self, invoice):
        return invoice.sudo().peppol_message_ids.filtered(lambda m: m.direction == "out")

    def _refused(self):
        """As an EDI manager: the buttons are theirs."""
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True).sudo()
        invoice._peppol_emit()
        message = self._out(invoice)
        message.write({
            "state": "error", "provider_interchange_id": "77",
            "delivery_refused": True, "error_message": "wrong order number"})
        self.ubl = "<Invoice>2</Invoice>"
        return invoice, message

    def test_posting_sends_for_a_user_without_edi_rights(self):
        self.env.company.peppol_auto_send = True
        invoice = self.init_invoice("out_invoice", amounts=[100])
        invoice.with_user(self.biller).action_post()
        self.assertEqual(self._out(invoice).state, "queued")

    def test_send_and_print_works_without_edi_rights(self):
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        invoice = invoice.with_user(self.biller)
        data = {invoice: {"sending_methods": {"edi_peppol"}}}
        sender = self.env["account.move.send"].with_user(self.biller)
        sender._call_web_service_after_invoice_pdf_render(data)
        self.assertNotIn("error", data[invoice])
        self.assertEqual(self._out(invoice).state, "queued")
        # sending it once more leaves the message on its way alone
        sender._call_web_service_after_invoice_pdf_render(data)
        self.assertNotIn("error", data[invoice])
        self.assertEqual(len(self._out(invoice)), 1)

    def test_the_button_works_for_an_edi_user(self):
        self.biller.group_ids += self.env.ref("edi_base.group_edi_user")
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        invoice.with_user(self.biller).action_peppol_send()
        self.assertEqual(self._out(invoice).state, "queued")

    def test_a_refused_invoice_goes_out_corrected(self):
        invoice, message = self._refused()
        invoice.action_peppol_send()
        self.assertEqual(self._out(invoice), message)
        self.assertEqual(message.state, "queued")
        self.assertIn("2", message.message_xml)
        self.assertFalse(message.provider_interchange_id)

    def test_send_on_a_refused_message_generates_it_anew(self):
        _invoice, message = self._refused()
        message.action_send()
        self.assertEqual(message.state, "queued")
        self.assertIn("2", message.message_xml)

    def test_what_only_a_sandbox_took_goes_out_for_real(self):
        """Delivered in the sandbox, or handed to it and never answered: once
        production is in use the invoice is sent as if for the first time."""
        Message = type(self.env["edi.message"])
        for state in ("done", "sent"):
            invoice = self.init_invoice("out_invoice", amounts=[100], post=True).sudo()
            invoice._peppol_emit()
            message = self._out(invoice)
            message.write({"state": state, "provider_mode": "sandbox",
                           "provider_interchange_id": "9"})
            message.is_test_mode = True
            with patch.object(Message, "_edi_default_provider_mode",
                              lambda self_, provider: "production"):
                invoice.action_peppol_send()
            self.assertEqual(self._out(invoice), message, state)
            self.assertEqual(message.state, "queued", state)
            self.assertEqual(message.provider_mode, "production", state)
            self.assertFalse(message.provider_interchange_id, state)

    def test_an_invoice_in_doubt_does_not_fail_on_posting(self):
        """What may have left is not sent again, but does not block posting."""
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True).sudo()
        invoice._peppol_emit()
        message = self._out(invoice)
        message.write({"state": "error", "provider_interchange_id": "78"})
        with self.assertRaises(UserError), self.env.cr.savepoint():
            invoice.action_peppol_send()
        invoice._peppol_emit_on_post()
        self.assertEqual(message.state, "error")
        self.assertTrue(invoice.message_ids.filtered(
            lambda m: "Not sent via Peppol" in (m.body or "")))

    def test_send_and_print_offers_the_e_invoice(self):
        """The e-invoice is the default where it applies."""
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        wizard = self.env["account.move.send.wizard"].create({"move_id": invoice.id})
        self.assertIn("edi_peppol", wizard.sending_methods)
        # the contact's own choice wins
        self.partner_a.invoice_sending_method = "email"
        wizard = self.env["account.move.send.wizard"].create({"move_id": invoice.id})
        self.assertNotIn("edi_peppol", wizard.sending_methods)
        # a company that does not e-invoice: as before
        self.partner_a.invoice_sending_method = False
        self.env.company.peppol_send_enabled = False
        wizard = self.env["account.move.send.wizard"].create({"move_id": invoice.id})
        self.assertNotIn("edi_peppol", wizard.sending_methods)
