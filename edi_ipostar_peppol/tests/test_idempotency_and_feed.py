# Copyright 2026 Rimedo, s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Idempotency-Key on POST /invoices and the GET /invoices change feed
(iPoštár API as documented on 2026-12-02)."""

from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.edi_base.exceptions import RetryableJobError

from .test_ipostar import TARGET, UBL, FakeResponse, skip_environment_check


@tagged("post_install", "-at_install")
class TestIdempotency(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("ipostar.sandbox.api_key", "ipk_test")
        cls.connector = cls.env["ipostar.connector"]
        cls.Message = cls.env["edi.message"]

    def setUp(self):
        super().setUp()
        skip_environment_check(self)

    def _queued(self, number, xml=None):
        msg = self.Message.create({
            "provider": "ipostar", "direction": "out", "name": number, "state": "queued",
        })
        msg._store_xml(xml or UBL % number, filename="%s.xml" % number)
        return msg

    def _send(self, msg, answer):
        calls = []

        def fake(method, url, **kw):
            calls.append(kw.get("headers") or {})
            return answer

        with patch(TARGET, side_effect=fake):
            self.connector._send_message(msg)
        return calls

    def test_every_send_carries_a_key_from_the_document_bytes(self):
        a = self._queued("IK-1")
        b = self._queued("IK-2")
        ok = FakeResponse(201, {"id": 1, "status": "QUEUED", "sandbox": True})
        key_a = self._send(a, ok)[0]["Idempotency-Key"]
        key_b = self._send(b, ok)[0]["Idempotency-Key"]
        self.assertTrue(key_a.startswith("odoo-"))
        self.assertLessEqual(len(key_a), 200)
        self.assertNotIn(" ", key_a)
        self.assertNotEqual(key_a, key_b)
        # The same bytes again (a human "Send again"): the same key.
        a.write({"state": "queued", "provider_interchange_id": False})
        self.assertEqual(self._send(a, ok)[0]["Idempotency-Key"], key_a)

    def test_a_replayed_answer_is_noted_and_adopted(self):
        msg = self._queued("IK-REPLAY")
        self._send(msg, FakeResponse(
            200, {"id": 77, "status": "SENT", "sandbox": True},
            headers={"Idempotent-Replayed": "true"},
        ))
        self.assertEqual(msg.provider_interchange_id, "77")
        self.assertEqual(msg.state, "done")
        self.assertTrue(any(
            "not sent or billed again" in (m.body or "") for m in msg.message_ids))

    def test_duplicate_invoice_ref_follows_the_original(self):
        msg = self._queued("IK-DUP")
        self._send(msg, FakeResponse(409, {
            "error": "DUPLICATE_INVOICE_REF", "message": "duplicate", "id": 501,
        }))
        self.assertEqual(msg.state, "sent")
        self.assertEqual(msg.provider_interchange_id, "501")
        self.assertEqual(msg.blocking_level, "warning")
        self.assertIn("501", msg.error_message)
        self.assertFalse(msg.send_started_at)

    def test_key_in_progress_is_retried(self):
        msg = self._queued("IK-BUSY")
        answer = FakeResponse(
            409, {"error": "IDEMPOTENCY_IN_PROGRESS"}, headers={"Retry-After": "5"})
        with patch(TARGET, return_value=answer):
            with self.assertRaises(RetryableJobError):
                self.connector._send_message(msg)

    def test_key_reused_with_another_body_is_permanent(self):
        msg = self._queued("IK-REUSED")
        answer = FakeResponse(409, {"error": "IDEMPOTENCY_KEY_REUSED"})
        with patch(TARGET, return_value=answer):
            self.Message._cron_send_queued()
        self.assertEqual(msg.state, "error")
        self.assertIn("IDEMPOTENCY_KEY_REUSED", msg.error_message)


@tagged("post_install", "-at_install")
class TestStatusFeed(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ICP = cls.env["ir.config_parameter"].sudo()
        cls.ICP.set_param("ipostar.sandbox.api_key", "ipk_test")
        cls.connector = cls.env["ipostar.connector"]
        cls.Message = cls.env["edi.message"]

    def setUp(self):
        super().setUp()
        skip_environment_check(self)

    def _sent(self, number, provider_id, state="sent"):
        msg = self.Message.create({
            "provider": "ipostar", "direction": "out", "name": number, "state": state,
            "provider_interchange_id": provider_id,
        })
        msg._store_xml(UBL % number, filename="%s.xml" % number)
        return msg

    def _run(self, pages, details=None):
        """``pages``: the feed's answers in order; ``details``: GET
        /invoices/{id} answers by id. Returns the calls as (path, params)."""
        pages = list(pages)
        calls = []

        def fake(method, url, **kw):
            path = url.split("/api/v1", 1)[1]
            calls.append((path, kw.get("params") or {}))
            if path == "/invoices":
                return FakeResponse(200, pages.pop(0))
            doc_id = path.rsplit("/", 1)[1]
            return FakeResponse(200, (details or {})[doc_id])

        with patch(TARGET, side_effect=fake):
            self.connector._query_status()
        return calls

    def test_one_listing_instead_of_a_call_per_message(self):
        a = self._sent("F-A", "11")
        b = self._sent("F-B", "12")
        c = self._sent("F-C", "13")
        calls = self._run([{
            "items": [
                {"id": 11, "status": "SENT", "mls_status": "ACCEPTED"},
                {"id": 12, "status": "SENDING"},
                {"id": 999, "status": "SENT"},  # not ours
            ],
            "nextCursor": "c1", "hasMore": False,
        }])
        self.assertEqual([p for p, _q in calls], ["/invoices"])
        self.assertIn("updatedSince", calls[0][1])
        self.assertEqual((a.state, b.state, c.state), ("done", "sent", "sent"))
        self.assertTrue(self.ICP.get_param("ipostar.outbound.cursor").endswith("|c1"))

        # Next run continues from the cursor, not from a date.
        calls = self._run([{"items": [], "nextCursor": "c2", "hasMore": False}])
        self.assertEqual(calls[0][1].get("cursor"), "c1")
        self.assertNotIn("updatedSince", calls[0][1])

    def test_pages_are_followed_while_has_more(self):
        a = self._sent("F-P1", "21")
        b = self._sent("F-P2", "22")
        calls = self._run([
            {"items": [{"id": 21, "status": "SENT"}], "nextCursor": "p1", "hasMore": True},
            {"items": [{"id": 22, "status": "SENT"}], "nextCursor": "p2", "hasMore": False},
        ])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][1].get("cursor"), "p1")
        self.assertEqual((a.state, b.state), ("done", "done"))

    def test_a_late_mls_rejection_reaches_a_done_message(self):
        msg = self._sent("F-MLS", "31", state="done")
        self._run(
            [{"items": [{"id": 31, "status": "SENT", "mls_status": "REJECTED"}],
              "hasMore": False}],
            details={"31": {"id": 31, "status": "SENT", "mls_status": "REJECTED",
                            "mls_reason": "Wrong order reference"}},
        )
        self.assertEqual(msg.state, "error")
        self.assertIn("Wrong order reference", msg.error_message)

    def test_a_failure_with_its_reason_in_the_row_needs_no_second_call(self):
        msg = self._sent("F-FAIL-ROW", "42")
        calls = self._run([{"items": [
            {"id": 42, "status": "FAILED", "error": "receiver never takes it"}],
            "hasMore": False}])
        self.assertEqual([p for p, _q in calls], ["/invoices"])
        self.assertEqual(msg.state, "error")
        self.assertIn("never takes it", msg.error_message)

    def test_a_failure_is_read_in_full(self):
        msg = self._sent("F-FAIL", "41")
        calls = self._run(
            [{"items": [{"id": 41, "status": "FAILED"}], "hasMore": False}],
            details={"41": {"id": 41, "status": "FAILED", "error": "receiver AP down"}},
        )
        self.assertEqual([p for p, _q in calls], ["/invoices", "/invoices/41"])
        self.assertEqual(msg.state, "error")
        self.assertIn("receiver AP down", msg.error_message)
        self.assertTrue(msg.delivery_refused)
        self.assertFalse(msg._needs_resend_confirmation())

    def test_a_cursor_of_another_key_is_not_used(self):
        self.ICP.set_param("ipostar.outbound.cursor", "0000000000000000|foreign")
        calls = self._run([{"items": [], "hasMore": False}])
        self.assertNotIn("cursor", calls[0][1])
        self.assertIn("updatedSince", calls[0][1])

    def test_without_the_feed_each_message_is_asked(self):
        msg = self._sent("F-OLD", "51")
        calls = []

        def fake(method, url, **kw):
            path = url.split("/api/v1", 1)[1]
            calls.append(path)
            if path == "/invoices":
                return FakeResponse(404, {"error": "not found"})
            return FakeResponse(200, {"id": 51, "status": "SENT"})

        with patch(TARGET, side_effect=fake):
            self.connector._query_status()
        self.assertEqual(calls, ["/invoices", "/invoices/51"])
        self.assertEqual(msg.state, "done")
