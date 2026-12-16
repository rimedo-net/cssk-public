from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EdiMessageSendWizard(models.TransientModel):
    _name = "edi.message.send.wizard"
    _description = "Bulk-queue selected EDI messages for sending"

    sendable_ids = fields.Many2many(
        "edi.message",
        "edi_send_wiz_sendable_rel",
        "wizard_id",
        "message_id",
        string="Will be sent",
        readonly=True,
    )
    skipped_ids = fields.Many2many(
        "edi.message",
        "edi_send_wiz_skipped_rel",
        "wizard_id",
        "message_id",
        string="Will be skipped",
        readonly=True,
    )
    sendable_count = fields.Integer(compute="_compute_counts")
    skipped_count = fields.Integer(compute="_compute_counts")

    confirm_ids = fields.Many2many(
        "edi.message",
        string="May already have been received",
        compute="_compute_confirm_ids",
        help="Messages whose sending was started (outcome unknown) or that "
        "the access point already accepted. Sending them again could deliver "
        "them twice.",
    )
    confirm_count = fields.Integer(compute="_compute_confirm_ids")
    resend_confirmed = fields.Boolean(
        string="I checked in the provider's portal that these documents were "
        "not received",
    )

    @api.depends("sendable_ids")
    def _compute_confirm_ids(self):
        for wiz in self:
            wiz.confirm_ids = wiz.sendable_ids.filtered(
                lambda m: m._needs_resend_confirmation()
            )
            wiz.confirm_count = len(wiz.confirm_ids)

    @staticmethod
    def _skip_reason(msg):
        """Short label explaining why a message is not sendable."""
        if msg.direction != "out":
            return _("inbound")
        if msg.state == "done":
            return _("already done")
        if msg.state == "sent":
            return _("already sent")
        if msg.state == "cancelled":
            return _("cancelled")
        return _("state '%s'") % (msg.state or "?")

    def _compute_counts(self):
        for wiz in self:
            wiz.sendable_count = len(wiz.sendable_ids)
            wiz.skipped_count = len(wiz.skipped_ids)

    def action_confirm(self):
        self.ensure_one()
        if self.confirm_ids and not self.resend_confirmed:
            raise UserError(_(
                "%s of the selected messages may already have been received. "
                "Check the provider's portal and tick the confirmation, or "
                "leave them out.",
                len(self.confirm_ids),
            ))
        if self.sendable_ids:
            self.sendable_ids.with_context(
                edi_resend_confirmed=bool(self.resend_confirmed)
            ).action_send()
        return {"type": "ir.actions.act_window_close"}
