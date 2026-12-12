# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import fields
from odoo.fields import Command
from odoo.tests import Form

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class AdvanceInvoiceCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls, chart_template_ref=None):
        super().setUpClass(chart_template_ref=chart_template_ref)
        cls.company = cls.company_data["company"]
        cls.env.user.groups_id |= (
            cls.env.ref("sales_team.group_sale_manager")
            | cls.env.ref("account.group_account_invoice"))
        Account = cls.env["account.account"]
        cls.clearing = cls.company.advance_received_account_id or Account.create({
            "name": "Advance clearing", "code": "324901",
            "account_type": "asset_receivable", "reconcile": True,
            "company_id": cls.company.id})
        cls.net_account = cls.company.advance_tax_doc_account_id or Account.create({
            "name": "Received advances", "code": "324900",
            "account_type": "liability_current", "company_id": cls.company.id})
        journal = cls.company.advance_invoice_journal_id or cls.company._get_or_create_advance_invoice_journal({})
        cls.company.write({
            "advance_invoice_journal_id": journal.id,
            "advance_received_account_id": cls.clearing.id,
            "advance_tax_doc_account_id": cls.net_account.id,
        })
        cls.journal = journal
        cls.tax = cls.company_data["default_tax_sale"]
        cls.tax_low = cls.tax.copy({"name": "Low rate", "amount": 5.0})
        cls.product = cls.env["product.product"].create({
            "name": "Boiler", "type": "consu", "invoice_policy": "order",
            "list_price": 1000.0, "taxes_id": [Command.set(cls.tax.ids)]})
        cls.product_low = cls.env["product.product"].create({
            "name": "Book", "type": "consu", "invoice_policy": "order",
            "list_price": 200.0, "taxes_id": [Command.set(cls.tax_low.ids)]})
        cls.customer = cls.env["res.partner"].create({"name": "Advance customer"})
        cls.bank_journal = cls.company_data["default_journal_bank"]
        cls.rate = cls.tax.amount / 100.0

    def _order(self, products=None, confirm=True):
        order = self.env["sale.order"].create({
            "partner_id": self.customer.id,
            "order_line": [
                Command.create({"product_id": product.id, "product_uom_qty": 1.0})
                for product in (products or self.product)],
        })
        if confirm:
            order.action_confirm()
        return order

    def _advance(self, order, method="full", **vals):
        wizard = self.env["sale.advance.invoice.wizard"].with_context(active_id=order.id).create(
            dict({"sale_order_id": order.id, "advance_payment_method": method}, **vals))
        return self.env["sale.order"].browse(wizard.create_advance_invoice()["res_id"])

    def _pay(self, advance, amount=None, date=None):
        action = advance.action_register_manual_payment()
        form = Form(self.env["sale.order.manual.payment.wizard"].with_context(**action["context"]))
        if amount is not None:
            form.amount = amount
        form.payment_date = fields.Date.to_date(date or "2026-03-10")
        form.journal_id = self.bank_journal
        wizard = form.save()
        return self.env["account.payment"].browse(wizard.action_create_payment()["res_id"])

    def _tax_document(self, advance, post=True):
        before = advance.invoice_ids
        advance.action_create_invoice_direct_for_advance()
        document = advance.invoice_ids - before
        if post:
            document.action_post()
        return document

    def _final_invoice(self, order, post=True):
        wizard = self.env["sale.advance.payment.inv"].with_context(
            active_model="sale.order", active_ids=order.ids, active_id=order.id
        ).create({"advance_payment_method": "delivered"})
        before = order.invoice_ids
        wizard.create_invoices()
        invoice = order.invoice_ids - before
        if post:
            invoice.action_post()
        return invoice
