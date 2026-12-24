-- quiet-read-4271.sql  (BACKLOG-4272 release list, sitting B; NOT a list entry; read-only)
-- The quiet check taken immediately before `next` sends entry 097 (20261220120000) and again immediately before entry
-- 101 (20261220130000). It is sent outside the sender, as a read-only query, each time, fresh: the answer of list entry
-- 096 is a record of the sitting's start, not the gate.
-- Quiet means all of: links_last and msgs_last more than 10 minutes before now; api_active = 0; idle_tx = 0;
-- waiting = 0. Not quiet: do not send; delete the arm or wait and read again.
-- One SELECT, one row. Writes nothing.
SELECT now() AS now,
       (SELECT max(l.updated_at) FROM public.cloud_message_links l) AS links_last,
       (SELECT max(m.updated_at) FROM public.cloud_messages m) AS msgs_last,
       (SELECT count(*) FROM pg_stat_activity a WHERE a.usename = 'authenticator' AND a.state = 'active') AS api_active,
       (SELECT count(*) FROM pg_stat_activity a WHERE a.state LIKE 'idle in transaction%') AS idle_tx,
       (SELECT count(*) FROM pg_locks k WHERE NOT k.granted) AS waiting;
