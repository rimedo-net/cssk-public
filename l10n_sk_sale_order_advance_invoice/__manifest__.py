# Copyright Data Dance s.r.o.
# Copyright 2026 rimedo s.r.o (backport to 16.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
{
    "name": "Advance Invoices - Slovak Localization",
    "version": "16.0.1.1.0",
    "summary": "Slovak chart wiring for advance invoices (preddavkové faktúry)",
    "author": "Data Dance s.r.o., rimedo s.r.o",
    "website": "https://github.com/rimedo-net/cssk-public",
    "license": "AGPL-3",
    "category": "Accounting/Localizations",
    "depends": ["sale_order_advance_invoice", "l10n_sk"],
    "data": ["data/advance_setup.xml"],
    "installable": True,
    "auto_install": True,
}
