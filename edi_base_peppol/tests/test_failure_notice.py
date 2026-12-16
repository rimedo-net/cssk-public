"""A failed or rejected e-invoice is said on the invoice, to its author
(P0-7, finding I18) — also when the send cron is the one that failed."""

from unittest.mock import patch

import polib

from odoo.tests import new_test_user, tagged
from odoo.tools import file_open
from odoo.tools.translate import code_translations

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

SEND = "odoo.addons.edi_base.models.edi_connector_mixin.EdiConnectorMixin._send_message"
PREFLIGHT = (
    "odoo.addons.edi_base.models.edi_connector_mixin.EdiConnectorMixin._edi_preflight_send"
)
SUMMARY = "Peppol: e-invoice not delivered"

INVOICE_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<ApplicationResponse xmlns="urn:oasis:names:specification:ubl:schema:xsd:ApplicationResponse-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:CustomizationID>urn:fdc:peppol.eu:poacc:trns:invoice_response:3</cbc:CustomizationID>
  <cbc:ProfileID>urn:fdc:peppol.eu:poacc:bis:invoice_response:3</cbc:ProfileID>
  <cbc:ID>IR-1</cbc:ID>
  <cbc:IssueDate>2026-12-02</cbc:IssueDate>
  <cac:SenderParty><cbc:EndpointID schemeID="0245">9999999999</cbc:EndpointID></cac:SenderParty>
  <cac:ReceiverParty><cbc:EndpointID schemeID="0245">2121891860</cbc:EndpointID></cac:ReceiverParty>
  <cac:DocumentResponse>
    <cac:Response>
      <cbc:ResponseCode>%(code)s</cbc:ResponseCode>
      <cac:Status><cbc:StatusReason>Wrong order number</cbc:StatusReason></cac:Status>
    </cac:Response>
    <cac:DocumentReference><cbc:ID>%(ref)s</cbc:ID></cac:DocumentReference>
  </cac:DocumentResponse>
</ApplicationResponse>
"""


@tagged("post_install", "-at_install")
class TestFailureNotice(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Message = cls.env["edi.message"]
        Message.PROVIDER_CONNECTOR_MAP["t_fail"] = "edi.connector.mixin"
        Message.PROVIDER_DISPATCH_MAP["t_fail"] = "cron"
        cls.addClassCleanup(Message.PROVIDER_CONNECTOR_MAP.pop, "t_fail", None)
        cls.addClassCleanup(Message.PROVIDER_DISPATCH_MAP.pop, "t_fail", None)
        cls.salesman = new_test_user(
            cls.env, login="p0_salesman", name="Predajca",
            groups="base.group_user,account.group_account_invoice",
            company_id=cls.env.company.id,
        )

    def setUp(self):
        super().setUp()
        self.invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        self.invoice.invoice_user_id = self.salesman
        # The buyer answers from their own address (INVOICE_RESPONSE).
        self.invoice.partner_id.write({
            "peppol_eas": "0245", "peppol_endpoint": "9999999999"})

    def _message(self, state="queued", **vals):
        return self.env["edi.message"].sudo().create(dict({
            "name": "FA-msg", "provider": "t_fail", "doc_family": "peppol",
            "direction": "out", "state": state, "peppol_move_id": self.invoice.id,
        }, **vals))

    def _todo(self):
        return self.invoice.activity_ids.filtered(lambda a: a.summary == SUMMARY)

    def _chatter(self, text):
        return self.invoice.message_ids.filtered(lambda m: text in (m.body or ""))

    def test_a_cron_send_failure_reaches_the_invoice_and_its_author(self):
        message = self._message()

        def fail(self_, record):
            raise ValueError("[SK-R-011] IBAN missing")

        with patch(SEND, fail, create=True):
            self.env["edi.message"].sudo()._cron_send_queued()
        self.assertEqual(message.state, "error")
        self.assertTrue(self._chatter("not delivered"))
        self.assertTrue(self._chatter("SK-R-011"))
        todo = self._todo()
        self.assertEqual(len(todo), 1)
        self.assertEqual(todo.user_id, self.salesman)
        self.assertIn("SK-R-011", todo.note)

    def test_the_cron_speaks_the_language_of_the_company(self):
        self.env["res.lang"]._activate_lang("sk_SK")
        self.env.company.partner_id.lang = "sk_SK"
        message = self._message(company_id=self.env.company.id)

        def fail(self_, record):
            raise ValueError("lang %s" % self_.env.lang)

        root = self.env.ref("base.user_root")
        with patch(SEND, fail, create=True):
            self.env["edi.message"].with_user(root).with_context(lang="en_US")._cron_send_queued()
        self.assertEqual(message.state, "error")
        self.assertEqual(message.error_message, "lang sk_SK")
        self.assertEqual(self.invoice.activity_ids.mapped("summary"), ["Peppol: e-faktúra nedoručená"])

    def test_every_slovak_text_is_loaded(self):
        """Odoo merges sk.po with the .pot and drops what the .pot lacks."""
        for module in ("edi_base", "edi_base_peppol"):
            with file_open(f"{module}/i18n/sk.po", "rb") as handle:
                entries = polib.pofile(handle.read().decode())
            loaded = code_translations.get_python_translations(module, "sk_SK")
            missing = [
                entry.msgid for entry in entries
                if entry.msgstr and not entry.obsolete and "odoo-python" in entry.comment
                and entry.msgid not in loaded
            ]
            self.assertFalse(missing, module)

    def test_the_response_has_no_default(self):
        wizard = self.env["edi.peppol.invoice.response.wizard"].new({})
        self.assertFalse(wizard.response_code)

    def test_a_failed_response_reaches_whoever_sent_it(self):
        accountant = new_test_user(
            self.env, login="p0_accountant", name="Accountant",
            groups="base.group_user,account.group_account_invoice",
            company_id=self.env.company.id)
        vals = {
            "name": "ir.xml", "provider": "t_fail", "doc_family": "peppol", "direction": "out",
            "state": "queued", "peppol_move_id": self.invoice.id,
            "message_xml": INVOICE_RESPONSE % {"code": "RE", "ref": self.invoice.name}}
        summary = "Peppol: response to the supplier not delivered"
        response = self.env["edi.message"].with_user(accountant).sudo().create(vals)
        self.assertEqual(response.message_type, "InvoiceResponse")
        response.with_user(self.env.ref("base.user_root")).write(
            {"state": "error", "error_message": "iPoštár: 422"})
        todo = self.invoice.activity_ids.filtered(lambda a: a.summary == summary)
        self.assertEqual(todo.user_id, accountant)
        self.assertIn("422", todo.note)
        self.assertFalse(self._todo(), "not called an e-invoice")
        todo.unlink()
        # an automatic one was sent by nobody: the owner of the document
        automatic = self.env["edi.message"].with_user(self.env.ref("base.user_root")).create(vals)
        automatic.write({"state": "error", "error_message": "iPoštár: 500"})
        todo = self.invoice.activity_ids.filtered(lambda a: a.summary == summary)
        self.assertEqual(todo.user_id, self.salesman)

    def test_an_unknown_outcome_reaches_the_invoice(self):
        from odoo.addons.edi_base.exceptions import SendOutcomeUnknownError

        self._message()

        def unknown(self_, record):
            raise SendOutcomeUnknownError("Outcome unknown: read timeout")

        with patch(SEND, unknown, create=True):
            self.env["edi.message"].sudo()._cron_send_queued()
        self.assertTrue(self._chatter("read timeout"))
        self.assertEqual(len(self._todo()), 1)

    def test_a_rejection_after_delivery_reaches_the_invoice_once(self):
        message = self._message(state="sent", provider_interchange_id="77")
        message.write({"state": "error", "error_message": "Rejected by the receiver (MLS): wrong PO"})
        self.assertTrue(self._chatter("wrong PO"))
        # A second failure later keeps one open To-Do, with the new reason.
        message.write({"state": "queued"})
        message.write({"state": "error", "error_message": "iPoštár status FAILED: receiver unknown"})
        self.assertEqual(len(self._todo()), 1)
        self.assertIn("receiver unknown", self._todo().note)

    def test_an_error_that_stays_an_error_is_not_repeated(self):
        message = self._message(state="error", error_message="old")
        count = len(self.invoice.message_ids)
        message.write({"state": "error", "error_message": "still"})
        self.assertEqual(len(self.invoice.message_ids), count)
        self.assertFalse(self._todo())

    def test_a_rejecting_invoice_response_gives_the_author_a_todo(self):
        self.env["edi.message"].sudo().create({
            "name": "ir.xml", "provider": "t_fail", "doc_family": "peppol",
            "direction": "in", "state": "received",
            "message_xml": INVOICE_RESPONSE % {"code": "RE", "ref": self.invoice.name},
        })
        self.assertEqual(self.invoice.peppol_ir_status, "RE")
        self.assertEqual(len(self._todo()), 1)
        self.assertIn("Wrong order number", self._todo().note)

    def test_an_accepting_invoice_response_is_only_noted(self):
        self.env["edi.message"].sudo().create({
            "name": "ir.xml", "provider": "t_fail", "doc_family": "peppol",
            "direction": "in", "state": "received",
            "message_xml": INVOICE_RESPONSE % {"code": "AP", "ref": self.invoice.name},
        })
        self.assertEqual(self.invoice.peppol_ir_status, "AP")
        self.assertFalse(self._todo())
