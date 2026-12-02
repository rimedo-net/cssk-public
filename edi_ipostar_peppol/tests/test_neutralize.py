# Copyright 2026 Rimedo, s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""A neutralized copy of production sends nothing (P0-3, finding I4)."""

from odoo.modules.neutralize import neutralize_database
from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_open


@tagged("post_install", "-at_install")
class TestNeutralize(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ICP = cls.env["ir.config_parameter"].sudo()
        cls.crons = (
            cls.env.ref("edi_base.cron_edi_send_queued")
            | cls.env.ref("edi_ipostar_peppol.cron_ipostar_get_messages")
            | cls.env.ref("edi_ipostar_peppol.cron_ipostar_query_status")
        )

    def setUp(self):
        super().setUp()
        # As on production: live account, bound, crons on, auto-send on.
        settings = self.env["res.config.settings"].create({
            "ipostar_environment": "production",
            "ipostar_sandbox_api_key": "ipk_sandbox",
            "ipostar_production_api_key": "ipk_live",
        })
        settings.execute()
        self.ICP.set_param("ipostar.api_key.parked_2026_11_24", "ipk_parked")
        self.crons.write({"active": True})
        self.env.company.peppol_auto_send = True
        Message = self.env["edi.message"]
        self.out = {
            state: Message.create({"provider": "ipostar", "direction": "out",
                                   "name": state, "state": state})
            for state in ("ready", "queued", "sending", "sent", "error")
        }
        self.out["sending"].send_started_at = "2026-12-01 10:00:00"
        self.inbound = Message.create({"provider": "ipostar", "direction": "in",
                                       "name": "in", "state": "received"})
        self.env.flush_all()

    def _run(self, module):
        with file_open("%s/data/neutralize.sql" % module) as sql:
            self.env.cr.execute(sql.read())
        self.env.invalidate_all()
        self.env.registry.clear_cache()

    def test_ipostar_neutralize_deletes_keys_and_disables_crons(self):
        self._run("edi_ipostar_peppol")
        for key in ("ipostar.sandbox.api_key", "ipostar.production.api_key",
                    "ipostar.api_key.parked_2026_11_24",
                    "ipostar.production.database_uuid",
                    "ipostar.production.web_base_url"):
            self.assertFalse(self.ICP.get_param(key), key)
        self.assertEqual(self.ICP.get_param("ipostar.environment"), "sandbox")
        self.assertFalse(self.env.ref("edi_ipostar_peppol.cron_ipostar_get_messages").active)
        self.assertFalse(self.env.ref("edi_ipostar_peppol.cron_ipostar_query_status").active)
        self.assertFalse(self.env.company.peppol_auto_send)

    def test_edi_base_neutralize_empties_the_queue(self):
        self._run("edi_base")
        self.assertFalse(self.env.ref("edi_base.cron_edi_send_queued").active)
        states = {name: msg.state for name, msg in self.out.items()}
        self.assertEqual(states, {
            "ready": "draft", "queued": "draft", "sending": "draft",
            "sent": "sent", "error": "error",
        })
        self.assertFalse(self.out["sending"].send_started_at)
        self.assertEqual(self.inbound.state, "received")

    def test_odoo_neutralize_leaves_nothing_that_could_send(self):
        neutralize_database(self.env.cr)
        self.env.invalidate_all()
        self.env.registry.clear_cache()
        self.assertFalse(any(self.crons.mapped("active")))
        self.assertEqual(self.env["edi.message"].search_count([
            ("direction", "=", "out"), ("state", "in", ("ready", "queued", "sending")),
        ]), 0)
        self.assertFalse(self.ICP.get_param("ipostar.production.api_key"))
        # Even with a key typed in again, production is refused here.
        self.ICP.set_param("ipostar.environment", "production")
        self.assertIn("neutralized", self.env["ipostar.connector"]._binding_problem())
