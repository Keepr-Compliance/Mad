"""BACKLOG-4273 (K5): WB-P, the two-session pair for the busy bound at LOCK:settings_first (M2 20261203110000 :706-711),
with its two twins (review plan-sr-review.md §2 "WB-P"; plan Revision 2 R2.2). DRY-RUN DATABASE ONLY, outside CI, recorded
evidence. Not the shared kit (the kit's K-I pair commits session 1 as soon as session 2 is seen blocked; this pair needs a
hold past the bound): every file is generated here and checked here.

Files (two-session/, generated; do not hand-edit):
  wbp-setup.sql     COMMITS. One test owner A (fx4273wbp-<run>-a@example.test), its organization, membership, plan,
                    add-on, Keepr Cloud on, one deal, its My items list and one todo through the real producers; one
                    mcp:todos connection with a known access-token digest (SUBSTITUTE S-W5: written directly). Refuses when
                    any tagged row exists. Its last row: WBP_SETUP item <md5 of the todo row> ...
  wbp-pre.sql       rolled back (reads). The pair precondition: A and the connection in place, no other session of this
                    pair alive (advisory keys 4273/1 and 4273/2 free), no other active client backend.
  wbp-s1.sql        rolled back, session 1 of every pair: takes A's cloud_autosave_settings row FOR UPDATE, waits until
                    session 2 (advisory key 4273/2) is blocked by it (at most 15 s, else NOT SEEN), then until it is no longer
                    blocked (at most 8 s), reports held_ms and what session 2 held, and ends in its RAISE.
  wbp-s2.sql        rolled back, session 2 of the pristine pair: lock_timeout 20s, statement_timeout 25s (its own); waits
  wbp-s2-t1.sql     (in the database: advisory key 4273/1 held by a backend that holds a transaction id) until session 1
  wbp-s2-t2.sql     holds its lock; calls mcp_update_todo as the portal does (anon); reports the answer, the call's
                    duration and what it wrote; ends in its RAISE. The twins first install, INSIDE their own rolled-back
                    transaction, _mcp_todo_call without :706's bound (t1) or without :709-711's handler (t2), proven by
                    the body md5 before the call.
  wbp-rehearse.sql  rolled back. The setup's and the teardown's statements byte for byte, with ONE uncontended update
                    between them through session 2's exact call fragment (it must answer applied); sent once before the setup
                    (build review B6), so the committing texts have run once before they commit.
  wbp-teardown.sql  COMMITS. Removes what the setup made (organization, account and its rows by cascade, public.users, the
                    OAuth client, an activity-log backstop); asserts that nothing tagged remains; a remainder raises and
                    nothing is removed.
  The database fingerprint before the setup and after the teardown is m1's races/fp-db.sql (already sent on this database),
  compared with m1's `gen.py fpdb`.

  python3 -I wbp.py                     write the files and README.md
  python3 -I wbp.py check               regenerate in memory; exit 1 if a file differs or a rule below is red
  python3 -I wbp.py report <variant> <s1.out> <s2.out>   PASS / FAIL (pristine), CAUGHT / MISSED (twins), NO RESULT
  python3 -I wbp.py pre <pre.out>       OK / NOT OK
  python3 -I wbp.py rehearse <out>      OK / NOT OK (wbp-rehearse.sql: setup, one applied call, teardown, all rolled back)
  python3 -I wbp.py setup <setup.out>   OK / NOT OK (prints the setup's item md5)
  python3 -I wbp.py teardown <td.out>   OK / NOT OK
  python3 -I wbp.py selftest            the reporter's and the checks' own cases (canned answers; each case through applied())
"""
import hashlib
import json
import os
import re
import sys
import importlib.util as _ilu

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(FOLDER, '..', '..', '..'))
MIG_DIR = os.path.join(REPO, 'supabase', 'migrations')
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()


def _load(name, path):
    spec = _ilu.spec_from_file_location(name, path)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MU = _load('mutants4271w_wbp', os.path.join(FOLDER, 'mutants.py'))
CS = _load('call_shape_wbp', os.path.join(REPO, 'supabase', 'tests', 'backlog-4263-sync2-t', 'call_shape.py'))

TAG = 'fx4273wbp'
OWNER_LIKE = f'{TAG}-%-a@example.test'
NAS = 'bbde4ef0aae0710f8ce0c22454224882'           # the dry-run database marker (md5 of a user id there)
HOSTED_SPLIT = ("'53a38518'", "'7695375e2e8695625a20a77a'")   # the hosted marker, never whole in a file
PIN_CALL = '24dc57e7e421bf61eb49e5a51a14436a'      # _mcp_todo_call as M2 deploys it (model.FIXTURE_PRODUCERS)
PROD_PINS = {
    'public.assign_member_addon(uuid,uuid,text,boolean,timestamp with time zone)': 'bb7adef0e33e289adb26588ab2bacc73',
    'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)': '4af58ae42a0b2bb90deec5793599f704',
    'public.cloud_upsert_deal(uuid,jsonb)': '49fe9c6b681dadbc5311c30f4d2f472d',
    'public.cloud_todo_push(uuid,uuid,text,jsonb)': '300de7ee13eeffb029773b1c41a900b7',
    'public.mcp_update_todo(text,bytea,text,text,jsonb,text)': '6e1b1653dea3374900d9a1cf8587323b',
    'public._mcp_todo_call(text,bytea,text,text,jsonb)': PIN_CALL,
}
RES = f'https://{TAG}.example.test/api/mcp'
REDIR = 'https://chatgpt.com/connector_platform_oauth_redirect'
K1, K2 = (4273, 1), (4273, 2)                        # advisory transaction keys: session 1, session 2
S1_WAIT_S, S1_HOLD_S, S2_WAIT_S = 15, 8, 15
S2_LOCK_TIMEOUT, S2_STATEMENT_TIMEOUT = '20s', '25s'
WINDOW_MS = (1900, 2600)                             # the bound's PASS window (review §2)
BUSY = {'ok': False, 'error': 'busy'}
# one line: call-shape-4263.test.ts reads it
WBP_FILE_CLASSES = {'two-session/wbp-setup.sql': 'commits', 'two-session/wbp-pre.sql': 'rolled_back', 'two-session/wbp-s1.sql': 'rolled_back', 'two-session/wbp-s2.sql': 'rolled_back', 'two-session/wbp-s2-t1.sql': 'rolled_back', 'two-session/wbp-s2-t2.sql': 'rolled_back', 'two-session/wbp-teardown.sql': 'commits', 'two-session/wbp-rehearse.sql': 'rolled_back'}
FILE_CLASSES = {k.split('/', 1)[1]: v for k, v in WBP_FILE_CLASSES.items()}
VARIANTS = {'pristine': 'wbp-s2.sql', 'twin1': 'wbp-s2-t1.sql', 'twin2': 'wbp-s2-t2.sql'}

OWNER = f"(SELECT u.id FROM auth.users u WHERE u.email LIKE '{OWNER_LIKE}')"
DIGEST = f"sha256(convert_to('{TAG}-at-' || {OWNER}::text, 'UTF8'))"
ITEM = (f"(SELECT t.id FROM public.cloud_deal_checklist_items t WHERE t.owner_user_id = {OWNER} AND t.local_item_id = '{TAG}-i1')")
CONN = f"(SELECT c.id FROM public.mcp_connections c WHERE c.user_id = {OWNER} AND c.resource = '{RES}')"
CLIENT = f"'kpr_c_{TAG}_' || substr(md5({OWNER}::text), 1, 12)"
ITEM_FP = f"(SELECT md5(t::text) FROM public.cloud_deal_checklist_items t WHERE t.id = {ITEM})"
HIST_N = f"(SELECT count(*) FROM public.cloud_todo_history h WHERE h.owner_user_id = {OWNER})"
LOG_N = f"(SELECT count(*) FROM public.mcp_call_log l WHERE l.user_id = {OWNER})"


# ---------------------------------------------------------------------------------------------------- the twins
def twin_bodies():
    """{variant: (header, body, tag)} of _mcp_todo_call: pristine (the last body, = PIN_CALL) and the two twins, each an
    exact-string edit that matches once (mutants.apply_edits raises otherwise)"""
    hdr, body, tag, _v = MU.last_statements(MIG_DIR, {'_mcp_todo_call'})['_mcp_todo_call']
    if md5(body) != PIN_CALL:
        raise ValueError(f'_mcp_todo_call last body {md5(body)} is not the pin {PIN_CALL}')
    b1, _ = MU.apply_edits('wbp-twin1', body, [(
        "    v_lt0 := current_setting('lock_timeout');\n    PERFORM set_config('lock_timeout', '2s', true);\n    BEGIN\n",
        "    v_lt0 := current_setting('lock_timeout');\n    PERFORM 1;\n    BEGIN\n")])
    b2, _ = MU.apply_edits('wbp-twin2', body, [(
        "/*LOCK:settings_first*/\n    EXCEPTION WHEN lock_not_available THEN\n      PERFORM set_config('lock_timeout', v_lt0, true);\n"
        "      RETURN public._mcp_refuse('busy');\n    END;\n",
        "/*LOCK:settings_first*/\n    END;\n")])
    return {'pristine': (hdr, body, tag), 'twin1': (hdr, b1, tag), 'twin2': (hdr, b2, tag)}


# ---------------------------------------------------------------------------------------------------- texts
def header(name, what, commits):
    return (f"-- {name} (generated by supabase/tests/backlog-4271-w/two-session/wbp.py; do not hand-edit)\n"
            "-- DRY-RUN DATABASE ONLY. Its guard refuses the hosted test database and any database without the dry-run marker;\n"
            "-- it must never be run on production. BACKLOG-4273 K5, WB-P (the busy bound at LOCK:settings_first, M2 :706-711).\n"
            + ("-- COMMITS (the lane's holder sends it; see nas-plan.md).\n" if commits else
               "-- Ends in its RAISE: nothing it does persists (a killed or failed call is rolled back by the server).\n")
            + ''.join(f'-- {x}\n' for x in what))


def guard(ledger=True):
    led = ("  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261203110000') THEN\n"
           "    RAISE EXCEPTION 'harness-wr-wbp refuses to run: 20261203110000 is not applied';\n  END IF;\n") if ledger else ''
    return ("SET LOCAL lock_timeout = '3s';\nSET LOCAL statement_timeout = '3s';\nDO $guard4273wbp$\nDECLARE n bigint := 0;\nBEGIN\n"
            "  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN\n"
            "    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;\n  END IF;\n"
            "  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN\n"
            "    RAISE EXCEPTION 'harness-wr-wbp refuses to run: TEST DATABASE ONLY (production tracker rows present)';\n  END IF;\n"
            f"  IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = ({HOSTED_SPLIT[0]} || {HOSTED_SPLIT[1]})) THEN   /*REFUSE:hosted*/\n"
            "    RAISE EXCEPTION 'harness-wr-wbp refuses to run: the hosted test database (its marker is present); dry-run database only';\n  END IF;\n"
            f"  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '{NAS}') THEN\n"
            "    RAISE EXCEPTION 'harness-wr-wbp refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)';\n  END IF;\n"
            + led + "END\n$guard4273wbp$;\n")


def pins_check(who):
    return ''.join(f"  IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{s}')) IS DISTINCT FROM '{m}' THEN\n"
                   f"    RAISE EXCEPTION '{who} refuses: % is not at body %', '{s}', '{m}';\n  END IF;\n" for s, m in PROD_PINS.items())


HELPERS = ("  EXECUTE $hk$CREATE FUNCTION pg_temp.call_as(u uuid, q text, r text) RETURNS text LANGUAGE plpgsql AS $h$\n"
           "DECLARE j jsonb;\nBEGIN\n  BEGIN\n"
           "    PERFORM set_config('request.jwt.claims', json_build_object('sub', u, 'role', r)::text, true);\n"
           "    PERFORM set_config('request.jwt.claim.sub', coalesce(u::text, ''), true);\n"
           "    PERFORM set_config('request.jwt.claim.role', r, true);\n"
           "    EXECUTE format('SET LOCAL ROLE %I', r);\n    EXECUTE q INTO j;\n    EXECUTE 'RESET ROLE';\n"
           "    PERFORM set_config('request.jwt.claims', '', true);\n    PERFORM set_config('request.jwt.claim.sub', '', true);\n"
           "    PERFORM set_config('request.jwt.claim.role', '', true);\n    RETURN coalesce(j::text, 'null');\n"
           "  EXCEPTION WHEN OTHERS THEN\n    EXECUTE 'RESET ROLE';\n    PERFORM set_config('request.jwt.claims', '', true);\n"
           "    PERFORM set_config('request.jwt.claim.sub', '', true);\n    PERFORM set_config('request.jwt.claim.role', '', true);\n"
           "    RETURN 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);\n  END;\nEND $h$$hk$;\n"
           "  EXECUTE $hk$CREATE FUNCTION pg_temp.fx_check(name text, ok boolean) RETURNS void LANGUAGE plpgsql AS $k$\n"
           "BEGIN IF ok IS NOT TRUE THEN RAISE EXCEPTION 'FIXTURE_CHECK %', name; END IF; END $k$$hk$;\n")


def j(q):
    return f"(pg_temp.call_as(current_setting('fx.a')::uuid, {q}, 'authenticated'))::jsonb"


def setup():
    return header('wbp-setup.sql', ['One test owner A with its rows (real producers) and one mcp:todos connection (substitute S-W5). Undo: wbp-teardown.sql.',
                                    'Refuses when any tagged row exists. Last row: WBP_SETUP item <md5> hist <n> log 0.'], True) + guard() + setup_do() + "SELECT current_setting('fx.out');\n"


def setup_do():
    """the setup's statement and DO block (wbp-setup.sql and wbp-rehearse.sql hold these bytes)"""
    lit = lambda s: s.replace("'", "''")
    deal = (f"SELECT to_jsonb(public.cloud_upsert_deal(current_setting(''fx.a'')::uuid, jsonb_build_object(''source_install_id'', current_setting(''fx.ia''), "
            f"''local_id'', ''{TAG}-d'', ''content_hash'', encode(sha256(convert_to(''{TAG}-d'', ''UTF8'')), ''hex''), "
            f"''property_address'', ''WB-P Street'', ''status'', ''active'')))")
    push = (f"SELECT to_jsonb(public.cloud_todo_push(current_setting(''fx.a'')::uuid, current_setting(''fx.ia'')::uuid, NULL, jsonb_build_array("
            f"jsonb_build_object(''op_id'', gen_random_uuid(), ''kind'', ''create_checklist'', ''deal_id'', current_setting(''fx.d''), "
            f"''local_id'', ''{TAG}-l'', ''template_id'', ''keepr:my-items'', ''template_name'', ''My items''), "
            f"jsonb_build_object(''op_id'', gen_random_uuid(), ''kind'', ''create_item'', ''deal_id'', current_setting(''fx.d''), "
            f"''checklist_local_id'', ''{TAG}-l'', ''local_id'', ''{TAG}-i1'', ''title'', ''Call the lender''))))")
    return f"""SET LOCAL statement_timeout = '25s';
DO $wsetup4273$
BEGIN
  IF EXISTS (SELECT 1 FROM auth.users u WHERE u.email LIKE '{TAG}-%') OR EXISTS (SELECT 1 FROM public.organizations o WHERE o.slug LIKE '{TAG}-%')
     OR EXISTS (SELECT 1 FROM public.cloud_deals d WHERE d.local_transaction_id LIKE '{TAG}-%')
     OR EXISTS (SELECT 1 FROM public.mcp_oauth_clients k WHERE k.client_id LIKE 'kpr!_c!_{TAG}!_%' ESCAPE '!') THEN   /*WBP:rerun*/
    RAISE EXCEPTION 'wbp setup refuses: tagged rows already exist (send wbp-teardown.sql first)';
  END IF;
{pins_check('wbp setup')}{HELPERS}  PERFORM set_config('fx.run', gen_random_uuid()::text, true);
  PERFORM set_config('fx.a', gen_random_uuid()::text, true);
  PERFORM set_config('fx.o', gen_random_uuid()::text, true);
  PERFORM set_config('fx.ia', gen_random_uuid()::text, true);
  -- set directly (no SQL producer): the user, its organization, membership and plan (as the stage fixture and m1's race setup)
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (current_setting('fx.a')::uuid, '{TAG}-' || left(current_setting('fx.run'), 8) || '-a@example.test', 'authenticated', 'authenticated',
          '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (current_setting('fx.a')::uuid, '{TAG}-' || left(current_setting('fx.run'), 8) || '-a@example.test', 'email', current_setting('fx.a'), 'WB-P 4273') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (current_setting('fx.o')::uuid, 'WB-P 4273', '{TAG}-' || left(current_setting('fx.run'), 12));
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
  VALUES (gen_random_uuid(), current_setting('fx.o')::uuid, current_setting('fx.a')::uuid, 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (current_setting('fx.o')::uuid, (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
  SET LOCAL session_replication_role = origin;
  -- the real producers: the add-on (service_role), Keepr Cloud on, one deal, its My items list and one todo (the desktop)
  PERFORM pg_temp.fx_check('addon assigned', (pg_temp.call_as(NULL,
    'SELECT public.assign_member_addon(current_setting(''fx.o'')::uuid, current_setting(''fx.a'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)',
    'service_role'))::jsonb ->> 'state' = 'assigned');
  PERFORM pg_temp.fx_check('autosave enabled', {j("'SELECT to_jsonb(public.set_my_cloud_autosave(current_setting(''fx.a'')::uuid, true, 1, NULL))'")} ->> 'success' = 'true');
  PERFORM pg_temp.fx_check('deal applied', {j("'" + deal + "'")} -> 'results' -> 0 ->> 'status' = 'applied');
  PERFORM set_config('fx.d', (SELECT d.id FROM public.cloud_deals d WHERE d.owner_user_id = current_setting('fx.a')::uuid AND d.local_transaction_id = '{TAG}-d')::text, true);
  PERFORM pg_temp.fx_check('list and todo added', (SELECT bool_and(e ->> 'status' = 'added') AND count(*) = 2
                                                    FROM jsonb_array_elements({j("'" + push + "'")} -> 'results') e));
  -- SUBSTITUTE S-W5: the OAuth client, one mcp:todos connection (openai) and its access token, written directly so that the
  -- token's digest is known to session 2 (the real exchange makes a random token and a connect notice row)
  INSERT INTO public.mcp_oauth_clients (client_id, client_name, redirect_uris, ip_sha256)
  VALUES ('kpr_c_{TAG}_' || substr(md5(current_setting('fx.a')), 1, 12), 'WB-P 4273 app', ARRAY['{REDIR}'], sha256(convert_to('{TAG}-ip', 'UTF8')));
  INSERT INTO public.mcp_connections (user_id, client_id, provider, client_name, redirect_uri, resource, scope, notice_version, status, activated_at)
  VALUES (current_setting('fx.a')::uuid, 'kpr_c_{TAG}_' || substr(md5(current_setting('fx.a')), 1, 12), 'openai', 'WB-P 4273 app', '{REDIR}', '{RES}',
          'mcp:todos', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id), 'active', now());
  INSERT INTO public.mcp_tokens (token_sha256, connection_id, kind, pepper_version, issued_at, expires_at)
  VALUES (sha256(sha256(convert_to('{TAG}-at-' || current_setting('fx.a'), 'UTF8'))), {CONN}, 'access',
          (SELECT s.pepper_version FROM public.mcp_settings s WHERE s.id), now(), now() + interval '1 day');
  PERFORM pg_temp.fx_check('the pair state', (SELECT count(*) FROM auth.users u WHERE u.email LIKE '{OWNER_LIKE}') = 1
    AND (SELECT enabled FROM public.cloud_autosave_settings WHERE user_id = {OWNER}) AND {ITEM} IS NOT NULL AND {CONN} IS NOT NULL
    AND {HIST_N} >= 1 AND {LOG_N} = 0);
  PERFORM set_config('fx.out', 'WBP_SETUP item ' || {ITEM_FP} || ' hist ' || {HIST_N} || ' log ' || {LOG_N}, true);
END
$wsetup4273$;
"""


def pre():
    keys = f"(SELECT count(*) FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.classid = {K1[0]} AND l.objid IN ({K1[1]}, {K2[1]}))"
    body = f"""SET LOCAL statement_timeout = '10s';
DO $wpre4273$
BEGIN
  RAISE EXCEPTION 'WBP_PRE %', jsonb_build_object(
    'owners', (SELECT count(*) FROM auth.users u WHERE u.email LIKE '{OWNER_LIKE}'),
    'settings_enabled', (SELECT enabled FROM public.cloud_autosave_settings WHERE user_id = {OWNER}),
    'connection_active', (SELECT status = 'active' FROM public.mcp_connections WHERE id = {CONN}),
    'token_valid', (SELECT count(*) FROM public.mcp_tokens t WHERE t.token_sha256 = sha256({DIGEST}) AND t.kind = 'access' AND t.expires_at > now() + interval '10 minutes'),
    'item', {ITEM_FP}, 'hist', {HIST_N}, 'log', {LOG_N},
    'call_body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_todo_call(text,bytea,text,text,jsonb)')),
    'pair_keys_held', {keys},
    'other_active_backends', (SELECT count(*) FROM pg_catalog.pg_stat_activity a
                               WHERE a.pid <> pg_catalog.pg_backend_pid() AND a.state = 'active' AND a.backend_type = 'client backend'),
    'idle_in_transaction', (SELECT count(*) FROM pg_catalog.pg_stat_activity a
                             WHERE a.pid <> pg_catalog.pg_backend_pid() AND a.state IN ('idle in transaction', 'idle in transaction (aborted)')
                               AND a.backend_type = 'client backend'));
END
$wpre4273$;
"""
    return header('wbp-pre.sql', ['The pair precondition, sent alone before the first pair: reads only. Read with: wbp.py pre <out>'], False) + guard() + body


def s1():
    body = f"""SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '30s';
DO $ws14273$
-- WB-P session 1 (advisory key {K1[0]}/{K1[1]})
DECLARE
  v_a uuid := {OWNER};
  v_s2 integer;
  t_lock timestamptz;
  t_seen timestamptz;
  t_rel timestamptz;
  v_on text;
  v_rel boolean := false;
  r jsonb;
BEGIN
  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'WBP_S1 %', jsonb_build_object('refused', 'isolation ' || current_setting('transaction_isolation'));
  END IF;
  IF v_a IS NULL OR NOT pg_catalog.pg_try_advisory_xact_lock({K1[0]}, {K1[1]}) THEN
    RAISE EXCEPTION 'WBP_S1 %', jsonb_build_object('refused', CASE WHEN v_a IS NULL THEN 'no tagged owner' ELSE 'another session 1 holds its key' END);
  END IF;
  -- the hold: A's settings row, the lock LOCK:settings_first (M2 :708) asks FOR SHARE
  PERFORM 1 FROM public.cloud_autosave_settings x WHERE x.user_id = v_a FOR UPDATE;   /*WBP:hold*/
  t_lock := clock_timestamp();
  -- session 2 is the backend holding key {K2[0]}/{K2[1]}; wait until it is blocked by this backend (pg_locks and
  -- pg_blocking_pids read the lock manager now; no statistics snapshot is involved)
  LOOP
    SELECT l.pid INTO v_s2 FROM pg_catalog.pg_locks l
     WHERE l.locktype = 'advisory' AND l.classid = {K2[0]} AND l.objid = {K2[1]} AND l.granted AND l.pid <> pg_catalog.pg_backend_pid() LIMIT 1;
    EXIT WHEN v_s2 IS NOT NULL AND pg_catalog.pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(v_s2));
    EXIT WHEN clock_timestamp() - t_lock > interval '{S1_WAIT_S} seconds';
    PERFORM pg_catalog.pg_sleep(0.01);
  END LOOP;
  IF v_s2 IS NULL OR NOT (pg_catalog.pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(v_s2))) THEN
    RAISE EXCEPTION 'WBP_S1 %', jsonb_build_object('seen', false, 's2_pid', v_s2, 'waited_ms', round(extract(epoch FROM clock_timestamp() - t_lock) * 1000));
  END IF;
  t_seen := clock_timestamp();
  v_on := (SELECT string_agg(DISTINCT n.nspname || '.' || c.relname, ',') FROM pg_catalog.pg_locks l
             JOIN pg_catalog.pg_class c ON c.oid = l.relation JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE l.pid = v_s2 AND l.locktype = 'tuple' AND l.granted);
  -- hold until session 2 is no longer blocked by this backend (its own bound ends its wait), at most {S1_HOLD_S} s
  LOOP
    IF NOT (pg_catalog.pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(v_s2))) THEN
      v_rel := true;
      EXIT;
    END IF;
    EXIT WHEN clock_timestamp() - t_seen > interval '{S1_HOLD_S} seconds';
    PERFORM pg_catalog.pg_sleep(0.01);
  END LOOP;
  t_rel := clock_timestamp();
  r := jsonb_build_object('seen', true, 's2_pid', v_s2, 'tuple_lock_on', v_on,
         'seen_after_ms', round(extract(epoch FROM t_seen - t_lock) * 1000), 'released', v_rel,
         'held_ms', round(extract(epoch FROM t_rel - t_seen) * 1000));
  RAISE EXCEPTION 'WBP_S1 %', r;
END
$ws14273$;
"""
    return header('wbp-s1.sql', [f'Session 1 of every WB-P pair: holds A\'s settings row FOR UPDATE until session 2 is seen blocked (at most {S1_WAIT_S} s),',
                                 f'then until session 2 is no longer blocked (at most {S1_HOLD_S} s). Read with: wbp.py report <variant> <s1.out> <s2.out>'], False) + guard() + body


CALL_TEXT = (f"format('SELECT public.mcp_update_todo(%L, %L::bytea, %L, %L, %L::jsonb, NULL)', current_setting('fx.secret'), {DIGEST}, '{RES}', "
             f"{ITEM}::text, '{{\"done\":true}}')")
CALL_BEGIN, CALL_END = '  -- WBP:call (built before the role switch', '  t1 := clock_timestamp();\n'


def call_fragment():
    """the call as the portal makes it, ONE text for session 2 (all three variants) and the rehearsal (build review B5, B6):
    the call text, which reads auth.users and cloud_deal_checklist_items, is built first as the session's own role; after
    SET LOCAL ROLE anon nothing but the finished text runs (wbp.py check: rule ROLE-READ)"""
    return (f"{CALL_BEGIN}, as the session's own role: it reads auth.users and cloud_deal_checklist_items, which anon cannot)\n"
            f"  v_call := {CALL_TEXT};\n"
            "  -- the call as the portal makes it (anon, the portal secret, the access token's digest); after the role switch only\n"
            "  -- the finished text runs\n"
            "  t0 := clock_timestamp();\n"
            "  BEGIN\n"
            "    PERFORM set_config('request.jwt.claims', '{\"role\":\"anon\"}', true);\n"
            "    PERFORM set_config('request.jwt.claim.role', 'anon', true);\n"
            "    EXECUTE 'SET LOCAL ROLE anon';\n"
            "    EXECUTE v_call INTO v_ans;\n"
            "    EXECUTE 'RESET ROLE';\n"
            "  EXCEPTION WHEN OTHERS THEN\n"
            "    EXECUTE 'RESET ROLE';\n"
            "    v_err := SQLSTATE || ' ' || left(SQLERRM, 200);\n"
            "  END;\n"
            f"{CALL_END}")


def fragment_of(text):
    """the call fragment as it stands in a generated file (None when absent)"""
    a = text.find(CALL_BEGIN)
    b = text.find(CALL_END, a)
    return text[a:b + len(CALL_END)] if a >= 0 and b >= 0 else None


def s2(variant):
    hdr, body, tag = twin_bodies()[variant]
    if '$mutw$' in body:
        raise ValueError('the install tag is in the body')
    want = md5(body)
    install = (f"  EXECUTE $mutw${hdr}{body}{tag}$mutw$;   /*WBP:twin*/\n" if variant != 'pristine' else '')
    words = {'pristine': '_mcp_todo_call as deployed (its body md5 is asserted; nothing is installed)',
             'twin1': 'twin 1: _mcp_todo_call without the 2 s bound before LOCK:settings_first (M2 :706), installed in this transaction only',
             'twin2': 'twin 2: _mcp_todo_call without the lock_not_available handler of LOCK:settings_first (M2 :709-711), installed in this transaction only'}[variant]
    text = f"""SET LOCAL lock_timeout = '{S2_LOCK_TIMEOUT}';
SET LOCAL statement_timeout = '{S2_STATEMENT_TIMEOUT}';
DO $ws24273$
-- WB-P session 2, {variant} (advisory key {K2[0]}/{K2[1]})
DECLARE
  v_s1 integer;
  t_w timestamptz := clock_timestamp();
  t0 timestamptz;
  t1 timestamptz;
  v_ans text;
  v_err text;
  v_call text;
  v_inst boolean;
  r jsonb;
BEGIN
  IF NOT pg_catalog.pg_try_advisory_xact_lock({K2[0]}, {K2[1]}) THEN
    RAISE EXCEPTION 'WBP_S2 %', jsonb_build_object('variant', '{variant}', 'refused', 'another session 2 holds its key');
  END IF;
{install}  v_inst := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_todo_call(text,bytea,text,text,jsonb)')) IS NOT DISTINCT FROM '{want}';
  IF NOT v_inst OR {OWNER} IS NULL THEN
    RAISE EXCEPTION 'WBP_S2 %', jsonb_build_object('variant', '{variant}', 'installed', v_inst, 'owner', {OWNER} IS NOT NULL);
  END IF;
  -- the portal secret and the two switches for this transaction only (rolled back with it)
  PERFORM set_config('fx.secret', '{TAG}-secret-' || md5(clock_timestamp()::text), true);
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(current_setting('fx.secret'), 'UTF8')), enabled = true WHERE id;
  UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;
  -- wait until session 1 holds its lock: the backend holding key {K1[0]}/{K1[1]} holds a transaction id (it took a row lock)
  LOOP
    SELECT l.pid INTO v_s1 FROM pg_catalog.pg_locks l
     WHERE l.locktype = 'advisory' AND l.classid = {K1[0]} AND l.objid = {K1[1]} AND l.granted AND l.pid <> pg_catalog.pg_backend_pid() LIMIT 1;
    EXIT WHEN v_s1 IS NOT NULL AND EXISTS (SELECT 1 FROM pg_catalog.pg_locks x WHERE x.pid = v_s1 AND x.locktype = 'transactionid' AND x.granted);
    EXIT WHEN clock_timestamp() - t_w > interval '{S2_WAIT_S} seconds';
    PERFORM pg_catalog.pg_sleep(0.01);
  END LOOP;
  IF v_s1 IS NULL OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_locks x WHERE x.pid = v_s1 AND x.locktype = 'transactionid' AND x.granted) THEN
    RAISE EXCEPTION 'WBP_S2 %', jsonb_build_object('variant', '{variant}', 'installed', v_inst, 'handshake', false);
  END IF;
  r := jsonb_build_object('variant', '{variant}', 'installed', v_inst, 'handshake', true, 'lock_timeout', current_setting('lock_timeout'),
         'item_before', {ITEM_FP}, 'hist_before', {HIST_N}, 'log_before', {LOG_N});
{call_fragment()}  r := r || jsonb_build_object('call_ms', round(extract(epoch FROM t1 - t0) * 1000), 'answer', v_ans::jsonb, 'error', v_err,
         'item_after', {ITEM_FP}, 'hist_after', {HIST_N}, 'log_after', {LOG_N});
  RAISE EXCEPTION 'WBP_S2 %', r;
END
$ws24273$;
"""
    return header(VARIANTS[variant], [f'Session 2 of the {variant} pair: {words}.',
                                      f'lock_timeout {S2_LOCK_TIMEOUT} and statement_timeout {S2_STATEMENT_TIMEOUT} (its own), so only the function\'s 2 s bound can end the wait.'], False) + guard() + text


def teardown():
    return header('wbp-teardown.sql', ['Removes what wbp-setup.sql made and asserts nothing tagged remains (a remainder raises; nothing is removed).',
                                       'Last row: WBP_TEARDOWN removed owners 1 organizations 1 clients 1 log_backstop <n> remaining 0.'], True) + guard(ledger=False) + teardown_do() + "SELECT current_setting('fx.td');\n"


def teardown_do():
    """the teardown's statement and DO block (wbp-teardown.sql and wbp-rehearse.sql hold these bytes)"""
    return f"""SET LOCAL statement_timeout = '25s';
DO $wteardown4273$
DECLARE v_users uuid[]; v_orgs uuid[]; v_ids uuid[]; v_clients text[]; n bigint; n_log bigint; left_over text[] := '{{}}'; t record;
BEGIN
  v_users := ARRAY(SELECT u.id FROM auth.users u WHERE u.email LIKE '{TAG}-%' ORDER BY u.id);
  IF cardinality(v_users) <> 1 OR NOT EXISTS (SELECT 1 FROM auth.users u WHERE u.id = v_users[1] AND u.email LIKE '{OWNER_LIKE}') THEN   /*WBP:rerun*/
    RAISE EXCEPTION 'wbp teardown refuses: expected exactly the one tagged owner, found %', cardinality(v_users);
  END IF;
  v_orgs := ARRAY(SELECT o.id FROM public.organizations o
                   WHERE o.id IN (SELECT m.organization_id FROM public.organization_members m WHERE m.user_id = ANY (v_users)) OR o.slug LIKE '{TAG}-%'
                   ORDER BY o.id);
  IF EXISTS (SELECT 1 FROM public.organization_members m WHERE m.organization_id = ANY (v_orgs) AND m.user_id IS DISTINCT FROM v_users[1])
     OR EXISTS (SELECT 1 FROM public.organizations o WHERE o.id = ANY (v_orgs) AND (o.slug NOT LIKE '{TAG}-%' OR o.personal_owner_user_id IS NOT NULL)) THEN
    RAISE EXCEPTION 'wbp teardown refuses: an organization of the owner is not the tagged one or has another member';
  END IF;
  v_clients := ARRAY(SELECT k.client_id FROM public.mcp_oauth_clients k WHERE k.client_id LIKE 'kpr!_c!_{TAG}!_%' ESCAPE '!' ORDER BY k.client_id);
  IF EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.client_id = ANY (v_clients) AND c.user_id IS DISTINCT FROM v_users[1]) THEN
    RAISE EXCEPTION 'wbp teardown refuses: the tagged OAuth client has a connection of another user';
  END IF;
  v_ids := v_users || v_orgs;
  -- 1. the organization first (members, plan and add-on by its cascades, so the member trigger logs nothing)
  DELETE FROM public.organizations WHERE id = ANY (v_orgs);
  -- 2. the account (every owned row by its cascades: deals, todos, history, settings, connections, tokens, call log), then
  --    its public.users row, then the OAuth client
  DELETE FROM auth.users WHERE id = ANY (v_users);
  DELETE FROM public.users WHERE id = ANY (v_users);
  DELETE FROM public.mcp_oauth_clients WHERE client_id = ANY (v_clients);
  -- 3. backstop: an activity-log row of the organization
  DELETE FROM public.billing_change_log WHERE organization_id = ANY (v_orgs);
  GET DIAGNOSTICS n_log = ROW_COUNT;
  -- nothing remains: every uuid column (and every organization_id column) of every table in public and auth
  FOR t IN SELECT s.nspname AS sch, c.relname AS tab, a.attname AS col, a.atttypid = 'uuid'::regtype AS is_uuid
             FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid = a.attrelid JOIN pg_catalog.pg_namespace s ON s.oid = c.relnamespace
            WHERE s.nspname IN ('public', 'auth') AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
              AND (a.atttypid = 'uuid'::regtype OR a.attname = 'organization_id')
            ORDER BY s.nspname COLLATE "C", c.relname COLLATE "C", a.attname COLLATE "C" LOOP
    IF t.is_uuid THEN
      EXECUTE format('SELECT count(*) FROM %I.%I WHERE %I = ANY ($1)', t.sch, t.tab, t.col) INTO n USING v_ids;
    ELSE
      EXECUTE format('SELECT count(*) FROM %I.%I WHERE %I::text = ANY ($1::text[])', t.sch, t.tab, t.col) INTO n USING v_orgs;
    END IF;
    IF n > 0 THEN left_over := left_over || (t.sch || '.' || t.tab || '.' || t.col || ' ' || n); END IF;
  END LOOP;
  SELECT count(*) INTO n FROM auth.users WHERE id = ANY (v_users) OR email LIKE '{TAG}-%';
  IF n > 0 THEN left_over := left_over || ('auth.users ' || n); END IF;
  SELECT count(*) INTO n FROM public.users WHERE id = ANY (v_users);
  IF n > 0 THEN left_over := left_over || ('public.users ' || n); END IF;
  SELECT count(*) INTO n FROM public.cloud_deals WHERE local_transaction_id LIKE '{TAG}-%';
  IF n > 0 THEN left_over := left_over || ('tagged deals ' || n); END IF;
  SELECT count(*) INTO n FROM public.mcp_oauth_clients WHERE client_id LIKE 'kpr!_c!_{TAG}!_%' ESCAPE '!';
  IF n > 0 THEN left_over := left_over || ('tagged oauth clients ' || n); END IF;
  SELECT count(*) INTO n FROM public.mcp_connections WHERE resource = '{RES}';
  IF n > 0 THEN left_over := left_over || ('tagged connections ' || n); END IF;
  SELECT count(*) INTO n FROM public.organizations WHERE id = ANY (v_orgs) OR slug LIKE '{TAG}-%';
  IF n > 0 THEN left_over := left_over || ('organizations ' || n); END IF;
  IF cardinality(left_over) > 0 THEN   /*WBP:leftover*/
    RAISE EXCEPTION 'wbp teardown: rows remain, nothing removed: %', left_over;
  END IF;
  PERFORM set_config('fx.td', 'WBP_TEARDOWN removed owners ' || cardinality(v_users) || ' organizations ' || cardinality(v_orgs)
                     || ' clients ' || cardinality(v_clients) || ' log_backstop ' || n_log || ' remaining 0', true);
END
$wteardown4273$;
"""


def rehearse():
    """B6: the committing setup and teardown run once, rolled back, before the pair: the setup's DO block, ONE uncontended
    call through session 2's exact call fragment (it must answer applied), the teardown's DO block with its count line, then
    the RAISE that carries the three; nothing persists"""
    body = f"""SET LOCAL statement_timeout = '25s';
DO $wcall4273$
-- the uncontended call, through the same fragment as session 2 (pristine body, asserted)
DECLARE
  t0 timestamptz;
  t1 timestamptz;
  v_ans text;
  v_err text;
  v_call text;
BEGIN
  IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_todo_call(text,bytea,text,text,jsonb)')) IS DISTINCT FROM '{PIN_CALL}' THEN
    RAISE EXCEPTION 'wbp rehearse refuses: _mcp_todo_call is not at body {PIN_CALL}';
  END IF;
  -- the portal secret and the two switches for this transaction only (as session 2)
  PERFORM set_config('fx.secret', '{TAG}-secret-' || md5(clock_timestamp()::text), true);
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(current_setting('fx.secret'), 'UTF8')), enabled = true WHERE id;
  UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;
  PERFORM set_config('fx.item_before', coalesce({ITEM_FP}, 'null'), true);
{call_fragment()}  PERFORM set_config('fx.call', jsonb_build_object('answer', v_ans::jsonb, 'error', v_err, 'call_ms', round(extract(epoch FROM t1 - t0) * 1000),
                                     'item_before', current_setting('fx.item_before'), 'item_after', {ITEM_FP}, 'hist', {HIST_N}, 'log', {LOG_N})::text, true);
END
$wcall4273$;
"""
    tail = """DO $wrehearse4273$
BEGIN
  RAISE EXCEPTION 'WBP_REHEARSE %', jsonb_build_object('setup', current_setting('fx.out', true), 'call', current_setting('fx.call', true)::jsonb,
                                                      'teardown', current_setting('fx.td', true));
END
$wrehearse4273$;
"""
    return header('wbp-rehearse.sql', ['The committing setup and teardown run once inside ONE rolled-back call before the pair (build review B6): the setup,',
                                       'one uncontended update through session 2\'s exact call fragment (it must answer applied), the teardown with its count',
                                       'line, then the RAISE that carries the three. Read with: wbp.py rehearse <out>'], False) + guard() + setup_do() + body + teardown_do() + tail


def readme():
    rows = ''.join(f'| `two-session/{f}` | {k} |\n' for f, k in FILE_CLASSES.items())
    tb = twin_bodies()
    return f"""# BACKLOG-4273 K5: WB-P, the two-session pair for the busy bound at LOCK:settings_first

Generated by `wbp.py` (do not hand-edit). DRY-RUN DATABASE ONLY, outside CI, recorded evidence (review plan-sr-review.md
§2 "WB-P"). The coordinator condition W5 ("an AI write waits at most 2 s, then answers busy and writes nothing") counts as
met only when C-WB1, C-WB2, C-WB3 (stage controls-6), WB-P and both twins are recorded.

## Call classes

| File | Class |
|---|---|
{rows}
## What each answer must be

| Pair | Session 2 body (md5) | Required verdict (`wbp.py report <variant> <s1.out> <s2.out>`) |
|---|---|---|
| pristine | `_mcp_todo_call` as deployed ({md5(tb['pristine'][1])}) | PASS: session 1 saw session 2 blocked, holding a tuple lock on public.cloud_autosave_settings, and saw it released after {WINDOW_MS[0]}-{WINDOW_MS[1]} ms; session 2 answered exactly {{"ok":false,"error":"busy"}} after {WINDOW_MS[0]}-{WINDOW_MS[1]} ms; its todo row, history count and call-log count unchanged |
| twin1 | without the bound at :706 ({md5(tb['twin1'][1])}) | CAUGHT: the same overlap, session 2's call took more than {WINDOW_MS[1]} ms (it waits until session 1 lets go after {S1_HOLD_S} s), and session 1 still saw it blocked past {WINDOW_MS[1]} ms |
| twin2 | without the handler at :709-711 ({md5(tb['twin2'][1])}) | CAUGHT: the same overlap, and the raw error is the lock timeout 55P03 after {WINDOW_MS[0]}-{WINDOW_MS[1]} ms while session 1 held it {WINDOW_MS[0]}-{WINDOW_MS[1]} ms |

NO RESULT, never a pass: session 1 never saw session 2 blocked; session 2 never saw session 1's lock (handshake); a lock
other than the settings row; a call faster than {WINDOW_MS[0]} ms (it never waited on session 1); a twin body not installed;
an answer missing or not parseable; any HTTP 200 (an incident: a session must never commit); the pristine pair with no todo
before the call (item_before null); twin 1 with session 1 letting go inside the window; twin 2 with an error other than
55P03, after {WINDOW_MS[1]} ms, or with session 1's hold outside {WINDOW_MS[0]}-{WINDOW_MS[1]} ms.

Session 2 (all three variants) and the rehearsal make the call through ONE text (`wbp.py check`: rule FRAGMENT): the call
text, which reads auth.users and cloud_deal_checklist_items, is built as the session's own role BEFORE `SET LOCAL ROLE
anon`; after the switch only the finished text runs (rule ROLE-READ: no statement between a role switch and its RESET ROLE
reads a table).

`wbp-rehearse.sql` (rolled back, sent once before the setup): the setup's and the teardown's statements byte for byte (rule
REHEARSE), one uncontended update through the same call text between them, then the RAISE `WBP_REHEARSE` carrying the
setup line, the call (it must answer applied) and the teardown's count line (`wbp.py rehearse <out>`).

## Why a failed or killed pair leaves the database unchanged (from the files)

- Session 1 and every session 2 end in their result RAISE and hold no transaction control (`wbp.py check`: the call
  shape `rolled_back`); a call that fails, times out or whose client is killed is rolled back by the server when its
  transaction ends. The twin's function body exists only inside session 2's own transaction (`EXECUTE` before the call; the
  RAISE rolls it back). No committing file holds a function body (`wbp.py check`: rule COMMIT-NO-BODY).
- Only wbp-setup.sql and wbp-teardown.sql commit. The teardown removes every tagged row and scans every uuid column of
  public and auth for the owner's and the organization's ids, the tagged OAuth client and the tagged connection resource;
  a remainder raises and nothing is removed.
- The database fingerprint (m1's races/fp-db.sql: row counts of every table of auth, public, storage and
  supabase_migrations, the switch and MCP settings rows, the ledger and every public function body) before the setup must
  equal the one after the teardown (`backlog-4271-m1/gen.py fpdb`).
"""


def files():
    out = {'wbp-setup.sql': setup(), 'wbp-pre.sql': pre(), 'wbp-s1.sql': s1(), 'wbp-teardown.sql': teardown(), 'wbp-rehearse.sql': rehearse(),
           'README.md': readme()}
    for v, f in VARIANTS.items():
        out[f] = s2(v)
    return out


# ---------------------------------------------------------------------------------------------------- checks
def problems(fs=None):
    fs = files() if fs is None else fs
    p = []
    for f, k in FILE_CLASSES.items():
        t = fs[f]
        p += [f'{f} ({k}): {x}' for x in CS.KINDS[k](t)]
        if t.count(NAS) != 1 or '53a385187695375e2e8695625a20a77a' in t:
            p.append(f'{f}: KIND: needs exactly one dry-run marker and no hosted md5 ({t.count(NAS)})')
        if not CS.statements(t)[2].startswith('DO $guard4273wbp$'):
            p.append(f'{f}: the guard is not the first DO statement')
        if k == 'commits' and re.search(r'(?i)CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+public\.|\$mutw\$', t):
            p.append(f'{f}: COMMIT-NO-BODY: a committing file creates a public function')
    tb = twin_bodies()
    for v, f in VARIANTS.items():
        t = fs[f]
        if f"IS NOT DISTINCT FROM '{md5(tb[v][1])}'" not in t:
            p.append(f'{f}: the installed-body proof does not name {md5(tb[v][1])}')
        if (v == 'pristine') == ('$mutw$' in t):
            p.append(f'{f}: an install where none belongs, or none where one does')
        if f"SET LOCAL lock_timeout = '{S2_LOCK_TIMEOUT}';\nSET LOCAL statement_timeout = '{S2_STATEMENT_TIMEOUT}';\nDO $ws24273$" not in t:
            p.append(f'{f}: session 2\'s own timeouts are not set before its statement')
    if len({md5(b[1]) for b in tb.values()}) != 3:
        p.append('the three bodies are not distinct')
    # ROLE-READ (build review B5): between a role switch and the next RESET ROLE nothing reads a table (a statement there
    # runs as the switched-to role: anon cannot read auth.users or the cloud tables)
    for f, t in sorted(fs.items()):
        if not f.endswith('.sql'):
            continue
        for m in re.finditer(r'(?i)SET\s+LOCAL\s+ROLE\b', t):
            end = t.find('RESET ROLE', m.end())
            span = t[m.end():end if end >= 0 else len(t)]
            hit = re.search(r'(?i)\bFROM\b|\bJOIN\b|\(\s*SELECT\b|\bpg_temp\.', span)
            if hit:
                p.append(f'{f}: ROLE-READ: a statement after the role switch reads a table ({span[max(0, hit.start() - 40):hit.end() + 40].strip()[:120]!r})')
    # FRAGMENT (build review B6): session 2 (every variant) and the rehearsal make the call through byte-identical text
    frs = {f: fragment_of(fs[f]) for f in list(VARIANTS.values()) + ['wbp-rehearse.sql']}
    if any(v is None for v in frs.values()) or len(set(frs.values())) != 1 or call_fragment() not in frs.values():
        p.append('FRAGMENT: the call text differs between ' + ', '.join(f'{f} {md5(v) if v else None}' for f, v in sorted(frs.items())))
    # the rehearsal holds the setup's and the teardown's statements byte for byte, and ends in its RAISE
    r = fs['wbp-rehearse.sql']
    if setup_do() not in r or teardown_do() not in r or not r.rstrip().endswith('$wrehearse4273$;'):
        p.append('wbp-rehearse.sql: REHEARSE: the setup or teardown text differs from the committing files, or the RAISE is not last')
    return p


# ---------------------------------------------------------------------------------------------------- the reporter
def _msg(raw, marker):
    """(problem, dict) from one nas-sql answer: HTTP 400 with P0001 <marker> {json}"""
    raw = (raw or '').replace('\r\n', '\n')
    st = [l.strip() for l in raw.split('\n') if l.startswith('kt-sql: HTTP')]
    if st and st[-1] != 'kt-sql: HTTP 400':
        return f'INCIDENT: {st[-1]} (a session must end in its RAISE; stop and read the state)', None
    try:
        msg = json.loads(raw[:raw.index('\nkt-sql: HTTP')].strip())['message']
    except (ValueError, KeyError, TypeError):
        msg = ''
    m = re.search(r'ERROR:  P0001: ' + marker + r' (\{.*\})\n', msg)
    if not st or not m:
        return f'no {marker} answer (missing, cut or another error): ' + raw[:160].replace('\n', ' '), None
    try:
        return None, json.loads(m.group(1))
    except ValueError:
        return f'{marker} is not JSON', None


def report(variant, s1_raw, s2_raw):
    """(lines, verdict): PASS / FAIL (pristine), CAUGHT / MISSED (twins), NO RESULT"""
    e1, a = _msg(s1_raw, 'WBP_S1')
    e2, b = _msg(s2_raw, 'WBP_S2')
    out = [f'variant {variant}', f's1: {e1 or json.dumps(a, sort_keys=True)}', f's2: {e2 or json.dumps(b, sort_keys=True)}']
    nores = lambda why: (out + [f'NO RESULT {variant}: {why}'], 'NO RESULT')
    if e1 or e2:
        return nores(e1 or e2)
    if b.get('variant') != variant:
        return nores(f"session 2 is the {b.get('variant')} file, not {variant}")
    if b.get('installed') is not True:
        return nores('session 2\'s _mcp_todo_call is not the body this variant needs (not installed)')
    if b.get('handshake') is not True:
        return nores('session 2 never saw session 1 hold its lock')
    if a.get('seen') is not True:
        return nores('session 1 never saw session 2 blocked on it')
    if a.get('tuple_lock_on') != 'public.cloud_autosave_settings':
        return nores(f"session 2 was blocked on {a.get('tuple_lock_on')!r}, not the settings row (LOCK:settings_first)")
    ms = b.get('call_ms')
    if not isinstance(ms, (int, float)):
        return nores('session 2 reports no call duration')
    lo, hi = WINDOW_MS
    if ms < lo:
        return nores(f'session 2\'s call took {ms} ms: it never waited on session 1 for the bound')
    busy = b.get('answer') == BUSY and b.get('error') is None
    if variant == 'pristine':
        # B2: the todo must exist before the call, or "nothing written" is vacuous (a missing todo still answers busy: the
        # refusal comes before any argument check, M2 :704-714)
        if not b.get('item_before'):
            return nores('the todo did not exist before the call (item_before null): "nothing written" would be vacuous')
        why = []
        if not busy:
            why.append(f"answer {b.get('answer')!r} error {b.get('error')!r}, not exactly busy")
        if ms > hi:
            why.append(f'call {ms} ms, above {hi}')
        if a.get('released') is not True or not (lo <= (a.get('held_ms') or 0) <= hi):
            why.append(f"session 1 released {a.get('released')} after {a.get('held_ms')} ms (want {lo}-{hi})")
        if (b.get('item_after'), b.get('hist_after'), b.get('log_after')) != (b.get('item_before'), b.get('hist_before'), b.get('log_before')):
            why.append('something was written (todo row, history or call log changed)')
        return (out + ([f'PASS pristine: busy after {ms} ms, held {a.get("held_ms")} ms, nothing written'] if not why
                       else [f'FAIL pristine: {"; ".join(why)}']), 'PASS' if not why else 'FAIL')
    if variant == 'twin1':
        if ms <= hi:
            return (out + [f'MISSED twin1: answered after {ms} ms with the bound removed'], 'MISSED')
        # B2: the long call counts only when session 1 still saw it blocked past the window (it did not let go early)
        if a.get('released') is not False and not ((a.get('held_ms') or 0) > hi):
            return nores(f"session 2's call took {ms} ms, but session 1 released it after {a.get('held_ms')} ms (not blocked past {hi})")
        return (out + [f'CAUGHT twin1: the wait lasted {ms} ms (> {hi}), session 1 held {a.get("held_ms")} ms'], 'CAUGHT')
    if variant == 'twin2':
        if busy:
            return (out + [f'MISSED twin2: busy after {ms} ms with the handler removed'], 'MISSED')
        # B2: the raw error must be the lock timeout, at the bound, while session 1 held it inside the window
        if not str(b.get('error') or '').startswith('55P03'):
            return nores(f"answer {b.get('answer')!r} error {b.get('error')!r}: not the lock timeout 55P03")
        if ms > hi:
            return nores(f'the 55P03 came after {ms} ms, above {hi}: not the 2 s bound')
        if a.get('released') is not True or not (lo <= (a.get('held_ms') or 0) <= hi):
            return nores(f"session 1 released {a.get('released')} after {a.get('held_ms')} ms (want {lo}-{hi})")
        return (out + [f"CAUGHT twin2: error {b.get('error')!r} after {ms} ms, session 1 held {a.get('held_ms')} ms"], 'CAUGHT')
    raise SystemExit(f'variant? {variant}')


def pre_report(raw):
    e, a = _msg(raw, 'WBP_PRE')
    if e:
        return [f'NOT OK pre: {e}'], 'NOT OK'
    why = [k for k, ok in (('owners', a.get('owners') == 1), ('settings_enabled', a.get('settings_enabled') is True),
                           ('connection_active', a.get('connection_active') is True), ('token_valid', a.get('token_valid') == 1),
                           ('call_body', a.get('call_body') == PIN_CALL), ('pair_keys_held', a.get('pair_keys_held') == 0),
                           ('other_active_backends', a.get('other_active_backends') == 0),
                           ('idle_in_transaction', a.get('idle_in_transaction') == 0), ('log', a.get('log') == 0)) if not ok]
    return [json.dumps(a, sort_keys=True), 'OK pre' if not why else f'NOT OK pre: {", ".join(why)}'], 'OK' if not why else 'NOT OK'


def rehearse_report(raw):
    """B6: OK only when the setup line, an applied call (with the todo there before and changed after) and the teardown's
    count line are all present in the one RAISE"""
    e, a = _msg(raw, 'WBP_REHEARSE')
    if e:
        return [f'NOT OK rehearse: {e}'], 'NOT OK'
    c = a.get('call') or {}
    ans = c.get('answer') if isinstance(c.get('answer'), dict) else {}
    why = []
    if not re.fullmatch(r'WBP_SETUP item [0-9a-f]{32} hist \d+ log 0', str(a.get('setup'))):
        why.append(f"setup {a.get('setup')!r}")
    if not (ans.get('ok') is True and (ans.get('result') or {}).get('status') == 'applied' and c.get('error') is None):
        why.append(f"call answer {c.get('answer')!r} error {c.get('error')!r}, not applied")
    if not re.fullmatch(r'[0-9a-f]{32}', str(c.get('item_before'))) or c.get('item_after') == c.get('item_before'):
        why.append(f"todo before {c.get('item_before')!r} after {c.get('item_after')!r}")
    if not re.fullmatch(r'WBP_TEARDOWN removed owners 1 organizations 1 clients 1 log_backstop \d+ remaining 0', str(a.get('teardown'))):
        why.append(f"teardown {a.get('teardown')!r}")
    return [json.dumps(a, sort_keys=True), 'OK rehearse' if not why else 'NOT OK rehearse: ' + '; '.join(why)], 'OK' if not why else 'NOT OK'


# The venue's HTTP 200 answer (real: k1/nas/d2-6-setup.out, d2-11-teardown.out, the same guard + SET LOCAL + DO + SELECT
# layout): ONE JSON array of rows {"line": <text>}, one per command tag ("SET", "DO") and one per selected value, then the
# line `kt-sql: HTTP 200`; NOTICE lines go to the .err file. Strict: exactly that, the marker row last and once.
COMMIT_TAGS = {'SET', 'DO'}


def commit_report(raw, marker):
    raw = (raw or '').replace('\r\n', '\n')
    st = [l.strip() for l in raw.split('\n') if l.startswith('kt-sql: HTTP')]
    bad = lambda why: ([f'NOT OK: {why}: ' + raw[:200].replace('\n', ' ')], 'NOT OK')
    if st != ['kt-sql: HTTP 200']:
        return bad(st[-1:] or 'no status')
    try:
        rows = json.loads(raw[:raw.index('\nkt-sql: HTTP')].strip())
    except ValueError:
        return bad('the rows are not one JSON array')
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and set(r) == {'line'} and isinstance(r['line'], str) for r in rows):
        return bad('the rows are not all {"line": <text>}')
    lines = [r['line'] for r in rows]
    hits = [x for x in lines if x.startswith(marker + ' ')]
    if len(hits) != 1 or lines[-1] != hits[0] or any(x not in COMMIT_TAGS for x in lines[:-1]):
        return bad(f'want the command tags {sorted(COMMIT_TAGS)} then one {marker} row last, got {[x[:30] for x in lines]}')
    line = hits[0]
    if marker == 'WBP_SETUP' and not re.fullmatch(r'WBP_SETUP item [0-9a-f]{32} hist \d+ log 0', line):
        return [f'NOT OK: {line}'], 'NOT OK'
    if marker == 'WBP_TEARDOWN' and not re.fullmatch(r'WBP_TEARDOWN removed owners 1 organizations 1 clients 1 log_backstop \d+ remaining 0', line):
        return [f'NOT OK: {line}'], 'NOT OK'
    return [line, 'OK'], 'OK'


# ---------------------------------------------------------------------------------------------------- selftest
def selftest():
    fails, n = 0, 0

    def applied(name, before, after):
        if before == after:
            raise SystemExit(f'FAIL MUTATION NOT APPLIED {name}')
        print(f'MUTATION APPLIED {name}')
        return after

    def env(marker, d, status=400):
        """the answer as nas-sql writes it (cf. k1/nas/d2-races-e-*.out): the JSON error envelope, then the status line"""
        return json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {marker} {json.dumps(d)}\nCONTEXT:  PL/pgSQL function inline_code_block line 9 at RAISE\n'}) + f'\nkt-sql: HTTP {status}\n'

    def case(name, variant, s1d, s2d, want, s1raw=None, s2raw=None):
        nonlocal fails, n
        n += 1
        lines, got = report(variant, s1raw if s1raw is not None else env('WBP_S1', s1d), s2raw if s2raw is not None else env('WBP_S2', s2d))
        ok = got == want
        print(('ok   ' if ok else 'FAIL ') + f'{name}: {got} (want {want}) | {lines[-1]}')
        fails += not ok
    S1 = {'seen': True, 's2_pid': 4242, 'tuple_lock_on': 'public.cloud_autosave_settings', 'seen_after_ms': 120, 'released': True, 'held_ms': 1990}
    S2 = {'variant': 'pristine', 'installed': True, 'handshake': True, 'lock_timeout': '20s', 'item_before': 'a' * 32, 'hist_before': 2,
          'log_before': 0, 'call_ms': 2004, 'answer': BUSY, 'error': None, 'item_after': 'a' * 32, 'hist_after': 2, 'log_after': 0}
    case('pristine as specified', 'pristine', S1, S2, 'PASS')
    case('pristine: busy in 0.1 s (never waited on session 1)', 'pristine', S1, applied('s2 call_ms 100', S2, {**S2, 'call_ms': 100}), 'NO RESULT')
    case('pristine: session 2 blocked on another lock', 'pristine', applied('tuple lock on cloud_deals', S1, {**S1, 'tuple_lock_on': 'public.cloud_deals'}), S2, 'NO RESULT')
    case('pristine: blocked, but no tuple lock seen', 'pristine', applied('tuple lock none', S1, {**S1, 'tuple_lock_on': None}), S2, 'NO RESULT')
    case('pristine: session 1 never saw session 2 blocked', 'pristine', applied('s1 not seen', S1, {'seen': False, 's2_pid': None, 'waited_ms': 15000}), S2, 'NO RESULT')
    case('pristine: session 2 never saw session 1 hold its lock', 'pristine', S1, applied('no handshake', S2, {'variant': 'pristine', 'installed': True, 'handshake': False}), 'NO RESULT')
    case('pristine: session 2 answer missing', 'pristine', S1, None, 'NO RESULT', s2raw=applied('s2 answer lost', env('WBP_S2', S2), ''))
    case('pristine: session 2 cut by its statement timeout', 'pristine', S1, None, 'NO RESULT',
         s2raw=applied('s2 57014', env('WBP_S2', S2), json.dumps({'message': 'Failed to run sql query: ERROR:  57014: canceling statement due to statement timeout\n'}) + '\nkt-sql: HTTP 400\n'))
    case('pristine: session 1 answered HTTP 200 (an incident)', 'pristine', None, S2, 'NO RESULT', s1raw=applied('s1 HTTP 200', env('WBP_S1', S1), env('WBP_S1', S1, 200)))
    case('pristine: overlap, but the write applied after 8 s', 'pristine', applied('s1 held 8000', S1, {**S1, 'released': False, 'held_ms': 8001}),
         applied('s2 applied 8 s', S2, {**S2, 'call_ms': 8030, 'answer': {'ok': True, 'result': {'status': 'applied'}}, 'item_after': 'b' * 32, 'hist_after': 3, 'log_after': 1}), 'FAIL')
    case('pristine: busy after 2.0 s but a call-log row written', 'pristine', S1, applied('s2 log_after 1', S2, {**S2, 'log_after': 1}), 'FAIL')
    case('pristine: busy after 3.1 s (above the window)', 'pristine', applied('s1 held 3050', S1, {**S1, 'held_ms': 3050}), applied('s2 call 3100', S2, {**S2, 'call_ms': 3100}), 'FAIL')
    case('pristine: answer with an extra key is not exactly busy', 'pristine', S1, applied('s2 busy plus a key', S2, {**S2, 'answer': {**BUSY, 'x': 1}}), 'FAIL')
    case('pristine: a twin file reported as pristine', 'pristine', S1, applied('s2 variant twin1', S2, {**S2, 'variant': 'twin1'}), 'NO RESULT')
    T1 = {**S2, 'variant': 'twin1', 'call_ms': 8040, 'answer': {'ok': True, 'result': {'status': 'applied'}}, 'item_after': 'b' * 32, 'hist_after': 3, 'log_after': 1}
    S1T1 = {**S1, 'released': False, 'held_ms': 8001}
    case('twin1 as specified', 'twin1', S1T1, T1, 'CAUGHT')
    case('twin1: the bound still fired (busy after 2.0 s)', 'twin1', S1, applied('twin1 busy 2 s', T1, {**T1, 'call_ms': 2003, 'answer': BUSY, 'item_after': 'a' * 32}), 'MISSED')
    case('twin1: body not installed', 'twin1', S1T1, applied('twin1 not installed', T1, {'variant': 'twin1', 'installed': False, 'owner': True}), 'NO RESULT')
    case('twin1: long wait, but on another lock', 'twin1', applied('twin1 tuple lock elsewhere', S1T1, {**S1T1, 'tuple_lock_on': 'public.mcp_connections'}), T1, 'NO RESULT')
    T2 = {**S2, 'variant': 'twin2', 'call_ms': 2006, 'answer': None, 'error': '55P03 canceling statement due to lock timeout'}
    case('twin2 as specified', 'twin2', S1, T2, 'CAUGHT')
    case('twin2: still busy (the handler is not what answers)', 'twin2', S1, applied('twin2 busy', T2, {**T2, 'answer': BUSY, 'error': None}), 'MISSED')
    case('twin2: raw error in 0.1 s (never waited on session 1)', 'twin2', S1, applied('twin2 0.1 s', T2, {**T2, 'call_ms': 100}), 'NO RESULT')
    case('twin2: session 1 never saw it', 'twin2', applied('twin2 s1 not seen', S1, {'seen': False}), T2, 'NO RESULT')
    # build review B2: a verdict for the wrong reason reads NO RESULT
    case('twin1: a long call, but session 1 let go after 2.0 s (not blocked past the window)', 'twin1',
         applied('twin1 s1 released at 2000', S1T1, {**S1T1, 'released': True, 'held_ms': 2000}), T1, 'NO RESULT')
    case('twin2: an error that is not the lock timeout (42501)', 'twin2', S1,
         applied('twin2 error 42501', T2, {**T2, 'error': '42501 permission denied for table users'}), 'NO RESULT')
    case('twin2: the 55P03 after 3.1 s (not at the bound)', 'twin2', applied('twin2 s1 held 3050', S1, {**S1, 'held_ms': 3050}),
         applied('twin2 55P03 at 3100', T2, {**T2, 'call_ms': 3100}), 'NO RESULT')
    case('twin2: session 1 never released it (held 8 s)', 'twin2', applied('twin2 s1 not released', S1, {**S1, 'released': False, 'held_ms': 8001}), T2, 'NO RESULT')
    case('pristine: no todo before the call (item_before null)', 'pristine', S1,
         applied('pristine item_before null', S2, {**S2, 'item_before': None, 'item_after': None}), 'NO RESULT')
    # the precondition and the committing answers
    P = {'owners': 1, 'settings_enabled': True, 'connection_active': True, 'token_valid': 1, 'item': 'a' * 32, 'hist': 2, 'log': 0,
         'call_body': PIN_CALL, 'pair_keys_held': 0, 'other_active_backends': 0, 'idle_in_transaction': 0}
    for nm, d, want in (('pre as specified', P, 'OK'), ('pre: a stale session holds a pair key', applied('pre key held', P, {**P, 'pair_keys_held': 1}), 'NOT OK'),
                        ('pre: another backend active', applied('pre other active', P, {**P, 'other_active_backends': 1}), 'NOT OK'),
                        ('pre: another backend idle in transaction', applied('pre idle in transaction', P, {**P, 'idle_in_transaction': 1}), 'NOT OK'),
                        ('pre: _mcp_todo_call not as deployed', applied('pre body', P, {**P, 'call_body': 'f' * 32}), 'NOT OK')):
        n += 1
        got = pre_report(env('WBP_PRE', d))[1]
        print(('ok   ' if got == want else 'FAIL ') + f'{nm}: {got} (want {want})')
        fails += got != want
    # the row layout copied from this venue's real answers to the same file layout (k1/nas/d2-11-teardown.out, d2-6-setup.out:
    # SET, SET, DO from the guard, SET, DO from the body, then the selected line), only the selected line's text is WB-P's
    real = lambda line: json.dumps([{'line': 'SET'}, {'line': 'SET'}, {'line': 'DO'}, {'line': 'SET'}, {'line': 'DO'}, {'line': line}]) + '\nkt-sql: HTTP 200\n'
    td_ok = real('WBP_TEARDOWN removed owners 1 organizations 1 clients 1 log_backstop 0 remaining 0')
    su_ok = real('WBP_SETUP item ' + 'a' * 32 + ' hist 1 log 0')
    for nm, raw, want, mk in (('setup as specified', su_ok, 'OK', 'WBP_SETUP'),
                              ('setup: an extra command row after the line', applied('setup extra row', su_ok, su_ok.replace('}]\nkt-sql', '}, {"line": "DO"}]\nkt-sql')), 'NOT OK', 'WBP_SETUP'),
                              ('setup: the line cut', applied('setup cut', su_ok, su_ok.replace(' log 0"', ' lo"')), 'NOT OK', 'WBP_SETUP'),
                              ('teardown: rows under another key', applied('teardown key', td_ok, td_ok.replace('{"line": "WBP_TEARDOWN', '{"current_setting": "WBP_TEARDOWN')), 'NOT OK', 'WBP_TEARDOWN'),
                              ('teardown: the line twice', applied('teardown twice', td_ok, td_ok.replace('[{"line": "SET"}', '[{"line": "WBP_TEARDOWN removed owners 1 organizations 1 clients 1 log_backstop 0 remaining 0"}', 1)), 'NOT OK', 'WBP_TEARDOWN')):
        n += 1
        got = commit_report(raw, mk)[1]
        print(('ok   ' if got == want else 'FAIL ') + f'{nm}: {got} (want {want})')
        fails += got != want
    for nm, raw, want in (('teardown as specified', td_ok, 'OK'),
                          ('teardown: rows remain', applied('teardown remainder', td_ok, env('XX', {}).replace('P0001: XX {}', 'P0001: wbp teardown: rows remain, nothing removed: {public.x.y 1}')), 'NOT OK'),
                          ('teardown: refused (found 0)', applied('teardown found 0', td_ok, td_ok.replace('owners 1', 'owners 0')), 'NOT OK')):
        n += 1
        got = commit_report(raw, 'WBP_TEARDOWN')[1]
        print(('ok   ' if got == want else 'FAIL ') + f'{nm}: {got} (want {want})')
        fails += got != want
    # the rehearsal (build review B6)
    R = {'setup': 'WBP_SETUP item ' + 'a' * 32 + ' hist 2 log 0',
         'call': {'answer': {'ok': True, 'result': {'status': 'applied'}}, 'error': None, 'call_ms': 40, 'item_before': 'a' * 32,
                  'item_after': 'b' * 32, 'hist': 3, 'log': 1},
         'teardown': 'WBP_TEARDOWN removed owners 1 organizations 1 clients 1 log_backstop 0 remaining 0'}
    for nm, d, want in (('rehearse as specified', R, 'OK'),
                        ('rehearse: the call answered busy', applied('rehearse busy', R, {**R, 'call': {**R['call'], 'answer': BUSY}}), 'NOT OK'),
                        ('rehearse: the call answered 42501', applied('rehearse 42501', R, {**R, 'call': {**R['call'], 'answer': None, 'error': '42501 permission denied'}}), 'NOT OK'),
                        ('rehearse: the todo unchanged', applied('rehearse todo unchanged', R, {**R, 'call': {**R['call'], 'item_after': 'a' * 32}}), 'NOT OK'),
                        ('rehearse: no teardown line', applied('rehearse no teardown', R, {**R, 'teardown': None}), 'NOT OK')):
        n += 1
        got = rehearse_report(env('WBP_REHEARSE', d))[1]
        print(('ok   ' if got == want else 'FAIL ') + f'{nm}: {got} (want {want})')
        fails += got != want
    # the file checks: each rule red on a planted text
    fs = files()
    base = problems(fs)
    n += 1
    print(('ok   ' if not base else 'FAIL ') + f'the generated files: {len(base)} problems {base[:2]}')
    fails += bool(base)
    for nm, f, old, new, want in (
            ('a committing file that installs a body', 'wbp-setup.sql', '  PERFORM set_config(\'fx.run\'', "  EXECUTE $mutw$CREATE OR REPLACE FUNCTION public.x() RETURNS int LANGUAGE sql AS $f$ SELECT 1 $f$$mutw$;\n  PERFORM set_config('fx.run'", 'COMMIT-NO-BODY'),
            ('session 2 without its own lock bound', 'wbp-s2.sql', f"SET LOCAL lock_timeout = '{S2_LOCK_TIMEOUT}';", "SET LOCAL lock_timeout = '3s';", 'own timeouts'),
            ('session 1 that commits (its final RAISE dropped)', 'wbp-s1.sql', "  RAISE EXCEPTION 'WBP_S1 %', r;\n", '', 'rolled_back'),
            ('twin 2 whose proof names the pristine body', 'wbp-s2-t2.sql', md5(twin_bodies()['twin2'][1]), PIN_CALL, 'installed-body proof'),
            ('a second dry-run marker', 'wbp-pre.sql', '-- The pair precondition', f'-- {NAS} The pair precondition', 'KIND'),
            ('session 2 as built before B5: the call text built after SET LOCAL ROLE anon', 'wbp-s2.sql', '    EXECUTE v_call INTO v_ans;\n',
             f'    EXECUTE {CALL_TEXT} INTO v_ans;\n', 'ROLE-READ'),
            ('the rehearsal\'s call text differs from session 2\'s', 'wbp-rehearse.sql', "'{\"done\":true}')", "'{\"done\":false}')", 'FRAGMENT'),
            ('twin 1\'s call text differs from the pristine one', 'wbp-s2-t1.sql', "%L::jsonb, NULL)'", "%L::jsonb, 'x')'", 'FRAGMENT'),
            ('the rehearsal\'s teardown differs from wbp-teardown.sql', 'wbp-rehearse.sql', "DELETE FROM public.billing_change_log", "DELETE FROM public.billing_change_log /*x*/", 'REHEARSE')):
        n += 1
        fs2 = dict(fs)
        fs2[f] = applied(nm, fs[f], fs[f].replace(old, new, 1))
        hit = [x for x in problems(fs2) if want in x]
        print(('ok   red: ' if hit else 'FAIL not red: ') + nm + (f' -> {hit[0][:110]}' if hit else ''))
        fails += not hit
    print(f'wbp selftest: {n} cases, {"OK" if not fails else f"{fails} FAILED"}')
    return fails


if __name__ == '__main__':
    a = sys.argv[1:]
    if not a:
        for f, t in files().items():
            with open(os.path.join(HERE, f), 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(t)
        print(f'wrote {len(files())} files')
    elif a == ['check']:
        fs = files()
        stale = [f for f, t in fs.items() if not os.path.exists(os.path.join(HERE, f)) or open(os.path.join(HERE, f), encoding='utf-8').read() != t]
        extra = sorted(f for f in os.listdir(HERE) if f.endswith('.sql') and f not in fs)
        p = problems(fs) + [f'differs: {f}' for f in stale] + [f'not generated here: {f}' for f in extra]
        for x in p:
            print('WBP ' + x)
        tb = twin_bodies()
        print('bodies: ' + ', '.join(f'{v} {md5(b[1])}' for v, b in tb.items()))
        print('files: ' + ', '.join(f'{f} {md5(fs[f])}' for f in sorted(fs)))
        print('wbp check: ' + ('OK' if not p else f'{len(p)} problem(s)'))
        sys.exit(1 if p else 0)
    elif a[:1] == ['report'] and len(a) == 4:
        lines, v = report(a[1], open(a[2], encoding='utf-8').read() if os.path.exists(a[2]) else '',
                          open(a[3], encoding='utf-8').read() if os.path.exists(a[3]) else '')
        print('\n'.join(lines))
        sys.exit({'PASS': 0, 'CAUGHT': 0, 'NO RESULT': 2}.get(v, 1))
    elif a[:1] == ['rehearse'] and len(a) == 2:
        lines, v = rehearse_report(open(a[1], encoding='utf-8').read() if os.path.exists(a[1]) else '')
        print('\n'.join(lines))
        sys.exit(0 if v == 'OK' else 1)
    elif a[:1] == ['pre'] and len(a) == 2:
        lines, v = pre_report(open(a[1], encoding='utf-8').read())
        print('\n'.join(lines))
        sys.exit(0 if v == 'OK' else 1)
    elif a[:1] in (['setup'], ['teardown']) and len(a) == 2:
        lines, v = commit_report(open(a[1], encoding='utf-8').read(), 'WBP_SETUP' if a[0] == 'setup' else 'WBP_TEARDOWN')
        print('\n'.join(lines))
        sys.exit(0 if v == 'OK' else 1)
    elif a == ['selftest']:
        sys.exit(1 if selftest() else 0)
    else:
        raise SystemExit(__doc__)
