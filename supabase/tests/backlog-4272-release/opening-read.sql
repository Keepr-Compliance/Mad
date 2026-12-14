-- opening-read.sql  (BACKLOG-4272 release list, entry 2; read-only)
-- The opening read of production before the first write: one SELECT, one row, column opening_read (jsonb).
-- Reports the session, the ledger rows from 20261112170000 on, the function-body fingerprints, the policies,
-- the release relations and function names, the feature keys, the cron jobs, the vault counts and the extensions.
-- Writes nothing.
SELECT jsonb_build_object(
  'session', jsonb_build_object(
    'session_user', session_user::text, 'current_user', current_user::text,
    'schemas', to_jsonb(pg_catalog.current_schemas(false)),
    'lock_timeout', pg_catalog.current_setting('lock_timeout'),
    'server_version_num', pg_catalog.current_setting('server_version_num')::int,
    'createrole_self_grant', pg_catalog.current_setting('createrole_self_grant', true),
    'can_create_roles', (SELECT r.rolcreaterole OR r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = current_user)),
  'ledger', (SELECT jsonb_agg(jsonb_build_array(m.version, m.name) ORDER BY m.version)
               FROM supabase_migrations.schema_migrations m WHERE m.version >= '20261112170000'),
  'pending_names_in_ledger', (SELECT count(*) FROM supabase_migrations.schema_migrations m WHERE m.name = ANY (ARRAY[
    'backlog_4238_mcp_oauth_server', 'backlog_4236_cloud_autosave_feature_keys', 'backlog_4236_cloud_autosave_schema', 'backlog_4244_mcp_data_tools', 'backlog_4243_cloud_list_install_rows', 'backlog_4245_beta_updates_feature', 'backlog_4212_user_suppress_threshold', 'backlog_3986_scim_policies_admin', 'backlog_4257_learn_pilot_signals', 'backlog_4263_mcp_list_all_deals', 'backlog_4263_todo_server_core', 'backlog_4263_todo_old_item_path_removed', 'backlog_4263_mcp_todo_write_tools', 'backlog_4263_mcp_connection_scope', 'backlog_4263_mcp_read_tools', 'backlog_4263_mcp_list_deals_match', 'backlog_4263_mcp_authorize_view_age', 'backlog_4263_ai_app_connect_notice', 'backlog_4263_mcp_register_refresh_bounds', 'backlog_4263_todo_part_app', 'backlog_4263_one_computer', 'backlog_4263_cloud_blob_erase', 'backlog_4263_cloud_blob_erase_schedule', 'backlog_4263_messages_up_server', 'backlog_4263_mcp_message_tools', 'backlog_4263_ai_approval_notice_2', 'backlog_4265_api_role_table_privileges', 'backlog_4266_connect_notice_with_exchange', 'backlog_4263_mcp_message_whitespace', 'backlog_4271_message_layout', 'backlog_4271_message_readers', 'backlog_4273_ai_todo_required', 'backlog_4271_message_scope_setting', 'backlog_4271_message_scope_storage', 'backlog_4268_notice_retry'])),
  'bodies', (SELECT jsonb_object_agg(x.sig, (SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p
                                               WHERE p.oid = pg_catalog.to_regprocedure(x.sig)))
               FROM (VALUES ('public._learn_pilot_report_invalid(jsonb)'), ('public.get_org_features(uuid)'),
                            ('public._sender_rule_set_invalid(jsonb)'), ('public.snapshot_submission_checklists(uuid,jsonb)'),
                            ('public._org_feature_allowed(uuid,text)'), ('public.member_status_grants_access(text)'),
                            ('public.org_billing_service_off(uuid)')) x(sig)),
  'definitions', (SELECT jsonb_object_agg(n, (SELECT count(*) FROM pg_catalog.pg_proc p
                                                WHERE p.pronamespace = 'public'::regnamespace AND p.proname = n))
                    FROM unnest(ARRAY['_learn_pilot_report_invalid', 'get_org_features', '_sender_rule_set_invalid',
                                      'snapshot_submission_checklists', '_org_feature_allowed',
                                      'member_status_grants_access', 'org_billing_service_off']) n),
  'policies', (SELECT jsonb_agg(jsonb_build_object('table', (SELECT n.nspname || '.' || c.relname FROM pg_catalog.pg_class c
                   JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE c.oid = y.polrelid), 'name', y.polname,
                 'cmd', y.polcmd::text,
                 'roles', (SELECT jsonb_agg(r.rolname ORDER BY r.rolname) FROM pg_catalog.pg_roles r WHERE r.oid = ANY (y.polroles)),
                 'using_md5', pg_catalog.md5(pg_catalog.pg_get_expr(y.polqual, y.polrelid)),
                 'with_check', y.polwithcheck IS NOT NULL) ORDER BY y.polrelid, y.polname)
                 FROM pg_catalog.pg_policy y
                WHERE y.polrelid IN (pg_catalog.to_regclass('public.scim_tokens'), pg_catalog.to_regclass('public.scim_sync_log'))),
  'release_relations', (SELECT count(*) FROM pg_catalog.pg_class c WHERE c.relnamespace = 'public'::regnamespace
                          AND (c.relname LIKE 'cloud\_%' OR c.relname LIKE 'mcp\_%' OR c.relname LIKE 'ai\_app\_%'
                               OR c.relname = 'member_addons')),
  'release_function_names', (SELECT coalesce(jsonb_agg(DISTINCT p.proname), '[]'::jsonb) FROM pg_catalog.pg_proc p
                               WHERE p.pronamespace = 'public'::regnamespace
                                 AND (p.proname LIKE 'mcp\_%' OR p.proname LIKE '\_mcp\_%' OR p.proname LIKE 'cloud\_%'
                                      OR p.proname LIKE '\_cloud\_%' OR p.proname LIKE 'ai\_app\_%'
                                      OR p.proname = '_learn_pilot_signals_invalid')),
  'needed_present', jsonb_build_object(
    'impersonation_sessions', pg_catalog.to_regclass('public.impersonation_sessions') IS NOT NULL,
    'organizations', pg_catalog.to_regclass('public.organizations') IS NOT NULL,
    'organization_members', pg_catalog.to_regclass('public.organization_members') IS NOT NULL,
    'learn_pilot_reports', pg_catalog.to_regclass('public.learn_pilot_reports') IS NOT NULL,
    'learn_pilot_report_submit', pg_catalog.to_regprocedure('public.learn_pilot_report_submit(jsonb)') IS NOT NULL,
    '_sender_rule_set_keys_exact', pg_catalog.to_regprocedure('public._sender_rule_set_keys_exact(jsonb,text[])') IS NOT NULL,
    '_learn_pilot_int_ok', pg_catalog.to_regprocedure('public._learn_pilot_int_ok(jsonb)') IS NOT NULL,
    '_learn_pilot_counts_ok', pg_catalog.to_regprocedure('public._learn_pilot_counts_ok(jsonb,text[])') IS NOT NULL,
    '_learn_pilot_census_invalid', pg_catalog.to_regprocedure('public._learn_pilot_census_invalid(jsonb)') IS NOT NULL),
  'role_mcp_reader', EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader'),
  'type_mcp_gate', pg_catalog.to_regtype('public.mcp_gate') IS NOT NULL,
  'bucket_cloud_deal_files', EXISTS (SELECT 1 FROM storage.buckets b WHERE b.id = 'cloud-deal-files'),
  'extensions', (SELECT jsonb_object_agg(e.extname, e.extversion) FROM pg_catalog.pg_extension e
                  WHERE e.extname IN ('pg_cron', 'pg_net', 'supabase_vault', 'pgcrypto')),
  'feature_keys', (SELECT count(*) FROM public.feature_definitions fd
                    WHERE fd.key IN ('cloud_autosave', 'cloud_autosave_assignable', 'beta_updates')),
  'feature_sort_order', jsonb_build_object('max', (SELECT max(fd.sort_order) FROM public.feature_definitions fd),
                          'used_164_166', (SELECT count(*) FROM public.feature_definitions fd WHERE fd.sort_order BETWEEN 164 AND 166)),
  'overrides_naming_keys', (SELECT count(*) FROM public.organization_plans op
                             WHERE op.feature_overrides ?| ARRAY['cloud_autosave', 'cloud_autosave_assignable', 'beta_updates']),
  'cron', (SELECT jsonb_agg(jsonb_build_array(j.jobname, j.schedule, j.active) ORDER BY j.jobname) FROM cron.job j),
  'vault', jsonb_build_object('count', (SELECT count(*) FROM vault.secrets),
             'cloud_blob_erase_url', (SELECT count(*) FROM vault.secrets s WHERE s.name = 'cloud_blob_erase_url'),
             'cloud_blob_erase_secret', (SELECT count(*) FROM vault.secrets s WHERE s.name = 'cloud_blob_erase_secret')),
  'event_triggers_pgrst', (SELECT jsonb_agg(t.evtname ORDER BY t.evtname) FROM pg_catalog.pg_event_trigger t WHERE t.evtname LIKE 'pgrst%')
) AS opening_read;
