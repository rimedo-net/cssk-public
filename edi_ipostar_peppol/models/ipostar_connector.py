# Copyright 2026 Rimedo, s.r.o.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""iPoštár connector — the ``edi.connector.mixin`` transport for ipostar.app.

REST API (https://ipostar.app/vyvojari), authenticated by ``X-API-Key: ipk_…``:

* ``POST /invoices`` — raw UBL 2.1 Invoice/CreditNote (Peppol BIS 3.0) as
  ``application/xml``; iPoštár validates (XSD + Schematron incl. SK CIUS) and
  answers ``id`` + ``status``. 422 ``VALIDATION_FAILED`` lists ``issues``.
  Every send carries an ``Idempotency-Key`` derived from the document bytes
  (kept 30 days by iPoštár): the same document sent again is answered with the
  original response (``Idempotent-Replayed: true``) and is neither delivered
  nor billed twice. An invoice number iPoštár already has is refused with 409
  ``DUPLICATE_INVOICE_REF`` naming the original document, which is adopted.
* ``GET /invoices/{id}`` — ``QUEUED → SENDING → SENT`` or ``FAILED``;
  ``SENT`` means the receiver's access point took it. ``mls_status`` carries
  the Message Level Status (``ACCEPTED`` / ``REJECTED`` + ``mls_reason``,
  ``AB`` in sandbox).
* ``GET /invoices?updatedSince=…&cursor=…`` — every outbound document whose
  status or MLS changed, so one listing replaces a call per message and an
  MLS rejection that comes after ``SENT`` is still seen. The cursor is kept in
  ``ipostar.outbound.cursor``.
* ``GET /inbox`` + ``GET /inbox/{id}/xml`` — received documents.
* ``GET /inbox/{id}/pdf`` — iPoštár's readable preview of a received
  document, attached to the vendor bill (``ipostar.inbound.pdf_preview``).

There is no separate sandbox URL: a new iPoštár account *is* in sandbox until
switched over, and ``GET /account`` and every send answer say so
(``sandbox``). The key alone therefore decides whether a document is real, and
a sandbox key whose account was switched over silently becomes a production
key. So the environment is an explicit setting (``ipostar.environment``,
sandbox unless set), with a key of its own for each environment, and before
anything is sent, polled or queried ``GET /account`` must agree with it: the
``sandbox`` flag with the environment, the account's ``peppol_id`` with the
company's Peppol address. A production key is moreover bound to the database
it was entered in (``database.uuid`` and ``web.base.url``); a copy of the
database, or a neutralized one, refuses to work in production. Anything that
does not match leaves the documents where they are and tells the
administrator with an activity.

Inbound has no acknowledge call. ``newForKey`` forgets a document as soon as
its XML has been downloaded — before Odoo has stored it — so it is deliberately
not used. Instead every poll lists the inbox from the last successful poll
(minus a day of overlap) and skips ids already stored; a document whose import
failed is simply picked up again.

``GET /inbox`` has no cursor or offset, only ``from`` / ``to`` / ``limit``. A
listing that comes back full may hide more, so the period is split in halves
until every part fits under the limit. The time of the last poll that saw
everything is kept in the system parameter ``ipostar.inbound.last_success``
(shown, and editable to re-read an older period, in Settings → EDI → iPoštár);
it only moves forward once every new document of that poll is stored.
"""

import datetime
import hashlib
import logging
import time
from urllib.parse import quote
from xml.etree import ElementTree

import requests
from urllib3.exceptions import ConnectTimeoutError  # NewConnectionError too

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.edi_base.exceptions import RetryableJobError, SendOutcomeUnknownError

_logger = logging.getLogger(__name__)

PROVIDER = "ipostar"
SANDBOX = "sandbox"
PRODUCTION = "production"

CBC_NS = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"

DEFAULT_BASE_URL = "https://ipostar.app/api/v1"
DEFAULT_LOOKBACK_DAYS = 7
DEFAULT_INBOX_LIMIT = 200
# Re-read this much before the last successful poll: a document delivered just
# before it may be listed under an earlier date than the moment it arrived.
OVERLAP = datetime.timedelta(days=1)
# New documents downloaded per run; more → the cron is triggered again.
MAX_FETCH_PER_RUN = 200

# Environment and credentials: one key per environment, never the other's.
PARAM_ENVIRONMENT = "ipostar.environment"
PARAM_API_KEY = {
    SANDBOX: "ipostar.sandbox.api_key",
    PRODUCTION: "ipostar.production.api_key",
}
#: The single key of 18.0.1.2.0 and earlier; moved to the sandbox slot.
PARAM_LEGACY_API_KEY = "ipostar.api_key"
# What a production key was entered on: a copy of the database differs.
PARAM_BOUND_UUID = "ipostar.production.database_uuid"
PARAM_BOUND_URL = "ipostar.production.web_base_url"
PARAM_BOUND_AT = "ipostar.production.bound_at"
PARAM_BOUND_BY = "ipostar.production.bound_by"
# GET /account answers are reused this long (seconds) per key.
ACCOUNT_CACHE_SECONDS = 600
# A Peppol participant id may come with its ICD scheme prefix.
PARTICIPANT_PREFIX = "iso6523-actorid-upis::"

PARAM_LAST_SUCCESS = "ipostar.inbound.last_success"
# GET /invoices change feed: "<key digest>|<cursor>" (a cursor of another key
# or environment is never reused).
PARAM_OUTBOUND_CURSOR = "ipostar.outbound.cursor"
STATUS_FEED_LIMIT = 1000
# Pages read per cron run; more → read on the next run from the stored cursor.
STATUS_FEED_MAX_PAGES = 20
PARAM_LAST_RESULT = "ipostar.inbound.last_result"
TIMEOUT = 60
# iPoštár validates documents up to 5 MB; embedded attachments are base64,
# a third larger than the files themselves.
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024

# ipostar.inbound.pdf_preview: when a received bill gets iPoštár's PDF preview.
PDF_PREVIEW_MISSING = "missing"  # only when the document embeds no PDF
PDF_PREVIEW_ALWAYS = "always"
PDF_PREVIEW_NEVER = "never"
PDF_PREVIEW_MODES = (PDF_PREVIEW_MISSING, PDF_PREVIEW_ALWAYS, PDF_PREVIEW_NEVER)

# Statuses of GET /invoices/{id}
STATUS_PENDING = {"QUEUED", "SENDING", "ISSUED"}
STATUS_DONE = {"SENT"}
STATUS_ERROR = {"FAILED"}

# Retried automatically only when iPoštár certainly did not take the request:
# 402 (no credit, fixed by a top-up), 429 and 503 (refused, fixed by waiting)
# keep the message queued. A 500/502/504 or a read timeout may come after
# iPoštár stored the invoice: the outcome is unknown and nothing is sent again
# by itself. A human "Send again" is safe, though: it carries the same
# Idempotency-Key, so a document iPoštár already has is only replayed.
RETRYABLE_STATUS = {402, 429, 503}

# 409 codes of POST /invoices
DUPLICATE_INVOICE_REF = "DUPLICATE_INVOICE_REF"
IDEMPOTENCY_IN_PROGRESS = "IDEMPOTENCY_IN_PROGRESS"
IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"


class IpostarApiError(Exception):
    def __init__(self, message, status=None, retry_after=None, not_sent=False,
                 body=None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        # The decoded JSON answer, if any (409 carries the original ``id``).
        self.body = body if isinstance(body, dict) else {}
        # True only when the request certainly never reached iPoštár.
        self.not_sent = not_sent

    @property
    def retryable(self):
        if self.status is None:
            return self.not_sent
        return self.status in RETRYABLE_STATUS

    @property
    def code(self):
        """iPoštár's error code (``error`` or ``code``), upper case."""
        for key in ("code", "error"):
            value = self.body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip().upper()
        return ""

    @property
    def outcome_unknown(self):
        """The request may have been taken: no answer, or a server error
        other than 503."""
        if self.status is None:
            return not self.not_sent
        return self.status >= 500 and self.status not in RETRYABLE_STATUS


def _request_not_sent(exc):
    """Whether a ``requests`` failure happened before anything was sent:
    the connection could not be opened (refused, DNS, connect timeout). A
    read timeout or a connection dropped later may follow a stored request."""
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    if isinstance(exc, requests.exceptions.ConnectionError):
        reason = exc.args[0] if exc.args else None
        reason = getattr(reason, "reason", reason)
        return isinstance(reason, ConnectTimeoutError)
    return False


class IpostarEnvironmentError(RetryableJobError):
    """The environment check refused: nothing was sent or fetched.

    Retryable on purpose: the document stays queued and leaves once the
    administrator has put the configuration right.
    """


#: {(database, environment, base url, key digest): (monotonic time, account)}
_ACCOUNT_CACHE = {}


def _normalize_participant(value):
    value = str(value or "").strip()
    if value.lower().startswith(PARTICIPANT_PREFIX):
        value = value[len(PARTICIPANT_PREFIX):]
    return value.lower()


def _normalize_url(value):
    return str(value or "").strip().rstrip("/").lower()


class IpostarConnector(models.TransientModel):
    _name = "ipostar.connector"
    _inherit = ["edi.connector.mixin"]
    _description = "iPoštár Connector"

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def _get_environment(self):
        """'sandbox' unless production is set explicitly."""
        value = self.env["ir.config_parameter"].sudo().get_param(PARAM_ENVIRONMENT)
        return PRODUCTION if value == PRODUCTION else SANDBOX

    def _get_config(self):
        ICP = self.env["ir.config_parameter"].sudo()
        environment = self._get_environment()
        return {
            "environment": environment,
            "base_url": (ICP.get_param("ipostar.base_url") or DEFAULT_BASE_URL).rstrip("/"),
            "api_key": (ICP.get_param(PARAM_API_KEY[environment]) or "").strip(),
            "lookback_days": int(
                ICP.get_param("ipostar.inbound.lookback_days") or DEFAULT_LOOKBACK_DAYS
            ),
        }

    def _validate_config(self):
        cfg = self._get_config()
        if not cfg["api_key"]:
            raise UserError(
                _(
                    "The iPoštár API key for the %(environment)s environment is "
                    "not set. Generate one in the iPoštár customer zone and enter "
                    "it in Settings → EDI → iPoštár.",
                    environment=self._environment_label(cfg["environment"]),
                )
            )
        if not cfg["base_url"].startswith("https://"):
            # iPoštár answers plain http with 403 https_required.
            raise UserError(_("The iPoštár API URL must use https://."))
        return cfg

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------

    @staticmethod
    def _error_text(response):
        try:
            data = response.json()
        except ValueError:
            return (response.text or "")[:500]
        if not isinstance(data, dict):
            return str(data)[:500]
        parts = [str(data.get(k)) for k in ("error", "code", "message") if data.get(k)]
        # Fatal rules first: they are why the document was refused; warnings
        # are listed after them for whoever fixes the partner/invoice anyway.
        issues = sorted(
            data.get("issues") or [],
            key=lambda i: (i.get("flag") or "") != "fatal",
        )
        for issue in issues:
            message = issue.get("message") or ""
            rule = issue.get("ruleId") or ""
            if rule and rule not in message:
                message = "[%s] %s" % (rule, message)
            parts.append("%s: %s" % ((issue.get("flag") or "?").upper(), message))
        return "\n".join(parts) or (response.text or "")[:500]

    def _request(self, cfg, method, path, data=None, params=None,
                 content_type=None, expected=(200,), raw=False, headers=None):
        extra = headers or {}
        headers = {"X-API-Key": cfg["api_key"], "Accept": "application/json"}
        if content_type:
            headers["Content-Type"] = content_type
        headers.update(extra)
        url = "%s%s" % (cfg["base_url"], path)
        try:
            response = requests.request(
                method, url, headers=headers, data=data, params=params,
                timeout=TIMEOUT,
            )
        except requests.RequestException as e:
            not_sent = _request_not_sent(e)
            raise IpostarApiError(
                _("iPoštár is not reachable: %s", e) if not_sent
                else _("iPoštár did not answer: %s", e),
                not_sent=not_sent,
            ) from e
        if response.status_code not in expected:
            retry_after = response.headers.get("Retry-After")
            try:
                body = response.json()
            except ValueError:
                body = None
            raise IpostarApiError(
                _(
                    "iPoštár %(method)s %(path)s → HTTP %(status)s: %(detail)s",
                    method=method,
                    path=path,
                    status=response.status_code,
                    detail=self._error_text(response),
                ),
                status=response.status_code,
                retry_after=int(retry_after) if (retry_after or "").isdigit() else None,
                body=body,
            )
        if raw:
            return response
        try:
            return response.json() if response.content else {}
        except ValueError:
            return {}

    def _parse_envelope(self, raw):
        """Envelope fields edi_base reads from the connector: the UBL cbc:ID
        (message id / inbound dedup). Refuses DTDs like edi_base_peppol."""
        raw = raw.encode("utf-8") if isinstance(raw, str) else (raw or b"")
        head = raw[:8192].lower()
        if not raw or b"<!doctype" in head or b"<!entity" in head:
            return {}
        try:
            root = ElementTree.fromstring(raw)
        except ElementTree.ParseError:
            return {}
        el = root.find("{%s}ID" % CBC_NS)
        return {"message_id": (el.text or "").strip() if el is not None else ""}

    def _authenticate(self):
        """Test the key: GET /account."""
        cfg = self._validate_config()
        return self._request(cfg, "GET", "/account")

    # ------------------------------------------------------------------
    # Environment check: GET /account, database binding
    # ------------------------------------------------------------------

    @api.model
    def _environment_label(self, environment):
        return _("production") if environment == PRODUCTION else _("sandbox")

    def _company_participant(self, company=None):
        """The company's Peppol address as ``scheme:endpoint``, or ''."""
        company = company or self.env.company
        partner = company.partner_id.commercial_partner_id
        if not (partner.peppol_eas and partner.peppol_endpoint):
            return ""
        return "%s:%s" % (partner.peppol_eas.strip(), partner.peppol_endpoint.strip())

    @staticmethod
    def _account_cache_key(cfg, dbname):
        digest = hashlib.sha256(cfg["api_key"].encode()).hexdigest()
        return (dbname, cfg["environment"], cfg["base_url"], digest)

    def _account(self, cfg, refresh=False):
        """``GET /account``, reused for :data:`ACCOUNT_CACHE_SECONDS`."""
        key = self._account_cache_key(cfg, self.env.cr.dbname)
        cached = _ACCOUNT_CACHE.get(key)
        if cached and not refresh and time.monotonic() - cached[0] < ACCOUNT_CACHE_SECONDS:
            return cached[1]
        account = self._request(cfg, "GET", "/account")
        if not isinstance(account, dict):
            account = {}
        _ACCOUNT_CACHE[key] = (time.monotonic(), account)
        return account

    @api.model
    def _clear_account_cache(self):
        dbname = self.env.cr.dbname
        for key in [k for k in _ACCOUNT_CACHE if k[0] == dbname]:
            _ACCOUNT_CACHE.pop(key, None)

    def _binding_problem(self):
        """Why the production key may not be used in this database, or ''.

        A production key is bound to the database it was entered in by
        ``database.uuid`` and ``web.base.url``. A copy of the database keeps
        the key but not the uuid (a restored dump under a new name gets a new
        one on neutralization) or not the URL, and a neutralized database
        says so outright.
        """
        ICP = self.env["ir.config_parameter"].sudo()
        if str(ICP.get_param("database.is_neutralized") or "").lower() in ("1", "true"):
            return _(
                "This database is neutralized (a copy for testing); it never "
                "works with the production iPoštár account."
            )
        bound_uuid = ICP.get_param(PARAM_BOUND_UUID)
        if not bound_uuid:
            return _(
                "The production key is not bound to this database. Confirm "
                "the binding in Settings → EDI → iPoštár if this is the "
                "production database."
            )
        if bound_uuid != ICP.get_param("database.uuid"):
            return _(
                "The production key was entered in another database "
                "(database.uuid differs): this looks like a copy of it. "
                "Nothing is sent or received until an administrator confirms "
                "the binding in Settings → EDI → iPoštár."
            )
        bound_url = ICP.get_param(PARAM_BOUND_URL)
        current_url = ICP.get_param("web.base.url")
        if _normalize_url(bound_url) != _normalize_url(current_url):
            return _(
                "The production key was bound to %(bound)s, but this database "
                "now runs at %(current)s. Nothing is sent or received until an "
                "administrator confirms the binding in Settings → EDI → iPoštár.",
                bound=bound_url or "-",
                current=current_url or "-",
            )
        return ""

    @api.model
    def _bind_production_key(self):
        """Bind the production key to this database (uuid + URL)."""
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param(PARAM_BOUND_UUID, ICP.get_param("database.uuid") or "")
        ICP.set_param(PARAM_BOUND_URL, ICP.get_param("web.base.url") or "")
        ICP.set_param(PARAM_BOUND_AT, fields.Datetime.to_string(fields.Datetime.now()))
        ICP.set_param(PARAM_BOUND_BY, self.env.user.login or str(self.env.uid))
        self._clear_account_cache()

    @api.model
    def _unbind_production_key(self):
        ICP = self.env["ir.config_parameter"].sudo()
        for param in (PARAM_BOUND_UUID, PARAM_BOUND_URL, PARAM_BOUND_AT, PARAM_BOUND_BY):
            ICP.set_param(param, False)
        self._clear_account_cache()

    def _account_problem(self, cfg, account):
        """Why ``account`` (a ``GET /account`` answer) does not match the
        configured environment and the company, or ''."""
        environment = cfg["environment"]
        sandbox = account.get("sandbox")
        if not isinstance(sandbox, bool):
            return _(
                "iPoštár did not say whether the account is in sandbox "
                "(GET /account has no 'sandbox' flag), so it is not known "
                "whether documents would be real."
            )
        if sandbox != (environment == SANDBOX):
            return _(
                "The environment is set to %(environment)s, but the key belongs "
                "to a %(account)s iPoštár account. Enter the key of the right "
                "account, or switch the environment deliberately in "
                "Settings → EDI → iPoštár.",
                environment=self._environment_label(environment),
                account=self._environment_label(SANDBOX if sandbox else PRODUCTION),
            )
        own = self._company_participant()
        theirs = _normalize_participant(account.get("peppol_id"))
        if environment == PRODUCTION:
            if not own:
                return _(
                    "Company %s has no Peppol address (EAS + endpoint), so the "
                    "production account cannot be checked against it.",
                    self.env.company.display_name,
                )
            if theirs != own.lower():
                return _(
                    "The production iPoštár account is %(account)s, but company "
                    "%(company)s is %(own)s on Peppol.",
                    account=account.get("peppol_id") or _("without a Peppol ID"),
                    company=self.env.company.display_name,
                    own=own,
                )
        elif theirs and own and theirs != own.lower():
            # A sandbox account may have no Peppol ID yet; if it has one, it
            # must be the company's.
            return _(
                "The sandbox iPoštár account is %(account)s, but company "
                "%(company)s is %(own)s on Peppol.",
                account=account.get("peppol_id"),
                company=self.env.company.display_name,
                own=own,
            )
        return ""

    def _check_environment(self, cfg, refresh=False):
        """Everything that decides whether a call may go out, as
        ``(account, problem)``; ``problem`` is '' when all matches.

        Raises :class:`IpostarApiError` when iPoštár cannot be asked.
        """
        if cfg["environment"] == PRODUCTION:
            problem = self._binding_problem()
            if problem:
                return {}, problem
        account = self._account(cfg, refresh=refresh)
        return account, self._account_problem(cfg, account)

    def _ensure_environment(self, cfg):
        """Raise :class:`IpostarEnvironmentError` unless sending, polling or
        querying may go out; tells the administrator when it refuses."""
        try:
            _account, problem = self._check_environment(cfg)
        except IpostarApiError as e:
            # Not a mismatch: iPoštár cannot be asked right now. Nothing goes
            # out, and the next run asks again.
            raise IpostarEnvironmentError(
                _("iPoštár environment check failed, nothing was sent or "
                  "fetched: %s", e)
            ) from e
        if problem:
            self._notify_environment_problem(problem)
            raise IpostarEnvironmentError(
                _("iPoštár environment check refused, nothing was sent or "
                  "fetched: %s", problem)
            )
        return True

    def _environment_admin(self):
        """Who is told about a refused environment check."""
        Users = self.env["res.users"].sudo()
        company = self.env.company
        for group in ("edi_base.group_edi_manager", "base.group_system"):
            group = self.env.ref(group, raise_if_not_found=False)
            if not group:
                continue
            users = group.sudo().users.filtered(
                lambda u: u.active and not u.share and u.id != SUPERUSER_ID
                and company in u.company_ids
            ).sorted("id")
            if users:
                return users[0]
        return self.env.ref("base.user_admin", raise_if_not_found=False) or Users

    def _notify_environment_problem(self, problem):
        """One open To-Do per company for the administrator, never a pile."""
        partner = self.env.company.partner_id.sudo()
        user = self._environment_admin()
        summary = _("iPoštár: nothing is sent or received")
        Activity = self.env["mail.activity"].sudo()
        model = self.env["ir.model"]._get_id("res.partner")
        existing = Activity.search([
            ("res_model_id", "=", model),
            ("res_id", "=", partner.id),
            ("summary", "=", summary),
        ], limit=1)
        if existing:
            if existing.note != problem:
                existing.note = problem
            return existing
        try:
            return partner.activity_schedule(
                "mail.mail_activity_data_todo",
                summary=summary,
                note=problem,
                user_id=user.id or self.env.uid,
            )
        except Exception:  # noqa: BLE001 - telling must not break the refusal
            _logger.exception("iPoštár: could not schedule the environment activity")
            return Activity

    def _edi_preflight_send(self):
        """edi_base asks once per send run, before it claims a message."""
        cfg = self._validate_config()
        return self._ensure_environment(cfg)

    # ------------------------------------------------------------------
    # Send
    # ------------------------------------------------------------------

    def _send_message(self, message_record):
        for msg in message_record:
            self._send_one(msg)
        return True

    def _send_one(self, msg):
        cfg = self._validate_config()
        self._ensure_environment(cfg)
        xml_content = msg._get_xml_content()
        if not xml_content:
            raise UserError(
                _("EDI message %s has no XML payload to send.", msg.display_name)
            )
        payload = xml_content.encode("utf-8") if isinstance(xml_content, str) else xml_content
        if len(payload) > MAX_DOCUMENT_BYTES:
            raise UserError(_(
                "%(name)s is %(size).1f MB; iPoštár accepts at most 5 MB per "
                "e-invoice. Attach fewer or smaller files (attachments travel "
                "inside the document, base64 encoded).",
                name=msg.display_name, size=len(payload) / 1024 / 1024,
            ))
        idempotency_key = self._idempotency_key(payload)
        replayed = False
        try:
            response = self._request(
                cfg, "POST", "/invoices", data=payload,
                content_type="application/xml", expected=(200, 201, 202),
                headers={"Idempotency-Key": idempotency_key}, raw=True,
            )
            replayed = str(
                response.headers.get("Idempotent-Replayed") or ""
            ).lower() == "true"
            try:
                data = response.json() if response.content else {}
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
        except IpostarApiError as e:
            if e.status == 409 and e.code == DUPLICATE_INVOICE_REF and e.body.get("id"):
                # iPoštár already has this invoice number (sent before, maybe
                # from an earlier XML): nothing new left. Follow the original.
                return self._adopt_duplicate(msg, e.body)
            if e.status == 409 and e.code == IDEMPOTENCY_IN_PROGRESS:
                # The first request with this key is still being processed:
                # nothing new left; ask again later.
                raise RetryableJobError(str(e)) from e
            if e.retryable:
                # Certainly not taken (no connection, 402/429/503): leaves the
                # message queued; edi_base's cron tries again.
                raise RetryableJobError(str(e)) from e
            if e.outcome_unknown:
                # Read timeout, 500/502/504: iPoštár may have stored it. Never
                # sent again by itself; the invoice stays locked.
                raise SendOutcomeUnknownError(_(
                    "Outcome unknown: %(error)s\n\nThe invoice may have reached "
                    "iPoštár. Check the iPoštár portal, or use Send: sending "
                    "the same document again within 30 days is safe, iPoštár "
                    "recognises it by its Idempotency-Key and does not deliver "
                    "it twice.",
                    error=e,
                )) from e
            # Permanent (400/401/403/422): edi_base marks the message error
            # with this text, which names the failing Schematron rules.
            raise UserError(str(e)) from e

        vals = {
            "state": "sent",
            "blocking_level": False,
            "error_message": False,
            "provider_interchange_id": str(data.get("id") or "") or False,
        }
        if isinstance(data.get("sandbox"), bool):
            vals["provider_mode"] = SANDBOX if data["sandbox"] else PRODUCTION
        warnings = data.get("warnings") or []
        if warnings:
            vals["blocking_level"] = "warning"
            vals["error_message"] = "\n".join(
                w.get("message", str(w)) if isinstance(w, dict) else str(w)
                for w in warnings
            )
        msg.write(vals)
        _logger.info(
            "iPoštár %s %s as %s (status %s, %s)",
            "replayed" if replayed else "accepted",
            msg.name, data.get("id"), data.get("status"),
            vals.get("provider_mode", msg.provider_mode),
        )
        if replayed:
            msg.message_post(body=_(
                "iPoštár already had this document (Idempotency-Key "
                "%(key)s), as %(id)s: it was not sent or billed again.",
                key=idempotency_key, id=data.get("id") or "-",
            ))
        # A status the intake already answered terminally is applied at once.
        self._apply_status(msg, data)
        return True

    @staticmethod
    def _idempotency_key(payload):
        """``Idempotency-Key`` for a document: a digest of its bytes.

        The same bytes give the same key, so a send that reached iPoštár before
        the answer was lost is replayed, not delivered twice, however often it
        is sent again. A regenerated, different XML gets a new key instead of
        409 ``IDEMPOTENCY_KEY_REUSED``; its invoice number still stops it
        (``DUPLICATE_INVOICE_REF``). 69 ASCII characters, within iPoštár's 200.
        """
        return "odoo-" + hashlib.sha256(payload).hexdigest()

    def _adopt_duplicate(self, msg, body):
        """409 ``DUPLICATE_INVOICE_REF``: iPoštár already has a document with
        this invoice number, ``body['id']``. Nothing was sent now; the message
        follows the original document's status from here on."""
        original = str(body.get("id"))
        msg.write({
            "state": "sent",
            "blocking_level": "warning",
            "error_message": _(
                "iPoštár already has invoice number %(ref)s as document "
                "%(id)s, so nothing was sent again. This message now follows "
                "that document's delivery status.",
                ref=msg.message_id or msg.name, id=original,
            ),
            "provider_interchange_id": original,
        })
        msg.message_post(body=msg.error_message)
        _logger.warning("iPoštár: %s is a duplicate of document %s", msg.name, original)
        self._apply_status(msg, body)
        return True

    # ------------------------------------------------------------------
    # Outbound delivery status (cron)
    # ------------------------------------------------------------------

    def _query_status(self, message_records=None):
        """Bring outbound messages up to date with iPoštár.

        Given messages are asked one by one (``GET /invoices/{id}``). Without
        any (the cron), the change feed ``GET /invoices?updatedSince`` is read
        instead; if iPoštár cannot serve it, every message still ``sent`` is
        asked one by one as before.
        """
        if message_records is None:
            try:
                cfg = self._validate_config()
                self._ensure_environment(cfg)
            except (UserError, IpostarEnvironmentError) as e:
                _logger.warning("iPoštár status query skipped: %s", e)
                return
            try:
                return self._sync_status_feed(cfg)
            except IpostarApiError as e:
                if e.status == 401:
                    _logger.warning("iPoštár status query refused: %s", e)
                    return
                _logger.warning(
                    "iPoštár change feed failed, asking per message: %s", e)
            message_records = self.env["edi.message"].search(
                [
                    ("provider", "=", PROVIDER),
                    ("direction", "=", "out"),
                    ("state", "=", "sent"),
                    ("provider_interchange_id", "!=", False),
                ],
                limit=500,
                order="write_date asc, id asc",
            )
        if not message_records:
            return
        try:
            cfg = self._validate_config()
            self._ensure_environment(cfg)
        except (UserError, IpostarEnvironmentError) as e:
            _logger.warning("iPoštár status query skipped: %s", e)
            return
        self._query_status_each(cfg, message_records)

    def _query_status_each(self, cfg, message_records):
        for msg in message_records:
            try:
                data = self._request(
                    cfg, "GET",
                    "/invoices/%s" % quote(str(msg.provider_interchange_id), safe=""),
                )
            except IpostarApiError as e:
                if e.status == 401:
                    _logger.warning("iPoštár status query refused: %s", e)
                    return
                _logger.info("iPoštár status query failed for %s: %s", msg.name, e)
                continue
            self._apply_status(msg, data)

    def _feed_key_digest(self, cfg):
        return hashlib.sha256(
            ("%s|%s|%s" % (cfg["environment"], cfg["base_url"], cfg["api_key"])).encode()
        ).hexdigest()[:16]

    def _feed_cursor(self, cfg):
        stored = self.env["ir.config_parameter"].sudo().get_param(PARAM_OUTBOUND_CURSOR) or ""
        digest, _sep, cursor = stored.partition("|")
        return cursor if digest == self._feed_key_digest(cfg) and cursor else ""

    def _set_feed_cursor(self, cfg, cursor):
        self.env["ir.config_parameter"].sudo().set_param(
            PARAM_OUTBOUND_CURSOR,
            "%s|%s" % (self._feed_key_digest(cfg), cursor) if cursor else False,
        )

    def _feed_start(self):
        """``updatedSince`` of the first feed read: a day before the oldest
        message still waiting for its outcome, or the look-back window."""
        oldest = self.env["edi.message"].search(
            [
                ("provider", "=", PROVIDER),
                ("direction", "=", "out"),
                ("state", "=", "sent"),
                ("provider_interchange_id", "!=", False),
            ],
            order="create_date asc", limit=1,
        )
        cfg_days = self._get_config()["lookback_days"]
        start = fields.Datetime.now() - datetime.timedelta(days=cfg_days)
        if oldest and oldest.create_date - OVERLAP < start:
            start = oldest.create_date - OVERLAP
        return start.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _sync_status_feed(self, cfg):
        """Read ``GET /invoices`` from the stored cursor and apply every
        change to the message that sent the document. Returns the number of
        messages updated. Raises :class:`IpostarApiError` on the first page
        only; a later page failing keeps the cursor of the last page read."""
        Message = self.env["edi.message"]
        cursor = self._feed_cursor(cfg)
        updated = 0
        for page in range(STATUS_FEED_MAX_PAGES):
            params = {"limit": STATUS_FEED_LIMIT}
            if cursor:
                params["cursor"] = cursor
            else:
                params["updatedSince"] = self._feed_start()
            try:
                listing = self._request(cfg, "GET", "/invoices", params=params)
            except IpostarApiError:
                if page == 0:
                    raise
                break
            items = self._inbox_items(listing) if isinstance(listing, (dict, list)) else []
            by_id = {}
            for item in items:
                doc_id = str(item.get("id") or "") if isinstance(item, dict) else ""
                if doc_id:
                    by_id[doc_id] = item  # the same document may repeat: last wins
            if by_id:
                messages = Message.search([
                    ("provider", "=", PROVIDER),
                    ("direction", "=", "out"),
                    ("state", "in", ("sent", "done")),
                    ("provider_interchange_id", "in", list(by_id)),
                ])
                for msg in messages:
                    if self._apply_feed_item(cfg, msg, by_id[msg.provider_interchange_id]):
                        updated += 1
            next_cursor = listing.get("nextCursor") if isinstance(listing, dict) else None
            if next_cursor:
                cursor = next_cursor
                self._set_feed_cursor(cfg, cursor)
            if not (isinstance(listing, dict) and listing.get("hasMore") and next_cursor):
                break
        _logger.info("iPoštár change feed: %s messages updated", updated)
        return updated

    def _apply_feed_item(self, cfg, msg, item):
        """One feed row. A failure or rejection whose row lacks ``error`` /
        ``mls_reason`` (the documentation does not promise them in the
        listing; live rows carry them) is read in full first."""
        status = str(item.get("status") or "").strip().upper()
        mls = str(item.get("mls_status") or "").strip().upper()
        before = (msg.state, msg.error_message)
        if status in STATUS_ERROR or mls == "REJECTED":
            if msg.state == "error":
                return False
            reason = item.get("error") if status in STATUS_ERROR else item.get("mls_reason")
            if not reason:
                try:
                    item = self._request(
                        cfg, "GET",
                        "/invoices/%s" % quote(str(msg.provider_interchange_id), safe=""),
                    )
                except IpostarApiError as e:
                    _logger.info("iPoštár status query failed for %s: %s", msg.name, e)
        elif msg.state == "done":
            return False  # nothing a done message has to learn
        self._apply_status(msg, item)
        return (msg.state, msg.error_message) != before

    def _apply_status(self, msg, data):
        status = str(data.get("status") or "").strip().upper()
        # Live API: ``mls_status`` (ACCEPTED / REJECTED / AB in sandbox).
        mls = str(data.get("mls_status") or data.get("mls") or "").strip().upper()
        if mls == "REJECTED":
            msg.write({
                "state": "error",
                "blocking_level": "error",
                "delivery_refused": True,
                "error_message": _(
                    "Rejected by the receiver (MLS): %s",
                    data.get("mls_reason") or "-",
                ),
            })
        elif status in STATUS_ERROR:
            msg.write({
                "state": "error",
                "blocking_level": "error",
                "delivery_refused": True,
                "error_message": _(
                    "iPoštár status %(status)s: %(error)s",
                    status=status,
                    error=data.get("error") or "-",
                ),
            })
        elif status in STATUS_DONE:
            msg.write({"state": "done"})
        # QUEUED / SENDING / anything unknown → stays 'sent'.

    # ------------------------------------------------------------------
    # Inbound
    # ------------------------------------------------------------------

    @staticmethod
    def _inbox_items(listing):
        if isinstance(listing, list):
            return listing
        for key in ("items", "documents", "data", "inbox", "results"):
            if isinstance(listing.get(key), list):
                return listing[key]
        return []

    def _inbound_since(self, cfg):
        """First day to list: the last successful poll minus the overlap, or
        the look-back window on the very first poll."""
        last = self.env["ir.config_parameter"].sudo().get_param(PARAM_LAST_SUCCESS)
        if last:
            try:
                return (fields.Datetime.to_datetime(last) - OVERLAP).date()
            except ValueError:
                _logger.warning("iPoštár: ignoring unreadable %s=%r",
                                PARAM_LAST_SUCCESS, last)
        return fields.Date.context_today(self) - datetime.timedelta(
            days=cfg["lookback_days"])

    def _list_inbox(self, cfg, since, until=None):
        """Every inbox row from ``since`` (until ``until``, open if None).

        Returns ``(items, complete)``. A full page is split in two halves —
        ``[since, mid)`` and ``[mid, until)`` — until each part fits. Whether
        the API's ``to`` is inclusive does not matter: at worst the middle day
        is listed twice, and rows are de-duplicated by id. A single day that
        still comes back full cannot be split any further: ``complete`` is
        False and the poll will not count as successful.
        """
        # includePending: with approval of received invoices switched on in
        # the iPoštár zone, a document waiting for approval is left out of the
        # listing otherwise (seen live 2026-12-03) and would never reach Odoo.
        params = {
            "from": since.isoformat(),
            "limit": DEFAULT_INBOX_LIMIT,
            "includePending": "true",
        }
        if until:
            params["to"] = until.isoformat()
        items = self._inbox_items(self._request(cfg, "GET", "/inbox", params=params))
        if len(items) < DEFAULT_INBOX_LIMIT:
            return items, True
        end = until or (fields.Date.context_today(self) + datetime.timedelta(days=1))
        days = (end - since).days
        if days <= 1:
            _logger.error(
                "iPoštár inbox: %s documents on %s fill a whole page; some may "
                "not be listed", len(items), since,
            )
            return items, False
        mid = since + datetime.timedelta(days=days // 2)
        first, first_ok = self._list_inbox(cfg, since, mid)
        second, second_ok = self._list_inbox(cfg, mid, until)
        return first + second, first_ok and second_ok

    def _set_inbound_result(self, text):
        _logger.info("iPoštár inbox: %s", text)
        self.env["ir.config_parameter"].sudo().set_param(
            PARAM_LAST_RESULT,
            "%s UTC – %s" % (fields.Datetime.to_string(fields.Datetime.now()), text),
        )

    def _poll_inbound(self):
        # Filled in for edi.message._poll_provider, which moves the
        # last-success mark only once the returned documents are stored.
        state = self.env.context.get("ipostar_poll_state")
        if state is None:
            state = {}
        try:
            cfg = self._validate_config()
        except UserError as e:
            _logger.error("iPoštár inbound poll skipped, not configured: %s", e)
            self._set_inbound_result(_("not polled: %s", e))
            return {"messages": [], "has_more": False}
        try:
            self._ensure_environment(cfg)
        except IpostarEnvironmentError as e:
            _logger.error("iPoštár inbound poll skipped: %s", e)
            self._set_inbound_result(_("not polled: %s", e))
            return {"messages": [], "has_more": False}

        started = fields.Datetime.now()
        since = self._inbound_since(cfg)
        try:
            items, complete = self._list_inbox(cfg, since)
        except IpostarApiError as e:
            _logger.error("iPoštár inbox listing failed: %s", e)
            self._set_inbound_result(_("listing failed, will retry: %s", e))
            return {"messages": [], "has_more": False}

        unique = {}
        for item in items:
            doc_id = str(item.get("id") or "")
            if doc_id and doc_id not in unique:
                unique[doc_id] = item
        known = set(
            self.env["edi.message"].search([
                ("provider", "=", PROVIDER),
                ("direction", "=", "in"),
                ("provider_interchange_id", "in", list(unique)),
            ]).mapped("provider_interchange_id")
        )
        new_ids = [doc_id for doc_id in unique if doc_id not in known]
        truncated = len(new_ids) > MAX_FETCH_PER_RUN
        failed = 0
        messages = []
        for doc_id in new_ids[:MAX_FETCH_PER_RUN]:
            item = unique[doc_id]
            try:
                response = self._request(
                    cfg, "GET", "/inbox/%s/xml" % quote(doc_id, safe=""),
                    raw=True,
                )
            except IpostarApiError as e:
                # Not stored → listed again next poll; the mark stays put.
                _logger.error("iPoštár: could not fetch inbox %s: %s", doc_id, e)
                failed += 1
                continue
            if not response.content:
                failed += 1
                continue
            try:
                xml_content = response.content.decode("utf-8")
            except UnicodeDecodeError:
                # One unreadable document must not stop the others.
                _logger.error("iPoštár: inbox %s is not UTF-8", doc_id)
                failed += 1
                continue
            messages.append({
                "name": "ipostar_%s.xml" % doc_id,
                "xml_content": xml_content,
                "raw_id": doc_id,
                "external_id": (
                    item.get("invoice_ref") or item.get("invoiceRef") or doc_id
                ),
            })

        state.update({
            "started": started,
            "since": since,
            "listed": len(unique),
            "new": len(messages),
            "raw_ids": [m["raw_id"] for m in messages],
            # Only a poll that saw and fetched everything may move the mark.
            "complete": complete and not truncated and not failed,
            "failed": failed,
            "truncated": truncated,
        })
        _logger.info(
            "iPoštár inbox: %s listed since %s, %s new, %s failed%s%s",
            len(unique), since, len(messages), failed,
            "" if complete else ", listing incomplete",
            ", more to fetch" if truncated else "",
        )
        return {"messages": messages, "has_more": truncated}

    def _finish_inbound_poll(self, state):
        """After edi_base stored the documents: move the last-success mark if
        this poll saw everything and every new document is now in Odoo."""
        if not state.get("started"):
            return  # not configured or listing failed: already reported
        stored = set(
            self.env["edi.message"].search([
                ("provider", "=", PROVIDER),
                ("direction", "=", "in"),
                ("provider_interchange_id", "in", state["raw_ids"]),
            ]).mapped("provider_interchange_id")
        )
        missing = len(set(state["raw_ids"]) - stored)
        summary = _(
            "listed %(listed)s since %(since)s, %(new)s new",
            listed=state["listed"], since=state["since"], new=state["new"],
        )
        if state["complete"] and not missing:
            self.env["ir.config_parameter"].sudo().set_param(
                PARAM_LAST_SUCCESS, fields.Datetime.to_string(state["started"]))
            self._set_inbound_result(_("OK, %s", summary))
            return
        reasons = []
        if state["failed"] or missing:
            reasons.append(_("%s could not be downloaded or stored",
                             state["failed"] + missing))
        if state["truncated"]:
            reasons.append(_("more documents to download, continuing"))
        elif not state["complete"] and not (state["failed"] or missing):
            reasons.append(_("a single day has more documents than one page"))
        self._set_inbound_result(_(
            "INCOMPLETE, %(summary)s; %(reasons)s. The last successful poll "
            "is kept, so the same period is read again.",
            summary=summary, reasons="; ".join(reasons),
        ))

    def _pdf_preview_mode(self):
        mode = self.env["ir.config_parameter"].sudo().get_param(
            "ipostar.inbound.pdf_preview"
        )
        return mode if mode in PDF_PREVIEW_MODES else PDF_PREVIEW_MISSING

    def _fetch_inbox_pdf(self, doc_id):
        """``GET /inbox/{id}/pdf``: iPoštár's own readable preview of a
        received document (not the PDF embedded in the UBL). Best effort:
        returns the PDF bytes, or ``None`` when it cannot be had."""
        try:
            cfg = self._validate_config()
            self._ensure_environment(cfg)
            response = self._request(
                cfg, "GET", "/inbox/%s/pdf" % quote(str(doc_id), safe=""),
                raw=True,
            )
        except (UserError, IpostarApiError, IpostarEnvironmentError) as e:
            _logger.warning("iPoštár: no PDF preview for inbox %s: %s", doc_id, e)
            return None
        content = response.content or b""
        if not content.startswith(b"%PDF-"):
            _logger.warning(
                "iPoštár: inbox %s preview is not a PDF (%s bytes)", doc_id, len(content)
            )
            return None
        return content

    def _acknowledge_inbound(self, raw_id):
        # iPoštár has no acknowledge endpoint; dedup is by provider_interchange_id.
        return True
