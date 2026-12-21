"""BACKLOG-4271 PR-B: the rolled-back hosted-test calls (and the DW-4 two-session files) of supabase/tests/backlog-4271-sw.
Loaded by gen.py, which passes its own names as G. Every text here is generated; nothing is sent from this script.
"""
import hashlib
import re

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()

TAG = 'p4271sw'
RESULT = 'M4271SW_RESULT'


def guard(G, name):
    return f"""SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '3s';
DO $guard4271sw$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION '{name} refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '{G.TEST_MARKER}') THEN
    RAISE EXCEPTION '{name} refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
END
$guard4271sw$;
SET LOCAL statement_timeout = '25s';
"""


# --------------------------------------------------------------------------------------------- shared helpers (pg_temp)
LIB = r"""CREATE TEMP TABLE sw_fx (k text PRIMARY KEY, v uuid NOT NULL) ON COMMIT DROP;
CREATE FUNCTION pg_temp.put(p_k text, p_v uuid) RETURNS uuid LANGUAGE sql VOLATILE AS $h$
  INSERT INTO pg_temp.sw_fx (k, v) VALUES (p_k, p_v) ON CONFLICT (k) DO UPDATE SET v = excluded.v RETURNING v
$h$;
CREATE FUNCTION pg_temp.f(p_k text) RETURNS uuid LANGUAGE sql VOLATILE AS $h$ SELECT x.v FROM pg_temp.sw_fx x WHERE x.k = p_k $h$;
CREATE FUNCTION pg_temp.h(p_t text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$ SELECT encode(sha256(convert_to(p_t, 'UTF8')), 'hex') $h$;
CREATE FUNCTION pg_temp.j(p_t text) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $h$
BEGIN RETURN p_t::jsonb; EXCEPTION WHEN OTHERS THEN RETURN to_jsonb(p_t); END $h$;
CREATE FUNCTION pg_temp.clear_claims() RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
END $h$;
-- One SELECT as an API role with the user's claims, in its own subtransaction. Returns its single value as text, or
-- 'ERR <sqlstate> <message>'.
CREATE FUNCTION pg_temp.call_as(p_u uuid, p_q text, p_r text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE v_res jsonb;
BEGIN
  BEGIN
    PERFORM set_config('request.jwt.claims', json_build_object('sub', p_u, 'role', p_r)::text, true);
    PERFORM set_config('request.jwt.claim.sub', coalesce(p_u::text, ''), true);
    PERFORM set_config('request.jwt.claim.role', p_r, true);
    EXECUTE format('SET LOCAL ROLE %I', p_r);
    EXECUTE p_q INTO v_res;
    EXECUTE 'RESET ROLE';
    PERFORM pg_temp.clear_claims();
    RETURN coalesce(v_res::text, 'null');
  EXCEPTION WHEN OTHERS THEN
    EXECUTE 'RESET ROLE';
    PERFORM pg_temp.clear_claims();
    RETURN 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
END $h$;
-- a desktop row in the shape the desktop's projection sends (as backlog-4265's mrow); the seed and the times change the
-- content and the hash
CREATE FUNCTION pg_temp.sw_row(p_lid text, p_kind text, p_seed text, p_sent text, p_recv text) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $h$
  SELECT jsonb_build_object('local_id', p_lid, 'local_link_id', 'cm-' || p_lid,
    'content_hash', pg_temp.h('m:' || p_lid || ':' || p_seed || ':' || coalesce(p_sent, '-') || ':' || coalesce(p_recv, '-')),
    'channel_kind', p_kind, 'channel', CASE WHEN p_kind = 'text' THEN 'imessage' ELSE 'email' END, 'direction', 'inbound',
    'subject', CASE WHEN p_kind = 'email' THEN 'Subject ' || p_seed END, 'body_text', 'Body ' || p_lid || ' ' || p_seed,
    'participants', jsonb_build_object('from', 'sender@example.test', 'to', jsonb_build_array('me@example.test')),
    'thread_key', 'thr-' || p_lid, 'sent_at', p_sent, 'received_at', p_recv,
    'link_source', 'auto', 'link_confidence', 1, 'match_reason', NULL, 'linked_at', NULL, 'link_origin', 'link',
    'hidden_from_export', false, 'source_updated_at', NULL)
$h$;
-- a scope-writer row (deal-less, level 'all'); its time must lie inside the fixture's 30-day window
CREATE FUNCTION pg_temp.sw_srow(p_lid text, p_seed text, p_sent timestamptz) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $h$
  SELECT jsonb_build_object('local_id', p_lid, 'content_hash', pg_temp.h('s:' || p_lid || ':' || p_seed || ':' || p_sent::text),
    'channel_kind', 'email', 'channel', 'email', 'direction', 'inbound', 'subject', 'Scope ' || p_seed,
    'body_text', 'Scope body ' || p_lid || ' ' || p_seed,
    'participants', jsonb_build_object('from', 'sender@example.test', 'to', jsonb_build_array('me@example.test')),
    'thread_key', 'thr-' || p_lid, 'sent_at', p_sent::text, 'received_at', NULL)
$h$;
-- a link's label: <kind>:<local message id>@<deal key>
CREATE FUNCTION pg_temp.sw_label(p_link uuid) RETURNS text LANGUAGE sql VOLATILE AS $h$
  SELECT m.channel_kind || ':' || m.local_message_id || '@'
         || coalesce((SELECT x.k FROM pg_temp.sw_fx x WHERE x.v = l.cloud_deal_id AND x.k LIKE 'D_'), '?')
    FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
   WHERE l.id = p_link
$h$;
-- the real deal writer as the fixture owner A, on computer IA and deal p_deal; the answer with each cloud_id replaced by
-- its link label (ids differ between runs; labels do not); a failed call gives {"raw": <answer>}
CREATE FUNCTION pg_temp.sw_up(p_deal text, p_rows jsonb) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_a jsonb; v_e jsonb; v_out jsonb := '[]'; v_lbl text;
BEGIN
  v_a := pg_temp.j(pg_temp.call_as(pg_temp.f('A'), format('SELECT to_jsonb(public.cloud_upsert_messages(%L::uuid, %L::uuid, %L::uuid, %L::jsonb))',
           pg_temp.f('A'), pg_temp.f('IA'), pg_temp.f(p_deal), p_rows), 'authenticated'));
  IF jsonb_typeof(v_a) IS DISTINCT FROM 'object' OR v_a ->> 'ok' IS DISTINCT FROM 'true' THEN
    RETURN jsonb_build_object('raw', v_a);
  END IF;
  FOR v_e IN SELECT value FROM jsonb_array_elements(v_a -> 'results') LOOP
    IF v_e ? 'cloud_id' THEN
      v_lbl := pg_temp.sw_label((v_e ->> 'cloud_id')::uuid);
      PERFORM pg_temp.put('L:' || v_lbl, (v_e ->> 'cloud_id')::uuid);
      v_e := (v_e - 'cloud_id') || jsonb_build_object('link', v_lbl);
    END IF;
    v_out := v_out || jsonb_build_array(v_e);
  END LOOP;
  RETURN jsonb_build_object('ok', true, 'results', v_out);
END $h$;
-- cloud_tombstone('message') of one link, by its label
CREATE FUNCTION pg_temp.sw_tomb(p_lbl text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_a jsonb;
BEGIN
  v_a := pg_temp.j(pg_temp.call_as(pg_temp.f('A'), format('SELECT to_jsonb(public.cloud_tombstone(%L::uuid, %L::uuid, %L, %L::uuid[]))',
           pg_temp.f('A'), pg_temp.f('IA'), 'message', ARRAY[pg_temp.f('L:' || p_lbl)]), 'authenticated'));
  RETURN jsonb_build_object('tomb', p_lbl, 'ok', v_a -> 'ok',
    'statuses', (SELECT coalesce(jsonb_agg(e.value ->> 'status'), '[]') FROM jsonb_array_elements(
                   CASE WHEN jsonb_typeof(v_a -> 'results') = 'array' THEN v_a -> 'results' ELSE '[]'::jsonb END) e),
    'raw', CASE WHEN jsonb_typeof(v_a) IS DISTINCT FROM 'object' OR v_a ->> 'ok' IS DISTINCT FROM 'true' THEN v_a END);
END $h$;
-- the real scope writer as A on computer IA
CREATE FUNCTION pg_temp.sw_scope(p_rows jsonb) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.j(pg_temp.call_as(pg_temp.f('A'), format('SELECT to_jsonb(public.cloud_upsert_scope_messages(%L::uuid, %L::uuid, %L::jsonb))',
           pg_temp.f('A'), pg_temp.f('IA'), p_rows), 'authenticated'))
$h$;
-- every stored fact of A's messages and links (no ids; deals by key); sort_at is left out (the old writer has no column)
CREATE FUNCTION pg_temp.sw_snap() RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object(
    'messages', (SELECT coalesce(jsonb_agg(jsonb_build_array(m.channel_kind, m.local_message_id, m.channel, m.direction, m.subject,
                   m.body_text, m.body_truncated, m.participants, m.thread_key, m.sent_at, m.received_at, m.scope_reason, m.version,
                   m.origin, m.created_at, m.updated_at, m.removed_at) ORDER BY m.channel_kind, m.local_message_id), '[]'::jsonb)
                   FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A')),
    'links', (SELECT coalesce(jsonb_agg(jsonb_build_array(m.channel_kind, m.local_message_id, d.k, l.local_link_id, l.link_source,
                l.link_confidence, l.match_reason, l.linked_at, l.link_origin, l.link_state, l.hidden_from_export, l.content_hash,
                l.version, l.origin, l.source_updated_at, l.last_change_request_id, l.created_at, l.updated_at, l.removed_at)
                ORDER BY m.channel_kind, m.local_message_id, d.k), '[]'::jsonb)
                FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
                LEFT JOIN pg_temp.sw_fx d ON d.v = l.cloud_deal_id AND d.k LIKE 'D_'
               WHERE l.owner_user_id = pg_temp.f('A')))
$h$;
-- this transaction's row counters of the two tables (pg_stat_xact_user_tables; subtransactions included)
CREATE FUNCTION pg_temp.sw_cnt() RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object(
    'm_ins', pg_catalog.pg_stat_get_xact_tuples_inserted('public.cloud_messages'::regclass),
    'm_upd', pg_catalog.pg_stat_get_xact_tuples_updated('public.cloud_messages'::regclass),
    'l_ins', pg_catalog.pg_stat_get_xact_tuples_inserted('public.cloud_message_links'::regclass),
    'l_upd', pg_catalog.pg_stat_get_xact_tuples_updated('public.cloud_message_links'::regclass))
$h$;
CREATE FUNCTION pg_temp.sw_delta(p_a jsonb, p_b jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $h$
  SELECT jsonb_object_agg(k, (p_b ->> k)::bigint - (p_a ->> k)::bigint) FROM jsonb_object_keys(p_a) k
$h$;
-- the statuses of a list of answers, flattened: status[:reason[:field]] per row, tomb:<status> per tombstone
CREATE FUNCTION pg_temp.sw_flat(p_v jsonb) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $h$
DECLARE v_x jsonb; v_e jsonb; v_out jsonb := '[]';
BEGIN
  FOR v_x IN SELECT value FROM jsonb_array_elements(p_v) LOOP
    IF v_x ? 'tomb' THEN
      v_out := v_out || jsonb_build_array('tomb:' || coalesce(v_x -> 'statuses' ->> 0, 'none'));
    ELSIF v_x ->> 'ok' = 'true' THEN
      FOR v_e IN SELECT value FROM jsonb_array_elements(v_x -> 'results') LOOP
        v_out := v_out || jsonb_build_array(concat_ws(':', v_e ->> 'status', v_e ->> 'reason', v_e ->> 'field'));
      END LOOP;
    ELSE
      v_out := v_out || jsonb_build_array('call_failed:' || left(v_x::text, 160));
    END IF;
  END LOOP;
  RETURN v_out;
END $h$;
-- A's links whose sort key is NULL or differs from its message's key (prefix: local message id prefix)
-- plpgsql, not sql: these two name cloud_message_links.sort_at, which exists only after the migration copy runs (or
-- 20261220110000 commits); a sql body is resolved against the catalog at CREATE, a plpgsql body only when it runs
CREATE FUNCTION pg_temp.sw_keys(p_prefix text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  RETURN (SELECT jsonb_build_object(
    'links', count(*),
    'null', count(*) FILTER (WHERE l.sort_at IS NULL),
    'mismatch', count(*) FILTER (WHERE l.sort_at IS DISTINCT FROM coalesce(m.sent_at, m.received_at, m.created_at)))
    FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
   WHERE l.owner_user_id = pg_temp.f('A') AND m.local_message_id LIKE p_prefix || '%');
END $h$;
CREATE FUNCTION pg_temp.sw_sortat(p_lbl text) RETURNS timestamptz LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  RETURN (SELECT l.sort_at FROM public.cloud_message_links l WHERE l.id = pg_temp.f('L:' || p_lbl));
END $h$;
"""

# --------------------------------------------------------------------------------------------- fixture (real producers)
FIXTURE = r"""-- Owner A (invented), licensed through one invented organization on the team plan, Keepr Cloud on, two deals D1 and
-- D2 on computer IA. Real producers: assign_member_addon, set_my_cloud_autosave, cloud_upsert_deal. Set directly, for
-- this call only (rolled back), each named: cloud_release_switches (one row): messages_upload on, messages_all on,
-- one_computer off; A's cloud_autosave_settings: message_scope 'all', 30-day windows, scope_raised_at now() (the
-- scope writer's level; through the gate's own flag keepr.scope_setter).
CREATE FUNCTION pg_temp.sw_fixture() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_a uuid; v_o uuid; v_r jsonb; v_k text; v_run text;
BEGIN
  v_run := left(pg_temp.put('RUN', gen_random_uuid())::text, 8);
  v_a := pg_temp.put('A', gen_random_uuid());
  v_o := pg_temp.put('O', gen_random_uuid());
  PERFORM pg_temp.put('IA', gen_random_uuid());
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (v_a, '__TAG__-' || v_run || '@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000',
          '{"provider":"email"}', '{}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (v_a, '__TAG__-' || v_run || '@example.test', 'email', v_a::text, 'Fixture sw') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (v_o, 'Fixture sw', '__TAG__-' || v_run);
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
  VALUES (gen_random_uuid(), v_o, v_a, 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (v_o, (SELECT p.id FROM public.plans p WHERE p.tier = 'team' ORDER BY p.sort_order, p.name LIMIT 1), '{"cloud_autosave_assignable":{"enabled":true}}');
  SET LOCAL session_replication_role = origin;
  UPDATE public.cloud_release_switches SET one_computer = false, messages_upload = true, messages_all = true WHERE id;
  v_r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT to_jsonb(public.assign_member_addon(%L::uuid, %L::uuid, %L, true, NULL::timestamptz))',
           v_o, v_a, 'cloud_autosave'), 'service_role'));
  IF v_r ->> 'state' IS DISTINCT FROM 'assigned' THEN RAISE EXCEPTION 'FIXTURE assign failed: %', left(v_r::text, 300); END IF;
  v_r := pg_temp.j(pg_temp.call_as(v_a, format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, true, %L::integer, NULL::uuid))',
           v_a, public._cloud_autosave_current_notice_version()), 'authenticated'));
  IF v_r ->> 'success' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'FIXTURE enable failed: %', left(v_r::text, 300); END IF;
  PERFORM set_config('keepr.scope_setter', 'on', true);
  UPDATE public.cloud_autosave_settings x SET message_scope = 'all', scope_text_days = 30, scope_email_days = 30, scope_raised_at = now()
   WHERE x.user_id = v_a;
  PERFORM set_config('keepr.scope_setter', 'off', true);
  FOREACH v_k IN ARRAY ARRAY['D1', 'D2'] LOOP
    v_r := pg_temp.j(pg_temp.call_as(v_a, format('SELECT to_jsonb(public.cloud_upsert_deal(%L::uuid, %L::jsonb))', v_a,
             jsonb_build_object('source_install_id', pg_temp.f('IA'), 'local_id', '__TAG__-' || v_k, 'content_hash', pg_temp.h('d:' || v_k),
                                'property_address', 'Fixture ' || v_k || ' Street', 'status', 'active')), 'authenticated'));
    IF v_r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'FIXTURE deal % failed: %', v_k, left(v_r::text, 300); END IF;
    PERFORM pg_temp.put(v_k, (v_r -> 'results' -> 0 ->> 'cloud_id')::uuid);
  END LOOP;
  RETURN jsonb_build_object('deals', (SELECT count(*) FROM public.cloud_deals d WHERE d.owner_user_id = v_a),
                            'scope', (SELECT x.message_scope FROM public.cloud_autosave_settings x WHERE x.user_id = v_a),
                            'enabled', (SELECT x.enabled FROM public.cloud_autosave_settings x WHERE x.user_id = v_a));
END $h$;
""".replace('__TAG__', TAG)

# --------------------------------------------------------------------------------------------- DW-2: the eight cases
SCENARIO = r"""-- DW-2: one run of the eight cases through whatever deal writer is installed; answers and stored facts
CREATE FUNCTION pg_temp.sw_scenario() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v jsonb := '[]';
BEGIN
  -- 1 a key twice in one call (the first accepted row gives the insert), a refused row before an accepted one of the same
  --   key, and an unchanged duplicate carrying a stale base
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(
         pg_temp.sw_row('p_dup', 'email', 'a', '2026-01-01T10:00:00Z', NULL),
         pg_temp.sw_row('p_dup', 'email', 'b', '2026-01-01T11:00:00Z', NULL),
         pg_temp.sw_row('p_dupr', 'email', 'a', NULL, NULL) || '{"sent_at": "not-a-date"}'::jsonb,
         pg_temp.sw_row('p_dupr', 'email', 'b', '2026-01-02T10:00:00Z', NULL),
         pg_temp.sw_row('p_dupb', 'email', 'a', '2026-01-03T10:00:00Z', NULL),
         pg_temp.sw_row('p_dupb', 'email', 'a', '2026-01-03T10:00:00Z', NULL) || '{"base_version": 7}'::jsonb)));
  -- 2 two deals: the same messages on D1, then on D2, then one of them on D2 with a new time
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(
         pg_temp.sw_row('p_two', 'email', 'a', '2026-01-04T10:00:00Z', NULL),
         pg_temp.sw_row('p_recv', 'email', 'a', NULL, '2026-01-05T10:00:00Z'),
         pg_temp.sw_row('p_none', 'text', 'a', NULL, NULL))));
  v := v || jsonb_build_array(pg_temp.sw_up('D2', jsonb_build_array(
         pg_temp.sw_row('p_two', 'email', 'a', '2026-01-04T10:00:00Z', NULL),
         pg_temp.sw_row('p_recv', 'email', 'a', NULL, '2026-01-05T10:00:00Z'),
         pg_temp.sw_row('p_none', 'text', 'a', NULL, NULL))));
  v := v || jsonb_build_array(pg_temp.sw_up('D2', jsonb_build_array(pg_temp.sw_row('p_two', 'email', 'b', '2026-01-04T12:00:00Z', NULL))));
  -- 3 an unchanged re-sync
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(
         pg_temp.sw_row('p_recv', 'email', 'a', NULL, '2026-01-05T10:00:00Z'),
         pg_temp.sw_row('p_none', 'text', 'a', NULL, NULL))));
  -- 4 a stale base
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(
         pg_temp.sw_row('p_recv', 'email', 'c', NULL, '2026-01-05T10:00:00Z') || '{"base_version": 99}'::jsonb)));
  -- 5 a link removed, then sent again (the message keeps its link on D2)
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(pg_temp.sw_row('p_rr', 'email', 'a', '2026-01-06T10:00:00Z', NULL))));
  v := v || jsonb_build_array(pg_temp.sw_up('D2', jsonb_build_array(pg_temp.sw_row('p_rr', 'email', 'a', '2026-01-06T10:00:00Z', NULL))));
  v := v || jsonb_build_array(pg_temp.sw_tomb('email:p_rr@D1'));
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(pg_temp.sw_row('p_rr', 'email', 'a', '2026-01-06T10:00:00Z', NULL))));
  -- 6 a tombstone of a message's only link, then the message sent to the other deal
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(pg_temp.sw_row('p_tomb', 'email', 'a', '2026-01-07T10:00:00Z', NULL))));
  v := v || jsonb_build_array(pg_temp.sw_tomb('email:p_tomb@D1'));
  v := v || jsonb_build_array(pg_temp.sw_up('D2', jsonb_build_array(pg_temp.sw_row('p_tomb', 'email', 'a', '2026-01-07T10:00:00Z', NULL))));
  -- 7 a review-queue row
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(
         pg_temp.sw_row('p_q', 'email', 'a', '2026-01-08T10:00:00Z', NULL) || '{"link_origin": "review_queue"}'::jsonb)));
  -- 8 a text without a thread key
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(
         pg_temp.sw_row('p_nt', 'text', 'a', '2026-01-09T10:00:00Z', NULL) || '{"thread_key": null}'::jsonb)));
  RETURN jsonb_build_object('answers', v, 'snap', pg_temp.sw_snap());
END $h$;
"""
DW2_EXPECTED = ['applied', 'applied', 'rejected:invalid_value:sent_at', 'applied', 'applied', 'unchanged',
                'applied', 'applied', 'applied',
                'applied', 'applied', 'applied',
                'applied',
                'unchanged', 'unchanged',
                'conflict',
                'applied', 'applied', 'tomb:removed', 'applied',
                'applied', 'tomb:removed', 'applied',
                'rejected:review_queue_not_accepted',
                'rejected:thread_key_required']

# --------------------------------------------------------------------------------------------- the checks
CHECKS = r"""-- DW-1: a fresh upload of 50 new messages writes each message and each link once (inserts 50, updates 0 on both tables)
CREATE FUNCTION pg_temp.sw_dw1() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_rows jsonb; v_c0 jsonb; v_a jsonb; v_d jsonb; v_ok bigint;
BEGIN
  SELECT jsonb_agg(pg_temp.sw_row('w1_' || g, CASE WHEN g % 5 = 0 THEN 'text' ELSE 'email' END, 'a',
                   CASE WHEN g % 3 = 0 THEN NULL ELSE '2026-02-01T10:00:00Z' END, CASE WHEN g % 3 = 1 THEN '2026-02-02T10:00:00Z' END) ORDER BY g)
    INTO v_rows FROM generate_series(1, 50) g;
  v_c0 := pg_temp.sw_cnt();
  v_a := pg_temp.sw_up('D1', v_rows);
  v_d := pg_temp.sw_delta(v_c0, pg_temp.sw_cnt());
  SELECT count(*) INTO v_ok FROM jsonb_array_elements(coalesce(v_a -> 'results', '[]')) e
   WHERE e.value ->> 'status' = 'applied' AND e.value ->> 'version' = '1';
  RETURN jsonb_build_object('pass', coalesce(v_a ->> 'ok' = 'true' AND v_ok = 50
                                             AND v_d = '{"m_ins": 50, "m_upd": 0, "l_ins": 50, "l_upd": 0}'::jsonb, false),
                            'delta', v_d, 'applied_v1', v_ok, 'answer', left(v_a::text, 200));
END $h$;
-- DW-3: refused rows and accepted rows in one call: the refused ones answer as before and write nothing
CREATE FUNCTION pg_temp.sw_dw3() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_c0 jsonb; v_a jsonb; v_d jsonb; v_st jsonb; v_keys jsonb;
BEGIN
  v_c0 := pg_temp.sw_cnt();
  v_a := pg_temp.sw_up('D1', jsonb_build_array(
           pg_temp.sw_row('w3_g1', 'email', 'a', '2026-03-01T10:00:00Z', NULL),
           pg_temp.sw_row('w3_b1', 'email', 'a', NULL, NULL) || '{"sent_at": "not-a-date"}'::jsonb,
           pg_temp.sw_row('w3_q1', 'email', 'a', '2026-03-01T10:00:00Z', NULL) || '{"link_origin": "review_queue"}'::jsonb,
           pg_temp.sw_row('w3_t1', 'text', 'a', '2026-03-01T10:00:00Z', NULL) || '{"thread_key": null}'::jsonb,
           pg_temp.sw_row('w3_g2', 'text', 'a', '2026-03-01T11:00:00Z', NULL)));
  v_d := pg_temp.sw_delta(v_c0, pg_temp.sw_cnt());
  v_st := pg_temp.sw_flat(jsonb_build_array(v_a));
  SELECT coalesce(jsonb_agg(m.local_message_id ORDER BY m.local_message_id), '[]') INTO v_keys
    FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id LIKE 'w3_%';
  RETURN jsonb_build_object('pass', coalesce(v_st = '["applied", "rejected:invalid_value:sent_at", "rejected:review_queue_not_accepted", "rejected:thread_key_required", "applied"]'::jsonb
                                             AND v_keys = '["w3_g1", "w3_g2"]'::jsonb
                                             AND v_d = '{"m_ins": 2, "m_upd": 0, "l_ins": 2, "l_upd": 0}'::jsonb, false),
                            'statuses', v_st, 'messages', v_keys, 'delta', v_d);
END $h$;
-- L-C3: every link's sort key equals its message's key after writes through the real deal writer and the real scope
-- writer, in the deal writer's order (link written before the message update), a key change from another deal, a scope
-- writer time change, a removed-then-restored link, an unchanged re-sync and a message first without times
CREATE FUNCTION pg_temp.sw_lc3() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v jsonb := '[]'; v_ts timestamptz := date_trunc('second', now()) - interval '2 days'; v_k jsonb; v_pins jsonb; v_st jsonb;
BEGIN
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(
         pg_temp.sw_row('c3_k1', 'email', 'a', '2026-04-01T10:00:00Z', NULL),
         pg_temp.sw_row('c3_k2', 'email', 'a', NULL, '2026-04-02T10:00:00Z'),
         pg_temp.sw_row('c3_k3', 'text', 'a', NULL, NULL),
         pg_temp.sw_row('c3_k4', 'email', 'a', '2026-04-04T10:00:00Z', NULL))));
  v := v || jsonb_build_array(pg_temp.sw_up('D2', jsonb_build_array(
         pg_temp.sw_row('c3_k1', 'email', 'a', '2026-04-01T10:00:00Z', NULL),
         pg_temp.sw_row('c3_k2', 'email', 'a', NULL, '2026-04-02T10:00:00Z'),
         pg_temp.sw_row('c3_k3', 'text', 'a', NULL, NULL),
         pg_temp.sw_row('c3_k4', 'email', 'a', '2026-04-04T10:00:00Z', NULL))));
  -- k1's time changes through D2: D1's link must follow
  v := v || jsonb_build_array(pg_temp.sw_up('D2', jsonb_build_array(pg_temp.sw_row('c3_k1', 'email', 'b', '2026-04-11T10:00:00Z', NULL))));
  -- k4's time changes through the scope writer: both links must follow
  v := v || jsonb_build_array(pg_temp.sw_scope(jsonb_build_array(pg_temp.sw_srow('c3_k4', 's', v_ts))));
  -- k2's link on D1 removed, then restored with a new received time: D2's link must follow
  v := v || jsonb_build_array(pg_temp.sw_tomb('email:c3_k2@D1'));
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(pg_temp.sw_row('c3_k2', 'email', 'c', NULL, '2026-04-12T10:00:00Z'))));
  -- an unchanged re-sync on D2
  v := v || jsonb_build_array(pg_temp.sw_up('D2', jsonb_build_array(
         pg_temp.sw_row('c3_k1', 'email', 'b', '2026-04-11T10:00:00Z', NULL),
         pg_temp.sw_row('c3_k3', 'text', 'a', NULL, NULL))));
  -- k3 had no time (key = created_at), then gets one through D1: D2's link must follow
  v := v || jsonb_build_array(pg_temp.sw_up('D1', jsonb_build_array(pg_temp.sw_row('c3_k3', 'text', 'a', NULL, '2026-04-13T10:00:00Z'))));
  v_st := pg_temp.sw_flat(v);
  v_k := pg_temp.sw_keys('c3_');
  v_pins := jsonb_build_object(
    'k1@D1', pg_temp.sw_sortat('email:c3_k1@D1') = '2026-04-11T10:00:00Z'::timestamptz,
    'k4@D1', pg_temp.sw_sortat('email:c3_k4@D1') = v_ts,
    'k4@D2', pg_temp.sw_sortat('email:c3_k4@D2') = v_ts,
    'k2@D2', pg_temp.sw_sortat('email:c3_k2@D2') = '2026-04-12T10:00:00Z'::timestamptz,
    'k3@D2', pg_temp.sw_sortat('text:c3_k3@D2') = '2026-04-13T10:00:00Z'::timestamptz);
  RETURN jsonb_build_object('pass', coalesce(v_k = '{"links": 8, "null": 0, "mismatch": 0}'::jsonb
                                             AND NOT EXISTS (SELECT 1 FROM jsonb_each(v_pins) p WHERE p.value IS DISTINCT FROM 'true'::jsonb)
                                             AND v_st = '["applied", "applied", "applied", "applied", "applied", "applied", "applied", "applied", "applied", "applied", "tomb:removed", "applied", "unchanged", "unchanged", "applied"]'::jsonb, false),
                            'keys', v_k, 'pins', v_pins, 'statuses', v_st);
END $h$;
-- L-C6: link and message writes per step of an upload (this transaction's counters)
CREATE FUNCTION pg_temp.sw_lc6() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_c jsonb; v_d jsonb := '{}'; v_a jsonb; v_st jsonb := '[]'; v_seed text; v_deal text; v_step text; v_hour int;
BEGIN
  FOR v_step, v_deal, v_seed, v_hour IN SELECT * FROM (VALUES ('a_new_on_D1', 'D1', 'a', 10), ('b_same_on_D2', 'D2', 'a', 10),
                                                              ('c_content_on_D1', 'D1', 'b', 10), ('d_time_on_D2', 'D2', 'c', 15)) x LOOP
    v_c := pg_temp.sw_cnt();
    v_a := pg_temp.sw_up(v_deal, (SELECT jsonb_agg(pg_temp.sw_row('c6_' || g, 'email', v_seed, format('2026-05-%s T%s:00:00Z', lpad(g::text, 2, '0'), v_hour), NULL) ORDER BY g)
                                     FROM generate_series(1, 10) g));
    v_d := v_d || jsonb_build_object(v_step, pg_temp.sw_delta(v_c, pg_temp.sw_cnt()));
    v_st := v_st || pg_temp.sw_flat(jsonb_build_array(v_a));
  END LOOP;
  RETURN jsonb_build_object('pass', coalesce(v_d = '{"a_new_on_D1": {"m_ins": 10, "m_upd": 0, "l_ins": 10, "l_upd": 0},
                                                     "b_same_on_D2": {"m_ins": 0, "m_upd": 0, "l_ins": 10, "l_upd": 0},
                                                     "c_content_on_D1": {"m_ins": 0, "m_upd": 10, "l_ins": 0, "l_upd": 10},
                                                     "d_time_on_D2": {"m_ins": 0, "m_upd": 10, "l_ins": 0, "l_upd": 20}}'::jsonb
                                             AND v_st = (SELECT jsonb_agg('applied'::text) FROM generate_series(1, 40)), false),
                            'delta', v_d, 'statuses_not_applied', (SELECT count(*) FROM jsonb_array_elements_text(v_st) s WHERE s.value <> 'applied'));
END $h$;
-- L-VER: a time change made through D2 (deal writer) and through the scope writer moves the keys of D1's links and
-- leaves every other column of them as it was (version and updated_at included)
CREATE FUNCTION pg_temp.sw_lver() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE v_s0 jsonb; v_s1 jsonb; v_ts timestamptz := date_trunc('second', now()) - interval '3 days'; v_moved jsonb; v_st jsonb := '[]'; v_sc jsonb;
BEGIN
  v_st := v_st || pg_temp.sw_flat(jsonb_build_array(pg_temp.sw_up('D1', (SELECT jsonb_agg(pg_temp.sw_row('ver_' || g, 'email', 'a', '2026-06-01T10:00:00Z', NULL) ORDER BY g) FROM generate_series(1, 3) g))));
  v_st := v_st || pg_temp.sw_flat(jsonb_build_array(pg_temp.sw_up('D2', (SELECT jsonb_agg(pg_temp.sw_row('ver_' || g, 'email', 'a', '2026-06-01T10:00:00Z', NULL) ORDER BY g) FROM generate_series(1, 3) g))));
  SELECT jsonb_agg(to_jsonb(l) - 'sort_at' ORDER BY l.id) INTO v_s0 FROM public.cloud_message_links l
   WHERE l.cloud_deal_id = pg_temp.f('D1') AND l.cloud_message_id IN (SELECT m.id FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id LIKE 'ver_%');
  v_st := v_st || pg_temp.sw_flat(jsonb_build_array(pg_temp.sw_up('D2', (SELECT jsonb_agg(pg_temp.sw_row('ver_' || g, 'email', 'b', '2026-06-02T10:00:00Z', NULL) ORDER BY g) FROM generate_series(1, 2) g))));
  v_sc := pg_temp.sw_scope(jsonb_build_array(pg_temp.sw_srow('ver_3', 's', v_ts)));
  SELECT jsonb_agg(to_jsonb(l) - 'sort_at' ORDER BY l.id) INTO v_s1 FROM public.cloud_message_links l
   WHERE l.cloud_deal_id = pg_temp.f('D1') AND l.cloud_message_id IN (SELECT m.id FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id LIKE 'ver_%');
  v_moved := jsonb_build_object('ver_1', pg_temp.sw_sortat('email:ver_1@D1') = '2026-06-02T10:00:00Z'::timestamptz,
                                'ver_2', pg_temp.sw_sortat('email:ver_2@D1') = '2026-06-02T10:00:00Z'::timestamptz,
                                'ver_3', pg_temp.sw_sortat('email:ver_3@D1') = v_ts);
  RETURN jsonb_build_object('pass', coalesce(v_s0 IS NOT NULL AND jsonb_array_length(v_s0) = 3 AND v_s0 = v_s1
                                             AND v_sc ->> 'ok' = 'true' AND v_sc -> 'results' -> 0 ->> 'status' = 'applied'
                                             AND NOT EXISTS (SELECT 1 FROM jsonb_each(v_moved) p WHERE p.value IS DISTINCT FROM 'true'::jsonb)
                                             AND v_st = (SELECT jsonb_agg('applied'::text) FROM generate_series(1, 8)), false),
                            'unchanged_columns', v_s0 = v_s1, 'moved', v_moved, 'scope', left(v_sc::text, 200),
                            'before_versions', (SELECT jsonb_agg(e.value -> 'version') FROM jsonb_array_elements(v_s0) e),
                            'after_versions', (SELECT jsonb_agg(e.value -> 'version') FROM jsonb_array_elements(v_s1) e));
END $h$;
"""

DO_HEAD = """DO $stage4271sw$
DECLARE
  r jsonb := jsonb_build_object('mode', '__MODE__');
  t_start timestamptz := clock_timestamp();
  t_u timestamptz;
  na boolean := false;
  cut boolean := false;
  v_out jsonb;
  v_old jsonb;
  v_new jsonb;
  v_mut text;
  v_n bigint;
  e_state text; e_msg text; e_ctx text; e_tab text; e_col text; e_con text;
BEGIN
  r := r || jsonb_build_object('db', jsonb_build_object(
    'writer_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('__WSIG__')),
    'scope_writer_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('__SSIG__')),
    'ledger', (SELECT coalesce(jsonb_agg(m.version ORDER BY m.version), '[]') FROM supabase_migrations.schema_migrations m
                WHERE m.version IN ('20261203100000', '20261209110000', '20261210100000', '20261217110000', '20261220100000', '__V1__', '__V2__')),
    'links_total', (SELECT count(*) FROM public.cloud_message_links),
    'sort_at_present', EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_message_links'::regclass AND a.attname = 'sort_at' AND NOT a.attisdropped),
    'switches_before', (SELECT to_jsonb(w) - 'id' FROM public.cloud_release_switches w WHERE w.id)));
  IF (r -> 'db' ->> 'writer_md5') IS DISTINCT FROM '__WMD5__' OR (r -> 'db' ->> 'scope_writer_md5') IS DISTINCT FROM '__SMD5__'
     OR (r -> 'db' ->> 'sort_at_present')::boolean THEN
    na := true;
    r := r || jsonb_build_object('not_applicable', 'the database is not at the writers this call was built for, or sort_at already exists');
  END IF;
  IF NOT na THEN
    BEGIN
      r := r || jsonb_build_object('fixture', pg_temp.sw_fixture());
    EXCEPTION WHEN OTHERS THEN
      GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT, e_tab = TABLE_NAME, e_col = COLUMN_NAME, e_con = CONSTRAINT_NAME;
      na := true;
      r := r || jsonb_build_object('fixture', jsonb_build_object('error', e_state || ' ' || e_msg, 'context', left(e_ctx, 400),
                                                                 'table', e_tab, 'column', e_col, 'constraint', e_con));
    END;
  END IF;
"""

DO_TAIL = """  r := r || jsonb_build_object('cut', cut, 'ms_total', round(extract(epoch FROM clock_timestamp() - t_start) * 1000));
  RAISE EXCEPTION '__RESULT__ %', r::text;
END
$stage4271sw$;
"""


def unit(name, body):
    """one unit: its own subtransaction, undone by RAISE 'undo-unit'; the body sets v_out"""
    return f"""  -- ---------------------------------------------------------------- unit {name}
  v_out := NULL; t_u := clock_timestamp();
  IF na THEN
    r := r || jsonb_build_object('{name}', jsonb_build_object('res', 'not_run', 'why', 'not applicable'));
  ELSIF clock_timestamp() - t_start > interval '22 seconds' THEN
    cut := true; r := r || jsonb_build_object('{name}', jsonb_build_object('res', 'not_run', 'why', 'cut at 22 s'));
  ELSE
    BEGIN
{body}
      RAISE EXCEPTION 'undo-unit';
    EXCEPTION WHEN raise_exception THEN
      IF SQLERRM <> 'undo-unit' THEN
        GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT;
        v_out := jsonb_build_object('pass', false, 'unit_error', e_state || ' ' || e_msg, 'context', left(e_ctx, 400));
      END IF;
    WHEN OTHERS THEN
      GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT, e_tab = TABLE_NAME, e_col = COLUMN_NAME, e_con = CONSTRAINT_NAME;
      v_out := jsonb_build_object('pass', false, 'unit_error', e_state || ' ' || e_msg, 'context', left(e_ctx, 400),
                                  'table', e_tab, 'column', e_col, 'constraint', e_con);
    END;
    r := r || jsonb_build_object('{name}', coalesce(v_out, '{{}}'::jsonb) || jsonb_build_object('ms', round(extract(epoch FROM clock_timestamp() - t_u) * 1000)));
  END IF;
"""


def apply_block(G, mig):
    assert '$mig4271sw$' not in mig
    return f"""  -- ---------------------------------------------------------------- the migration under test, applied in this call (a copy of
  -- {G.OUT_MIG}, md5 {md5(mig)}); kept for the units below, undone by the final RAISE
  IF NOT na THEN
    BEGIN
      EXECUTE $mig4271sw${mig}$mig4271sw$;
      r := r || jsonb_build_object('apply', 'ok', 'writer_md5_after', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.WRITER_SIG}')));
    EXCEPTION WHEN OTHERS THEN
      GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT, e_tab = TABLE_NAME, e_col = COLUMN_NAME, e_con = CONSTRAINT_NAME;
      na := true;
      r := r || jsonb_build_object('apply', jsonb_build_object('error', e_state || ' ' || e_msg, 'context', left(e_ctx, 400),
                                                               'table', e_tab, 'column', e_col, 'constraint', e_con));
    END;
  END IF;
"""


OLD_RUN = """      v_old := pg_temp.sw_scenario();
      v_out := jsonb_build_object('statuses_ok', pg_temp.sw_flat(v_old -> 'answers') = '__EXP__'::jsonb,
                                  'answers', jsonb_array_length(v_old -> 'answers'));"""

DW2_NEW = """      v_new := pg_temp.sw_scenario();
      v_out := jsonb_build_object('pass', coalesce(v_old IS NOT NULL AND pg_temp.sw_flat(v_old -> 'answers') = '__EXP__'::jsonb
                                                   AND pg_temp.sw_flat(v_new -> 'answers') = '__EXP__'::jsonb AND v_old = v_new, false),
        'answers_equal', (v_old -> 'answers') = (v_new -> 'answers'),
        'messages_equal', (v_old -> 'snap' -> 'messages') = (v_new -> 'snap' -> 'messages'),
        'links_equal', (v_old -> 'snap' -> 'links') = (v_new -> 'snap' -> 'links'),
        'new_statuses', pg_temp.sw_flat(v_new -> 'answers'),
        'first_diff', (SELECT jsonb_build_object('at', o.n, 'old', left(o.value::text, 300), 'new', left((v_new -> 'answers' -> (o.n::int - 1))::text, 300))
                         FROM jsonb_array_elements(v_old -> 'answers') WITH ORDINALITY o(value, n)
                        WHERE o.value IS DISTINCT FROM v_new -> 'answers' -> (o.n::int - 1) ORDER BY o.n LIMIT 1),
        'counts', jsonb_build_object('messages', jsonb_array_length(v_new -> 'snap' -> 'messages'), 'links', jsonb_array_length(v_new -> 'snap' -> 'links')));"""


def mutant_unit_body(G, name, check_body):
    kind, stmt, bd = G.mutant_statements()[name]
    assert '$mut4271sw$' not in stmt
    if kind == 'drop':
        probe = f"(SELECT CASE WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = '{G.TRG}') THEN 'present' ELSE 'absent' END)"
        want = 'absent'
    else:
        sig = G.WRITER_SIG if kind == 'writer' else G.TRG_SIG
        probe = f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}'))"
        want = md5(bd)
    return f"""      EXECUTE $mut4271sw${stmt}$mut4271sw$;
      v_mut := {probe};
      IF v_mut IS DISTINCT FROM '{want}' THEN
        v_out := jsonb_build_object('verdict', 'NO RESULT', 'why', 'mutation not applied', 'read_back', v_mut);
      ELSE
{check_body}
        v_out := v_out || jsonb_build_object('mutation', 'MUTATION APPLIED {name} ' || v_mut,
                                             'verdict', CASE WHEN v_out ? 'unit_error' THEN 'NO RESULT'
                                                             WHEN v_out ->> 'pass' = 'false' THEN 'CAUGHT' ELSE 'MISSED' END);
      END IF;"""


def stage(G, mode, parts, lib_extra=''):
    head = (DO_HEAD.replace('__MODE__', mode).replace('__WSIG__', G.WRITER_SIG).replace('__SSIG__', G.SCOPE_SIG)
            .replace('__V1__', G.V1).replace('__V2__', G.V2).replace('__WMD5__', G.WRITER_MD5).replace('__SMD5__', G.SCOPE_MD5))
    return head + ''.join(parts) + DO_TAIL.replace('__RESULT__', RESULT)


def header(G, fname, what, locks):
    return f"""-- {fname} (generated by {G.REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a RAISE and must never be run on production: the guard refuses a database with
-- production tracker rows or without the hosted test database's marker row.
-- BACKLOG-4271 PR-B ({G.V1} / {G.V2}). {what}
-- ONE call; everything it writes (the migration copy, fixture rows, the switch row, function bodies) is undone by the
-- final RAISE {RESULT}. Bounds: statement_timeout 3 s for the guard, 25 s for the stage; no unit starts after 22 s.
-- Locks until the call ends: {locks}
"""


LOCKS_FIX = ('ROW EXCLUSIVE and row locks on the fixture rows it inserts (auth.users, users, organizations, organization_members, '
             'organization_plans, member_addons, cloud_autosave_settings, cloud_deals); the cloud_release_switches row (UPDATE): '
             'another writer of it and public.cloud_blob_erase_scrub (it reads the row FOR SHARE) wait until the call ends; an upload does not '
             '(the deal writer reads the row with a plain SELECT, 20261220110000:118).')
LOCKS_APPLY = (LOCKS_FIX + ' After the migration copy runs: SHARE ROW EXCLUSIVE on cloud_messages and ACCESS EXCLUSIVE on '
               'cloud_message_links (every read and write of either table on this database waits until the call ends, at most 25 s).')


TIMING_MSGS = 8750
TIMING_MSGS4 = 3750
TIMING_LINKS = 3 * TIMING_MSGS + TIMING_MSGS4   # 30,000: a quarter of the production shape (118,216 links over 34,600
                                                # messages, 2173bb6b), same links-per-message ratio and NULL mix
TIMING_FACTOR = 4
TIMING_LABEL = 'measured at 30k on keepr-test, linear extrapolation'
TIMING_CAP = '30s'


def harness_files(G):
    mig = G.migration()
    bf = G.backfill()
    rb = G.rollback()
    for t, tag in ((bf, '$bf4271sw$'), (rb, '$rb4271sw$')):
        assert tag not in t
    exp = '["' + '", "'.join(DW2_EXPECTED) + '"]'
    lib = LIB + FIXTURE + SCENARIO + CHECKS
    old_run = OLD_RUN.replace('__EXP__', exp)
    dw2_new = DW2_NEW.replace('__EXP__', exp)
    out = {}

    def write(fname, mode, what, locks, parts):
        out[f'{G.REL}/{fname}'] = header(G, fname, what, locks) + guard(G, fname) + lib + stage(G, mode, parts)

    # (a) fixtures only
    write('harness-sw-fixtures.sql', 'fixtures',
          'Stage (a) FIXTURES: the fixture alone through the real producers, then the database facts this folder was built '
          'for (both writers\' md5s, ledger rows, links total, the switch row before the call).', LOCKS_FIX, [])

    # (b) structure: every helper once, the migration applied, each mechanism once, one mutant end to end, rollback and
    # backfill copies once
    s_new = """      v_n := 0;
      v_out := jsonb_build_object('one_call', pg_temp.sw_up('D1', jsonb_build_array(pg_temp.sw_row('st_1', 'email', 'a', '2026-07-01T10:00:00Z', NULL),
                                                                                  pg_temp.sw_row('st_2', 'text', 'a', NULL, NULL))),
                                  'keys', pg_temp.sw_keys('st_'), 'counters', pg_temp.sw_cnt());"""
    s_scope = """      PERFORM pg_temp.sw_up('D1', jsonb_build_array(pg_temp.sw_row('st_3', 'email', 'a', '2026-07-01T10:00:00Z', NULL)));
      v_out := jsonb_build_object('scope_call', pg_temp.sw_scope(jsonb_build_array(pg_temp.sw_srow('st_3', 's', date_trunc('second', now()) - interval '1 day'))),
                                  'trigger_followed', pg_temp.sw_sortat('email:st_3@D1') = date_trunc('second', now()) - interval '1 day',
                                  'tomb', pg_temp.sw_tomb('email:st_3@D1'), 'keys', pg_temp.sw_keys('st_'));"""
    s_mut = mutant_unit_body(G, 'skeleton_back', "        v_out := pg_temp.sw_dw1();")
    s_bf = f"""      SELECT count(*) INTO v_n FROM public.cloud_message_links;
      IF v_n > 20000 THEN
        v_out := jsonb_build_object('res', 'not_run', 'why', 'more than 20000 link rows on this database', 'links', v_n);
      ELSE
        PERFORM pg_temp.sw_up('D1', jsonb_build_array(pg_temp.sw_row('st_4', 'email', 'a', '2026-07-01T10:00:00Z', NULL)));
        UPDATE public.cloud_message_links l SET sort_at = NULL WHERE l.id = pg_temp.f('L:email:st_4@D1');   /* a pre-migration row, set directly */
        EXECUTE $bf4271sw${bf}$bf4271sw$;
        v_out := jsonb_build_object('links', v_n, 'first_run', 'ok', 'after_first', pg_temp.sw_keys('st_'));
        EXECUTE $bf4271sw${bf}$bf4271sw$;
        v_out := v_out || jsonb_build_object('second_run', 'ok',
                   'null_after', (SELECT count(*) FROM public.cloud_message_links l WHERE l.sort_at IS NULL));
      END IF;"""
    s_rb = f"""      EXECUTE $rb4271sw${rb}$rb4271sw$;
      v_out := jsonb_build_object('rollback', 'ok',
        'writer_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.WRITER_SIG}')),
        'column_gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_message_links'::regclass AND a.attname = 'sort_at' AND NOT a.attisdropped),
        'old_writer_call', pg_temp.sw_up('D1', jsonb_build_array(pg_temp.sw_row('st_5', 'email', 'a', '2026-07-01T10:00:00Z', NULL))));"""
    write('harness-sw-structure.sql', 'structure',
          'Stage (b) STRUCTURE: every helper, the old writer through the eight cases once, the migration copy applied, one '
          'call of the new writer, the scope writer and the trigger once, one mutant end to end (skeleton_back against DW-1), '
          'the backfill copy twice and the rollback copy once. Each unit records SQLSTATE, message, context, table, column and '
          'constraint of any error. Never cited as the controls passing.', LOCKS_APPLY,
          [unit('S0_old_writer_eight_cases', old_run), apply_block(G, mig), unit('S1_new_writer_one_call', s_new),
           unit('S2_scope_writer_and_trigger', s_scope), unit('S3_one_mutant_end_to_end', s_mut),
           unit('S4_backfill_twice', s_bf), unit('S5_rollback', s_rb)])

    # (c) controls on the build
    x2 = s_bf.replace("st_4", "x2_1").replace("pg_temp.sw_keys('st_')", "pg_temp.sw_keys('x2_')")
    x2 += """
      IF v_out ? 'second_run' THEN
        v_out := v_out || jsonb_build_object('pass', coalesce((v_out ->> 'null_after')::bigint = 0
                                                              AND v_out -> 'after_first' = '{"links": 1, "null": 0, "mismatch": 0}'::jsonb, false));
      END IF;"""
    write('harness-sw-controls.sql', 'controls',
          'Stage (c) CONTROLS on the build: DW-2 (old writer, then the migration copy, then the new writer: answers and stored '
          'facts identical over the eight cases), DW-1, DW-3, L-C3, L-C6, L-VER, X2 (the backfill copy, run twice).', LOCKS_APPLY,
          [unit('DW2_old', old_run), apply_block(G, mig), unit('DW2_parity', dw2_new),
           unit('DW1', "      v_out := pg_temp.sw_dw1();"), unit('DW3', "      v_out := pg_temp.sw_dw3();"),
           unit('LC3', "      v_out := pg_temp.sw_lc3();"), unit('LC6', "      v_out := pg_temp.sw_lc6();"),
           unit('LVER', "      v_out := pg_temp.sw_lver();"), unit('X2', x2)])

    # (d) mutation calls: a sentinel of the file's controls on the build, then each named mutant (CAUGHT expected)
    mut_files = [
        ('harness-sw-mut-1.sql', [('DW1', 'skeleton_back', "        v_out := pg_temp.sw_dw1();"),
                                  ('DW2', 'upsert_bypass', dw2_new.replace('      ', '        ', 1))], True),
        ('harness-sw-mut-2.sql', [('DW3', 'raw_rows', "        v_out := pg_temp.sw_dw3();"),
                                  ('LC3', 'no_trigger', "        v_out := pg_temp.sw_lc3();")], False),
        ('harness-sw-mut-3.sql', [('LC6', 'every_link', "        v_out := pg_temp.sw_lc6();"),
                                  ('LVER', 'bump_version', "        v_out := pg_temp.sw_lver();")], False)]
    for fname, muts, needs_old in mut_files:
        parts = [unit('DW2_old', old_run)] if needs_old else []
        parts.append(apply_block(G, mig))
        sentinel = '\n'.join(f"      v_out := coalesce(v_out, '{{}}') || jsonb_build_object('{c}', {('(' + dw2_new.split('v_out := ', 1)[1].rstrip(';') + ')') if c == 'DW2' else f'pg_temp.sw_{c.lower()}()'});"
                             for c, _, _ in muts)
        sentinel = sentinel.replace("pg_temp.sw_dw2()", "NULL")
        if needs_old:
            sentinel = "      v_new := pg_temp.sw_scenario();\n" + sentinel.replace("v_new := pg_temp.sw_scenario();\n", "")
        parts.append(unit('sentinel_build', sentinel + "\n      v_out := v_out || jsonb_build_object('pass_all', NOT EXISTS (SELECT 1 FROM jsonb_each(v_out) x WHERE jsonb_typeof(x.value) = 'object' AND x.value ->> 'pass' IS DISTINCT FROM 'true'));"))
        for c, name, body in muts:
            if c == 'DW2':
                body = "        v_new := pg_temp.sw_scenario();\n        v_out := " + dw2_new.split('v_out := ', 1)[1].replace('\n      ', '\n        ')
            parts.append(unit(f'{c}_vs_{name}', mutant_unit_body(G, name, body)))
        write(fname, 'mutants', 'Stage (d) MUTATIONS: ' + '; '.join(f'{c} against mutant {n}' for c, n, _ in muts)
              + '. A sentinel unit runs the same controls on the build first (must pass); each mutant unit installs its body, '
              'prints MUTATION APPLIED with the md5 read back from pg_proc (or the trigger\'s absence), runs the control and '
              'reads CAUGHT (control red), MISSED (control green) or NO RESULT.', LOCKS_APPLY, parts)

    # (e) the backfill copy timed at TIMING_LINKS links (send-list step 6a): sent once, AFTER step 7 has committed V1. No
    # migration copy: the call inserts and updates rows only (row locks, ROW EXCLUSIVE); the backfill copy runs against
    # the committed column, trigger and writer.
    fname = 'harness-sw-backfill-timing.sql'
    out[f'{G.REL}/{fname}'] = timing_file(G, fname, bf)

    # (f) read-back after the rollback (variant ii of the send list): read only
    rb_fname = f'readback-after-rollback-{G.V1}.sql'
    out[f'{G.REL}/{rb_fname}'] = f"""-- {rb_fname} (generated by {G.REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY (guard below). Read only: one SELECT row after rollback-{G.V1}.sql has committed. Pass: the deal
-- writer back at {G.WRITER_MD5}, the trigger, its function and the sort_at column absent, no ledger row {G.V1} or {G.V2}.
{guard(G, rb_fname)}SELECT 'READBACK_4271SW ' || jsonb_build_object(
  'writer_md5', w.md5, 'trigger_absent', w.trg, 'function_absent', w.fn, 'column_absent', w.col, 'ledger_rows', w.led,
  'pass', w.md5 = '{G.WRITER_MD5}' AND w.trg AND w.fn AND w.col AND w.led = '[]'::jsonb)::text AS readback
  FROM (SELECT (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.WRITER_SIG}')) AS md5,
               NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = '{G.TRG}') AS trg,
               pg_catalog.to_regprocedure('{G.TRG_SIG}') IS NULL AS fn,
               NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_message_links'::regclass
                            AND a.attname = 'sort_at' AND NOT a.attisdropped) AS col,
               (SELECT coalesce(jsonb_agg(m.version ORDER BY m.version), '[]'::jsonb) FROM supabase_migrations.schema_migrations m
                 WHERE m.version IN ('{G.V1}', '{G.V2}')) AS led) w;
"""

    out.update(dw4_files(G))
    out[f'{G.REL}/README.md'] = readme(G, out)
    return out


def timing_file(G, fname, bf):
    """send-list step 6a: the backfill copy timed on the hosted test database after step 7 (V1 committed)"""
    new_md5 = md5(G.writer()[4])
    refuse = f"""DO $pre4271swt$
DECLARE bad text[] := '{{}}';
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{G.V1}') THEN
    bad := bad || 'ledger {G.V1} absent: send this after step 7 has committed it'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{G.V2}') THEN
    bad := bad || 'ledger {G.V2} already present: the backfill has run'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links')
                  AND a.attname = 'sort_at' AND NOT a.attisdropped) THEN
    bad := bad || 'cloud_message_links.sort_at absent'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = '{G.TRG}' AND t.tgenabled = 'O'
                  AND t.tgrelid = pg_catalog.to_regclass('public.cloud_messages')) THEN
    bad := bad || 'trigger {G.TRG} absent or not enabled'::text;
  END IF;
  IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.WRITER_SIG}'))
     IS DISTINCT FROM '{new_md5}' THEN
    bad := bad || 'the deal writer is not at the {G.V1} body'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION '{fname} REFUSED, nothing written: %', bad;
  END IF;
END
$pre4271swt$;
SET LOCAL statement_timeout = '{TIMING_CAP}';
"""
    timing = f"""DO $timing4271sw$
DECLARE
  r jsonb := jsonb_build_object('mode', 'backfill_timing');
  t_start timestamptz := clock_timestamp();
  v_k text; v_rr jsonb; v_d uuid[] := '{{}}'; t_b timestamptz; w0 pg_lsn; u0 bigint; ms numeric; wal numeric;
  n_m bigint; n_l bigint; n_db_links bigint; n_null bigint; n_null_syn bigint; n_null_own bigint; n_filled bigint; n_after bigint;
  e_state text; e_msg text; e_ctx text; e_tab text; e_col text; e_con text;
BEGIN
  r := r || jsonb_build_object('db_bytes_start', pg_catalog.pg_database_size(current_database()),
    'ledger', (SELECT coalesce(jsonb_agg(m.version ORDER BY m.version), '[]') FROM supabase_migrations.schema_migrations m
                WHERE m.version IN ('{G.V1}', '{G.V2}')));
  BEGIN
    r := r || jsonb_build_object('fixture', pg_temp.sw_fixture());
    v_d := ARRAY[pg_temp.f('D1'), pg_temp.f('D2')];
    FOREACH v_k IN ARRAY ARRAY['D3', 'D4'] LOOP
      v_rr := pg_temp.j(pg_temp.call_as(pg_temp.f('A'), format('SELECT to_jsonb(public.cloud_upsert_deal(%L::uuid, %L::jsonb))', pg_temp.f('A'),
               jsonb_build_object('source_install_id', pg_temp.f('IA'), 'local_id', '{TAG}-' || v_k, 'content_hash', pg_temp.h('d:' || v_k),
                                  'property_address', 'Fixture ' || v_k || ' Street', 'status', 'active')), 'authenticated'));
      IF v_rr -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'TIMING deal % failed: %', v_k, left(v_rr::text, 300); END IF;
      v_d := v_d || (v_rr -> 'results' -> 0 ->> 'cloud_id')::uuid;
    END LOOP;
    -- synthetic rows of the fixture owner A, set directly (triggers and the scope gate off for these inserts only):
    -- {TIMING_MSGS} messages, every one linked to D1, D2, D3, the first {TIMING_MSGS4} also to D4 ({TIMING_LINKS} links), every
    -- link sort_at NULL as a link written before {G.V1} would be
    SET LOCAL session_replication_role = replica;
    INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject,
                                       body_text, thread_key, sent_at, received_at, version)
    SELECT pg_temp.f('A'), pg_temp.f('IA'), 'email', 'tm_' || g, 'email', 'inbound', 'Timing ' || g, repeat('x', 400), 'thr-tm-' || (g / 7),
           CASE WHEN g % 5 <> 0 THEN timestamptz '2026-01-01' + g * interval '1 minute' END,
           CASE WHEN g % 5 = 0 AND g % 10 <> 0 THEN timestamptz '2026-01-01' + g * interval '1 minute' END, 1
      FROM generate_series(1, {TIMING_MSGS}) g;
    GET DIAGNOSTICS n_m = ROW_COUNT;
    INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, local_link_id, link_origin, link_state,
                                            hidden_from_export, content_hash, version, sort_at)
    SELECT pg_temp.f('A'), m.id, d.deal, 'cm-' || m.local_message_id || '-' || d.n, 'link', 'linked', false,
           encode(sha256(convert_to(m.local_message_id || d.n, 'UTF8')), 'hex'), 1, NULL
      FROM public.cloud_messages m
      CROSS JOIN LATERAL unnest(v_d) WITH ORDINALITY d(deal, n)
     WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id LIKE 'tm\\_%'
       AND (d.n <= 3 OR substr(m.local_message_id, 4)::int <= {TIMING_MSGS4});
    GET DIAGNOSTICS n_l = ROW_COUNT;
    SET LOCAL session_replication_role = origin;
    -- the NULL links the backfill will lock and fill: the synthetic ones, and the hosted test database's own (every owner
    -- but A), counted apart
    SELECT count(*), count(*) FILTER (WHERE l.sort_at IS NULL),
           count(*) FILTER (WHERE l.sort_at IS NULL AND l.owner_user_id = pg_temp.f('A') AND m.local_message_id LIKE 'tm\\_%'),
           count(*) FILTER (WHERE l.sort_at IS NULL AND l.owner_user_id IS DISTINCT FROM pg_temp.f('A'))
      INTO n_db_links, n_null, n_null_syn, n_null_own
      FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id;
    u0 := pg_catalog.pg_stat_get_xact_tuples_updated('public.cloud_message_links'::regclass);
    w0 := pg_catalog.pg_current_wal_insert_lsn();
    t_b := clock_timestamp();
    EXECUTE $bf4271sw${bf}$bf4271sw$;
    ms := round(extract(epoch FROM clock_timestamp() - t_b) * 1000);
    wal := pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), w0);
    n_filled := pg_catalog.pg_stat_get_xact_tuples_updated('public.cloud_message_links'::regclass) - u0;
    SELECT count(*) INTO n_after FROM public.cloud_message_links l WHERE l.sort_at IS NULL;
    r := r || jsonb_build_object('T1_backfill_timing', jsonb_build_object(
      'measured', n_m = {TIMING_MSGS} AND n_l = {TIMING_LINKS} AND n_null_syn = {TIMING_LINKS} AND n_null = n_null_syn + n_null_own
                  AND n_filled = n_null AND n_after = 0,
      'backfill_ms', ms, 'rows_filled', n_filled, 'rows_locked', n_null,
      'rows_locked_synthetic', n_null_syn, 'rows_locked_keepr_test_own', n_null_own,
      'synthetic_messages', n_m, 'synthetic_links', n_l, 'links_total', n_db_links, 'null_after', n_after, 'wal_bytes', wal,
      'production_estimate', jsonb_build_object('label', '{TIMING_LABEL}', 'factor', {TIMING_FACTOR},
        'backfill_ms', ms * {TIMING_FACTOR}, 'rows_locked', n_null * {TIMING_FACTOR}, 'wal_bytes', wal * {TIMING_FACTOR},
        'includes', 'the measured figures include rows_locked_keepr_test_own links of the hosted test database')));
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT, e_tab = TABLE_NAME, e_col = COLUMN_NAME, e_con = CONSTRAINT_NAME;
    r := r || jsonb_build_object('T1_backfill_timing', jsonb_build_object('measured', false, 'unit_error', e_state || ' ' || e_msg,
             'context', left(e_ctx, 400), 'table', e_tab, 'column', e_col, 'constraint', e_con,
             'ms_at_error', round(extract(epoch FROM clock_timestamp() - t_start) * 1000)));
  END;
  r := r || jsonb_build_object('db_bytes_end', pg_catalog.pg_database_size(current_database()),
                               'ms_total', round(extract(epoch FROM clock_timestamp() - t_start) * 1000));
  RAISE EXCEPTION '{RESULT} %', r::text;
END
$timing4271sw$;
"""
    head = f"""-- {fname} (generated by {G.REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a RAISE and must never be run on production: the guard refuses a database with
-- production tracker rows or without the hosted test database's marker row.
-- BACKLOG-4271 PR-B ({G.V1} / {G.V2}). Send-list step 6a: the backfill copy of {G.V2} timed at {TIMING_LINKS} links. SENT
-- ONCE, AFTER step 7 has committed {G.V1}: it refuses (RAISE, nothing written) unless {G.V1} is in the ledger, the
-- sort_at column, the trigger and the {G.V1} deal writer are present, and {G.V2} is not in the ledger.
-- ONE call: the fixture (owner A, four deals), {TIMING_MSGS} synthetic messages and {TIMING_LINKS} synthetic links of A (tag
-- {TAG}, sort_at NULL as a link written before {G.V1}), then the backfill copy once. Answer: backfill_ms, rows_filled
-- (this transaction's update counter on cloud_message_links), rows_locked split into the synthetic links and the hosted
-- test database's own NULL links, wal_bytes (the whole database's), database size at start and end, and the figures
-- x{TIMING_FACTOR} labelled "{TIMING_LABEL}". Everything is undone by the final RAISE {RESULT}.
-- Bounds: statement_timeout 3 s for the guard, 25 s for the refusal check, {TIMING_CAP} after it (all SET LOCAL). A statement timeout is not
-- caught: it answers no JSON, which means no figure.
-- Locks until the call ends: {LOCKS_FIX} The synthetic inserts and the backfill: ROW EXCLUSIVE on cloud_messages and
-- cloud_message_links, and a row lock on every link whose sort_at is NULL, the hosted test database's own included: an
-- upload touching one of those links waits until the call ends (at most {TIMING_CAP}). No lock stronger than ROW EXCLUSIVE
-- on any shared table; no schema change.
"""
    return head + guard(G, fname) + refuse + LIB + FIXTURE + timing


# --------------------------------------------------------------------------------------------- DW-4: two sessions
DW4_IDS = """  v_a uuid := md5('__TAG__-dw4:A')::uuid; v_o uuid := md5('__TAG__-dw4:O')::uuid; v_i uuid := md5('__TAG__-dw4:IA')::uuid;"""


def dw4_claims(uid_expr, role='authenticated'):
    return (f"    PERFORM set_config('request.jwt.claims', json_build_object('sub', {uid_expr}, 'role', '{role}')::text, true);\n"
            f"    PERFORM set_config('request.jwt.claim.sub', coalesce({uid_expr}::text, ''), true);\n"
            f"    PERFORM set_config('request.jwt.claim.role', '{role}', true);\n"
            f"    EXECUTE 'SET LOCAL ROLE {role}';\n")


DW4_RESET = ("    EXECUTE 'RESET ROLE';\n"
             "    PERFORM set_config('request.jwt.claims', '', true); PERFORM set_config('request.jwt.claim.sub', '', true);\n"
             "    PERFORM set_config('request.jwt.claim.role', '', true);\n")


def dw4_files(G):
    ids = DW4_IDS.replace('__TAG__', TAG)
    new_md5 = md5(G.writer()[4])
    hdr = lambda f, cls, what: (f"-- two-session/{f} (generated by {G.REL}/gen.py; do not hand-edit)\n"
                                f"-- TEST DATABASE ONLY (guard below). DW-4, the two-session pair. Class: {cls}.\n-- {what}\n")
    row = lambda key: (f"jsonb_build_array(jsonb_build_object('local_id', '{key}', 'local_link_id', 'cm-{key}', 'content_hash', "
                       f"encode(sha256(convert_to('m:{key}', 'UTF8')), 'hex'), 'channel_kind', 'email', 'channel', 'email', "
                       f"'direction', 'inbound', 'subject', 'Race', 'body_text', 'Race body', 'thread_key', 'thr-{key}', "
                       f"'sent_at', '2026-08-01T10:00:00Z', 'received_at', NULL, 'link_origin', 'link', 'hidden_from_export', false))")
    out = {}
    pre = f"""{hdr('dw4-pre.sql', 'rolled back (read only)', 'Sent alone before the setup and before each pair: the database state the pair needs.')}{guard(G, 'dw4-pre.sql')}DO $dw4pre$
DECLARE
{ids}
BEGIN
  RAISE EXCEPTION 'DW4_PRE %', jsonb_build_object(
    'writer_is_new', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.WRITER_SIG}')) = '{new_md5}',
    'trigger', EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = '{G.TRG}'),
    'switches', (SELECT to_jsonb(w) - 'id' FROM public.cloud_release_switches w WHERE w.id),
    'fixture_rows', jsonb_build_object('user', (SELECT count(*) FROM auth.users u WHERE u.id = v_a),
                                       'deals', (SELECT count(*) FROM public.cloud_deals d WHERE d.owner_user_id = v_a),
                                       'messages', (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = v_a)),
    'other_client_backends', (SELECT count(*) FROM pg_catalog.pg_stat_activity s WHERE s.backend_type = 'client backend'
                                AND s.pid <> pg_backend_pid() AND s.state <> 'idle'),
    'isolation', current_setting('transaction_isolation'))::text;
END
$dw4pre$;
"""
    out['two-session/dw4-pre.sql'] = pre
    setup = f"""{hdr('dw4-setup.sql', 'COMMITS (tagged fixture rows; removed by dw4-teardown.sql)',
                 'Owner A and organization O with fixed ids derived from the tag (md5 of a text, never a literal id), Keepr Cloud on, deals D1 and D2 on computer IA. Refuses unless the new writer is installed, messages_upload is on, and no tagged row exists.')}{guard(G, 'dw4-setup.sql')}DO $dw4setup$
DECLARE
{ids}
  v_r jsonb; v_k text; v_nv integer := public._cloud_autosave_current_notice_version(); v_one boolean;
BEGIN
  IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.WRITER_SIG}')) IS DISTINCT FROM '{new_md5}'
     OR coalesce((SELECT w.messages_upload FROM public.cloud_release_switches w WHERE w.id), false) IS NOT TRUE
     OR EXISTS (SELECT 1 FROM auth.users u WHERE u.id = v_a) OR EXISTS (SELECT 1 FROM public.organizations o WHERE o.id = v_o) THEN
    RAISE EXCEPTION 'DW4_SETUP_REFUSED: the new writer is not installed, messages_upload is off, or tagged rows exist';
  END IF;
  v_one := coalesce((SELECT w.one_computer FROM public.cloud_release_switches w WHERE w.id), false);
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (v_a, '{TAG}-dw4@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name) VALUES (v_a, '{TAG}-dw4@example.test', 'email', v_a::text, 'Fixture dw4')
  ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (v_o, 'Fixture dw4', '{TAG}-dw4');
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (gen_random_uuid(), v_o, v_a, 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (v_o, (SELECT p.id FROM public.plans p WHERE p.tier = 'team' ORDER BY p.sort_order, p.name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
  SET LOCAL session_replication_role = origin;
{dw4_claims('NULL::uuid', 'service_role')}    v_r := to_jsonb(public.assign_member_addon(v_o, v_a, 'cloud_autosave', true, NULL::timestamptz));
{DW4_RESET}  IF v_r ->> 'state' IS DISTINCT FROM 'assigned' THEN RAISE EXCEPTION 'DW4_SETUP assign failed: %', left(v_r::text, 300); END IF;
{dw4_claims('v_a')}    v_r := to_jsonb(public.set_my_cloud_autosave(v_a, true, v_nv, NULL::uuid));
{DW4_RESET}  IF v_r ->> 'success' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'DW4_SETUP enable failed: %', left(v_r::text, 300); END IF;
  IF v_one THEN
{dw4_claims('v_a')}    v_r := to_jsonb(public.cloud_claim_install(v_a, v_i, false));
{DW4_RESET}    IF v_r ->> 'ok' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'DW4_SETUP claim failed: %', left(v_r::text, 300); END IF;
  END IF;
  FOREACH v_k IN ARRAY ARRAY['D1', 'D2'] LOOP
{dw4_claims('v_a')}    v_r := to_jsonb(public.cloud_upsert_deal(v_a, jsonb_build_object('source_install_id', v_i, 'local_id', '{TAG}-dw4-' || v_k,
             'content_hash', encode(sha256(convert_to('d:' || v_k, 'UTF8')), 'hex'), 'property_address', 'Fixture ' || v_k || ' Street', 'status', 'active')));
{DW4_RESET}    IF v_r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'DW4_SETUP deal % failed: %', v_k, left(v_r::text, 300); END IF;
  END LOOP;
  PERFORM set_config('keepr.dw4', jsonb_build_object('deals', (SELECT count(*) FROM public.cloud_deals d WHERE d.owner_user_id = v_a), 'one_computer', v_one)::text, true);
END
$dw4setup$;
SELECT 'DW4_SETUP ' || current_setting('keepr.dw4', true) AS dw4_setup;
"""
    out['two-session/dw4-setup.sql'] = setup
    def s1_text(v, key, write=True):
        what = (f'Session 1 of pair {v}: writes message {key} through the installed writer, then takes advisory lock (4271, 1) and holds its transaction open until session 2 (holder of (4271, 2)) is seen blocked by it, at most 15 s; not seen: RAISE (nothing committed). Seen: it holds a further 300 ms, the last row reports it and the call commits.'
                if write else
                f'Session 1 of mutant pair pn, run with session 2 dw4-s2-p.sql (THE NOT-BLOCKED CONTROL for pair p): dw4-s1-p.sql without its message write (MUT:no_s1_write). It takes advisory lock (4271, 1) holding no uncommitted message, so session 2 overlaps but is never blocked; it never sees session 2 blocked and raises RACE_BLOCK_NOT_SEEN pn after 15 s (nothing committed).')
        write_stmt = (f"""{dw4_claims('v_a')}    v_r := to_jsonb(public.cloud_upsert_messages(v_a, v_i, v_d1, {row(key)}));
{DW4_RESET}  IF v_r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'RACE_S1_WRITE_FAILED %', left(v_r::text, 300); END IF;
""" if write else "  -- MUT:no_s1_write: the message write of dw4-s1-p.sql removed; nothing of this session can block session 2\n")
        return f"""{hdr(f'dw4-s1-{v}.sql', 'COMMITS (one message and its link on D1; removed by dw4-teardown.sql)' if write else 'commits nothing (always raises)', what)}{guard(G, f'dw4-s1-{v}.sql')}DO $dw4s1$
DECLARE
{ids}
  v_d1 uuid; v_r jsonb; v_t0 timestamptz; v_s2 int; v_seen boolean := false; v_t1 timestamptz;
BEGIN
  IF current_setting('transaction_isolation') <> 'read committed'
     OR (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.WRITER_SIG}')) IS DISTINCT FROM '{new_md5}'
     OR EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.owner_user_id = v_a AND m.local_message_id = '{key}') THEN
    RAISE EXCEPTION 'RACE_REFUSED: isolation, writer or pre-state';
  END IF;
  SELECT d.id INTO v_d1 FROM public.cloud_deals d WHERE d.owner_user_id = v_a AND d.local_transaction_id = '{TAG}-dw4-D1';
{write_stmt}  PERFORM pg_advisory_xact_lock(4271, 1);
  v_t0 := clock_timestamp();
  WHILE clock_timestamp() - v_t0 < interval '15 seconds' LOOP
    SELECT l.pid INTO v_s2 FROM pg_catalog.pg_locks l
     WHERE l.locktype = 'advisory' AND l.classid = 4271 AND l.objid = 2 AND l.objsubid = 2 AND l.granted AND l.pid <> pg_backend_pid() LIMIT 1;
    IF v_s2 IS NOT NULL AND pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(v_s2)) THEN v_seen := true; EXIT; END IF;
    PERFORM pg_sleep(0.05);
  END LOOP;
  IF NOT v_seen THEN RAISE EXCEPTION 'RACE_BLOCK_NOT_SEEN {v} (nothing committed)'; END IF;
  -- Session 2 is blocked by this transaction now. Hold it there a fixed 300 ms before committing, so its wait is never just
  -- this loop's poll-to-commit time. Support only: no verdict reads a duration. 300 ms is far under session 2's lock_timeout
  -- (3 s, guard) and under statement_timeout (25 s); this session's total is at most 15 s + 300 ms.
  v_t1 := clock_timestamp();
  PERFORM pg_sleep(0.3);
  PERFORM set_config('keepr.dw4', jsonb_build_object('pair', '{v}', 'session2', v_s2, 'waited_ms', round(extract(epoch FROM v_t1 - v_t0) * 1000),
                                                      'held_ms', round(extract(epoch FROM clock_timestamp() - v_t1) * 1000),
                                                      'answer', v_r -> 'results' -> 0 ->> 'status')::text, true);
END
$dw4s1$;
SELECT 'RACE_BLOCKED_SEEN ' || current_setting('keepr.dw4', true) AS dw4_s1;
"""
    for v, key, mut in (('p', 'dw4_race_p', None), ('m', 'dw4_race_m', 'plain_insert'), ('c', 'dw4_race_c', 'check_then_insert')):
        out[f'two-session/dw4-s1-{v}.sql'] = s1_text(v, key)
        if mut:
            kind, stmt, bd = G.mutant_statements()[mut]
            install = (f"  EXECUTE $mut4271sw${stmt}$mut4271sw$;\n"
                       f"  v_mut := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{G.WRITER_SIG}'));\n"
                       f"  IF v_mut IS DISTINCT FROM '{md5(bd)}' THEN RAISE EXCEPTION 'DW4_S2 %', jsonb_build_object('verdict', 'NO RESULT', 'why', 'mutation not applied', 'read_back', v_mut)::text; END IF;\n")
            want = "  -- CAUGHT: the write fails with 23505 once session 1 commits its message\n"
            verdict = "CASE WHEN v_err LIKE '23505%' AND v_overlap THEN 'CAUGHT' WHEN v_overlap THEN 'MISSED' ELSE 'NO RESULT' END"
            if mut == 'plain_insert':
                what = (f'Session 2 of pair m, run with session 1 dw4-s1-m.sql: installs mutant plain_insert (the key-order message insert without '
                        f'its conflict arm) in its own transaction, prints MUTATION APPLIED, then writes the same message to D2. CAUGHT: 23505. '
                        f'This pair shows the harness can see a 23505 in session 2; it is NOT the race control (plain_insert raises 23505 on '
                        f'any existing key, with no overlap at all: DW-2 kills it single-session).')
            else:
                what = (f'Session 2 of pair c, run with session 1 dw4-s1-c.sql (THE RACE CONTROL): installs mutant check_then_insert (the '
                        f'key-order message insert guarded by WHERE NOT EXISTS in place of its conflict arm) in its own transaction, prints '
                        f'MUTATION APPLIED, then writes the same message to D2 while session 1 holds its uncommitted insert. One session alone '
                        f'never trips it; only the overlap does. CAUGHT: 23505.')
        else:
            install = ''
            want = ("  -- PASS: session 2 was blocked by session 1, then answered applied, one message row, one link on D2, no error.\n"
                    "  -- Blocked: session 1's link on D1 is visible (links_on_d1 = 1). Session 1 commits only after it has seen this\n"
                    "  -- session in pg_blocking_pids with itself as the blocker (else it raises and commits nothing), and the message\n"
                    "  -- was absent when this call started (pre-state check above). No term reads a duration.\n")
            verdict = ("CASE WHEN NOT v_overlap THEN 'NO RESULT' WHEN v_links_d1 IS DISTINCT FROM 1 THEN 'NOT BLOCKED' "
                       "WHEN v_err IS NULL AND v_st = 'applied' AND v_msgs = 1 AND v_links = 1 THEN 'PASS' ELSE 'FAIL' END")
            what = ('Session 2 of pair p, run with session 1 dw4-s1-p.sql: writes the same message to D2 through the installed writer while '
                    'session 1 holds its uncommitted insert. Also run with dw4-s1-pn.sql (the not-blocked control): NOT BLOCKED.')
        s2 = f"""{hdr(f'dw4-s2-{v}.sql', 'rolled back', what)}{guard(G, f'dw4-s2-{v}.sql')}DO $dw4s2$
DECLARE
{ids}
  v_d2 uuid; v_r jsonb; v_t0 timestamptz; v_overlap boolean := false; v_err text; v_st text; v_msgs bigint; v_links bigint;
  v_waited_ms numeric; v_mut text; v_links_d1 bigint;
BEGIN
{install}  SELECT d.id INTO v_d2 FROM public.cloud_deals d WHERE d.owner_user_id = v_a AND d.local_transaction_id = '{TAG}-dw4-D2';
  -- pre-state: no committed message {key} (a row left by an earlier run would answer without any wait)
  IF EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.owner_user_id = v_a AND m.local_message_id = '{key}') THEN
    RAISE EXCEPTION 'DW4_S2 %', jsonb_build_object('pair', '{v}', 'verdict', 'NO RESULT', 'why', 'pre-state: message {key} exists')::text;
  END IF;
  PERFORM pg_advisory_xact_lock(4271, 2);
  v_t0 := clock_timestamp();
  WHILE clock_timestamp() - v_t0 < interval '15 seconds' LOOP
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.classid = 4271 AND l.objid = 1 AND l.objsubid = 2
                AND l.granted AND l.pid <> pg_backend_pid()) THEN v_overlap := true; EXIT; END IF;
    PERFORM pg_sleep(0.05);
  END LOOP;
  v_t0 := clock_timestamp();
  BEGIN
{dw4_claims('v_a')}    v_r := to_jsonb(public.cloud_upsert_messages(v_a, v_i, v_d2, {row(key)}));
{DW4_RESET}  EXCEPTION WHEN OTHERS THEN
    v_err := SQLSTATE || ' ' || left(SQLERRM, 200);
    EXECUTE 'RESET ROLE';
  END;
  v_waited_ms := round(extract(epoch FROM clock_timestamp() - v_t0) * 1000);
  v_st := v_r -> 'results' -> 0 ->> 'status';
  SELECT count(*) INTO v_msgs FROM public.cloud_messages m WHERE m.owner_user_id = v_a AND m.local_message_id = '{key}';
  SELECT count(*) INTO v_links FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
   WHERE m.owner_user_id = v_a AND m.local_message_id = '{key}' AND l.cloud_deal_id = v_d2;
  SELECT count(*) INTO v_links_d1 FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
    JOIN public.cloud_deals d ON d.id = l.cloud_deal_id
   WHERE m.owner_user_id = v_a AND m.local_message_id = '{key}' AND d.owner_user_id = v_a AND d.local_transaction_id = '{TAG}-dw4-D1';
{want}  RAISE EXCEPTION 'DW4_S2 %', jsonb_build_object('pair', '{v}', 'verdict', {verdict}, 'overlap', v_overlap, 'error', v_err,
    'status', v_st, 'messages', v_msgs, 'links_on_d1', v_links_d1, 'links_on_d2', v_links, 'waited_ms', v_waited_ms,
    'mutation', CASE WHEN v_mut IS NOT NULL THEN 'MUTATION APPLIED {mut or "-"} ' || v_mut END)::text;
END
$dw4s2$;
"""
        out[f'two-session/dw4-s2-{v}.sql'] = s2
    s1pn = s1_text('pn', 'dw4_race_p', write=False)
    assert s1pn.count('MUT:no_s1_write') == 2 and 'public.cloud_upsert_messages(v_a' not in s1pn, 'dw4 pn mutant not applied'
    out['two-session/dw4-s1-pn.sql'] = s1pn
    td_hdr = hdr('dw4-teardown.sql', 'COMMITS (removes every tagged row)',
                 "Deletes the tagged owner's links, messages, deals, settings and the tagged organization rows, then the tagged organization's billing_change_log rows (written by org_member_change_log when the member row is deleted; the log has no key to the organization), then the user; then scans every uuid column of every table in public and auth for the three tagged ids. A remainder raises and nothing is removed.")
    teardown = f"""{td_hdr}{guard(G, 'dw4-teardown.sql')}DO $dw4td$
DECLARE
{ids}
  t record; n bigint; v_left jsonb := '[]'; v_del jsonb := '{{}}';
BEGIN
  DELETE FROM public.cloud_message_links l WHERE l.owner_user_id = v_a;     GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('links', n);
  DELETE FROM public.cloud_messages m WHERE m.owner_user_id = v_a;          GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('messages', n);
  DELETE FROM public.cloud_deals d WHERE d.owner_user_id = v_a;             GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('deals', n);
  DELETE FROM public.cloud_autosave_settings s WHERE s.user_id = v_a;       GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('settings', n);
  DELETE FROM public.organization_plans p WHERE p.organization_id = v_o;    GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('plans', n);
  DELETE FROM public.organization_members m WHERE m.organization_id = v_o;  GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('members', n);
  DELETE FROM public.organizations o WHERE o.id = v_o;                      GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('organizations', n);
  -- the member DELETE above fires org_member_change_log (20261021060000:157-159), which writes a member_removed row while
  -- the organization still exists; billing_change_log has no key to the organization (20261018230000:215-222)
  DELETE FROM public.billing_change_log c WHERE c.organization_id = v_o;    GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('billing_log', n);
  DELETE FROM public.users u WHERE u.id = v_a;                              GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('users', n);
  DELETE FROM auth.users u WHERE u.id = v_a;                                GET DIAGNOSTICS n = ROW_COUNT; v_del := v_del || jsonb_build_object('auth_users', n);
  FOR t IN SELECT n2.nspname, c.relname, a.attname FROM pg_catalog.pg_attribute a
             JOIN pg_catalog.pg_class c ON c.oid = a.attrelid JOIN pg_catalog.pg_namespace n2 ON n2.oid = c.relnamespace
            WHERE n2.nspname IN ('public', 'auth') AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
              AND a.atttypid = 'uuid'::regtype ORDER BY 1, 2, 3 LOOP
    BEGIN
      EXECUTE format('SELECT count(*) FROM %I.%I WHERE %I IN ($1, $2, $3)', t.nspname, t.relname, t.attname) INTO n USING v_a, v_o, v_i;
      IF n > 0 THEN v_left := v_left || jsonb_build_array(t.nspname || '.' || t.relname || '.' || t.attname || '=' || n); END IF;
    EXCEPTION WHEN insufficient_privilege THEN
      v_left := v_left || jsonb_build_array(t.nspname || '.' || t.relname || ' unreadable');
    END;
  END LOOP;
  IF jsonb_array_length(v_left) > 0 THEN
    RAISE EXCEPTION 'DW4_TEARDOWN_REMAINDER (nothing removed): % deleted %', v_left::text, v_del::text;
  END IF;
  PERFORM set_config('keepr.dw4', v_del::text, true);
END
$dw4td$;
SELECT 'DW4_TEARDOWN ' || current_setting('keepr.dw4', true) AS dw4_teardown;
"""
    assert not teardown_delete_problems(teardown), f'dw4 teardown: {teardown_delete_problems(teardown)}'
    out['two-session/dw4-teardown.sql'] = teardown
    return {f'{G.REL}/{k}': v for k, v in out.items()}


# DW-4 teardown scope rule: the teardown COMMITS, and an unscoped DELETE in it is invisible to every offline check (the
# SR mutation `WHERE true` on the billing_change_log DELETE passed them all). Every DELETE statement (comments removed,
# read up to its semicolon) must be `DELETE FROM <table> <alias> WHERE <alias>.<column> = <id>`, with <id> one of the
# fixture's own id variables (v_a, v_o, v_i) and nothing else in the WHERE. It reads text: a DELETE inside an EXECUTE
# string, or one in a function the teardown calls, is not seen.
DW4_ID_VARS = ('v_a', 'v_o', 'v_i')
_DW4_DELETE_OK = re.compile(r'(?is)DELETE\s+FROM\s+[a-z_][\w.]*\s+([a-z_]\w*)\s+WHERE\s+\1\.[a-z_]\w*\s*=\s*(' + '|'.join(DW4_ID_VARS) + r')')


def teardown_delete_problems(text):
    t = re.sub(r'--[^\n]*', ' ', text)
    stmts = [x.strip() for x in t.split(';')]
    dels = [x[x.upper().index('DELETE'):] for x in stmts if re.search(r'(?i)(?<![\w$])DELETE(?![\w$])', x)]
    bad = [' '.join(d.split())[:120] for d in dels if not _DW4_DELETE_OK.fullmatch(d)]
    return bad + (['no DELETE statement found'] if not dels else [])


# --------------------------------------------------------------------------------------------- README (send list)
def readme(G, out):
    files = sorted(k.split(G.REL + '/', 1)[1] for k in out)
    md = {k.split(G.REL + '/', 1)[1]: md5(v) for k, v in out.items()}
    mig_md5 = md5(G.migration())
    stmt, tail, body, new_stmt, new_body = G.writer()
    muts = G.mutant_statements()
    mut_rows = '\n'.join(f"| `{k}` | {kind} | `{md5(bd) if bd is not None else 'trigger absent'}` |" for k, (kind, _, bd) in muts.items())
    return f"""# BACKLOG-4271 PR-B: upload writes each message and link once; link sort key (migrations {G.V1}, {G.V2})

**Generated by `gen.py`; do not hand-edit** this README, the migrations, the rollback or any `.sql` here. Nothing in this
folder has been sent to any database. The lane sends these files to the hosted test database (`kt-sql` only) in the
order below, one at a time, each at most once per before-note.

- `python3 -I gen.py check`: every generated file is current. `python3 -I gen.py selftest` (and `--control-green-ok`,
  which must exit 1): planted bases and patches stop the generator; the build and every mutant differ.
- `python3 -I gen.py md5`: body md5s. Writer: base `{G.WRITER_MD5}`, new `{md5(new_body)}`; trigger function
  `{md5(G.TRG_BODY)}`. Migration file md5s: {G.V1} `{mig_md5}`, {G.V2} `{md5(G.backfill())}`.

## Send list (hosted test database, `kt-sql`), with the expected answer

Every rolled-back call answers with one error: `{RESULT} {{json}}` (or a guard refusal). Read each unit's `pass` /
`verdict`. Expected: every unit `pass: true` on the build; every mutant unit `verdict: CAUGHT` with a `mutation` line.

| # | File | Class | Expected answer |
|---|---|---|---|
| 1 | `harness-sw-fixtures.sql` | rolled back | `fixture: {{deals: 2, scope: "all", enabled: true}}`; `db.writer_md5 = {G.WRITER_MD5}`, `db.scope_writer_md5 = {G.SCOPE_MD5}`, `db.sort_at_present = false`. Any other writer md5: STOP (the migration's pre-check would refuse too). |
| 2 | `harness-sw-structure.sql` | rolled back | `S0` `statuses_ok: true, answers: 15`; `apply: "ok"`, `writer_md5_after: {md5(new_body)}`; `S1` one_call two `applied` version 1, `keys {{links: 2, null: 0, mismatch: 0}}`; `S2` scope_call ok, `trigger_followed: true`, tomb `removed`; `S3` `verdict: CAUGHT` (`MUTATION APPLIED skeleton_back {G.WRITER_MD5}`); `S4` first and second run ok, `null_after: 0` (or `not_run` above 20,000 links); `S5` rollback ok, `writer_md5 {G.WRITER_MD5}`, `column_gone: true`, `old_writer_call` applied. A unit error here costs a fix, not the run: never cite this call as the controls passing. |
| 3 | `harness-sw-controls.sql` | rolled back | `DW2_parity`, `DW1`, `DW3`, `LC3`, `LC6`, `LVER`, `X2`: each `pass: true`. `DW2_parity`: `answers_equal`, `messages_equal`, `links_equal` all true. `DW1` delta `{{m_ins 50, m_upd 0, l_ins 50, l_upd 0}}`. `LC6` deltas a `{{10,0,10,0}}`, b `{{0,0,10,0}}`, c `{{0,10,0,10}}`, d `{{0,10,0,20}}` (m_ins, m_upd, l_ins, l_upd). |
| 4 | `harness-sw-mut-1.sql` | rolled back | `sentinel_build.pass_all: true`; `DW1_vs_skeleton_back` CAUGHT; `DW2_vs_upsert_bypass` CAUGHT. |
| 5 | `harness-sw-mut-2.sql` | rolled back | `sentinel_build.pass_all: true`; `DW3_vs_raw_rows` CAUGHT; `LC3_vs_no_trigger` CAUGHT. |
| 6 | `harness-sw-mut-3.sql` | rolled back | `sentinel_build.pass_all: true`; `LC6_vs_every_link` CAUGHT; `LVER_vs_bump_version` CAUGHT. |
| 7 | apply `{G.OUT_MIG}` on the hosted test database (committed; the lane's apply step, its own before-note) | commits | the post-check raises nothing. Needed before 8-13 and 6a. Variant (ii) only (below); in variant (i) the four earlier versions are applied first. |
| 8 | `two-session/dw4-pre.sql` | rolled back | `DW4_PRE` `writer_is_new: true`, `trigger: true`, switches `messages_upload: true`, `fixture_rows` all 0, `other_client_backends: 0`. |
| 9 | `two-session/dw4-setup.sql` | commits | last row `DW4_SETUP {{"deals": 2, ...}}`. |
| 10a | `two-session/dw4-s1-pn.sql` and `two-session/dw4-s2-p.sql`, started together (s1 first) | nothing committed (s1 raises, s2 rolled back) | THE NOT-BLOCKED CONTROL for pair p (before 10). s1: `RACE_BLOCK_NOT_SEEN pn (nothing committed)` after about 15 s; s2: `DW4_S2 {{"pair": "p", "error": null, "status": "applied", "overlap": true, "verdict": "NOT BLOCKED", "messages": 1, "mutation": null, "waited_ms": <n>, "links_on_d1": 0, "links_on_d2": 1}}`. PASS here: the verdict is vacuous, STOP. Send step 10 only after both answers of step 10a are in (s1-pn holds its lock about 15 s; a step 10 sent early can read NOT BLOCKED or NO RESULT, never a false PASS). |
| 10 | `two-session/dw4-s1-p.sql` and `two-session/dw4-s2-p.sql`, started together (s1 first), sent only after both answers of step 10a are in | s1 commits, s2 rolled back | s1: `RACE_BLOCKED_SEEN {{"pair": "p", "held_ms": <about 300>, ...}}`; s2: `DW4_S2 {{"verdict": "PASS", "overlap": true, "status": "applied", "messages": 1, "links_on_d1": 1, "links_on_d2": 1, "error": null}}`. A `NOT BLOCKED` verdict WITH an error starting `55P03` means session 2 WAS blocked but session 1 did not commit within session 2's lock_timeout (3 s): NO RESULT for pair p, not a writer defect; re-run the pair. |
| 11 | `two-session/dw4-s1-m.sql` and `two-session/dw4-s2-m.sql`, started together (s1 first) | s1 commits, s2 rolled back | s1: `RACE_BLOCKED_SEEN {{"pair": "m", ...}}`; s2: `DW4_S2 {{"verdict": "CAUGHT", "error": "23505 ...", "mutation": "MUTATION APPLIED plain_insert {md5(muts['plain_insert'][2])}"}}`. Shows only that the harness can see a 23505 in session 2: NOT the race control. |
| 11a | `two-session/dw4-s1-c.sql` and `two-session/dw4-s2-c.sql`, started together (s1 first) | s1 commits, s2 rolled back | THE RACE CONTROL. s1: `RACE_BLOCKED_SEEN {{"pair": "c", ...}}` (required); s2: `DW4_S2 {{"verdict": "CAUGHT", "overlap": true, "error": "23505 ...", "mutation": "MUTATION APPLIED check_then_insert {md5(muts['check_then_insert'][2])}"}}`. |
| 12 | `two-session/dw4-teardown.sql` | commits | last row `DW4_TEARDOWN {{...}}`; no `DW4_TEARDOWN_REMAINDER`. |
| 13 | `two-session/dw4-pre.sql` again | rolled back | `fixture_rows` all 0. |
| 6a | `harness-sw-backfill-timing.sql` (AFTER step 7: variant (ii) between 13 and 14, before the rollback; variant (i) after 7 and before {G.V2} is applied; its own before-note, below) | rolled back; SENT ONCE; up to {TIMING_CAP} | `T1_backfill_timing` `{{measured: true, synthetic_messages: {TIMING_MSGS}, synthetic_links: {TIMING_LINKS}, rows_locked_synthetic: {TIMING_LINKS}, rows_locked_keepr_test_own, rows_locked, rows_filled = rows_locked, backfill_ms, wal_bytes, null_after: 0, production_estimate: {{label: "{TIMING_LABEL}", factor: {TIMING_FACTOR}, backfill_ms, rows_locked, wal_bytes}}}}`, plus `db_bytes_start`, `db_bytes_end`. The production backfill card carries `production_estimate` with its label, `rows_locked_keepr_test_own` beside it (the measured figures include those links), the no-upload check and the NULL/mismatch read-back SELECT. A refusal (`REFUSED, nothing written`: {G.V1} not in the ledger, column, trigger or writer absent, or {G.V2} present), `measured: false`, a `unit_error`, or a statement-timeout error with no JSON: no figure; do not cite it, do not re-send without a fix. Written to take row locks only. The static check in `gen.py` reads the statements as text and refuses any statement kind not on its allow-list (so no LOCK, no schema change, no write to an unlisted table, no data-modifying WITH, no top-level SELECT ... INTO, no cursor, and every `pg_temp.call_as` query must be a SELECT literal). It does not parse SQL; it does not see what a function called from a SELECT does or the text an `EXECUTE <variable>` runs. |
| 14 | `rollback-{G.V1}.sql` (variant ii; right after 6a, or after 13 if 6a is skipped; its own before-note) | commits | no error. Undoes step 7: the deal writer back at `{G.WRITER_MD5}`, trigger, function and column dropped, ledger rows {G.V1} / {G.V2} removed. |
| 15 | `readback-after-rollback-{G.V1}.sql` (variant ii) | rolled back (read only) | one row `READBACK_4271SW {{"pass": true, "writer_md5": "{G.WRITER_MD5}", "trigger_absent": true, "function_absent": true, "column_absent": true, "ledger_rows": []}}`. |

**Step 7 leaves the hosted test database's ledger at {G.V1}.** Its ledger stops at 20261217120000 today, below the
unapplied 20261220100000. A row at {G.V1} above it makes the
BACKLOG-4284 rollbacks (`rollback-20261217*.sql`) refuse there. The lane chooses one variant before step 7:

- **Variant (i), ledger kept in order:** apply 20261220100000 on the
  hosted test database first (each the owning lane's apply step and before-note), then 7-13. 14-15 optional: without
  them {G.V1} stays applied, and every upload on the hosted test database runs the new writer from step 7 on.
- **Variant (ii), undone after the sitting:** 7-13, then 14 and 15 at once. The window in which every upload on the
  hosted test database runs the new writer (and the trigger fires on every message time change) is step 7 to step 14.
  `rollback-{G.V1}.sql` refuses if any version above {G.V2} is in the ledger, so no other lane applies a later version
  inside that window.

Session 1 that never sees session 2 blocked raises `RACE_BLOCK_NOT_SEEN` and commits nothing: NO RESULT, re-run that pair
only. A session 2 with `overlap: false` is NO RESULT. Every pair needs its message absent at the start (session 1 refuses,
session 2 answers `NO RESULT` `pre-state`): after any committed pair, re-run a pair only after 12, 13, 8 and 9.

**Step 6a before-note (to 247), every item named:**

- Tables touched, all rolled back: auth.users, users, organizations, organization_members, organization_plans,
  member_addons, cloud_autosave_settings, cloud_deals (fixture rows), the cloud_release_switches row (UPDATE, a row lock
  held for the whole call), cloud_messages ({TIMING_MSGS} synthetic rows), cloud_message_links ({TIMING_LINKS} synthetic rows,
  then the backfill's UPDATE of every NULL link, the hosted test database's own pre-{G.V1} links included).
- Row locks on the hosted test database's own NULL links (every link written before step 7): an upload touching one waits
  until the call ends. Send at a time with no founder hand test.
- Expected time: unmeasured; the synthetic inserts and the backfill are expected to take well under {TIMING_CAP}; the call is
  bounded at {TIMING_CAP} (statement_timeout, SET LOCAL).
- Database size read before and after, in separate read-only calls: `SELECT pg_database_size(current_database());`.
- `pg_stat_statements` reset after the call (`SELECT pg_stat_statements_reset();`).
- Unknowns, stated: the Management API query endpoint's server-side time limit is UNTRACED (`kt-sql`'s own client cap is
  `curl -m 300`); whether `SET LOCAL session_replication_role` runs under the `kt-sql` role on the hosted test database
  is UNTRACED, though step 1's fixture uses it too, so step 1's answer settles it. A failure there answers
  `measured: false`, not a partial figure.

## Controls

| Control | Asserts | Mutation (installed in its own unit) | The likely wrong build it catches |
|---|---|---|---|
| DW-1 | a fresh upload of 50 new messages: inserts 50 / updates 0 on messages and on links (this transaction's counters) | `skeleton_back`: the 20261203100000 body | the double write itself |
| DW-2 | the old writer and the new writer give identical answers and identical stored rows (every column but ids and sort_at) over eight cases: a key twice, two deals, unchanged re-sync, stale base, link removed and restored, tombstone, review-queue row, text without a thread key | `upsert_bypass`: the link written by `ON CONFLICT DO UPDATE`, never through `_cloud_row_status` | a single upsert that skips the applied / unchanged / conflict decision (stale base and unchanged rows answer `applied`) |
| DW-3 | refused rows and accepted rows in one call: refused answers as before, no message row for a refused key, inserts 2 / updates 0 | `raw_rows`: the key-order insert reads every row, refused ones included | refusal moved after the insert (an invalid time fails the whole call; a review-queue row leaves a message) |
| DW-4 | two sessions write the same new message to two deals: no 23505, no deadlock, one message, one link each | `check_then_insert` (the race control, pair c): `WHERE NOT EXISTS` in place of the conflict arm; `plain_insert` (pair m): the conflict arm removed, which only shows the harness can see a 23505 in session 2 | an insert that checks for the key first and so misses another upload's uncommitted insert |
| L-C3 | every link's sort_at equals its message's coalesce(sent_at, received_at, created_at) after writes through the real deal writer and the real scope writer; five pinned links moved | `no_trigger`: the trigger dropped | a writer that sets the key only on the link it writes; other deals' links keep the old key |
| L-C6 | write counts per step: new on D1, same on D2, content change, time change (time change: 10 writer link updates + 10 trigger updates, no more) | `every_link`: the trigger without its `sort_at IS DISTINCT FROM` filter | a trigger that rewrites the link the writer has just written (an extra non-HOT write per link once the index exists) |
| L-VER | a time change through the deal writer and through the scope writer leaves every column of the other deal's links but sort_at unchanged (version, updated_at, hash, state) | `bump_version`: the trigger bumps version and updated_at | a trigger that makes a derived key look like a desktop change (a version bump answers `conflict` to the next stale base) |
| X2 | the backfill fills NULL keys, leaves none, and a second run changes nothing | none: the migration's own post-check raises on a NULL or mismatched key | |

Mutant bodies (md5 read back from `pg_proc` before the control runs):

| Mutant | Installs | md5 |
|---|---|---|
{mut_rows}

Known limits, stated before any run:

- **L-VER cannot see an `updated_at` bump by itself.** `now()` is the transaction's start time, so a bump inside one call
  writes the value the row already has. The mutant bumps version too, and version is what turns it red.
- **The trigger's WHEN clause is not covered by L-C6.** Removing it makes the trigger run on every content update, but the
  `sort_at IS DISTINCT FROM` filter then updates nothing, so no counter moves. The WHEN clause saves a function call, not a
  write.
- **What DW-4 shows, and what it does not.** It shows that a concurrent duplicate upload of the same new message to
  another deal ends clean: blocked behind the first session, no error, one message, a link on each deal (pair p). It
  shows that the harness catches a check-then-insert race (pair c). It does NOT show that the row lock is needed: a
  writer without `FOR UPDATE` (both `MSG:keyorder_lock` and `MSG:message` removed) still blocks at the key-order
  `INSERT ... ON CONFLICT DO NOTHING`, which waits on the first session's uncommitted row with the same unique key, so
  pair p passes without either lock. No DW-4 pair covers either lock.
- **DW-4's mutant is not the plan's.** The plan named "drop the message FOR UPDATE". That mutant is vacuous for the
  reason above (the unique-key conflict wait blocks session 2 with or without it). Not run. `check_then_insert` is the race control:
  one session alone never inserts an existing key (its check sees it), so only the overlap of pair c turns it red.
  `plain_insert` raises 23505 on any existing key with no overlap at all (DW-2 kills it single-session); pair m only
  shows the harness can see a 23505 in session 2. `check_then_insert` is run in pair c only, not single-session.
- **No control covers a key-order lock regression** (a deadlock on two existing messages sent in opposite row order to
  two deals). The lock statement is today's except the accepted-only filter. Recorded, not required.
- **The backfill fails closed under a concurrent upload; it does not absorb one.** An upload that fills a NULL key
  between its count and its UPDATE makes `updated <> NULL before` and it raises; an upload touching two or more old
  links can deadlock with it (the backfill locks links in table order with no message lock), and either side may be the
  victim. Both roll back whole. Nothing but the operator enforces "no upload running". The migration's header says
  this.
- **The timing run (6a) times synthetic rows at a quarter of production size.** Messages and links are inserted directly
  with triggers off; the WAL figure is the whole database's during the backfill; `backfill_ms` and `wal_bytes` also cover
  the hosted test database's own NULL links (`rows_locked_keepr_test_own`). The x{TIMING_FACTOR} figures are a linear
  extrapolation, not a measurement at production size.
- **DW-4 has run** on the hosted test database (2026-12-20): pn NOT BLOCKED, p PASS, m CAUGHT, c CAUGHT. A result
  holds for the file md5s it was sent with; a file whose md5 below differs from the one sent has not been run.

## Files

| File | md5 |
|---|---|
""" + '\n'.join(f"| `{f}` | `{md[f]}` |" for f in files if f != 'README.md') + "\n"
