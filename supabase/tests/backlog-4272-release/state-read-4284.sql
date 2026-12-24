-- state-read-4284.sql  (BACKLOG-4272 release list, entries 077 and 084; read-only)
-- The state read before and after migrations 20261217100000 and 20261217110000: one SELECT, one row, column state_read
-- (jsonb). Reports values; pins nothing. The operator compares them with the expected values of the sitting.
-- The pin on the mcp_call_log tool CHECK is the 20261217100000 migration's own pre-check, which compares
-- pg_get_constraintdef with its literal and refuses with nothing changed. This read reports the same text and its md5.
-- Reports the session, the ledger, the 13 function names of the two migrations, the three replaced function bodies,
-- the tool CHECK, the approval-page version, connections by version and status, live pending approval requests,
-- call-log rows naming a template tool, the public function count, idle-in-transaction sessions and waiting locks.
-- Writes nothing.
SELECT jsonb_build_object(
  'session', jsonb_build_object(
    'session_user', session_user::text, 'current_user', current_user::text,
    'read_only', pg_catalog.current_setting('transaction_read_only'),
    'now', pg_catalog.now()),
  'ledger', jsonb_build_object(
    'rows', (SELECT count(*) FROM supabase_migrations.schema_migrations m),
    'max', (SELECT max(m.version) FROM supabase_migrations.schema_migrations m),
    'from_20261210100000', (SELECT jsonb_agg(jsonb_build_array(m.version, m.name) ORDER BY m.version)
                              FROM supabase_migrations.schema_migrations m WHERE m.version >= '20261210100000')),
  'names_4284', (SELECT jsonb_object_agg(x.sig, pg_catalog.to_regprocedure(x.sig) IS NOT NULL)
                   FROM (VALUES ('public._mcp_pick_org_from(jsonb)'), ('public._mcp_pick_org(uuid)'),
                                ('public._mcp_templates_min_notice()'), ('public._mcp_conn_templates(uuid)'),
                                ('public._mcp_templates_org(uuid)'), ('public._mcp_templates_visible(uuid)'),
                                ('public._mcp_r_list_templates(boolean,integer,uuid)'),
                                ('public.mcp_template_access(text,bytea,text)'),
                                ('public.mcp_list_checklist_templates(text,bytea,text,boolean,text)'),
                                ('public._cloud_attach_max_items()'), ('public._mcp_checklist_out(uuid,uuid)'),
                                ('public._mcp_attach_frame(text,uuid,uuid)'),
                                ('public.mcp_attach_template(text,bytea,text,text,text,text)')) x(sig)),
  'bodies', (SELECT jsonb_object_agg(x.sig, (SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p
                                               WHERE p.oid = pg_catalog.to_regprocedure(x.sig)))
               FROM (VALUES ('public._cloud_todo_apply(uuid,jsonb,jsonb)'),
                            ('public._cloud_todo_apply_op(uuid,jsonb,text,uuid,jsonb,timestamp with time zone)'),
                            ('public._mcp_todo_call(text,bytea,text,text,jsonb)')) x(sig)),
  'tool_check', (SELECT jsonb_build_object(
                   'count', count(*),
                   'md5', pg_catalog.md5(min(pg_catalog.pg_get_constraintdef(c.oid))),
                   'text', min(pg_catalog.pg_get_constraintdef(c.oid)))
                   FROM pg_catalog.pg_constraint c
                  WHERE c.conrelid = pg_catalog.to_regclass('public.mcp_call_log') AND c.conname = 'mcp_call_log_tool_check'),
  'notice_version', (SELECT s.notice_version FROM public.mcp_settings s),
  'connections', (SELECT coalesce(jsonb_object_agg(k.v || '/' || k.status, k.n), '{}'::jsonb)
                    FROM (SELECT c.notice_version::text AS v, c.status, count(*) AS n
                            FROM public.mcp_connections c GROUP BY c.notice_version, c.status) k),
  'connections_version_3_or_later', (SELECT count(*) FROM public.mcp_connections c WHERE c.notice_version >= 3),
  'pending_live', (SELECT count(*) FROM public.mcp_authorization_requests q
                    WHERE q.status = 'pending' AND q.expires_at > '-infinity'),
  'template_tool_rows', (SELECT count(*) FROM public.mcp_call_log l
                          WHERE l.tool IN ('list_checklist_templates', 'attach_template')),
  'public_functions', (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace),
  'idle_in_transaction', (SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.state LIKE 'idle in transaction%'),
  'waiting_locks', (SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted)
) AS state_read;
