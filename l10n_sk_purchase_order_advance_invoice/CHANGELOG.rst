=========
Changelog
=========

All notable changes to **l10n_sk_purchase_order_advance_invoice** are documented here.
Versioning follows the Odoo manifest (``18.0.x.y.z``); format follows Keep a Changelog.

[Unreleased]
------------

[18.0.1.0.3] — 2026-12-15
-------------------------

Changed
~~~~~~~

- Brought level with the 19.0 series (19.0.1.0.3): companies whose chart is loaded
  later are wired too, and the journal and accounts carry Slovak, Czech and
  English names.

[18.0.1.0.0] — 2026-07-15
-------------------------

Added
~~~~~

- Initial release: statutory chart wiring (clearing 314001, net 314000,
  journal PDADV) for the received advance-invoice flow.
