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
# every '--' comment the folder builds from a value goes through sql_comment (gen.py check CM1 reads the sources, CM2 the
# generated stage files): one line, newlines and runs of blanks collapsed, so no text can leave the comment
COMMENTS = []


def sql_comment(text, indent='      '):
    """one '--' comment line (with its newline) for text; newlines and runs of blanks collapsed to one space"""
    line = indent + '-- ' + ' '.join(str(text).split())
    COMMENTS.append(line)
    return line + '\n'


# the real producers the fixture calls, at the bodies the database holds with 20261203100000 committed (the kit asserts
# each md5 first)
FIXTURE_PRODUCERS_M1 = {
    'public.assign_member_addon(uuid,uuid,text,boolean,timestamp with time zone)': 'bb7adef0e33e289adb26588ab2bacc73',
    'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)': '4af58ae42a0b2bb90deec5793599f704',
    'public.cloud_upsert_deal(uuid,jsonb)': '49fe9c6b681dadbc5311c30f4d2f472d',
    'public.cloud_upsert_messages(uuid,uuid,uuid,jsonb)': '59c5fa90b6ddf25d566e210503b4faac',
    'public.cloud_tombstone(uuid,uuid,text,uuid[])': 'dbbeb05a945a1a0bebb638db8254f37c',
    'public.cloud_register_blob(uuid,uuid,text,bigint,text)': 'e93b0145e909eb893e4a8be7ab05e160',
}
# Phase A (reviewer ruling 3, kit K-F): the stages that start from the layout BEFORE 20261203100000 and apply M1 inside the
# call. Their fixture writes the "before" rows through the pre-M1 producers; the kit derives every pin of this set from
# the frozen migration files up to the version just before 20261203100000 (20261123180000) and `check` is red when one
# differs. The in-call assert is the measurement: on a database whose body differs the stage refuses before its fixture.
PHASE_A = ['controls-5', 'controls-6', 'controls-7', 'mutants-5', 'mutants-7']
# Window D1 (reviewer ruling 2 at dc8bc71f9): the mutants whose edit is a function body, trigger, key or grant that exists
# after the apply run on COMMITTED M1, with the hosted-bound fixture (file rows kept: no rollback of M1 runs in them)
D1_MUTANTS = ['mutants-1', 'mutants-2', 'mutants-3', 'mutants-4', 'mutants-6']
FIXTURE_PRODUCERS_PRE_M1 = {
    'public.assign_member_addon(uuid,uuid,text,boolean,timestamp with time zone)': 'bb7adef0e33e289adb26588ab2bacc73',
    'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)': 'a7c3e96f6503fadf85dc2f6980d8942d',
    'public.cloud_upsert_deal(uuid,jsonb)': '49fe9c6b681dadbc5311c30f4d2f472d',
    'public.cloud_upsert_messages(uuid,uuid,uuid,jsonb)': 'bf47b37b6978a5fd28900f325ad7dccb',
    'public.cloud_tombstone(uuid,uuid,text,uuid[])': '0377717bb08178e111b2bff2767ffd85',
    'public._mcp_r_get_message(uuid,integer)': '9ca086720cde47ec1c00397aabf4b78a',
    'public.cloud_list_install_rows(uuid,uuid,text,uuid,integer)': 'fc083af905f66bcd6dfc8c0e5aa20636',
}
FIXTURE_PRODUCERS = {None: FIXTURE_PRODUCERS_M1, **{s: FIXTURE_PRODUCERS_PRE_M1 for s in PHASE_A}}
# tables written directly, each because its real producer is not a SQL function the fixture can call
DIRECT_TABLES = {
    'auth.users': 'GoTrue writes it (sign-up); no SQL producer',
    'public.users': 'written by the portal sign-in path, not a SQL function',
    'public.organizations': 'written by the portal onboarding path, not a SQL function',
    'public.organization_members': 'written by the portal invitation path, not a SQL function',
    'public.organization_plans': 'written by the billing webhook (Stripe), not a SQL function',
    'public.cloud_release_switches': "the coordinator's UPDATE of the one switch row; no SQL producer",
    'public.cloud_message_files': 'SUBSTITUTE (step-4-only): no step-1 function writes a file row (cloud_upsert_files answers '
                                  'feature_off); plan a.2 C-I5 injects one file row per message so every removal path reaches it',
}
# Direct writes inside UNITS (the kit's F5 reads the fixture only): each a SUBSTITUTE for a state no step-1 producer
# writes in one call, or the violating state of a negative control. Listed in the README; the reviewer rules on each.
UNIT_DIRECT_WRITES = {
    'public.cloud_messages': [
        ('scope_reason set to all (C-I1)', 'unreachable in step 1: no writer sets scope_reason; the gate refuses message_scope other than deal',
         ('CI1_scope_all_message_kept_orphan_half', 'M0_zero_link_message_converted')),
        ('removed_at moved 25 h and 23 h 59 min back (R6)', 'reachable: the same row after a day; now() is fixed for the call', ('R6_erase_claim_live',)),
        ('a message removed under a live link (R7n1)', 'unreachable by design: the negative control of sweep arm a1', ('R7n1_links_without_live_message_inverted',)),
        ('a message deleted with FK triggers off (R7n3)', 'unreachable by design: the negative control of sweep arm a3', ('R7n3_files_of_gone_message_inverted',)),
    ],
    'public.cloud_message_links': [
        ('removed_at moved back (R6)', 'reachable: the same row after a day', ('R6_erase_claim_live',)),
        ('a link removed without the orphan rule (R7n5)', 'unreachable by design: the negative control of sweep arm a5', ('R7n5_live_linkless_scope_none_inverted',)),
    ],
    'public.cloud_message_files': [('a file row removed without fencing its blob (R7n4)', 'unreachable by design: the negative control of sweep arm a4',
                                    ('R7n4_unfenced_unreferenced_blobs_inverted',))],
    'public.cloud_blobs': [('a blob fenced while a live file row still holds it (R6b)', 'step-4-only: reachable only once file rows exist, by a fence racing a new reference',
                            ('R6b_erase_blobs_fence_message_files',))],
    'public.cloud_deals': [('a deal deleted with FK triggers off (R7n2)', 'unreachable by design: the negative control of sweep arm a2', ('R7n2_links_to_missing_deal_inverted',))],
    'public.cloud_deal_messages': [('a row written with triggers off (R7n6, S3), and the refused INSERT/UPDATE (S3)', 'unreachable by design: retired table; the '
                                    'negative control of sweep arm a6, and the writes the trigger must refuse', ('R7n6_retired_tables_rows_inverted', 'S3_retired_tables_refuse_writes'))],
    'public.cloud_deal_files': [('the refused INSERT (S3)', 'the write the retired-table trigger must refuse', ('S3_retired_tables_refuse_writes',))],
    'public.cloud_autosave_settings': [('message_scope set to all / people / deal (C-I2)', 'no step-1 writer names the column; the refused write is the control',
                                        ('CI2_message_scope_all_people_refused',))],
    'public.cloud_release_switches': [('one_computer on (R6c)', "the coordinator's switch UPDATE; no SQL producer", ('R6c_erase_scrub_one_computer',))],
    'public.organization_members': [('membership deleted before the account (R4)', 'the portal path; organization_members blocks an auth.users delete (NO ACTION)',
                                     ('R4_account_deletion', 'M0_zero_link_message_converted'))],
    'auth.users': [('three new accounts (C-I2b) and the owner deleted (R4)', 'GoTrue; no SQL producer', ('CI2b_settings_writer_paths_green', 'R4_account_deletion', 'M0_zero_link_message_converted'))],
}

# fixture rows left out, with the reason (the reviewer rules on each)
LEFT_OUT = {
    'converted rows (link id = message id)': 'only the conversion writes them, inside the apply: controls-5 (DRY-RUN ONLY) applies M1 in '
                                             'its fixture and runs C-C1..C-C3, C-D2 and M0 on them; the hosted-bound stages use new-writer rows',
    "a message whose computer differs from its deal's (R6c)": 'unreachable: cloud_upsert_messages takes the message computer from the deal, and no '
                                                              'function moves a deal; R6c runs on real rows (messages of computer B, active A); '
                                                              'mutant R6cm cannot go red on any reachable state',
    'M0 (a live message with zero links) in the hosted-bound stages': 'built in controls-5 on converted rows (M0_zero_link_message_converted): '
                                          'a scope-all message whose only link goes with its deal\'s purge, then the account deleted',
    'read-log rows (R4)': 'mcp_message_reads keeps its own key to auth.users, unchanged by M1; no M1 control needs one',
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
# the fixture's rows, for the data fingerprint (FP1): rows of fx_owners
FIXTURE_TABLES = {'public.cloud_messages': 'owner_user_id', 'public.cloud_message_links': 'owner_user_id',
                  'public.cloud_message_files': 'owner_user_id', 'public.cloud_blobs': 'owner_user_id'}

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
"""

# The extension (controls-1..4): owner A gets M1 (one link: D), M2 (two links: D, E), M3 (one link: E), two blobs (bS
# shared by a file of M1 and a file of M2; b1 held by M1's second file) and three SUBSTITUTE file rows; a foreign owner F
# gets one deal, one message, one blob and one SUBSTITUTE file row. Handles: k* = link ids (the helper's), M* = message ids.
FIXTURE_EXT = """    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('k1', 'email', 'Inspection', 'Body k1', '""" + WHO + """', '2026-01-04T10:00:00.000Z', NULL, NULL, false, 'thr-k1')));
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('k2', 'email', 'Appraisal', 'Body k2', '""" + WHO + """', '2026-01-05T10:00:00.000Z', NULL, NULL, false, 'thr-k2')));
    PERFORM pg_temp.put('k2_D', pg_temp.f('k2'));
    PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(pg_temp.mrow('k2', 'email', 'Appraisal', 'Body k2', '""" + WHO + """', '2026-01-05T10:00:00.000Z', NULL, NULL, false, 'thr-k2')));
    PERFORM pg_temp.put('k2_E', pg_temp.f('k2'));
    PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(pg_temp.mrow('k3', 'email', 'Closing', 'Body k3', '""" + WHO + """', '2026-01-06T10:00:00.000Z', NULL, NULL, false, 'thr-k3')));
    PERFORM pg_temp.put('M1', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('k1')));
    PERFORM pg_temp.put('M2', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('k2_D')));
    PERFORM pg_temp.put('M3', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('k3')));
    PERFORM pg_temp.put('Mm1', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('m1_E')));
    PERFORM pg_temp.put('Mt1', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('t1')));
    PERFORM pg_temp.fx_check('M2 is one message on two deals', pg_temp.f('M2') = (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('k2_E')));
    PERFORM pg_temp.put('bS', (pg_temp.as_user('A', 'cloud_register_blob', '%L::uuid, %L::uuid, %L, %L::bigint, %L', pg_temp.s('A'), pg_temp.s('IA'),
                              pg_temp.h('fx4271-blob-shared-' || pg_temp.s('RUN')), '1000', 'application/pdf') ->> 'blob_id')::uuid);
    PERFORM pg_temp.put('b1', (pg_temp.as_user('A', 'cloud_register_blob', '%L::uuid, %L::uuid, %L, %L::bigint, %L', pg_temp.s('A'), pg_temp.s('IA'),
                              pg_temp.h('fx4271-blob-one-' || pg_temp.s('RUN')), '2000', 'application/pdf') ->> 'blob_id')::uuid);
    PERFORM pg_temp.fx_check('two blobs registered', pg_temp.f('bS') IS NOT NULL AND pg_temp.f('b1') IS NOT NULL AND pg_temp.f('bS') <> pg_temp.f('b1'));
    -- SUBSTITUTE (DIRECT_TABLES): file rows, which no step-1 function writes
    INSERT INTO public.cloud_message_files (id, owner_user_id, cloud_message_id, local_attachment_id, blob_id, filename, mime_type, size_bytes, content_hash)
    VALUES (pg_temp.put('f1a', gen_random_uuid()), pg_temp.f('A'), pg_temp.f('M1'), 'att-1a', pg_temp.f('bS'), 'report.pdf', 'application/pdf', 1000, pg_temp.h('f:1a')),
           (pg_temp.put('f1b', gen_random_uuid()), pg_temp.f('A'), pg_temp.f('M1'), 'att-1b', pg_temp.f('b1'), 'photo.pdf', 'application/pdf', 2000, pg_temp.h('f:1b')),
           (pg_temp.put('f2', gen_random_uuid()), pg_temp.f('A'), pg_temp.f('M2'), 'att-2', pg_temp.f('bS'), 'report.pdf', 'application/pdf', 1000, pg_temp.h('f:2'));
    -- the foreign owner F: its own organization, plan, add-on, Keepr Cloud, deal, message, blob and file row
    PERFORM pg_temp.put('F', gen_random_uuid());
    PERFORM pg_temp.put('O2', gen_random_uuid());
    PERFORM pg_temp.put('IF', gen_random_uuid());
    SET LOCAL session_replication_role = replica;
    INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
    VALUES (pg_temp.f('F'), 'fx4271-foreign-' || left(pg_temp.s('RUN'), 8) || '@example.test', 'authenticated', 'authenticated',
            '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now());
    INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
    VALUES (pg_temp.f('F'), 'fx4271-foreign-' || left(pg_temp.s('RUN'), 8) || '@example.test', 'email', pg_temp.s('F'), 'Fixture 4271 foreign') ON CONFLICT (id) DO NOTHING;
    INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('O2'), 'Fixture 4271 foreign', 'fx4271f-' || left(pg_temp.s('RUN'), 12));
    INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
    VALUES (gen_random_uuid(), pg_temp.f('O2'), pg_temp.f('F'), 'agent', 'active');
    INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
    VALUES (pg_temp.f('O2'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{"cloud_autosave_assignable":{"enabled":true}}');
    SET LOCAL session_replication_role = origin;
    PERFORM set_config('fx.org', pg_temp.s('O2'), true);
    PERFORM set_config('fx.user', pg_temp.s('F'), true);
    PERFORM pg_temp.fx_check('foreign addon assigned', pg_temp.j(pg_temp.call_as(NULL,
      'SELECT public.assign_member_addon(current_setting(''fx.org'')::uuid, current_setting(''fx.user'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)',
      'service_role')) ->> 'state' = 'assigned');
    PERFORM pg_temp.fx_check('foreign autosave enabled', pg_temp.as_user('F', 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid',
                             pg_temp.s('F'), 'true', '1', NULL) ->> 'success' = 'true');
    PERFORM pg_temp.deal('F', 'IF', 'dF', 'active');
    PERFORM pg_temp.msgs('F', 'IF', 'dF', jsonb_build_array(pg_temp.mrow('kf', 'email', 'Foreign', 'Body kf', '""" + WHO + """', '2026-01-07T10:00:00.000Z', NULL, NULL, false, 'thr-kf')));
    PERFORM pg_temp.put('MF', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('kf')));
    PERFORM pg_temp.put('bF', (pg_temp.as_user('F', 'cloud_register_blob', '%L::uuid, %L::uuid, %L, %L::bigint, %L', pg_temp.s('F'), pg_temp.s('IF'),
                              pg_temp.h('fx4271-blob-foreign-' || pg_temp.s('RUN')), '1000', 'application/pdf') ->> 'blob_id')::uuid);
    INSERT INTO public.cloud_message_files (id, owner_user_id, cloud_message_id, local_attachment_id, blob_id, filename, mime_type, size_bytes, content_hash)
    VALUES (pg_temp.put('fF', gen_random_uuid()), pg_temp.f('F'), pg_temp.f('MF'), 'att-f', pg_temp.f('bF'), 'foreign.pdf', 'application/pdf', 1000, pg_temp.h('f:F'));
    PERFORM set_config('fx.a', pg_temp.s('A'), true);
    PERFORM set_config('fx.f', pg_temp.s('F'), true);
    PERFORM pg_temp.fx_check('five messages of A', (SELECT count(*) FROM public.cloud_messages WHERE owner_user_id = pg_temp.f('A')) = 5);
    PERFORM pg_temp.fx_check('seven links of A', (SELECT count(*) FROM public.cloud_message_links WHERE owner_user_id = pg_temp.f('A')) = 7);
    PERFORM pg_temp.fx_check('three file rows of A, one of F', (SELECT count(*) FROM public.cloud_message_files WHERE owner_user_id = pg_temp.f('A')) = 3
                             AND (SELECT count(*) FROM public.cloud_message_files WHERE owner_user_id = pg_temp.f('F')) = 1);
    PERFORM pg_temp.fx_check('no blob fenced', NOT EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.owner_user_id IN (pg_temp.f('A'), pg_temp.f('F')) AND b.purge_requested_at IS NOT NULL));
    fx_owners := ARRAY[pg_temp.f('A'), pg_temp.f('F')];
    fx := fx || jsonb_build_object('A', pg_temp.f('A'), 'F', pg_temp.f('F'), 'm1_D', pg_temp.f('m1_D'), 'm1_E', pg_temp.f('m1_E'),
                                   'Ffp', """ + 'X_FFP' + """, 'Afp', """ + 'X_AFP' + """);
"""


def FP(k):
    """md5 of every row of fixture owner k in the message, link, file, blob and deal tables (any write changes it)"""
    parts = [f"(SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.{t} x WHERE x.owner_user_id = pg_temp.f('{k}'))"
             for t in ('cloud_messages', 'cloud_message_links', 'cloud_message_files', 'cloud_blobs', 'cloud_deals')]
    return "md5(concat_ws('|', " + ', '.join(parts) + "))"


FIXTURE_EXT = FIXTURE_EXT.replace('X_FFP', FP('F')).replace('X_AFP', FP('A'))
FIXTURE += FIXTURE_EXT

# R7: the orphan sweep over the fixture owners' rows, one predicate per arm (plan h.1 R7); R1-R6 units add it to their
# condition, R7 runs it after three removal paths, R7n1..R7n6 each break one arm on purpose and read it non-zero
SWEEP = {
    'a1': "(SELECT count(*) FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id"
          " WHERE l.owner_user_id = ANY (fx_owners) AND l.removed_at IS NULL AND m.removed_at IS NOT NULL)",
    'a2': "(SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = ANY (fx_owners)"
          " AND NOT EXISTS (SELECT 1 FROM public.cloud_deals d WHERE d.id = l.cloud_deal_id))",
    'a3': "(SELECT count(*) FROM public.cloud_message_files f WHERE f.owner_user_id = ANY (fx_owners)"
          " AND (NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = f.cloud_message_id)"
          " OR (f.removed_at IS NULL AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = f.cloud_message_id AND m.removed_at IS NOT NULL))))",
    'a4': "(SELECT count(*) FROM public.cloud_blobs b WHERE b.owner_user_id = ANY (fx_owners) AND b.purge_requested_at IS NULL"
          " AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = b.id AND f.removed_at IS NULL))",
    'a5': "(SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = ANY (fx_owners) AND m.removed_at IS NULL"
          " AND m.scope_reason = 'none' AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.cloud_message_id = m.id AND l.removed_at IS NULL))",
    'a6': "((SELECT count(*) FROM public.cloud_deal_messages) + (SELECT count(*) FROM public.cloud_deal_files))",
}
SWEEP_OK = '(' + ' + '.join(SWEEP.values()) + ') = 0'
SWEEP_TXT = "' sweep ' || " + " || ' ' || ".join(f"'{k}=' || {v}" for k, v in SWEEP.items())
F_SAME = f"({FP('F')} = fx ->> 'Ffp')"


def S(name):
    """a call's answer, stored by an earlier statement of the unit with set_config('fx.<name>', ..., true)"""
    return f"pg_temp.j(current_setting('fx.{name}'))"


def store(name, expr):
    return f"      PERFORM set_config('fx.{name}', coalesce(({expr})::text, 'null'), true);\n"


def check(cond, detail):
    return f"      res := pg_temp.pass({cond},\n                          {detail} || {SWEEP_TXT});\n"


def check_nosweep(cond, detail):
    return f"      res := pg_temp.pass({cond},\n                          {detail});\n"


MSG = lambda k: f"(SELECT m FROM public.cloud_messages m WHERE m.id = pg_temp.f('{k}'))"
LIVE = lambda k: f"(EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('{k}') AND m.removed_at IS NULL AND m.body_text IS NOT NULL))"
GONE = lambda k: f"(NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('{k}')))"
LINK_LIVE = lambda k: f"(EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.id = pg_temp.f('{k}') AND l.removed_at IS NULL))"
LINK_GONE = lambda k: f"(NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.id = pg_temp.f('{k}')))"
FENCED = lambda k: f"(EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.id = pg_temp.f('{k}') AND b.purge_requested_at IS NOT NULL))"
UNFENCED = lambda k: f"(EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.id = pg_temp.f('{k}') AND b.purge_requested_at IS NULL))"
FILE_LIVE = lambda k, b: f"(EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.id = pg_temp.f('{k}') AND f.removed_at IS NULL AND f.blob_id = pg_temp.f('{b}')))"
PST = "coalesce(pg_temp.j(current_setting('fx.p')) ->> 'status', pg_temp.j(current_setting('fx.p')) #>> '{}')"
CNT = lambda t, k: f"(SELECT count(*) FROM public.{t} x WHERE x.owner_user_id = pg_temp.f('{k}'))"

DELETE_D = store('d', "pg_temp.as_user('A', 'cloud_delete_deal', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dD'))")
# the daily job's per-deal call, as the job makes it (postgres, claim role service_role): _cloud_todo_purge() itself walks
# every owner's expired deals, so the unit calls the function it loops over for one deal of its own
PURGE_D_JOB = ("      PERFORM set_config('request.jwt.claim.role', 'service_role', true);\n"
               + store('p', "to_jsonb(public._cloud_todo_purge_deal(pg_temp.f('A'), pg_temp.f('dD')))")
               + "      PERFORM pg_temp.clear_claims();\n")
PURGE_D_NOW = store('p', "pg_temp.as_user('A', 'cloud_purge_deal_now', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dD'))")
# after a purge of D: M1 (its only link was D) is deleted with both its files; b1 (held by M1 alone) fenced; bS (still
# held by M2's file) not fenced; t1 (only on D) deleted; D gone
AFTER_PURGE_M1 = (f"{S('d')} ->> 'ok' = 'true' AND {PST} = 'purged'"
                  f" AND NOT EXISTS (SELECT 1 FROM public.cloud_deals d WHERE d.id = pg_temp.f('dD'))"
                  f" AND {GONE('M1')} AND {GONE('Mt1')} AND (SELECT count(*) FROM public.cloud_message_files f WHERE f.id IN (pg_temp.f('f1a'), pg_temp.f('f1b'))) = 0"
                  f" AND {FENCED('b1')} AND {F_SAME}")
AFTER_PURGE_M1_TXT = (f"'delete ' || ({S('d')} ->> 'ok') || ' purge ' || {PST} || ' M1 ' || coalesce({MSG('M1')}::text, 'gone')"
                      f" || ' t1 ' || coalesce((SELECT 'present' FROM public.cloud_messages m WHERE m.id = pg_temp.f('Mt1')), 'gone')"
                      f" || ' b1 fenced ' || {FENCED('b1')} || ' F same ' || {F_SAME}")
# after a purge of D: M2 keeps its content, its E link, its file and the shared blob unfenced; m1 (E live) kept
AFTER_PURGE_M2 = (f"{PST} = 'purged' AND {LIVE('M2')} AND {LINK_LIVE('k2_E')} AND {LINK_GONE('k2_D')}"
                  f" AND {FILE_LIVE('f2', 'bS')} AND {UNFENCED('bS')} AND {LIVE('Mm1')} AND {LINK_LIVE('m1_E')} AND {LIVE('M3')}")
AFTER_PURGE_M2_TXT = (f"'purge ' || {PST} || ' M2 ' || coalesce({MSG('M2')}::text, 'gone') || ' k2_E live ' || {LINK_LIVE('k2_E')}"
                      f" || ' f2 live ' || {FILE_LIVE('f2', 'bS')} || ' bS unfenced ' || {UNFENCED('bS')} || ' m1 live ' || {LIVE('Mm1')}")

CLAIM = store('c', "pg_temp.call_as(NULL, 'SELECT public.cloud_blob_erase_claim(false, 500, 5000)', 'service_role')")

UNITS = {
    # ---------------------------------------------------------------- controls-1
    'R1_turn_off': (
        store('nb', CNT('cloud_blobs', 'A'))
        + store('t', "pg_temp.as_user('A', 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s('A'), 'false', NULL, NULL)")
        + check(f"{S('t')} ->> 'success' = 'true' AND {CNT('cloud_messages', 'A')} = 0 AND {CNT('cloud_message_links', 'A')} = 0"
                f" AND {CNT('cloud_message_files', 'A')} = 0 AND current_setting('fx.nb')::int >= 1 AND {CNT('cloud_blobs', 'A')} = current_setting('fx.nb')::int"
                f" AND (SELECT count(*) FROM public.cloud_blobs b WHERE b.owner_user_id = pg_temp.f('A') AND b.purge_requested_at IS NULL) = 0"
                f" AND {F_SAME} AND {SWEEP_OK}",
                f"'turn-off ' || left({S('t')}::text, 120) || ' messages ' || {CNT('cloud_messages', 'A')} || ' links ' || {CNT('cloud_message_links', 'A')}"
                f" || ' files ' || {CNT('cloud_message_files', 'A')} || ' unfenced blobs ' || (SELECT count(*) FROM public.cloud_blobs b WHERE b.owner_user_id = pg_temp.f('A') AND b.purge_requested_at IS NULL)"
                f" || ' F same ' || {F_SAME}")),
    'R2_daily_purge': DELETE_D + PURGE_D_JOB + check(AFTER_PURGE_M1 + f" AND {SWEEP_OK}", AFTER_PURGE_M1_TXT),
    'R2b_purge_keeps_message_with_other_live_link': DELETE_D + PURGE_D_JOB + check(AFTER_PURGE_M2 + f" AND {F_SAME} AND {SWEEP_OK}", AFTER_PURGE_M2_TXT),
    # ---------------------------------------------------------------- controls-2
    'R3_delete_for_good': DELETE_D + PURGE_D_NOW + check(f"{AFTER_PURGE_M1} AND {AFTER_PURGE_M2} AND {SWEEP_OK}",
                                                         AFTER_PURGE_M1_TXT + " || ' / ' || " + AFTER_PURGE_M2_TXT),
    'R4_account_deletion': (
        "      DELETE FROM public.organization_members WHERE user_id = pg_temp.f('A');\n"
        "      DELETE FROM auth.users WHERE id = pg_temp.f('A');\n"
        + check(f"NOT EXISTS (SELECT 1 FROM auth.users u WHERE u.id = pg_temp.f('A')) AND {CNT('cloud_messages', 'A')} = 0"
                f" AND {CNT('cloud_message_links', 'A')} = 0 AND {CNT('cloud_message_files', 'A')} = 0 AND {CNT('cloud_blobs', 'A')} = 0"
                f" AND {CNT('cloud_deals', 'A')} = 0 AND {F_SAME} AND {SWEEP_OK}",
                f"'messages ' || {CNT('cloud_messages', 'A')} || ' links ' || {CNT('cloud_message_links', 'A')} || ' files ' || {CNT('cloud_message_files', 'A')}"
                f" || ' blobs ' || {CNT('cloud_blobs', 'A')} || ' deals ' || {CNT('cloud_deals', 'A')} || ' F same ' || {F_SAME}")),
    # ---------------------------------------------------------------- controls-3
    'R5_soft_remove_restore_table_half': (
        store('fp0', FP('A').replace('cloud_deals x', 'cloud_deals x WHERE false AND') if False else
              "md5(concat_ws('|', (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.cloud_messages x WHERE x.owner_user_id = pg_temp.f('A')),"
              " (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.cloud_message_links x WHERE x.owner_user_id = pg_temp.f('A')),"
              " (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.cloud_message_files x WHERE x.owner_user_id = pg_temp.f('A'))))")
        + store('nl', "(SELECT count(*) FROM public.cloud_message_links l WHERE l.cloud_deal_id = pg_temp.f('dD'))")
        + store('nf', "(SELECT count(*) FROM public.cloud_message_files f WHERE f.cloud_message_id IN (SELECT l.cloud_message_id FROM public.cloud_message_links l"
                " WHERE l.cloud_deal_id = pg_temp.f('dD')) AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links o WHERE o.cloud_message_id = f.cloud_message_id"
                " AND o.cloud_deal_id <> pg_temp.f('dD') AND o.removed_at IS NULL))")
        + DELETE_D
        + store('fp1', "md5(concat_ws('|', (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.cloud_messages x WHERE x.owner_user_id = pg_temp.f('A')),"
                " (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.cloud_message_links x WHERE x.owner_user_id = pg_temp.f('A')),"
                " (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.cloud_message_files x WHERE x.owner_user_id = pg_temp.f('A'))))")
        + store('r', "pg_temp.as_user('A', 'cloud_todo_restore', '%L::uuid, %L, %L::uuid, %L::uuid', pg_temp.s('A'), 'deal', pg_temp.s('dD'), NULL)")
        + check(f"{S('d')} ->> 'ok' = 'true' AND current_setting('fx.nl')::int >= 1 AND current_setting('fx.nf')::int >= 1"
                f" AND ({S('d')} #>> '{{deleted,messages}}')::int = current_setting('fx.nl')::int AND ({S('d')} #>> '{{deleted,files}}')::int = current_setting('fx.nf')::int"
                f" AND current_setting('fx.fp1') = current_setting('fx.fp0') AND {S('r')} ->> 'ok' = 'true'"
                f" AND EXISTS (SELECT 1 FROM public.cloud_deals d WHERE d.id = pg_temp.f('dD') AND d.removed_at IS NULL)"
                f" AND md5(concat_ws('|', (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.cloud_messages x WHERE x.owner_user_id = pg_temp.f('A')),"
                f" (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.cloud_message_links x WHERE x.owner_user_id = pg_temp.f('A')),"
                f" (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM public.cloud_message_files x WHERE x.owner_user_id = pg_temp.f('A')))) = current_setting('fx.fp0')"
                f" AND {F_SAME} AND {SWEEP_OK}",
                f"'delete ' || left({S('d')}::text, 160) || ' rows unchanged by the remove ' || (current_setting('fx.fp1') = current_setting('fx.fp0'))"
                f" || ' restore ' || left({S('r')}::text, 100)")),
    'R6_erase_claim_live': (
        store('t', "pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('k1'), pg_temp.f('k2_D'), pg_temp.f('k3')])")
        + "      -- SUBSTITUTE (UNIT_DIRECT_WRITES): the same rows a day later; M3 and its link one minute short of the cut\n"
          "      UPDATE public.cloud_messages SET removed_at = now() - interval '25 hours' WHERE id = pg_temp.f('M1');\n"
          "      UPDATE public.cloud_message_links SET removed_at = now() - interval '25 hours' WHERE id IN (pg_temp.f('k1'), pg_temp.f('k2_D'));\n"
          "      UPDATE public.cloud_messages SET removed_at = now() - interval '23 hours 59 minutes' WHERE id = pg_temp.f('M3');\n"
          "      UPDATE public.cloud_message_links SET removed_at = now() - interval '23 hours 59 minutes' WHERE id = pg_temp.f('k3');\n"
        + store('nm', "(SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = ANY (fx_owners) AND m.removed_at < now() - interval '24 hours')")
        + store('nk', "(SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = ANY (fx_owners) AND l.removed_at < now() - interval '24 hours'"
                " AND NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = l.cloud_message_id AND m.removed_at < now() - interval '24 hours'))")
        + CLAIM
        + check(f"(SELECT count(*) FROM jsonb_array_elements({S('t')} -> 'results') e WHERE e ->> 'status' = 'removed') = 3"
                f" AND current_setting('fx.nm')::int >= 1 AND current_setting('fx.nk')::int >= 1"
                f" AND ({S('c')} #>> '{{counts,messages_hard_deleted}}')::int = current_setting('fx.nm')::int"
                f" AND ({S('c')} #>> '{{counts,links_hard_deleted}}')::int = current_setting('fx.nk')::int"
                f" AND {GONE('M1')} AND {LINK_GONE('k1')} AND {LINK_GONE('k2_D')} AND {LIVE('M2')} AND {LINK_LIVE('k2_E')}"
                f" AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('M3') AND m.removed_at IS NOT NULL)"
                f" AND EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.id = pg_temp.f('k3') AND l.removed_at IS NOT NULL)"
                f" AND {F_SAME} AND {SWEEP_OK}",
                f"'claim counts ' || coalesce(({S('c')} -> 'counts')::text, left({S('c')}::text, 200)) || ' M1 ' || {GONE('M1')}"
                f" || ' k2_D gone ' || {LINK_GONE('k2_D')} || ' M3 kept ' || EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('M3'))"
                f" || ' M2 live ' || {LIVE('M2')}")),
    'R6b_erase_blobs_fence_message_files': (
        store('b3', "pg_temp.as_user('A', 'cloud_register_blob', '%L::uuid, %L::uuid, %L, %L::bigint, %L', pg_temp.s('A'), pg_temp.s('IA'),"
              " pg_temp.h('fx4271-blob-three-' || pg_temp.s('RUN')), '3000', 'application/pdf') -> 'blob_id'")
        + "      PERFORM pg_temp.put('b3', (current_setting('fx.b3')::jsonb #>> '{}')::uuid);\n"
          "      PERFORM set_config('request.jwt.claim.role', 'service_role', true);\n"
        + store('n', "public._cloud_fence_unreferenced(pg_temp.f('A'), ARRAY[pg_temp.f('bS'), pg_temp.f('b3')])")
        + "      PERFORM pg_temp.clear_claims();\n"
        + store('nS', f"{UNFENCED('bS')}")
        + "      -- SUBSTITUTE (UNIT_DIRECT_WRITES): bS fenced while M1's and M2's file rows still hold it\n"
          "      UPDATE public.cloud_blobs SET purge_requested_at = now() WHERE id = pg_temp.f('bS');\n"
        + CLAIM
        + "      PERFORM set_config('fx.run', " + S('c') + " ->> 'run_id', true);\n"
          "      PERFORM set_config('fx.bS', pg_temp.s('bS'), true);\n"
          "      PERFORM set_config('fx.b3id', pg_temp.s('b3'), true);\n"
        + store('fin', "pg_temp.call_as(NULL, 'SELECT public.cloud_blob_erase_finish(current_setting(''fx.run'')::uuid, ARRAY[current_setting(''fx.bS'')::uuid, current_setting(''fx.b3id'')::uuid], ''{}''::jsonb, ''ok'')', 'service_role')")
        + check(f"current_setting('fx.n') = '1' AND current_setting('fx.nS') = 'true'"
                f" AND EXISTS (SELECT 1 FROM jsonb_array_elements({S('c')} -> 'blobs') e WHERE e ->> 'id' = pg_temp.s('b3'))"
                f" AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements({S('c')} -> 'blobs') e WHERE e ->> 'id' = pg_temp.s('bS'))"
                f" AND ({S('fin')} ->> 'blob_rows_deleted')::int = 1 AND ({S('fin')} ->> 'blob_rows_kept')::int = 1"
                f" AND EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.id = pg_temp.f('bS'))"
                f" AND NOT EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.id = pg_temp.f('b3')) AND {F_SAME}",
                f"'fenced of [bS, b3] ' || current_setting('fx.n') || ' bS unfenced after ' || current_setting('fx.nS')"
                f" || ' claim blobs ' || left(coalesce(({S('c')} -> 'blobs')::text, {S('c')}::text), 200) || ' finish ' || left({S('fin')}::text, 120)")),
    'R6c_erase_scrub_one_computer': (
        "      PERFORM pg_temp.put('IB', gen_random_uuid());\n"
        "      PERFORM pg_temp.deal('A', 'IB', 'dB', 'active');\n"
        "      PERFORM pg_temp.msgs('A', 'IB', 'dB', jsonb_build_array(pg_temp.mrow('kb', 'email', 'Other computer', 'Body kb', '" + WHO + "', '2026-01-08T10:00:00.000Z', NULL, NULL, false, 'thr-kb')));\n"
        "      PERFORM pg_temp.put('MB', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('kb')));\n"
        + store('cl', "pg_temp.claim('A', 'IA', false)")
        + "      UPDATE public.cloud_release_switches SET one_computer = true WHERE id;\n"
        + store('ia0', "(SELECT md5(string_agg(x::text, '|' ORDER BY x.id)) FROM public.cloud_messages x WHERE x.owner_user_id = pg_temp.f('A') AND x.source_install_id = pg_temp.f('IA'))")
        + store('sc', "pg_temp.call_as(NULL, 'SELECT public.cloud_blob_erase_scrub(NULL::uuid, current_setting(''fx.a'')::uuid, false, 1000)', 'service_role')")
        + check(f"{S('cl')} ->> 'ok' = 'true' AND {S('sc')} ->> 'state' = 'scrubbed' AND ({S('sc')} ->> 'messages')::int = 1"
                f" AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('MB') AND m.removed_at IS NOT NULL AND m.body_text IS NULL AND m.subject IS NULL)"
                f" AND EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.id = pg_temp.f('kb') AND l.removed_at IS NOT NULL)"
                f" AND (SELECT md5(string_agg(x::text, '|' ORDER BY x.id)) FROM public.cloud_messages x WHERE x.owner_user_id = pg_temp.f('A') AND x.source_install_id = pg_temp.f('IA')) = current_setting('fx.ia0')"
                f" AND {F_SAME} AND {SWEEP_OK}",
                f"'claim ' || left({S('cl')}::text, 80) || ' scrub ' || left({S('sc')}::text, 160) || ' MB ' || coalesce({MSG('MB')}::text, 'gone')")),
    'R7_orphan_sweep': (
        store('t', "pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('k1')])")
        + store('d', "pg_temp.as_user('A', 'cloud_delete_deal', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dE'))")
        + store('p', "pg_temp.as_user('A', 'cloud_purge_deal_now', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dE'))")
        + check(f"{S('t')} -> 'results' -> 0 ->> 'status' = 'removed' AND {S('d')} ->> 'ok' = 'true' AND {PST} = 'purged'"
                f" AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('M1') AND m.removed_at IS NOT NULL)"
                f" AND {GONE('M3')} AND {LIVE('M2')} AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('Mm1') AND m.removed_at IS NOT NULL)"
                f" AND {SWEEP_OK}",
                f"'tomb ' || left({S('t')}::text, 80) || ' purge E ' || {PST} || ' M1 ' || coalesce({MSG('M1')}::text, 'gone')"
                f" || ' M3 gone ' || {GONE('M3')} || ' m1 ' || coalesce({MSG('Mm1')}::text, 'gone')")),
    'R7n1_links_without_live_message_inverted': (
        "      UPDATE public.cloud_messages SET removed_at = now(), subject = NULL, body_text = NULL, participants = NULL WHERE id = pg_temp.f('M2');\n"
        + check_nosweep(f"{SWEEP['a1']} >= 2", f"'arm a1 = ' || {SWEEP['a1']}")),
    'R7n2_links_to_missing_deal_inverted': (
        "      SET LOCAL session_replication_role = replica;\n"
        "      DELETE FROM public.cloud_deals WHERE id = pg_temp.f('dE');\n"
        "      SET LOCAL session_replication_role = origin;\n"
        + check_nosweep(f"{SWEEP['a2']} >= 1", f"'arm a2 = ' || {SWEEP['a2']}")),
    'R7n3_files_of_gone_message_inverted': (
        "      SET LOCAL session_replication_role = replica;\n"
        "      DELETE FROM public.cloud_messages WHERE id = pg_temp.f('M1');\n"
        "      SET LOCAL session_replication_role = origin;\n"
        + check_nosweep(f"{SWEEP['a3']} >= 2", f"'arm a3 = ' || {SWEEP['a3']}")),
    'R7n4_unfenced_unreferenced_blobs_inverted': (
        "      UPDATE public.cloud_message_files SET removed_at = now(), filename = NULL, blob_id = NULL WHERE id = pg_temp.f('f1b');\n"
        + check_nosweep(f"{SWEEP['a4']} >= 1", f"'arm a4 = ' || {SWEEP['a4']}")),
    'R7n5_live_linkless_scope_none_inverted': (
        "      UPDATE public.cloud_message_links SET removed_at = now() WHERE id = pg_temp.f('k1');\n"
        + check_nosweep(f"{SWEEP['a5']} >= 1", f"'arm a5 = ' || {SWEEP['a5']}")),
    'R7n6_retired_tables_rows_inverted': (
        "      SET LOCAL session_replication_role = replica;\n"
        "      INSERT INTO public.cloud_deal_messages (owner_user_id, cloud_deal_id, channel_kind, local_message_id, content_hash)\n"
        "      VALUES (pg_temp.f('A'), pg_temp.f('dD'), 'email', 'fx4271-n6', pg_temp.h('n6'));\n"
        "      SET LOCAL session_replication_role = origin;\n"
        + check_nosweep(f"{SWEEP['a6']} >= 1", f"'arm a6 = ' || {SWEEP['a6']}")),
    # ---------------------------------------------------------------- controls-4
    'R9_unlink_tombstone': (
        store('t1', "pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('k1')])")
        + store('t2', "pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('k2_D')])")
        + check(f"{S('t1')} -> 'results' -> 0 ->> 'status' = 'removed' AND {S('t2')} -> 'results' -> 0 ->> 'status' = 'removed'"
                f" AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('M1') AND m.removed_at IS NOT NULL AND m.body_text IS NULL AND m.subject IS NULL)"
                f" AND (SELECT count(*) FROM public.cloud_message_files f WHERE f.id IN (pg_temp.f('f1a'), pg_temp.f('f1b')) AND f.removed_at IS NOT NULL AND f.blob_id IS NULL) = 2"
                f" AND {FENCED('b1')} AND {UNFENCED('bS')} AND {LIVE('M2')} AND {LINK_LIVE('k2_E')} AND {FILE_LIVE('f2', 'bS')}"
                f" AND {F_SAME} AND {SWEEP_OK}",
                f"'M1 ' || coalesce({MSG('M1')}::text, 'gone') || ' M2 ' || coalesce({MSG('M2')}::text, 'gone') || ' b1 fenced ' || {FENCED('b1')}"
                f" || ' bS unfenced ' || {UNFENCED('bS')} || ' f2 live ' || {FILE_LIVE('f2', 'bS')}")),
    'CI1_scope_all_message_kept_orphan_half': (
        "      -- SUBSTITUTE (UNIT_DIRECT_WRITES): no step-1 writer sets scope_reason\n"
        "      UPDATE public.cloud_messages SET scope_reason = 'all' WHERE id IN (pg_temp.f('M1'), pg_temp.f('M2'));\n"
        + store('t', "pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('k2_D'), pg_temp.f('k2_E')])")
        + DELETE_D + PURGE_D_NOW
        + check(f"(SELECT count(*) FROM jsonb_array_elements({S('t')} -> 'results') e WHERE e ->> 'status' = 'removed') = 2"
                f" AND {S('d')} ->> 'ok' = 'true' AND {PST} = 'purged'"
                f" AND {LIVE('M1')} AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('M1'))"
                f" AND {LIVE('M2')} AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('M2') AND l.removed_at IS NULL)"
                f" AND (SELECT count(*) FROM public.cloud_messages m WHERE m.id IN (pg_temp.f('M1'), pg_temp.f('M2')) AND m.scope_reason = 'all') = 2"
                f" AND {SWEEP_OK}",
                f"'tomb ' || left({S('t')}::text, 120) || ' purge ' || {PST} || ' M1 ' || coalesce({MSG('M1')}::text, 'gone')"
                f" || ' M2 ' || coalesce({MSG('M2')}::text, 'gone')")),
    'CI2_message_scope_all_people_refused': (
        store('q1', "pg_temp.call_as(NULL, 'UPDATE public.cloud_autosave_settings SET message_scope = ''all'' WHERE user_id = current_setting(''fx.a'')::uuid RETURNING to_jsonb(message_scope)', 'postgres')")
        + store('q2', "pg_temp.call_as(NULL, 'UPDATE public.cloud_autosave_settings SET message_scope = ''people'' WHERE user_id = current_setting(''fx.a'')::uuid RETURNING to_jsonb(message_scope)', 'postgres')")
        + store('q3', "pg_temp.call_as(NULL, 'UPDATE public.cloud_autosave_settings SET message_scope = ''deal'' WHERE user_id = current_setting(''fx.a'')::uuid RETURNING to_jsonb(message_scope)', 'postgres')")
        + check_nosweep("current_setting('fx.q1') LIKE 'ERR 22023 %' AND current_setting('fx.q2') LIKE 'ERR 22023 %' AND current_setting('fx.q3') = '\"deal\"'",
                        "'all: ' || left(current_setting('fx.q1'), 80) || ' people: ' || left(current_setting('fx.q2'), 80) || ' deal: ' || left(current_setting('fx.q3'), 80)")),
    'CI2b_settings_writer_paths_green': (
        "      PERFORM pg_temp.put('G1', gen_random_uuid());\n"
        "      PERFORM pg_temp.put('G2', gen_random_uuid());\n"
        "      PERFORM pg_temp.put('G3', gen_random_uuid());\n"
        "      SET LOCAL session_replication_role = replica;\n"
        "      INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)\n"
        "      SELECT g, 'fx4271-new-' || left(g::text, 8) || '@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000',\n"
        "             '{\"provider\":\"email\"}', '{}', now(), now() FROM unnest(ARRAY[pg_temp.f('G1'), pg_temp.f('G2'), pg_temp.f('G3')]) g;\n"
        "      SET LOCAL session_replication_role = origin;\n"
        + store('w1', "pg_temp.as_user('G1', 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s('G1'), 'true', '1', NULL)")
        + store('w2', "pg_temp.as_user('G2', 'cloud_claim_install', '%L::uuid, %L::uuid, %L::boolean', pg_temp.s('G2'), pg_temp.s('IA'), 'false')")
        + store('w3', "pg_temp.as_user('G3', 'cloud_delete_install', '%L::uuid, %L::uuid', pg_temp.s('G3'), pg_temp.s('IA'))")
        + check_nosweep(f"jsonb_typeof({S('w1')}) = 'object' AND jsonb_typeof({S('w2')}) = 'object' AND jsonb_typeof({S('w3')}) = 'object'"
                        f" AND {S('w1')} ->> 'error' = 'not_licensed' AND {S('w2')} ->> 'error' = 'not_entitled' AND {S('w3')} ->> 'success' = 'true'"
                        f" AND (SELECT count(*) FROM public.cloud_autosave_settings s WHERE s.user_id IN (pg_temp.f('G1'), pg_temp.f('G2'), pg_temp.f('G3')) AND s.message_scope = 'deal') = 3",
                        f"'set ' || left({S('w1')}::text, 80) || ' claim ' || left({S('w2')}::text, 80) || ' delete_install ' || left({S('w3')}::text, 80)"
                        f" || ' rows ' || (SELECT count(*) FROM public.cloud_autosave_settings s WHERE s.user_id IN (pg_temp.f('G1'), pg_temp.f('G2'), pg_temp.f('G3')))")),
    'CI5_upsert_files_feature_off': (
        store('nf', CNT('cloud_message_files', 'A'))
        + store('u', "pg_temp.as_user('A', 'cloud_upsert_files', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.s('IA'), pg_temp.s('dD'),"
              " jsonb_build_array(pg_temp.frow('fz', 'k1', 'new.pdf', 'application/pdf', NULL))::text)")
        + store('tf', "pg_temp.tomb('A', 'IA', 'file', ARRAY[pg_temp.f('f1a')])")
        + check_nosweep(f"(SELECT w.messages_upload FROM public.cloud_release_switches w WHERE w.id) AND {S('u')} ->> 'error' = 'feature_off' AND {S('tf')} ->> 'error' = 'feature_off'"
                        f" AND current_setting('fx.nf')::int >= 1 AND {CNT('cloud_message_files', 'A')} = current_setting('fx.nf')::int AND {FILE_LIVE('f1a', 'bS')}",
                        f"'upsert_files ' || left({S('u')}::text, 100) || ' tombstone file ' || left({S('tf')}::text, 100) || ' files ' || {CNT('cloud_message_files', 'A')}")),
    'CT1_todo_tables_fingerprint_and_purge': (
        DELETE_D
        + store('mx', "(SELECT greatest((SELECT max(change_seq) FROM public.cloud_deals WHERE id = pg_temp.f('dD')),"
                " (SELECT max(change_seq) FROM public.cloud_deal_checklists WHERE cloud_deal_id = pg_temp.f('dD')),"
                " (SELECT max(change_seq) FROM public.cloud_deal_checklist_items WHERE cloud_deal_id = pg_temp.f('dD')),"
                " (SELECT max(change_seq) FROM public.cloud_todo_history WHERE cloud_deal_id = pg_temp.f('dD'))))")
        + store('hx', "(SELECT count(*) FROM public.cloud_todo_history h WHERE h.cloud_deal_id = pg_temp.f('dD'))")
        + PURGE_D_NOW
        + check_nosweep(f"{S('d')} ->> 'ok' = 'true' AND {PST} = 'purged' AND current_setting('fx.hx')::int >= 1"
                        f" AND (SELECT count(*) FROM public.cloud_todo_history h WHERE h.cloud_deal_id = pg_temp.f('dD')) = 0"
                        f" AND (SELECT h.forgotten_through_seq >= current_setting('fx.mx')::bigint AND h.forgotten_at IS NOT NULL"
                        f"        FROM public.cloud_todo_feed_head h WHERE h.owner_user_id = pg_temp.f('A'))",
                        f"'history before ' || current_setting('fx.hx') || ' max seq ' || current_setting('fx.mx') || ' head '"
                        f" || coalesce((SELECT jsonb_build_object('through', h.forgotten_through_seq, 'at', h.forgotten_at)::text FROM public.cloud_todo_feed_head h WHERE h.owner_user_id = pg_temp.f('A')), 'none')")),
    'S3_retired_tables_refuse_writes': (
        store('i1', "pg_temp.call_as(NULL, 'INSERT INTO public.cloud_deal_messages (owner_user_id, cloud_deal_id, channel_kind, local_message_id, content_hash) VALUES (current_setting(''fx.a'')::uuid, gen_random_uuid(), ''email'', ''fx4271-s3'', repeat(''0'', 64)) RETURNING to_jsonb(id)', 'postgres')")
        + store('i2', "pg_temp.call_as(NULL, 'INSERT INTO public.cloud_deal_files (owner_user_id, cloud_deal_id, local_attachment_id, filename, content_hash) VALUES (current_setting(''fx.a'')::uuid, gen_random_uuid(), ''fx4271-s3'', ''x.pdf'', repeat(''0'', 64)) RETURNING to_jsonb(id)', 'postgres')")
        + "      SET LOCAL session_replication_role = replica;\n"
          "      INSERT INTO public.cloud_deal_messages (owner_user_id, cloud_deal_id, channel_kind, local_message_id, content_hash)\n"
          "      VALUES (pg_temp.f('A'), pg_temp.f('dD'), 'email', 'fx4271-s3u', pg_temp.h('s3u'));\n"
          "      SET LOCAL session_replication_role = origin;\n"
        + store('u1', "pg_temp.call_as(NULL, 'UPDATE public.cloud_deal_messages SET subject = ''x'' WHERE local_message_id = ''fx4271-s3u'' RETURNING to_jsonb(id)', 'postgres')")
        + check_nosweep("current_setting('fx.i1') LIKE 'ERR 42809 %' AND current_setting('fx.i2') LIKE 'ERR 42809 %' AND current_setting('fx.u1') LIKE 'ERR 42809 %'",
                        "'insert messages: ' || left(current_setting('fx.i1'), 70) || ' insert files: ' || left(current_setting('fx.i2'), 70) || ' update messages: ' || left(current_setting('fx.u1'), 70)")),
}

# ---------------------------------------------------------------- phase A: controls-5 (DRY-RUN ONLY; pre-M1 layout)
# The stage starts from the layout BEFORE 20261203100000 (EXCLUDES_LEDGER both step-1 versions). Its fixture writes the
# "before" rows through the PRE-M1 producers (pinned per stage, derived by the kit from the frozen migrations up to
# 20261123180000), records what the conversion must preserve, then applies M1 by EXECUTE of the committed migration text
# (FIXTURE_COPIES 'm1_migration': the whole file, anchored and md5-pinned, so the applied text is the committed text).
# The kit's rollback part EXECUTEs M1's rollback file (ROLLBACK_SQL) and requires the catalogue fingerprint FP0 back at
# its stage-start value.
M1_COPY_START = '-- ============================================================================\n-- Migration 20261203100000: message layout'
M1_COPY_END = 'END\n$post4271m1$;'
# C-T1's catalogue half: the todo-tables fingerprint expression, copied byte for byte from the reading-side folder
# (origin/feature/BACKLOG-4272-message-readers-m2 @ 8f6d04fef, supabase/tests/backlog-4271-m2/bodies.py:392-396, TODO_FP);
# not imported across folders. TODO_FP_MD5 is the md5 of the source expression there; gen.py check compares this copy with it.
TODO_FP_MD5 = '07538e63bb38a4c9742f6930538e1e6d'
# The M-T pin: measured on the dry-run database with committed M1 by the reading-side folder's call m-t-todofp
# (2026-12-04T01:27:16Z, sent md5 0cf7531758d9d4208b9a637224c98d38; that folder's model.TODO_TABLES_FINGERPRINT).
# C-T1's catalogue half asserts before = after = this pin. None would make the unit fail with 'NOT SET'.
TODO_TABLES_FINGERPRINT = 'f37dc81b69f167c4ba8b8b3658287c40'
PIN_SQL = ("'" + TODO_TABLES_FINGERPRINT + "'") if TODO_TABLES_FINGERPRINT else 'NULL::text'
TODO_FP = ("md5((SELECT string_agg(c.relname || ':' || coalesce(c.relacl::text, '') || ':' || coalesce((SELECT string_agg(a.attname || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod), ',' ORDER BY a.attnum)"
           " FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), '') || ':' || coalesce((SELECT string_agg(k.conname || '=' || pg_catalog.pg_get_constraintdef(k.oid), ',' ORDER BY k.conname)"
           " FROM pg_catalog.pg_constraint k WHERE k.conrelid = c.oid), '') || ':' || coalesce((SELECT string_agg(t.tgname, ',' ORDER BY t.tgname) FROM pg_catalog.pg_trigger t WHERE t.tgrelid = c.oid AND NOT t.tgisinternal), ''),"
           " '|' ORDER BY c.relname) FROM pg_catalog.pg_class c WHERE c.oid IN ('public.cloud_deal_checklists'::regclass, 'public.cloud_deal_checklist_items'::regclass,"
           " 'public.cloud_todo_history'::regclass, 'public.cloud_todo_ops'::regclass, 'public.cloud_todo_feed_head'::regclass)))")

# C-C2: the content of the LIVE copies, and the link facts of every copy (independent of the migration's own assert,
# which compares the whole old table: these are per owner and split in two, so each half names its own wrong M1)
OLD_CONTENT = ("(SELECT md5(coalesce(string_agg(row(m.id, m.channel, m.direction, m.subject, m.body_text, m.body_truncated, m.participants, m.thread_key,"
               " m.sent_at, m.received_at)::text, '|' ORDER BY m.id), '')) FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A') AND m.removed_at IS NULL)")
NEW_CONTENT = ("(SELECT md5(coalesce(string_agg(row(l.id, c.channel, c.direction, c.subject, c.body_text, c.body_truncated, c.participants, c.thread_key,"
               " c.sent_at, c.received_at)::text, '|' ORDER BY l.id), '')) FROM public.cloud_message_links l JOIN public.cloud_messages c ON c.id = l.cloud_message_id"
               " WHERE l.owner_user_id = pg_temp.f('A') AND l.removed_at IS NULL)")
OLD_LINKS = ("(SELECT md5(coalesce(string_agg(row(m.id, m.cloud_deal_id, m.local_link_id, m.link_source, m.link_confidence, m.match_reason, m.linked_at,"
             " m.link_origin, m.link_state, m.hidden_from_export, m.content_hash, m.version, m.origin, m.source_updated_at, m.last_change_request_id,"
             " m.created_at, m.updated_at, m.removed_at)::text, '|' ORDER BY m.id), '')) FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A'))")
NEW_LINKS = ("(SELECT md5(coalesce(string_agg(row(l.id, l.cloud_deal_id, l.local_link_id, l.link_source, l.link_confidence, l.match_reason, l.linked_at,"
             " l.link_origin, l.link_state, l.hidden_from_export, l.content_hash, l.version, l.origin, l.source_updated_at, l.last_change_request_id,"
             " l.created_at, l.updated_at, l.removed_at)::text, '|' ORDER BY l.id), '')) FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A'))")
# C-D2: what the desktop's reconcile reads, through the deployed cloud_list_install_rows (before: its 20261123130000 body
# on the old table; after: M1's body), projected on the keys the reconcile compares
LIST_PROJ = ("(SELECT md5(coalesce(string_agg(concat_ws(':', e ->> 'cloud_id', e ->> 'local_id', e ->> 'content_hash', e ->> 'removed'), '|'"
             " ORDER BY e ->> 'cloud_id'), '')) FROM jsonb_array_elements(pg_temp.j(current_setting('fx.{k}')) -> 'rows') e)")
FIXTURE_C5 = f"""    PERFORM pg_temp.put('RUN', gen_random_uuid());
    PERFORM pg_temp.put('A', gen_random_uuid());
    PERFORM pg_temp.put('O', gen_random_uuid());
    PERFORM pg_temp.put('IA', gen_random_uuid());
    PERFORM pg_temp.fx_check('the layout before 20261203100000', to_regclass('public.cloud_messages') IS NULL AND to_regclass('public.cloud_deal_messages') IS NOT NULL);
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
    -- the pre-M1 producers (FIXTURE_PRODUCERS['controls-5'])
    PERFORM set_config('fx.org', pg_temp.s('O'), true);
    PERFORM set_config('fx.user', pg_temp.s('A'), true);
    PERFORM pg_temp.fx_check('addon assigned', pg_temp.j(pg_temp.call_as(NULL,
      'SELECT public.assign_member_addon(current_setting(''fx.org'')::uuid, current_setting(''fx.user'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)',
      'service_role')) ->> 'state' = 'assigned');
    PERFORM pg_temp.fx_check('autosave enabled', pg_temp.as_user('A', 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid',
                             pg_temp.s('A'), 'true', '1', NULL) ->> 'success' = 'true');
    PERFORM pg_temp.deal('A', 'IA', 'dD', 'active');
    PERFORM pg_temp.deal('A', 'IA', 'dE', 'active');
    -- m1: one message sent to D and E, re-sent with new content to both; D's copy read (read log), then removed
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('m1', 'email', 'Offer', 'Body v1', '{WHO}', '2026-01-01T10:00:00.000Z', NULL, NULL, false, 'thr-1')));
    PERFORM pg_temp.put('m1_D', pg_temp.f('m1'));
    PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(pg_temp.mrow('m1', 'email', 'Offer', 'Body v1', '{WHO}', '2026-01-01T10:00:00.000Z', NULL, NULL, false, 'thr-1')));
    PERFORM pg_temp.put('m1_E', pg_temp.f('m1'));
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('m1', 'email', 'Offer v2', 'Body v2', '{WHO}', '2026-01-01T10:00:00.000Z', NULL, NULL, false, 'thr-1')));
    PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(pg_temp.mrow('m1', 'email', 'Offer v2', 'Body v2', '{WHO}', '2026-01-01T10:00:00.000Z', NULL, NULL, false, 'thr-1')));
    PERFORM set_config('fx.m1d', pg_temp.s('m1_D'), true);
    DECLARE
      g public.mcp_gate;
      v_client text := 'fx4271';
      v_res jsonb;
    BEGIN
      -- g has the producer's type public.mcp_gate (20261112170000: call_id bigint, user_id, connection_id, provider, outcome)
      g := ROW(NULL::bigint, pg_temp.f('A'), NULL::uuid, 'fx4271'::text, 'ok'::text)::public.mcp_gate;
      -- the real reader's answer for D's copy (its 20261123180000 body), logged by the statement of 20261123140000 (/*LOG:get*/)
      v_res := pg_temp.j(pg_temp.call_as(pg_temp.f('A'), 'SELECT public._mcp_r_get_message(current_setting(''fx.m1d'')::uuid, 1)', 'postgres'));
      PERFORM pg_temp.fx_check('the reader answered D''s copy', v_res -> 'message' ->> 'message_id' = pg_temp.s('m1_D'));
/*COPY:readlog*/
    END;
    PERFORM pg_temp.fx_check('D copy removed', pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('m1_D')]) -> 'results' -> 0 ->> 'status' = 'removed');
    -- k2: one message on D and E, both copies live; t1: a text on D only (its message's only copy)
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('k2', 'email', 'Appraisal', 'Body k2', '{WHO}', '2026-01-05T10:00:00.000Z', NULL, NULL, false, 'thr-k2')));
    PERFORM pg_temp.put('k2_D', pg_temp.f('k2'));
    PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(pg_temp.mrow('k2', 'email', 'Appraisal', 'Body k2', '{WHO}', '2026-01-05T10:00:00.000Z', NULL, NULL, false, 'thr-k2')));
    PERFORM pg_temp.put('k2_E', pg_temp.f('k2'));
    PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(
      pg_temp.mrow('t1', 'text', NULL, 'See you at closing', '{{"from":"+15555550100","to":["me"]}}', '2026-01-03T10:00:00.000Z', NULL, NULL, true, 'chat-fx4271')));
    -- what the conversion must preserve, read before the apply (A's rows; the conversion acts on every owner's rows)
    PERFORM set_config('fx.n_old', (SELECT count(*) FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A'))::text, true);
    PERFORM set_config('fx.n_grp', (SELECT count(*) FROM (SELECT DISTINCT d.source_install_id, m.channel_kind, m.local_message_id FROM public.cloud_deal_messages m
                                     JOIN public.cloud_deals d ON d.id = m.cloud_deal_id WHERE m.owner_user_id = pg_temp.f('A')) x)::text, true);
    PERFORM set_config('fx.n_reads', (SELECT count(*) FROM public.mcp_message_reads r WHERE r.user_id = pg_temp.f('A'))::text, true);
    PERFORM set_config('fx.old_ids', (SELECT md5(string_agg(m.id::text, ',' ORDER BY m.id)) FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A')), true);
    PERFORM set_config('fx.old_content', {OLD_CONTENT}, true);
    PERFORM set_config('fx.old_links', {OLD_LINKS}, true);
    PERFORM set_config('fx.list0', pg_temp.as_user('A', 'cloud_list_install_rows', '%L::uuid, %L::uuid, %L, %L::uuid, %L::integer', pg_temp.s('A'), pg_temp.s('IA'), 'message', NULL, '1000')::text, true);
    PERFORM set_config('fx.todo0', {TODO_FP}, true);
    PERFORM pg_temp.fx_check('before: more old rows than groups, a read, the old list reads every row', current_setting('fx.n_old')::int > current_setting('fx.n_grp')::int
                             AND current_setting('fx.n_grp')::int >= 1 AND current_setting('fx.n_reads')::int >= 1
                             AND jsonb_array_length(pg_temp.j(current_setting('fx.list0')) -> 'rows') = current_setting('fx.n_old')::int);
    -- M1 applied: the committed migration text, EXECUTEd unchanged (FIXTURE_COPIES 'm1_migration')
    EXECUTE $mig4271c5$/*COPY:m1_migration*/$mig4271c5$;
    PERFORM pg_temp.fx_check('M1 applied, the old table emptied', to_regclass('public.cloud_messages') IS NOT NULL
                             AND NOT EXISTS (SELECT 1 FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A')));
    PERFORM pg_temp.put('M1', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('m1_E')));
    PERFORM pg_temp.put('K2', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('k2_D')));
    PERFORM pg_temp.put('T1', (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('t1')));
    PERFORM set_config('fx.a', pg_temp.s('A'), true);
    fx_owners := ARRAY[pg_temp.f('A')];
"""

LIST1 = store('list1', "pg_temp.as_user('A', 'cloud_list_install_rows', '%L::uuid, %L::uuid, %L, %L::uuid, %L::integer', pg_temp.s('A'), pg_temp.s('IA'), 'message', NULL, '1000')")
UNITS_C5 = {
    # mutant: one message per old row (no grouping) -> messages n_old; one link per group -> links n_grp
    'CC1_counts_per_owner': check_nosweep(
        "current_setting('fx.n_old')::int > current_setting('fx.n_grp')::int AND current_setting('fx.n_grp')::int >= 1 AND current_setting('fx.n_reads')::int >= 1"
        f" AND {CNT('cloud_message_links', 'A')} = current_setting('fx.n_old')::int AND {CNT('cloud_messages', 'A')} = current_setting('fx.n_grp')::int"
        " AND (SELECT count(*) FROM public.mcp_message_reads r WHERE r.user_id = pg_temp.f('A')) = current_setting('fx.n_reads')::int"
        " AND NOT EXISTS (SELECT 1 FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A'))",
        f"'old rows ' || current_setting('fx.n_old') || ' links ' || {CNT('cloud_message_links', 'A')} || ' groups ' || current_setting('fx.n_grp')"
        f" || ' messages ' || {CNT('cloud_messages', 'A')} || ' reads ' || current_setting('fx.n_reads') || ' -> '"
        " || (SELECT count(*) FROM public.mcp_message_reads r WHERE r.user_id = pg_temp.f('A'))"),
    # mutant CC2m: the representative chosen as a removed row while a live one exists -> the live copy's content differs
    'CC2_content_hashes_per_owner': check_nosweep(
        f"{NEW_CONTENT} = current_setting('fx.old_content') AND {NEW_LINKS} = current_setting('fx.old_links')",
        f"'live content same ' || ({NEW_CONTENT} = current_setting('fx.old_content')) || ' link facts same ' || ({NEW_LINKS} = current_setting('fx.old_links'))"
        f" || ' M1 ' || coalesce((SELECT row(c.subject, c.body_text, c.removed_at)::text FROM public.cloud_messages c WHERE c.id = pg_temp.f('M1')), 'gone')"),
    # mutant CC3m: links given new ids -> the old ids are not the link ids; a read log not mapped -> the read names a link id
    'CC3_ids_and_read_log': check_nosweep(
        "(SELECT md5(string_agg(l.id::text, ',' ORDER BY l.id)) FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A')) = current_setting('fx.old_ids')"
        " AND EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A') AND l.id = l.cloud_message_id)"
        " AND EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A') AND l.id <> l.cloud_message_id)"
        " AND pg_temp.f('M1') = pg_temp.f('m1_E') AND (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = pg_temp.f('m1_D')) = pg_temp.f('M1')"
        " AND (SELECT r.cloud_message_id FROM public.mcp_message_reads r WHERE r.user_id = pg_temp.f('A')) = pg_temp.f('M1')"
        " AND EXISTS (SELECT 1 FROM public.cloud_message_conversion_4271 k JOIN public.mcp_message_reads r ON r.id = k.read_id"
        " WHERE r.user_id = pg_temp.f('A') AND k.old_message_id = pg_temp.f('m1_D'))"
        " AND NOT EXISTS (SELECT 1 FROM public.mcp_message_reads r WHERE r.user_id = pg_temp.f('A')"
        " AND NOT EXISTS (SELECT 1 FROM public.cloud_messages c WHERE c.id = r.cloud_message_id))",
        "'link ids are the old ids ' || ((SELECT md5(string_agg(l.id::text, ',' ORDER BY l.id)) FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A')) = current_setting('fx.old_ids'))"
        " || ' M1 = E copy id ' || (pg_temp.f('M1') = pg_temp.f('m1_E')) || ' read names '"
        " || coalesce((SELECT r.cloud_message_id::text FROM public.mcp_message_reads r WHERE r.user_id = pg_temp.f('A')), 'none')"
        " || ' mapped ' || (SELECT count(*) FROM public.cloud_message_conversion_4271 k JOIN public.mcp_message_reads r ON r.id = k.read_id WHERE r.user_id = pg_temp.f('A'))"),
    # mutant CD2m: cloud_list_install_rows left at its 20261123130000 body -> it reads the emptied old table: 0 rows
    'CD2_list_install_rows_after_conversion': (
        LIST1
        + check_nosweep(f"{S('list1')} ->> 'ok' = 'true' AND jsonb_array_length({S('list1')} -> 'rows') = current_setting('fx.n_old')::int"
                        f" AND {LIST_PROJ.format(k='list1')} = {LIST_PROJ.format(k='list0')}",
                        f"'rows ' || coalesce(jsonb_array_length({S('list1')} -> 'rows'), -1) || ' before ' || jsonb_array_length({S('list0')} -> 'rows')"
                        f" || ' same keys ' || ({LIST_PROJ.format(k='list1')} = {LIST_PROJ.format(k='list0')}) || ' ' || left({S('list1')}::text, 120)")),
}
UNITS_C5.update({
    # M0 on converted rows: t1's message, its only link on D; given scope 'all' (SUBSTITUTE, as C-I1); D deleted for good
    # -> the message stays, live, with zero links; then the account deleted -> the message goes by its own owner key.
    # Wrong M1s: a purge that deletes a zero-link scope-all message (gone after the purge); R4m, messages reachable only
    # through their links (it survives the account deletion)
    'M0_zero_link_message_converted': (
        "      -- SUBSTITUTE (UNIT_DIRECT_WRITES): no step-1 writer sets scope_reason\n"
        "      UPDATE public.cloud_messages SET scope_reason = 'all' WHERE id = pg_temp.f('T1');\n"
        + DELETE_D + PURGE_D_NOW
        + store('m0', f"{LIVE('T1')} AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('T1'))")
        + "      DELETE FROM public.organization_members WHERE user_id = pg_temp.f('A');\n"
          "      DELETE FROM auth.users WHERE id = pg_temp.f('A');\n"
        + check_nosweep(f"{S('d')} ->> 'ok' = 'true' AND {PST} = 'purged' AND current_setting('fx.m0') = 'true'"
                        f" AND {CNT('cloud_messages', 'A')} = 0 AND {CNT('cloud_message_links', 'A')} = 0",
                        f"'purge ' || {PST} || ' M0 live with zero links ' || current_setting('fx.m0') || ' after the account deletion: messages ' || {CNT('cloud_messages', 'A')}")),
    # C-T1's catalogue half: the todo tables' fingerprint before the apply (fixture) = after = the M-T pin
    'CT1c_todo_tables_catalogue_unchanged_by_m1': check_nosweep(
        f"current_setting('fx.todo0') = {TODO_FP} AND current_setting('fx.todo0') IS NOT DISTINCT FROM {PIN_SQL}",
        f"'before ' || current_setting('fx.todo0') || ' after ' || {TODO_FP} || ' pin ' || coalesce({PIN_SQL}, 'NOT SET (fixture.TODO_TABLES_FINGERPRINT)')"),
})

FIXTURE_COPIES['m1_migration'] = (M1_FILE, M1_COPY_START, M1_COPY_END, 'cb0f50bfbfe039e5cf83dd42c561fc77', {})

# ---------------------------------------------------------------- phase A after controls-5: controls-6, controls-7, mutants-5
# Their units run M1's rollback and migration INSIDE a unit (the kit's UCOPY slot; mutants.build_phase_a). The fixture is
# controls-5's, plus every old row of A whole and A's read log, read before the fixture's apply (C-C4 and RBRA compare
# with them). It leaves M1 applied; the rollback part rolls M1 back (FP0 at its stage-start value). No file row anywhere.
OLD_ROWS_A = "(SELECT md5(coalesce(string_agg(m::text, '|' ORDER BY m.id), '')) FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A'))"
READS_A = ("(SELECT md5(coalesce(string_agg(r.id::text || ':' || r.cloud_message_id::text, '|' ORDER BY r.id), '')) FROM public.mcp_message_reads r"
           " WHERE r.user_id = pg_temp.f('A'))")
NEW_ROWS_A = ("md5((SELECT coalesce(string_agg(x::text, '|' ORDER BY x.id), '') FROM public.cloud_messages x WHERE x.owner_user_id = pg_temp.f('A'))"
              " || '#' || (SELECT coalesce(string_agg(x::text, '|' ORDER BY x.id), '') FROM public.cloud_message_links x WHERE x.owner_user_id = pg_temp.f('A')))")
_A_ANCHOR = '    -- M1 applied: the committed migration text, EXECUTEd unchanged (FIXTURE_COPIES \'m1_migration\')\n'
assert FIXTURE_C5.count(_A_ANCHOR) == 1
FIXTURE_A = FIXTURE_C5.replace(_A_ANCHOR, "    -- every old row of A whole, and A's read log, before the apply (C-C4, RBRA)\n"
                               f"    PERFORM set_config('fx.old_full', {OLD_ROWS_A}, true);\n"
                               f"    PERFORM set_config('fx.reads0', {READS_A}, true);\n" + _A_ANCHOR)
# the folder's own rollback file, whole (K-G slot source), anchored at offset 0 and at its last statement
M1_RB_FILE = 'rollback-20261203100000.sql'
FIXTURE_COPIES['m1_rollback'] = (M1_RB_FILE, '-- rollback-20261203100000.sql (generated', '$postrb4271m1$;', 'f4975eb821d4bd56e27525d1392799a1', {})
# K-H: the folder's own apply file (the migration text, then its ledger row), whole, for SEND2 (controls-6): md5 of the
# anchored text = the file without its trailing newline; the file itself is 9851b5458859cf3d1081818b8f54d6a7
M1_AP_FILE = 'apply-20261203100000.sql'
FIXTURE_COPIES['m1_apply'] = (M1_AP_FILE, '-- apply-20261203100000.sql (generated', "VALUES ('20261203100000', 'backlog_4271_message_layout', ARRAY[]::text[]);",
                              '007fb3ffb53a8fd985032862b202177a', {})
ROLLBACK_SQL = {s: open(os.path.join(HERE, 'rollback-20261203100000.sql'), encoding='utf-8').read() for s in PHASE_A}

# the stages whose units are built (each enabled with its measurement: rule R5)
BUILT = ['fixtures', 'structure', 'controls-1', 'controls-2', 'controls-3', 'controls-4', 'controls-5']
_STAGE = {'controls-1': ['R1_turn_off', 'R2_daily_purge', 'R2b_purge_keeps_message_with_other_live_link'],
          'controls-2': ['R3_delete_for_good', 'R4_account_deletion'],
          'controls-3': ['R5_soft_remove_restore_table_half', 'R6_erase_claim_live', 'R6b_erase_blobs_fence_message_files',
                         'R6c_erase_scrub_one_computer', 'R7_orphan_sweep', 'R7n1_links_without_live_message_inverted',
                         'R7n2_links_to_missing_deal_inverted', 'R7n3_files_of_gone_message_inverted',
                         'R7n4_unfenced_unreferenced_blobs_inverted', 'R7n5_live_linkless_scope_none_inverted',
                         'R7n6_retired_tables_rows_inverted'],
          'controls-4': ['R9_unlink_tombstone', 'CI1_scope_all_message_kept_orphan_half', 'CI2_message_scope_all_people_refused',
                         'CI2b_settings_writer_paths_green', 'CI5_upsert_files_feature_off', 'CT1_todo_tables_fingerprint_and_purge',
                         'S3_retired_tables_refuse_writes'],
          'controls-5': list(UNITS_C5)}
UNITS.update(UNITS_C5)
CONTROLS = ['controls-1', 'controls-2', 'controls-3', 'controls-4']
FIXTURE_BODY = {'fixtures': FIXTURE, **{c: FIXTURE for c in CONTROLS},
                # structure reads the catalogue only: its fixture asserts the committed layout and writes no row
                'structure': "    PERFORM pg_temp.fx_check('M1 committed', to_regclass('public.cloud_messages') IS NOT NULL);\n",
                'controls-5': FIXTURE_C5, **{s: FIXTURE_A for s in ('controls-6', 'controls-7', 'mutants-5', 'mutants-7')},
                **{s: FIXTURE for s in D1_MUTANTS}}
REQUIRES_LEDGER = {s: ['20261203100000'] for s in ['fixtures', 'structure'] + CONTROLS + D1_MUTANTS}   # start from the committed M1 layout
# The one fragment (reviewer ruling 2 on K1-4): dryrun-eligible-rows.sql, kind 'eligible', composed by the runner in front
# of controls-3 only. A second foreign owner F2, built through the fixture's producers, in the states the database-wide
# erase claim acts on; R6 and R6b must answer NOT_CALLED_OTHER_OWNERS_ROWS with a count >= 1, R6c passes (owner-scoped).
FRAGMENTS = {'dryrun-eligible-rows.sql': {'kind': 'eligible', 'stages': ['controls-3']}}
# phase A: the layout before both step-1 versions (ruling 3)
EXCLUDES_LEDGER = {**{s: ['20261203100000', '20261203110000'] for s in PHASE_A}, **{s: ['20261203110000'] for s in D1_MUTANTS}}

UNIT_BODIES = {
    'FX1_new_writer_link_id_differs': (
        "      res := pg_temp.pass((SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A') AND l.id <> l.cloud_message_id) >= 1,\n"
        "                          'links with id <> cloud_message_id: ' || (SELECT count(*) FROM public.cloud_message_links l\n"
        "                                                                   WHERE l.owner_user_id = pg_temp.f('A') AND l.id <> l.cloud_message_id));\n"),
    **{u: UNITS[u] for st in BUILT if st in _STAGE for u in _STAGE[st]},
}
