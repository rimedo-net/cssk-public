# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Shared helpers for the localization modules of ``sale_order_advance_invoice``.

A localization (``l10n_sk_sale_order_advance_invoice``) declares a spec mapping
advance-invoice *roles* to statutory account *codes* and calls
:func:`apply_advance_invoice_spec`. 16.0 backport: the chart is identified by
the xmlid of its ``account.chart.template`` record.
"""
import calendar
from datetime import date, timedelta


def apply_advance_invoice_spec(env, chart_template_xmlid, spec):
    """Apply ``spec`` to every company on the chart ``chart_template_xmlid``.
    Only empty configuration fields are filled, so it is safe to re-run."""
    chart = env.ref(chart_template_xmlid, raise_if_not_found=False)
    if not chart:
        return
    for company in env["res.company"].search([("chart_template_id", "=", chart.id)]):
        company.with_company(company)._apply_advance_invoice_setup(spec)


def advance_tax_doc_deadline(company, paid_date):
    """Last day to issue the tax document on an advance paid on ``paid_date``.

    * Slovakia: 15 days from the payment or the end of the month it was
      received in, whichever is later (§ 73 ods. 1 písm. b) zákona
      č. 222/2004 Z. z., from 1. 1. 2016).
    * Czech Republic and anywhere else: 15 days.
    """
    fifteen_days = paid_date + timedelta(days=15)
    country = company.account_fiscal_country_id.code or company.country_id.code
    if country == "SK" and paid_date >= date(2016, 1, 1):
        end_of_month = paid_date.replace(
            day=calendar.monthrange(paid_date.year, paid_date.month)[1])
        return max(fifteen_days, end_of_month)
    return fifteen_days
