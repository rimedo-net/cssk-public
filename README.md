# cssk-public – 16.0

Backport of the advance invoice modules from the `19.0` branch to Odoo 16.0.
Module names, field (column) names, models and XML ids are the same as in
19.0, so a later upgrade needs no renaming.

| Module | Version | Notes |
|---|---|---|
| `sale_order_advance_invoice` | 16.0.2.8.1 | Advance invoice as its own sales document, payment registration, tax document on the received payment, deduction on the final invoice per tax rate. |
| `l10n_sk_sale_order_advance_invoice` | 16.0.1.1.0 | Slovak chart wiring: journal TDADV, accounts 324001 (created), 324000, 475000. |

Differences from 19.0:

* the TDADV journal is of type `sale` (16.0 core does not allow a customer
  invoice in a general journal);
* taxes of a non-itemised advance line come from the order's lines (the
  Advance product is shared between companies), then the company default;
* "Link Advance Invoices" is in the invoice's Action menu;
* hooks for customizations: `_prepare_advance_invoice_values`,
  `_get_advance_payment_reference`, `_prepare_advance_tax_document_values`;
* the numbering sequence `sale.order.advance` is `noupdate` (configuration);
* not ported: multi-currency revaluation, portal templates, mail template,
  bank-statement payment matching, saldo XLSX, purchase advances.
