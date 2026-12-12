# Copyright Data Dance s.r.o.
# Copyright 2026 rimedo s.r.o (backport to 16.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import api, fields, models
from odoo.fields import Command


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    is_advance_tracking = fields.Boolean(string="Advance Tracking Line", default=False, copy=False)
    advance_source_order_id = fields.Many2one(
        "sale.order", string="Advance Source Order", ondelete="set null", copy=False, index=True)
    advance_tracking_amount = fields.Monetary(
        string="Advance Amount",
        compute="_compute_advance_tracking_amount",
        currency_field="currency_id",
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("is_advance_tracking"):
                vals["discount"] = 0.0
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("is_advance_tracking") or (
                "discount" in vals and any(self.mapped("is_advance_tracking"))):
            vals = dict(vals, discount=0.0)
        return super().write(vals)

    def unlink(self):
        """Keep the lines saying what a confirmed advance is for.

        Core deletes a down-payment order line together with the only draft
        invoice that uses it. A lump-sum advance line is a down-payment line
        too, and a standalone advance is deducted through it: deleting that
        draft final invoice must not empty the advance."""
        protected = self.filtered(
            lambda l: l.order_id.is_advance_invoice and l.is_downpayment
            and not l.display_type and l.product_uom_qty
            and l.order_id.state in ("sale", "done"))
        return super(SaleOrderLine, self - protected).unlink() if self - protected else True

    def _check_line_unlink(self):
        """A tracking line that no invoice has deducted yet goes with its
        advance, on a confirmed order as well."""
        return super()._check_line_unlink().filtered(
            lambda l: not (l.is_advance_tracking and not l.invoice_lines))

    @api.depends("is_advance_tracking", "price_unit")
    def _compute_advance_tracking_amount(self):
        for line in self:
            line.advance_tracking_amount = line.price_unit if line.is_advance_tracking else 0.0

    @api.depends(
        "advance_source_order_id.advance_invoice_paid_date",
        "advance_source_order_id.state",
        "is_advance_tracking",
    )
    def _compute_qty_to_invoice(self):
        """A tracking line is a deduction: once its advance is paid it waits
        to be taken off the final invoice (quantity -1), exactly once."""
        super()._compute_qty_to_invoice()
        for line in self.filtered("is_advance_tracking"):
            advance = line.advance_source_order_id
            if (line.state in ("sale", "done") and not line.display_type and advance
                    and advance.state != "cancel"
                    and advance.advance_invoice_paid_date and line.qty_invoiced >= 0):
                line.qty_to_invoice = -1.0
            else:
                line.qty_to_invoice = 0.0

    @api.depends("is_advance_tracking")
    def _compute_invoice_status(self):
        """A tracking line never decides whether its order is to be invoiced:
        a paid advance is deducted when the order's own lines are invoiced,
        it does not make the order invoiceable by itself."""
        super()._compute_invoice_status()
        for line in self.filtered(lambda l: l.is_advance_tracking and not l.display_type):
            line.invoice_status = "invoiced" if line.state in ("sale", "done") else "no"

    def _prepare_invoice_line(self, **optional_values):
        res = super()._prepare_invoice_line(**optional_values)
        self.ensure_one()
        advance = self.advance_source_order_id
        if not self.is_advance_tracking or not advance:
            return res
        components = advance._advance_deduction_components()
        if not components:
            res.update({"price_unit": 0.0, "tax_ids": [Command.clear()]})
            return res
        first = components[0]
        res.update({
            "price_unit": first["amount"],
            "tax_ids": [Command.set(first["taxes"].ids)],
            "discount": 0.0,
        })
        if first["account"]:
            res["account_id"] = first["account"].id
        return res
