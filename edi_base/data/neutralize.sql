-- edi_base on a neutralized database: the send cron is off, and nothing that
-- was about to leave production leaves from the copy. Outbound messages that
-- were ready, queued or being sent go back to draft; sending one again is a
-- deliberate act.

UPDATE ir_cron
   SET active = false
 WHERE id IN (
       SELECT res_id
         FROM ir_model_data
        WHERE model = 'ir.cron'
          AND module = 'edi_base'
          AND name = 'cron_edi_send_queued'
);

UPDATE edi_message
   SET state = 'draft',
       send_started_at = NULL
 WHERE direction = 'out'
   AND state IN ('ready', 'queued', 'sending');
