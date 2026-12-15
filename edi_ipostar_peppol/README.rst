=====================
iPoštár EDI: Peppol
=====================

Sends and receives **Peppol BIS Billing 3.0** invoices and credit notes
through the **iPoštár** access point (https://ipostar.app, OSTV s.r.o., REST
API documented at https://ipostar.app/vyvojari). It is a second Peppol
transport next to ePošťák and plugs into the neutral ``edi_base_peppol``
stack. The UBL itself (Slovak Peppol BIS 3.0, DIČ, VS) is produced by
``l10n_sk_ubl_bis3``; this module only delivers it.

How it works
============

=================  ==================================================  ============================================================
Direction          iPoštár API                                         Odoo
=================  ==================================================  ============================================================
Send               ``POST /invoices`` (raw UBL, ``X-API-Key``)         ``edi.message`` ``queued`` → ``sent`` (``edi_base`` send cron)
Delivery status    ``GET /invoices/{id}``: ``SENT`` / ``FAILED``,      cron *iPoštár: Query Outbound Delivery Status* →
                   MLS ``REJECTED``                                    ``done`` / ``error``
Receive            ``GET /inbox?from=…`` + ``GET /inbox/{id}/xml``     cron *iPoštár: Poll Inbound Documents* → draft vendor bill
=================  ==================================================  ============================================================

* **Errors.** 422 ``VALIDATION_FAILED`` puts the message in ``error`` with the
  failed Schematron rules, fatal ones first. Only what iPoštár certainly did
  not take is retried by the next cron run: no connection could be opened,
  402 (out of credit), 429, 503. A read timeout, a connection dropped after
  sending and 500/502/504 mean the outcome is unknown (iPoštár may have
  stored the invoice): the message becomes an error *Outcome unknown*, keeps
  ``send_started_at`` and the invoice stays locked. It is never sent again
  by itself.
* **Idempotency.** Every ``POST /invoices`` carries ``Idempotency-Key:
  odoo-<sha256 of the XML>`` (kept 30 days by iPoštár). Sending the same
  document again after an unknown outcome is therefore safe: iPoštár answers
  with the original response (``Idempotent-Replayed: true``, noted on the
  message). ``409 DUPLICATE_INVOICE_REF`` (the invoice number is already
  there) adopts the original document id instead of failing. The sandbox does
  not enforce unique invoice numbers, so do not count on this check: the key
  is the protection, and it changes when the XML is regenerated.
* **Approval in the iPoštár zone.** The inbox is listed with
  ``includePending=true``; without it, documents waiting for approval are
  left out.
* **Delivery status.** The status cron reads the change feed
  ``GET /invoices?updatedSince=…`` / ``cursor`` (cursor in
  ``ipostar.outbound.cursor``) instead of asking each message; MLS
  rejections that arrive after *done* are applied too. If the feed fails,
  each *sent* message is asked one by one.
* **Size.** Documents over 5 MB are refused before they are sent.
* **Sandbox.** iPoštár has no separate test URL. A new account stays in
  sandbox until it is switched over in the customer zone; the API reports it.
  Sandbox test recipients: ``0245:9999999999`` (delivered, MLS ``AB``),
  ``0245:9999999998`` (always ``FAILED``), ``0245:9999999997`` (MLS
  ``REJECTED``), ``0245:<own DIČ>`` (own inbox). ``POST /sandbox/inbox``
  injects a received document (sandbox accounts only, 500 a day). Sandbox
  accounts are deleted at the end of every month.
* **Environments.** See *Environments* below: the environment is an explicit
  setting with a key of its own, checked against iPoštár before every call.
* **Receiving without an ack.** iPoštár has no acknowledge endpoint, and
  ``newForKey`` forgets a document once its XML is downloaded, before Odoo has
  stored it. Each poll therefore lists the inbox from **one day before the last
  successful poll** and skips documents already stored
  (``provider_interchange_id``). An outage of any length loses nothing: the
  next poll starts where the last good one ended.
* **Last successful poll.** Kept in the system parameter
  ``ipostar.inbound.last_success`` (UTC) and shown in *Settings ▸ EDI ▸
  iPoštár ▸ Receiving*, with the outcome of the latest poll
  (``ipostar.inbound.last_result``). It only moves forward when the poll listed
  the whole period and every new document was stored; otherwise the result says
  *INCOMPLETE* and the same period is read again. Set it earlier by hand to
  re-read an older period. Empty (first poll) means the last *N* days
  (*First poll look-back*, 7 by default).
* **Paging.** ``GET /inbox`` has no cursor, only ``from``/``to``/``limit``. A
  listing that returns a full page (200) is split into two halves of the period
  until each half fits. At most 200 new documents are downloaded per run; the
  cron then triggers itself again.
* **PDF preview.** iPoštár renders a readable PDF of every received document
  (``GET /inbox/{id}/pdf``). It is attached to the vendor bill and made its
  main attachment, in place of Odoo's rendered stand-in, when the sender
  embedded no PDF of their own (setting
  *iPoštár PDF preview*: when missing / always / never). A failed download
  does not stop the import.

Environments
============

iPoštár tells a sandbox account from a live one only by the account behind
the key, and a sandbox account can be switched over to production in the
customer zone. So the key alone decided whether invoices were real, and a
sandbox key whose account had gone live sent real invoices from a test
database. Now:

* **Environment** (``ipostar.environment``): *Sandbox* (default) or
  *Production*. Each has its own key: ``ipostar.sandbox.api_key`` and
  ``ipostar.production.api_key``. Switching never uses the other one.
* **Checked before every send, poll, status query and PDF download:**
  ``GET /account`` (cached 10 minutes per key and process) must report
  ``sandbox: true`` in the sandbox and ``sandbox: false`` in production, and
  its ``peppol_id`` must be the company's Peppol address (``0245:<DIČ>``).
  In production the ``peppol_id`` is required; a sandbox account without one
  passes (iPoštár still refuses an unknown sender). An answer without the
  ``sandbox`` flag is refused.
* **A production key is bound to the database.** Saving it in the settings
  stores ``database.uuid`` and ``web.base.url`` (and who and when). If either
  differs later (a copy of the database, another URL), or the database is
  neutralized (``database.is_neutralized``), production is refused without
  even asking iPoštár, until an administrator presses *This is the production
  database: confirm the binding*. Keep ``web.base.url.freeze`` set on the
  production server, otherwise an administrator logging in through another
  address changes ``web.base.url`` and stops sending.
* **When something does not match** nothing is sent, polled or queried. The
  messages stay ``queued`` with the reason in *Error Details*, the last poll
  says *not polled*, and the administrator (first EDI Manager, else first
  Settings user) gets one To-Do on the company contact
  (*iPoštár: nothing is sent or received*).
* **Every message carries its environment from the moment it is created**
  (``provider_mode``, shown as *Test Mode* in the sandbox).
* **Test connection** saves the settings, asks iPoštár and says: the
  environment set in Odoo, the account's environment, both Peppol IDs and
  *Match* or *MISMATCH* with the reason.
* **Upgrade from 18.0.1.2.0:** the old single ``ipostar.api_key`` moves to the
  sandbox slot and the environment is set to sandbox. If that key belongs to
  the live account, the check refuses it and nothing is sent or received: enter
  it as the production key, switch the environment to *Production* and press
  Test connection.
* **Neutralized copies.** ``data/neutralize.sql`` (run by ``odoo-bin
  neutralize``) deletes every ``ipostar.*api_key*`` parameter and the
  production binding, sets the environment to sandbox, switches off both
  iPoštár crons and *Auto-send Peppol on Invoice Post* of every company.
  ``edi_base``'s ``neutralize.sql`` switches off its send cron and puts
  outbound messages that were ready, queued or sending back to draft. A copy
  that was not neutralized is still refused by the binding check.

Configuration
=============

#. *Settings ▸ EDI ▸ iPoštár*: environment, the key of each environment
   (``ipk_…``), optionally the API URL and the first-poll look-back, and when
   to attach the PDF preview. **Test connection** checks the account against
   the environment and the company's Peppol ID.
#. **Peppol Transport**: with ePošťák installed as well, pick *iPoštár* here.
   Left empty and with no other transport, iPoštár is used.
#. Company: enable e-invoice sending (``peppol_send_enabled``). Both the
   company and the customer need a Peppol address ``0245:<DIČ>``.
#. The company bank account must be **trusted** (``allow_out_payment``).
   Otherwise Odoo 18 drops it when confirming from the invoice, the invoice
   carries no IBAN and iPoštár rejects it (SK-R-011, fatal).

Usage
=====

#. Confirm a customer invoice for a partner with a Peppol address and press
   **Send via Peppol** (or let *Auto-send Peppol on Invoice Post* do it).
   The message is queued; the *EDI: send queued messages* cron (every 2
   minutes) posts it to iPoštár.
#. The invoice tab *Peppol Messages* and *EDI ▸ Messages* show the state:
   ``queued`` → ``sending`` → ``sent`` → ``done`` (delivered) or ``error``
   with the reason. An error saying *Sending was interrupted* means the outcome
   is unknown: check the iPoštár customer zone before sending again.
#. Received invoices appear as **draft vendor bills** in the Peppol purchase
   journal after the *iPoštár: Poll Inbound Documents* cron (every 30 minutes),
   with the embedded PDF attached.

Scheduled actions
=================

=====================================================  ==========
Cron                                                   Interval
=====================================================  ==========
EDI: send queued messages (``edi_base``)               2 minutes
iPoštár: Query Outbound Delivery Status                30 minutes
iPoštár: Poll Inbound Documents                        30 minutes
=====================================================  ==========

Known issues
============

* More than 200 documents on a single day cannot be split any further: the
  poll reports *INCOMPLETE* and keeps the mark (iPoštár caps a company at
  2 000 documents a day). The paging was tested with mocked HTTP only; whether
  ``to`` is inclusive is not documented, and either reading is handled.
* A send cut off between the iPoštár call and the commit stays ``sending``
  and becomes an error after 15 minutes; it is never re-sent by itself.
  Sending it again by hand is safe (Idempotency-Key), but automatic resend
  waits until the key is verified on a live sandbox account.
* A non-UTF-8 inbound document stops the whole poll.
* ``ipostar.connector`` has no access rules (warning at start-up; it is only
  used through ``sudo``/cron).
* The company must be registered as a participant of the iPoštár account,
  otherwise sending fails with ``403 NOT_AUTHORIZED_PARTICIPANT``.

Tests
=====

``--test-tags /edi_ipostar_peppol``: HTTP is mocked, response shapes follow
the live API. One test sends UBL with an embedded PDF and checks that it
reaches iPoštár byte for byte.

Live-validated against the iPoštár sandbox, see ``CHANGELOG.rst``.

Slovensky (stručne)
===================

**Na čo slúži:** odosiela a prijíma e-faktúry (Peppol BIS 3.0) cez prístupový
bod iPoštár. Faktúra sa po kliknutí *Odoslať cez Peppol* zaradí do fronty
a do 2 minút odíde; stav doručenia sa overuje každých 30 minút. Prijaté
e-faktúry sa každých 30 minút stiahnu ako koncepty dodávateľských faktúr
aj s PDF.

**Kontrola príjmu:** *Nastavenia ▸ EDI ▸ iPoštár ▸ Receiving* ukazuje
*Last successful poll* (posledné úplné stiahnutie, UTC) a výsledok
posledného pokusu. Ďalšie stiahnutie začína deň pred posledným úspešným,
takže ani dlhší výpadok nič nestratí. *INCOMPLETE* znamená, že niektorý
doklad sa nestiahol – rovnaké obdobie sa načíta znova. Dátum sa dá ručne
posunúť dozadu, ak treba znova načítať staršie obdobie (už stiahnuté doklady
sa preskočia).

**Neistý výsledok:** pri timeoute alebo odpovedi 500/502/504 na odoslanie sa
správa už automaticky neposiela znova (mohla by vzniknúť duplicitná faktúra).
Ostane v chybe *Výsledok neznámy … over v portáli iPoštáru* a faktúra ostane
zamknutá. Znova sa skúša iba to, čo určite neodišlo (bez spojenia, 402, 429,
503).

**Prerušené odoslanie:** chyba *Sending was interrupted* znamená, že nie je
isté, či doklad odišiel. Najprv ho over v zóne iPoštáru, až potom odošli
znova. Faktúra ostáva zamknutá.

**Prostredia:** *Nastavenia ▸ EDI ▸ iPoštár* – prostredie *Sandbox*
(predvolené) alebo *Ostrá prevádzka*, každé s vlastným kľúčom. Pred každým
odoslaním, stiahnutím a dopytom na stav sa overí ``GET /account``: príznak
sandbox musí sedieť s prostredím a ``peppol_id`` účtu s Peppol ID firmy. Ostrý
kľúč je po uložení viazaný na túto databázu (``database.uuid`` +
``web.base.url``); kópia databázy alebo neutralizovaná databáza ho nepoužije,
kým správca väzbu vedome nepotvrdí. Pri nezhode nič neodíde ani sa nestiahne,
správy ostanú vo fronte a správca dostane aktivitu. Po upgrade z 18.0.1.2.0
je starý kľúč v sandbox slote; ak patrí ostrému účtu, kontrola ho odmietne.
``odoo-bin neutralize`` zmaže kľúče a väzbu, nastaví sandbox, vypne crony
iPoštáru aj ``edi_base`` a automatické odosielanie a správy vo fronte vráti
do konceptu.

**Nastavenie:** *Nastavenia ▸ EDI ▸ iPoštár* – prostredie a kľúče (``ipk_…``),
**Test connection** (povie prostredie, Peppol ID a zhodu/nezhodu), *Peppol
Transport* = iPoštár. Firma: zapnuté posielanie e-faktúr, Peppol adresa ``0245:<DIČ>``
registrovaná v účte iPoštáru, bankový účet označený ako dôveryhodný.

**Obmedzenia:** sandbox simuluje doručenie (testovací príjemca
``0245:9999999999``); viac ako 200 dokladov za jeden deň – pozri
*Known issues*.

Credits
=======

* Rimedo, s.r.o. <https://rimedo.net>

License: AGPL-3.0 or later (see the LICENSE file).
