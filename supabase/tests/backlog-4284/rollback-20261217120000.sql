-- rollback-20261217120000.sql (BACKLOG-4284 PR-5)
-- Undoes supabase/migrations/20261217120000_backlog_4284_templates_consent_gate.sql: mcp_settings.notice_version 3 -> 2
-- (the notice-version trigger sets expires_at = '-infinity' on every pending approval request in the same statement)
-- and removes the ledger row.
-- ORDER: run this BEFORE rollback-20261217110000.sql (that rollback refuses while 20261217120000 is in the ledger).
-- Refuses (nothing changes) while any mcp_connections row holds approval page version 3 or later: those connections
-- were approved on the page that names templates and keep the template tools whatever the setting says. Order for a
-- real rollback: with the operator's go, disconnect them; then this file.
-- Also refuses when the setting is not 3, or a version above 20261217120000 is in the ledger.
-- Deploy order: the portal stays (it renders version 2 again).
-- Locks until commit: EXCLUSIVE on mcp_authorization_requests, then the mcp_settings row. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';
LOCK TABLE public.mcp_authorization_requests IN EXCLUSIVE MODE;

DO $pre4284crb$
DECLARE bad text[] := '{}'; n bigint; v smallint;
BEGIN
  SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE;
  IF v IS DISTINCT FROM 3 THEN
    bad := bad || ('mcp_settings.notice_version is ' || coalesce(v::text, 'missing') || ', expected 3');
  END IF;
  SELECT count(*) INTO n FROM public.mcp_connections c WHERE c.notice_version >= 3;                             /*RB:refuse*/
  IF n > 0 THEN
    bad := bad || (n || ' connection(s) hold approval page version 3 or later; disconnect them (operator go), then run this file again');
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '20261217120000') THEN
    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '20261217120000'));
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK 20261217120000 REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4284crb$;

UPDATE public.mcp_settings s SET notice_version = 2, updated_at = now() WHERE s.id AND s.notice_version = 3;   /*RB:version*/
DELETE FROM supabase_migrations.schema_migrations WHERE version = '20261217120000';

DO $post4284crb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    ('version is 2', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 2),
    ('no live pending request', NOT EXISTS (SELECT 1 FROM public.mcp_authorization_requests q
                                             WHERE q.status = 'pending' AND q.expires_at > '-infinity')),
    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261217120000'))) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK 20261217120000 FAILED, nothing changed: %', bad;
  END IF;
  RAISE NOTICE 'ROLLBACK POST-CHECK 20261217120000 OK';
END
$post4284crb$;
