=========
Changelog
=========

All notable changes to **sale_order_advance_invoice** are documented here.
Versioning follows the Odoo manifest (``18.0.x.y.z``); format follows Keep a Changelog.

[Unreleased]
------------

[18.0.2.9.0] — 2026-12-15
-------------------------

Changed
~~~~~~~

- Brought level with the 19.0 series (19.0.2.9.0): itemised advances, deductions by
  what was paid and documented per VAT rate, advance exchange rate on the final
  invoice, payment date from the payment itself, wire transfer as the fallback
  provider, clearing transfers, activity menu entry, journal and account names
  per language.
- The statutory deadline for the tax document differs by country: 15 days in
  the Czech Republic, the later of 15 days and the month end in Slovakia.

Fixed
~~~~~

- A user who is not an administrator can register a payment on an advance.
- The quotation report no longer fails to load on builds where core extended
  the signature condition.

