"""Abstract connector interface shared by all EDI provider modules.

Each provider (Editel, GRiT, ...) defines a concrete model that inherits
this mixin and overrides the four transport methods.
"""

import logging

from odoo import models

_logger = logging.getLogger(__name__)


class EdiConnectorMixin(models.AbstractModel):
    _name = "edi.connector.mixin"
    _description = "EDI Connector (Abstract Mixin)"

    # ------------------------------------------------------------------
    # Transport methods — override in concrete connector
    # ------------------------------------------------------------------

    def _authenticate(self):
        _logger.warning(
            "%s: _authenticate() called but not implemented.", self._name
        )

    def _edi_preflight_send(self):
        """Raise if nothing may be sent through this connector right now.

        Called by :meth:`edi.message._cron_send_queued` once per run and
        company, outside any savepoint and before a message is claimed, so a
        connector can refuse a whole run (wrong environment, a copied
        database) and leave everything ``queued``, and whatever it records to
        say so (an activity, a log line) is not rolled back with the send.
        Default: nothing to check.
        """
        return True

    def _send_message(self, message_record):
        _logger.warning(
            "%s: _send_message() called but not implemented. "
            "Message %s will not be transmitted.",
            self._name,
            message_record.name,
        )
        return False

    def _poll_inbound(self):
        _logger.warning(
            "%s: _poll_inbound() called but not implemented.", self._name
        )
        return {"messages": [], "has_more": False}

    def _acknowledge_inbound(self, raw_id):
        _logger.warning(
            "%s: _acknowledge_inbound(%s) called but not implemented.",
            self._name,
            raw_id,
        )
