# Copyright Data Dance s.r.o.
# Copyright 2026 rimedo s.r.o (backport to 16.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    amount_tax = fields.Monetary(
        string="Tax", compute="_compute_amount_tax", currency_field="currency_id")

    @api.depends("price_subtotal", "price_total")
    def _compute_amount_tax(self):
        for line in self:
            line.amount_tax = line.price_total - line.price_subtotal


class AccountMove(models.Model):
    _inherit = "account.move"

    is_advance_invoice_tax_document = fields.Boolean(
        string="Advance Tax Document",
        compute="_compute_is_advance_invoice_tax_document",
        search="_search_is_advance_invoice_tax_document",
    )

    @api.depends("move_type", "invoice_line_ids.sale_line_ids.order_id.is_advance_invoice")
    def _compute_is_advance_invoice_tax_document(self):
        for move in self:
            move.is_advance_invoice_tax_document = bool(
                move.move_type == "out_invoice"
                and move.invoice_line_ids.filtered(lambda l: l.quantity > 0).sale_line_ids.order_id.filtered(
                    "is_advance_invoice"))

    def _search_is_advance_invoice_tax_document(self, operator, value):
        if operator not in ("=", "!="):
            raise UserError(_("Unsupported search on the advance tax document flag."))
        positive = (operator == "=") == bool(value)
        self.env.cr.execute("""
            SELECT DISTINCT aml.move_id
              FROM account_move_line aml
              JOIN account_move am ON am.id = aml.move_id
              JOIN sale_order_line_invoice_rel rel ON rel.invoice_line_id = aml.id
              JOIN sale_order_line sol ON sol.id = rel.order_line_id
              JOIN sale_order so ON so.id = sol.order_id
             WHERE so.is_advance_invoice AND am.move_type = 'out_invoice' AND aml.quantity > 0
        """)
        ids = [row[0] for row in self.env.cr.fetchall()]
        return [("id", "in" if positive else "not in", ids)]

    def _advance_tax_document_orders(self):
        """The advance invoices this move is the tax document of."""
        return self.invoice_line_ids.filtered(
            lambda l: l.quantity > 0).sale_line_ids.order_id.filtered("is_advance_invoice")

    def _advance_deducted_tax_documents(self):
        """The posted tax documents of the advances this invoice deducts."""
        self.ensure_one()
        advances = self.invoice_line_ids.sale_line_ids.filtered(
            "is_advance_tracking").advance_source_order_id
        # standalone advances are deducted through their own lines
        advances |= self.invoice_line_ids.filtered(
            lambda l: l.quantity < 0).sale_line_ids.order_id.filtered("is_advance_invoice")
        return advances.invoice_ids.filtered(
            lambda m: m.move_type == "out_invoice" and m.state == "posted" and m != self
            and m.is_advance_invoice_tax_document)

    @api.constrains("journal_id", "move_type")
    def _check_journal_move_type(self):
        if not self.env.context.get("allow_advance_invoice_journal_mismatch"):
            return super()._check_journal_move_type()
        allowed = self.filtered(
            lambda move: move.is_sale_document(include_receipts=True)
            and move.journal_id == move.company_id.advance_invoice_journal_id)
        if self - allowed:
            return super(AccountMove, self - allowed)._check_journal_move_type()
        return None

    def action_open_link_advance_invoices_wizard(self):
        self.ensure_one()
        if self.move_type != "out_invoice":
            raise UserError(_("This action is only available for customer invoices."))
        if self.state != "draft":
            raise UserError(_("You can only link advance invoices on a draft invoice."))
        action = self.env["ir.actions.actions"]._for_xml_id(
            "sale_order_advance_invoice.action_account_move_link_advance_invoice_wizard")
        action["context"] = dict(self.env.context, active_model="account.move", active_id=self.id)
        return action

    def _sync_advance_tracking_for_sale_orders(self):
        for move in self.filtered(lambda m: m.move_type == "out_invoice"):
            for advance in move.invoice_line_ids.sale_line_ids.order_id.filtered("is_advance_invoice"):
                parent = advance.advance_invoice_parent_order_id
                if parent:
                    parent._sync_advance_tracking_line_from_advance(advance)

    def _reconcile_advance_clearing_lines(self):
        """Match the tax document's clearing-account leg against the advance
        payments' legs on the same account, so it nets to zero per advance."""
        for move in self.filtered(
                lambda m: m.is_advance_invoice_tax_document and m.state == "posted"):
            clearing = move.company_id.advance_received_account_id
            if not clearing or not clearing.reconcile:
                continue
            doc_lines = move.line_ids.filtered(
                lambda l: l.account_id == clearing and not l.reconciled)
            if not doc_lines:
                continue
            orders = move._advance_tax_document_orders().sudo()
            pay_moves = orders.transaction_ids.payment_id.move_id | orders.advance_clearing_transfer_ids
            pay_lines = pay_moves.line_ids.filtered(
                lambda l: l.account_id == clearing and not l.reconciled
                and l.parent_state == "posted")
            if pay_lines:
                (doc_lines | pay_lines).reconcile()

    def action_post(self):
        res = super().action_post()
        self._sync_advance_tracking_for_sale_orders()
        self._reconcile_advance_clearing_lines()
        return res

    def button_draft(self):
        res = super().button_draft()
        self._sync_advance_tracking_for_sale_orders()
        return res

    def button_cancel(self):
        res = super().button_cancel()
        self._sync_advance_tracking_for_sale_orders()
        return res
