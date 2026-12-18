# -*- coding: utf-8 -*-
"""One text per invoice line: PDF label = Peppol UBL item = Factur-X item,
and a received credit note linked to the invoice it corrects."""

from lxml import etree

from odoo import Command
from odoo.tests import Form, tagged
from odoo.addons.l10n_account_edi_ubl_cii_tests.tests.common import TestUBLCommon

NS = {
    'cbc': "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    'cac': "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    'ram': "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
}


@tagged('post_install', '-at_install')
class TestLineText(TestUBLCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref('base.EUR').active = True
        sk = cls.env.ref('base.sk')
        cls.seller = cls.env['res.partner'].create({
            'name': "SK Seller s.r.o.", 'country_id': sk.id, 'vat': "SK2020000004"})
        cls.buyer = cls.env['res.partner'].create({
            'name': "SK Buyer a.s.", 'country_id': sk.id, 'vat': "SK2020000015"})
        cls.product = cls.env['product.product'].create({
            'name': "Programovanie FX",
            'default_code': "PFX",
            'description_sale': "Hodinová sadzba",
        })

    def _invoice(self, label=None):
        line = {
            'product_id': self.product.id,
            'quantity': 1,
            'price_unit': 100.0,
            'tax_ids': [Command.set(self.company_data['default_tax_sale'].ids)],
        }
        if label is not None:
            line['name'] = label
        return self._generate_move(
            self.seller, self.buyer, send=False, move_type='out_invoice',
            invoice_line_ids=[line])

    def _ubl_item(self, invoice):
        tree = etree.fromstring(self.env['account.edi.xml.ubl_sk']._export_invoice(invoice)[0])
        item = tree.find('.//cac:InvoiceLine/cac:Item', NS)
        return item.findtext('cbc:Name', namespaces=NS), item.findtext('cbc:Description', namespaces=NS)

    def _cii_item(self, invoice):
        tree = etree.fromstring(self.env['account.edi.xml.cii']._export_invoice(invoice)[0])
        product = tree.find('.//ram:SpecifiedTradeProduct', NS)
        return product.findtext('ram:Name', namespaces=NS), product.findtext('ram:Description', namespaces=NS)

    def _line(self, invoice):
        return invoice.invoice_line_ids[0]

    def test_line_shows_the_sales_description_and_sends_it_1_to_1(self):
        invoice = self._invoice()
        self.assertEqual(self._line(invoice).name, "Hodinová sadzba")
        self.assertEqual(self._ubl_item(invoice), ("Hodinová sadzba", "Hodinová sadzba"))
        self.assertEqual(self._cii_item(invoice), ("Hodinová sadzba", "Hodinová sadzba"))

    def test_product_without_description_shows_its_name_without_code(self):
        self.product.description_sale = False
        invoice = self._invoice()
        self.assertEqual(self._line(invoice).name, "Programovanie FX")
        self.assertEqual(self._ubl_item(invoice), ("Programovanie FX", "Programovanie FX"))

    def test_rewritten_text_is_sent_as_typed(self):
        invoice = self._invoice("Vývoj modulu podľa objednávky 12\nNovember 2026")
        text = "Vývoj modulu podľa objednávky 12\nNovember 2026"
        self.assertEqual(self._line(invoice).name, text)
        self.assertEqual(self._ubl_item(invoice), (text, text))
        self.assertEqual(self._cii_item(invoice), (text, text))

    def test_rewritten_text_survives_a_later_reference(self):
        """Filling in a reference computes the line texts again."""
        invoice = self._invoice()
        invoice.button_draft()
        line = self._line(invoice)
        line.name = "Vývoj podľa objednávky 12"
        invoice.ref = "PO-77"
        self.assertEqual(line.name, "Vývoj podľa objednávky 12")
        invoice.action_post()
        invoice.payment_reference = "2026000101"
        self.assertEqual(line.name, "Vývoj podľa objednávky 12")

    def test_default_text_follows_the_product(self):
        invoice = self._invoice()
        invoice.button_draft()
        line = self._line(invoice)
        invoice.ref = "PO-77"
        self.assertEqual(line.name, "Hodinová sadzba")
        other = self.env['product.product'].create({
            'name': "Školenie", 'default_code': "SK1"})
        with Form(invoice) as form, form.invoice_line_ids.edit(0) as line_form:
            line_form.product_id = other
        self.assertEqual(line.name, "Školenie")

    def test_company_outside_slovakia_keeps_odoo_s_text(self):
        invoice = self._invoice()
        self.env.company.country_id = self.env.ref('base.cz')
        line = self._line(invoice)
        self.assertTrue(line._l10n_sk_product_in_text())

    def test_product_name_in_line_text_is_odoo_standard(self):
        self.env.company.l10n_sk_line_text_product_name = True
        invoice = self._invoice()
        self.assertEqual(self._line(invoice).name, "[PFX] Programovanie FX\nHodinová sadzba")
        self.assertEqual(
            self._ubl_item(invoice),
            ("Programovanie FX", "[PFX] Programovanie FX\nHodinová sadzba"))
        self.assertEqual(
            self._cii_item(invoice),
            ("Programovanie FX", "[PFX] Programovanie FX\nHodinová sadzba"))

    def test_order_text_reaches_the_invoice_without_the_product(self):
        AML = self.env['account.move.line']
        self.env.company.country_id = self.env.ref('base.sk')
        display = self.product.display_name  # "[PFX] Programovanie FX"
        # Odoo's default order text: the description only.
        self.assertEqual(
            AML._get_journal_items_full_name("%s\nHodinová sadzba" % display, display),
            "Hodinová sadzba")
        # Order line with the product only: its name, no code.
        self.assertEqual(AML._get_journal_items_full_name(display, display), "Programovanie FX")
        # Rewritten text: as typed, no product put in front.
        self.assertEqual(AML._get_journal_items_full_name("Iba môj text", display), "Iba môj text")
        self.assertEqual(
            AML._get_journal_items_full_name("%s\nIba môj text" % display, display),
            "Iba môj text")
        self.env.company.l10n_sk_line_text_product_name = True
        self.assertEqual(
            AML._get_journal_items_full_name("Iba môj text", display),
            "%s\nIba môj text" % display)


@tagged('post_install', '-at_install')
class TestCreditNoteLink(TestUBLCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref('base.EUR').active = True
        cls.supplier = cls.env['res.partner'].create({
            'name': "SK Dodavatel s.r.o.", 'is_company': True, 'vat': "SK2020000004",
            'country_id': cls.env.ref('base.sk').id})

    def _ubl(self, credit_note, number, reference=None):
        root, type_tag, line_tag, qty_tag = (
            ("CreditNote", "CreditNoteTypeCode", "CreditNoteLine", "CreditedQuantity")
            if credit_note else
            ("Invoice", "InvoiceTypeCode", "InvoiceLine", "InvoicedQuantity"))
        billing = (
            "<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>%s</cbc:ID>"
            "<cbc:IssueDate>2026-11-02</cbc:IssueDate></cac:InvoiceDocumentReference>"
            "</cac:BillingReference>" % reference) if reference else ""
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<{root} xmlns="urn:oasis:names:specification:ubl:schema:xsd:{root}-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
 <cbc:CustomizationID>urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0</cbc:CustomizationID>
 <cbc:ProfileID>urn:fdc:peppol.eu:2017:poacc:billing:01:1.0</cbc:ProfileID>
 <cbc:ID>{number}</cbc:ID><cbc:IssueDate>2026-11-03</cbc:IssueDate>
 <cbc:{type_tag}>{"381" if credit_note else "380"}</cbc:{type_tag}><cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>
 {billing}
 <cac:AccountingSupplierParty><cac:Party>
  <cac:PostalAddress><cac:Country><cbc:IdentificationCode>SK</cbc:IdentificationCode></cac:Country></cac:PostalAddress>
  <cac:PartyTaxScheme><cbc:CompanyID>SK2020000004</cbc:CompanyID><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>
  <cac:PartyLegalEntity><cbc:RegistrationName>SK Dodavatel s.r.o.</cbc:RegistrationName></cac:PartyLegalEntity>
 </cac:Party></cac:AccountingSupplierParty>
 <cac:AccountingCustomerParty><cac:Party>
  <cac:PartyLegalEntity><cbc:RegistrationName>{self.env.company.name}</cbc:RegistrationName></cac:PartyLegalEntity>
 </cac:Party></cac:AccountingCustomerParty>
 <cac:TaxTotal><cbc:TaxAmount currencyID="EUR">23.00</cbc:TaxAmount></cac:TaxTotal>
 <cac:LegalMonetaryTotal><cbc:LineExtensionAmount currencyID="EUR">100.00</cbc:LineExtensionAmount>
  <cbc:TaxExclusiveAmount currencyID="EUR">100.00</cbc:TaxExclusiveAmount>
  <cbc:TaxInclusiveAmount currencyID="EUR">123.00</cbc:TaxInclusiveAmount>
  <cbc:PayableAmount currencyID="EUR">123.00</cbc:PayableAmount></cac:LegalMonetaryTotal>
 <cac:{line_tag}><cbc:ID>1</cbc:ID><cbc:{qty_tag} unitCode="C62">1</cbc:{qty_tag}>
  <cbc:LineExtensionAmount currencyID="EUR">100.00</cbc:LineExtensionAmount>
  <cac:Item><cbc:Name>Služba</cbc:Name><cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>23</cbc:Percent>
   <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory></cac:Item>
  <cac:Price><cbc:PriceAmount currencyID="EUR">100.00</cbc:PriceAmount></cac:Price></cac:{line_tag}>
</{root}>""".encode()

    def _import(self, xml):
        attachment = self.env['ir.attachment'].create({
            'name': 'doc.xml', 'raw': xml, 'mimetype': 'application/xml'})
        move = self.env['account.move'].create({
            'move_type': 'in_invoice', 'journal_id': self.company_data['default_journal_purchase'].id})
        move._extend_with_attachments(attachment, new=True)
        return move

    def test_credit_note_is_linked_to_the_bill_it_corrects(self):
        bill = self._import(self._ubl(False, "DOD-7"))
        self.assertEqual((bill.move_type, bill.ref, bill.partner_id), ("in_invoice", "DOD-7", self.supplier))
        refund = self._import(self._ubl(True, "DOB-7", reference="DOD-7"))
        self.assertEqual(refund.move_type, "in_refund")
        self.assertEqual(refund.reversed_entry_id, bill)

    def test_credit_note_without_its_bill_stays_unlinked(self):
        refund = self._import(self._ubl(True, "DOB-8", reference="DOD-NONE"))
        self.assertEqual(refund.move_type, "in_refund")
        self.assertFalse(refund.reversed_entry_id)

    def test_another_suppliers_bill_with_the_same_number_is_not_linked(self):
        other = self.env['res.partner'].create({'name': "Iny dodavatel", 'is_company': True})
        self.env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': other.id, 'ref': "DOD-9",
            'invoice_date': '2026-11-02',
            'invoice_line_ids': [Command.create({'name': "x", 'price_unit': 1})]})
        refund = self._import(self._ubl(True, "DOB-9", reference="DOD-9"))
        self.assertFalse(refund.reversed_entry_id)
