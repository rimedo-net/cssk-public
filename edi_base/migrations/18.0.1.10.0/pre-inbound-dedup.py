"""Drop the UNIQUE(message_id, direction) constraint on edi_message.

A Peppol message_id is the sender's invoice number. With the constraint, a
second supplier's invoice with the same number could not even be stored; the
inbound poll skipped it as a duplicate and it was lost. Inbound duplicates are
now found by ``_inbound_duplicate_domain`` (kind + sender + receiver + number
for Peppol). Odoo never drops a constraint that disappeared from
``_sql_constraints``, so it is dropped here, with its ``ir.model.constraint``
row.
"""

import logging

_logger = logging.getLogger(__name__)

CONSTRAINT = "edi_message_message_id_direction_unique"


def migrate(cr, version):
    if not version:
        return
    cr.execute('ALTER TABLE edi_message DROP CONSTRAINT IF EXISTS "%s"' % CONSTRAINT)
    cr.execute("DELETE FROM ir_model_constraint WHERE name = %s", (CONSTRAINT,))
    _logger.info("edi_base: dropped %s", CONSTRAINT)
