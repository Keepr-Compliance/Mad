-- marker: pre4284c
-- ============================================================================
-- Migration 20261217120000: AI-app approval page version 3, the consent gate of the checklist template tools
-- (BACKLOG-4284 PR-5)
--
-- Changed data: mcp_settings.notice_version 2 -> 3 (the approval page version a new connection is stamped with at
--   approval, mcp_authorize_approve). Only at version 2; any other version refuses and nothing changes.
--   The notice-version trigger mcp_settings_notice_change_expires_requests (20261123150000) sets expires_at =
--   '-infinity' on every pending approval request in the same statement, so a request viewed on the version-2 page
--   cannot be approved afterwards.
-- Effect: a connection approved from now on carries version 3 and gets list_checklist_templates and attach_template
--   (_mcp_conn_templates: notice_version >= _mcp_templates_min_notice()). A connection approved earlier keeps its
--   version (trigger mcp_connections_version_fixed) and is refused with reconnect_needed until the person connects the
--   app again. Its other tools are unchanged: the todo tools need no version, the email and text tools need 2 or later
--   (_mcp_conn_reads_messages).
-- _mcp_templates_min_notice(): already 3 since 20261217100000; not replaced here. The pre-check and the post-check pin
--   its body (SELECT 3) and its grants (no API role).
-- No function, table, trigger or grant is created, replaced or changed. No REVOKE or GRANT is needed.
-- Order: pre-check; lock_timeout 3s; LOCK TABLE mcp_authorization_requests IN EXCLUSIVE MODE (begin, view, approve and
--   deny wait until commit; plain reads do not); the bump (mcp_settings row FOR UPDATE); post-check.
-- Locks until commit: EXCLUSIVE on mcp_authorization_requests; the mcp_settings row. Lock order requests, then settings,
--   as 20261123150000. If a lock is not obtained within 3 seconds the migration fails and nothing is applied.
-- Deploy order: the portal that renders approval page version 3 (NOTICE_TEXT[3]) is deployed first, then this
--   migration. Requires 20261217110000 (the pre-check refuses otherwise).
-- Rollback: supabase/tests/backlog-4284/rollback-20261217120000.sql (refuses while any connection holds version 3 or
--   later). Run it before rollback-20261217110000.sql.
-- ============================================================================

SET LOCAL lock_timeout = '3s';

DO $pre4284c$
DECLARE bad text[] := '{}'; v text;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261217120000') THEN
    bad := bad || 'ledger 20261217120000 already present'::text;
  END IF;
  FOR v IN SELECT x.fn FROM (VALUES
      ('public._mcp_templates_min_notice()', '60f91f4ae99b4d0fd5f6aab4fd3eba67'),
      ('public._mcp_conn_templates(uuid)', '29178f1fff27e123f90908c4cd8c16ef'),
      ('public._mcp_conn_reads_messages(uuid)', '1906af9a3b208f2bb779e092bcc93fa4'),
      ('public._mcp_notice_change_expires_requests()', 'c6c5cc1976da55e4cb896e0f6e8ca2fb'),
      ('public.mcp_attach_template(text,bytea,text,text,text,text)', 'f5f77aed7e7de4bb0e173459ece8d208')) x(fn, want)
    WHERE (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.fn)) IS DISTINCT FROM x.want LOOP
    bad := bad || (v || ' missing or not at the expected body');
  END LOOP;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
                  WHERE t.tgname = 'mcp_settings_notice_change_expires_requests' AND NOT t.tgisinternal AND t.tgenabled = 'O'
                    AND t.tgrelid = pg_catalog.to_regclass('public.mcp_settings')
                    AND t.tgfoid = pg_catalog.to_regprocedure('public._mcp_notice_change_expires_requests()')) THEN
    bad := bad || 'trigger mcp_settings_notice_change_expires_requests missing or disabled'::text;
  END IF;
  IF (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) IS DISTINCT FROM 2 THEN                 /*PRE:version*/
    bad := bad || ('mcp_settings.notice_version is ' || coalesce((SELECT s.notice_version::text FROM public.mcp_settings s WHERE s.id), 'missing') || ', expected 2');
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION 20261217120000 REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4284c$;

LOCK TABLE public.mcp_authorization_requests IN EXCLUSIVE MODE;

-- ============================================================================ the bump (version 2 only)
DO $bump4284c$
DECLARE
  v smallint;
BEGIN
  SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE;
  IF v IS DISTINCT FROM 2 THEN
    RAISE EXCEPTION 'MIGRATION 20261217120000 REFUSED, nothing changed: mcp_settings.notice_version is %, expected 2', v;   /*BUMP:refuse*/
  END IF;
  UPDATE public.mcp_settings s SET notice_version = 3, updated_at = now() WHERE s.id;                         /*BUMP:update*/
END
$bump4284c$;

-- ============================================================================ post-check
DO $post4284c$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    ('version is 3', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 3),
    ('no live pending request', NOT EXISTS (SELECT 1 FROM public.mcp_authorization_requests q
                                             WHERE q.status = 'pending' AND q.expires_at > '-infinity')),
    ('min notice is 3', public._mcp_templates_min_notice() = 3),
    ('gate bodies unchanged, no API role', (SELECT count(*) FROM (VALUES
        ('public._mcp_templates_min_notice()', '60f91f4ae99b4d0fd5f6aab4fd3eba67'),
        ('public._mcp_conn_templates(uuid)', '29178f1fff27e123f90908c4cd8c16ef')) w(fn, body)
       JOIN pg_catalog.pg_proc p ON p.oid = pg_catalog.to_regprocedure(w.fn)
      WHERE md5(p.prosrc) = w.body AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND NOT p.prosecdef
        AND NOT has_function_privilege('public', p.oid, 'EXECUTE') AND NOT has_function_privilege('anon', p.oid, 'EXECUTE')
        AND NOT has_function_privilege('authenticated', p.oid, 'EXECUTE')
        AND NOT has_function_privilege('service_role', p.oid, 'EXECUTE')) = 2)) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK 20261217120000 FAILED: %', bad;
  END IF;
END
$post4284c$;

INSERT INTO supabase_migrations.schema_migrations (version, name, statements)
VALUES ('20261217120000', 'backlog_4284_templates_consent_gate', ARRAY[]::text[]);
