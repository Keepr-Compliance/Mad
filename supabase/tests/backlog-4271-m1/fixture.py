"""BACKLOG-4271 M1 harness: the fixture (rows written by the real producers through the kit's helpers) and the real unit
bodies, read by gen.py into the model before the kit builds the stage texts. The hosted-bound stages start from the
layout AFTER 20261203100000 (REQUIRES_LEDGER): an in-call apply and rollback of M1 drops and re-creates triggers, which
a hosted-bound stage may not do, so the M1 producers write the fixture directly in the new layout. The read-log copy
(B1-c2) is declared here for the dry-run-only conversion stage (controls-5)."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
M1_FILE = '20261203100000_backlog_4271_message_layout.sql'
TS_FILE = '20261123140000_backlog_4263_mcp_message_tools.sql'
_m1 = open(os.path.join(REPO, 'supabase', 'migrations', M1_FILE), encoding='utf-8').read()

# the real producers the fixture calls, at their bodies before 20261203100000 (the kit asserts each md5 first)
FIXTURE_PRODUCERS = {
    'public.assign_member_addon(uuid,uuid,text,boolean,timestamp with time zone)': 'bb7adef0e33e289adb26588ab2bacc73',
    'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)': '4af58ae42a0b2bb90deec5793599f704',
    'public.cloud_upsert_deal(uuid,jsonb)': '49fe9c6b681dadbc5311c30f4d2f472d',
    'public.cloud_upsert_messages(uuid,uuid,uuid,jsonb)': '59c5fa90b6ddf25d566e210503b4faac',
    'public.cloud_tombstone(uuid,uuid,text,uuid[])': 'dbbeb05a945a1a0bebb638db8254f37c',
}
# tables written directly, each because its real producer is not a SQL function the fixture can call
DIRECT_TABLES = {
    'auth.users': 'GoTrue writes it (sign-up); no SQL producer',
    'public.users': 'written by the portal sign-in path, not a SQL function',
    'public.organizations': 'written by the portal onboarding path, not a SQL function',
    'public.organization_members': 'written by the portal invitation path, not a SQL function',
    'public.organization_plans': 'written by the billing webhook (Stripe), not a SQL function',
    'public.cloud_release_switches': "the coordinator's UPDATE of the one switch row; no SQL producer",
}
# copied statements, checked by anchor (file, start anchor, end anchor, md5 of the anchored text, substitutions)
FIXTURE_COPIES = {
    # B1-c2: the read-log INSERT of mcp_get_message; the connection, provider, client and call values come from the
    # record g and the variable v_client the fixture declares around it (no substitution in the text)
    'readlog': (TS_FILE,
                "    INSERT INTO public.mcp_message_reads (user_id, connection_id, provider, client_name, call_id, tool, cloud_deal_id, cloud_message_id,\n"
                "                                          channel, sent_at, part)\n    VALUES (",
                '/*LOG:get*/', 'f8f9bf59292b4933f35a421cabe939e3', {}),
}
# the fixture's rows, for the data fingerprint (FP1): the converted tables, rows of fx_owners
FIXTURE_TABLES = {'public.cloud_messages': 'owner_user_id', 'public.cloud_message_links': 'owner_user_id'}

WHO = '{"from":"Seller Agent <seller@example.test>","to":["buyer@example.test"]}'
FIXTURE = f"""    PERFORM pg_temp.put('RUN', gen_random_uuid());
    PERFORM pg_temp.put('A', gen_random_uuid());
    PERFORM pg_temp.put('O', gen_random_uuid());
    PERFORM pg_temp.put('IA', gen_random_uuid());
    -- set directly (DIRECT_TABLES): the user, its organization, membership and plan, the release switches
    SET LOCAL session_replication_role = replica;
    INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
    VALUES (pg_temp.f('A'), 'fx4271-owner-' || left(pg_temp.s('RUN'), 8) || '@example.test', 'authenticated', 'authenticated',
            '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
    INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
    VALUES (pg_temp.f('A'), 'fx4271-owner-' || left(pg_temp.s('RUN'), 8) || '@example.test', 'email', pg_temp.s('A'), 'Fixture 4271') ON CONFLICT (id) DO NOTHING;
    INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('O'), 'Fixture 4271', 'fx4271-' || left(pg_temp.s('RUN'), 12));
    INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
    VALUES (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('A'), 'agent', 'active');
    INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
    VALUES (pg_temp.f('O'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
    SET LOCAL session_replication_role = origin;
    UPDATE public.cloud_release_switches SET one_computer = false, messages_upload = true WHERE id;
    -- the real producers (FIXTURE_PRODUCERS)
    -- the ids reach the literal query through two transaction-local settings (K-7b: call_as takes a literal query)
    PERFORM set_config('fx.org', pg_temp.s('O'), true);
    PERFORM set_config('fx.user', pg_temp.s('A'), true);
    PERFORM pg_temp.fx_check('addon assigned', pg_temp.j(pg_temp.call_as(NULL,
      'SELECT public.assign_member_addon(current_setting(''fx.org'')::uuid, current_setting(''fx.user'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)',
      'service_role')) ->> 'state' = 'assigned');
    PERFORM pg_temp.fx_check('autosave enabled', pg_temp.as_user('A', 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid',
                             pg_temp.s('A'), 'true', '1', NULL) ->> 'success' = 'true');
    PERFORM pg_temp.deal('A', 'IA', 'dD', 'active');
    PERFORM pg_temp.deal('A', 'IA', 'dE', 'active');
    -- one message sent to two deals, then re-sent with new content to both
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('m1', 'email', 'Offer', 'Body v1', '{WHO}', '2026-01-01T10:00:00.000Z', NULL, NULL, false, 'thr-1')));
    PERFORM pg_temp.put('m1_D', pg_temp.f('m1'));
    PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(pg_temp.mrow('m1', 'email', 'Offer', 'Body v1', '{WHO}', '2026-01-01T10:00:00.000Z', NULL, NULL, false, 'thr-1')));
    PERFORM pg_temp.put('m1_E', pg_temp.f('m1'));
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('m1', 'email', 'Offer v2', 'Body v2', '{WHO}', '2026-01-01T10:00:00.000Z', NULL, NULL, false, 'thr-1')));
    PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(pg_temp.mrow('m1', 'email', 'Offer v2', 'Body v2', '{WHO}', '2026-01-01T10:00:00.000Z', NULL, NULL, false, 'thr-1')));
    -- D's copy removed while E's stays live
    PERFORM pg_temp.fx_check('D copy removed', pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('m1_D')]) -> 'results' -> 0 ->> 'status' = 'removed');
    -- a text with its thread key
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(
      pg_temp.mrow('t1', 'text', NULL, 'See you at closing', '{{"from":"+15555550100","to":["me"]}}', '2026-01-03T10:00:00.000Z', NULL, NULL, true, 'chat-fx4271')));
    PERFORM pg_temp.fx_check('two messages', (SELECT count(*) FROM public.cloud_messages WHERE owner_user_id = pg_temp.f('A')) = 2);
    PERFORM pg_temp.fx_check('three links', (SELECT count(*) FROM public.cloud_message_links WHERE owner_user_id = pg_temp.f('A')) = 3);
    fx_owners := ARRAY[pg_temp.f('A')];
    fx := fx || jsonb_build_object('A', pg_temp.f('A'), 'm1_D', pg_temp.f('m1_D'), 'm1_E', pg_temp.f('m1_E'));
"""
FIXTURE_BODY = {'fixtures': FIXTURE,
                # structure reads the catalogue only: its fixture asserts the committed layout and writes no row
                'structure': "    PERFORM pg_temp.fx_check('M1 committed', to_regclass('public.cloud_messages') IS NOT NULL);\n"}
REQUIRES_LEDGER = {'fixtures': ['20261203100000'], 'structure': ['20261203100000']}   # start from the committed M1 layout
EXCLUDES_LEDGER = {}

UNIT_BODIES = {
    'FX1_new_writer_link_id_differs': (
        "      res := pg_temp.pass((SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A') AND l.id <> l.cloud_message_id) >= 1,\n"
        "                          'links with id <> cloud_message_id: ' || (SELECT count(*) FROM public.cloud_message_links l\n"
        "                                                                   WHERE l.owner_user_id = pg_temp.f('A') AND l.id <> l.cloud_message_id));\n"),
}
