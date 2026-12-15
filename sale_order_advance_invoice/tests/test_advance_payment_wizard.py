from odoo import Command
from odoo.tests import Form, tagged

from .common import AdvanceInvoiceCommon


@tagged("post_install", "-at_install")
class TestAdvancePaymentWizard(AdvanceInvoiceCommon):

    def test_payment_method_prefilled(self):
        """Opening the wizard fills the journal AND its payment method.

        Both used to be onchanges, and the one picking the journal ran after
        the one picking the payment method (its trigger field is not in the
        view), so the method stayed empty.
        """
        if not self.env["account.journal"].search_count([
            ("company_id", "=", self.env.company.id), ("type", "=", "bank"),
        ]):
            self.env["account.journal"].create({
                "name": "Bank", "code": "TBNK", "type": "bank",
            })
        advance = self._advance(self._order())
        wizard = Form(self.env["sale.order.manual.payment.wizard"].with_context(
            active_model="sale.order", active_id=advance.id))
        self.assertTrue(wizard.journal_id)
        self.assertTrue(wizard.payment_method_line_id)
        self.assertIn(
            wizard.payment_method_line_id,
            wizard.journal_id._get_available_payment_method_lines("inbound"))

    def test_payment_registered_by_accountant(self):
        """An accountant who is not an administrator registers the payment.

        Payment providers are readable by administrators only; looking the
        transaction's provider up as the user raised an access error.
        """
        if not self.env["account.journal"].search_count([
            ("company_id", "=", self.env.company.id), ("type", "=", "bank"),
        ]):
            self.env["account.journal"].create({
                "name": "Bank", "code": "TBNK", "type": "bank",
            })
        accountant = self.env["res.users"].create({
            "name": "Accountant", "login": "advance_accountant",
            "groups_id": [Command.set([
                self.env.ref("account.group_account_manager").id,
                self.env.ref("sales_team.group_sale_salesman_all_leads").id,
            ])],
        })
        self.assertFalse(accountant.has_group("base.group_system"))
        advance = self._advance(self._order())
        advance.action_confirm()
        journal = self.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1
        )
        wizard = self.env["sale.order.manual.payment.wizard"].with_user(accountant).create({
            "sale_order_id": advance.id,
            "amount": advance.amount_total,
            "journal_id": journal.id,
            "payment_method_line_id": journal._get_available_payment_method_lines(
                "inbound"
            )[:1].id,
        })
        wizard.action_create_payment()
        self.assertTrue(advance.transaction_ids.filtered(lambda tx: tx.payment_id))


@tagged("post_install", "-at_install")
class TestAdvanceProductName(AdvanceInvoiceCommon):

    def test_lazily_created_product_named_from_catalogue(self):
        """The advance product, created on first use, carries the catalogue's
        Slovak name rather than "Advance" (it appears on documents)."""
        self.env["res.lang"]._activate_lang("sk_SK")
        Imd = self.env["ir.model.data"]
        existing = self.env.ref(
            "sale_order_advance_invoice.product_advance_invoice", raise_if_not_found=False)
        if existing:
            # force the creation path: no xmlid, and nothing found by name
            existing.name = "Advance (old)"
            Imd.search([("module", "=", "sale_order_advance_invoice"),
                        ("name", "=", "product_advance_invoice")]).unlink()
        product = self.env["sale.order"]._get_advance_product().product_tmpl_id
        self.assertEqual(product.with_context(lang="en_US").name, "Advance")
        self.assertEqual(product.with_context(lang="sk_SK").name, "Preddavok")

    def test_helper_renames_only_given_languages(self):
        self.env["res.lang"]._activate_lang("sk_SK")
        product = self.env["sale.order"]._get_advance_product().product_tmpl_id
        product.with_context(lang="sk_SK").name = "Advance"
        product._advance_load_name_translations(["sk_SK"])
        self.assertEqual(product.with_context(lang="sk_SK").name, "Preddavok")
        self.assertEqual(product.with_context(lang="en_US").name, "Advance")
