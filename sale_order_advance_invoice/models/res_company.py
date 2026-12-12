# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    advance_invoice_journal_id = fields.Many2one(
        "account.journal",
        string="Advance Invoices Journal",
        domain="[('company_id', '=', id), ('type', 'in', ('sale', 'general'))]",
        check_company=True,
        help="Journal of the tax documents raised on received advance payments.",
    )
    advance_received_account_id = fields.Many2one(
        "account.account",
        string="Advance Clearing Account",
        domain="[('reconcile', '=', True)]",
        check_company=True,
        help="Reconcilable clearing/transit account used to match the advance "
        "payment against its tax document. Both the payment and the receivable "
        "side of the tax document are posted here and reconciled together.",
    )
    advance_tax_doc_account_id = fields.Many2one(
        "account.account",
        string="Received Advance Account (short-term)",
        check_company=True,
        help="Account carrying the net (ex-VAT) received advance until it is "
        "settled on the final invoice. Used on the tax-document income line and "
        "on the settlement deduction line. Short-term received advances.",
    )
    advance_tax_doc_account_lt_id = fields.Many2one(
        "account.account",
        string="Received Advance Account (long-term)",
        check_company=True,
        help="As the short-term received-advance account, but for advances that "
        "are settled after more than one year (long-term received advances).",
    )

    def _resolve_advance_account(self, code):
        """Resolve a statutory account ``code`` to a record of this company."""
        self.ensure_one()
        if not code:
            return self.env["account.account"]
        return self.env["account.account"].search(
            [("code", "=", code), ("company_id", "=", self.id)], limit=1)

    def _apply_advance_invoice_setup(self, spec):
        """Fill empty advance-invoice settings from a localization ``spec``.
        Idempotent and non-destructive: only unset fields are written."""
        field_by_role = {
            "received_clearing": "advance_received_account_id",
            "tax_doc_st": "advance_tax_doc_account_id",
            "tax_doc_lt": "advance_tax_doc_account_lt_id",
        }
        accounts_spec = spec.get("accounts", {})
        for company in self:
            created = company._ensure_advance_accounts(spec)
            vals = {}
            for role, field in field_by_role.items():
                if company[field]:
                    continue
                code = accounts_spec.get(role)
                account = created.get(code) or company._resolve_advance_account(code)
                if account:
                    vals[field] = account.id
            if not company.advance_invoice_journal_id:
                journal = company._get_or_create_advance_invoice_journal(spec)
                if journal:
                    vals["advance_invoice_journal_id"] = journal.id
            elif (spec.get("journal_name")
                    and company.advance_invoice_journal_id.name == "Tax Documents for Advance Invoices"):
                company.advance_invoice_journal_id.sudo().name = spec["journal_name"]
            if vals:
                company.write(vals)

    def _ensure_advance_accounts(self, spec):
        """Create the accounts of ``spec['create_accounts']`` the chart lacks
        (the reconcilable clearing account). Returns ``{code: account}``."""
        self.ensure_one()
        Account = self.env["account.account"]
        created = {}
        for acc in spec.get("create_accounts", []):
            existing = self._resolve_advance_account(acc["code"])
            if existing:
                created[acc["code"]] = existing
                continue
            created[acc["code"]] = Account.create({
                "name": acc.get("name", acc["code"]),
                "code": acc["code"],
                "account_type": acc.get("account_type", "asset_receivable"),
                "reconcile": acc.get("reconcile", True),
                "company_id": self.id,
            })
        return created

    ADVANCE_JOURNAL_XMLID = ("sale_order_advance_invoice", "advance_invoice_journal")

    @api.model
    def _advance_invoice_journal_ensure_xmlid(self):
        """Give the installing company's TDADV journal the module's xmlid,
        adopting a journal that already exists rather than inserting another.
        Every other company gets its own journal as well."""
        module, name = self.ADVANCE_JOURNAL_XMLID
        IMD = self.env["ir.model.data"].sudo()
        existing = IMD.search([("module", "=", module), ("name", "=", name)], limit=1)
        main = self.env.company
        if not (existing and self.env["account.journal"].browse(existing.res_id).exists()):
            if main.chart_template_id or main.advance_invoice_journal_id:
                journal = (main.advance_invoice_journal_id
                           or main._get_or_create_advance_invoice_journal({}))
                if existing:
                    existing.write({"model": "account.journal", "res_id": journal.id})
                else:
                    IMD.create({"module": module, "name": name, "model": "account.journal",
                                "res_id": journal.id, "noupdate": True})
        for company in self.sudo().search([("advance_invoice_journal_id", "=", False)]):
            if company.chart_template_id:
                company.advance_invoice_journal_id = company._get_or_create_advance_invoice_journal({})

    def _get_or_create_advance_invoice_journal(self, spec):
        """The dedicated journal of advance tax documents, created if missing.

        16.0: a customer invoice must live in a *sale* journal (core
        constraint), so the journal is created as one; the settings accept a
        general journal as 19.0 does."""
        self.ensure_one()
        code = spec.get("journal_code", "TDADV")
        Journal = self.env["account.journal"].sudo()
        journal = Journal.search([("company_id", "=", self.id), ("code", "=", code)], limit=1)
        default_name = "Tax Documents for Advance Invoices"
        if journal:
            # the generic journal comes first; a localization names it afterwards
            if spec.get("journal_name") and journal.name == default_name:
                journal.name = spec["journal_name"]
            return journal
        return Journal.create({
            "name": spec.get("journal_name", default_name),
            "code": code,
            "type": "sale",
            "company_id": self.id,
        })
