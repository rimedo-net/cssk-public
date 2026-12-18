# Copyright (C) 2026 rimedo s.r.o
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).
from pathlib import Path

import polib

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged

MODULE = "edi_ipostar_peppol"


@tagged("post_install", "-at_install")
class TestTranslations(TransactionCase):
    def test_translated_texts_are_in_the_template(self):
        """Odoo drops a translation whose source is not in the .pot, and one
        of a Python text not marked ``odoo-python`` there: the user then gets
        it in English."""
        folder = Path(get_module_path(MODULE)) / "i18n"
        template = {
            entry.msgid: entry for entry in polib.pofile(str(folder / f"{MODULE}.pot"))}
        for path in sorted(folder.glob("*.po")):
            for entry in polib.pofile(str(path)):
                if entry.obsolete or not entry.msgstr:
                    continue
                with self.subTest(file=path.name, text=entry.msgid[:60]):
                    self.assertIn(entry.msgid, template)
                    if any(name.startswith("code:") for name, _line in entry.occurrences):
                        self.assertIn("odoo-python", template[entry.msgid].comment)
