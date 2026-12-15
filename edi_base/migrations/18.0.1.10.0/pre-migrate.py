"""Keep the send cron the way the administrator left it.

``cron_edi_send_queued`` used to be loaded outside ``noupdate``, so every
``-u edi_base`` wrote ``active = True`` back over a cron somebody had switched
off to stop sending. The XML now declares it ``noupdate``, but Odoo takes that
flag from ``ir_model_data`` for a record that already exists, and never
updates the column from the XML. Without this the first upgrade would still
re-activate the cron; only the ones after it would not.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        """
        UPDATE ir_model_data
           SET noupdate = true
         WHERE module = 'edi_base'
           AND name = 'cron_edi_send_queued'
           AND noupdate IS DISTINCT FROM true
        """
    )
    _logger.info("edi_base: send cron marked noupdate (%s row)", cr.rowcount)
