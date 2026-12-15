# Copyright 2026 Data Dance s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""VAT copied onto a contact must not be judged as the contact's own number.

``vat`` is a commercial field. Creating a person under a company copies the
company's IČ DPH onto the contact, and ``base_vat`` then refuses the whole
create — naming the contact, and quoting ``CC##`` when the company has no
country yet. The number was copied, the contact is a person, and the verdict
belongs to the company.
"""
from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase


class TestCsskCommercialVat(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sk = cls.env.ref("base.sk")
        cls.de = cls.env.ref("base.de")

    def test_a_person_under_a_company_keeps_the_copied_vat(self):
        """The case from the form: company, then Add a contact named ``co``.

        The company's IČ DPH fails the Slovak checksum and the company has
        no country, which is how it was stored. Adding the person must still
        succeed, the person must stay a person, and the number must arrive.
        """
        company = self.env["res.partner"].with_context(no_vat_validation=True).create({
            "name": "Helpdesk Demo Silver s.r.o.",
            "is_company": True,
            "vat": "SK9998887770",
        })
        contact = self.env["res.partner"].create({
            "name": "co",
            "parent_id": company.id,
            "type": "contact",
        })
        self.assertFalse(contact.is_company)
        self.assertEqual(contact.company_type, "person")
        self.assertEqual(contact.vat, "SK9998887770")
        self.assertEqual(contact.commercial_partner_id, company)

    def test_a_valid_sk_number_is_copied_too(self):
        company = self.env["res.partner"].create({
            "name": "Platná s.r.o.",
            "is_company": True,
            "country_id": self.sk.id,
            "vat": "SK2022749619",
        })
        contact = self.env["res.partner"].create({
            "name": "Jozef Mrkvička",
            "parent_id": company.id,
        })
        self.assertEqual(contact.company_type, "person")
        self.assertEqual(contact.vat, "SK2022749619")

    def test_the_company_itself_is_still_refused(self):
        """Skipping the contact must not swallow a bad number on the company.

        And with no country set, the hint has to be the Slovak example rather
        than the generic ``CC##`` fallback.
        """
        with self.assertRaises(ValidationError) as caught:
            self.env["res.partner"].create({
                "name": "Bez krajiny s.r.o.",
                "is_company": True,
                "vat": "SK9998887770",
            })
        message = str(caught.exception)
        self.assertIn("Bez krajiny s.r.o.", message)
        self.assertIn("SK2022749619", message)
        self.assertNotIn("CC##", message)

    def test_a_contact_with_its_own_number_is_still_checked(self):
        company = self.env["res.partner"].create({
            "name": "Platná s.r.o.",
            "is_company": True,
            "country_id": self.sk.id,
            "vat": "SK2022749619",
        })
        with self.assertRaises(ValidationError) as caught:
            self.env["res.partner"].create({
                "name": "co",
                "parent_id": company.id,
                "vat": "SK9998887770",
            })
        self.assertIn("co", str(caught.exception))

    def test_a_foreign_contact_is_still_checked(self):
        """The exemption is CZ/SK. A German number keeps core's re-check."""
        company = self.env["res.partner"].with_context(no_vat_validation=True).create({
            "name": "Beispiel GmbH",
            "is_company": True,
            "country_id": self.de.id,
            "vat": "DE999999999",
        })
        with self.assertRaises(ValidationError):
            self.env["res.partner"].create({
                "name": "Hans",
                "parent_id": company.id,
            })
