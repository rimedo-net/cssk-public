=========
Changelog
=========

All notable changes to **edi_ipostar_peppol** are documented here.
Versioning follows the Odoo manifest (``18.0.x.y.z``); format follows Keep a Changelog.

[18.0.1.4.2] — 2026-12-17
-------------------------

Fixed
~~~~~

- Three messages about a send with an unknown outcome or a duplicate were shown in
  English, their texts were missing in the translation template.

[18.0.1.4.1] — 2026-12-15
-------------------------

Fixed
~~~~~

- A document iPoštár failed to deliver, or the receiver rejected (MLS), is marked
  refused and can be corrected and sent again.
- One received document that is not UTF-8 no longer stops the others.

[18.0.1.4.0] — 2026-12-02
-------------------------

Uses what the iPoštár API documentation (https://ipostar.app/vyvojari) added
on 2026-12-02.

Added
~~~~~

- **Idempotency-Key on every send.** ``POST /invoices`` carries
  ``odoo-<sha256 of the document>``; iPoštár keeps it 30 days. The same
  document sent again (a human *Send again* after an unknown outcome, a
  worker that died after posting) is answered with the original response
  (``Idempotent-Replayed: true``, noted on the message) and is neither
  delivered nor billed twice. ``409 IDEMPOTENCY_IN_PROGRESS`` keeps the
  message queued; ``409 IDEMPOTENCY_KEY_REUSED`` is an error.
- **409 DUPLICATE_INVOICE_REF** (iPoštár already has the invoice number):
  the message adopts the original document's id, stays *sent* with a warning
  and follows its delivery status, instead of ending in an error.
- **Change feed for delivery status.** The status cron reads
  ``GET /invoices?updatedSince=…`` and then follows ``nextCursor`` (stored in
  ``ipostar.outbound.cursor``, bound to the key and environment) instead of
  one ``GET /invoices/{id}`` per message. A failure or an MLS rejection is
  read in full; an MLS ``REJECTED`` that arrives after *done* now turns the
  message to error (finding I10). If the feed is not available, every *sent*
  message is asked one by one as before, oldest update first (I11).

Fixed
~~~~~

- **Received invoices waiting for approval were never fetched.** With
  approval of received invoices on in the iPoštár zone, ``GET /inbox`` leaves
  documents in ``approval: pending`` out unless ``includePending=true`` is
  passed (seen on a live sandbox account, 2026-12-03). The poll now passes it.

Changed
~~~~~~~

- The *outcome unknown* text says that *Send again* is safe within 30 days.
  Automatic resend after a timeout or 5xx stays off for now, although the key
  was verified on a live sandbox account on 2026-12-03 (replay, 409
  ``IDEMPOTENCY_KEY_REUSED``).

Verified live (sandbox, 2026-12-03): send, replay with the same key, status
feed with cursor paging, ``FAILED`` (``0245:9999999998``) and MLS
``REJECTED`` (``0245:9999999997``), and a received document pending approval
reaching Odoo. The sandbox did **not** answer ``DUPLICATE_INVOICE_REF`` for a
repeated invoice number, so that path is tested with mocks only.

[18.0.1.3.0] — 2026-12-02
-------------------------

Added
~~~~~

- **An explicit environment, checked before every call** (finding I1).
  New setting ``ipostar.environment`` (sandbox by default) with a key per
  environment (``ipostar.sandbox.api_key``, ``ipostar.production.api_key``);
  switching never uses the other key. Before every send, poll, status query
  and PDF download ``GET /account`` (cached 10 minutes) must agree: its
  ``sandbox`` flag with the environment and its ``peppol_id`` with the
  company's Peppol address (required in production). Otherwise nothing is
  sent or fetched, queued messages stay queued with the reason, and the
  administrator gets one To-Do. The edi_base send cron asks once per run
  (``_edi_preflight_send``) before it claims a message.
- The environment is stamped on every iPoštár message when it is created
  (``provider_mode``), no longer learnt from the answer after sending.
- **A production key is bound to its database** (finding I3): saving it stores
  ``database.uuid`` and ``web.base.url``. A database whose uuid or URL differs,
  or that is neutralized, refuses production until an administrator confirms
  the binding again.
- **Test connection** evaluates the answer: environment in Odoo, environment
  of the account, both Peppol IDs, match or mismatch with the reason. It no
  longer raises, so the settings it saved are kept.

- ``data/neutralize.sql`` (finding I4): ``odoo-bin neutralize`` deletes every
  iPoštár key (``ipostar.%api_key%``) and the production binding, sets the
  environment to sandbox, switches off both iPoštár crons and every company's
  *Auto-send Peppol on Invoice Post*.

Fixed
~~~~~

- **No automatic resend after an uncertain send** (finding I8). A read
  timeout, a connection dropped after sending and HTTP 500/502/504 on
  ``POST /invoices`` used to leave the message queued, and the next cron run
  posted it again: if iPoštár had stored the first, the customer got the
  invoice twice. These now raise ``SendOutcomeUnknownError``: the message
  becomes an error saying the outcome is unknown and to check the iPoštár
  portal, keeps ``send_started_at`` and the invoice stays locked. Only a
  connection that could not be opened, 402, 429 and 503 are retried (408 is
  no longer).

Changed
~~~~~~~

- Migration: the old ``ipostar.api_key`` moves to the sandbox slot and the
  environment is set to sandbox. A key that in fact belongs to the live
  account is then refused by the check (fail safe): enter it as the
  production key and switch the environment deliberately.
- Slovak translation (``i18n/sk.po``).

[18.0.1.2.0] — 2026-11-28
-------------------------

Added
~~~~~

- Received e-invoices get iPoštár's readable PDF preview
  (``GET /inbox/{id}/pdf``) attached to the draft vendor bill. New setting
  *iPoštár PDF preview* (``ipostar.inbound.pdf_preview``): ``missing``
  (default; only when the UBL embeds no PDF: the preview then becomes the
  bill's main attachment and replaces the "… - Generated by Odoo" stand-in
  Odoo's UBL importer renders for such documents), ``always`` or ``never``.
  A failed download is logged and never fails the import.
- Checked with the sandbox document 145 (``dev/ipostar-inbox-145``) through
  the real UBL importer, HTTP mocked: with the embedded PDF the bill keeps it
  and iPoštár is not asked; with it stripped the preview replaces Odoo's
  stand-in.

[18.0.1.1.0] — 2026-11-24
-------------------------

Fixed
~~~~~

- **Received invoices are no longer lost after an outage or a busy week.** The
  poll read a fixed 7-day window with at most 200 rows and no paging: an
  outage longer than 7 days, or more than 200 documents in the window, dropped
  documents silently. It now reads from one day before the last successful
  poll, splits a full listing into halves of the period until each fits, and
  downloads at most 200 new documents per run (then triggers itself again).
- The last successful poll is kept in ``ipostar.inbound.last_success`` and only
  moves once every new document is stored; the outcome of each poll is in
  ``ipostar.inbound.last_result``. Both are shown in *Settings ▸ EDI ▸ iPoštár
  ▸ Receiving*, where the date can be set back to read an older period again.
- Needs ``edi_base`` 18.0.1.9.0 (send cron commits per message, H2).

[18.0.1.0.0] — 2026-11-03
-------------------------

- Initial release, moved here from the private ``rdo_edi_ipostar``. Implements
  the ``edi_base_peppol`` transport hooks against the iPoštár REST API: send,
  delivery-status polling and inbound polling into draft vendor bills.
- Shares the **Peppol Transport** setting with ``edi_epostak_peppol``, so
  either module can pick the active transport.

- *Live-validated* against the iPoštár sandbox:

  - 2026-10-31: ``GET /account``; send to ``0245:9999999999`` →
    ``QUEUED`` → ``SENT`` with MLS ``AB`` → message ``done``; a 422 lists
    fatal rules first and stores warnings on the message.
  - 2026-11-02: a document sent to the company's own DIČ arrives in its own
    inbox and becomes a draft vendor bill with the embedded PDF intact.
    ``/inbox/{id}/xml`` returns the UBL as sent; ``/inbox/{id}/pdf`` is
    iPoštár's own preview, not the embedded PDF. A sent document cannot be
    downloaded back (``/invoices/{id}/xml`` is 404).
