# Copyright 2026 Rimedo, s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Received invoices are deduplicated by sender, not by number (P0-6, I9).

The whole inbound path runs: iPoštár poll (HTTP mocked), edi_base's
``_poll_provider``, Peppol dispatch and Odoo's UBL importer.
"""

from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from .test_ipostar import TARGET, FakeResponse, skip_environment_check

UBL = """<?xml version="1.0" encoding="UTF-8"?>
<%(root)s xmlns="urn:oasis:names:specification:ubl:schema:xsd:%(root)s-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:CustomizationID>urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0</cbc:CustomizationID>
  <cbc:ProfileID>urn:fdc:peppol.eu:2017:poacc:billing:01:1.0</cbc:ProfileID>
  <cbc:ID>%(number)s</cbc:ID>
  <cbc:IssueDate>2026-11-02</cbc:IssueDate>
  <cbc:%(type_tag)s>%(type_code)s</cbc:%(type_tag)s>
  <cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty><cac:Party>
    <cbc:EndpointID schemeID="0245">%(sender)s</cbc:EndpointID>
    <cac:PartyName><cbc:Name>%(name)s</cbc:Name></cac:PartyName>
    <cac:PostalAddress><cbc:CityName>Bratislava</cbc:CityName>
      <cac:Country><cbc:IdentificationCode>SK</cbc:IdentificationCode></cac:Country></cac:PostalAddress>
    <cac:PartyTaxScheme><cbc:CompanyID>SK%(sender)s</cbc:CompanyID><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>
    <cac:PartyLegalEntity><cbc:RegistrationName>%(name)s</cbc:RegistrationName></cac:PartyLegalEntity>
  </cac:Party></cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty><cac:Party>
    <cbc:EndpointID schemeID="0245">2121891860</cbc:EndpointID>
    <cac:PartyLegalEntity><cbc:RegistrationName>rimedo</cbc:RegistrationName></cac:PartyLegalEntity>
  </cac:Party></cac:AccountingCustomerParty>
  <cac:TaxTotal>
    <cbc:TaxAmount currencyID="EUR">23.00</cbc:TaxAmount>
    <cac:TaxSubtotal>
      <cbc:TaxableAmount currencyID="EUR">100.00</cbc:TaxableAmount>
      <cbc:TaxAmount currencyID="EUR">23.00</cbc:TaxAmount>
      <cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>23.0</cbc:Percent><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory>
    </cac:TaxSubtotal>
  </cac:TaxTotal>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="EUR">100.00</cbc:LineExtensionAmount>
    <cbc:TaxExclusiveAmount currencyID="EUR">100.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="EUR">123.00</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="EUR">123.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <cac:%(line_tag)s>
    <cbc:ID>1</cbc:ID>
    <cbc:%(qty_tag)s unitCode="C62">1</cbc:%(qty_tag)s>
    <cbc:LineExtensionAmount currencyID="EUR">100.00</cbc:LineExtensionAmount>
    <cac:Item><cbc:Name>Služba</cbc:Name>
      <cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>23.0</cbc:Percent><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory>
    </cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="EUR">100.00</cbc:PriceAmount></cac:Price>
  </cac:%(line_tag)s>
</%(root)s>
"""

SUPPLIER_A = ("2020000004", "Dodávateľ A s.r.o.")
SUPPLIER_B = ("2020000015", "Dodávateľ B s.r.o.")


def ubl(number, supplier, kind="Invoice"):
    credit = kind == "CreditNote"
    return UBL % {
        "root": kind, "number": number, "sender": supplier[0], "name": supplier[1],
        "type_tag": "CreditNoteTypeCode" if credit else "InvoiceTypeCode",
        "type_code": "381" if credit else "380",
        "line_tag": "CreditNoteLine" if credit else "InvoiceLine",
        "qty_tag": "CreditedQuantity" if credit else "InvoicedQuantity",
    }


@tagged("post_install", "-at_install")
class TestInboundDedup(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ICP = cls.env["ir.config_parameter"].sudo()
        ICP.set_param("ipostar.sandbox.api_key", "ipk_test")
        ICP.set_param("ipostar.inbound.pdf_preview", "never")
        ICP.set_param("ipostar.inbound.last_success", False)
        cls.env.company.partner_id.write({"peppol_eas": "0245", "peppol_endpoint": "2121891860"})
        for endpoint, name in (SUPPLIER_A, SUPPLIER_B):
            cls.env["res.partner"].create({
                "name": name, "is_company": True, "peppol_eas": "0245",
                "peppol_endpoint": endpoint,
            })
        cls.Message = cls.env["edi.message"].sudo()

    def setUp(self):
        super().setUp()
        skip_environment_check(self)
        # The Peppol importer commits per document in production; a test
        # cursor cannot, and the rows are the same either way.
        self.patch(self.env.cr, "commit", lambda: None)

    def _poll(self, docs):
        """Poll an inbox holding ``docs`` = {iPoštár id: UBL}."""
        def fake(method, url, **kw):
            path = url.split("/api/v1", 1)[1]
            if path == "/inbox":
                return FakeResponse(200, {"documents": [{"id": k} for k in docs]})
            doc_id = path.split("/")[2]
            return FakeResponse(200, content=docs[doc_id].encode())

        with patch(TARGET, side_effect=fake):
            self.Message._get_messages("ipostar")

    def _inbound(self):
        return self.Message.search([("provider", "=", "ipostar"), ("direction", "=", "in")],
                                   order="id")

    def test_same_number_from_two_suppliers_gives_two_bills(self):
        self._poll({"10": ubl("FA-2026-001", SUPPLIER_A),
                    "11": ubl("FA-2026-001", SUPPLIER_B)})
        messages = self._inbound()
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages.mapped("state"), ["done", "done"], messages.mapped("error_message"))
        bills = messages.peppol_move_id
        self.assertEqual(len(bills), 2)
        self.assertEqual(set(bills.mapped("state")), {"draft"})
        self.assertEqual(set(bills.mapped("ref")), {"FA-2026-001"})
        self.assertEqual(set(messages.mapped("sender_gln")), {SUPPLIER_A[0], SUPPLIER_B[0]})

    def test_a_real_duplicate_gives_one_bill_and_says_why(self):
        self._poll({"10": ubl("FA-2026-001", SUPPLIER_A)})
        # The supplier sends the same invoice again: a new iPoštár id.
        self._poll({"12": ubl("FA-2026-001", SUPPLIER_A)})
        first, copy = self._inbound()
        self.assertEqual(first.state, "done")
        self.assertEqual(copy.state, "error")
        self.assertEqual(copy.provider_interchange_id, "12")
        self.assertIn("Duplicate", copy.error_message)
        self.assertIn("FA-2026-001", copy.error_message)
        self.assertIn(SUPPLIER_A[0], copy.error_message)
        self.assertFalse(copy.peppol_move_id)
        self.assertEqual(len(self._inbound().peppol_move_id), 1)
        # Stored, so the poll counts as complete and the mark moves on.
        self.assertIn("OK", self.env["ir.config_parameter"].sudo().get_param(
            "ipostar.inbound.last_result"))

    def test_a_credit_note_with_an_invoice_number_is_not_a_duplicate(self):
        self._poll({"10": ubl("2026-001", SUPPLIER_A),
                    "11": ubl("2026-001", SUPPLIER_A, kind="CreditNote")})
        self.assertEqual(self._inbound().mapped("state"), ["done", "done"])
        self.assertEqual(len(self._inbound().peppol_move_id), 2)
