# Copyright 2026 Data Dance s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json

from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import Form, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestPaymentSymbols(AccountTestInvoicingCommon):

    def _invoice(self, move_type="out_invoice", **extra):
        vals = {
            "move_type": move_type,
            "partner_id": self.partner_a.id,
            "invoice_date": fields.Date.from_string("2026-07-01"),
            "invoice_line_ids": [
                Command.create({
                    "product_id": self.product_a.id,
                    "quantity": 1,
                    "price_unit": 100.0,
                })
            ],
        }
        vals.update(extra)
        return self.env["account.move"].create(vals)

    # ------------------------------------------------------------------
    # account.move
    # ------------------------------------------------------------------
    def test_vs_from_invoice_name_capped_at_10_digits(self):
        invoice = self._invoice()
        invoice.action_post()
        digits = "".join(ch for ch in invoice.name if ch.isdigit())
        self.assertEqual(invoice.l10n_cssk_variable_symbol, digits[-10:])
        self.assertTrue(len(invoice.l10n_cssk_variable_symbol) <= 10)

    def test_vs_vendor_bill_from_ref(self):
        bill = self._invoice(move_type="in_invoice", ref="FA-2026/00042")
        self.assertEqual(bill.l10n_cssk_variable_symbol, "202600042")

    def test_vs_typed_on_draft_survives_posting(self):
        invoice = self._invoice()
        invoice.l10n_cssk_variable_symbol = "555"
        invoice.action_post()
        self.assertEqual(invoice.l10n_cssk_variable_symbol, "555")
        self.assertTrue(invoice.l10n_cssk_variable_symbol_manual)

    def test_vs_typed_on_posted_survives_recompute(self):
        invoice = self._invoice()
        invoice.action_post()
        invoice.l10n_cssk_variable_symbol = "1234567890"
        # any dependency change re-runs the compute
        invoice.ref = "PO-77"
        self.assertEqual(invoice.l10n_cssk_variable_symbol, "1234567890")

    def test_vs_cleared_follows_the_number_again(self):
        invoice = self._invoice()
        invoice.l10n_cssk_variable_symbol = "555"
        invoice.l10n_cssk_variable_symbol = False
        self.assertFalse(invoice.l10n_cssk_variable_symbol_manual)
        invoice.action_post()
        digits = "".join(ch for ch in invoice.name if ch.isdigit())[-10:]
        self.assertEqual(invoice.l10n_cssk_variable_symbol, digits)

    def test_vs_not_copied_to_duplicate(self):
        invoice = self._invoice()
        invoice.l10n_cssk_variable_symbol = "555"
        duplicate = invoice.copy()
        self.assertFalse(duplicate.l10n_cssk_variable_symbol_manual)
        duplicate.action_post()
        digits = "".join(ch for ch in duplicate.name if ch.isdigit())[-10:]
        self.assertEqual(duplicate.l10n_cssk_variable_symbol, digits)

    def test_vs_vendor_bill_ref_fills_only_empty(self):
        bill = self._invoice(move_type="in_invoice", ref="FA-2026/00042")
        self.assertEqual(bill.l10n_cssk_variable_symbol, "202600042")
        # a filled VS is kept when the reference changes
        bill.ref = "FA-2026/00043"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "202600042")
        # an empty VS is filled from the reference
        bill.l10n_cssk_variable_symbol = False
        bill.ref = "FA-2026/00044"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "202600044")

    def test_vs_vendor_bill_without_ref_filled_later(self):
        bill = self._invoice(move_type="in_invoice")
        self.assertFalse(bill.l10n_cssk_variable_symbol)
        bill.ref = "FA-2026/00042"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "202600042")

    def test_vs_kept_when_move_type_changes(self):
        bill = self._invoice(move_type="in_invoice", ref="FA-2026/00042")
        self.assertEqual(bill.l10n_cssk_variable_symbol, "202600042")
        bill.move_type = "in_refund"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "202600042")

    def test_vs_vendor_bill_prefers_payment_reference(self):
        # A received e-invoice: BT-1 (ref) is the invoice number, BT-83
        # (payment_reference) the VS the supplier wants to be paid with.
        bill = self._invoice(
            move_type="in_invoice", ref="QA-DS-2026-0001",
            payment_reference="2026000101",
        )
        self.assertEqual(bill.l10n_cssk_variable_symbol, "2026000101")
        bill.ref = "QA-DS-2026-0002"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "2026000101")

    def test_vs_vendor_bill_payment_reference_fills_only_empty(self):
        bill = self._invoice(move_type="in_invoice", ref="QA-DS-2026-0001")
        self.assertEqual(bill.l10n_cssk_variable_symbol, "20260001")
        # filled automatically, kept all the same
        bill.payment_reference = "2026000101"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "20260001")
        bill.action_post()
        bill.payment_reference = "2026000102"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "20260001")

    def test_vs_vendor_bill_empty_filled_from_later_payment_reference(self):
        bill = self._invoice(move_type="in_invoice")
        self.assertFalse(bill.l10n_cssk_variable_symbol)
        bill.payment_reference = "2026000101"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "2026000101")
        self.assertFalse(bill.l10n_cssk_variable_symbol_manual)
        bill.ref = "QA-DS-2026-0001"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "2026000101")

    def test_vs_of_issued_invoice_ignores_payment_reference(self):
        """An imported invoice may carry a symbol unlike its number."""
        invoice = self._invoice()
        invoice.action_post()
        self.env.cr.execute(
            "UPDATE account_move SET l10n_cssk_variable_symbol = '4711' WHERE id = %s",
            (invoice.id,),
        )
        invoice.invalidate_recordset(["l10n_cssk_variable_symbol"])
        invoice.payment_reference = "2026000101"
        self.assertEqual(invoice.l10n_cssk_variable_symbol, "4711")

    def test_vs_typed_on_vendor_bill_survives_payment_reference(self):
        bill = self._invoice(move_type="in_invoice", ref="QA-DS-2026-0001")
        bill.l10n_cssk_variable_symbol = "777"
        bill.payment_reference = "2026000101"
        bill.ref = "QA-DS-2026-0002"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "777")

    def _bill_form(self, **values):
        form = Form(
            self.env["account.move"].with_context(default_move_type="in_invoice")
        )
        form.partner_id = self.partner_a
        form.invoice_date = fields.Date.from_string("2026-07-01")
        for name, value in values.items():
            setattr(form, name, value)
        return form

    def test_form_vs_from_ref_is_not_typed(self):
        """A form sends the computed symbol too; that does not make it typed."""
        bill = self._bill_form(ref="QA-DS-2026-0001").save()
        self.assertEqual(bill.l10n_cssk_variable_symbol, "20260001")
        self.assertFalse(bill.l10n_cssk_variable_symbol_manual)
        with Form(bill) as form:
            form.payment_reference = "2026000101"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "20260001")

    def test_form_payment_reference_fills_empty_vs(self):
        form = self._bill_form(payment_reference="2026000101")
        self.assertEqual(form.l10n_cssk_variable_symbol, "2026000101")
        form.ref = "QA-DS-2026-0001"
        bill = form.save()
        self.assertEqual(bill.l10n_cssk_variable_symbol, "2026000101")
        self.assertFalse(bill.l10n_cssk_variable_symbol_manual)

    def test_form_typed_vs_survives_references_before_saving(self):
        form = self._bill_form(ref="QA-DS-2026-0001")
        form.l10n_cssk_variable_symbol = "777"
        form.payment_reference = "2026000101"
        self.assertEqual(form.l10n_cssk_variable_symbol, "777")
        form.ref = "QA-DS-2026-0002"
        bill = form.save()
        self.assertEqual(bill.l10n_cssk_variable_symbol, "777")
        self.assertTrue(bill.l10n_cssk_variable_symbol_manual)
        with Form(bill) as form:
            form.payment_reference = "2026000202"
        self.assertEqual(bill.l10n_cssk_variable_symbol, "777")

    def test_form_zero_vs_leaves_room_for_the_bill_reference(self):
        form = self._bill_form(payment_reference="/VS0/SS1/KS")
        self.assertFalse(form.l10n_cssk_variable_symbol)
        form.ref = "FA-42"
        self.assertEqual(form.l10n_cssk_variable_symbol, "42")
        self.assertEqual(form.save().l10n_cssk_variable_symbol, "42")

    def test_form_vs_typed_first(self):
        form = self._bill_form(l10n_cssk_variable_symbol="777")
        form.ref = "QA-DS-2026-0001"
        form.payment_reference = "2026000101"
        self.assertEqual(form.save().l10n_cssk_variable_symbol, "777")

    def test_vs_from_structured_payment_reference(self):
        for reference, expected in (
            ("/VS2026000101/SS/KS0308", "2026000101"),
            ("?/VS53155/SS77/KS", "53155"),
            ("VS: 4455 KS 0308", "4455"),
            ("2026000101 KS0308", "2026000101"),
            ("KS2026001", "2026001"),
            # no variable symbol in it: the bill reference decides
            ("/VS/SS55510022/KS0308", "42"),
            # zeros only: no symbol, the bill reference decides
            ("/VS0/SS1/KS", "42"),
            ("/VS0000000000/SS0000000000/KS0308", "42"),
            ("000", "42"),
        ):
            bill = self._invoice(
                move_type="in_invoice", ref="FA-42", payment_reference=reference
            )
            self.assertEqual(bill.l10n_cssk_variable_symbol, expected, reference)

    def test_refund_vs_policy_own_and_origin(self):
        invoice = self._invoice()
        invoice.action_post()
        reversal = invoice._reverse_moves(cancel=False)
        reversal.action_post()
        # default policy: the credit note carries its own number
        own_digits = "".join(ch for ch in reversal.name if ch.isdigit())[-10:]
        self.assertEqual(reversal.l10n_cssk_variable_symbol, own_digits)

        self.env.company.l10n_cssk_refund_vs_policy = "origin"
        reversal2 = invoice._reverse_moves(cancel=False)
        self.assertEqual(
            reversal2.l10n_cssk_variable_symbol,
            invoice.l10n_cssk_variable_symbol,
        )

    def test_default_constant_symbol_on_customer_documents(self):
        self.env.company.l10n_cssk_default_constant_symbol = "0308"
        invoice = self._invoice()
        self.assertEqual(invoice.l10n_cssk_constant_symbol, "0308")
        bill = self._invoice(move_type="in_invoice", ref="X1")
        self.assertFalse(bill.l10n_cssk_constant_symbol)

    def test_symbol_validation(self):
        invoice = self._invoice()
        with self.assertRaises(ValidationError):
            invoice.l10n_cssk_constant_symbol = "03080"  # 5 > 4 digits
        with self.assertRaises(ValidationError):
            invoice.l10n_cssk_specific_symbol = "12A4"  # non-digit
        invoice.l10n_cssk_specific_symbol = "1234567890"  # ok

    def test_payment_reference_use_vs_toggle(self):
        self.env.company.l10n_cssk_payment_reference_use_vs = True
        invoice = self._invoice()
        invoice.action_post()
        self.assertEqual(
            invoice.payment_reference, invoice.l10n_cssk_variable_symbol
        )

    # ------------------------------------------------------------------
    # account.bank.statement.line
    # ------------------------------------------------------------------
    def _st_line(self, **vals):
        base = {
            "journal_id": self.company_data["default_journal_bank"].id,
            "date": fields.Date.from_string("2026-07-10"),
            "payment_ref": "test transfer",
            "amount": 100.0,
        }
        base.update(vals)
        return self.env["account.bank.statement.line"].create(base)

    def test_st_line_explicit_symbol_prefixes_payment_ref(self):
        line = self._st_line(variable_symbol="20260042")
        self.assertEqual(line.variable_symbol, "20260042")
        self.assertEqual(line.payment_ref, "20260042 - test transfer")

    def test_st_line_no_double_prefix(self):
        line = self._st_line(
            variable_symbol="20260042",
            payment_ref="20260042 - test transfer",
        )
        self.assertEqual(line.payment_ref, "20260042 - test transfer")

    def test_st_line_extract_from_transaction_details(self):
        # upstream PR #275611 key, nested one level down; passed as a JSON
        # string — the convention of the 18.0 EE bank connectors, whose
        # create() override json.loads()es the field and would crash on a
        # bare dict (the extraction probe handles both forms)
        line = self._st_line(
            transaction_details=json.dumps({
                "remittance": {"variable_code": "990011", "ks": "0308"},
            }),
        )
        self.assertEqual(line.variable_symbol, "990011")
        self.assertEqual(line.constant_symbol, "0308")
        self.assertTrue(line.payment_ref.startswith("990011 - "))

    def test_st_line_extract_from_payment_ref_tokens(self):
        line = self._st_line(payment_ref="Payment /VS/12345/KS/0008/SS/777")
        self.assertEqual(line.variable_symbol, "12345")
        self.assertEqual(line.constant_symbol, "0008")
        self.assertEqual(line.specific_symbol, "777")

        line2 = self._st_line(payment_ref="uhrada VS: 4455 dakujeme")
        self.assertEqual(line2.variable_symbol, "4455")

    def test_st_line_symbols_only_in_the_end_to_end_id(self):
        """OCA CAMT puts EndToEndId in ref; the label is free text."""
        cases = [
            ("?/VS53155/SS/KS", ("53155", False, False)),  # Fio
            ("/VS53101/SS/KS", ("53101", False, False)),
            ("/VS26001001/SS55510022/KS", ("26001001", "55510022", False)),
            ("/VS26004101/SS0/KS0008", ("26004101", False, "0008")),
        ]
        for ref, (vs, ss, ks) in cases:
            line = self._st_line(payment_ref="Syntetická úhrada objednávky", ref=ref)
            self.assertEqual(
                (line.variable_symbol, line.specific_symbol, line.constant_symbol),
                (vs, ss, ks), ref)
            self.assertTrue(line.payment_ref.startswith(vs + " - "), ref)

    def test_st_line_label_wins_over_ref(self):
        line = self._st_line(payment_ref="VS 111", ref="/VS222/SS/KS")
        self.assertEqual(line.variable_symbol, "111")

    def test_st_line_card_order_number_is_not_a_vs(self):
        """Tatra banka CardPay: EndToEndId is the e-shop order number."""
        line = self._st_line(payment_ref="CardPay", ref="000053228")
        self.assertFalse(line.variable_symbol)
        line = self._st_line(payment_ref="Platba", ref="2428500179")
        self.assertFalse(line.variable_symbol)

    def test_st_line_symbols_from_the_narration(self):
        line = self._st_line(payment_ref="x", narration="<p>/VS998877/SS/KS</p>")
        self.assertEqual(line.variable_symbol, "998877")

    def test_st_line_no_symbols_noop(self):
        line = self._st_line(payment_ref="plain label without symbols")
        self.assertFalse(line.variable_symbol)
        self.assertEqual(line.payment_ref, "plain label without symbols")

    # ------------------------------------------------------------------
    # QR context
    # ------------------------------------------------------------------
    def test_qr_context_symbols(self):
        invoice = self._invoice()
        invoice.l10n_cssk_constant_symbol = "0308"
        invoice.action_post()
        captured = {}

        def spy(bank, *args, **kwargs):
            captured["symbols"] = bank.env.context.get("cssk_payment_symbols")
            return None

        self.patch(
            type(self.env["res.partner.bank"]), "build_qr_code_base64", spy
        )
        invoice.partner_bank_id = self.env["res.partner.bank"].sudo().create({
            "acc_number": "CZ6508000000192000145399",
            "partner_id": self.env.company.partner_id.id,
        })
        invoice._generate_qr_code(silent_errors=True)
        if captured.get("symbols") is not None:
            self.assertEqual(
                captured["symbols"].get("variable_symbol"),
                invoice.l10n_cssk_variable_symbol,
            )
            self.assertEqual(captured["symbols"].get("constant_symbol"), "0308")

    # ------------------------------------------------------------------
    # account.payment
    # ------------------------------------------------------------------
    def _register_payment(self, moves):
        wizard = self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=moves.ids
        ).create({})
        return wizard._create_payments()

    def test_payment_symbols_from_single_bill(self):
        bill = self._invoice(move_type="in_invoice", ref="FA-2026/00042")
        bill.l10n_cssk_constant_symbol = "0308"
        bill.action_post()
        payment = self._register_payment(bill)
        self.assertEqual(payment.l10n_cssk_variable_symbol, "202600042")
        self.assertEqual(payment.l10n_cssk_constant_symbol, "0308")

    def test_payment_symbols_dropped_on_mixed_batch(self):
        bill_a = self._invoice(move_type="in_invoice", ref="FA-1")
        bill_b = self._invoice(move_type="in_invoice", ref="FA-2")
        (bill_a + bill_b).action_post()
        wizard = self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=(bill_a + bill_b).ids
        ).create({"group_payment": True})
        payments = wizard._create_payments()
        self.assertEqual(len(payments), 1)
        self.assertFalse(payments.l10n_cssk_variable_symbol)

    def test_payment_symbol_validation(self):
        bill = self._invoice(move_type="in_invoice", ref="FA-1")
        bill.action_post()
        payment = self._register_payment(bill)
        with self.assertRaises(ValidationError):
            payment.l10n_cssk_constant_symbol = "12345"

    # ------------------------------------------------------------------
    # the variable-symbol matcher both reconciliation bridges share
    # ------------------------------------------------------------------
    def _posted_with_vs(self, vs, amount=100.0, partner=None):
        invoice = self._invoice(
            partner_id=(partner or self.partner_a).id,
            invoice_line_ids=[Command.create({
                "name": "Služba", "quantity": 1, "price_unit": amount,
                "tax_ids": [Command.clear()],
            })],
        )
        invoice.action_post()
        invoice.l10n_cssk_variable_symbol = vs
        return invoice

    def _bank_line(self, amount, vs, partner=None):
        return self.env["account.bank.statement.line"].create({
            "journal_id": self.company_data["default_journal_bank"].id,
            "date": fields.Date.from_string("2026-07-10"),
            "amount": amount,
            "payment_ref": "Platba",
            "variable_symbol": vs,
            "partner_id": partner.id if partner else False,
        })

    def test_vs_match_two_documents_of_one_amount_is_ambiguous(self):
        """Two sale journals can both issue …00001: same VS, same amount, and
        nothing on an unidentified bank line says which was paid
        (cssk-public#7)."""
        self._posted_with_vs("2026000001")
        self._posted_with_vs("2026000001", partner=self.partner_b)
        line = self._bank_line(100.0, "2026000001")
        self.assertFalse(line._l10n_cssk_find_vs_counterpart_amls())

    def test_vs_match_the_amount_still_tells_two_documents_apart(self):
        self._posted_with_vs("2026000002", amount=100.0)
        second = self._posted_with_vs("2026000002", amount=250.0,
                                      partner=self.partner_b)
        line = self._bank_line(250.0, "2026000002")
        self.assertEqual(line._l10n_cssk_find_vs_counterpart_amls().move_id, second)

    def test_vs_match_a_known_payer_settles_it(self):
        self._posted_with_vs("2026000003")
        second = self._posted_with_vs("2026000003", partner=self.partner_b)
        line = self._bank_line(100.0, "2026000003", partner=self.partner_b)
        self.assertEqual(line._l10n_cssk_find_vs_counterpart_amls().move_id, second)
