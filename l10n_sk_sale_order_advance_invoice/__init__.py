# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from . import models

SK_CHART_XMLID = "l10n_sk.sk_chart_template"

SK_SPEC = {
    "journal_code": "TDADV",
    "journal_name": "Faktúry k prijatým platbám",
    "create_accounts": [
        {
            "code": "324001",
            "name": "Prijaté preddavky – zúčtovanie (daňový doklad)",
            "account_type": "asset_receivable",
            "reconcile": True,
        },
    ],
    "accounts": {
        "received_clearing": "324001",  # reconcilable clearing / transit
        "tax_doc_st": "324000",         # Prijaté preddavky (short-term)
        "tax_doc_lt": "475000",         # Dlhodobé prijaté preddavky (long-term)
    },
}
