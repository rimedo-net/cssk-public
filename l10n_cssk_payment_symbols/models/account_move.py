# Copyright 2026 Data Dance s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .account_bank_statement_line import _TOKEN_RES

# (field, label, max digits) — VS and SS are 10 digits, KS is 4.
SYMBOL_SPECS = (
    ("l10n_cssk_variable_symbol", "Variable Symbol", 10),
    ("l10n_cssk_constant_symbol", "Constant Symbol", 4),
    ("l10n_cssk_specific_symbol", "Specific Symbol", 10),
)


def _symbol_digits(value, size=10):
    """Digits of ``value``, keeping the LAST ``size`` — bank systems cap the
    variable symbol at 10 digits and the trailing digits are the significant
    ones of a document number."""
    return re.sub(r"\D", "", value or "")[-size:]


# "/SS123/KS0308", "KS 0308": the symbols a payment reference carries next to
# the variable one. Whole numbers only, "KS2026001" is a document number.
_OTHER_SYMBOLS_RE = re.compile(
    r"(?:\bKS[:=]?\s*|/KS/?)(?:\d{1,4}(?!\d))?"
    r"|(?:\bSS[:=]?\s*|/SS/?)(?:\d{1,10}(?!\d))?",
    re.IGNORECASE,
)


def _payment_reference_symbol(value):
    """The variable symbol a payment reference asks for: its VS token when it
    has one ("/VS2026000101/SS/KS0308"), otherwise its digits without the
    constant and the specific symbol. Nothing but zeros ("/VS0/SS1/KS") is a
    bank's way of saying there is none."""
    value = value or ""
    token = _TOKEN_RES["variable_symbol"].search(value)
    symbol = (
        token.group(1)
        if token
        else _symbol_digits(_OTHER_SYMBOLS_RE.sub(" ", value))
    )
    return symbol if symbol.strip("0") else ""


class AccountMove(models.Model):
    _inherit = "account.move"

    l10n_cssk_variable_symbol = fields.Char(
        string="Variable Symbol",
        compute="_compute_l10n_cssk_variable_symbol",
        inverse="_inverse_l10n_cssk_variable_symbol",
        store=True,
        readonly=False,
        recursive=True,
        # A duplicate or a reversal gets its own number, hence its own VS;
        # a copied value would also be taken for a typed one.
        copy=False,
        help="Variable symbol — pairs the payment with the "
        "invoice (usually the invoice number, digits only).",
    )
    l10n_cssk_variable_symbol_manual = fields.Boolean(
        string="Variable Symbol Set Manually",
        copy=False,
        help="Technical: the variable symbol was typed by a user, so it no "
        "longer follows the document number.",
    )
    l10n_cssk_constant_symbol = fields.Char(
        string="Constant Symbol",
        compute="_compute_l10n_cssk_constant_symbol",
        store=True,
        readonly=False,
        help="Constant symbol — payment classification code "
        "(e.g. 0008 goods, 0308 services). Optional.",
    )
    l10n_cssk_specific_symbol = fields.Char(
        string="Specific Symbol",
        help="Specific symbol — additional payment identifier "
        "(used by insurers, leasing companies …). Optional.",
    )

    # ``move_type`` is deliberately not a dependency: switching the type of a
    # document must not replace its symbol. ``payment_reference`` neither, see
    # ``_l10n_cssk_fill_empty_variable_symbol``: it concerns vendor documents
    # only and must not recompute the symbol of an issued invoice.
    @api.depends(
        "name",
        "ref",
        "reversed_entry_id.l10n_cssk_variable_symbol",
        "company_id.l10n_cssk_refund_vs_policy",
    )
    def _compute_l10n_cssk_variable_symbol(self):
        for move in self:
            current = move.l10n_cssk_variable_symbol
            # A typed symbol survives posting (which numbers the document)
            # and any later renumbering.
            if current and move.l10n_cssk_variable_symbol_manual:
                continue
            # Vendor documents: only an empty symbol is filled. A filled one,
            # typed or not, is replaced neither by a later reference nor by
            # our own numbering.
            if current and move.is_purchase_document(include_receipts=True):
                continue
            move.l10n_cssk_variable_symbol = (
                move._l10n_cssk_default_variable_symbol()
            )

    @api.onchange("payment_reference")
    def _onchange_l10n_cssk_payment_reference(self):
        self._l10n_cssk_fill_empty_variable_symbol()

    def write(self, vals):
        res = super().write(vals)
        if vals.get("payment_reference") and "l10n_cssk_variable_symbol" not in vals:
            self._l10n_cssk_fill_empty_variable_symbol()
        return res

    def _l10n_cssk_fill_empty_variable_symbol(self):
        """A payment reference entered later fills an empty symbol of a vendor
        document, the way the bill reference does."""
        for move in self:
            if (
                not move.l10n_cssk_variable_symbol
                and move.is_purchase_document(include_receipts=True)
            ):
                symbol = move._l10n_cssk_default_variable_symbol()
                if symbol:
                    move.l10n_cssk_variable_symbol = symbol

    def _inverse_l10n_cssk_variable_symbol(self):
        # Runs only on an explicit write/create, never on the compute.
        self._l10n_cssk_flag_typed_variable_symbol()

    @api.onchange("l10n_cssk_variable_symbol")
    def _onchange_l10n_cssk_variable_symbol(self):
        # The inverse runs on save. Until then the flag on the form is all that
        # keeps the compute from replacing a symbol the user has just typed.
        self._l10n_cssk_flag_typed_variable_symbol()

    def _l10n_cssk_flag_typed_variable_symbol(self):
        """A form saves the computed symbol along with the typed values, and an
        onchange also runs for a symbol the compute has changed. So a symbol
        counts as typed only when it differs from the default one."""
        for move in self:
            symbol = move.l10n_cssk_variable_symbol
            if not symbol:
                move.l10n_cssk_variable_symbol_manual = False
            elif symbol != move._l10n_cssk_default_variable_symbol():
                move.l10n_cssk_variable_symbol_manual = True

    def _l10n_cssk_default_variable_symbol(self):
        self.ensure_one()
        if self.move_type in ("out_invoice", "out_refund", "out_receipt"):
            if (
                self.move_type == "out_refund"
                and self.company_id.l10n_cssk_refund_vs_policy == "origin"
                and self.reversed_entry_id
            ):
                origin = self.reversed_entry_id
                return origin.l10n_cssk_variable_symbol or _symbol_digits(
                    origin.name
                )
            return _symbol_digits(self.name)
        if self.move_type in ("in_invoice", "in_refund", "in_receipt"):
            # The payment reference is the symbol the supplier wants to be paid
            # with: a received e-invoice carries it as BT-83 (PaymentID), often
            # different from the invoice number (BT-1, ``ref``).
            return (
                _payment_reference_symbol(self.payment_reference)
                or _symbol_digits(self.ref)
                or False
            )
        return False

    @api.depends("move_type", "company_id.l10n_cssk_default_constant_symbol")
    def _compute_l10n_cssk_constant_symbol(self):
        for move in self:
            value = move.l10n_cssk_constant_symbol
            if not value and move.move_type in (
                "out_invoice",
                "out_refund",
                "out_receipt",
            ):
                value = move.company_id.l10n_cssk_default_constant_symbol
            move.l10n_cssk_constant_symbol = value or False

    @api.constrains(*(spec[0] for spec in SYMBOL_SPECS))
    def _check_l10n_cssk_symbols(self):
        for move in self:
            for field_name, label, size in SYMBOL_SPECS:
                value = move[field_name]
                if value and not re.fullmatch(r"\d{1,%d}" % size, value):
                    raise ValidationError(
                        _(
                            "%(label)s must be at most %(size)s digits "
                            "(got %(value)r).",
                            label=_(label),
                            size=size,
                            value=value,
                        )
                    )

    def _get_invoice_computed_reference(self):
        """Company toggle: customer documents use the variable symbol as
        payment reference — core QR, UBL payment IDs and bank matching then
        carry the VS without any further glue."""
        self.ensure_one()
        if (
            self.company_id.l10n_cssk_payment_reference_use_vs
            and self.move_type in ("out_invoice", "out_refund", "out_receipt")
            and self.l10n_cssk_variable_symbol
        ):
            return self.l10n_cssk_variable_symbol
        return super()._get_invoice_computed_reference()

    def _generate_qr_code(self, silent_errors=False):
        """Expose the document's symbols to the QR generation stack — the
        res.partner.bank hooks never see the move, only communication
        strings, so the symbols travel via context."""
        self.ensure_one()
        symbols = {
            key: value
            for key, value in (
                ("variable_symbol", self.l10n_cssk_variable_symbol),
                ("constant_symbol", self.l10n_cssk_constant_symbol),
                ("specific_symbol", self.l10n_cssk_specific_symbol),
            )
            if value
        }
        move = self.with_context(cssk_payment_symbols=symbols) if symbols else self
        return super(AccountMove, move)._generate_qr_code(
            silent_errors=silent_errors
        )
