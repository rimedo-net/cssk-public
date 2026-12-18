# -*- coding: utf-8 -*-
"""The invoice line shows 1:1 what goes out.

The line text (``account.move.line.name``) is decided once, when the line gets
its product or comes from an order. The PDF prints it and the Peppol UBL and
the Factur-X Odoo embeds in every PDF send it, unchanged: nothing is stripped
or joined on the way out.

Company setting *Product name in invoice line text*
(``l10n_sk_line_text_product_name``, off by default):

* **off** – a customer invoice line gets the product's sales description;
  the product name (without ``[code]``) only when the product has none. A line
  from a sales or purchase order keeps the order's text without the product
  Odoo would put in front of it: Odoo's default order text
  (``[code] Product`` + description) becomes the description, a rewritten text
  stays as typed. The e-invoice item name (BT-153) and description (BT-154)
  are both exactly the line text.
* **on** – Odoo's standard everywhere: ``[code] Product`` + description in the
  line, the product name as e-invoice item name.

The importing side (a received credit note linked to its invoice) is in
``account_edi_ubl.py``.
"""

from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    l10n_sk_line_text_product_name = fields.Boolean(
        string="Product name in invoice line text",
        default=False,
        help="Off: an invoice line shows the product's sales description, the "
        "product name (without code) only when there is none; text from an "
        "order is kept without the product. What the line shows is what is "
        "printed and sent by Peppol, 1:1.\n"
        "On: Odoo standard – [code] Product + description in the line, the "
        "product name as e-invoice item name.",
    )


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    l10n_sk_line_text_product_name = fields.Boolean(
        related="company_id.l10n_sk_line_text_product_name", readonly=False)


def _product_title(product):
    """The product name as a customer reads it: no ``[code]``."""
    return (product.with_context(display_default_code=False).display_name
            or product.name or "").strip()


def _strip_product_lines(text, names):
    """``text`` without the leading lines that only name the product."""
    lines = (text or "").splitlines()
    while lines and lines[0].strip() in names:
        lines.pop(0)
    return "\n".join(lines).strip()


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def _l10n_sk_product_in_text(self, company=None):
        company = company or self.company_id or self.move_id.company_id or self.env.company
        # The rule is for Slovak companies; another company in the same
        # database keeps Odoo's own line text.
        return company.country_id.code != "SK" or company.l10n_sk_line_text_product_name

    def _l10n_sk_default_line_text(self):
        """The text a product line gets by itself."""
        self.ensure_one()
        lang = self.move_id.partner_id.lang or self.partner_id.lang
        product = self.product_id.with_context(lang=lang) if lang else self.product_id
        return (product.description_sale or "").strip() or _product_title(product)

    def _compute_name(self):
        lines = self.filtered(
            lambda line: line.display_type == "product" and line.product_id
            and line.journal_id.type == "sale" and not line.move_id.inalterable_hash
            and not line._l10n_sk_product_in_text()
        )
        # The name is computed again whenever the customer or the payment
        # reference of the invoice changes. Core then replaces only a text it
        # made itself, or the text of another product; so does this.
        typed = {}
        for line in lines:
            origin = line._origin
            if (line.name and origin.product_id == line.product_id
                    and origin.name != origin._l10n_sk_default_line_text()):
                typed[line] = line.name
        super()._compute_name()
        for line in lines:
            line.name = typed.get(line) or line._l10n_sk_default_line_text()

    @api.model
    def _get_journal_items_full_name(self, name, display_name):
        """An order line becoming an invoice line (sale and purchase)."""
        if self._l10n_sk_product_in_text(self.env.company):
            return super()._get_journal_items_full_name(name, display_name)
        display_name = (display_name or "").strip()
        title = display_name
        if title.startswith("[") and "] " in title:
            title = title.split("] ", 1)[1].strip()
        text = _strip_product_lines(name, {display_name, title} - {""})
        return text or title or (name or "").strip()


class AccountEdiXmlUblBis3(models.AbstractModel):
    _inherit = "account.edi.xml.ubl_bis3"

    def _ubl_add_line_item_name_description_nodes(self, vals):
        super()._ubl_add_line_item_name_description_nodes(vals)
        base_line = vals["line_vals"]["base_line"]
        if base_line.get("_removed_tax_data"):
            return
        line = base_line.get("record")
        if not line or getattr(line, "_name", "") != "account.move.line":
            return
        text = (line.name or "").strip()
        if not text or line._l10n_sk_product_in_text():
            return
        item_node = vals["item_node"]
        item_node["cbc:Name"] = {"_text": text}
        item_node["cbc:Description"] = {"_text": text}


class AccountMoveLineCii(models.Model):
    """Factur-X (CII) item texts, read by ``data/cii_templates.xml``."""
    _inherit = "account.move.line"

    def _l10n_sk_cii_item_name(self):
        text = (self.name or "").strip()
        if text and not self._l10n_sk_product_in_text():
            return text
        return self.product_id.name or text

    def _l10n_sk_cii_item_description(self):
        text = (self.name or "").strip()
        if not text:
            return False
        if not self._l10n_sk_product_in_text():
            return text
        return text if text != self.product_id.name else False
