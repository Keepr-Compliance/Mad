-- BACKLOG-4284 PR-1: the hosted-test state before and after the rolled-back calls. Reads only (counts, catalogue).
SELECT jsonb_build_object(
  'at', now(),
  'ledger_max', (SELECT max(m.version) FROM supabase_migrations.schema_migrations m),
  'tool_check_md5', md5((SELECT pg_catalog.pg_get_constraintdef(c.oid) FROM pg_catalog.pg_constraint c WHERE c.conrelid = 'public.mcp_call_log'::regclass AND c.conname = 'mcp_call_log_tool_check')),
  'tool_check', (SELECT pg_catalog.pg_get_constraintdef(c.oid) FROM pg_catalog.pg_constraint c WHERE c.conrelid = 'public.mcp_call_log'::regclass AND c.conname = 'mcp_call_log_tool_check'),
  'notice_version', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id),
  'mcp_enabled', (SELECT s.enabled FROM public.mcp_settings s WHERE s.id),
  'writes_enabled', (SELECT w.writes_enabled FROM public.mcp_write_settings w WHERE w.id),
  'portal_secret_prev_set', (SELECT s.portal_secret_prev_sha256 IS NOT NULL FROM public.mcp_settings s WHERE s.id),
  'templates', (SELECT count(*) FROM public.checklist_templates),
  'template_items', (SELECT count(*) FROM public.checklist_template_items),
  'connections', (SELECT count(*) FROM public.mcp_connections),
  'call_log', (SELECT count(*) FROM public.mcp_call_log),
  'call_log_template_tools', (SELECT count(*) FROM public.mcp_call_log l WHERE l.tool IN ('list_checklist_templates', 'attach_template')),
  'users', (SELECT count(*) FROM auth.users),
  'organizations', (SELECT count(*) FROM public.organizations),
  'new_functions_present', (SELECT count(*) FROM unnest(ARRAY['public._mcp_pick_org_from(jsonb)', 'public._mcp_pick_org(uuid)', 'public._mcp_templates_min_notice()',
      'public._mcp_conn_templates(uuid)', 'public._mcp_templates_org(uuid)', 'public._mcp_templates_visible(uuid)',
      'public._mcp_r_list_templates(boolean,integer,uuid)', 'public.mcp_template_access(text,bytea,text)',
      'public.mcp_list_checklist_templates(text,bytea,text,boolean,text)']) f WHERE pg_catalog.to_regprocedure(f) IS NOT NULL),
  'mcp_reader_select', jsonb_build_object(
      'checklist_templates', has_table_privilege('mcp_reader', 'public.checklist_templates', 'SELECT'),
      'checklist_template_items', has_table_privilege('mcp_reader', 'public.checklist_template_items', 'SELECT'),
      'organizations', has_table_privilege('mcp_reader', 'public.organizations', 'SELECT'),
      'owner_user_id', has_column_privilege('mcp_reader', 'public.checklist_templates', 'owner_user_id', 'SELECT')),
  'mcp_reader_create_on_public', has_schema_privilege('mcp_reader', 'public', 'CREATE'),
  'idle_in_transaction', (SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.state LIKE 'idle in transaction%'),
  -- on-disk size of the two template tables (catalogue and statistics only; rolled-back rows leave dead space)
  'table_sizes', (SELECT jsonb_object_agg(c.relname, jsonb_build_object('total_bytes', pg_catalog.pg_total_relation_size(c.oid), 'relpages', c.relpages,
      'reltuples', c.reltuples, 'n_dead_tup', st.n_dead_tup))
      FROM pg_catalog.pg_class c LEFT JOIN pg_catalog.pg_stat_user_tables st ON st.relid = c.oid
     WHERE c.oid IN ('public.checklist_templates'::regclass, 'public.checklist_template_items'::regclass)),
  'call_log_seq_last', (SELECT last_value FROM public.mcp_call_log_id_seq)) AS state;
