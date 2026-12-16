"""An upgrade must not switch the send cron back on (P0-1, finding I2).

Switching ``cron_edi_send_queued`` off is how sending is stopped. These tests
load ``data/ir_cron.xml`` the way ``-u edi_base`` does and check the cron stays
off, both on a database installed with this version and on one installed
before it (where the migration has to mark the record ``noupdate`` first).
"""

import importlib.util
import os

from odoo.modules.module import get_module_path
from odoo.tests.common import TransactionCase
from odoo.tools import convert_file


def _load_pre_migrate():
    path = os.path.join(
        get_module_path("edi_base"), "migrations", "19.0.1.10.1", "pre-migrate.py"
    )
    spec = importlib.util.spec_from_file_location("edi_base_pre_migrate_1_10_1", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestSendCronSurvivesUpgrade(TransactionCase):

    def setUp(self):
        super().setUp()
        self.cron = self.env.ref("edi_base.cron_edi_send_queued")
        self.imd = self.env["ir.model.data"].search([
            ("module", "=", "edi_base"), ("name", "=", "cron_edi_send_queued"),
        ])

    def _upgrade(self):
        """What ``-u edi_base`` does with the cron file."""
        convert_file(
            self.env, "edi_base", "data/ir_cron.xml", {}, mode="update", noupdate=False,
        )
        self.cron.invalidate_recordset()

    def test_the_cron_is_noupdate(self):
        self.assertTrue(self.imd.noupdate)

    def test_an_upgrade_leaves_a_disabled_cron_disabled(self):
        self.cron.active = False
        self._upgrade()
        self.assertFalse(self.cron.active)

    def test_a_database_installed_before_is_migrated(self):
        # As installed by 19.0.1.10.0 and earlier: not noupdate.
        self.env.cr.execute(
            "UPDATE ir_model_data SET noupdate = false WHERE id = %s", (self.imd.id,)
        )
        self.cron.active = False
        _load_pre_migrate().migrate(self.env.cr, "19.0.1.10.0")
        self._upgrade()
        self.assertFalse(self.cron.active)
        self.imd.invalidate_recordset()
        self.assertTrue(self.imd.noupdate)
