# Copyright 2026 Rimedo, s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""No automatic retry after an uncertain send (P0-4, finding I8).

A request that went out and got no definite answer may have been stored by
iPoštár; sending it again would put a second tax document at the customer.
Only what certainly never arrived (no connection, 402/429/503) is retried.
"""

from unittest.mock import patch

import requests
from urllib3.exceptions import MaxRetryError, NewConnectionError

from odoo.tests import TransactionCase, tagged

from .test_ipostar import TARGET, UBL, FakeResponse, skip_environment_check


@tagged("post_install", "-at_install")
class TestUncertainSend(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("ipostar.sandbox.api_key", "ipk_test")
        cls.Message = cls.env["edi.message"]

    def setUp(self):
        super().setUp()
        skip_environment_check(self)

    def _queued(self, number):
        msg = self.Message.create({
            "provider": "ipostar", "direction": "out", "name": number, "state": "queued",
        })
        msg._store_xml(UBL % number, filename="%s.xml" % number)
        return msg

    def _two_cron_runs(self, outcome):
        """Run the send cron twice; ``outcome`` answers (or raises for) every
        POST. Returns the number of POSTs."""
        posts = []

        def fake(method, url, **kw):
            posts.append(url)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with patch(TARGET, side_effect=fake):
            self.Message._cron_send_queued()
            self.Message._cron_send_queued()
        return len(posts)

    def _assert_unknown(self, msg):
        self.assertEqual(msg.state, "error")
        self.assertEqual(msg.blocking_level, "error")
        # Kept: the invoice stays locked (rdo_edi_peppol reads exactly this).
        self.assertTrue(msg.send_started_at)
        self.assertIn("Outcome unknown", msg.error_message)
        self.assertIn("iPoštár portal", msg.error_message)

    def test_read_timeout_is_not_sent_again(self):
        msg = self._queued("U-TIMEOUT")
        posts = self._two_cron_runs(requests.exceptions.ReadTimeout("read timed out"))
        self.assertEqual(posts, 1)
        self._assert_unknown(msg)

    def test_server_errors_are_not_sent_again(self):
        for status in (500, 502, 504):
            msg = self._queued("U-%s" % status)
            posts = self._two_cron_runs(FakeResponse(status, {"error": "bad gateway"}))
            self.assertEqual(posts, 1, status)
            self._assert_unknown(msg)

    def test_a_connection_dropped_after_sending_is_unknown(self):
        msg = self._queued("U-RESET")
        posts = self._two_cron_runs(
            requests.exceptions.ConnectionError("Connection aborted: RemoteDisconnected"))
        self.assertEqual(posts, 1)
        self._assert_unknown(msg)

    def test_no_connection_stays_queued(self):
        msg = self._queued("U-REFUSED")
        refused = requests.exceptions.ConnectionError(MaxRetryError(
            None, "https://ipostar.app/api/v1/invoices",
            NewConnectionError(None, "Connection refused")))
        posts = self._two_cron_runs(refused)
        self.assertEqual(posts, 2, "certainly not sent: tried again")
        self.assertEqual(msg.state, "queued")
        self.assertFalse(msg.send_started_at)

    def test_connect_timeout_stays_queued(self):
        msg = self._queued("U-CONNECT")
        self._two_cron_runs(requests.exceptions.ConnectTimeout("connect timed out"))
        self.assertEqual(msg.state, "queued")

    def test_refusals_stay_queued(self):
        for status in (429, 402, 503):
            msg = self._queued("U-%s" % status)
            self._two_cron_runs(FakeResponse(status, {"error": "busy"}))
            self.assertEqual(msg.state, "queued", status)
            self.assertFalse(msg.send_started_at)
            msg.state = "draft"  # out of the way of the next status
