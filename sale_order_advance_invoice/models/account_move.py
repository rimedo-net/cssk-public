from odoo import _, api, Command, fields, models
from odoo.exceptions import UserError


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    amount_tax = fields.Monetary(
        string="Tax",
        compute="_compute_amount_tax",
        currency_field="currency_id",
    )

    @api.depends("price_subtotal", "price_total")
    def _compute_amount_tax(self):
        for line in self:
            line.amount_tax = line.price_total - line.price_subtotal

    def _advance_deducted_orders(self):
        """The advances these invoice lines deduct: through the tracking line of
        the final order, or through the line of a standalone advance."""
        lines = self.sale_line_ids
        return lines.filtered("is_advance_tracking").advance_source_order_id | (
            lines.order_id.filtered("is_advance_invoice")
        )

    @api.depends(
        "move_id.invoice_line_ids.price_unit",
        "move_id.invoice_line_ids.quantity",
        "move_id.invoice_line_ids.discount",
        "move_id.invoice_line_ids.tax_ids",
        "move_id.invoice_line_ids.sale_line_ids",
    )
    def _compute_currency_rate(self):
        super()._compute_currency_rate()
        for move in self.move_id:
            rates = move._advance_currency_rates()
            for line in self.filtered(lambda l, m=move: l.move_id == m):
                if line in rates:
                    line.currency_rate = rates[line]


class AccountMove(models.Model):
    _inherit = "account.move"

    is_advance_invoice_tax_document = fields.Boolean(
        compute="_compute_is_advance_invoice_tax_document",
    )

    @api.depends(
        "move_type",
        "invoice_line_ids.quantity",
        "invoice_line_ids.sale_line_ids.order_id.is_advance_invoice",
    )
    def _compute_is_advance_invoice_tax_document(self):
        """A final invoice that deducts a standalone advance is linked to the
        same order lines, with a negative quantity: it is no tax document."""
        for move in self:
            move.is_advance_invoice_tax_document = (
                move.move_type == "out_invoice"
                and any(
                    line.quantity > 0
                    and any(line.sale_line_ids.order_id.mapped("is_advance_invoice"))
                    for line in move.invoice_line_ids
                )
            )

    def _advance_add_rounding(self, lines, delta):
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

    def _advance_fit_deductions(self):
        """Make each deduction give back the gross its tax documents declared.

        The line is the declared net at the declared tax, so its VAT is
        computed again and can end up a cent away from the declared one.
        """
        for move in self:
            for advance in move.invoice_line_ids._advance_deducted_orders():
                deductions = move.invoice_line_ids.filtered(
                    lambda l: l.tax_ids and l.quantity < 0
                    and l._advance_deducted_orders() == advance
                )
                for taxes, net, gross in advance._advance_documented_tax_groups():
                    line = deductions.filtered(
                        lambda l: l.tax_ids == taxes
                        and not move.currency_id.compare_amounts(
                            l.price_subtotal, -net)
                    )
                    if len(line) == 1:
                        move._advance_add_rounding(line, -gross - line.price_total)

    def _advance_currency_rates(self):
        """Rates for the lines of a foreign-currency invoice that deducts advances.

        An advance's tax document declared its VAT in the company currency at
        the rate of ITS date (§ 4 odst. 8 ZDPH), and a received advance is a
        non-monetary item carried at that rate. So the deduction gives back
        exactly what the tax document declared, and the part of the supply the
        advance paid for is valued at the same rate: only the remainder is
        converted at the invoice's own rate. A fully covered supply then nets to
        zero VAT and leaves nothing on the receivable in either currency.

        Coverage is matched by the taxes the lines carry, as the deductions are
        split per rate (``sale.order._advance_deduction_tax_groups``). Supply
        lines at taxes no deduction carries keep the invoice's rate.

        Returns ``{line: rate}`` for the lines to revalue only.
        """
        self.ensure_one()
        rates = {}
        if (self.move_type != "out_invoice"
                or not self.currency_id
                or self.currency_id == self.company_currency_id
                or not self.invoice_currency_rate):
            return rates
        lines = self.invoice_line_ids.filtered(lambda l: l.display_type == "product")
        if self.state != "draft":
            # currency_rate is not stored and the balances are: a posted
            # invoice reports the rate each line was booked at, whatever has
            # happened to an advance's tax document since.
            company_currency = self.company_currency_id
            return {
                line: abs(line.amount_currency / line.balance)
                for line in lines
                if line.balance and company_currency.compare_amounts(
                    line.balance,
                    company_currency.round(line.amount_currency / self.invoice_currency_rate))
            }

        def net(line):
            # Net of tax, but not price_subtotal: the rate is read while the
            # invoice is being built, before the subtotals are, and a rate read
            # too early is the one its balance and taxes keep.
            price = line.price_unit * (1.0 - (line.discount or 0.0) / 100.0)
            return line.tax_ids.compute_all(
                price, currency=self.currency_id, quantity=line.quantity,
                product=line.product_id, partner=self.partner_id,
            )["total_excluded"]

        covered = {}
        deductions = self.env["account.move.line"]
        for line in lines:
            advance = line.sale_line_ids.filtered("is_advance_tracking").advance_source_order_id
            if len(advance) != 1:
                continue
            rate = advance._advance_tax_document_rate(self.currency_id)
            if not rate:
                continue
            rates[line] = rate
            deductions |= line
            # A deduction is a negative line: its amount is what it covers.
            entry = covered.setdefault(frozenset(line.tax_ids.ids), [0.0, 0.0])
            entry[0] -= net(line)
            entry[1] -= net(line) / rate
        for key, (amount, value) in covered.items():
            supply = (lines - deductions).filtered(
                lambda l, k=key: frozenset(l.tax_ids.ids) == k)
            total = sum(net(line) for line in supply)
            if total <= 0.0 or amount <= 0.0:
                continue
            if amount >= total:
                target = value * total / amount
            else:
                target = value + (total - amount) / self.invoice_currency_rate
            for line in supply:
                rates[line] = total / target
        return rates

    def _get_product_base_line_currency_rate(self, product_line):
        # Taxes follow the rate of their own base line, so the VAT a deduction
        # gives back is converted at the advance's rate like its base.
        if self.move_type == "out_invoice" and product_line.currency_rate:
            return product_line.currency_rate
        return super()._get_product_base_line_currency_rate(product_line)

    @api.constrains('journal_id', 'move_type')
    def _check_journal_move_type(self):
        if not self.env.context.get("allow_advance_invoice_journal_mismatch"):
            return super()._check_journal_move_type()

        allowed_moves = self.filtered(
            lambda move: move.is_sale_document(include_receipts=True)
            and move.journal_id == move.company_id.advance_invoice_journal_id
        )
        remaining_moves = self - allowed_moves
        if remaining_moves:
            return super(AccountMove, remaining_moves)._check_journal_move_type()
        return

    def action_open_link_advance_invoices_wizard(self):
        self.ensure_one()
        if self.move_type != "out_invoice":
            raise UserError(_("This action is only available for customer invoices."))
        if self.state != "draft":
            raise UserError(_("You can only link advance invoices on a draft invoice."))

        action = self.env["ir.actions.actions"]._for_xml_id(
            "sale_order_advance_invoice.action_account_move_link_advance_invoice_wizard"
        )
        action_context = dict(self.env.context)
        action_context.update({
            "active_model": "account.move",
            "active_id": self.id,
        })
        action["context"] = action_context
        return action

    def _sync_advance_tracking_for_sale_orders(self):
        for move in self.filtered(lambda m: m.move_type == "out_invoice"):
            advance_orders = move.invoice_line_ids.sale_line_ids.order_id.filtered(
                lambda o: o.is_advance_invoice
            )
            for advance in advance_orders:
                parent = advance.advance_invoice_parent_order_id
                if parent:
                    parent._sync_advance_tracking_line_from_advance(advance)

    def _reconcile_advance_clearing_lines(self):
        """Match the tax document's clearing-account leg (the rewritten
        receivable, e.g. 324001) against the advance payments' legs on the
        same account, so the clearing account nets to zero per advance."""
        for move in self.filtered(
            lambda m: m.is_advance_invoice_tax_document and m.state == "posted"
        ):
            clearing = move.company_id.advance_received_account_id
            if not clearing or not clearing.reconcile:
                continue
            doc_lines = move.line_ids.filtered(
                lambda l: l.account_id == clearing and not l.reconciled
            )
            if not doc_lines:
                continue
            orders = move.invoice_line_ids.sale_line_ids.order_id.filtered(
                "is_advance_invoice"
            )
            pay_moves = (
                orders.transaction_ids.payment_id.move_id
                | orders.advance_clearing_transfer_ids
            )
            pay_lines = pay_moves.line_ids.filtered(
                lambda l: l.account_id == clearing
                and not l.reconciled
                and l.parent_state == "posted"
            )
            if pay_lines:
                (doc_lines | pay_lines).reconcile()

    def action_post(self):
        res = super().action_post()
        self._sync_advance_tracking_for_sale_orders()
        self._reconcile_advance_clearing_lines()
        return res

    def _advance_taxes(self):
        """The VAT of this document and the totals of its lines, to the cent."""
        self.ensure_one()
        return (
            {line: line.price_total for line in self.invoice_line_ids
             if line.display_type == "product"},
            # The supply and the deduction have a tax line each at one tax.
            [(line.tax_repartition_line_id, line.amount_currency, line.balance)
             for line in self.line_ids.filtered("tax_repartition_line_id").sorted("id")],
        )

    def _advance_restore_taxes(self, taxes):
        """Put back the VAT read by ``_advance_taxes``: a reset to draft computes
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
            move: move._advance_taxes() for move in self
            if move.move_type == "out_invoice"
            and move.invoice_line_ids._advance_deducted_orders()
        }
        res = super().button_draft()
        for move, values in taxes.items():
            move._advance_restore_taxes(values)
        self._sync_advance_tracking_for_sale_orders()
        return res

    def button_cancel(self):
        res = super().button_cancel()
        self._sync_advance_tracking_for_sale_orders()
        return res
