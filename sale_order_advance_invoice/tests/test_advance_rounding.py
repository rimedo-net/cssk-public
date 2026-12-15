# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""The tax document for a payment is for exactly that payment.

510.00 at 23 % is 414.63 + 95.36 = 509.99. Left alone, the missing cent keeps
the advance waiting for another tax document, and the final invoice gives back
a different VAT than was declared.
"""

from odoo import Command
from odoo.tests import tagged

from .common import AdvanceInvoiceCommon


@tagged("post_install", "-at_install")
class TestAdvanceRounding(AdvanceInvoiceCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tax_23 = cls.env["account.tax"].create({
            "name": "VAT 23", "amount_type": "percent", "amount": 23.0,
            "type_tax_use": "sale",
        })
        cls.tax_19 = cls.env["account.tax"].create({
            "name": "VAT 19", "amount_type": "percent", "amount": 19.0,
            "type_tax_use": "sale",
        })
        cls.tax_23_included = cls.env["account.tax"].create({
            "name": "VAT 23 included", "amount_type": "percent", "amount": 23.0,
            "type_tax_use": "sale", "price_include_override": "tax_included",
        })

    def _order_of(self, *lines):
        order = self.env["sale.order"].create({
            "partner_id": self.partner.id,
            "order_line": [
                Command.create({
                    "product_id": self.printer.id, "product_uom_qty": 1,
                    "price_unit": price, "tax_id": [Command.set(tax.ids)],
                })
                for price, tax in lines
            ],
        })
        order.action_confirm()
        return order

    def _documented(self, order, *payments):
        self._configure_advance_accounts()
        advance = self._advance(order, include_items=True)
        advance.action_confirm()
        documents = self.env["account.move"]
        for amount in payments:
            self._pay(advance, amount)
            advance.action_create_invoice_direct_for_advance()
            document = advance.invoice_ids.filtered(lambda m: m.state == "draft")
            self.assertAlmostEqual(document.amount_total, amount, places=2)
            document.action_post()
            self.assertAlmostEqual(document.amount_total, amount, places=2)
            self.assertAlmostEqual(sum(document.line_ids.mapped("balance")), 0.0)
            self.assertEqual(advance.advance_invoice_accounting_status, "accounted")
            documents |= document
        return advance, documents

    def test_tax_document_is_for_the_amount_paid(self):
        order = self._order_of((1000.0, self.tax_23))
        _advance, document = self._documented(order, 510.0)
        self.assertAlmostEqual(document.amount_untaxed, 414.63, places=2)
        self.assertAlmostEqual(document.amount_tax, 95.37, places=2)
        self.assertAlmostEqual(
            document.invoice_line_ids.filtered(
                lambda l: l.display_type == "product").price_total,
            510.0, places=2)
        receivable = document.line_ids.filtered(
            lambda l: l.display_type == "payment_term")
        self.assertAlmostEqual(receivable.balance, 510.0, places=2)

    def test_tax_document_at_two_rates(self):
        for amount in (510.0, 0.07, 99.99, 333.34):
            with self.subTest(amount=amount):
                order = self._order_of((1000.0, self.tax_23), (333.33, self.tax_19))
                self._documented(order, amount)

    def test_final_invoice_gives_back_the_declared_vat(self):
        order = self._order_of((1000.0, self.tax_23))
        _advance, document = self._documented(order, 510.0)
        invoice = order._create_invoices(final=True)
        self.assertEqual(
            len(invoice.invoice_line_ids.filtered(lambda l: l.price_subtotal < 0)), 1)
        self.assertAlmostEqual(invoice.amount_tax, 230.0 - document.amount_tax, places=2)
        self.assertAlmostEqual(invoice.amount_total, 720.0, places=2)
        self.assertAlmostEqual(sum(invoice.line_ids.mapped("balance")), 0.0)

    def test_two_payments_add_up_to_the_order(self):
        order = self._order_of((1000.0, self.tax_23))
        _advance, documents = self._documented(order, 510.0, 720.0)
        self.assertAlmostEqual(sum(documents.mapped("amount_untaxed")), 1000.0, places=2)
        self.assertAlmostEqual(sum(documents.mapped("amount_tax")), 230.0, places=2)
        invoice = order._create_invoices(final=True)
        self.assertAlmostEqual(invoice.amount_total, 0.0, places=2)

    def test_tax_included_in_the_price(self):
        order = self._order_of((1230.0, self.tax_23_included))
        self.assertAlmostEqual(order.amount_total, 1230.0, places=2)
        _advance, document = self._documented(order, 615.0)
        self.assertAlmostEqual(document.amount_untaxed, 500.0, places=2)
        invoice = order._create_invoices(final=True)
        self.assertAlmostEqual(invoice.amount_untaxed, 500.0, places=2)
        self.assertAlmostEqual(invoice.amount_total, 615.0, places=2)

    def test_tax_included_in_the_price_to_the_cent(self):
        order = self._order_of((1230.0, self.tax_23_included), (119.0, self.tax_19))
        _advance, document = self._documented(order, 510.0)
        invoice = order._create_invoices(final=True)
        self.assertAlmostEqual(invoice.amount_total, order.amount_total - 510.0, places=2)
        self.assertAlmostEqual(
            invoice.amount_tax, order.amount_tax - document.amount_tax, places=2)

    def test_price_of_included_and_added_taxes(self):
        advance = self._order_of((100.0, self.tax_23))
        taxes = self.tax_23_included | self.tax_19
        price = advance._advance_deduction_price(taxes, 100.0)
        details = taxes.compute_all(price, currency=advance.currency_id)
        self.assertAlmostEqual(details["total_excluded"], 100.0, places=2)
        self.assertAlmostEqual(details["total_included"], 142.0, places=2)

    def test_the_cent_survives_a_reset_to_draft(self):
        order = self._order_of((1000.0, self.tax_23))
        advance, document = self._documented(order, 510.0)
        document.button_draft()
        self.assertAlmostEqual(document.amount_total, 510.0, places=2)
        document.action_post()
        self.assertAlmostEqual(document.amount_total, 510.0, places=2)
        self.assertAlmostEqual(document.amount_tax, 95.37, places=2)
        self.assertAlmostEqual(sum(document.line_ids.mapped("balance")), 0.0)
        self.assertEqual(advance.advance_invoice_accounting_status, "accounted")
        invoice = order._create_invoices(final=True)
        invoice.action_post()
        invoice.button_draft()
        self.assertAlmostEqual(invoice.amount_total, 720.0, places=2)
        invoice.action_post()
        self.assertAlmostEqual(invoice.amount_total, 720.0, places=2)
        self.assertAlmostEqual(invoice.amount_tax, 230.0 - 95.37, places=2)
