# Copyright Data Dance s.r.o.
# Copyright 2026 rimedo s.r.o (backport to 16.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tools.misc import format_date

from ..tools import advance_tax_doc_deadline


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # ------------------------------------------------------------------
    # Fields (names kept identical to 19.0 for the later upgrade)
    # ------------------------------------------------------------------

    is_advance_invoice = fields.Boolean(string="Advance Invoice", copy=True)
    advance_invoice_long_term = fields.Boolean(
        string="Long-term Advance",
        copy=False,
        help="Settle this advance against the long-term received-advance account "
        "(e.g. 475) instead of the short-term one (e.g. 324). Used when the "
        "advance will be settled after more than one year.",
    )
    advance_invoice_parent_order_id = fields.Many2one(
        "sale.order", string="Sale Order", ondelete="restrict", index=True)
    advance_invoice_ids = fields.One2many(
        "sale.order", "advance_invoice_parent_order_id", string="Advance Invoices")
    advance_invoice_count = fields.Integer(compute="_compute_advance_invoice_count")
    advance_invoice_accounting_status = fields.Selection(
        selection=[
            ("nothing_to_account", "Nothing to Account"),
            ("waiting", "Waiting"),
            ("accounted", "Accounted"),
            ("cancel", "Cancelled"),
        ],
        string="Accounting Status",
        compute="_compute_accounting_status",
        store=True,
    )
    advance_invoice_paid_date = fields.Date(
        string="Paid Date", compute="_compute_advance_invoice_paid_date", store=True)
    advance_invoice_payment_status = fields.Selection(
        selection=[
            ("none", "Not Paid"),
            ("paid_partially", "Partially Paid"),
            ("paid_fully", "Fully Paid"),
            ("overpaid", "Overpaid"),
            ("cancelled", "Cancelled"),
        ],
        string="Payment Status",
        compute="_compute_advance_invoice_payment_status",
        store=True,
    )
    advance_invoice_date_due = fields.Date(
        string="Due Date",
        compute="_compute_advance_invoice_date_due",
        store=True,
        readonly=False,
        copy=False,
    )
    advance_invoice_accounting_date_due = fields.Date(
        string="Accounting Date Due",
        compute="_compute_advance_invoice_accounting_date_due",
        store=True,
    )
    advance_invoice_partner_bank_id = fields.Many2one(
        "res.partner.bank",
        string="Bank Account",
        compute="_compute_advance_invoice_partner_bank_id",
        store=True,
        readonly=False,
    )
    advance_invoice_qr_code_method = fields.Selection(
        string="Payment QR-code",
        copy=False,
        selection=lambda self: self.env["res.partner.bank"].get_available_qr_methods_in_sequence(),
        compute="_compute_advance_invoice_qr_code_method",
        store=True,
        readonly=False,
        help="Type of QR-code to be generated for the payment of this advance invoice "
        "when printing it. If left blank, no QR-code is printed.",
    )
    advance_invoice_display_qr_code = fields.Boolean(
        string="Display QR-code", compute="_compute_advance_invoice_display_qr_code")
    show_manual_transfer_link = fields.Boolean(compute="_compute_show_manual_transfer_link")
    advance_clearing_transfer_ids = fields.Many2many(
        "account.move",
        "sale_order_advance_clearing_transfer_rel",
        "order_id",
        "move_id",
        string="Clearing Transfers",
        copy=False,
        help="Entries that moved payments attached with Link Manual Transfer "
        "from the receivable to the advance clearing account.",
    )
    # 17.0+ has this field in core sale (not stored); 16.0 gets it here.
    amount_paid = fields.Float(
        string="Amount Paid", compute="_compute_amount_paid", compute_sudo=True)

    # ------------------------------------------------------------------
    # Mail / print
    # ------------------------------------------------------------------

    def _find_mail_template(self):
        self.ensure_one()
        if self.is_advance_invoice:
            template = self.env.ref(
                "sale_order_advance_invoice.email_template_edi_advance_invoice",
                raise_if_not_found=False)
            if template:
                return template
        return super()._find_mail_template()

    def _get_saleorder_report_filename(self):
        """Filename of the sale-order PDF: an advance invoice must not be
        called an "Order"."""
        self.ensure_one()
        if self.is_advance_invoice:
            return "%s - %s" % (_("Advance Invoice"), self.name)
        if self.state in ("draft", "sent"):
            return "%s - %s" % (_("Quotation"), self.name)
        return "%s - %s" % (_("Order"), self.name)

    def _advance_own_lines(self):
        """The lines that say what the advance is for: everything but the
        down-payment lines its tax documents are raised from."""
        self.ensure_one()
        return self.order_line.filtered(
            lambda l: not l.is_advance_tracking
            and not (l.is_downpayment and (l.display_type or not l.product_uom_qty)))

    def _get_order_lines_to_report(self):
        if self.is_advance_invoice:
            return self._advance_own_lines()
        return super()._get_order_lines_to_report().filtered(
            lambda l: not l.is_advance_tracking)

    # ------------------------------------------------------------------
    # Create / copy / write / unlink
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.setdefault(
                "is_advance_invoice", self.env.context.get("default_is_advance_invoice", False))
            if not vals.get("is_advance_invoice"):
                continue
            vals.setdefault("require_payment", True)
            if vals.get("name", _("New")) in (_("New"), "New", False):
                seq_date = None
                if vals.get("date_order"):
                    seq_date = fields.Datetime.context_timestamp(
                        self, fields.Datetime.to_datetime(vals["date_order"]))
                vals["name"] = self.env["ir.sequence"].with_company(
                    vals.get("company_id") or self.env.company.id
                ).next_by_code("sale.order.advance", sequence_date=seq_date) or _("New")
        return super().create(vals_list)

    def copy_data(self, default=None):
        """Never duplicate the advance tracking lines of an order; duplicate
        an advance with the lines saying what it is for (core drops every
        down-payment line, which is all a lump-sum advance has)."""
        default = dict(default or {})
        if "order_line" not in default and len(self) == 1:
            if self.is_advance_invoice:
                lines = self._advance_own_lines()
            else:
                lines = self.order_line.filtered(
                    lambda l: not l.is_downpayment and not l.is_advance_tracking)
            default["order_line"] = [Command.create(line.copy_data()[0]) for line in lines]
        return super().copy_data(default)

    def write(self, vals):
        res = super().write(vals)
        if "state" in vals:
            for advance in self.filtered("is_advance_invoice"):
                parent = advance.advance_invoice_parent_order_id
                if parent:
                    parent._sync_advance_tracking_line_from_advance(advance)
        return res

    def unlink(self):
        advances = self.filtered("is_advance_invoice")
        parents = advances.mapped("advance_invoice_parent_order_id")
        if advances:
            tracking_lines = parents.mapped("order_line").filtered(
                lambda l: l.is_advance_tracking and l.advance_source_order_id.id in advances.ids)
            if tracking_lines:
                tracking_lines.with_context(sale_no_log_for_new_lines=True).unlink()
        res = super().unlink()
        for parent in parents.exists():
            parent._cleanup_advance_tracking_section_if_empty()
        return res

    # ------------------------------------------------------------------
    # Tracking lines on the parent order
    # ------------------------------------------------------------------

    def _create_advance_invoice_section_line_if_needed(self):
        self.ensure_one()
        if any(l.display_type == "line_section" and l.is_advance_tracking for l in self.order_line):
            return
        sequence = max(self.order_line.mapped("sequence") or [10]) + 1
        self.env["sale.order.line"].with_context(sale_no_log_for_new_lines=True).create({
            "order_id": self.id,
            "display_type": "line_section",
            "name": _("Advance Invoices"),
            "sequence": sequence,
            "is_advance_tracking": True,
        })

    def _add_advance_invoice_tracking_line(self, advance_invoice):
        self.ensure_one()
        if self.is_advance_invoice:
            return
        existing = self.order_line.filtered(
            lambda line: line.advance_source_order_id.id == advance_invoice.id)
        if existing:
            self._sync_advance_tracking_line_from_advance(advance_invoice)
            return
        self._create_advance_invoice_section_line_if_needed()
        sequence = max(self.order_line.mapped("sequence") or [10]) + 1
        advance_product = self._get_advance_product()
        self.env["sale.order.line"].with_context(sale_no_log_for_new_lines=True).create({
            "order_id": self.id,
            "product_id": advance_product.id,
            "product_uom": advance_product.uom_id.id,
            "product_uom_qty": 0.0,
            "price_unit": self._get_advance_tracking_line_price_unit(advance_invoice),
            "name": self._get_advance_tracking_line_description(advance_invoice),
            "sequence": sequence,
            "is_advance_tracking": True,
            "advance_source_order_id": advance_invoice.id,
        })

    def _get_advance_tracking_line_price_unit(self, advance_invoice):
        return advance_invoice.amount_untaxed

    def _get_advance_tracking_line_description(self, advance_invoice):
        self = self.with_context(lang=self.partner_id.lang)
        env = self.env
        tracking_state = self._get_advance_tracking_state(advance_invoice)
        if tracking_state == "draft":
            description = _(
                "Advance Invoice %(name)s: %(date)s (Draft)",
                name=advance_invoice.name,
                date=format_date(env, advance_invoice.create_date.date())
                if advance_invoice.create_date else "",
            )
        elif tracking_state == "cancel":
            description = _("Advance Invoice %(name)s (Cancelled)", name=advance_invoice.name)
        else:
            description = _("Advance Invoice %(name)s", name=advance_invoice.name)
        if advance_invoice.advance_invoice_paid_date:
            description = _(
                "%(description)s - paid on %(date)s",
                description=description,
                date=format_date(env, advance_invoice.advance_invoice_paid_date))
        posted = advance_invoice.invoice_ids.filtered(
            lambda inv: inv.move_type == "out_invoice" and inv.state == "posted")
        if posted:
            description = _(
                "%(description)s, Tax Document %(name)s",
                description=description, name=", ".join(posted.mapped("name")))
        return description

    def _get_advance_tracking_state(self, advance_invoice):
        invoices = advance_invoice.invoice_ids.filtered(lambda inv: inv.move_type == "out_invoice")
        if invoices:
            if all(inv.state == "draft" for inv in invoices):
                return "draft"
            if all(inv.state == "cancel" for inv in invoices):
                return "cancel"
            return ""
        if advance_invoice.state in ("draft", "sent"):
            return "draft"
        if advance_invoice.state == "cancel":
            return "cancel"
        return ""

    def _sync_advance_tracking_line_from_advance(self, advance_invoice):
        self.ensure_one()
        tracking_lines = self.order_line.filtered(
            lambda l: l.is_advance_tracking and not l.display_type
            and l.advance_source_order_id.id == advance_invoice.id)
        if not tracking_lines:
            return
        vals = {"name": self._get_advance_tracking_line_description(advance_invoice)}
        # the amount of a deducted advance is history: leave it alone
        open_lines = tracking_lines.filtered(lambda l: not l.invoice_lines)
        if open_lines:
            open_lines.with_context(sale_no_log_for_new_lines=True).write(dict(
                vals,
                product_uom_qty=0.0,
                price_unit=self._get_advance_tracking_line_price_unit(advance_invoice)))
        (tracking_lines - open_lines).with_context(sale_no_log_for_new_lines=True).write(vals)

    def _cleanup_advance_tracking_section_if_empty(self):
        self.ensure_one()
        if self.order_line.filtered(lambda l: l.is_advance_tracking and not l.display_type):
            return
        self.order_line.filtered(
            lambda l: l.is_advance_tracking and l.display_type == "line_section"
        ).with_context(sale_no_log_for_new_lines=True).unlink()

    # ------------------------------------------------------------------
    # Payments
    # ------------------------------------------------------------------

    def _get_fallback_provider(self):
        """A provider to hang the offline transaction of a manual payment on.
        Any provider of the company will do (disabled ones included); a
        company without one gets a disabled "manual" provider."""
        self.ensure_one()
        Provider = self.env["payment.provider"].sudo().with_context(active_test=False)
        provider = Provider.search(
            [("company_id", "=", self.company_id.id), ("code", "=", "none")], limit=1
        ) or Provider.search([("company_id", "=", self.company_id.id)], limit=1)
        if not provider:
            provider = Provider.create({
                "name": _("Manual payment (advance invoices)"),
                "company_id": self.company_id.id,
                "state": "disabled",
            })
        return provider

    def _create_transaction_from_payment(self, payment):
        self.ensure_one()
        provider = (
            payment.payment_method_line_id.payment_provider_id or self._get_fallback_provider())
        Tx = self.env["payment.transaction"].sudo()
        reference = Tx._compute_reference(
            provider.code,
            prefix=payment.ref or payment.name or self.name,
            sale_order_ids=[Command.set([self.id])],
        )
        return Tx.create({
            "provider_id": provider.id,
            "reference": reference,
            "amount": abs(payment.amount),
            "currency_id": payment.currency_id.id,
            "partner_id": payment.partner_id.id,
            "operation": "offline",
            "state": "done",
            "is_post_processed": True,
            # the advance is paid on the day the money came, not on the day
            # somebody recorded it
            "last_state_change": fields.Datetime.to_datetime(payment.date),
            "payment_id": payment.id,
            "sale_order_ids": [Command.set([self.id])],
        })

    def _link_payment_to_transaction(self, payment):
        self.ensure_one()
        tx = payment.payment_transaction_id
        if tx:
            tx.sudo().write({"sale_order_ids": [Command.link(self.id)]})
            return tx
        tx = self._create_transaction_from_payment(payment)
        payment.sudo().payment_transaction_id = tx
        return tx

    def _move_advance_payment_to_clearing(self, payment):
        """Carry a payment booked to the customer's receivable over to the
        advance clearing account, so the tax document meets it there.
        Returns the posted transfer entry, or nothing."""
        self.ensure_one()
        company = self.company_id
        Move = self.env["account.move"]
        clearing = company.advance_received_account_id
        if not clearing or payment.destination_account_id == clearing:
            return Move
        open_lines = payment.move_id.line_ids.filtered(
            lambda line: line.account_id == payment.destination_account_id
            and not line.reconciled)
        if not open_lines or payment.move_id.state != "posted":
            return Move
        journal = self.env["account.journal"].search([
            ("company_id", "=", company.id),
            ("type", "=", "general"),
            ("id", "!=", company.advance_invoice_journal_id.id),
        ], order="sequence, id", limit=1)
        if not journal:
            return Move
        partner = payment.partner_id.commercial_partner_id
        label = _("Advance %(name)s: payment %(payment)s to the clearing account",
                  name=self.name, payment=payment.name)
        line_vals = []
        for line in open_lines:
            common = {"name": label, "partner_id": partner.id, "currency_id": line.currency_id.id}
            line_vals += [
                Command.create(dict(
                    common, account_id=line.account_id.id,
                    balance=-line.amount_residual,
                    amount_currency=-line.amount_residual_currency)),
                Command.create(dict(
                    common, account_id=clearing.id,
                    balance=line.amount_residual,
                    amount_currency=line.amount_residual_currency)),
            ]
        transfer = Move.create({
            "move_type": "entry",
            "journal_id": journal.id,
            "date": payment.date,
            "ref": label,
            "line_ids": line_vals,
        })
        transfer.action_post()
        for line in open_lines:
            (line | transfer.line_ids.filtered(
                lambda l, account=line.account_id: l.account_id == account and not l.reconciled
            )[:1]).reconcile()
        self.advance_clearing_transfer_ids = [Command.link(transfer.id)]
        return transfer

    def _get_advance_product(self):
        """The generic "Advance" service product, created on first use and
        registered under the module's xmlid."""
        template = self.env.ref(
            "sale_order_advance_invoice.product_advance_invoice", raise_if_not_found=False)
        if not template:
            ProductTemplate = self.env["product.template"].sudo()
            template = ProductTemplate.create({
                "name": "Advance",
                "type": "service",
                "invoice_policy": "order",
                "sale_ok": True,
                "purchase_ok": False,
                "company_id": False,
            })
            self.env["ir.model.data"].sudo().create({
                "module": "sale_order_advance_invoice",
                "name": "product_advance_invoice",
                "model": "product.template",
                "res_id": template.id,
                "noupdate": True,
            })
        return template.product_variant_id

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------

    @api.depends("advance_invoice_ids")
    def _compute_advance_invoice_count(self):
        for order in self:
            order.advance_invoice_count = len(order.advance_invoice_ids)

    @api.depends("transaction_ids.state", "transaction_ids.amount")
    def _compute_amount_paid(self):
        for order in self:
            order.amount_paid = order._advance_received_amount()

    def _advance_received_amount(self):
        """The gross amount actually received: settled transactions only."""
        self.ensure_one()
        return sum(self.sudo().transaction_ids.filtered(lambda tx: tx.state == "done").mapped("amount"))

    @api.depends("is_advance_invoice", "state", "amount_total",
                 "transaction_ids.state", "transaction_ids.amount")
    def _compute_show_manual_transfer_link(self):
        for order in self:
            order.show_manual_transfer_link = (
                order.is_advance_invoice
                and order.state != "cancel"
                and order.currency_id.compare_amounts(
                    order.amount_total, order._advance_received_amount()) > 0
            )

    @api.depends("is_advance_invoice", "amount_total", "transaction_ids.state",
                 "transaction_ids.amount", "transaction_ids.last_state_change")
    def _compute_advance_invoice_paid_date(self):
        for order in self:
            if not order.is_advance_invoice:
                order.advance_invoice_paid_date = False
                continue
            done = order.sudo().transaction_ids.filtered(lambda t: t.state == "done").sorted(
                "last_state_change", reverse=True)
            amount = sum(done.mapped("amount"))
            order.advance_invoice_paid_date = (
                fields.Datetime.context_timestamp(order, done[0].last_state_change).date()
                if done and done[0].last_state_change and not order.currency_id.is_zero(amount)
                else False
            )

    @api.depends("is_advance_invoice", "state", "amount_total",
                 "transaction_ids.state", "transaction_ids.amount")
    def _compute_advance_invoice_payment_status(self):
        for order in self:
            if not order.is_advance_invoice:
                order.advance_invoice_payment_status = False
                continue
            if order.state == "cancel":
                order.advance_invoice_payment_status = "cancelled"
                continue
            paid = order._advance_received_amount()
            compare = order.currency_id.compare_amounts(paid, order.amount_total)
            if order.currency_id.is_zero(paid):
                order.advance_invoice_payment_status = "none"
            elif compare < 0:
                order.advance_invoice_payment_status = "paid_partially"
            elif compare == 0:
                order.advance_invoice_payment_status = "paid_fully"
            else:
                order.advance_invoice_payment_status = "overpaid"

    @api.depends("is_advance_invoice", "date_order", "payment_term_id",
                 "amount_total", "amount_untaxed", "amount_tax", "currency_id", "company_id")
    def _compute_advance_invoice_date_due(self):
        today = fields.Date.context_today(self)
        for order in self:
            if not order.is_advance_invoice:
                order.advance_invoice_date_due = False
                continue
            date_ref = order.date_order.date() if order.date_order else today
            due = date_ref
            if order.payment_term_id:
                terms = order.payment_term_id._compute_terms(
                    date_ref=date_ref,
                    currency=order.currency_id,
                    company=order.company_id,
                    tax_amount=order.amount_tax,
                    tax_amount_currency=order.amount_tax,
                    sign=1,
                    untaxed_amount=order.amount_untaxed,
                    untaxed_amount_currency=order.amount_untaxed,
                )
                lines = terms.get("line_ids", []) if isinstance(terms, dict) else terms
                dates = [line["date"] for line in lines if line.get("date")]
                due = max(dates) if dates else date_ref
            order.advance_invoice_date_due = due

    @api.depends("advance_invoice_paid_date", "state", "company_id")
    def _compute_advance_invoice_accounting_date_due(self):
        for order in self:
            paid = order.advance_invoice_paid_date
            if not paid or order.state not in ("sale", "done"):
                order.advance_invoice_accounting_date_due = False
                continue
            order.advance_invoice_accounting_date_due = order._advance_invoice_tax_doc_deadline(paid)

    def _advance_invoice_tax_doc_deadline(self, paid_date):
        self.ensure_one()
        return advance_tax_doc_deadline(self.company_id, paid_date)

    def _get_advance_invoice_net_account(self):
        """Net (ex-VAT) received-advance liability account of this advance."""
        self.ensure_one()
        company = self.company_id
        if self.advance_invoice_long_term and company.advance_tax_doc_account_lt_id:
            return company.advance_tax_doc_account_lt_id
        return company.advance_tax_doc_account_id

    def _advance_tax_documents(self):
        self.ensure_one()
        return self.invoice_ids.filtered(
            lambda move: move.move_type == "out_invoice" and move.state == "posted")

    def _advance_unaccounted_amount(self):
        """What was received and no posted tax document covers yet.

        A cent per tax rate may be lost turning a gross payment into a net
        amount plus VAT; such a remainder is not worth a document."""
        self.ensure_one()
        currency = self.currency_id
        documented = sum(gross for _taxes, _net, gross in self._advance_documented_tax_groups())
        remainder = currency.round(self._advance_received_amount() - documented)
        tolerance = currency.rounding * max(1, len(self._advance_own_tax_groups()))
        if abs(remainder) <= tolerance + currency.rounding / 2.0:
            return 0.0
        return remainder

    @api.depends(
        "is_advance_invoice", "state", "invoice_ids.state", "invoice_ids.amount_total",
        "advance_invoice_parent_order_id.order_line.invoice_lines.parent_state",
        "advance_invoice_payment_status", "transaction_ids.state", "transaction_ids.amount",
    )
    def _compute_accounting_status(self):
        for order in self:
            if not order.is_advance_invoice:
                order.advance_invoice_accounting_status = False
            elif order.state == "cancel":
                order.advance_invoice_accounting_status = "cancel"
            elif order.state in ("draft", "sent") or order.advance_invoice_payment_status == "none":
                order.advance_invoice_accounting_status = "nothing_to_account"
            else:
                own_accounted = order._advance_unaccounted_amount() <= 0.0
                parent = order.advance_invoice_parent_order_id
                tracking_accounted = bool(parent and parent.order_line.filtered(
                    lambda l: l.is_advance_tracking and l.advance_source_order_id.id == order.id
                ).invoice_lines.filtered(lambda l: l.parent_state == "posted"))
                order.advance_invoice_accounting_status = (
                    "accounted" if own_accounted or tracking_accounted else "waiting")

    @api.depends("state", "order_line.invoice_status", "is_advance_invoice",
                 "advance_invoice_accounting_status")
    def _compute_invoice_status(self):
        """An advance is never "to invoice": its tax documents come from the
        payment, by their own button, never from the invoicing lists."""
        super()._compute_invoice_status()
        for order in self.filtered("is_advance_invoice"):
            order.invoice_status = (
                "invoiced" if order.advance_invoice_accounting_status == "accounted" else "no")

    @api.depends("is_advance_invoice", "currency_id", "company_id")
    def _compute_advance_invoice_partner_bank_id(self):
        for order in self:
            if not order.is_advance_invoice:
                order.advance_invoice_partner_bank_id = False
                continue
            company_partner = order.company_id.partner_id.commercial_partner_id
            banks = company_partner.bank_ids.filtered(
                lambda b: not b.company_id or b.company_id == order.company_id
            ).sorted(key=lambda b: 0 if (b.currency_id == order.currency_id or not b.currency_id) else 1)
            order.advance_invoice_partner_bank_id = banks[:1]

    def _advance_qr_error(self, method):
        self.ensure_one()
        bank = self.advance_invoice_partner_bank_id
        if not bank or not method:
            return _("No bank account.")
        if hasattr(bank, "_get_error_messages_for_qr"):
            return bank._get_error_messages_for_qr(method, self.partner_id, self.currency_id)
        if not bank._eligible_for_qr_code(method, self.partner_id, self.currency_id):
            return _("The QR-code method is not usable for this bank account.")
        return bank._check_for_qr_code_errors(
            method, self.amount_total, self.currency_id, self.partner_id, self.name, self.name)

    @api.depends("is_advance_invoice", "advance_invoice_partner_bank_id", "partner_id", "currency_id")
    def _compute_advance_invoice_qr_code_method(self):
        methods = self.env["res.partner.bank"].get_available_qr_methods_in_sequence()
        for order in self:
            selected = False
            if order.is_advance_invoice and order.advance_invoice_partner_bank_id:
                for candidate, _name in methods:
                    try:
                        if not order._advance_qr_error(candidate):
                            selected = candidate
                            break
                    except Exception:  # noqa: BLE001 - a QR provider must not break the form
                        continue
            order.advance_invoice_qr_code_method = selected

    @api.depends("is_advance_invoice", "company_id")
    def _compute_advance_invoice_display_qr_code(self):
        for order in self:
            order.advance_invoice_display_qr_code = (
                order.is_advance_invoice and bool(order.company_id.qr_code))

    def _get_advance_payment_reference(self):
        """What the customer quotes when paying the advance: printed on the
        advance invoice and encoded in its QR code. Hook for localizations
        whose banks take digits only."""
        self.ensure_one()
        return self.name

    def _generate_advance_invoice_qr_code(self, silent_errors=False):
        self.ensure_one()
        bank = self.advance_invoice_partner_bank_id
        method = self.advance_invoice_qr_code_method
        if not self.advance_invoice_display_qr_code or not bank or not method:
            return None
        return bank.build_qr_code_base64(
            self.amount_total, self.name, self._get_advance_payment_reference(), self.currency_id, self.partner_id,
            method, silent_errors=silent_errors)

    # ------------------------------------------------------------------
    # Invoicing: the final invoice of the parent order deducts the advances
    # ------------------------------------------------------------------

    def _get_invoiceable_lines(self, final=False):
        lines = super()._get_invoiceable_lines(final=final)
        if self.is_advance_invoice:
            return lines
        tracking_lines = lines.filtered(lambda l: l.is_advance_tracking and not l.display_type)
        if not tracking_lines:
            # a section left without its deductions is not worth a line
            return lines.filtered(lambda l: not l.is_advance_tracking)
        regular_lines = lines.filtered(lambda l: not l.is_advance_tracking)
        if not regular_lines.filtered(lambda l: not l.display_type):
            return self.env["sale.order.line"]
        section = self.order_line.filtered(
            lambda l: l.display_type == "line_section" and l.is_advance_tracking)
        return regular_lines | section | tracking_lines

    def _create_invoices(self, grouped=False, final=False, date=None):
        advances = self.filtered("is_advance_invoice")
        orders = self - advances
        if advances and not orders:
            raise UserError(_(
                "An advance invoice is not invoiced this way: its tax document is raised "
                "from the received payment with the Create Tax Document button."))
        if final:
            for order in orders:
                for advance in order.advance_invoice_ids:
                    order._sync_advance_tracking_line_from_advance(advance)
        invoices = super(SaleOrder, orders)._create_invoices(grouped=grouped, final=final, date=date)
        if final:
            orders._split_advance_deduction_lines(invoices)
        return invoices

    def _split_advance_deduction_lines(self, invoices):
        """Fan a deduction line out into one line per part of its advance.

        The deduction is prepared from a single tracking line, so it carries
        one tax and one amount - right until an advance's tax documents charge
        more than one rate, or cover only part of what was received."""
        for invoice in invoices.filtered(lambda m: m.state == "draft"):
            commands = []
            for line in invoice.invoice_line_ids.filtered(lambda l: l.display_type == "product"):
                tracking = line.sale_line_ids.filtered("is_advance_tracking")
                advance = tracking.advance_source_order_id
                if len(tracking) != 1 or len(advance) != 1:
                    continue
                components = advance._advance_deduction_components()
                if len(components) < 2:
                    continue
                base_name = line.name
                for index, component in enumerate(components):
                    vals = {
                        "price_unit": component["amount"],
                        "tax_ids": [Command.set(component["taxes"].ids)],
                    }
                    if component["taxes"]:
                        vals["name"] = "%s (%s)" % (
                            base_name, ", ".join(component["taxes"].mapped("name")))
                    if component["account"]:
                        vals["account_id"] = component["account"].id
                    if index == 0:
                        commands.append(Command.update(line.id, vals))
                        continue
                    vals.setdefault("name", base_name)
                    vals.update({
                        "product_id": line.product_id.id,
                        "product_uom_id": line.product_uom_id.id,
                        "quantity": line.quantity,
                        "discount": 0.0,
                        "sequence": line.sequence,
                        "analytic_distribution": line.analytic_distribution,
                        "sale_line_ids": [Command.set(tracking.ids)],
                    })
                    commands.append(Command.create(vals))
            if commands:
                invoice.sudo().write({"invoice_line_ids": commands})

    def _advance_tax_document_rate(self, currency):
        """The rate, per company-currency unit, the advance's VAT was declared at."""
        self.ensure_one()
        docs = self._advance_tax_documents().filtered(lambda m: m.currency_id == currency)
        value = sum(docs.mapped("amount_untaxed_signed"))
        if self.company_id.currency_id.is_zero(value):
            return 0.0
        return sum(docs.mapped("amount_untaxed")) / value

    def _advance_deduction_tax_groups(self, advance):
        return [(taxes, net) for taxes, net, _gross in advance._advance_documented_tax_groups()]

    def _advance_documented_tax_groups(self):
        """``[(taxes, net, gross), ...]`` declared by this advance's posted tax
        documents (credit notes on them subtract). Deductions on a final
        invoice have a negative quantity and are not documents."""
        self.ensure_one()
        groups = {}
        lines = self.order_line.invoice_lines.filtered(
            lambda line: line.parent_state == "posted"
            and line.display_type == "product"
            and (
                (line.move_id.move_type == "out_invoice" and line.quantity > 0)
                or line.move_id.move_type == "out_refund"
            )
        )
        for line in lines.sorted(lambda l: (l.move_id.id, l.sequence, l.id)):
            sign = -1.0 if line.move_id.move_type == "out_refund" else 1.0
            key = tuple(sorted(line.tax_ids.ids))
            group = groups.setdefault(key, [line.tax_ids, 0.0, 0.0])
            group[1] += sign * line.price_subtotal
            group[2] += sign * line.price_total
        return [
            (taxes, net, gross) for taxes, net, gross in groups.values()
            if not self.currency_id.is_zero(net)
        ]

    def _advance_deduction_components(self):
        """What a final invoice deducts for this advance, part by part:
        ``[{"taxes", "amount", "account"}, ...]`` in the advance's currency.

        * one part per tax the posted tax documents charged - their net, on
          the received-advance account, with those taxes, so the VAT declared
          on the payment is given back;
        * then whatever was received but no tax document covers yet - gross,
          without VAT and without an account, so the final invoice charges the
          VAT on that part itself.
        """
        self.ensure_one()
        currency = self.currency_id
        net_account = self._get_advance_invoice_net_account()
        groups = self._advance_documented_tax_groups() if net_account else []
        components = [
            {"taxes": taxes, "amount": net, "account": net_account}
            for taxes, net, _gross in groups
        ]
        remainder = (
            self._advance_unaccounted_amount() if net_account
            else currency.round(self._advance_received_amount()))
        if currency.compare_amounts(remainder, 0.0) > 0:
            components.append({
                "taxes": self.env["account.tax"], "amount": remainder, "account": False})
        return components

    # ------------------------------------------------------------------
    # The tax document on the received payment
    # ------------------------------------------------------------------

    def _advance_own_tax_groups(self):
        """``[(taxes, gross), ...]`` of the advance's own lines, by tax."""
        self.ensure_one()
        groups = {}
        for line in self._advance_own_lines().filtered(lambda l: not l.display_type):
            key = tuple(sorted(line.tax_id.ids))
            group = groups.setdefault(key, [line.tax_id, 0.0])
            group[1] += line.price_total
        return [(taxes, gross) for taxes, gross in groups.values()
                if not self.currency_id.is_zero(gross)]

    def _advance_tax_document_parts(self, amount):
        """Split the gross ``amount`` received over the taxes of the advance:
        ``[(taxes, price_unit), ...]`` - the price as the taxes want it (net
        for price-excluded taxes, gross for price-included ones)."""
        self.ensure_one()
        currency = self.currency_id
        groups = self._advance_own_tax_groups()
        total = sum(gross for _taxes, gross in groups)
        if not groups or currency.is_zero(total):
            raise UserError(_("Advance invoice %s has no amount to raise a tax document on.") % self.name)
        parts = []
        left = amount
        for index, (taxes, gross) in enumerate(groups):
            share = left if index == len(groups) - 1 else currency.round(amount * gross / total)
            left -= share
            if taxes and not all(taxes.mapped("price_include")):
                price = taxes.with_context(force_price_include=True).compute_all(
                    share, currency=currency, quantity=1.0, partner=self.partner_shipping_id,
                )["total_excluded"]
            else:
                price = share
            parts.append((taxes, price))
        return parts

    def _advance_tax_document_line_name(self):
        self.ensure_one()
        paid = self.advance_invoice_paid_date
        return _(
            "Payment received for Advance Invoice %(name)s on %(paid_date)s",
            name=self.name,
            paid_date=format_date(self.with_context(lang=self.partner_id.lang).env, paid) if paid else "",
        )

    def _prepare_advance_tax_document_values(self, so_lines):
        """Values of the tax document raised from the down-payment lines
        ``so_lines``. Hook for localizations (date of the taxable supply)."""
        self.ensure_one()
        name = self.with_context(lang=self.partner_id.lang)._advance_tax_document_line_name()
        values = self._prepare_invoice()
        values["invoice_line_ids"] = [
            Command.create(line._prepare_invoice_line(name=name, quantity=1.0))
            for line in so_lines
        ]
        net_account = self._get_advance_invoice_net_account()
        if net_account:
            for command in values["invoice_line_ids"]:
                command[2]["account_id"] = net_account.id
        paid = self.advance_invoice_paid_date
        if paid and "taxable_supply_date" in self.env["account.move"]._fields:
            values["taxable_supply_date"] = paid
        return values

    def _prepare_invoice(self):
        values = super()._prepare_invoice()
        if self.is_advance_invoice:
            journal = self.company_id.advance_invoice_journal_id
            if journal:
                values["journal_id"] = journal.id
        return values

    def action_create_invoice_direct_for_advance(self):
        """Raise the tax document on what was received and is not documented yet."""
        self.ensure_one()
        if not self.is_advance_invoice:
            raise UserError(_("This action is only available for advance invoices."))
        if self.advance_invoice_accounting_status != "waiting":
            raise UserError(_("The tax document can only be created when accounting status is Waiting."))
        draft = self.invoice_ids.filtered(
            lambda m: m.move_type == "out_invoice" and m.state == "draft")
        if draft:
            raise UserError(_(
                "Advance invoice %(name)s already has a draft tax document (%(doc)s). "
                "Post or delete it first.", name=self.name, doc=", ".join(
                    draft.mapped(lambda m: m.name if m.name != "/" else _("draft")))))
        amount = self._advance_unaccounted_amount()
        if self.currency_id.compare_amounts(amount, 0.0) <= 0:
            raise UserError(_("No received amount remains to be documented."))
        company = self.company_id
        if not company.advance_invoice_journal_id:
            raise UserError(_(
                "Set the Advance Invoices Journal in the Sales settings (Advance Invoices) first."))
        self = self.with_company(company)
        Line = self.env["sale.order.line"].with_context(sale_no_log_for_new_lines=True)
        product = self._get_advance_product()
        sequence = max(self.order_line.mapped("sequence") or [10]) + 1
        if not any(l.display_type and l.is_downpayment for l in self.order_line):
            Line.create({
                "order_id": self.id,
                "display_type": "line_section",
                "name": _("Tax Documents"),
                "product_uom_qty": 0.0,
                "is_downpayment": True,
                "sequence": sequence,
            })
        so_lines = Line
        for taxes, price in self._advance_tax_document_parts(amount):
            so_lines |= Line.create({
                "order_id": self.id,
                "product_id": product.id,
                "product_uom": product.uom_id.id,
                "name": _("Tax Document: %s (Draft)") % format_date(self.env, fields.Date.context_today(self)),
                "product_uom_qty": 0.0,
                "price_unit": price,
                "discount": 0.0,
                "tax_id": [Command.set(taxes.ids)],
                "is_downpayment": True,
                "sequence": sequence + 1,
            })
        invoice = self.env["account.move"].sudo().with_context(
            default_move_type="out_invoice",
            allow_advance_invoice_journal_mismatch=True,
        ).create(self._prepare_advance_tax_document_values(so_lines)).with_user(self.env.uid)
        clearing = company.advance_received_account_id
        if clearing:
            invoice.sudo().line_ids.filtered(
                lambda l: l.display_type == "payment_term"
            ).write({"account_id": clearing.id})
        invoice.message_post_with_view(
            "mail.message_origin_link",
            values={"self": invoice, "origin": self},
            subtype_id=self.env.ref("mail.mt_note").id)
        return self.action_view_invoice()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_create_advance_invoice(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Create Advance Invoice"),
            "res_model": "sale.advance.invoice.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"active_id": self.id},
        }

    def action_register_manual_payment(self):
        self.ensure_one()
        if not self.is_advance_invoice:
            raise UserError(_("This action is only available for advance invoices."))
        if not self.show_manual_transfer_link:
            raise UserError(_(
                "Manual payment can only be registered when the advance invoice still "
                "has an unpaid amount."))
        action = self.env["ir.actions.actions"]._for_xml_id(
            "sale_order_advance_invoice.action_sale_order_manual_payment_wizard")
        action["context"] = dict(self.env.context, active_model="sale.order", active_id=self.id)
        return action

    def action_view_advance_invoices(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "sale_order_advance_invoice.action_advance_invoices")
        advances = self.advance_invoice_ids
        if len(advances) == 1:
            action.update({"views": [(False, "form")], "view_mode": "form", "res_id": advances.id})
            return action
        action["domain"] = [("advance_invoice_parent_order_id", "=", self.id)]
        action["context"] = {
            "default_is_advance_invoice": True,
            "default_require_payment": True,
            "default_advance_invoice_parent_order_id": self.id,
        }
        return action

    def action_view_parent_order(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "sale.order",
            "res_id": self.advance_invoice_parent_order_id.id,
            "view_mode": "form",
            "target": "current",
        }
