-- rollback-20261217100000.sql (BACKLOG-4284 PR-1)
-- Undoes supabase/migrations/20261217100000_backlog_4284_templates_read_side.sql: drops the nine functions it created,
-- puts back the 20261123140000 tool list of mcp_call_log_tool_check, and removes the ledger row.
-- Pre-check (else nothing changes): each of the nine functions has the body 20261217100000 wrote, and no later
-- version (20261217110000 or any version above 20261217100000) is in the ledger: a later migration may call these
-- functions, and DROP FUNCTION does not see calls inside plpgsql bodies.
-- The tool list: put back only when no call-log row names list_checklist_templates or attach_template; otherwise the
-- wider list stays (a row would fail the narrower CHECK, and call-log rows are kept) and a NOTICE says so.
-- Post-check: the nine functions gone; the tool CHECK is one of the two lists; no ledger row.
-- One transaction. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';

DO $pre4284rb$
DECLARE bad text[] := '{}'; v text;
BEGIN
  FOR v IN SELECT x.fn FROM (VALUES
      ('public._mcp_pick_org_from(jsonb)', '8ffdc0279d06ca0ea1deb88ad7a67ec6'),
      ('public._mcp_pick_org(uuid)', 'df1e3d4f9a5ad84065829ae535c0b76b'),
      ('public._mcp_templates_min_notice()', '60f91f4ae99b4d0fd5f6aab4fd3eba67'),
      ('public._mcp_conn_templates(uuid)', '29178f1fff27e123f90908c4cd8c16ef'),
      ('public._mcp_templates_org(uuid)', 'e7b47a56e66dfc593b69a71b28350d46'),
      ('public._mcp_templates_visible(uuid)', 'cf40476b34ae9b29902479365355a0de'),
      ('public._mcp_r_list_templates(boolean,integer,uuid)', 'd8a6ee5393bdb9a5b05161edf1a2ca2f'),
      ('public.mcp_template_access(text,bytea,text)', 'fec54d9b74720dcb876dace728440a48'),
      ('public.mcp_list_checklist_templates(text,bytea,text,boolean,text)', '9326d19c29987b8f9ee85a53604611c3')) x(fn, want)
    WHERE (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.fn)) IS DISTINCT FROM x.want LOOP
    bad := bad || (v || ' not at the 20261217100000 body');
  END LOOP;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '20261217100000') THEN
    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '20261217100000'));
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK 20261217100000 REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4284rb$;

DROP FUNCTION public.mcp_list_checklist_templates(text, bytea, text, boolean, text);
DROP FUNCTION public.mcp_template_access(text, bytea, text);
SET ROLE mcp_reader;
DROP FUNCTION public._mcp_r_list_templates(boolean, integer, uuid);
RESET ROLE;
DROP FUNCTION public._mcp_templates_visible(uuid);
DROP FUNCTION public._mcp_templates_org(uuid);
DROP FUNCTION public._mcp_conn_templates(uuid);
DROP FUNCTION public._mcp_templates_min_notice();
DROP FUNCTION public._mcp_pick_org(uuid);
DROP FUNCTION public._mcp_pick_org_from(jsonb);

DO $con4284rb$
BEGIN
  IF EXISTS (SELECT 1 FROM public.mcp_call_log l WHERE l.tool IN ('list_checklist_templates', 'attach_template')) THEN
    RAISE NOTICE 'ROLLBACK 20261217100000: call-log rows name the template tools; mcp_call_log_tool_check keeps the wider list';
  ELSE
    ALTER TABLE public.mcp_call_log DROP CONSTRAINT mcp_call_log_tool_check;
    ALTER TABLE public.mcp_call_log ADD CONSTRAINT mcp_call_log_tool_check
      CHECK (tool IS NULL OR tool IN ('get_status', 'list_deals', 'get_deal', 'get_deal_checklists', 'list_all_deals',
                                      'update_todo', 'add_todo', 'remove_todo', 'restore_todo', 'find_people', 'list_todos',
                                      'list_deal_messages', 'get_message'));
  END IF;
END
$con4284rb$;

DELETE FROM supabase_migrations.schema_migrations WHERE version = '20261217100000';

DO $post4284rb$
DECLARE bad text[] := '{}'; v text; d text;
BEGIN
  FOR v IN SELECT x.fn FROM (VALUES ('public._mcp_pick_org_from(jsonb)'), ('public._mcp_pick_org(uuid)'),
      ('public._mcp_templates_min_notice()'), ('public._mcp_conn_templates(uuid)'), ('public._mcp_templates_org(uuid)'),
      ('public._mcp_templates_visible(uuid)'), ('public._mcp_r_list_templates(boolean,integer,uuid)'),
      ('public.mcp_template_access(text,bytea,text)'), ('public.mcp_list_checklist_templates(text,bytea,text,boolean,text)')) x(fn)
    WHERE pg_catalog.to_regprocedure(x.fn) IS NOT NULL LOOP
    bad := bad || (v || ' still present');
  END LOOP;
  d := (SELECT pg_catalog.pg_get_constraintdef(c.oid) FROM pg_catalog.pg_constraint c
         WHERE c.conrelid = 'public.mcp_call_log'::regclass AND c.conname = 'mcp_call_log_tool_check');
  IF d IS DISTINCT FROM 'CHECK (((tool IS NULL) OR (tool = ANY (ARRAY[''get_status''::text, ''list_deals''::text, ''get_deal''::text, ''get_deal_checklists''::text, ''list_all_deals''::text, ''update_todo''::text, ''add_todo''::text, ''remove_todo''::text, ''restore_todo''::text, ''find_people''::text, ''list_todos''::text, ''list_deal_messages''::text, ''get_message''::text]))))'
     AND d IS DISTINCT FROM 'CHECK (((tool IS NULL) OR (tool = ANY (ARRAY[''get_status''::text, ''list_deals''::text, ''get_deal''::text, ''get_deal_checklists''::text, ''list_all_deals''::text, ''update_todo''::text, ''add_todo''::text, ''remove_todo''::text, ''restore_todo''::text, ''find_people''::text, ''list_todos''::text, ''list_deal_messages''::text, ''get_message''::text, ''list_checklist_templates''::text, ''attach_template''::text]))))' THEN
    bad := bad || 'mcp_call_log_tool_check is neither list'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261217100000') THEN
    bad := bad || 'ledger row still present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK 20261217100000 POST-CHECK FAILED: %', bad;
  END IF;
END
$post4284rb$;
