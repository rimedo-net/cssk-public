=========
Changelog
=========

All notable changes to **edi_base_peppol** are documented here.
Versioning follows the Odoo manifest (``19.0.x.y.z``); format follows Keep a Changelog.

[Unreleased]
------------

[18.0.1.8.5] — 2026-12-16
-------------------------

Fixed
~~~~~

- **What the send cron writes is in the language of the company**: the
  error, the history line and the To-Do used to be in OdooBot's English.
- **Peppol Response…** has no decision filled in; it used to offer *Rejected*.
- The note that a document is already being sent names its status in the
  user's language. *Check on Peppol* on an invoice is translated.
- The status badge of the e-invoice is in the user's language, as on 19.0.

[18.0.1.8.4] — 2026-12-16
-------------------------

Fixed
~~~~~

- **A response to the supplier that did not leave** is told to whoever sent
  it, under its own name; it used to be "e-invoice not delivered" for the
  salesperson of the bill. While queued, the history says the response is
  prepared for sending, with its name in the user's language.

[18.0.1.8.3] — 2026-12-16
-------------------------

Fixed
~~~~~

- *Send & Print* on Odoo 18 offers the e-invoice as the default where it applies.
  Until now it stayed on e-mail, so only the PDF left.

[18.0.1.8.2] — 2026-12-15
-------------------------

Fixed
~~~~~

- *Send via Peppol* works for an EDI User, who may only read EDI messages.

[18.0.1.8.1] — 2026-12-15
-------------------------

Fixed
~~~~~

- Sending needs no EDI group: whoever may send the invoice may send it via Peppol.
- A refused invoice goes out again with its corrected content, also from *Send*
  on the EDI message.
- A problem with automatic sending no longer keeps the invoice from being posted.
- The settings migration has an 18.0 number, so it runs on 18.0.

[18.0.1.8.0] — 2026-12-02
-------------------------

Fixed
~~~~~

- **Received invoices are deduplicated by sender, not by number** (finding
  I9). An inbound UBL counted as a duplicate when any stored message had the
  same ``cbc:ID``: a second supplier's invoice with the same number was
  skipped (and acknowledged), and lost. The key is now kind + sender endpoint
  + receiver endpoint + number (``_inbound_duplicate_domain``, as on 19.0); a
  document whose sender cannot be read is stored, not deduplicated. A real
  duplicate is no longer dropped into the log: it is stored as an error
  message saying which message it duplicates, and nothing is created from it
  (``_inbound_keep_duplicate``). edi_base dropped the
  ``UNIQUE(message_id, direction)`` constraint that made such a second
  invoice impossible to store at all.
- **A failed or rejected e-invoice is said on the invoice** (finding I18).
  When the send cron failed, only the message's badge changed. Now an
  outbound message turning ``error`` (send failure, unknown outcome, iPoštár
  ``FAILED``, receiver's MLS rejection) posts the reason in the invoice's
  chatter and gives the invoice's salesperson (else its creator, else the
  administrator) one open To-Do *Peppol: e-invoice not delivered*; a later
  failure updates that To-Do instead of adding another. An inbound Invoice
  Response or MLR with code ``RE`` (rejected) does the same.
- Slovak translation of the new texts.

[18.0.1.7.0] — 2026-11-28
-------------------------

Added
~~~~~

- **Peppol in the invoice lists.** Customer invoices and vendor bills show
  *Customer on Peppol* (customers only) and *Peppol*, the state of the latest
  Peppol message: the one sent for a customer document, the one received for
  a vendor bill (badges; both columns can be hidden). *Peppol Invoice
  Response* is available as an optional column. The new stored field
  ``account.move.peppol_state`` adds the filters *Peppol: in progress*,
  *Peppol: delivered / received*, *Peppol: error* and *Group by Peppol*.

Fixed
~~~~~

- Test ``test_the_migration_keeps_what_was_sending`` flushes the ORM before the
  raw-SQL migration it calls (it failed on every run; no code change).

Added
~~~~~

- **Check on Peppol: a provider-neutral participant lookup** (``edi.peppol.smp``,
  partner-form button). It asks the network directly, SML (DNS NAPTR) → SMP
  (ServiceGroup), so it needs no access point account and works with iPoštár,
  which has no lookup API, as well as with any other provider. It uses
  OpenPeppol's own SML zone ``participant.sml.prod.tech.peppol.org``; the old
  European Commission zone and its ``B-<md5>`` CNAMEs no longer answer, which
  is why Odoo's deprecated direct lookup finds nobody. When the configured
  address is not registered, a Slovak contact's VAT number is tried as
  ``0245:<DIČ>`` and ``9950:SK<DIČ>``, and a hit becomes the contact's Peppol
  address. DNS goes through ``dnspython`` when installed, otherwise through
  DNS-over-HTTPS. Verified live: a Slovak company Odoo had addressed as
  ``9950:SK…`` was found and corrected to its real ``0245:…`` registration.
- **Check on Peppol on customer invoices and credit notes** too: the same
  check for the invoice's customer, with its answer as a badge in the header,
  so a missing or wrong Peppol address is found before posting.

Fixed
~~~~~

- An outbound message in the new ``edi_base`` state ``sending`` counts as on
  its way, like ``queued`` and ``sent``: Send via Peppol does not emit it again.
- **The 19.0.1.4.0 upgrade could not run on a Method A database.** Its
  post-migrate set the new company settings through ``company.write()``, and
  core's ``res.company.write()`` calls ``_set_category_defaults()``, which
  ``stock_account`` overrides to write an ``ir.default`` for
  ``product.category.property_valuation``. An upgrade builds the registry one
  module at a time, and this one loads after ``stock_account`` but before
  ``stock_account_method_a`` — the module that adds ``perpetual`` to that
  selection — so the write raised *Invalid value for
  product.category.property_valuation: perpetual* and rolled the whole upgrade
  back. Retrying re-ran the same migration and failed the same way, so no
  module on such a database could be upgraded at all. The three company
  columns are now set in SQL, which never reaches that hook. Found on a
  customer database, and verified both ways on a scratch 19.0 database with
  Method A installed and a ``perpetual`` company: the ORM version reproduces
  the failure, this version upgrades cleanly and writes the same values.
  There is no automated test — an Odoo migration runs outside the test
  framework, and the failure needs a real partial registry.
- A ``peppol.purchase_journal_id`` parameter holding a non-ASCII digit passed
  ``str.isdigit()`` and then raised in ``int()``, aborting the upgrade.

[19.0.1.5.1] — 2026-10-01
-------------------------

Added
~~~~~

- **Slovak translation, 101/101 terms** (``i18n/sk.po`` + ``.pot``, the module's
  first catalogue). Verified by loading it into a database and reading the
  strings back in ``sk_SK`` — field labels, help, both selection sets and the
  view text — not only by the exporter's own count, which was green while three
  groups were still English.

Changed
~~~~~~~

- **Renamed the company switch to "Allow e-invoicing via Peppol"** and said in
  the form what it means. "Send e-invoices via Peppol" read like the routing
  decision, which it is not, and competed for meaning with the per-contact
  ``Invoice sending`` field that actually makes that decision — it was taken for
  a duplicate of it. The field now states that it is a permission: on, the
  company MAY e-invoice; which documents do is per contact, and for contacts
  with no preference by ``Peppol scope``. Off, nothing of this company's goes
  out through Peppol whatever a contact says, and each invoice shows why on its
  Peppol badge. Also spelled out that **receiving vendor bills is unaffected** —
  the switch is outbound only, which was not obvious from either the label or
  the help.

[19.0.1.5.0] — 2026-10-01
-------------------------

Added
~~~~~

- **The e-invoice is a delivery channel on the contact.** Odoo's *Invoice
  sending* (``invoice_sending_method``, Accounting tab, now visible outside debug
  mode) gains *by e-invoice (Peppol)*, keyed ``edi_peppol`` so it is never
  confused with Odoo's own ``account_peppol``. An explicit choice on the contact
  wins: e-invoice routes to Peppol even outside the company's scope, any other
  method gives the PDF. With nothing chosen, the company's scope decides. A
  Slovak business inside the mandate that is set to another method shows a
  warning on the contact.
- **Send & Print** offers the e-invoice, checked by default instead of email
  when the invoice routes to Peppol, and sends through the installed EDI
  provider. If ``account_peppol`` is installed too, its method is dropped from
  the defaults: one invoice, one access point.

[19.0.1.4.0] — 2026-09-29
-------------------------

Changed
~~~~~~~

- **Peppol is per company.** Sending is enabled per company, and so are
  auto-send and the purchase journal for inbound bills (they were
  database-wide parameters). One database can hold a company that must send
  e-invoices and one that must not.
- **Every customer document says how it goes out:** Peppol e-invoice, PDF, or
  "Peppol, but blocked", with the reason, on the invoice. Under the company
  scope *Slovak mandate* only a domestic document to a business or public body
  (a company, or a partner with a VAT number) is an e-invoice; consumers, Czech
  and other foreign customers get the PDF, and a Slovak business without a
  Peppol address is *blocked* and noted in the chatter when auto-send is on.
  The scope *any customer with a Peppol address* is the former behaviour.

Upgrade note
~~~~~~~~~~~~

- The migration enables sending for every company whose partner has a Peppol
  address, keeps the former scope, copies the auto-send flag to every company
  and gives the configured purchase journal to its company: nothing changes
  until a company is switched to the Slovak mandate.

[19.0.1.3.0] — 2026-08-22
-------------------------

- **Fix: export through the partner's Peppol builder, not always the generic
  one.** ``_peppol_generate_ubl`` hard-coded ``account.edi.xml.ubl_bis3``, so a
  national BIS3 subclass registered by an l10n module never ran on the Peppol
  send path. For Slovakia that silently dropped ``l10n_sk_ubl_bis3``'s
  *variabilný symbol* → ``cbc:PaymentID`` (BT-83) mapping — the field the
  receiving bank reconciles on — from every invoice put on the network. The new
  ``account.move._peppol_builder`` resolves the builder from the customer's
  ``invoice_edi_format``, constrained to formats core marks ``on_peppol`` so a
  partner set to a non-Peppol format (Factur-X, …) cannot have that document
  handed to a Peppol transport, and falls back to ``ubl_bis3``.

  The fallback tests ``builder is None``, **not** truthiness: a builder is an
  ``AbstractModel`` whose recordset is empty and therefore falsy, so the
  natural-looking ``_get_edi_builder(fmt) or ubl_bis3`` silently discards every
  national builder. The first cut of this fix had exactly that bug and only a
  live send exposed it — ``cbc:PaymentID`` carried the raw invoice number
  instead of the VS. Regression-covered in ``tests/test_peppol_builder.py``.

  *Live-validated* 2026-08-22 against the ePošťák sandbox: the SK builder is
  selected and BT-83 carries ``202600002`` for invoice ``INV/2026/00002``.

[19.0.1.2.0] — 2026-08-03
-------------------------

- **Add: outbound Peppol Invoice Response** (buyer rejects/disputes a received
  vendor bill). A "Peppol Response…" button on Peppol-received vendor bills
  opens a wizard (response code ``RE``/``UQ``/``CA``/``AP``/… + coded reasons +
  free-text note); ``account.move._peppol_build_invoice_response`` renders the
  UBL ``ApplicationResponse`` (``invoice_response:3``) — sender = us (buyer),
  receiver = supplier, ``DocumentReference/ID`` = the supplier's invoice id —
  and ``_peppol_emit_invoice_response`` dispatches it via the provider hook and
  records ``account.move.peppol_ir_sent_status``. New ``edi.peppol.clarification``
  code list (``OPStatusReason`` / ``OPStatusAction``) mirrors Odoo core for
  interop. *Live-validated*: eXite accepted the built response.

[19.0.1.1.0] — 2026-08-03
-------------------------

- **Add: inbound Peppol Invoice Response.** An ``ApplicationResponse`` is now
  sub-classified by CustomizationID into ``MLR`` vs ``InvoiceResponse``; a
  received Invoice Response is matched to the sent customer invoice and its
  business decision recorded on ``account.move.peppol_ir_status`` /
  ``peppol_ir_reason`` (+ chatter + badge). Status-reason parsing added.

[19.0.1.0.0] — 2026-08-03
-------------------------

- Initial extraction of the **provider-neutral** Peppol BIS Billing 3.0 stack
  out of ``edi_editel_peppol`` so any transport provider (Editel eXite, GRiT
  Orion, …) can reuse it. Carries:

  - ``doc_family='peppol'`` registration; UBL classification (Invoice /
    CreditNote / ApplicationResponse) and envelope parsing on ``edi.message``;
    the inbound seams (dedup on ``cbc:ID``, ``doc_family`` stamping,
    commit-tolerant dispatch).
  - Outbound BIS3 invoice generation (``account.edi.xml.ubl_bis3``) with two
    transport hooks a provider implements — ``account.move._peppol_provider``
    (provider key) and ``_peppol_send`` (enqueue via the provider connector) —
    plus the "Send via Peppol" button, opt-in auto-send, and the derived
    ``peppol_status`` badge (read via ``sudo`` so viewing an invoice needs no
    EDI rights).
  - Inbound: UBL Invoice/CreditNote → **draft vendor bill** (core UBL decoder),
    and **MLR** (ApplicationResponse) → ``peppol_response`` on the sent
    document + chatter.
  - Provider-agnostic inbound dispatch keyed on ``doc_family='peppol'``.
  - The **Peppol Messages** tab (EDI-user gated) and a neutral Settings block.

  Config parameters are ``peppol.auto_send`` / ``peppol.purchase_journal_id``.
