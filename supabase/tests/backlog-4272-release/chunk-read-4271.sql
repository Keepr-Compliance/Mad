-- chunk-read-4271.sql  (BACKLOG-4272 release list, sitting B; NOT a list entry; read-only)
-- Sent outside the sender, as a read-only query, each time fresh: before the arm of sitting B (it holds the quiet
-- columns of quiet-read-4271.sql too), after any stop during the chunk requests, and before resolving a chunk entry.
-- Arm only if: quiet (links_last and msgs_last more than 10 minutes before now; api_active, idle_tx, waiting all 0);
-- null_without_message = 0; null_message_key = 0; chunks_needed_2500 <= 70 (72 chunk entries less 2) for the list of
-- 2,500-link requests, chunks_needed_1250 <= 142 (144 less 2) for the fallback list of 1,250-link requests.
-- chunk_running / final_running: backends other than this one, not idle, whose query text holds a chunk or final marker
-- (the markers are on line 1 of those files). Resolve or re-send only while both are 0.
-- One SELECT, one row. Writes nothing.
SELECT now() AS now,
       (SELECT count(*) FROM public.cloud_message_links) AS links,
       (SELECT count(*) FROM public.cloud_message_links l WHERE l.sort_at IS NULL) AS sort_key_null,
       (SELECT count(*) FROM public.cloud_message_links l
         WHERE l.sort_at IS NULL AND NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = l.cloud_message_id)) AS null_without_message,
       (SELECT count(*) FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
         WHERE l.sort_at IS NULL AND coalesce(m.sent_at, m.received_at, m.created_at) IS NULL) AS null_message_key,
       (SELECT ceil(count(*) / 2500.0)::int FROM public.cloud_message_links l WHERE l.sort_at IS NULL) AS chunks_needed_2500,
       (SELECT ceil(count(*) / 1250.0)::int FROM public.cloud_message_links l WHERE l.sort_at IS NULL) AS chunks_needed_1250,
       (SELECT count(*) FROM pg_stat_activity a
         WHERE a.pid <> pg_backend_pid() AND a.state <> 'idle' AND a.query LIKE '%' || 'chunk' || '4271b' || '%') AS chunk_running,
       (SELECT count(*) FROM pg_stat_activity a
         WHERE a.pid <> pg_backend_pid() AND a.state <> 'idle' AND a.query LIKE '%' || 'final' || '4271sk' || '%') AS final_running,
       (SELECT max(l.updated_at) FROM public.cloud_message_links l) AS links_last,
       (SELECT max(m.updated_at) FROM public.cloud_messages m) AS msgs_last,
       (SELECT count(*) FROM pg_stat_activity a WHERE a.usename = 'authenticator' AND a.state = 'active') AS api_active,
       (SELECT count(*) FROM pg_stat_activity a WHERE a.state LIKE 'idle in transaction%') AS idle_tx,
       (SELECT count(*) FROM pg_locks k WHERE NOT k.granted) AS waiting;
