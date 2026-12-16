"""Sending again what may already have left needs a human (P0-5, I21).

A message with ``send_started_at`` (outcome unknown) or a
``provider_interchange_id`` (the access point took it) can be in the
customer's hands already. Send on the message, alone or in bulk, does not send
it before someone confirms having checked the provider's portal, and the
confirmation is recorded with who and when.
"""

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, new_test_user


class TestResendConfirmation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Message = cls.env["edi.message"]
        cls.Message.PROVIDER_CONNECTOR_MAP["t_confirm"] = "edi.connector.mixin"
        cls.Message.PROVIDER_DISPATCH_MAP["t_confirm"] = "cron"
        cls.addClassCleanup(cls.Message.PROVIDER_CONNECTOR_MAP.pop, "t_confirm", None)
        cls.addClassCleanup(cls.Message.PROVIDER_DISPATCH_MAP.pop, "t_confirm", None)
        cls.manager = new_test_user(
            cls.env, login="edi_mgr_p0", name="EDI Správca",
            groups="base.group_user,edi_base.group_edi_manager",
        )

    def _message(self, **vals):
        return self.Message.with_user(self.manager).create(dict({
            "provider": "t_confirm", "direction": "out", "state": "error",
            "name": "FA-1",
        }, **vals))

    def test_send_with_a_provider_id_does_not_send_unconfirmed(self):
        message = self._message(provider_interchange_id="3821")
        action = message.action_send()
        self.assertEqual(action["res_model"], "edi.message.send.wizard")
        self.assertEqual(message.state, "error", "nothing was queued")
        with self.assertRaises(UserError):
            message._enqueue_send()
        self.assertEqual(message.state, "error")

    def test_an_interrupted_send_needs_confirmation_too(self):
        message = self._message(send_started_at=fields.Datetime.now())
        self.assertTrue(message._needs_resend_confirmation())
        message.action_send()
        self.assertEqual(message.state, "error")

    def test_the_wizard_insists_on_the_tick(self):
        message = self._message(provider_interchange_id="3821")
        wizard = self.env["edi.message.send.wizard"].browse(
            message.action_send()["res_id"]).with_user(self.manager)
        self.assertEqual(wizard.confirm_ids, message)
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertEqual(message.state, "error")

    def test_a_confirmed_resend_is_sent_and_recorded(self):
        message = self._message(provider_interchange_id="3821",
                                send_started_at=fields.Datetime.now())
        wizard = self.env["edi.message.send.wizard"].browse(
            message.action_send()["res_id"]).with_user(self.manager)
        wizard.resend_confirmed = True
        wizard.action_confirm()
        self.assertEqual(message.state, "queued")
        self.assertFalse(message.send_started_at)
        note = message.message_ids.filtered(lambda m: "Sent again by" in (m.body or ""))
        self.assertEqual(len(note), 1)
        self.assertIn("EDI Správca", note.body)
        self.assertIn("3821", note.body)
        self.assertEqual(note.author_id, self.manager.partner_id)

    def test_bulk_send_asks_only_about_the_risky_ones(self):
        safe = self._message(name="FA-2")
        risky = self._message(name="FA-3", provider_interchange_id="3822")
        action = (safe | risky).action_queue_send_selected()
        wizard = self.env["edi.message.send.wizard"].browse(action["res_id"])
        self.assertEqual(wizard.confirm_ids, risky)
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertEqual((safe.state, risky.state), ("error", "error"))

    def test_a_refused_document_is_sent_again_at_once(self):
        """The access point took it and refused it: nobody has received it."""
        message = self._message(provider_interchange_id="3821", delivery_refused=True)
        self.assertFalse(message._needs_resend_confirmation())
        self.assertFalse(message.action_send())
        self.assertEqual(message.state, "queued")
        self.assertFalse(message.provider_interchange_id)
        self.assertFalse(message.delivery_refused)
        self.assertTrue(message.message_ids.filtered(lambda m: "3821" in (m.body or "")))

    def test_a_refused_document_with_a_send_in_doubt_needs_confirmation(self):
        message = self._message(
            provider_interchange_id="3821", delivery_refused=True,
            send_started_at=fields.Datetime.now())
        self.assertTrue(message._needs_resend_confirmation())

    def test_a_message_that_never_left_is_sent_at_once(self):
        message = self._message(state="draft")
        self.assertFalse(message.action_send())
        self.assertEqual(message.state, "queued")
