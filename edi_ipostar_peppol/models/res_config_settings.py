# Copyright 2026 Rimedo, s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .ipostar_connector import (
    PARAM_API_KEY,
    PARAM_BOUND_AT,
    PARAM_BOUND_BY,
    PARAM_BOUND_URL,
    PRODUCTION,
    SANDBOX,
    IpostarApiError,
)


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ipostar_environment = fields.Selection(
        [(SANDBOX, "Sandbox (test)"), (PRODUCTION, "Production")],
        string="iPoštár environment",
        config_parameter="ipostar.environment",
        default=SANDBOX,
        help="Which iPoštár account Odoo works with. Each environment has its "
        "own key, and switching never uses the other one. Before anything is "
        "sent or received iPoštár must confirm the same environment and the "
        "company's Peppol ID; otherwise nothing leaves.",
    )
    ipostar_sandbox_api_key = fields.Char(
        string="Sandbox API key",
        config_parameter=PARAM_API_KEY[SANDBOX],
        help="X-API-Key of the iPoštár sandbox account (starts with ipk_).",
    )
    ipostar_production_api_key = fields.Char(
        string="Production API key",
        config_parameter=PARAM_API_KEY[PRODUCTION],
        help="X-API-Key of the production iPoštár account. Saving it binds it "
        "to this database; a copy of the database will not use it.",
    )
    ipostar_production_binding = fields.Char(
        string="Production key binding",
        compute="_compute_ipostar_production_binding",
    )
    ipostar_base_url = fields.Char(
        string="iPoštár API URL",
        config_parameter="ipostar.base_url",
        default="https://ipostar.app/api/v1",
    )
    ipostar_lookback_days = fields.Integer(
        string="First poll look-back (days)",
        config_parameter="ipostar.inbound.lookback_days",
        default=7,
        help="How far back the very first poll reads the iPoštár inbox, or any "
        "poll after \"Last successful poll\" has been cleared. Later polls "
        "read from the last successful poll.",
    )
    ipostar_inbound_last_success = fields.Datetime(
        string="Last successful poll",
        config_parameter="ipostar.inbound.last_success",
        help="When a poll last saw the whole inbox and stored every new "
        "document. The next poll reads from one day before this, however long "
        "ago it was, so an outage loses nothing. Set it earlier to read an "
        "older period again; documents already in Odoo are skipped.",
    )
    ipostar_inbound_last_result = fields.Char(
        string="Last poll",
        compute="_compute_ipostar_inbound_last_result",
        help="Outcome of the most recent inbound poll. INCOMPLETE means some "
        "documents were not stored; the same period is read again next time.",
    )
    ipostar_pdf_preview = fields.Selection(
        [
            ("missing", "When the invoice has no PDF"),
            ("always", "Always"),
            ("never", "Never"),
        ],
        string="iPoštár PDF preview",
        config_parameter="ipostar.inbound.pdf_preview",
        default="missing",
        help="Attach iPoštár's readable PDF preview of a received e-invoice "
        "to the vendor bill. By default only when the sender embedded no PDF "
        "of their own.",
    )
    # Same definition as edi_epostak_peppol, so either module can show it.
    peppol_transport = fields.Selection(
        selection="_selection_peppol_transport",
        string="Peppol Transport",
        config_parameter="peppol.transport",
        help="Which installed EDI provider carries Peppol documents.",
    )

    def _compute_ipostar_inbound_last_result(self):
        # Not a config_parameter field: saving the settings would write the
        # value loaded with the form back over a newer one.
        value = self.env["ir.config_parameter"].sudo().get_param(
            "ipostar.inbound.last_result") or False
        for settings in self:
            settings.ipostar_inbound_last_result = value

    def _compute_ipostar_production_binding(self):
        ICP = self.env["ir.config_parameter"].sudo()
        connector = self.env["ipostar.connector"]
        if not ICP.get_param(PARAM_API_KEY[PRODUCTION]):
            text = _("No production key.")
        else:
            problem = connector._binding_problem()
            if problem:
                text = problem
            else:
                text = _(
                    "Bound to this database (%(url)s) on %(at)s UTC by %(by)s.",
                    url=ICP.get_param(PARAM_BOUND_URL) or "-",
                    at=ICP.get_param(PARAM_BOUND_AT) or "-",
                    by=ICP.get_param(PARAM_BOUND_BY) or "-",
                )
        for settings in self:
            settings.ipostar_production_binding = text

    @api.model
    def _selection_peppol_transport(self):
        return self.env["edi.message"]._selection_provider()

    def set_values(self):
        ICP = self.env["ir.config_parameter"].sudo()
        before = (ICP.get_param(PARAM_API_KEY[PRODUCTION]) or "").strip()
        super().set_values()
        after = (ICP.get_param(PARAM_API_KEY[PRODUCTION]) or "").strip()
        connector = self.env["ipostar.connector"]
        if after != before:
            # A production key is bound to the database it is entered in.
            if after:
                connector._bind_production_key()
            else:
                connector._unbind_production_key()
        connector._clear_account_cache()

    def action_ipostar_confirm_binding(self):
        """Bind the production key to this database again, deliberately."""
        self.ensure_one()
        self.execute()
        connector = self.env["ipostar.connector"]
        if not self.env["ir.config_parameter"].sudo().get_param(PARAM_API_KEY[PRODUCTION]):
            return self._ipostar_notification(
                _("No production key to bind."), "warning")
        connector._bind_production_key()
        return self._ipostar_notification(
            _("The production key is now bound to this database."), "success")

    @api.model
    def _ipostar_notification(self, message, kind, title=None):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": title or _("iPoštár"),
                "message": message,
                "type": kind,
                "sticky": kind != "success",
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }

    def action_ipostar_test_connection(self):
        """Ask iPoštár and say plainly whether it matches the settings."""
        self.ensure_one()
        self.execute()
        connector = self.env["ipostar.connector"]
        try:
            cfg = connector._validate_config()
        except UserError as e:
            return self._ipostar_notification(str(e), "danger")
        environment = connector._environment_label(cfg["environment"])
        own = connector._company_participant() or _("not set")
        try:
            account, problem = connector._check_environment(cfg, refresh=True)
        except IpostarApiError as e:
            return self._ipostar_notification(
                _("iPoštár could not be asked (%(environment)s key): %(error)s",
                  environment=environment, error=e),
                "danger", title=_("iPoštár: no answer"))
        if account:
            sandbox = account.get("sandbox")
            account_env = (
                connector._environment_label(SANDBOX if sandbox else PRODUCTION)
                if isinstance(sandbox, bool) else _("unknown")
            )
            lines = [
                _("Environment set in Odoo: %s", environment),
                _("iPoštár account: %s", account_env),
                _("Peppol ID of the account: %s", account.get("peppol_id") or _("none")),
                _("Peppol ID of the company: %s", own),
            ]
        else:
            lines = [_("Environment set in Odoo: %s", environment)]
        if problem:
            lines.append(_("MISMATCH – nothing is sent or received: %s", problem))
            return self._ipostar_notification(
                "\n".join(lines), "danger", title=_("iPoštár: mismatch"))
        lines.append(_("Match – documents are sent and received in %s.", environment))
        return self._ipostar_notification(
            "\n".join(lines), "success", title=_("iPoštár: connection OK"))
