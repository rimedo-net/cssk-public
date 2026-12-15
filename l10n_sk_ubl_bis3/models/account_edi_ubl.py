# -*- coding: utf-8 -*-
"""Import fix: the supplier's IBAN from a received UBL.

Odoo 18.0 (``account_edi_ubl_cii``, the ``collected_values`` importer) looks
the partner up under ``collected_values['customer']``, but the importer
stores it in ``collected_values['customer_values']['customer']``. The partner
is therefore always missing there, and ``PayeeFinancialAccount/ID`` (BT-84)
never reaches the bill: a received e-invoice comes in without the account to
pay it to. Expose the partner under the key the bank lookup reads.

A received credit note is linked to the invoice it corrects
(``cac:BillingReference``, BT-25); Odoo 18.0 reads the reference nowhere.
"""
from odoo import _, models


class AccountEdiUBL(models.AbstractModel):
    _inherit = 'account.edi.ubl'

    def _import_ubl_retrieve_partner_bank(self, collected_values):
        if not collected_values.get('customer'):
            partner = (collected_values.get('customer_values') or {}).get('customer')
            if not partner:
                # A partner the importer has just created is only in to_write.
                partner_id = (collected_values.get('to_write') or {}).get('partner_id')
                partner = self.env['res.partner'].browse(partner_id) if partner_id else None
            if partner:
                collected_values['customer'] = partner
        return super()._import_ubl_retrieve_partner_bank(collected_values)

    def _import_ubl_invoice_add_ref(self, collected_values):
        super()._import_ubl_invoice_add_ref(collected_values)
        self._l10n_sk_import_link_original(collected_values)

    def _l10n_sk_import_customer(self, collected_values):
        partner = (collected_values.get('customer_values') or {}).get('customer')
        if not partner:
            partner_id = (collected_values.get('to_write') or {}).get('partner_id')
            partner = self.env['res.partner'].browse(partner_id) if partner_id else None
        return partner or collected_values['invoice'].partner_id

    def _l10n_sk_import_link_original(self, collected_values):
        """Link a credit note to the one invoice it names: same company and
        partner, the vendor's number in ``ref`` (bills) or our number in
        ``name`` (customer invoices). None or several: not linked, said in
        the import log."""
        invoice = collected_values['invoice']
        if not collected_values.get('is_refund') or invoice.reversed_entry_id:
            return
        number = collected_values['tree'].findtext(
            './{*}BillingReference/{*}InvoiceDocumentReference/{*}ID')
        partner = self._l10n_sk_import_customer(collected_values)
        if not number or not partner:
            return
        inbound = collected_values['odoo_document_type'] != 'sale'
        originals = self.env['account.move'].search([
            ('company_id', '=', invoice.company_id.id),
            ('move_type', '=', 'in_invoice' if inbound else 'out_invoice'),
            ('commercial_partner_id', '=', partner.commercial_partner_id.id),
            ('ref' if inbound else 'name', '=', number.strip()),
            ('id', '!=', invoice.id),
        ], limit=2)
        logs = collected_values['logs']
        if len(originals) == 1:
            collected_values['to_write']['reversed_entry_id'] = originals.id
            logs.append(_("Credit note for %s, linked.", originals.display_name))
        elif not originals:
            logs.append(_("Credit note for invoice %s, which is not in Odoo (yet).", number))
        else:
            logs.append(_("Credit note for invoice %s: more than one matching invoice, not linked.", number))
