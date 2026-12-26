"""BACKLOG-4294 phase 2: the rolled-back hosted-test calls (s0, c1, c2, c3). Imported by gen.py.

Each call is one transaction that ends in RAISE EXCEPTION, so nothing it does persists. The fixture (invented
'@example.test' people AG and BC, ids from gen_random_uuid()) is built with the real writers: each person claims a computer,
saves deals and messages from it, and then moves to another one. Both people's first computer has the SAME id (two accounts
on one machine share it: cloud_sync_install has one row per project). Then, per unit, in a subtransaction that undoes itself:
the migration (as committed, or with one named mutation on top), and every check.

Two things no API writer can make today are written directly, and say so: the file rows and their stored-file rows (uploads
are closed until the erase job is live), and the ageing of removed rows by a day.
"""
import copy
import functools
import importlib.util
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load('migration_4294p2', os.path.join(HERE, 'migration.py'))
H1 = _load('harness_t1_4294p2', os.path.join(HERE, '..', 'backlog-4276', 'harness_t1.py'))
H1_PINS = {'HELPERS': 'dc24ae38808f1c366102aa27bd12e5e8'}     # reused as sent; a change there stops here
V, REL, edit, lit = M.V, M.REL, M.edit, M.lit
LIST, GET, SCRUB = M.LIST, M.GET, M.SCRUB
MARK = 'CONTROLS-ANSWER'

GUARD = """DO $guard4294p2$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '53a385187695375e2e8695625a20a77a') THEN
    RAISE EXCEPTION 'BACKLOG-4294 phase 2 refuses to run: TEST DATABASE ONLY';
  END IF;
END
$guard4294p2$;
"""

SCRUB_ANSWER = """'{"state": "not_applicable", "scrubbed": 0, "more": false}'::jsonb"""
HELPERS = H1.HELPERS.replace('p4276t1', 'p4294p2') + r"""-- milliseconds from a to b
CREATE FUNCTION pg_temp.ms(a timestamptz, b timestamptz) RETURNS numeric LANGUAGE sql IMMUTABLE AS $h$
  SELECT round((extract(epoch FROM (b - a)) * 1000)::numeric, 1)
$h$;
CREATE FUNCTION pg_temp.h64(k text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$ SELECT md5('p4294p2-' || k) || md5(k || '-p4294p2') $h$;
-- the desktop's calls, as person u from computer i (fixture keys)
CREATE FUNCTION pg_temp.claim(u text, i text, rep boolean) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.as_user(u, format('SELECT public.cloud_claim_install(%L::uuid, %L::uuid, %L::boolean)', pg_temp.s(u), pg_temp.s(i), rep))
$h$;
-- a deal in the shape electron/services/cloudSync/projection.ts projectDeal sends
CREATE FUNCTION pg_temp.up_deal(u text, i text, d text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.as_user(u, format('SELECT public.cloud_upsert_deal(%L::uuid, %L::jsonb)', pg_temp.s(u), jsonb_build_object(
    'source_install_id', pg_temp.s(i), 'local_id', 'fx-' || d, 'content_hash', pg_temp.h64(d), 'organization_id', NULL,
    'property_address', '1 Fixture Way ' || d, 'property_street', '1 Fixture Way', 'property_city', 'Fixture', 'property_state', 'IL', 'property_zip', '00000',
    'transaction_type', 'purchase', 'status', 'active', 'started_at', '2026-12-01T00:00:00.000Z', 'closed_at', NULL, 'detection_status', 'confirmed',
    'detection_source', 'manual', 'detection_confidence', NULL, 'detection_method', NULL, 'reviewed_at', NULL, 'local_created_at', '2026-12-01T09:00:00.000Z',
    'lock_reason', NULL, 'texts_outside_window_count', NULL, 'details', jsonb_build_object('v', 1, 'sale_price', 500000),
    'source_updated_at', '2026-12-02T10:00:00.000Z')))
$h$;
-- messages in the shape messageProjection.ts projectMessage sends (the row of ../backlog-4271-sw/harness.py sw_row); a key
-- that starts with T is a text, one that ends in R is matched by contact only
CREATE FUNCTION pg_temp.mrow(k text) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $h$
  SELECT jsonb_build_object('local_id', 'fx-' || k, 'local_link_id', 'cm-' || k, 'content_hash', pg_temp.h64('m:' || k),
    'channel_kind', CASE WHEN k LIKE 'T%' THEN 'text' ELSE 'email' END, 'channel', CASE WHEN k LIKE 'T%' THEN 'imessage' ELSE 'email' END,
    'direction', 'inbound', 'subject', CASE WHEN k NOT LIKE 'T%' THEN 'Subject ' || k END, 'body_text', 'Body of ' || k || '.',
    'participants', jsonb_build_object('from', 'sender@example.test', 'to', jsonb_build_array('me@example.test'), 'cc', '[]'::jsonb),
    'thread_key', 'thr-' || k, 'sent_at', '2026-12-03T10:00:00.000Z', 'received_at', NULL, 'link_source', 'auto', 'link_confidence', 1,
    'match_reason', CASE WHEN k LIKE '%R' THEN 'address_missing' END, 'linked_at', NULL, 'link_origin', 'link',
    'hidden_from_export', false, 'source_updated_at', NULL)
$h$;
CREATE FUNCTION pg_temp.up_msgs(u text, i text, d text, ks text[]) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.as_user(u, format('SELECT public.cloud_upsert_messages(%L::uuid, %L::uuid, %L::uuid, %L::jsonb)', pg_temp.s(u), pg_temp.s(i), pg_temp.s(d),
    (SELECT jsonb_agg(pg_temp.mrow(k)) FROM unnest(ks) k)))
$h$;
-- the online id of message k of person u, kept under k; the link of k to deal d
CREATE FUNCTION pg_temp.keep(u text, k text) RETURNS uuid LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.put(k, (SELECT m.id FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f(u) AND m.local_message_id = 'fx-' || k))
$h$;
CREATE FUNCTION pg_temp.lnk(k text, d text) RETURNS uuid LANGUAGE sql VOLATILE AS $h$
  SELECT l.id FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f(k) AND l.cloud_deal_id = pg_temp.f(d)
$h$;
CREATE FUNCTION pg_temp.tomb(u text, i text, k text, d text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.as_user(u, format('SELECT public.cloud_tombstone(%L::uuid, %L::uuid, ''message'', ARRAY[%L]::uuid[])', pg_temp.s(u), pg_temp.s(i), pg_temp.lnk(k, d)))
$h$;
-- the readers with the claims of person u, files asked for
CREATE FUNCTION pg_temp.list_m(u text, d text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.claims(pg_temp.f(u));
  r := public._mcp_r_list_deal_messages(pg_temp.f(d), NULL, false, 50, NULL, NULL, true);
  PERFORM pg_temp.claims(NULL);
  RETURN r;
END $h$;
CREATE FUNCTION pg_temp.get_m(u text, k text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.claims(pg_temp.f(u));
  r := public._mcp_r_get_message(pg_temp.f(k), 1, true);
  PERFORM pg_temp.claims(NULL);
  RETURN r;
END $h$;
-- the fixture names of the messages of a list answer, sorted; NULL when the answer has no messages array
CREATE FUNCTION pg_temp.lbl(a jsonb) RETURNS jsonb LANGUAGE sql STABLE AS $h$
  SELECT CASE WHEN jsonb_typeof(a -> 'messages') = 'array' THEN
    (SELECT coalesce(jsonb_agg(coalesce(x.k, 'unknown') ORDER BY x.k), '[]') FROM jsonb_array_elements(a -> 'messages') e
       LEFT JOIN pg_temp.t_fx x ON x.v = (e ->> 'message_id')::uuid) END
$h$;
-- every column of every message, link and file row of person u; live true: only rows that are not removed
CREATE FUNCTION pg_temp.snap(u text, live boolean) RETURNS text LANGUAGE sql VOLATILE AS $h$
  SELECT md5(coalesce(string_agg(z.t, '|' ORDER BY z.t), '')) || '/' || count(*) FROM (
    SELECT to_jsonb(m)::text AS t FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f(u) AND (m.removed_at IS NULL OR NOT live)
    UNION ALL SELECT to_jsonb(l)::text FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f(u) AND (l.removed_at IS NULL OR NOT live)
    UNION ALL SELECT to_jsonb(y)::text FROM public.cloud_message_files y WHERE y.owner_user_id = pg_temp.f(u) AND (y.removed_at IS NULL OR NOT live)) z
$h$;
CREATE FUNCTION pg_temp.scrub(u text, dry boolean) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.cloud_blob_erase_scrub(NULL::uuid, %L::uuid, %L::boolean, 1000)', pg_temp.s(u), dry), 'service_role'))
$h$;
-- both people's per-person erase step, dry and live, with the one-computer switch as given and, when act is false, no active
-- computer; undone. same: no row changed; answers: the distinct answers
CREATE FUNCTION pg_temp.scrubbed(sw boolean, act boolean) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE b0 text; b1 text; a jsonb := '[]'; r jsonb;
BEGIN
  BEGIN
    UPDATE public.cloud_release_switches SET one_computer = sw WHERE id;
    IF NOT act THEN UPDATE public.cloud_autosave_settings SET active_install_id = NULL WHERE user_id IN (pg_temp.f('AG'), pg_temp.f('BC')); END IF;
    b0 := pg_temp.snap('AG', false) || pg_temp.snap('BC', false);
    a := a || pg_temp.scrub('AG', true) || pg_temp.scrub('AG', false) || pg_temp.scrub('BC', true) || pg_temp.scrub('BC', false);
    b1 := pg_temp.snap('AG', false) || pg_temp.snap('BC', false);
    r := jsonb_build_object('same', b0 = b1, 'answers', (SELECT jsonb_agg(DISTINCT e) FROM jsonb_array_elements(a) e));
    RAISE EXCEPTION 'undo-scrubbed';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-scrubbed' THEN RETURN jsonb_build_object('error', SQLSTATE || ' ' || left(SQLERRM, 200)); END IF;
  END;
  RETURN r;
END $h$;
-- one whole live run in the handler's order (claim, finish, then one step per listed person); fixture people only
CREATE FUNCTION pg_temp.job() RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE c jsonb; n jsonb; w text; who jsonb := '[]'; a jsonb := '[]';
BEGIN
  c := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.cloud_blob_erase_claim(false, 500, 20000)', 'service_role'));
  n := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.cloud_blob_erase_finish(%L::uuid, ''{}''::uuid[], ''{}''::jsonb, ''ok'')', c ->> 'run_id'), 'service_role'));
  FOREACH w IN ARRAY ARRAY['AG', 'BC'] LOOP
    IF c -> 'scrub_owners' ? pg_temp.s(w) THEN
      who := who || to_jsonb(w);
      a := a || pg_temp.scrub(w, false);
    END IF;
  END LOOP;
  RETURN jsonb_build_object('run', c ->> 'run_id' IS NOT NULL AND n ? 'blob_rows_deleted', 'listed', who, 'answers', a, 'claim', CASE WHEN c ->> 'run_id' IS NULL THEN left(c::text, 200) END);
END $h$;
-- DIRECT: a day passes for what is already removed (triggers off)
CREATE FUNCTION pg_temp.day_passes() RETURNS void LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  SET LOCAL session_replication_role = replica;
  UPDATE public.cloud_message_links l SET removed_at = l.removed_at - interval '25 hours' WHERE l.owner_user_id IN (pg_temp.f('AG'), pg_temp.f('BC')) AND l.removed_at IS NOT NULL;
  UPDATE public.cloud_message_files y SET removed_at = y.removed_at - interval '25 hours' WHERE y.owner_user_id IN (pg_temp.f('AG'), pg_temp.f('BC')) AND y.removed_at IS NOT NULL;
  UPDATE public.cloud_messages m SET removed_at = m.removed_at - interval '25 hours' WHERE m.owner_user_id IN (pg_temp.f('AG'), pg_temp.f('BC')) AND m.removed_at IS NOT NULL;
  SET LOCAL session_replication_role = origin;
END $h$;
-- both readers for AG after one change of AG's account; undone
CREATE FUNCTION pg_temp.after_change(which text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb; a jsonb;
BEGIN
  BEGIN
    IF which = 'off' THEN          -- DIRECT: the state while a large turn-off is still being erased in batches
      UPDATE public.cloud_autosave_settings SET enabled = false WHERE user_id = pg_temp.f('AG');
    ELSIF which = 'no_licence' THEN
      a := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.assign_member_addon(%L::uuid, %L::uuid, ''cloud_autosave'', false, NULL::timestamptz)', pg_temp.s('OT'), pg_temp.s('AG')), 'service_role'));
    ELSIF which = 'no_computer' THEN   -- DIRECT: Keepr Cloud on, no computer chosen yet
      UPDATE public.cloud_autosave_settings SET active_install_id = NULL WHERE user_id = pg_temp.f('AG');
    ELSIF which = 'rule_off' THEN
      UPDATE public.cloud_release_switches SET one_computer = false WHERE id;
    END IF;
    r := jsonb_build_object('list', pg_temp.list_m('AG', 'DA'), 'get', pg_temp.get_m('AG', 'MA1'), 'did', a ->> 'state');
    RAISE EXCEPTION 'undo-change';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-change' THEN RETURN jsonb_build_object('error', SQLSTATE || ' ' || left(SQLERRM, 200)); END IF;
  END;
  RETURN jsonb_build_object('rows', pg_temp.lbl(r -> 'list'), 'flag', r #> '{list,messages_hidden}', 'body', r #>> '{get,message,body_text}', 'did', r ->> 'did',
                            'list', CASE WHEN r -> 'list' ? 'messages' THEN NULL ELSE r -> 'list' END, 'get', CASE WHEN r -> 'get' ? 'message' THEN NULL ELSE r -> 'get' END);
END $h$;
-- statements run with one erase-run row of the given mode and counts on record; undone unless kept
CREATE FUNCTION pg_temp.with_run(stmts text[], m text, c jsonb, undo boolean) RETURNS text LANGUAGE plpgsql VOLATILE AS $h$
DECLARE t text;
BEGIN
  BEGIN
    INSERT INTO public.cloud_blob_erase_runs (mode, outcome, counts) VALUES (m, 'ok', c);
    t := pg_temp.run(stmts);
    IF undo THEN RAISE EXCEPTION 'undo-run'; END IF;
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-run' THEN t := 'PROBE ' || SQLSTATE || ' ' || left(SQLERRM, 200); END IF;
  END;
  RETURN t;
END $h$;
"""

STATE_FNS = [LIST, GET, SCRUB, 'web_list_deal_messages', '_cloud_install_inactive', 'cloud_blob_erase_claim', 'cloud_upsert_messages']
HELPERS += """-- what is installed while a unit runs, so that its mutation is proven to have taken effect: the replaced and mutated functions
-- (body, owner, which API roles may execute them), the one-computer switch, whether the readers' role skips row security, and
-- the md5 of the migration and rollback statements this unit ran
CREATE FUNCTION pg_temp.state(mig text[], rb text[]) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object(
    'fns', (SELECT jsonb_object_agg(p.proname::text, jsonb_build_object('md5', md5(p.prosrc), 'owner', pg_catalog.pg_get_userbyid(p.proowner)::text, 'execute',
              (SELECT coalesce(jsonb_agg(x ORDER BY x), '[]') FROM unnest(ARRAY['anon', 'authenticated', 'public', 'service_role']) x WHERE has_function_privilege(x::name, p.oid, 'EXECUTE'))))
              FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname::text = ANY (ARRAY[@FNS@])),
    'one_computer', (SELECT w.one_computer FROM public.cloud_release_switches w WHERE w.id),
    'reader_skips_row_security', (SELECT r.rolbypassrls FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader'),
    'migration_statements', md5(array_to_string(mig, chr(10))), 'rollback_statements', md5(array_to_string(rb, chr(10))))
$h$;
-- how many rows of person o exist (u NULL), or are visible to the readers' role with the claims of person u; no function of the
-- product is called: this is row security alone
CREATE FUNCTION pg_temp.rows_of(o text, u text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE q text; r jsonb;
BEGIN
  q := (SELECT 'SELECT jsonb_build_object(' || string_agg(format('%L, (SELECT count(*) FROM public.%I z WHERE z.owner_user_id = %L::uuid)', y.k, y.tb, pg_temp.s(o)), ', ') || ')'
          FROM (VALUES ('deals', 'cloud_deals'), ('messages', 'cloud_messages'), ('links', 'cloud_message_links'), ('files', 'cloud_message_files')) y(k, tb));
  IF u IS NULL THEN
    EXECUTE q INTO r;
  ELSE
    r := pg_temp.j(pg_temp.call_as(pg_temp.f(u), q, 'mcp_reader'));
  END IF;
  RETURN r;
END $h$;
-- what the two readers give AG for BC's deal and message, and what stands between them
CREATE FUNCTION pg_temp.cross_read() RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE a jsonb; g jsonb;
BEGIN
  a := pg_temp.list_m('AG', 'DB');
  g := pg_temp.get_m('AG', 'MB1');
  RETURN jsonb_build_object(
    'list_reader_messages_of_the_other_person', CASE WHEN a ? 'messages' THEN to_jsonb(jsonb_array_length(a -> 'messages')) ELSE a END,
    'get_reader_body_of_the_other_person', CASE WHEN g ? 'message' THEN g #> '{message,body_text}' ELSE g END,
    'other_persons_rows_that_exist', pg_temp.rows_of('BC', NULL),
    'other_persons_rows_the_reader_role_sees', pg_temp.rows_of('BC', 'AG'),
    'own_rows_the_reader_role_sees', pg_temp.rows_of('AG', 'AG'));
END $h$;
""".replace('@FNS@', ', '.join(f"'{x}'" for x in STATE_FNS))

KEYS = ['AG', 'BC', 'OT', 'IA', 'IB', 'IC']
FIXTURE = r"""CREATE TEMP TABLE t_meta (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
DO $fx4294p2$
DECLARE r jsonb; u text; k text;
BEGIN
  PERFORM pg_temp.fx_check('@PREV@ in the ledger, nothing from @V@ on', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '@PREV@')
    AND NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '@V@'), NULL);
  -- what a real apply and a real rollback would find here; then no live run is on record for this call
  INSERT INTO pg_temp.t_meta VALUES ('live_runs', (SELECT to_jsonb(count(*)) FROM public.cloud_blob_erase_runs x WHERE x.mode = 'live')),
    ('live_runs_that_scrubbed', (SELECT to_jsonb(count(*)) FROM public.cloud_blob_erase_runs x WHERE x.mode = 'live' AND (x.counts ->> 'rows_scrubbed')::numeric > 0));
  DELETE FROM public.cloud_blob_erase_runs WHERE mode = 'live';
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY[@KEYS@]) x;
  -- DIRECT (GoTrue and the billing flows write these): users, a brokerage, its plan, members
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(x), 'fx4294p2-' || left(pg_temp.s('RUN'), 8) || '-' || lower(x) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now()
    FROM unnest(ARRAY['AG', 'BC']) x;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(x), 'fx4294p2-' || left(pg_temp.s('RUN'), 8) || '-' || lower(x) || '@example.test', 'email', pg_temp.s(x), 'Fixture 4294 ' || x
    FROM unnest(ARRAY['AG', 'BC']) x ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('OT'), 'Fixture 4294 OT', 'fx4294p2-ot-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('OT'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1),
          jsonb_build_object('cloud_autosave_assignable', jsonb_build_object('enabled', true)));
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)
  SELECT gen_random_uuid(), pg_temp.f('OT'), pg_temp.f(x), 'agent', 'active', now() - interval '10 days' FROM unnest(ARRAY['AG', 'BC']) x;
  SET LOCAL session_replication_role = origin;
  -- the switches for this call (one row each): one computer and messages on, as production; AI todo changes on; the portal secret
  UPDATE public.cloud_release_switches SET one_computer = true, messages_upload = true WHERE id;
  UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true, connect_requires_cloud = true WHERE id;
  PERFORM set_config('fx.secret', pg_temp.secret(), true);
  PERFORM set_config('fx.client', pg_temp.client(), true);
  PERFORM set_config('fx.ip', encode(sha256(convert_to('fx4294p2-client-ip', 'UTF8')), 'hex'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.mcp_register_client(current_setting(''fx.secret''), current_setting(''fx.client''), ''Fixture app'', ARRAY[''https://claude.ai/api/mcp/auth_callback''], decode(current_setting(''fx.ip''), ''hex''))', 'anon'));
  PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true', r::text);
  FOREACH u IN ARRAY ARRAY['AG', 'BC'] LOOP
    r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.assign_member_addon(%L::uuid, %L::uuid, ''cloud_autosave'', true, NULL::timestamptz)', pg_temp.s('OT'), pg_temp.s(u)), 'service_role'));
    PERFORM pg_temp.fx_check('assign ' || u, r ->> 'state' = 'assigned', r::text);
    r := pg_temp.as_user(u, format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s(u), (SELECT public._cloud_autosave_current_notice_version())));
    PERFORM pg_temp.fx_check('enable ' || u, r ->> 'success' = 'true', r::text);
    r := pg_temp.claim(u, 'IA', false);
    PERFORM pg_temp.fx_check('first computer ' || u, r = '{"ok": true, "active": true}'::jsonb, r::text);
  END LOOP;
  -- from the first computer: AG's deals DA, DA2, DR and BC's DB, with their messages
  FOREACH k IN ARRAY ARRAY['DA', 'DA2', 'DR', 'DB'] LOOP
    u := CASE WHEN k = 'DB' THEN 'BC' ELSE 'AG' END;
    r := pg_temp.up_deal(u, 'IA', k);
    PERFORM pg_temp.fx_check('deal ' || k, r #>> '{results,0,status}' = 'applied', r::text);
    PERFORM pg_temp.put(k, (r #>> '{results,0,cloud_id}')::uuid);
    r := pg_temp.up_msgs(u, 'IA', k, CASE k WHEN 'DA' THEN ARRAY['MA1', 'TA2', 'MA3R', 'MT', 'MX'] WHEN 'DA2' THEN ARRAY['MX'] WHEN 'DR' THEN ARRAY['MR'] ELSE ARRAY['MB1', 'TB2'] END);
    PERFORM pg_temp.fx_check('messages of ' || k, r ->> 'ok' = 'true' AND r::text NOT LIKE '%rejected%', r::text);
  END LOOP;
  PERFORM pg_temp.keep(CASE WHEN x LIKE '_B%' THEN 'BC' ELSE 'AG' END, x) FROM unnest(ARRAY['MA1', 'TA2', 'MA3R', 'MT', 'MX', 'MR', 'MB1', 'TB2']) x;
  -- removed before the move: MT (its only link), MX from DA only, and the deal DR
  r := pg_temp.tomb('AG', 'IA', 'MT', 'DA');
  PERFORM pg_temp.fx_check('remove MT', r #>> '{results,0,status}' = 'removed', r::text);
  r := pg_temp.tomb('AG', 'IA', 'MX', 'DA');
  PERFORM pg_temp.fx_check('remove MX from DA', r #>> '{results,0,status}' = 'removed', r::text);
  r := pg_temp.as_user('AG', format('SELECT public.cloud_delete_deal(%L::uuid, %L::uuid)', pg_temp.s('AG'), pg_temp.s('DR')));
  PERFORM pg_temp.fx_check('delete DR', r ->> 'ok' = 'true', r::text);
  -- DIRECT: one file on MA1 and one on MB1, each with its stored-file row (uploads are closed; no object is made)
  SET LOCAL session_replication_role = replica;
  FOREACH k IN ARRAY ARRAY['MA1', 'MB1'] LOOP
    u := CASE WHEN k = 'MB1' THEN 'BC' ELSE 'AG' END;
    PERFORM pg_temp.put('B' || k, gen_random_uuid());
    INSERT INTO public.cloud_blobs (id, owner_user_id, sha256, size_bytes, mime_type, storage_path, uploaded_at)
    VALUES (pg_temp.f('B' || k), pg_temp.f(u), pg_temp.h64('b:' || k), 10, 'application/pdf', pg_temp.s(u) || '/' || pg_temp.s('B' || k), now());
    INSERT INTO public.cloud_message_files (id, owner_user_id, cloud_message_id, local_attachment_id, blob_id, filename, mime_type, size_bytes, content_hash)
    VALUES (pg_temp.put('F' || k, gen_random_uuid()), pg_temp.f(u), pg_temp.f(k), 'fx-f' || k, pg_temp.f('B' || k), 'File of ' || k || '.pdf', 'application/pdf', 10, pg_temp.h64('f:' || k));
  END LOOP;
  SET LOCAL session_replication_role = origin;
  -- AG's AI connection K, with todo changes, through the real approval chain
  r := pg_temp.chain('K', 'AG', 'mcp:todos');
  PERFORM pg_temp.fx_check('connection K', r ->> 'exchange_scope' = 'mcp:todos', r::text);
  -- "Use this computer instead": AG moves to IB, BC to IC; AG then saves DN from the new computer
  r := pg_temp.claim('AG', 'IB', true);
  PERFORM pg_temp.fx_check('move AG', r ->> 'replaced' = pg_temp.s('IA'), r::text);
  r := pg_temp.claim('BC', 'IC', true);
  PERFORM pg_temp.fx_check('move BC', r ->> 'replaced' = pg_temp.s('IA'), r::text);
  r := pg_temp.up_deal('AG', 'IB', 'DN');
  PERFORM pg_temp.put('DN', (r #>> '{results,0,cloud_id}')::uuid);
  r := pg_temp.up_msgs('AG', 'IB', 'DN', ARRAY['MN']);
  PERFORM pg_temp.fx_check('messages of DN', r #>> '{results,0,status}' = 'applied', r::text);
  PERFORM pg_temp.keep('AG', 'MN');
  -- the state the checks start from: without the migration the old computer's messages are not answered
  PERFORM pg_temp.fx_check('hidden before', (SELECT x.r -> 'messages_hidden' = 'true'::jsonb AND x.r -> 'messages' = '[]'::jsonb FROM (SELECT pg_temp.list_m('AG', 'DA') AS r) x)
    AND pg_temp.get_m('AG', 'MA1') = '{"not_found": true}'::jsonb, pg_temp.list_m('AG', 'DA')::text);
  PERFORM pg_temp.fx_check('nothing scrubbed yet', (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('AG') AND m.removed_at IS NULL) = 6, NULL);
END
$fx4294p2$;
""".replace('@PREV@', M.PREV).replace('@V@', V).replace('@KEYS@', ', '.join(f"'{k}'" for k in KEYS))


def P(name, cond, detail):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"


POLICY = lambda t, role: (f"(SELECT count(*) = 1 AND bool_and(y.policyname = '{t}_select_own' AND y.permissive = 'PERMISSIVE' AND y.cmd = 'SELECT' AND y.roles::text = '{{{role}}}'"
                          f" AND y.qual = '(owner_user_id = ( SELECT auth.uid() AS uid))') FROM pg_catalog.pg_policies y WHERE y.schemaname = 'public' AND y.tablename = '{t}')")
# the second barrier as the catalogue states it: who the readers run as, that this role is bound, and the one policy of each table
# (20261112170000:32-34; 20261112190000:302, :337; 20261203100000:167-169, :179-186; the same policy texts as 20261203110000:986-994)
READER_BOUND = (f"(SELECT count(*) = 2 AND bool_and(p.prosecdef AND pg_catalog.pg_get_userbyid(p.proowner)::text = 'mcp_reader') FROM pg_catalog.pg_proc p"
                f" WHERE p.pronamespace = 'public'::regnamespace AND p.proname::text IN ('{LIST}', '{GET}'))"
                " AND (SELECT NOT r.rolbypassrls AND NOT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader')"
                " AND (SELECT count(*) = 4 AND bool_and(c.relrowsecurity AND pg_catalog.pg_get_userbyid(c.relowner)::text <> 'mcp_reader') FROM pg_catalog.pg_class c"
                " WHERE c.oid IN ('public.cloud_deals'::regclass, 'public.cloud_messages'::regclass, 'public.cloud_message_links'::regclass, 'public.cloud_message_files'::regclass))"
                " AND " + POLICY('cloud_deals', 'authenticated') + ' AND ' + ' AND '.join(POLICY(x, 'mcp_reader') for x in ('cloud_messages', 'cloud_message_links', 'cloud_message_files')))
BC_ROWS = """'{"deals": 1, "messages": 2, "links": 2, "files": 1}'::jsonb"""
NO_ROWS = """'{"deals": 0, "messages": 0, "links": 0, "files": 0}'::jsonb"""
NF = "'{\"not_found\": true}'::jsonb"
NE = "'{\"not_entitled\": true}'::jsonb"
NOT_ACTIVE = "a ->> 'error' = 'computer_not_active'"
READS = (
    "  -- C1 to C3: the old computer's deal and messages, read directly; the key stays in the answer\n"
    "  a := pg_temp.list_m('AG', 'DA');\n"
    + P('C_list_flag', "a -> 'messages_hidden' = 'false'::jsonb", "a -> 'messages_hidden'")
    + P('C_list_rows', "pg_temp.lbl(a) = '[\"MA1\", \"MA3R\", \"TA2\"]'::jsonb", "coalesce(pg_temp.lbl(a), a)")
    + P('C_list_labels_files', "EXISTS (SELECT 1 FROM jsonb_array_elements(a -> 'messages') e WHERE e ->> 'message_id' = pg_temp.s('MA3R') AND e ->> 'review_state' = 'needs_review')"
        " AND EXISTS (SELECT 1 FROM jsonb_array_elements(a -> 'messages') e WHERE e ->> 'message_id' = pg_temp.s('MA1') AND e #>> '{files,0,filename}' = 'File of MA1.pdf')", "left(a ->> 'messages', 300)")
    + P('C_list_other_deals', "pg_temp.lbl(pg_temp.list_m('AG', 'DA2')) = '[\"MX\"]'::jsonb AND pg_temp.lbl(pg_temp.list_m('AG', 'DN')) = '[\"MN\"]'::jsonb",
        "jsonb_build_array(pg_temp.lbl(pg_temp.list_m('AG', 'DA2')), pg_temp.lbl(pg_temp.list_m('AG', 'DN')))")
    + "  a := pg_temp.get_m('AG', 'MA1');\n"
    + P('C_get_body', "a #>> '{message,body_text}' = 'Body of MA1.' AND a #>> '{message,deals,0,deal_id}' = pg_temp.s('DA') AND a #>> '{files,0,filename}' = 'File of MA1.pdf'", "left(a::text, 300)")
    + "  -- C4: the same through the web pages' functions and through the AI connection\n"
    + "  a := pg_temp.as_user('AG', format('SELECT public.web_list_deal_messages(%L, NULL, NULL, 50, NULL)', pg_temp.s('DA')));\n"
    + P('C_web_list', "a -> 'ok' = 'true'::jsonb AND a #> '{result,messages_hidden}' = 'false'::jsonb AND pg_temp.lbl(a -> 'result') = '[\"MA1\", \"MA3R\", \"TA2\"]'::jsonb",
        "jsonb_build_object('flag', a #> '{result,messages_hidden}', 'rows', pg_temp.lbl(a -> 'result'), 'error', a -> 'error')")
    + "  a := pg_temp.as_user('AG', format('SELECT public.web_get_message(%L, NULL)', pg_temp.s('TA2')));\n"
    + P('C_web_get', "a #>> '{result,message,body_text}' = 'Body of TA2.'", "left(a::text, 300)")
    + "  a := pg_temp.tool('mcp_list_deal_messages', 'K', format('%L, NULL, NULL, 50, NULL', pg_temp.s('DA')));\n"
    + P('C_ai_list', "a -> 'ok' = 'true'::jsonb AND pg_temp.lbl(a -> 'result') = '[\"MA1\", \"MA3R\", \"TA2\"]'::jsonb", "coalesce(pg_temp.lbl(a -> 'result'), a)")
    + "  a := pg_temp.tool('mcp_get_message', 'K', format('%L, 1', pg_temp.s('MA1')));\n"
    + P('C_ai_get', "a #>> '{result,message,body_text}' = 'Body of MA1.'", "left(a::text, 300)")
    + "  -- C6: the other person, whose first computer had the same id\n"
    + P('C_owner_list', f"pg_temp.list_m('AG', 'DB') = {NF} AND pg_temp.list_m('BC', 'DA') = {NF}", "jsonb_build_array(pg_temp.list_m('AG', 'DB'), pg_temp.list_m('BC', 'DA'))")
    + P('C_owner_get', f"pg_temp.get_m('AG', 'MB1') = {NF} AND pg_temp.get_m('BC', 'MA1') = {NF}", "jsonb_build_array(pg_temp.get_m('AG', 'MB1'), pg_temp.get_m('BC', 'MA1'))")
    + P('C_owner_own', "pg_temp.lbl(pg_temp.list_m('BC', 'DB')) = '[\"MB1\", \"TB2\"]'::jsonb AND pg_temp.get_m('BC', 'MB1') #>> '{message,body_text}' = 'Body of MB1.'", "pg_temp.list_m('BC', 'DB')")
    + "  -- C6b: the second barrier alone, without any function: the readers' role sees no row of the other person\n"
    + P('C_row_security', f"pg_temp.rows_of('BC', NULL) = {BC_ROWS} AND pg_temp.rows_of('BC', 'AG') = {NO_ROWS} AND pg_temp.rows_of('AG', 'AG') = pg_temp.rows_of('AG', NULL)",
        "jsonb_build_object('exist', pg_temp.rows_of('BC', NULL), 'seen', pg_temp.rows_of('BC', 'AG'), 'own_seen', pg_temp.rows_of('AG', 'AG'))")
    + P('C_reader_bound', READER_BOUND, "(SELECT string_agg(p.proname::text || ' runs as ' || pg_catalog.pg_get_userbyid(p.proowner)::text, ', ') || '; skips row security: ' || (SELECT r.rolbypassrls::text FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader')"
        f" FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname::text IN ('{LIST}', '{GET}'))")
    + "  res := res || jsonb_build_object('_cross', pg_temp.cross_read());\n"
    + "  -- C11: what stays unread\n"
    + P('C_removed_deal', f"pg_temp.list_m('AG', 'DR') = {NF} AND pg_temp.get_m('AG', 'MR') = {NF}", "jsonb_build_array(pg_temp.list_m('AG', 'DR'), pg_temp.get_m('AG', 'MR'))")
    + P('C_removed_link', f"NOT coalesce(pg_temp.lbl(pg_temp.list_m('AG', 'DA')) ?| ARRAY['MX', 'MT'], true) AND pg_temp.get_m('AG', 'MT') = {NF}"
        " AND pg_temp.get_m('AG', 'MX') #> '{message,deals}' = jsonb_build_array(jsonb_build_object('deal_id', pg_temp.s('DA2'), 'review_state', 'linked', 'hidden_from_export', false))",
        "jsonb_build_array(pg_temp.lbl(pg_temp.list_m('AG', 'DA')), pg_temp.get_m('AG', 'MT'), pg_temp.get_m('AG', 'MX') #> '{message,deals}')")
    + "  a := pg_temp.after_change('off');\n"
    + P('C_off', f"a -> 'list' = {NE} AND a -> 'get' = {NE}", "a")
    + "  a := pg_temp.after_change('no_licence');\n"
    + P('C_no_licence', f"a ->> 'did' = 'revoked' AND a -> 'list' = {NE} AND a -> 'get' = {NE}", "a")
    + "  -- C12: no computer chosen yet; and the one-computer rule off\n"
    + "  a := pg_temp.after_change('no_computer');\n"
    + P('C_no_computer', "a -> 'rows' = '[\"MA1\", \"MA3R\", \"TA2\"]'::jsonb AND a -> 'flag' = 'false'::jsonb AND a ->> 'body' = 'Body of MA1.'", "a")
    + "  a := pg_temp.after_change('rule_off');\n"
    + P('C_rule_off', "a -> 'rows' = '[\"MA1\", \"MA3R\", \"TA2\"]'::jsonb AND a -> 'flag' = 'false'::jsonb AND a ->> 'body' = 'Body of MA1.'", "a")
)
SCRUBS = (
    "  -- C7: the erase job's per-person step changes no row, whatever the switches say\n"
    + ''.join(f"  a := pg_temp.scrubbed({sw}, {act});\n" + P(f'C_scrub_{n}', f"a -> 'same' = 'true'::jsonb AND a -> 'answers' = jsonb_build_array({SCRUB_ANSWER})", "a")
              for n, sw, act in (('rule_on', 'true', 'true'), ('rule_off', 'false', 'true'), ('no_computer', 'true', 'false')))
    + "  a := jsonb_build_array(pg_temp.as_user('AG', format('SELECT public.cloud_blob_erase_scrub(NULL::uuid, %L::uuid, false, 1000)', pg_temp.s('AG'))),\n"
      "         pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.cloud_blob_erase_scrub(NULL::uuid, NULL::uuid, false, 1000)', 'service_role')),\n"
      "         pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.cloud_blob_erase_scrub(NULL::uuid, %L::uuid, false, 1001)', pg_temp.s('AG')), 'service_role')));\n"
    + P('C_scrub_refuses', "a ->> 0 LIKE 'ERR 42501%' AND a ->> 1 LIKE 'ERR 22023%' AND a ->> 2 LIKE 'ERR 22023%'", "a")
)
FREEZE = (
    "  -- C10: the old computer still cannot save, and nothing on its deals can be changed from elsewhere\n"
    "  a := pg_temp.up_deal('AG', 'IA', 'DA');\n" + P('C_freeze_deal', NOT_ACTIVE, 'a')
    + "  a := pg_temp.up_msgs('AG', 'IA', 'DA', ARRAY['MA1']);\n" + P('C_freeze_messages', NOT_ACTIVE, 'a')
    + "  a := pg_temp.tomb('AG', 'IA', 'MA1', 'DA');\n" + P('C_freeze_remove', NOT_ACTIVE, 'a')
    + "  a := pg_temp.as_user('AG', format('SELECT public.cloud_confirm_blob(%L::uuid, %L::uuid, %L::uuid)', pg_temp.s('AG'), pg_temp.s('IA'), pg_temp.s('BMA1')));\n"
    + P('C_freeze_file', NOT_ACTIVE, 'a')
    + "  a := pg_temp.tool('mcp_add_todo', 'K', format('%L, %L, NULL, NULL, NULL', pg_temp.s('DA'), 'Fixture todo'));\n" + P('C_freeze_ai_todo', NOT_ACTIVE, 'a')
    + "  a := pg_temp.up_msgs('AG', 'IB', 'DA', ARRAY['MA1']);\n" + P('C_new_computer_other_deal', "a ->> 'error' = 'not_found'", 'a')
)
GRANTS = (
    "  -- C5: which functions still name the active computer; who may execute the three\n"
    + P('C_names_active', M.NAMES_ROW[1], M.NAMES_SQL)
    + P('C_grants', ' AND '.join(f"has_function_privilege('{role}', '{M.SIG[fn]}'::regprocedure, 'EXECUTE') = {'true' if M.GRANTEE[fn] == role else 'false'}"
                                 for fn in M.REPLACED for role in M.API),
        "(SELECT jsonb_object_agg(y.key, y.value -> 'execute') FROM jsonb_each(pg_temp.state(NULL, NULL) -> 'fns') y)")
)
JOB = (
    "  -- C8: a whole live run, then another one a day later: the old computer's rows stay; what was removed goes (C9)\n"
    "  s0 := pg_temp.snap('AG', true) || pg_temp.snap('BC', true);\n"
    "  a := pg_temp.job();\n"
    + P('C_job_ran', "a -> 'run' = 'true'::jsonb AND a -> 'listed' = '[\"AG\", \"BC\"]'::jsonb", 'a')
    + "  n := (SELECT count(*) FROM public.cloud_messages m WHERE m.id = pg_temp.f('MT') AND m.removed_at IS NOT NULL);\n"
    "  PERFORM pg_temp.day_passes();\n"
    "  a := pg_temp.job();\n"
    "  s1 := pg_temp.snap('AG', true) || pg_temp.snap('BC', true);\n"
    + P('C_job_keeps', "a -> 'run' = 'true'::jsonb AND s0 = s1 AND pg_temp.lbl(pg_temp.list_m('AG', 'DA')) = '[\"MA1\", \"MA3R\", \"TA2\"]'::jsonb", "jsonb_build_object('before', s0, 'after', s1, 'rows', pg_temp.lbl(pg_temp.list_m('AG', 'DA')), 'job', a)")
    + P('C_job_erases_message', "n = 1 AND NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('MT'))",
        "jsonb_build_object('removed_before', n, 'still_there', EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('MT')))")
    + "  a := pg_temp.as_user('AG', format('SELECT public.set_my_cloud_files(%L::uuid, %L::uuid, false)', pg_temp.s('AG'), pg_temp.s('IB')));\n"
    "  n := (SELECT count(*) FROM public.cloud_message_files y WHERE y.id = pg_temp.f('FMA1') AND y.removed_at IS NOT NULL);\n"
    "  PERFORM pg_temp.day_passes();\n"
    "  b := pg_temp.job();\n"
    + P('C_job_erases_file', "a ->> 'removed' = '1' AND n = 1 AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files y WHERE y.id = pg_temp.f('FMA1'))"
        " AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = pg_temp.f('MA1') AND m.removed_at IS NULL)",
        "jsonb_build_object('still_there', EXISTS (SELECT 1 FROM public.cloud_message_files y WHERE y.id = pg_temp.f('FMA1')), 'off', a, 'removed_before', n)")
    + "  -- \"Delete them\" (the old computer's copy), then its deals deleted for good: every message of that computer goes, MN stays\n"
    "  a := pg_temp.as_user('AG', format('SELECT public.cloud_delete_install(%L::uuid, %L::uuid)', pg_temp.s('AG'), pg_temp.s('IA')));\n"
    "  b := (SELECT jsonb_agg(pg_temp.as_user('AG', format('SELECT public.cloud_purge_deal_now(%L::uuid, %L::uuid)', pg_temp.s('AG'), pg_temp.s(x))) ->> 'status') FROM unnest(ARRAY['DA', 'DA2', 'DR']) x);\n"
    + P('C_delete_copy', "a ->> 'deleted_deals' = '2' AND b = '[\"purged\", \"purged\", \"purged\"]'::jsonb AND (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('AG')) = 1"
        " AND pg_temp.lbl(pg_temp.list_m('AG', 'DN')) = '[\"MN\"]'::jsonb", "jsonb_build_array(a, b)")
)
UNDO = (
    "  -- the committed bodies put back, then: a second run refuses; C13: the rollback refuses while a live run is on record\n"
    "  t := pg_temp.run(@FNS@);\n"
    "  t := pg_temp.run(@COMMITTED@);\n"
    + P('C_rerun_refused', f"t LIKE 'ERR P0001 MIGRATION {V} REFUSED%'", "t")
    + "  t := pg_temp.with_run(@RB@, 'live', '{}'::jsonb, true);\n"
    + P('C_rb_refuses_live', f"t LIKE 'ERR P0001 ROLLBACK {V} REFUSED%has run live%'", "t")
    + "  t := pg_temp.with_run(@RB@, 'dry_run', '{}'::jsonb, false);\n"
    + P('C_rb_runs', "t = 'ok' AND pg_temp.list_m('AG', 'DA') -> 'messages_hidden' = 'true'::jsonb AND "
        + ' AND '.join(f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = '{M.SIG[fn]}'::regprocedure) = '{M.OLD_MD5[fn]}'" for fn in M.REPLACED), "t")
)
START = (
    "  -- the migration refuses when an erase run has already scrubbed rows; then it runs (as committed, or with this unit's change)\n"
    "  t := pg_temp.with_run(@MIG@, 'live', '{\"rows_scrubbed\": 3}'::jsonb, true);\n"
    + P('C_pre_refuses_scrubbed', f"t LIKE 'ERR P0001 MIGRATION {V} REFUSED%already scrubbed%'", "t")
    + "  applied := pg_temp.run(@MIG@);\n"
    + P('T_applied', "applied = 'ok'", 'applied')
    + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
    + "  res := res || jsonb_build_object('_state', pg_temp.state(@MIG@, @RB@));\n"
)
CHECK_BODY = {'reads': START + GRANTS + READS + SCRUBS + FREEZE + UNDO + "  RETURN res;\n", 'job': START + JOB + "  RETURN res;\n"}


def check_names(kind=None):
    kinds = [kind] if kind else list(CHECK_BODY)
    return list(dict.fromkeys(n for k in kinds for n in re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", CHECK_BODY[k])))


# ------------------------------------------------------------------------------------------------ mutations
OWN_LIST = [" AND d.owner_user_id = v_uid /*OWN:lm_deal*/", "         AND l.owner_user_id = v_uid /*OWN:lm_link*/\n", "         AND x.owner_user_id = v_uid /*OWN:lm_msg*/\n",
            "\n                     AND y.owner_user_id = v_uid /*OWN:lm_files*/"]
OWN_GET = ["             AND x.owner_user_id = v_uid /*OWN:gm_msg*/\n", "             AND l.owner_user_id = v_uid /*OWN:gm_link*/\n", "             AND d.owner_user_id = v_uid /*OWN:gm_deal*/\n",
           " AND x.owner_user_id = v_uid /*OWN:gm_row*/", "\n             AND y.owner_user_id = v_uid /*OWN:gm_files*/"]
ENT_LINES = lambda k: [f"     OR (v_st -> 'licensed') IS DISTINCT FROM to_jsonb(true)\n", "     OR (v_st -> 'settings' -> 'enabled') IS DISTINCT FROM to_jsonb(true)\n",
                       f"     OR (v_st -> 'entitled') IS DISTINCT FROM to_jsonb(true)                                   /*ENT:notice:{k}*/\n"]


def drop(stmt, parts, what):
    for i, p in enumerate(parts):
        stmt = edit(stmt, p, '', f'{what} {i}')
    return stmt


def as_reader(stmt):
    return M.AS_READER + stmt + M.END_READER


_f, WEB_LIST = M.last_statement('web_list_deal_messages')
_f, INACTIVE = M.last_statement('_cloud_install_inactive')
_f, CLAIM = M.last_statement('cloud_blob_erase_claim')
_f, UPLOAD = M.last_statement('cloud_upsert_messages')
CLAIM_MD5 = M.md5(M.prosrc(CLAIM))     # 20270103100000 (BACKLOG-4275): the claim that also trims
JOB_MAX_REMOVED = 2000
# the job call only, before its first claim: the claim is the one its mutations are built from, and it finds little to do
# beyond the fixture (README, "Before sending file 5")
JOB_PREFLIGHT = f"""DO $job4294p2$
DECLARE v_msgs bigint; v_links bigint; v_files bigint; v_body text;
BEGIN
  v_body := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.cloud_blob_erase_claim(boolean,integer,integer)'));
  PERFORM pg_temp.fx_check('the erase claim is the one this file was written on', v_body = '{CLAIM_MD5}', v_body);
  v_msgs := (SELECT count(*) FROM public.cloud_messages x WHERE x.removed_at < now() - interval '24 hours');
  v_links := (SELECT count(*) FROM public.cloud_message_links x WHERE x.removed_at < now() - interval '24 hours');
  v_files := (SELECT count(*) FROM public.cloud_message_files x WHERE x.removed_at < now() - interval '24 hours');
  PERFORM pg_temp.fx_check('at most {JOB_MAX_REMOVED} old removed rows of a kind', greatest(v_msgs, v_links, v_files) <= {JOB_MAX_REMOVED}, format('messages %s, links %s, files %s', v_msgs, v_links, v_files));
  PERFORM pg_temp.fx_check('nobody else has a stored file or is over a limit',
    NOT EXISTS (SELECT 1 FROM public.cloud_blobs x WHERE x.uploaded_at IS NOT NULL AND x.purge_requested_at IS NULL AND x.owner_user_id NOT IN (pg_temp.f('AG'), pg_temp.f('BC')))
    AND NOT EXISTS (SELECT 1 FROM public.cloud_autosave_settings x WHERE x.files_over_since IS NOT NULL), NULL);
END
$job4294p2$;
"""
_WEB_READ = "                                                coalesce(p_limit, 20), v_key, v_id, false);               /*WEB:files*/\n"
_NO = "    RETURN jsonb_build_object('state', 'not_applicable', 'scrubbed', 0, 'more', false);\n"
OLD_SCRUB = M.OLD[SCRUB]


# the two barriers of owner isolation, taken away one at a time and together. ALTER ROLE is undone with the unit; it takes no table
# lock, and other sessions never see it (backlog-4244's harness did the same on this database). The readers are created again after
# it, so that their statements are planned under it.
NO_ROW_SECURITY = "ALTER ROLE mcp_reader BYPASSRLS;\n"


@functools.lru_cache(maxsize=None)
def mutations():
    """name -> (call, statements on top of the committed migration, {check that must go red: a piece of the FAIL text that shows it
    went red for the named reason}, [checks that must stay green]). Every edit matches once.
    A mutation of the migration's or the rollback's own text is given as {'mig': ...} or {'rb': ...}."""
    L = lambda *skip: as_reader(M.reader(LIST, ('declare', 'vars') + skip))
    G = lambda *skip: as_reader(M.reader(GET, ('declare', 'vars') + skip))
    n = lambda fn, parts, what: as_reader(drop(M.NEW[fn], parts, what))
    live_only = edit(OLD_SCRUB, "  IF p_dry_run THEN\n    SELECT count(*) INTO v_nf", "  IF p_dry_run THEN\n" + _NO + "    SELECT count(*) INTO v_nf", 'live only')
    files_only = edit(OLD_SCRUB, "  IF v_nf < p_limit THEN\n", "  IF false THEN\n", 'files only')
    no_computer = edit(OLD_SCRUB, "  IF NOT v_on OR v_active IS NULL THEN", "  IF NOT v_on THEN", 'no computer arm')
    switch_arm = edit(OLD_SCRUB, "  IF NOT v_on OR v_active IS NULL THEN", "  IF v_on THEN", 'switch arm')
    old_list = lambda *keep: as_reader(M.reader(LIST, [x for x, _, _ in M.EDITS[LIST] if x not in keep]))
    EMPTY, ROWS, GONE = '"rows": []', '"rows": ["MA1", "MA3R", "TA2"]', 'not_found'
    hidden = {'C_list_rows': 'FAIL: []', 'C_web_list': EMPTY, 'C_ai_list': 'FAIL: []', 'C_names_active': LIST}
    unread = {'C_get_body': GONE, 'C_web_get': GONE, 'C_ai_get': GONE}
    lifted = {'C_freeze_deal': '"status": "unchanged"', 'C_freeze_messages': '"status": "unchanged"', 'C_freeze_remove': '"status": "removed"', 'C_freeze_ai_todo': '"ok": true',
              # the next refusal answers instead: uploads are closed. The computer rule is what answered before; the file is refused either way
              'C_freeze_file': '"feature_off"'}
    held = ['C_owner_list', 'C_owner_get', 'C_owner_own']
    return {
        # un-hidden in one place and not in another; only the flag changed; the key gone
        'M_flag_only': ('s0', old_list('flag'), {**hidden, 'C_no_computer': EMPTY}, []),
        'M_list_deal_filter': ('c1', L('deal', 'hidden', 'row_deal'), {**hidden, 'C_list_labels_files': 'FAIL: []', 'C_list_other_deals': '[[], ["MN"]]', 'C_owner_own': '"returned": 0'}, []),
        'M_list_message_filter': ('c1', L('row_message'), hidden, []),
        'M_flag_still_true': ('c1', L('deal', 'hidden', 'flag'), {'C_list_flag': 'FAIL: true', 'C_web_list': '"flag": true'}, ['C_list_rows']),
        'M_flag_key_dropped': ('c1', as_reader(edit(M.NEW[LIST], M.EDITS[LIST][-1][2], '', 'key')),
                               {'C_list_flag': 'FAIL: -', 'C_web_list': '"flag": null', 'C_rule_off': '"flag": null', 'C_no_computer': '"flag": null'}, ['C_list_rows']),
        'M_get_not_fixed': ('c1', as_reader(M.OLD[GET]), {**unread, 'C_names_active': GET}, ['C_list_rows']),
        'M_get_deal_filter': ('c1', G('row_deal'), unread, ['C_list_rows']),
        'M_get_message_filter': ('c1', G('row_message'), unread, ['C_list_rows']),
        # hidden while no computer is chosen
        'M_hide_no_computer': ('c1', as_reader(edit(M.NEW[LIST], "         AND l.link_state IN ('linked', 'needs_review') /*STATE:lm*/\n",
                               "         AND l.link_state IN ('linked', 'needs_review') /*STATE:lm*/\n         AND jsonb_typeof(v_st -> 'active_install_id') = 'string'\n", 'null hide')),
                               {'C_no_computer': EMPTY, 'C_names_active': LIST}, ['C_list_rows']),
        'M_web_filter': ('c1', edit(WEB_LIST, _WEB_READ, _WEB_READ + "      IF public._cloud_install_inactive(v_uid, (SELECT d.source_install_id FROM public.cloud_deals d WHERE d.id = lower(p_deal_id)::uuid)) THEN\n"
                         "        v_res := jsonb_set(v_res, '{messages}', '[]'::jsonb);\n      END IF;\n", 'web'), {'C_web_list': EMPTY}, ['C_list_rows', 'C_ai_list']),
        # THE DANGEROUS ONE: an owner condition lost together with the computer conditions. Two barriers keep people apart: the
        # reader's own conditions, and row security on the role it runs as. Each is taken away alone (the other must hold), then both.
        'M_owner_list': ('c2', n(LIST, OWN_LIST, 'owner list'), {}, held + ['C_row_security', 'C_reader_bound']),
        'M_owner_get': ('c2', n(GET, OWN_GET, 'owner get'), {}, held + ['C_row_security', 'C_reader_bound']),
        'M_no_row_security': ('c2', NO_ROW_SECURITY + as_reader(M.NEW[LIST] + M.NEW[GET]),
                              {'C_row_security': '"seen": {"deals": 1, "files": 1, "links": 2, "messages": 2}', 'C_reader_bound': 'skips row security: true'}, held),
        'M_owner_list_both': ('c2', NO_ROW_SECURITY + n(LIST, OWN_LIST, 'owner list'), {'C_owner_list': '"returned": 2', 'C_row_security': '"seen": {"deals": 1'}, ['C_owner_get']),
        'M_owner_list_deal_both': ('c2', NO_ROW_SECURITY + n(LIST, OWN_LIST[:1], 'owner list deal'), {'C_owner_list': '"returned": 0', 'C_row_security': '"seen": {"deals": 1'}, ['C_owner_get']),
        'M_owner_get_both': ('c2', NO_ROW_SECURITY + n(GET, OWN_GET, 'owner get'), {'C_owner_get': '"keepr.get_message"', 'C_row_security': '"seen": {"deals": 1'}, ['C_owner_list']),
        # the reader created by the database owner instead of its own role: row security would not bind it
        'M_reader_owned_by_postgres': ('c2', as_reader("DROP FUNCTION public._mcp_r_list_deal_messages(uuid, text, boolean, integer, timestamptz, uuid, boolean);\n") + M.NEW[LIST],
                                       {'C_reader_bound': LIST + ' runs as postgres', 'C_web_list': '"error": "error"'}, ['C_owner_list', 'C_row_security']),
        'M_removed_deal_list': ('c2', n(LIST, [" AND d.removed_at IS NULL /*LIVE:lm_deal*/"], 'removed deal'), {'C_removed_deal': '"keepr.list_deal_messages"'}, []),
        'M_removed_deal_get': ('c2', n(GET, ["             AND d.removed_at IS NULL /*LIVE:gm_deal*/\n"], 'removed deal get'), {'C_removed_deal': '"keepr.get_message"'}, []),
        'M_removed_link_list': ('c2', n(LIST, ["         AND l.removed_at IS NULL /*LIVE:lm_link*/\n"], 'removed link'),
                                {'C_removed_link': '["MA1", "MA3R", "MX", "TA2"]', 'C_list_rows': '["MA1", "MA3R", "MX", "TA2"]'}, []),
        'M_removed_link_get': ('c2', n(GET, ["             AND l.removed_at IS NULL /*LIVE:gm_link*/\n"], 'removed link get'), {'C_removed_link': '"hidden_from_export": false}, {"deal_id"'}, []),
        'M_not_entitled_list': ('c2', n(LIST, ENT_LINES('list'), 'entitled list'), {'C_off': ROWS, 'C_no_licence': ROWS}, []),
        'M_not_entitled_get': ('c2', n(GET, ENT_LINES('get'), 'entitled get'), {'C_off': '"body": "Body of MA1."', 'C_no_licence': '"body": "Body of MA1."'}, []),
        # the erase step: the old body, and bodies that still erase on one branch
        'M_scrub_old': ('c3', OLD_SCRUB, {'C_job_keeps': EMPTY}, []),
        'M_scrub_old_direct': ('c4', OLD_SCRUB, {'C_scrub_rule_on': '"same": false', 'C_names_active': SCRUB}, []),
        'M_scrub_live_only': ('c4', live_only, {'C_scrub_rule_on': '"same": false, "answers": [{"more": false, "state": "not_applicable"'}, []),
        'M_scrub_files_only': ('c4', files_only, {'C_scrub_rule_on': '"files": 1, "state": "scrubbed", "fenced": 1, "messages": 0'}, []),
        'M_scrub_when_rule_off': ('c4', switch_arm, {'C_scrub_rule_off': '"same": false'}, ['C_scrub_rule_on']),
        'M_scrub_when_no_computer': ('c4', no_computer, {'C_scrub_no_computer': '"same": false'}, []),
        'M_scrub_no_caller_check': ('c4', edit(M.NEW[SCRUB], M.SCRUB_CALLER, '', 'caller') + "GRANT EXECUTE ON FUNCTION public.cloud_blob_erase_scrub(uuid, uuid, boolean, integer) TO authenticated;\n",
                                    {'C_scrub_refuses': '[{"more": false, "state": "not_applicable"', 'C_grants': '"cloud_blob_erase_scrub": ["authenticated", "service_role"]'}, []),
        # granted by the owner: a GRANT by postgres, who holds no grant option and does not inherit mcp_reader, is a warning and grants nothing
        'M_reader_callable': ('c4', as_reader("GRANT EXECUTE ON FUNCTION public._mcp_r_get_message(uuid, integer, boolean) TO authenticated;\n"), {'C_grants': '"_mcp_r_get_message": ["authenticated"]'}, []),
        # the freeze lifted: by the rule's function, by the switch
        'M_freeze_lifted': ('c4', edit(INACTIVE, "  RETURN coalesce(", "  RETURN false AND coalesce(", 'freeze'), lifted, []),
        'M_rule_turned_off': ('c4', "UPDATE public.cloud_release_switches SET one_computer = false WHERE id;\n", lifted, []),
        'M_new_computer_writes': ('c4', edit(UPLOAD, "     AND d.source_install_id = p_source_install_id                                           /*INSTALL:messages*/\n", '', 'install'),
                                  {'C_new_computer_other_deal': '"status": "applied"'}, []),
        # the job no longer erases what was removed for another reason
        'M_job_keeps_messages': ('c3', edit(CLAIM, "    DELETE FROM public.cloud_messages m WHERE m.id = ANY (v_msg) AND m.removed_at < v_cut;   /*HARD:messages_recheck*/\n", "    PERFORM 1;\n", 'claim messages'),
                                 {'C_job_erases_message': '"still_there": true'}, ['C_job_keeps']),
        'M_job_keeps_files': ('c3', edit(CLAIM, "      DELETE FROM public.cloud_message_files f WHERE f.id = ANY (r.ids) AND f.removed_at < v_cut;\n", "      PERFORM 1;\n", 'claim files'),
                              {'C_job_erases_file': '"still_there": true'}, ['C_job_keeps']),
        'M_pre_scrubbed_ignored': ('c4', {'mig': M.migration(edit(M.PRE, M.PRE_SCRUBBED, '', 'pre scrubbed'))}, {'C_pre_refuses_scrubbed': 'FAIL: ok'}, []),
        'M_rb_live_ignored': ('c4', {'rb': M.rollback(edit(M.RB_PRE, M.RB_LIVE, '', 'rb live'))}, {'C_rb_refuses_live': 'FAIL: ok'}, []),
    }


# ------------------------------------------------------------------------------------------------ what a unit must find installed
def expected_state(extra=''):
    return copy.deepcopy(_expected_state(json.dumps(extra)))


@functools.lru_cache(maxsize=None)
def _expected_state(key):
    """the _state answer of a unit, from the texts: statement by statement, as the role that runs it. A GRANT or REVOKE by a role that
    does not own the function changes nothing (postgres has mcp_reader WITH INHERIT FALSE, 20261112170000:34)"""
    mig, rb, extra = M.MIGRATION, M.ROLLBACK, json.loads(key)
    if isinstance(extra, dict):
        mig, rb, extra = extra.get('mig', mig), extra.get('rb', rb), ''
    fns = {}
    for fn in STATE_FNS:
        text = M.NEW[fn] if fn in M.NEW else M.last_statement(fn)[1]
        roles = [r.strip() for g in re.findall(r'(?m)^GRANT EXECUTE ON FUNCTION [^;]* TO ([\w, ]+);$', text) for r in g.split(',')]
        fns[fn] = {'md5': M.md5(M.prosrc(text)), 'owner': M.OWNER.get(fn, 'postgres'), 'execute': sorted(set(roles) & set(M.API))}
    out = {'one_computer': True, 'reader_skips_row_security': False}
    role = 'postgres'
    more = M.statements(extra) if extra else []
    for s in more:
        m = re.match(r'(CREATE OR REPLACE|DROP) FUNCTION public\.(\w+)\(', s)
        g = re.match(r'(GRANT EXECUTE|REVOKE ALL) ON FUNCTION public\.(\w+)\(.*\) (?:TO|FROM) ([\w, ]+);$', s)
        if s.startswith('SET ROLE '):
            role = s[9:-1]
        elif s == 'RESET ROLE;':
            role = 'postgres'
        elif m and m.group(1) == 'DROP':
            assert fns.pop(m.group(2))['owner'] == role
        elif m:
            f = fns.setdefault(m.group(2), {'owner': role, 'execute': ['anon', 'authenticated', 'public', 'service_role']})
            assert f['owner'] == role, (m.group(2), 'replaced by', role)
            f['md5'] = M.md5(M.prosrc(s))
        elif g and fns[g.group(2)]['owner'] == role:
            named = {x.strip().lower() for x in g.group(3).split(',')} & set(M.API)
            f = fns[g.group(2)]
            f['execute'] = sorted(set(f['execute']) | named if g.group(1).startswith('GRANT') else set(f['execute']) - named)
        elif s == NO_ROW_SECURITY.strip():
            out['reader_skips_row_security'] = True
        elif s.startswith('UPDATE public.cloud_release_switches SET one_computer = false'):
            out['one_computer'] = False
        elif not re.match(r'(GRANT|REVOKE) ', s):
            raise SystemExit(f'expected_state: does not know {s[:80]!r}: STOP')
    line = lambda ss: M.md5('\n'.join(ss))
    return {'fns': fns, **out, 'migration_statements': line(M.statements(mig) + more), 'rollback_statements': line(M.statements(rb))}


# send order: s0 (the clean unit and one mutation), c1 and c2 (the readers), c4 (scrub, freeze, grants, rollback), c3 (the job)
CALLS = {'s0': ('reads', 'harness-4294p2-s0-structure.sql'), 'c1': ('reads', 'harness-4294p2-controls-1.sql'), 'c2': ('reads', 'harness-4294p2-controls-2.sql'),
         'c4': ('reads', 'harness-4294p2-controls-4.sql'), 'c3': ('job', 'harness-4294p2-controls-3-job.sql')}
TIMEOUT_S, TX_TIMEOUT_S, SKIP_AFTER_S = 25, 30, 20


def group(call):
    return [u for u, x in mutations().items() if x[0] == call]


def arr(stmts, tag):
    assert not any(tag in s for s in stmts), ('quote tag inside a statement', tag)
    return 'ARRAY[' + ', '.join(f'{tag}{s}{tag}' for s in stmts) + ']::text[]'


STORED = lambda k: f"(SELECT v FROM pg_temp.t_sql WHERE k = '{k}')"


def unit_fn(name, kind, extra='', mig='mig', rb='rb'):
    m = STORED(mig) + (' || ' + arr(M.statements(extra), '$m$') if extra else '')
    body = CHECK_BODY[kind].replace('@MIG@', m).replace('@COMMITTED@', STORED('mig')).replace('@FNS@', STORED('fns')).replace('@RB@', STORED(rb))
    return (f"CREATE FUNCTION pg_temp.u_{name.lower()}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; s0 text; s1 text; a jsonb; b jsonb; applied text; t text; n bigint;\n"
            "BEGIN\n" + body + "END $h$;\n")


def units_block(call, names):
    out = [f"DO $units{call}$\nDECLARE res jsonb := '{{}}'; um jsonb := '{{}}'; r jsonb; meta jsonb; t0 timestamptz;\nBEGIN",
           f"  meta := (SELECT jsonb_object_agg(x.k, x.v) FROM pg_temp.t_meta x) || jsonb_build_object('call', '{call}', 'migration_md5', '{M.MIG_MD5}', 'rollback_md5', '{M.md5(M.ROLLBACK)}');"]
    for u in names:
        out += ["  r := NULL;", "  t0 := clock_timestamp();",
                f"  IF pg_temp.ms(now(), t0) > {SKIP_AFTER_S * 1000} THEN r := to_jsonb('SKIPPED: the call had run {SKIP_AFTER_S} s'::text); ELSE", "  BEGIN",
                *([] if u == 'clean' else [f"    RAISE NOTICE 'MUTATION APPLIED {u}';"]),
                f"    r := pg_temp.u_{u.lower()}();", "    RAISE EXCEPTION 'undo-unit';",
                "  EXCEPTION WHEN OTHERS THEN",
                "    IF SQLERRM <> 'undo-unit' THEN r := to_jsonb('ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;", "  END;", "  END IF;",
                f"  um := um || jsonb_build_object('{u}', pg_temp.ms(t0, clock_timestamp()));",
                f"  res := res || jsonb_build_object('{u}', r);"]
    out += ["  meta := meta || jsonb_build_object('unit_ms', um, 'total_s', round(pg_temp.ms(now(), clock_timestamp()) / 1000, 3));",
            f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'units', res)::text;", f"END\n$units{call}$;\n"]
    return '\n'.join(out)


HEAD = edit(H1.HEAD.replace('supabase/tests/backlog-4276/gen_t1.py', f'{REL}/gen.py'), "SET LOCAL statement_timeout = '120s';\n",
            f"SET LOCAL statement_timeout = '{TIMEOUT_S}s';\nSET LOCAL transaction_timeout = '{TX_TIMEOUT_S}s';\n", 'timeout')


def harness_files():
    muts, out = mutations(), {}
    assert {x[0] for x in muts.values()} == set(CALLS), 'a mutation is in no call'
    for call, (kind, fname) in CALLS.items():
        rows = {'mig': M.MIGRATION, 'fns': M.replace_all(M.NEW), 'rb': M.ROLLBACK}
        fns = unit_fn('clean', kind)
        for u in group(call):
            extra = muts[u][1]
            if isinstance(extra, dict):
                (key, text), = extra.items()
                rows[f'{key}:{u}'] = text
                fns += unit_fn(u, kind, **{key: f'{key}:{u}'})
            else:
                fns += unit_fn(u, kind, extra)
        store = ',\n'.join(f"('{k}', {arr(M.statements(v), '$r$' if k.startswith('rb') else '$m$')})" for k, v in rows.items())
        out[f'{REL}/{fname}'] = (
            HEAD + f"-- BACKLOG-4294 phase 2 controls, call {call} (send order {', '.join(CALLS)}; stop unless s0 is OK). Per unit: migration {V}\n"
            f"-- (md5 {M.MIG_MD5}) as committed or with one named mutation, then the checks.\n"
            f"-- Units: {', '.join(['clean'] + group(call))}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/gen.py judge <saved answers> [s0]\n"
            + GUARD + HELPERS + "CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\nINSERT INTO pg_temp.t_sql (k, v) VALUES\n"
            + store + ";\n" + FIXTURE + (JOB_PREFLIGHT if kind == 'job' else '') + fns + units_block(call, ['clean'] + group(call)))
    return out
