# Copyright 2026 Rimedo, s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Sandbox and production kept apart (P0-2, P0-3; findings I1, I3).

Nothing may be sent, polled or queried unless ``GET /account`` agrees with the
configured environment and the company's Peppol ID, and a production key works
only in the database it was entered in.
"""

import importlib.util
import os
from unittest.mock import patch

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged

from odoo.addons.edi_ipostar_peppol.models import ipostar_connector

from .test_ipostar import TARGET, UBL, FakeResponse

OWN = "0245:2121891860"


def _load_migration():
    path = os.path.join(
        get_module_path("edi_ipostar_peppol"), "migrations", "18.0.1.3.0",
        "post-migrate.py",
    )
    spec = importlib.util.spec_from_file_location("ipostar_migrate_1_3", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeIpostar:
    """Answers GET /account with ``account`` and records every call."""

    def __init__(self, account):
        self.account = account
        self.calls = []

    def __call__(self, method, url, **kw):
        path = url.split("/api/v1", 1)[1]
        self.calls.append((method, path, kw.get("headers", {}).get("X-API-Key")))
        if path == "/account":
            return FakeResponse(200, self.account)
        if method == "POST" and path == "/invoices":
            return FakeResponse(201, {"id": 77, "status": "QUEUED",
                                      "sandbox": self.account.get("sandbox")})
        if path == "/inbox":
            return FakeResponse(200, {"documents": []})
        if path.startswith("/invoices/"):
            return FakeResponse(200, {"status": "SENT"})
        return FakeResponse(404, {"error": "not_found"})

    def paths(self, method=None):
        return [p for m, p, _k in self.calls if method is None or m == method]


@tagged("post_install", "-at_install")
class TestIpostarEnvironment(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ICP = cls.env["ir.config_parameter"].sudo()
        cls.ICP.set_param("ipostar.sandbox.api_key", "ipk_sandbox")
        cls.ICP.set_param("ipostar.production.api_key", False)
        cls.ICP.set_param("ipostar.environment", False)
        cls.ICP.set_param("web.base.url", "https://erp.example.sk")
        cls.env.company.partner_id.write({"peppol_eas": "0245", "peppol_endpoint": "2121891860"})
        cls.connector = cls.env["ipostar.connector"]
        cls.Message = cls.env["edi.message"]

    def setUp(self):
        super().setUp()
        ipostar_connector._ACCOUNT_CACHE.clear()
        self.addCleanup(ipostar_connector._ACCOUNT_CACHE.clear)

    # helpers ------------------------------------------------------------

    def _queued(self, number="ENV-1"):
        msg = self.Message.create({
            "provider": "ipostar", "direction": "out", "name": number, "state": "queued",
        })
        msg._store_xml(UBL % number, filename="%s.xml" % number)
        return msg

    def _go_production(self):
        settings = self.env["res.config.settings"].create({
            "ipostar_environment": "production",
            "ipostar_production_api_key": "ipk_live",
        })
        settings.execute()

    def _activities(self):
        return self.env["mail.activity"].search([
            ("res_model", "=", "res.partner"),
            ("res_id", "=", self.env.company.partner_id.id),
            ("summary", "=", "iPoštár: nothing is sent or received"),
        ])

    def _cron_send(self, fake):
        with patch(TARGET, side_effect=fake):
            self.Message._cron_send_queued()

    # environment and keys -----------------------------------------------

    def test_sandbox_is_the_default_and_uses_only_its_key(self):
        self.assertEqual(self.connector._get_environment(), "sandbox")
        self.ICP.set_param("ipostar.production.api_key", "ipk_live")
        self.assertEqual(self.connector._get_config()["api_key"], "ipk_sandbox")
        self.ICP.set_param("ipostar.sandbox.api_key", False)
        with self.assertRaisesRegex(Exception, "sandbox environment is not set"):
            self.connector._validate_config()

    def test_production_never_falls_back_to_the_sandbox_key(self):
        self.ICP.set_param("ipostar.environment", "production")
        with self.assertRaisesRegex(Exception, "production environment is not set"):
            self.connector._validate_config()

    def test_the_message_carries_the_environment_from_the_start(self):
        msg = self._queued()
        self.assertEqual(msg.provider_mode, "sandbox")
        self.assertTrue(msg.is_test_mode)
        self.ICP.set_param("ipostar.environment", "production")
        msg = self._queued("ENV-2")
        self.assertEqual(msg.provider_mode, "production")
        self.assertFalse(msg.is_test_mode)

    # the GET /account check ---------------------------------------------

    def test_matching_sandbox_account_sends_and_is_cached(self):
        fake = FakeIpostar({"sandbox": True, "peppol_id": None})
        first, second = self._queued("ENV-1"), self._queued("ENV-2")
        self._cron_send(fake)
        self.assertEqual((first.state, second.state), ("sent", "sent"))
        self.assertEqual(fake.paths(), ["/account", "/invoices", "/invoices"])
        self.assertEqual({k for _m, _p, k in fake.calls}, {"ipk_sandbox"})

    def test_sandbox_key_of_a_production_account_sends_nothing(self):
        """The 2026-11-24 case: the sandbox key's account went live."""
        fake = FakeIpostar({"sandbox": False, "peppol_id": OWN})
        msg = self._queued()
        self._cron_send(fake)
        self.assertEqual(fake.paths("POST"), [])
        self.assertEqual(msg.state, "queued")
        self.assertFalse(msg.send_started_at)
        self.assertIn("production iPoštár account", msg.error_message)
        self.assertEqual(len(self._activities()), 1)
        # Next run: still nothing, and no second activity.
        self._cron_send(fake)
        self.assertEqual(fake.paths("POST"), [])
        self.assertEqual(len(self._activities()), 1)

    def test_direct_send_is_refused_too(self):
        fake = FakeIpostar({"sandbox": False, "peppol_id": OWN})
        msg = self._queued()
        with patch(TARGET, side_effect=fake):
            with self.assertRaises(ipostar_connector.IpostarEnvironmentError):
                self.connector._send_message(msg)
        self.assertEqual(fake.paths("POST"), [])

    def test_wrong_peppol_id_sends_receives_and_queries_nothing(self):
        self._go_production()
        fake = FakeIpostar({"sandbox": False, "peppol_id": "0245:2120000003"})
        msg = self._queued()
        sent = self._queued("ENV-S")
        sent.write({"state": "sent", "provider_interchange_id": "5"})
        self._cron_send(fake)
        with patch(TARGET, side_effect=fake):
            result = self.connector._poll_inbound()
            self.connector._query_status()
        self.assertEqual(fake.paths(), ["/account"])
        self.assertEqual(msg.state, "queued")
        self.assertEqual(sent.state, "sent")
        self.assertEqual(result["messages"], [])
        self.assertIn("not polled", self.ICP.get_param("ipostar.inbound.last_result"))
        self.assertIn("2120000003", self._activities().note)

    def test_production_account_with_the_company_peppol_id_sends(self):
        self._go_production()
        fake = FakeIpostar({"sandbox": False, "peppol_id": "iso6523-actorid-upis::" + OWN})
        msg = self._queued()
        self._cron_send(fake)
        self.assertEqual(fake.paths("POST"), ["/invoices"])
        self.assertEqual({k for _m, _p, k in fake.calls}, {"ipk_live"})
        self.assertEqual((msg.state, msg.provider_mode), ("sent", "production"))

    def test_production_without_peppol_id_on_the_account_is_refused(self):
        self._go_production()
        fake = FakeIpostar({"sandbox": False, "peppol_id": None})
        self._queued()
        self._cron_send(fake)
        self.assertEqual(fake.paths("POST"), [])

    def test_production_key_in_a_sandbox_environment_is_refused(self):
        self._go_production()
        self.ICP.set_param("ipostar.environment", "sandbox")
        self.ICP.set_param("ipostar.sandbox.api_key", "ipk_live_by_mistake")
        fake = FakeIpostar({"sandbox": False, "peppol_id": OWN})
        self._queued()
        self._cron_send(fake)
        self.assertEqual(fake.paths("POST"), [])

    def test_an_answer_without_the_sandbox_flag_is_refused(self):
        fake = FakeIpostar({"peppol_id": OWN})
        self._queued()
        self._cron_send(fake)
        self.assertEqual(fake.paths("POST"), [])

    def test_iPostar_down_leaves_the_queue_alone(self):
        msg = self._queued()
        with patch(TARGET, return_value=FakeResponse(503, {"error": "busy"})):
            self.Message._cron_send_queued()
        self.assertEqual(msg.state, "queued")
        self.assertFalse(self._activities(), "not a mismatch")

    # database binding (P0-3) --------------------------------------------

    def test_saving_the_production_key_binds_it_to_this_database(self):
        self._go_production()
        self.assertEqual(self.ICP.get_param("ipostar.production.database_uuid"),
                         self.ICP.get_param("database.uuid"))
        self.assertEqual(self.ICP.get_param("ipostar.production.web_base_url"),
                         "https://erp.example.sk")
        self.assertFalse(self.connector._binding_problem())
        settings = self.env["res.config.settings"].create({})
        self.assertIn("Bound to this database", settings.ipostar_production_binding)

    def test_a_copy_of_the_database_refuses_production(self):
        self._go_production()
        self.ICP.set_param("database.uuid", "00000000-0000-0000-0000-000000000000")
        fake = FakeIpostar({"sandbox": False, "peppol_id": OWN})
        msg = self._queued()
        self._cron_send(fake)
        with patch(TARGET, side_effect=fake):
            self.connector._poll_inbound()
        self.assertEqual(fake.calls, [], "not even GET /account")
        self.assertEqual(msg.state, "queued")
        self.assertIn("another database", self._activities().note)
        # The administrator confirms deliberately; then it works.
        settings = self.env["res.config.settings"].create({})
        settings.action_ipostar_confirm_binding()
        self._cron_send(fake)
        self.assertEqual(msg.state, "sent")

    def test_another_web_address_refuses_production(self):
        self._go_production()
        self.ICP.set_param("web.base.url", "http://localhost:8069")
        self.assertIn("localhost", self.connector._binding_problem())

    def test_a_neutralized_database_refuses_production(self):
        self._go_production()
        self.ICP.set_param("database.is_neutralized", True)
        fake = FakeIpostar({"sandbox": False, "peppol_id": OWN})
        self._queued()
        self._cron_send(fake)
        self.assertEqual(fake.calls, [])
        self.assertIn("neutralized", self.connector._binding_problem())

    def test_a_production_key_set_behind_the_settings_is_not_bound(self):
        self.ICP.set_param("ipostar.environment", "production")
        self.ICP.set_param("ipostar.production.api_key", "ipk_live")
        self.assertIn("not bound", self.connector._binding_problem())

    # Test connection -----------------------------------------------------

    def test_test_connection_names_environment_and_peppol_ids(self):
        settings = self.env["res.config.settings"].create({})
        with patch(TARGET, side_effect=FakeIpostar({"sandbox": True, "peppol_id": None})):
            action = settings.action_ipostar_test_connection()
        params = action["params"]
        self.assertEqual(params["type"], "success")
        self.assertIn("Environment set in Odoo: sandbox", params["message"])
        self.assertIn(OWN, params["message"])
        with patch(TARGET, side_effect=FakeIpostar({"sandbox": False, "peppol_id": OWN})):
            action = settings.action_ipostar_test_connection()
        params = action["params"]
        self.assertEqual(params["type"], "danger")
        self.assertIn("iPoštár account: production", params["message"])
        self.assertIn("MISMATCH", params["message"])

    # upgrade of an existing installation --------------------------------

    def test_the_old_key_moves_to_the_sandbox_slot_and_fails_safe(self):
        self.ICP.set_param("ipostar.sandbox.api_key", False)
        self.ICP.set_param("ipostar.environment", False)
        self.ICP.set_param("ipostar.api_key", "ipk_old")
        self.ICP.set_param("ipostar.api_key.parked_2026_11_24", "ipk_parked")
        self.env.flush_all()
        _load_migration().migrate(self.env.cr, "18.0.1.2.0")
        self.env.registry.clear_cache()
        self.assertEqual(self.ICP.get_param("ipostar.environment"), "sandbox")
        self.assertEqual(self.ICP.get_param("ipostar.sandbox.api_key"), "ipk_old")
        self.assertFalse(self.ICP.get_param("ipostar.api_key"))
        self.assertEqual(self.ICP.get_param("ipostar.api_key.parked_2026_11_24"), "ipk_parked")
        # The old key in fact belongs to the live account: nothing leaves.
        fake = FakeIpostar({"sandbox": False, "peppol_id": OWN})
        self._queued()
        self._cron_send(fake)
        self.assertEqual(fake.paths("POST"), [])
