-- W fixtures: one invented user A (licensed, Keepr Cloud on), deal dW, the W messages through cloud_upsert_messages,
-- connection K2 (approval page 2). Set directly, each named: cloud_release_switches (messages_upload on, one_computer
-- off); mcp_settings (enabled, the fixture portal secret); w_cut.body_truncated = true (no producer sets it for a
-- short body); w_nobody / w_txt_nobody body_text NULL if the producer stored ''.
CREATE TEMP TABLE t_w (k text PRIMARY KEY, channel text, body_md5 text, shown_md5 text, shown_len int, flag text, snip_pre text, parts int) ON COMMIT DROP;
INSERT INTO pg_temp.t_w VALUES
  @@EXPECTED_ROWS@@;
DO $fxw$
DECLARE A uuid; O uuid; r jsonb; k text;
BEGIN
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  A := pg_temp.put('A', gen_random_uuid());
  O := pg_temp.put('O', gen_random_uuid());
  PERFORM pg_temp.put('IA', gen_random_uuid());
  PERFORM pg_temp.put('B', gen_random_uuid());
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (A, 'p4263w-' || left(pg_temp.s('RUN'), 8) || '-a@example.test', 'authenticated', 'authenticated',
          '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (A, 'p4263w-' || left(pg_temp.s('RUN'), 8) || '-a@example.test', 'email', pg_temp.s('A'), 'Fixture w A') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (O, 'Fixture w', 'p4263w-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (gen_random_uuid(), O, A, 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (O, (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{"cloud_autosave_assignable":{"enabled":true}}');
  SET LOCAL session_replication_role = origin;
  UPDATE public.cloud_release_switches SET one_computer = false, messages_upload = true WHERE id;
  r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.assign_member_addon(%L::uuid, %L::uuid, %L, true, NULL::timestamptz)', O, A, 'cloud_autosave'), 'service_role'));
  IF r ->> 'state' IS DISTINCT FROM 'assigned' THEN RAISE EXCEPTION 'FIXTURE assign failed: %', r; END IF;
  r := pg_temp.as_user('A', 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s('A'), 'true', '1', NULL);
  IF r ->> 'success' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'FIXTURE enable failed: %', r; END IF;
  PERFORM pg_temp.deal('A', 'IA', 'dW', 'active');
  PERFORM pg_temp.msgs('A', 'IA', 'dW', jsonb_build_array(
    @@MESSAGE_ROWS@@));
  UPDATE public.cloud_deal_messages SET body_truncated = true WHERE id = pg_temp.f('w_cut');
  UPDATE public.cloud_deal_messages SET body_text = NULL WHERE id IN (pg_temp.f('w_nobody'), pg_temp.f('w_txt_nobody')) AND body_text IS NOT NULL;
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true WHERE id;
  INSERT INTO public.mcp_oauth_clients (client_id, client_name, redirect_uris, ip_sha256)
  VALUES (pg_temp.client(), 'Fixture app', ARRAY['https://claude.ai/api/mcp/auth_callback'], sha256(convert_to('p4263w-ip', 'UTF8')));
  PERFORM pg_temp.conn('K2', A, 2);
  PERFORM pg_temp.rec('fx', jsonb_build_object(
    'messages', (SELECT count(*) FROM public.cloud_deal_messages WHERE owner_user_id = A),
    'stored_as_given', (SELECT jsonb_agg(w.k ORDER BY w.k) FROM pg_temp.t_w w JOIN public.cloud_deal_messages x ON x.id = pg_temp.f(w.k)
                         WHERE md5(x.body_text) IS NOT DISTINCT FROM w.body_md5 AND x.channel_kind = w.channel),
    'null_bodies', (SELECT count(*) FROM public.cloud_deal_messages WHERE owner_user_id = A AND body_text IS NULL),
    'truncated', (SELECT jsonb_agg(x.id = pg_temp.f('w_cut')) FROM public.cloud_deal_messages x WHERE x.owner_user_id = A AND x.body_truncated)));
END
$fxw$;
