-- state-read-4271.sql  (BACKLOG-4272 release list, the state reads of sitting A and sitting B; read-only)
-- The state read around migrations 20261217120000 (BACKLOG-4284) and 20261220100000..20261220130000 (BACKLOG-4271):
-- one SELECT, one row, column state_read (jsonb). Reports values; pins nothing. The operator compares them with the
-- expected values of the sitting. The same file runs before, between and after the applies, so no reference may raise
-- where an object does not exist yet: functions through to_regprocedure, relations through to_regclass, the new columns
-- through pg_attribute, and the link sort key through to_jsonb(row) only when pg_attribute shows the column.
-- Reports the session and its timeouts, the ledger, the approval-page version and settings row time, connections by
-- version and status, live pending approval requests, the 4271 functions, columns, triggers and index, the bodies of
-- the 7 functions the 4271 migrations replace and of the notice-change trigger function, message-link counts (rows
-- without a sort key; rows WITH a sort key that differs from the message's key, so a missing key is counted only once,
-- in the first), the last writes to both message tables, analyze
-- times of cloud_message_links, client sessions by user and state, idle-in-transaction sessions, waiting locks, the
-- database size and the WAL position. Writes nothing.
SELECT jsonb_build_object(
  'session', jsonb_build_object(
    'session_user', session_user::text, 'current_user', current_user::text,
    'read_only', pg_catalog.current_setting('transaction_read_only'),
    'statement_timeout', pg_catalog.current_setting('statement_timeout'),
    'lock_timeout', pg_catalog.current_setting('lock_timeout'),
    'now', pg_catalog.now()),
  'ledger', jsonb_build_object(
    'rows', (SELECT count(*) FROM supabase_migrations.schema_migrations m),
    'max', (SELECT max(m.version) FROM supabase_migrations.schema_migrations m),
    'from_20261217100000', (SELECT jsonb_agg(jsonb_build_array(m.version, m.name) ORDER BY m.version)
                              FROM supabase_migrations.schema_migrations m WHERE m.version >= '20261217100000')),
  'settings', (SELECT jsonb_build_object('notice_version', s.notice_version, 'enabled', s.enabled, 'updated_at', s.updated_at)
                 FROM public.mcp_settings s),
  'connections', (SELECT coalesce(jsonb_object_agg(k.v || '/' || k.status, k.n), '{}'::jsonb)
                    FROM (SELECT c.notice_version::text AS v, c.status, count(*) AS n
                            FROM public.mcp_connections c GROUP BY c.notice_version, c.status) k),
  'connections_version_3_or_later', (SELECT count(*) FROM public.mcp_connections c WHERE c.notice_version >= 3),
  'pending_live', (SELECT count(*) FROM public.mcp_authorization_requests q
                    WHERE q.status = 'pending' AND q.expires_at > '-infinity'),
  'names_4271', (SELECT jsonb_object_agg(x.sig, pg_catalog.to_regprocedure(x.sig) IS NOT NULL)
                   FROM (VALUES ('public._mcp_connection_days_fixed()'), ('public._mcp_scope_rank(text)'),
                                ('public._mcp_scope_account_of(uuid)'), ('public._mcp_scope_account()'),
                                ('public._mcp_conn_message_scope(uuid)'), ('public._mcp_conn_message_days(uuid)'),
                                ('public._cloud_message_sort_at_upd()')) x(sig)),
  'bodies', (SELECT jsonb_object_agg(x.sig, (SELECT jsonb_build_array(pg_catalog.md5(p.prosrc), p.proowner::regrole::text)
                                               FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.sig)))
               FROM (VALUES ('public.mcp_authorize_view(text,bytea)'),
                            ('public.mcp_authorize_approve(text,bytea,text,bytea)'),
                            ('public.mcp_exchange_code(text,bytea,text,text,text,text,bytea,bytea)'),
                            ('public.ai_app_notice_claim(integer)'),
                            ('public.mcp_list_my_connection_access()'),
                            ('public.cloud_upsert_messages(uuid,uuid,uuid,jsonb)'),
                            ('public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)'),
                            ('public._mcp_notice_change_expires_requests()')) x(sig)),
  'columns', (SELECT jsonb_object_agg(x.t || '.' || x.c,
                       (SELECT CASE WHEN a.attnotnull THEN 'not null' ELSE 'null' END FROM pg_catalog.pg_attribute a
                         WHERE a.attrelid = pg_catalog.to_regclass(x.t) AND a.attname = x.c AND a.attnum > 0 AND NOT a.attisdropped))
                FROM (VALUES ('public.mcp_authorization_requests', 'message_scope_shown'),
                             ('public.mcp_authorization_requests', 'message_text_days_shown'),
                             ('public.mcp_authorization_requests', 'message_email_days_shown'),
                             ('public.mcp_authorization_requests', 'message_scope_generation_shown'),
                             ('public.mcp_connections', 'message_text_days_max'),
                             ('public.mcp_connections', 'message_email_days_max'),
                             ('public.ai_app_connect_notices', 'message_scope_max'),
                             ('public.ai_app_connect_notices', 'message_text_days'),
                             ('public.ai_app_connect_notices', 'message_email_days'),
                             ('public.cloud_message_links', 'sort_at')) x(t, c)),
  'triggers', (SELECT jsonb_object_agg(x.t || '.' || x.n,
                        (SELECT g.tgenabled::text FROM pg_catalog.pg_trigger g
                          WHERE g.tgrelid = pg_catalog.to_regclass(x.t) AND g.tgname = x.n))
                 FROM (VALUES ('public.mcp_connections', 'mcp_connections_message_days_fixed'),
                              ('public.cloud_messages', 'cloud_messages_sort_at_upd'),
                              ('public.mcp_settings', 'mcp_settings_notice_change_expires_requests')) x(t, n)),
  'index_deal_sort', (SELECT pg_catalog.pg_get_indexdef(i.indexrelid) || CASE WHEN i.indisvalid AND i.indisready THEN '' ELSE ' (NOT VALID OR NOT READY)' END
                        FROM pg_catalog.pg_index i
                       WHERE i.indexrelid = pg_catalog.to_regclass('public.cloud_message_links_deal_sort_idx')),
  'links', (SELECT jsonb_build_object(
              'rows', count(*),
              'live', count(*) FILTER (WHERE l.removed_at IS NULL),
              'last_write', max(l.updated_at),
              'message_key_null', count(*) FILTER (WHERE coalesce(m.sent_at, m.received_at, m.created_at) IS NULL),
              'without_message', count(*) FILTER (WHERE m.id IS NULL),
              'sort_key_null', CASE WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                                                  WHERE a.attrelid = 'public.cloud_message_links'::regclass AND a.attname = 'sort_at'
                                                    AND a.attnum > 0 AND NOT a.attisdropped)
                                    THEN count(*) FILTER (WHERE (pg_catalog.to_jsonb(l) ->> 'sort_at') IS NULL) END,
              'sort_key_off_message_key', CASE WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                                                  WHERE a.attrelid = 'public.cloud_message_links'::regclass AND a.attname = 'sort_at'
                                                    AND a.attnum > 0 AND NOT a.attisdropped)
                                    THEN count(*) FILTER (WHERE (pg_catalog.to_jsonb(l) ->> 'sort_at') IS NOT NULL
                                                            AND (pg_catalog.to_jsonb(l) ->> 'sort_at')::timestamptz
                                                                IS DISTINCT FROM coalesce(m.sent_at, m.received_at, m.created_at)) END)
              FROM public.cloud_message_links l LEFT JOIN public.cloud_messages m ON m.id = l.cloud_message_id),
  'messages', (SELECT jsonb_build_object('rows', count(*), 'last_write', max(m.updated_at)) FROM public.cloud_messages m),
  'links_stats', (SELECT jsonb_build_object('n_live_tup', t.n_live_tup, 'n_dead_tup', t.n_dead_tup,
                                            'last_analyze', t.last_analyze, 'last_autoanalyze', t.last_autoanalyze,
                                            'last_autovacuum', t.last_autovacuum, 'analyze_count', t.analyze_count)
                    FROM pg_catalog.pg_stat_user_tables t WHERE t.relid = 'public.cloud_message_links'::regclass),
  'client_sessions', (SELECT coalesce(jsonb_object_agg(k.u || '/' || k.st, k.n), '{}'::jsonb)
                        FROM (SELECT coalesce(a.usename::text, '-') AS u, coalesce(a.state, '-') AS st, count(*) AS n
                                FROM pg_catalog.pg_stat_activity a
                               WHERE a.backend_type = 'client backend' AND a.pid <> pg_catalog.pg_backend_pid()
                               GROUP BY 1, 2) k),
  'public_functions', (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace),
  'idle_in_transaction', (SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.state LIKE 'idle in transaction%'),
  'waiting_locks', (SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted),
  'database_bytes', pg_catalog.pg_database_size(pg_catalog.current_database()),
  'wal_lsn', pg_catalog.pg_current_wal_lsn()::text
) AS state_read;
