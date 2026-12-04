"""The (message_id, direction) uniqueness is gone (P0-6, finding I9).

Two suppliers' invoices with the same number must both be storable; inbound
duplicates are found by ``_inbound_duplicate_domain`` instead.
"""

import importlib.util
import os

from odoo.modules.module import get_module_path
from odoo.tests.common import TransactionCase
from odoo.tools import sql

CONSTRAINT = "edi_message_message_id_direction_unique"


class TestNoMessageIdConstraint(TransactionCase):

    def test_two_messages_may_share_an_id(self):
        Message = self.env["edi.message"]
        first = Message.create({"provider": "t_dedup", "direction": "in", "name": "a"})
        second = Message.create({"provider": "t_dedup", "direction": "in", "name": "b"})
        self.env.cr.execute(
            "UPDATE edi_message SET message_id = 'FA-1' WHERE id IN %s",
            (tuple((first | second).ids),),
        )
        self.assertFalse(sql.constraint_definition(self.env.cr, "edi_message", CONSTRAINT))

    def test_the_migration_drops_it_from_an_existing_database(self):
        self.env.cr.execute(
            'ALTER TABLE edi_message ADD CONSTRAINT "%s" UNIQUE(message_id, direction)'
            % CONSTRAINT
        )
        path = os.path.join(get_module_path("edi_base"), "migrations",
                            "18.0.1.10.0", "pre-inbound-dedup.py")
        spec = importlib.util.spec_from_file_location("edi_base_pre_dedup", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, "18.0.1.9.0")
        self.assertFalse(sql.constraint_definition(self.env.cr, "edi_message", CONSTRAINT))
