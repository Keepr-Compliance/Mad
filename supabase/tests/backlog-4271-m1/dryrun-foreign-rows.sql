-- dryrun-foreign-rows.sql - DRY-RUN DATABASE ONLY. Never sent to the hosted test database or to production.
-- BACKLOG-4271 M1 (copied from backlog-4263-sync2-w/dryrun-foreign-rows.sql; dates within 24 h and no erase request,
-- so no database-wide function of this folder could act on them): invented rows of two invented users that are NOT this harness's fixture, in the tables the sync2
-- harnesses read or write (the lane's shared foreign-rows prefix, its "logs false" variant: mcp_message_reads and the
-- erase run tables stay empty), with an AFTER UPDATE OR DELETE trigger on each of those tables that prints
-- FR4263_TOUCHED (a NOTICE, on stderr) when one of these rows is changed or deleted. Put it in front of a harness file
-- in the SAME call, which then ends in the harness's RAISE: nothing here persists. Sent ALONE it COMMITS its rows.
-- Guard: refuses unless the dry-run database's marker row is present and the hosted test database's marker row is not.
DO $guard4271fr$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = 'bbde4ef0aae0710f8ce0c22454224882')
     OR EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '53a385187695375e2e8695625a20a77a') THEN
    RAISE EXCEPTION 'dryrun-foreign-rows.sql refuses to run: DRY-RUN DATABASE ONLY';
  END IF;
END
$guard4271fr$;
CREATE TEMP TABLE fr4263_ids (k text PRIMARY KEY, v uuid) ON COMMIT DROP;
CREATE FUNCTION pg_temp.fr4263_call(u uuid, q text, r text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE j jsonb;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', u, 'role', r)::text, true);
  PERFORM set_config('request.jwt.claim.sub', coalesce(u::text, ''), true);
  PERFORM set_config('request.jwt.claim.role', r, true);
  EXECUTE format('SET LOCAL ROLE %I', r);
  EXECUTE q INTO j;
  EXECUTE 'RESET ROLE';
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
  RETURN j;
END $h$;
DO $fr4263$
DECLARE
  run text := left(replace(gen_random_uuid()::text, '-', ''), 8);
  F1 uuid := gen_random_uuid(); F2 uuid := gen_random_uuid(); O uuid := gen_random_uuid();
  I1 uuid := gen_random_uuid(); I2 uuid := gen_random_uuid(); I3 uuid := gen_random_uuid();
  d1 uuid; d2 uuid; d3 uuid; m1 uuid := gen_random_uuid(); m2 uuid := gen_random_uuid(); m3 uuid := gen_random_uuid(); m4 uuid := gen_random_uuid();
  b1 uuid := gen_random_uuid(); b2 uuid := gen_random_uuid(); b3 uuid := gen_random_uuid();
  c1 uuid := gen_random_uuid(); c2 uuid := gen_random_uuid(); mv uuid := gen_random_uuid(); runid uuid := gen_random_uuid();
  cl text := 'kpr_c_' || substr(md5('fr4263x-client-' || gen_random_uuid()::text), 1, 22);
  r jsonb; h text;
  with_logs boolean := false;
BEGIN
  h := encode(sha256(convert_to('fr4263x-' || run, 'UTF8')), 'hex');
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at, phone)
  VALUES (F1, 'fr4263x-' || run || '-1@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now(), '15555550101'),
         (F2, 'fr4263x-' || run || '-2@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now(), '15555550102');
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (F1, 'fr4263x-' || run || '-1@example.test', 'email', F1::text, 'Foreign one'), (F2, 'fr4263x-' || run || '-2@example.test', 'email', F2::text, 'Foreign two')
  ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (O, 'Foreign rows', 'fr4263x-' || run);
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
  VALUES (gen_random_uuid(), O, F1, 'agent', 'active'), (gen_random_uuid(), O, F2, 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (O, (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{"cloud_autosave_assignable":{"enabled":true}}');
  SET LOCAL session_replication_role = origin;
  -- F1: licensed, Keepr Cloud on, deals through the writers
  r := pg_temp.fr4263_call(NULL, format('SELECT public.assign_member_addon(%L::uuid, %L::uuid, %L, true, NULL::timestamptz)', O, F1, 'cloud_autosave'), 'service_role');
  IF r ->> 'state' IS DISTINCT FROM 'assigned' THEN RAISE EXCEPTION 'FOREIGN assign failed: %', r; END IF;
  r := pg_temp.fr4263_call(F1, format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, true, 1, NULL::uuid))', F1), 'authenticated');
  IF r ->> 'success' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'FOREIGN enable failed: %', r; END IF;
  FOR i IN 1..3 LOOP
    r := pg_temp.fr4263_call(F1, format('SELECT to_jsonb(public.cloud_upsert_deal(%L::uuid, %L::jsonb))', F1,
           jsonb_build_object('source_install_id', I1, 'local_id', 'fr4263x-' || run || '-d' || i, 'content_hash', md5('fr4263x-d' || i || run) || md5(run || 'd' || i),
                              'property_address', i || ' Foreign Lane', 'status', 'active')::text), 'authenticated');
    IF r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'FOREIGN deal % failed: %', i, r; END IF;
    INSERT INTO fr4263_ids VALUES ('d' || i, (r -> 'results' -> 0 ->> 'cloud_id')::uuid);
  END LOOP;
  d1 := (SELECT v FROM fr4263_ids WHERE k = 'd1'); d2 := (SELECT v FROM fr4263_ids WHERE k = 'd2'); d3 := (SELECT v FROM fr4263_ids WHERE k = 'd3');
  r := pg_temp.fr4263_call(F1, format('SELECT to_jsonb(public.cloud_upsert_parties(%L::uuid, %L::uuid, %L::uuid, %L::jsonb))', F1, I1, d1,
         jsonb_build_array(jsonb_build_object('local_id', 'fr4263x-' || run || '-p1', 'content_hash', encode(sha256(convert_to('p1' || run, 'UTF8')), 'hex')))::text), 'authenticated');
  IF r ->> 'ok' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'FOREIGN parties failed: %', r; END IF;
  r := pg_temp.fr4263_call(F1, format('SELECT to_jsonb(public.cloud_todo_push(%L::uuid, %L::uuid, %L::text, %L::jsonb))', F1, I1,
         to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
         jsonb_build_array(jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'create_checklist', 'deal_id', d1, 'local_id', 'fr4263x-' || run || '-c1',
                                              'template_id', 'fr4263x-template'))::text), 'authenticated');
  IF r ->> 'ok' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'FOREIGN checklist failed: %', r; END IF;
  r := pg_temp.fr4263_call(F1, format('SELECT to_jsonb(public.cloud_delete_deal(%L::uuid, %L::uuid))', F1, d3), 'authenticated');
  IF r ->> 'ok' IS DISTINCT FROM 'true' AND r ->> 'success' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'FOREIGN delete deal failed: %', r; END IF;
  -- set directly (the release switches stay as they are, so the message writers may refuse): messages, files, blobs,
  -- the active computer, a computer move and its notice, a removed install
  SET LOCAL session_replication_role = replica;
  UPDATE public.cloud_autosave_settings SET active_install_id = I2, active_since = now() - interval '6 hours' WHERE user_id = F1;
  INSERT INTO public.cloud_deal_messages (id, owner_user_id, cloud_deal_id, channel_kind, local_message_id, channel, direction, subject, body_text,
         participants, thread_key, sent_at, link_origin, link_state, hidden_from_export, content_hash, removed_at)
  VALUES (m1, F1, d1, 'email', 'fr4263x-' || run || '-m1', 'email', 'inbound', 'Foreign linked', 'Foreign body one', '{"from":"fr4263x-a@example.test","to":["fr4263x-b@example.test"],"cc":[]}', 'fr4263x-thr1', now() - interval '12 hours', 'link', 'linked', false, h, NULL),
         (m2, F1, d1, 'email', 'fr4263x-' || run || '-m2', 'email', 'inbound', 'Foreign review', 'Foreign body two', '{"from":"fr4263x-a@example.test","to":[],"cc":[]}', 'fr4263x-thr2', now() - interval '6 hours', 'link', 'needs_review', false, h, NULL),
         (m3, F1, d1, 'email', 'fr4263x-' || run || '-m3', 'email', 'inbound', 'Foreign removed', 'Foreign body three', '{"from":"fr4263x-a@example.test","to":[],"cc":[]}', 'fr4263x-thr3', now() - interval '18 hours', 'link', 'linked', false, h, now()),
         (m4, F1, d2, 'text', 'fr4263x-' || run || '-m4', 'imessage', 'outbound', NULL, 'Foreign text', '{"from":"+15555550103","to":["me"]}', 'fr4263x-chat', now(), 'link', 'linked', true, h, NULL);
  INSERT INTO public.cloud_blobs (id, owner_user_id, sha256, size_bytes, mime_type, storage_path, created_at, uploaded_at)
  VALUES (b1, F1, encode(sha256(convert_to('b1' || run, 'UTF8')), 'hex'), 1234, 'application/pdf', F1::text || '/' || b1::text, now() - interval '18 hours', now() - interval '18 hours'),
         (b2, F1, encode(sha256(convert_to('b2' || run, 'UTF8')), 'hex'), 2345, 'application/pdf', F1::text || '/' || b2::text, now() - interval '18 hours', now() - interval '18 hours'),
         (b3, F1, encode(sha256(convert_to('b3' || run, 'UTF8')), 'hex'), 3456, 'image/png', F1::text || '/' || b3::text, now() - interval '20 hours', now() - interval '20 hours');
  INSERT INTO public.cloud_deal_files (id, owner_user_id, cloud_deal_id, local_attachment_id, cloud_message_id, blob_id, filename, mime_type, size_bytes, not_saved_reason, content_hash, removed_at)
  VALUES (gen_random_uuid(), F1, d1, 'fr4263x-' || run || '-f1', m1, b1, 'foreign-one.pdf', 'application/pdf', 1234, NULL, h, NULL),
         (gen_random_uuid(), F1, d1, 'fr4263x-' || run || '-f2', m1, NULL, 'foreign-two.pdf', 'application/pdf', 60000000, 'too_large', h, NULL),
         (gen_random_uuid(), F1, d1, 'fr4263x-' || run || '-f3', m2, NULL, NULL, NULL, NULL, NULL, h, now());
  INSERT INTO public.cloud_computer_moves (id, owner_user_id, from_install_id, to_install_id, moved_at) VALUES (mv, F1, I1, I2, now() - interval '6 hours');
  INSERT INTO public.cloud_computer_move_notices (user_id, move_id, moved_at, status, sent_at) VALUES (F1, mv, now() - interval '6 hours', 'sent', now() - interval '6 hours');
  INSERT INTO public.cloud_removed_installs (owner_user_id, source_install_id, removed_at) VALUES (F1, I3, now() - interval '23 hours');
  -- MCP: one approved client, F1 active connection on approval-page version 1 with tokens, F2 revoked one; requests and codes
  INSERT INTO public.mcp_oauth_clients (client_id, client_name, redirect_uris, ip_sha256) VALUES (cl, 'Foreign app', ARRAY['https://claude.ai/api/mcp/auth_callback'], sha256(convert_to('fr4263x-ip' || run, 'UTF8')));
  INSERT INTO public.mcp_connections (id, user_id, client_id, provider, client_name, redirect_uri, resource, scope, notice_version, status, activated_at)
  VALUES (c1, F1, cl, 'anthropic', 'Foreign app', 'https://claude.ai/api/mcp/auth_callback', 'https://fr4263x.example.test/api/mcp', 'mcp:read', 1, 'active', now() - interval '6 hours');
  INSERT INTO public.mcp_tokens (token_sha256, connection_id, kind, pepper_version, issued_at, expires_at, used_at)
  VALUES (sha256(convert_to('fr4263x-at' || run, 'UTF8')), c1, 'access', (SELECT pepper_version FROM public.mcp_settings WHERE id), now(), now() + interval '1 hour', NULL),
         (sha256(convert_to('fr4263x-rt' || run, 'UTF8')), c1, 'refresh', (SELECT pepper_version FROM public.mcp_settings WHERE id), now(), now() + interval '23 hours', NULL);
  INSERT INTO public.mcp_authorization_requests (id, client_id, redirect_uri, code_challenge, resource, scope, browser_binding_sha256, status, claimed_by, created_at, expires_at)
  VALUES (substr(md5('fr4263x-q1' || run) || md5(run), 1, 22), cl, 'https://claude.ai/api/mcp/auth_callback', substr(md5('a' || run) || md5('b' || run), 1, 43), 'https://fr4263x.example.test/api/mcp', 'mcp:read', sha256(convert_to('fr4263x-b1' || run, 'UTF8')), 'pending', NULL, now(), now() + interval '10 minutes'),
         (substr(md5('fr4263x-q2' || run) || md5(run), 1, 22), cl, 'https://claude.ai/api/mcp/auth_callback', substr(md5('c' || run) || md5('d' || run), 1, 43), 'https://fr4263x.example.test/api/mcp', 'mcp:read', sha256(convert_to('fr4263x-b2' || run, 'UTF8')), 'pending', F2, now() - interval '1 hour', now() - interval '50 minutes');
  INSERT INTO public.mcp_authorization_codes (code_sha256, connection_id, client_id, redirect_uri, code_challenge, resource, created_at, expires_at, used_at)
  VALUES (sha256(convert_to('fr4263x-c1' || run, 'UTF8')), c1, cl, 'https://claude.ai/api/mcp/auth_callback', substr(md5('a' || run) || md5('b' || run), 1, 43), 'https://fr4263x.example.test/api/mcp', now() - interval '6 hours', now() - interval '6 hours' + interval '1 minute', now() - interval '6 hours'),
         (sha256(convert_to('fr4263x-c2' || run, 'UTF8')), c1, cl, 'https://claude.ai/api/mcp/auth_callback', substr(md5('a' || run) || md5('b' || run), 1, 43), 'https://fr4263x.example.test/api/mcp', now(), now() + interval '1 minute', NULL);
  INSERT INTO public.mcp_call_log (user_id, connection_id, provider, event, tool, outcome, started_at, ended_at, rows_returned)
  VALUES (F1, c1, 'anthropic', 'call', 'get_status', 'ok', now() - interval '1 hour', now() - interval '1 hour', 1),
         (F1, c1, 'anthropic', 'call', 'get_message', 'not_found', now() - interval '30 minutes', now() - interval '30 minutes', NULL),
         (F2, NULL, 'anthropic', 'disconnect', NULL, 'ok', now() - interval '2 hours', now() - interval '2 hours', NULL);
  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, connected_at, status, attempts, sent_at, last_error)
  VALUES (F1, 'anthropic', false, now() - interval '6 hours', 'sent', 1, now() - interval '6 hours', NULL),
         (F1, 'openai', true, now() - interval '2 hours', 'sent', 0, NULL, NULL),
         (F2, 'anthropic', false, now() - interval '18 hours', 'failed', 3, NULL, 'fr4263x-error');
  IF with_logs THEN
    INSERT INTO public.mcp_message_reads (user_id, connection_id, provider, client_name, call_id, tool, cloud_deal_id, cloud_message_id, channel, sent_at, part, read_at)
    VALUES (F1, c1, 'anthropic', 'Foreign app', NULL, 'get_message', d1, m1, 'email', now() - interval '12 hours', 1, now() - interval '1 hour');
    INSERT INTO public.cloud_blob_erase_runs (id, mode, outcome, counts, ended_at) VALUES (runid, 'live', 'done', '{"fr4263x": 1}', now() - interval '1 hour');
    INSERT INTO public.cloud_blob_erase_leases (blob_id, run_id, leased_until) VALUES (b3, runid, now() - interval '30 minutes');
  END IF;
  SET LOCAL session_replication_role = origin;
  INSERT INTO fr4263_ids VALUES ('F1', F1), ('F2', F2), ('O', O), ('c1', c1), ('m1', m1), ('b1', b1), ('b2', b2), ('b3', b3);
END
$fr4263$;
-- touch watch: an AFTER UPDATE OR DELETE trigger on every table above prints a NOTICE (stderr, outside the harness's
-- result) when a foreign row is changed or deleted; it never raises, so the harness runs unchanged
CREATE TEMP TABLE fr4263_keys (k text PRIMARY KEY) ON COMMIT DROP;
INSERT INTO fr4263_keys SELECT v::text FROM fr4263_ids;
INSERT INTO fr4263_keys SELECT DISTINCT client_id FROM public.mcp_connections WHERE id = (SELECT v FROM fr4263_ids WHERE k = 'c1');
INSERT INTO fr4263_keys SELECT id::text FROM public.cloud_blob_erase_runs WHERE counts ? 'fr4263x' ON CONFLICT DO NOTHING;
-- SECURITY DEFINER: the trigger also fires under the API roles a harness switches to (anon, authenticated,
-- service_role), which cannot read this session's temp table
CREATE FUNCTION pg_temp.fr4263_touch() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS $t$
DECLARE lbl text := ''; x text; t text;
BEGIN
  IF (to_jsonb(OLD) ->> TG_ARGV[0]) IN (SELECT k FROM pg_temp.fr4263_keys) THEN
    -- the harness's last recorded result key, to place the touch (the block running is the one after it)
    FOREACH t IN ARRAY ARRAY['pg_temp.t_out', 'pg_temp.p4263e_out', 'pg_temp.s2_out'] LOOP
      IF to_regclass(t) IS NOT NULL THEN
        EXECUTE format('SELECT k FROM %s ORDER BY ctid DESC LIMIT 1', t) INTO x;
        lbl := lbl || coalesce(x, '-');
      END IF;
    END LOOP;
    RAISE NOTICE 'FR4263_TOUCHED % % % after=%', TG_TABLE_SCHEMA || '.' || TG_TABLE_NAME, TG_OP,
      CASE WHEN TG_OP = 'UPDATE' THEN (SELECT string_agg(n.key, ',' ORDER BY n.key) FROM jsonb_each(to_jsonb(NEW)) n
                                        WHERE n.value IS DISTINCT FROM to_jsonb(OLD) -> n.key) ELSE '' END, lbl;
  END IF;
  RETURN NULL;
END $t$;
DO $frw$
DECLARE r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES ('auth.users', 'id'), ('public.users', 'id'), ('public.organizations', 'id'), ('public.organization_members', 'user_id'),
      ('public.organization_plans', 'organization_id'), ('public.member_addons', 'user_id'), ('public.cloud_autosave_settings', 'user_id'),
      ('public.cloud_deals', 'owner_user_id'), ('public.cloud_deal_parties', 'owner_user_id'), ('public.cloud_deal_checklists', 'owner_user_id'),
      ('public.cloud_deal_checklist_items', 'owner_user_id'), ('public.cloud_deal_messages', 'owner_user_id'), ('public.cloud_deal_files', 'owner_user_id'),
      ('public.cloud_blobs', 'owner_user_id'), ('public.cloud_computer_moves', 'owner_user_id'), ('public.cloud_computer_move_notices', 'user_id'),
      ('public.cloud_removed_installs', 'owner_user_id'), ('public.cloud_todo_ops', 'owner_user_id'), ('public.cloud_todo_history', 'owner_user_id'),
      ('public.cloud_todo_feed_head', 'owner_user_id'), ('public.mcp_oauth_clients', 'client_id'), ('public.mcp_connections', 'user_id'),
      ('public.mcp_tokens', 'connection_id'), ('public.mcp_authorization_requests', 'client_id'), ('public.mcp_authorization_codes', 'connection_id'),
      ('public.mcp_call_log', 'user_id'), ('public.mcp_message_reads', 'user_id'), ('public.ai_app_connect_notices', 'user_id'),
      ('public.cloud_blob_erase_runs', 'id'), ('public.cloud_blob_erase_leases', 'run_id')) x(t, c) LOOP
    IF to_regclass(r.t) IS NOT NULL THEN
      EXECUTE format('CREATE TRIGGER fr4263_touch AFTER UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION pg_temp.fr4263_touch(%L)', r.t, r.c);
    END IF;
  END LOOP;
END
$frw$;
