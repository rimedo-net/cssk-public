from odoo import _, api, Command, fields, models
from odoo.exceptions import UserError


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    advance_deduction_order_id = fields.Many2one(
        "purchase.order",
        string="Deducted Advance",
        copy=False,
        index="btree_not_null",
    )


class AccountMove(models.Model):
    _inherit = "account.move"

    advance_purchase_order_id = fields.Many2one(
        "purchase.order",
        string="Received Advance Invoice",
        copy=False,
        domain="[('is_advance_invoice', '=', True)]",
        index="btree_not_null",
    )
    is_advance_purchase_tax_document = fields.Boolean(
        compute="_compute_is_advance_purchase_tax_document",
    )

    @api.depends("move_type", "advance_purchase_order_id")
    def _compute_is_advance_purchase_tax_document(self):
        for move in self:
            move.is_advance_purchase_tax_document = (
                move.move_type == "in_invoice"
                and bool(move.advance_purchase_order_id)
            )

    def _purchase_advance_add_rounding(self, lines, delta):
        """Add a rounding difference of ``delta`` to the document.

        A net rounded to the cent times its rate does not always give back the
        gross it came from: 510.00 at 23 % is 414.63 + 95.36 = 509.99. The
        missing cent belongs to the VAT, which is where core puts it on a
        down payment invoice (``sale.advance.payment.inv._create_invoices``).

        :param lines: the product lines the difference comes from
        :param delta: the amount to add to their ``price_total``, signed as it
            is there. More than rounding can explain is left alone.
        """
        self.ensure_one()
        currency = self.currency_id
        if not lines or currency.is_zero(delta):
            return
        limit = currency.rounding * 2 * (len(lines) + len(lines.tax_ids))
        if currency.compare_amounts(abs(delta), limit) > 0:
            return
        product_line = max(lines, key=lambda line: abs(line.price_total))
        tax_lines = self.env["account.move.line"]
        for line in lines.sorted(lambda line: -abs(line.price_total)):
            taxes = line.tax_ids.flatten_taxes_hierarchy()
            candidates = self.line_ids.filtered(
                lambda l: l.tax_line_id in taxes
                and l.tax_line_id.amount_type != "fixed"
            )
            # Reverse charge books the VAT both ways: it is not in the total.
            tax_lines = candidates.filtered(
                lambda l: not currency.is_zero(sum(
                    candidates.filtered(
                        lambda c: c.tax_line_id == l.tax_line_id
                    ).mapped("amount_currency")
                ))
            )
            if tax_lines:
                product_line = line
                break
        if not tax_lines:
            if not product_line.tax_ids and product_line.quantity:
                product_line.price_unit += delta / product_line.quantity
            return
        tax_line = max(tax_lines, key=lambda line: abs(line.amount_currency))
        amount = self.direction_sign * delta
        rate = (
            product_line.balance / product_line.amount_currency
            if product_line.amount_currency else 1.0
        )
        # The payment term lines follow the total by themselves.
        self.write({"line_ids": [
            Command.update(product_line.id, {
                "price_total": product_line.price_total + delta,
            }),
            Command.update(tax_line.id, {
                "amount_currency": tax_line.amount_currency + amount,
                "balance": tax_line.balance
                + self.company_currency_id.round(amount * rate),
            }),
        ]})

    def _deduct_purchase_advances(self, advances):
        """Add the deduction lines of ``advances`` to this vendor bill."""
        self.ensure_one()
        declared = []
        for advance in advances:
            for vals in advance._prepare_advance_deduction_line_vals(self):
                gross = vals.pop("_advance_gross", None)
                before = self.invoice_line_ids
                self.invoice_line_ids = [Command.create(vals)]
                if gross is not None:
                    declared.append((self.invoice_line_ids - before, gross))
        # The VAT is computed again from the declared net; give back the
        # declared one, to the cent. Only now: every new line resets the taxes.
        for line, gross in declared:
            self._purchase_advance_add_rounding(line, -gross - line.price_total)

    def _reconcile_purchase_advance_clearing_lines(self):
        """Match the tax document's clearing-account leg (the rewritten
        payable, e.g. 314001) against the advance payments' legs on the
        same account, so the clearing account nets to zero per advance."""
        for move in self.filtered(
            lambda m: m.is_advance_purchase_tax_document
            and m.state == "posted"
        ):
            clearing = move.company_id.advance_paid_clearing_account_id
            if not clearing or not clearing.reconcile:
                continue
            doc_lines = move.line_ids.filtered(
                lambda line: line.account_id == clearing
                and not line.reconciled
            )
            if not doc_lines:
                continue
            order = move.advance_purchase_order_id
            pay_lines = order._advance_effective_payments().move_id.line_ids.filtered(
                lambda line: line.account_id == clearing
                and not line.reconciled
                and line.parent_state == "posted"
            )
            if pay_lines:
                (doc_lines | pay_lines).reconcile()

    def _purchase_advance_taxes(self):
        """The VAT of this document and the totals of its lines, to the cent."""
        self.ensure_one()
        return (
            {line: line.price_total for line in self.invoice_line_ids
             if line.display_type == "product"},
            # The supply and the deduction have a tax line each at one tax.
            [(line.tax_repartition_line_id, line.amount_currency, line.balance)
             for line in self.line_ids.filtered("tax_repartition_line_id").sorted("id")],
        )

    def _purchase_advance_restore_taxes(self, taxes):
        """Put back the VAT read by ``_purchase_advance_taxes``: a reset to draft computes
        it again and loses the rounding cent."""
        self.ensure_one()
        totals, amounts = taxes
        tax_lines = self.line_ids.filtered("tax_repartition_line_id").sorted("id")
        if (self.state != "draft"
                or [line.tax_repartition_line_id for line in tax_lines]
                != [amount[0] for amount in amounts]):
            return
        commands = [
            Command.update(line.id, {"price_total": total})
            for line, total in totals.items()
            if self.currency_id.compare_amounts(line.price_total, total)
        ]
        for line, (_repartition, amount, balance) in zip(tax_lines, amounts):
            if (self.currency_id.compare_amounts(line.amount_currency, amount)
                    or self.company_currency_id.compare_amounts(line.balance, balance)):
                commands.append(Command.update(
                    line.id, {"amount_currency": amount, "balance": balance}))
        if commands:
            self.write({"line_ids": commands})

    def button_draft(self):
        taxes = {
            move: move._purchase_advance_taxes() for move in self
            if move.move_type == "in_invoice"
            and (move.advance_purchase_order_id
                 or move.invoice_line_ids.advance_deduction_order_id)
        }
        result = super().button_draft()
        for move, values in taxes.items():
            move._purchase_advance_restore_taxes(values)
        return result

    def action_post(self):
        result = super().action_post()
        self._reconcile_purchase_advance_clearing_lines()
        return result

    def action_open_link_purchase_advance_wizard(self):
        self.ensure_one()
        if self.move_type != "in_invoice":
            raise UserError(
                _("This action is only available for vendor bills.")
            )
        if self.state != "draft":
            raise UserError(
                _("Advance invoices can only be linked on a draft bill.")
            )
        action = self.env["ir.actions.actions"]._for_xml_id(
            "purchase_order_advance_invoice."
            "action_account_move_link_purchase_advance_wizard"
        )
        action["context"] = {
            **self.env.context,
            "active_model": "account.move",
            "active_id": self.id,
        }
        return action
