-- iPoštár on a neutralized database (odoo-bin neutralize, a copy of
-- production for testing): no key, no binding, sandbox, nothing scheduled,
-- nothing sent automatically. edi_base's neutralize.sql empties the queue.

DELETE FROM ir_config_parameter
 WHERE key LIKE 'ipostar.%api_key%'
    OR key LIKE 'ipostar.production.%';

INSERT INTO ir_config_parameter (key, value)
VALUES ('ipostar.environment', 'sandbox')
    ON CONFLICT (key) DO
       UPDATE SET value = 'sandbox';

UPDATE ir_cron
   SET active = false
 WHERE id IN (
       SELECT res_id
         FROM ir_model_data
        WHERE model = 'ir.cron'
          AND module = 'edi_ipostar_peppol'
);

UPDATE res_company
   SET peppol_auto_send = false;
