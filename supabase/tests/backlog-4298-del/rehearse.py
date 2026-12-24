#!/usr/bin/env python3
"""BACKLOG-4298: writes the keepr-test rehearsal calls (kt-sql only; never the production sender).

  python3 -I rehearse.py <outdir> big        the committed preread and apply at full size, timed
  python3 -I rehearse.py <outdir> controls   the clean run and every mutation, small fixture

Every call is one transaction that ends in an unconditional RAISE, so nothing commits. In a call: production's body of
set_my_cloud_autosave (taken from its migration) replaces keepr-test's newer one, the fixture is inserted, then the
committed files run as they are, except: the TODO-PINs and counts are the fixture's, and the time limits are 18 s (fixture) and 11 s (apply).
"""
import copy, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen

ROOT = os.path.join(gen.HERE, '..', '..', '..')
MIG = 'supabase/migrations/20261209100000_backlog_4271_message_scope_setting.sql'
AUTH = {'auth.uid()': 'cdef18c69c4f4cbbced2eaf81e628b49', 'auth.role()': 'f31486fed08a7402e89d4aa71b0ad273'}  # keepr-test
SIZES = {
    'big': {'msgs': 34616, 'deals': [31853, 25000, 20000, 15000, 12000, 8384, 6000], 'o_msgs': 500, 'o_links': 400},
    'controls': {'msgs': 140, 'deals': [130, 100, 90, 70, 50, 30, 10], 'o_msgs': 40, 'o_links': 30},
}


def fixture_pins(size):
    p = copy.deepcopy(gen.load())
    p['function_md5'].update({k: v for k, v in {**p['expected_from_main'], **AUTH}.items() if p['function_md5'][k] is None})
    p['target_counts'].update(cloud_messages=size['msgs'], cloud_message_links=sum(size['deals']), cloud_deal_parties=21,
                              cloud_deal_checklists=7, cloud_deal_checklist_items=70, cloud_deal_messages=0, cloud_deal_files=0,
                              cloud_message_files=5, cloud_todo_history=35, cloud_todo_ops=20, cloud_removed_installs=1,
                              cloud_todo_feed_head=1, cloud_off_purges=0, cloud_blobs=0)
    return p


def swap(text, old, new, label):
    n = text.count(old)
    if n != 1:
        sys.exit(f'MUTATION NOT APPLIED ({label}): {n} matches')
    print(f'MUTATION APPLIED {label}: {old.strip()[:90]!r} -> {new.strip()[:90]!r}')
    return text.replace(old, new)


def do_block(text):
    m = re.search(r'^DO (\$\w+\$).*?^\1;$', text, re.S | re.M)
    return m[0]


def run_read(text, key):
    """runs the committed SELECT and keeps its row"""
    # pg_stat_activity is cached for the transaction: drop the copy an earlier case left
    return ("    PERFORM pg_stat_clear_snapshot();\n    EXECUTE $case4298$SELECT to_jsonb(z) FROM (\n" + text.rstrip().rstrip(';') + "\n) z$case4298$ INTO v;\n"
            f"    PERFORM set_config('{key}', v::text, true);")


def prod_body():
    t = open(os.path.join(ROOT, MIG)).read()
    return re.search(r'CREATE OR REPLACE FUNCTION public\.set_my_cloud_autosave\(.*?\$f\$;', t, re.S)[0]


def seed(size):
    c = size['deals']
    links = '\n'.join(f"""  INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, content_hash, local_link_id, sort_at, created_at, updated_at)
  SELECT t, md5('m' || ((g + {k * 5000}) % {size['msgs']}))::uuid, md5('d{k}')::uuid, repeat('0', 64), repeat('p', 60) || g, old, old, old FROM generate_series(1, {n}) g;""" for k, n in enumerate(c))
    return f"""DO $seed4298$
DECLARE t uuid; o uuid; old timestamptz := now() - interval '1 day'; org uuid; t0 timestamptz := clock_timestamp();
BEGIN
  -- a licensed account, so the one-computer check runs; it is given an internal role when it has none
  SELECT u.id INTO t FROM auth.users u CROSS JOIN LATERAL public._cloud_autosave_license(u.id) l
   WHERE l.licensed AND NOT EXISTS (SELECT 1 FROM public.transaction_submissions s WHERE s.submitted_by = u.id) ORDER BY u.id LIMIT 1;
  IF t IS NULL THEN RAISE EXCEPTION 'fixture: no licensed account without a submission'; END IF;
  INSERT INTO public.internal_roles (id, user_id, role_id) SELECT gen_random_uuid(), t, (SELECT r.role_id FROM public.internal_roles r LIMIT 1)
   WHERE NOT EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = t);
  SELECT u.id INTO o FROM auth.users u WHERE u.id <> t AND NOT EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = u.id) ORDER BY u.id LIMIT 1;
  SELECT id INTO org FROM public.organizations ORDER BY id LIMIT 1;
  IF t IS NULL OR o IS NULL OR org IS NULL THEN RAISE EXCEPTION 'fixture: no user or organization to use'; END IF;
  PERFORM set_config('fx.t', t::text, true), set_config('fx.o', o::text, true);
  INSERT INTO public.cloud_autosave_settings (user_id, enabled, notice_version, accepted_at, enabled_at, active_install_id, active_since)
  SELECT u, true, 1, old, old, md5('i' || u)::uuid, old FROM unnest(ARRAY[t, o]) u
  ON CONFLICT (user_id) DO UPDATE SET enabled = true, notice_version = 1, active_install_id = excluded.active_install_id, active_since = old;
  INSERT INTO public.cloud_deals (id, owner_user_id, source_install_id, local_transaction_id, content_hash, change_seq, created_at, updated_at)
  SELECT md5('d' || g)::uuid, t, md5('i' || t)::uuid, 'fx' || g, repeat('0', 64), g, old, old FROM generate_series(0, 6) g
  UNION ALL SELECT md5('od' || g)::uuid, o, md5('i' || o)::uuid, 'fx' || g, repeat('0', 64), g, old, old FROM generate_series(0, 1) g;
  INSERT INTO public.cloud_deal_parties (owner_user_id, cloud_deal_id, local_party_id, content_hash)
  SELECT t, md5('d' || (g % 7))::uuid, 'p' || g, repeat('0', 64) FROM generate_series(1, 21) g;
  INSERT INTO public.cloud_deal_checklists (id, owner_user_id, cloud_deal_id, local_checklist_id, template_id, content_hash, change_seq)
  SELECT md5('c' || g)::uuid, t, md5('d' || g)::uuid, 'c' || g, 'fx', repeat('0', 64), 100 + g FROM generate_series(0, 6) g;
  INSERT INTO public.cloud_deal_checklist_items (owner_user_id, cloud_deal_id, cloud_checklist_id, local_item_id, content_hash, change_seq)
  SELECT t, md5('d' || (g % 7))::uuid, md5('c' || (g % 7))::uuid, 'i' || g, repeat('0', 64), 200 + g FROM generate_series(1, 70) g;
  INSERT INTO public.cloud_todo_history (owner_user_id, cloud_deal_id, entity, entity_id, change_seq, part, outcome, actor_kind)
  SELECT t, md5('d' || (g % 7))::uuid, 'deal', md5('d' || (g % 7))::uuid, 400 + g, 'created', 'applied', 'desktop' FROM generate_series(1, 35) g;
  INSERT INTO public.cloud_todo_ops (owner_user_id, op_id, result, applied_at) SELECT t, md5('op' || g)::uuid, '{{}}'::jsonb, old FROM generate_series(1, 20) g;
  INSERT INTO public.cloud_removed_installs (owner_user_id, source_install_id) VALUES (t, md5('gone')::uuid);
  INSERT INTO public.cloud_todo_feed_head (owner_user_id, last_seq, forgotten_through_seq, forgotten_at) VALUES (t, 900, 1, 1), (o, 900, 1, 1);
  INSERT INTO public.cloud_messages (id, owner_user_id, source_install_id, channel_kind, local_message_id, channel, body_text, thread_key, sent_at, created_at, updated_at)
  SELECT md5('m' || g)::uuid, t, md5('i' || t)::uuid, 'text', 'm' || g, 'sms', md5(g::text) || md5((g + 1)::text) || md5((g + 2)::text) || md5((g + 3)::text), 'th', old, old, old
    FROM generate_series(0, {size['msgs'] - 1}) g
  UNION ALL SELECT md5('om' || g)::uuid, o, md5('i' || o)::uuid, 'text', 'm' || g, 'sms', 'x', 'th', old, old, old FROM generate_series(1, {size['o_msgs']}) g;
{links}
  INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, content_hash, sort_at, created_at, updated_at)
  SELECT o, md5('om' || g)::uuid, md5('od0')::uuid, repeat('0', 64), old, old, old FROM generate_series(1, {size['o_links']}) g;
  INSERT INTO public.cloud_message_files (owner_user_id, cloud_message_id, local_attachment_id, filename, content_hash)
  SELECT t, md5('m' || g)::uuid, 'a' || g, 'f', repeat('0', 64) FROM generate_series(1, 5) g;
  INSERT INTO public.mcp_connections (id, user_id, client_id, provider, client_name, redirect_uri, resource, scope, notice_version, status, activated_at)
  SELECT md5('cx' || u)::uuid, u, (SELECT client_id FROM public.mcp_oauth_clients ORDER BY client_id LIMIT 1), 'anthropic', 'fx', 'fx', 'fx', 'mcp:read', 1, 'active', old FROM unnest(ARRAY[t, o]) u;
  INSERT INTO public.mcp_tokens (token_sha256, connection_id, kind, pepper_version, expires_at)
  SELECT sha256((u::text || k)::bytea), md5('cx' || u)::uuid, k, 1, now() + interval '1 hour' FROM unnest(ARRAY[t, o]) u, unnest(ARRAY['access', 'refresh']) k;
  INSERT INTO public.transaction_submissions (organization_id, submitted_by, local_transaction_id, property_address)
  SELECT org, t, 'fx4298-' || g, 'fixture' FROM generate_series(1, 6) g;
  PERFORM set_config('fx.seed_ms', round(extract(epoch FROM clock_timestamp() - t0) * 1000)::text, true);
END
$seed4298$;
"""


HEAD = """SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '18s';
DO $guard4298$ BEGIN
  IF to_regclass('public.cloud_file_purges') IS NULL OR (SELECT md5(prosrc) FROM pg_proc WHERE oid = 'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)'::regprocedure) <> '2acec8dc173cef2f8ed646aab5236bf8' THEN
    RAISE EXCEPTION 'REHEARSAL refused: not the keepr-test state this was written for'; END IF;
  IF pg_database_size(current_database()) > 300000000 THEN RAISE EXCEPTION 'REHEARSAL refused: the database is at % bytes; let autovacuum reuse the last fixture first', pg_database_size(current_database()); END IF;
END $guard4298$;
"""


def cases(pins):
    """name -> (kind, text, the text its refusal must contain; None = must pass)"""
    pre, app, post = gen.preread(pins), gen.apply(pins), gen.postread(pins)
    m = pins['target_counts']['cloud_messages']
    c = {
        'pre_clean': ('pre', pre, None),
        'post_not_applied': ('post', post, 'verdict not_applied'),
        'post_running': ('post', post, 'verdict running'),
        'apply_clean_then_post': ('apply+post', app, 'verdict applied'),
        'C1_pre_pin_one_character': ('pre', swap(pre, 'a24848f4d61353f179068e315c2e6e40', 'b24848f4d61353f179068e315c2e6e40', 'C1'), 'set_my_cloud_autosave(uuid,boolean,integer,uuid) body is a24848f4'),
        'C1b_apply_pin_one_character': ('apply', swap(app, 'a24848f4d61353f179068e315c2e6e40', 'b24848f4d61353f179068e315c2e6e40', 'C1b'), 'APPLY 4298 REFUSED, nothing changed'),
        'C2_pre_messages_off_by_one': ('pre', swap(pre, f'm.n = {m} ', f'm.n = {m + 1} ', 'C2'), 'accounts with exactly the pinned counts: 0'),
        'C2b_apply_messages_off_by_one': ('apply', swap(app, f'm.n = {m} ', f'm.n = {m + 1} ', 'C2b'), 'accounts with exactly the pinned counts: 0'),
        'C2c_apply_parties_off_by_one': ('apply', gen.apply({**pins, 'target_counts': {**pins['target_counts'], 'cloud_deal_parties': 22}}), 'cloud_deal_parties: the account has 21 rows, pinned 22'),
        'C3_other_account_touched': ('apply', swap(app, '  t2 := clock_timestamp();\n', "  DELETE FROM public.cloud_messages WHERE id = md5('om40')::uuid;\n  t2 := clock_timestamp();\n", 'C3'), 'cloud_messages: other accounts had 40 rows, now 39'),
        'C3b_other_account_updated': ('apply', swap(app, '  t2 := clock_timestamp();\n', "  UPDATE public.cloud_deals SET status = 'x' WHERE id = md5('od1')::uuid;\n  t2 := clock_timestamp();\n", 'C3b'), 'public.cloud_deals: this transaction updated 1 rows'),
        'C3c_submission_deleted': ('apply', swap(app, '  t2 := clock_timestamp();\n', "  DELETE FROM public.transaction_submissions WHERE local_transaction_id = 'fx4298-1';\n  t2 := clock_timestamp();\n", 'C3c'), 'transaction_submissions: the account had 6 rows, now 5'),
        'C4_call_removed': ('apply', swap(app, 'r := public.set_my_cloud_autosave(t, false, NULL, v_install);', "r := '{\"success\": true, \"enabled\": false}';", 'C4'), 'cloud_messages: %s rows of the account left' % m),
        'C5_computer_not_passed': ('apply', swap(app, 't, false, NULL, v_install)', 't, false, NULL, NULL)', 'C5'), 'the function answered install_required'),
        'C6_todo_pin_left': ('apply', gen.apply({**pins, 'target_counts': {**pins['target_counts'], 'cloud_blobs': None}}), 'TODO-PIN left: cloud_blobs'),
        'C7_no_internal_role_term': ('pre', pre, 'of them with Keepr Cloud on and an internal role: 0'),
    }
    return c


def controls(pins):
    out = ["DO $ctl4298$\nDECLARE res jsonb := '{}'; v jsonb; e text; left_n bigint; BEGIN"]
    for name, (kind, text, _) in cases(pins).items():
        block = do_block(text) if kind.startswith('apply') else None
        out.append(f"  BEGIN\n    PERFORM set_config('keepr4298.pre', '', true), set_config('keepr4298.apply', '', true), set_config('keepr4298.post', '', true);")
        if name.startswith('C7'):
            out.append("    DELETE FROM public.internal_roles WHERE user_id = current_setting('fx.t')::uuid;")
        if name == 'post_running':
            out.append("    PERFORM set_config('application_name', 'removal4298apply', true);")
        if kind in ('pre', 'post'):
            out.append("    PERFORM set_config('transaction_read_only', 'on', true);")
        out.append(f"    EXECUTE $case4298${block}$case4298$;" if block else run_read(text, 'keepr4298.' + kind))
        if kind == 'apply+post':
            out.append(run_read(gen.postread(pins), 'keepr4298.post'))
        out.append("    RAISE EXCEPTION 'PASSED % verdict %', left(coalesce(nullif(current_setting('keepr4298.pre'), ''), nullif(current_setting('keepr4298.apply'), ''), ''), 3500),"
                   " coalesce(nullif(current_setting('keepr4298.post'), '')::jsonb->>'verdict', '-');")
        out.append("  EXCEPTION WHEN OTHERS THEN GET STACKED DIAGNOSTICS e = MESSAGE_TEXT;")
        out.append("    SELECT count(*) INTO left_n FROM public.cloud_messages WHERE owner_user_id = current_setting('fx.t')::uuid;")
        out.append(f"    res := res || jsonb_build_object('{name}', jsonb_build_array(e, left_n));\n  END;")
    out.append("  PERFORM set_config('fx.res', res::text, true);\nEND $ctl4298$;")
    return '\n'.join(out)


FINAL = """DO $final4298$ BEGIN RAISE EXCEPTION 'REHEARSAL-ANSWER %', jsonb_build_object('seed_ms', current_setting('fx.seed_ms'),
  'licensed_account', (SELECT l.licensed FROM public._cloud_autosave_license(current_setting('fx.t')::uuid) l),
  'db_bytes', pg_database_size(current_database()),
  'lock_modes', (SELECT jsonb_object_agg(z.mode, z.tables) FROM (SELECT k.mode, jsonb_agg(DISTINCT c.relname ORDER BY c.relname) AS tables FROM pg_locks k JOIN pg_class c ON c.oid = k.relation
                  WHERE k.pid = pg_backend_pid() AND c.relkind = 'r' AND c.relnamespace <> 'pg_catalog'::regnamespace AND k.mode <> 'AccessShareLock' GROUP BY k.mode) z),
  'res', nullif(current_setting('fx.res', true), '')::jsonb, 'pre', nullif(current_setting('keepr4298.pre', true), '')::jsonb,
  'apply', nullif(current_setting('keepr4298.apply', true), '')::jsonb, 'post', nullif(current_setting('keepr4298.post', true), '')::jsonb); END $final4298$;
"""


def main():
    outdir, mode = sys.argv[1], sys.argv[2]
    size = SIZES[mode]
    pins = fixture_pins(size)
    parts = [HEAD, prod_body() + '\n', "SET LOCAL session_replication_role = replica;\n", seed(size), "SET LOCAL session_replication_role = origin;\n"]
    if mode == 'big':
        ap = swap(gen.apply(pins), f"SET LOCAL statement_timeout = '{gen.APPLY_TIMEOUT}';", "SET LOCAL statement_timeout = '11s';", 'time limit')
        parts += ['DO $r$ DECLARE v jsonb; BEGIN\n' + run_read(gen.preread(pins), 'keepr4298.pre') + '\nEND $r$;\n', ap,
                  "SET LOCAL application_name = '';\nDO $r$ DECLARE v jsonb; BEGIN\n" + run_read(gen.postread(pins), 'keepr4298.post') + '\nEND $r$;\n']
    else:
        parts.append(controls(pins))
    parts.append(FINAL)
    path = os.path.join(outdir, f'rehearse-{mode}.sql')
    open(path, 'w').write(''.join(p if p.endswith('\n') else p + '\n' for p in parts))
    print(path)


def judge(answer):
    """python3 -I rehearse.py <answer.json> judge: compare the controls answer with what each case must say"""
    import json
    t = json.load(open(answer))['message']
    d = json.JSONDecoder().raw_decode(t[t.index('REHEARSAL-ANSWER ') + 17:])[0]
    pins, bad = fixture_pins(SIZES['controls']), 0
    for name, (kind, _, want) in cases(pins).items():
        msg, left = d['res'][name]
        ok = left == 140 and (msg.startswith('PASSED') if kind == 'post' or want is None or want.startswith('verdict') else not msg.startswith('PASSED')) and (want is None or want in msg)
        bad += not ok
        print('ok ' if ok else 'BAD', name, '|', msg[:230])
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    judge(sys.argv[1]) if sys.argv[2] == 'judge' else main()
