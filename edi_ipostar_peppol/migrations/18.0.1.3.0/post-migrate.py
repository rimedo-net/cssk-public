"""One key per environment; the old single key becomes the sandbox key.

18.0.1.2.0 and earlier had one ``ipostar.api_key`` and no environment: the
account behind the key decided. That key is moved to the sandbox slot and the
environment is set to sandbox. If the key in fact belongs to a production
account, the environment check (``GET /account`` says ``sandbox: false``)
refuses to use it and nothing is sent or received, until an administrator
enters it as the production key and switches the environment deliberately.
Fail safe: the upgrade alone never makes anything go to production.

Only the exact key is touched; a key parked under another name stays put.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        """
        INSERT INTO ir_config_parameter (key, value)
        VALUES ('ipostar.environment', 'sandbox')
        ON CONFLICT (key) DO NOTHING
        """
    )
    cr.execute(
        """
        SELECT 1 FROM ir_config_parameter
         WHERE key = 'ipostar.api_key' AND COALESCE(value, '') != ''
        """
    )
    if not cr.fetchone():
        cr.execute("DELETE FROM ir_config_parameter WHERE key = 'ipostar.api_key'")
        return
    cr.execute(
        """
        SELECT 1 FROM ir_config_parameter
         WHERE key = 'ipostar.sandbox.api_key' AND COALESCE(value, '') != ''
        """
    )
    if cr.fetchone():
        _logger.warning(
            "iPoštár: both ipostar.api_key and ipostar.sandbox.api_key are set; "
            "the old ipostar.api_key is left in place, unused. Remove it once "
            "the keys in Settings → EDI → iPoštár are right."
        )
        return
    cr.execute("DELETE FROM ir_config_parameter WHERE key = 'ipostar.sandbox.api_key'")
    cr.execute(
        """
        UPDATE ir_config_parameter
           SET key = 'ipostar.sandbox.api_key'
         WHERE key = 'ipostar.api_key'
        """
    )
    _logger.info(
        "iPoštár: the API key moved to the sandbox slot; the environment is "
        "sandbox. A production key must be entered and the environment "
        "switched in Settings → EDI → iPoštár."
    )
