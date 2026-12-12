# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import AdvanceInvoiceCommon


@tagged("post_install", "-at_install")
class TestAdvanceFlow(AdvanceInvoiceCommon):

    def test_01_full_flow(self):
        """Advance, payment, tax document, final invoice."""
        order = self._order()
        advance = self._advance(order, "percentage", amount=50.0)
        self.assertTrue(advance.is_advance_invoice)
        self.assertNotEqual(advance.name, order.name)
        self.assertFalse(advance.name.startswith("S"), "numbered by its own sequence")
        self.assertEqual(advance._advance_own_lines().tax_id, self.tax)
        self.assertAlmostEqual(advance.amount_total, 500.0 * (1 + self.rate))
        self.assertEqual(advance.advance_invoice_parent_order_id, order)
        self.assertEqual(advance.state, "draft")
        self.assertAlmostEqual(advance.amount_untaxed, 500.0)
        self.assertEqual(advance.advance_invoice_payment_status, "none")
        self.assertEqual(advance.advance_invoice_accounting_status, "nothing_to_account")
        tracking = order.order_line.filtered(lambda l: l.is_advance_tracking and not l.display_type)
        self.assertEqual(len(tracking), 1)
        self.assertEqual(tracking.qty_to_invoice, 0.0)
        self.assertAlmostEqual(order.amount_untaxed, 1000.0, msg="the advance does not change the order total")
        self.assertEqual(order.advance_invoice_count, 1)

        payment = self._pay(advance, date="2026-03-10")
        self.assertEqual(payment.state, "posted")
        self.assertEqual(payment.destination_account_id, self.clearing)
        self.assertEqual(advance.state, "sale")
        self.assertEqual(advance.advance_invoice_paid_date, fields.Date.to_date("2026-03-10"))
        self.assertEqual(advance.advance_invoice_payment_status, "paid_fully")
        self.assertEqual(advance.advance_invoice_accounting_status, "waiting")
        sk = (self.company.account_fiscal_country_id.code or self.company.country_id.code) == "SK"
        self.assertEqual(
            advance.advance_invoice_accounting_date_due,
            fields.Date.to_date("2026-03-31" if sk else "2026-03-25"))
        self.assertEqual(advance.invoice_status, "no")
        self.assertFalse(advance.show_manual_transfer_link)
        self.assertEqual(tracking.qty_to_invoice, -1.0)

        document = self._tax_document(advance, post=False)
        self.assertEqual(len(document), 1)
        self.assertEqual(document.journal_id, self.journal)
        self.assertTrue(document.is_advance_invoice_tax_document)
        self.assertAlmostEqual(document.amount_total, advance.amount_total)
        self.assertEqual(document.invoice_line_ids.filtered(
            lambda l: l.display_type == "product").account_id, self.net_account)
        self.assertEqual(document.line_ids.filtered(
            lambda l: l.display_type == "payment_term").account_id, self.clearing)
        with self.assertRaises(UserError):
            advance.action_create_invoice_direct_for_advance()
        document.action_post()
        self.assertEqual(document.line_ids.filtered(
            lambda l: l.display_type == "payment_term").account_id, self.clearing)
        self.assertIn(document.payment_state, ("paid", "in_payment"))
        self.assertEqual(advance.advance_invoice_accounting_status, "accounted")
        self.assertEqual(advance.invoice_status, "invoiced")
        self.assertIn(document.name, tracking.name)

        invoice = self._final_invoice(order, post=False)
        self.assertEqual(invoice.move_type, "out_invoice")
        self.assertFalse(invoice.is_advance_invoice_tax_document)
        deduction = invoice.invoice_line_ids.filtered(lambda l: l.quantity < 0)
        self.assertEqual(len(deduction), 1)
        self.assertAlmostEqual(deduction.price_unit, 500.0)
        self.assertEqual(deduction.account_id, self.net_account)
        self.assertEqual(deduction.tax_ids, self.tax)
        self.assertAlmostEqual(invoice.amount_untaxed, 500.0)
        self.assertAlmostEqual(invoice.amount_total, 500.0 * (1 + self.rate))
        self.assertEqual(invoice._advance_deducted_tax_documents(), document)
        invoice.action_post()
        self.assertEqual(tracking.qty_to_invoice, 0.0)
        self.assertEqual(order.invoice_status, "invoiced")
        # the received advance is back to zero on its account
        balance = sum(self.env["account.move.line"].search([
            ("account_id", "=", self.net_account.id), ("parent_state", "=", "posted"),
            ("move_id", "in", (document | invoice).ids)]).mapped("balance"))
        self.assertAlmostEqual(balance, 0.0)

    def test_01b_taxes_do_not_depend_on_the_shared_product(self):
        """The Advance product is shared by all companies and carries the
        default tax of only one of them."""
        product = self.env["sale.order"]._get_advance_product()
        product.sudo().taxes_id = [(5, 0, 0)]
        order = self._order(self.product_low)
        advance = self._advance(order, "percentage", amount=50.0)
        self.assertEqual(advance._advance_own_lines().tax_id, self.tax_low)
        mixed = self._order(self.product | self.product_low)
        advance = self._advance(mixed, "fixed", fixed_amount=100.0)
        self.assertEqual(advance._advance_own_lines().tax_id, self.company.account_sale_tax_id)

    def test_02_partial_payment_two_documents(self):
        order = self._order()
        advance = self._advance(order, "fixed", fixed_amount=400.0)
        total = advance.amount_total
        self._pay(advance, amount=100.0, date="2026-03-10")
        self.assertEqual(advance.advance_invoice_payment_status, "paid_partially")
        first = self._tax_document(advance)
        self.assertAlmostEqual(first.amount_total, 100.0)
        self.assertEqual(advance.advance_invoice_accounting_status, "accounted")
        self.assertTrue(advance.show_manual_transfer_link)
        self._pay(advance, amount=total - 100.0, date="2026-03-20")
        self.assertEqual(advance.advance_invoice_payment_status, "paid_fully")
        self.assertEqual(advance.advance_invoice_accounting_status, "waiting")
        second = self._tax_document(advance)
        self.assertAlmostEqual(second.amount_total, total - 100.0)
        self.assertEqual(advance.advance_invoice_accounting_status, "accounted")
        invoice = self._final_invoice(order)
        self.assertAlmostEqual(invoice.amount_total, order.amount_total - total, places=2)

    def test_03_final_invoice_before_tax_document(self):
        """Received but not documented: deducted gross, without VAT."""
        order = self._order()
        advance = self._advance(order, "fixed", fixed_amount=400.0)
        self._pay(advance)
        invoice = self._final_invoice(order, post=False)
        deduction = invoice.invoice_line_ids.filtered(lambda l: l.quantity < 0)
        self.assertFalse(deduction.tax_ids)
        self.assertAlmostEqual(deduction.price_unit, advance.amount_total)
        self.assertAlmostEqual(invoice.amount_total, order.amount_total - advance.amount_total)

    def test_04_unpaid_advance_is_not_deducted(self):
        order = self._order()
        self._advance(order, "percentage", amount=30.0)
        invoice = self._final_invoice(order, post=False)
        self.assertFalse(invoice.invoice_line_ids.filtered(lambda l: l.quantity < 0))
        self.assertFalse(invoice.invoice_line_ids.filtered(
            lambda l: l.display_type == "line_section"), "no empty advance section")
        self.assertAlmostEqual(invoice.amount_total, order.amount_total)

    def test_05_itemised_two_rates(self):
        order = self._order(self.product | self.product_low)
        advance = self._advance(order, "full", include_items=True)
        self.assertAlmostEqual(advance.amount_total, order.amount_total)
        self._pay(advance)
        document = self._tax_document(advance)
        self.assertAlmostEqual(document.amount_total, order.amount_total, places=2)
        self.assertEqual(
            set(document.invoice_line_ids.filtered(lambda l: l.display_type == "product").tax_ids.ids),
            set((self.tax | self.tax_low).ids))
        invoice = self._final_invoice(order, post=False)
        deductions = invoice.invoice_line_ids.filtered(lambda l: l.quantity < 0)
        self.assertEqual(len(deductions), 2)
        self.assertAlmostEqual(invoice.amount_total, 0.0, places=2)

    def test_05b_full_advance_keeps_each_rate(self):
        order = self._order(self.product | self.product_low)
        advance = self._advance(order, "full")
        self.assertAlmostEqual(advance.amount_total, order.amount_total)
        self.assertEqual(advance._advance_own_lines().tax_id, self.tax | self.tax_low)

    def test_06_advance_is_not_invoiced_the_standard_way(self):
        order = self._order()
        advance = self._advance(order, "full")
        self._pay(advance)
        with self.assertRaises(UserError):
            advance._create_invoices()
        # in a batch it is skipped, the order is invoiced
        invoices = (order | advance)._create_invoices(final=True)
        self.assertEqual(invoices.invoice_line_ids.sale_line_ids.order_id, order)

    def test_07_draft_document_deleted_keeps_the_advance(self):
        order = self._order()
        advance = self._advance(order, "full")
        lines = advance._advance_own_lines()
        self._pay(advance)
        document = self._tax_document(advance, post=False)
        document.unlink()
        self.assertEqual(advance._advance_own_lines(), lines)
        self.assertFalse(advance.order_line.filtered(
            lambda l: l.is_downpayment and not l.display_type and not l.product_uom_qty))
        self.assertEqual(advance.advance_invoice_accounting_status, "waiting")
        self._tax_document(advance)
        self.assertEqual(advance.advance_invoice_accounting_status, "accounted")

    def test_08_copy_and_cancel(self):
        order = self._order()
        advance = self._advance(order, "percentage", amount=10.0)
        duplicate = order.copy()
        self.assertFalse(duplicate.order_line.filtered("is_advance_tracking"))
        self.assertFalse(duplicate.advance_invoice_ids)
        advance._action_cancel()
        self.assertEqual(advance.advance_invoice_payment_status, "cancelled")
        tracking = order.order_line.filtered(lambda l: l.is_advance_tracking and not l.display_type)
        self.assertEqual(tracking.qty_to_invoice, 0.0)
        advance.unlink()
        self.assertFalse(order.order_line.filtered("is_advance_tracking"))

    def test_09_orders_without_advances_are_untouched(self):
        order = self._order()
        self.assertEqual(order.invoice_status, "to invoice")
        self.assertFalse(order.is_advance_invoice)
        self.assertTrue(order.name.startswith("S"))
        invoice = self._final_invoice(order)
        self.assertAlmostEqual(invoice.amount_total, order.amount_total)
        self.assertEqual(order.invoice_status, "invoiced")
        # the core down payment keeps working next to the advances, unless a
        # customization turns those options into advance invoices
        methods = dict(self.env["sale.advance.payment.inv"]._fields["advance_payment_method"].selection)
        if "advance_full" in methods:
            return
        other = self._order()
        wizard = self.env["sale.advance.payment.inv"].with_context(
            active_model="sale.order", active_ids=other.ids, active_id=other.id
        ).create({"advance_payment_method": "percentage", "amount": 20.0})
        wizard.create_invoices()
        down = other.invoice_ids
        self.assertEqual(len(down), 1)
        self.assertFalse(down.is_advance_invoice_tax_document)
        self.assertNotEqual(down.journal_id, self.journal)

    def test_10_standalone_advance_linked_to_an_invoice(self):
        advance = self.env["sale.order"].with_context(default_is_advance_invoice=True).create({
            "partner_id": self.customer.id,
            "order_line": [(0, 0, {
                "product_id": self.env["sale.order"]._get_advance_product().id,
                "name": "Advance", "product_uom_qty": 1.0, "price_unit": 300.0,
                "tax_id": [(6, 0, self.tax.ids)], "is_downpayment": True})],
        })
        self.assertFalse(advance.name.startswith("S"))
        self._pay(advance)
        document = self._tax_document(advance)
        invoice = self.init_invoice("out_invoice", partner=self.customer, products=self.product)
        wizard = self.env["account.move.link.advance.invoice.wizard"].with_context(
            active_model="account.move", active_id=invoice.id).create({})
        self.assertIn(advance, wizard.available_advance_invoice_ids)
        wizard.advance_invoice_ids = advance
        wizard.action_link_advance_invoices()
        deduction = invoice.invoice_line_ids.filtered(lambda l: l.quantity < 0)
        self.assertAlmostEqual(deduction.price_unit, 300.0)
        self.assertEqual(deduction.account_id, self.net_account)
        self.assertEqual(invoice._advance_deducted_tax_documents(), document)
        self.assertFalse(invoice.is_advance_invoice_tax_document)
        lines = advance._advance_own_lines()
        invoice.unlink()
        self.assertEqual(advance._advance_own_lines(), lines, "the advance keeps its line")

    def test_11_link_manual_transfer(self):
        order = self._order()
        advance = self._advance(order, "fixed", fixed_amount=100.0)
        payment = self.env["account.payment"].create({
            "payment_type": "inbound", "partner_type": "customer",
            "partner_id": self.customer.id, "amount": advance.amount_total,
            "date": "2026-04-02", "journal_id": self.bank_journal.id})
        payment.action_post()
        wizard = self.env["sale.order.manual.transfer.link.wizard"].with_context(
            active_model="sale.order", active_id=advance.id).create({"payment_id": payment.id})
        wizard.action_link_manual_transfer()
        self.assertEqual(advance.state, "sale")
        self.assertEqual(advance.advance_invoice_paid_date, fields.Date.to_date("2026-04-02"))
        self.assertTrue(advance.advance_clearing_transfer_ids)
        document = self._tax_document(advance)
        self.assertIn(document.payment_state, ("paid", "in_payment"))
