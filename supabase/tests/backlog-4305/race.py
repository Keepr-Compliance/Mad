"""BACKLOG-4305: the two-session files, their committed fixture and their judge. Imported by gen.py. WRITTEN, NOT SENT.

LIMITED form, a gate BEFORE the committed apply: the new function exists only inside session B's own rolled-back transaction. Session A runs the locking
statements of approve, exchange, refresh, a tool call and the personal disconnect, cut out of the migrations as they stand, stops after the first lock
until B waits for it, and goes on. FULL form, AFTER the committed apply: the real functions on both sides.
The fixture is two invented admins in one invented brokerage. Every file that ends connections names that brokerage by its fixed id and refuses any other."""
import base64
import hashlib
import json
import re

import harness as H
import migration as M
from migration import REL, V, edit, lit, rd

OUT = 'pii-allow-uuid: invented fixture id'
ID = {k: f'00000000-0000-4305-8101-{n:012d}' for n, k in enumerate(('person', 'org', 'member', 'plan', 'c_live', 'c_other', 'c_pending', 'c_old', 'person2', 'member2', 'c_second'), 1)}   # pii-allow-uuid: invented fixture ids, zeros
MAIL2 = 'race-4305b@example.test'      # a second active admin of the brokerage: the one who is removed
MAIL, SLUG, LIKE = 'race-4305@example.test', 'fx4305race', 'race-%@example.test'
CLIENT = 'kpr_c_race4305aaaaaaaaaaaaaa'
RES, REDIR = 'https://race-4305.example.test/api/mcp', 'https://claude.ai/api/mcp/auth_callback'
SECRET, VERIFIER = 'race-4305-portal-secret', 'race-4305-verifier-' + 'v' * 40
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b'=').decode()
sha = lambda b: hashlib.sha256(b).digest()
CHALLENGE = b64(sha(VERIFIER.encode()))
MINUTE, HOUR = 'extract(minute FROM clock_timestamp())', "extract(hour FROM clock_timestamp() AT TIME ZONE 'UTC')"
dig = lambda name: f"sha256(convert_to('race-4305-{name}', 'UTF8'))"      # what an app or the portal holds; the tables keep the sha256 of it
key = lambda name: sha(sha(f'race-4305-{name}'.encode()))
# names picked so that a plain order by key meets the used code before the unused one, and the expired token before the live one
_pick = lambda a, b: next((f'{a}{i}', f'{b}{i}') for i in range(99) if key(f'{a}{i}') < key(f'{b}{i}'))
CODE_USED, CODE_NEW = _pick('code-used-', 'code-new-')
TOK_OLD, TOK_LIVE = _pick('rt-expired-', 'rt-live-')
GUARD = H.HEAD[H.HEAD.index('DO $guard4305$'):]
NAMES = {'state': 'state-read', 'setup': '0-setup-COMMITS', 'down': '9-teardown-COMMITS',
         'a-approve': '1a-approve-COMMITS', 'a-exchange': '2a-exchange', 'a-refresh': '3a-refresh', 'a-tool': '4a-tool-call', 'a-personal': '5a-personal-disconnect', 'a-second': '6a-second-press', 'a-removal': '7a-admin-removed',
         'b-order': 'b-press-no-second-try', 'b-press': 'b-press', 'b-wrong-tokens': 'b-WRONG-connections-before-tokens', 'b-wrong-requests': 'b-WRONG-connections-before-requests', 'b-wrong-brokerage': 'b-WRONG-no-brokerage-lock',
         'f-approve': 'full-1a-approve', 'f-exchange': 'full-2a-exchange', 'f-refresh': 'full-3a-refresh', 'f-tool': 'full-4a-tool-call', 'f-personal': 'full-5a-personal-disconnect', 'f-second': 'full-6a-second-press', 'f-removal': 'full-7a-admin-removed',
         'f-press': 'full-b-press'}
path = lambda k: f'{REL}/race-4305-{NAMES[k]}.sql'
PAIRS_1 = [('a-approve', 'b-order'), ('a-exchange', 'b-order'), ('a-refresh', 'b-order'), ('a-tool', 'b-order'), ('a-personal', 'b-press'), ('a-second', 'b-press')]
PAIRS_2 = [('a-removal', 'b-order'), ('a-approve', 'b-order'), ('a-refresh', 'b-wrong-tokens'), ('a-approve', 'b-wrong-requests'), ('a-removal', 'b-wrong-brokerage')]
FULL = [(f'f-{x}', 'f-press') for x in ('approve', 'exchange', 'refresh', 'tool', 'personal', 'second', 'removal')]
SITTINGS = {'limited-1': PAIRS_1, 'limited-2': PAIRS_2, 'full': FULL}
SEND = {form: ['state', 'setup', *(k for p in pairs for k in p), 'down', 'state'] for form, pairs in SITTINGS.items()}

# ------------------------------------------------------------------------------------------------ the texts of the other functions, cut out as they stand
_fn = lambda f, name: M.prosrc(M.stmt_of(rd('supabase/migrations/' + f), name))
APPROVE = _fn('20270105100000_backlog_4297_ai_connections_enforce.sql', 'mcp_authorize_approve')
ENTER = _fn('20270105100000_backlog_4297_ai_connections_enforce.sql', '_mcp_enter')
EXCHANGE = _fn('20261220200000_backlog_4276_team_connect.sql', 'mcp_exchange_code')
REFRESH = _fn('20261118190000_backlog_4263_mcp_register_refresh_bounds.sql', 'mcp_refresh')
GUARD_LAST = rd('supabase/migrations/20261021040000_backlog_4027_idp_roles.sql')
PERSONAL = _fn('20261112170000_backlog_4238_mcp_oauth_server.sql', '_mcp_disconnect_all_for')


def cut(text, start, n=1):
    """the n-th statement that starts so, through its semicolon, comments dropped"""
    i = -1
    for _ in range(n):
        i = text.index(start, i + 1)
    return re.sub(r'\s*/\*.*?\*/|\s+--[^\n]*', '', text[i:text.index(';', i) + 1])


def put(stmt, **names):
    for a, b in names.items():
        assert re.search(rf'\b{a}\b', stmt), (a, stmt[:80])
        stmt = re.sub(rf'\b{a}\b', lambda m: b, stmt)
    return '    ' + re.sub(r'\s+', ' ', stmt).strip() + '\n'


hx = lambda name: dig(name)
SAY = "v_z"
_req = "(SELECT q.id FROM public.mcp_authorization_requests q WHERE q.claimed_by = v_z AND q.status = 'pending' ORDER BY q.id LIMIT 1)"
_ins = cut(APPROVE, 'INSERT INTO public.mcp_connections')
STEPS = {   # first lock, then what the function does after it
    'a-approve': (put(cut(APPROVE, 'UPDATE public.mcp_authorization_requests r'), p_request_id='v_req_id', p_browser_binding_sha256=hx('bind'), v_uid='v_z', p_nonce="'race-4305-nonce'", v_gen='0', v_shown="'deal'", v_td='NULL', v_ed='NULL', v_access="'personal'"),
                  put(cut(APPROVE, 'DELETE FROM public.mcp_connections c'), v_uid='v_z')
                  + put(_ins, v_uid='v_z', v_access="'personal'") + put(cut(APPROVE, 'INSERT INTO public.mcp_authorization_codes'), p_code_digest="convert_to('race-4305-approved-' || v_req.id, 'UTF8')")),
    'a-exchange': (put(cut(EXCHANGE, 'UPDATE public.mcp_authorization_codes k'), p_code_digest=hx(CODE_NEW)),
                   put(cut(EXCHANGE, "UPDATE public.mcp_connections c")) + put(cut(EXCHANGE, 'DELETE FROM public.mcp_connections c', 3)) + put(cut(EXCHANGE, 'INSERT INTO public.mcp_tokens'), p_at_digest=hx('at-new'), p_rt_digest=hx('rt-new'))),
    'a-refresh': (put(cut(REFRESH, 'UPDATE public.mcp_tokens t'), p_rt_digest=hx(TOK_LIVE), p_client_id=lit(CLIENT), p_resource=lit(RES)),
                  put(cut(REFRESH, 'INSERT INTO public.mcp_tokens'), p_new_at_digest=hx('at-next'), p_new_rt_digest=hx('rt-next')) + put(cut(REFRESH, 'DELETE FROM public.mcp_tokens o'))),
    'a-tool': (put(cut(ENTER, 'UPDATE public.mcp_connections SET last_used_at'), **{'id = g': 'id = g'}).replace('g.connection_id', 'v_c'), ''),
    'a-personal': (put(cut(PERSONAL, 'DELETE FROM public.mcp_connections c'), p_user_id='v_z'), put(cut(PERSONAL, 'DELETE FROM public.mcp_authorization_requests r'), p_user_id='v_z')),
    'a-second': (f"    v_t := public._mcp_bump('org_disconnect:' || v_o::text, interval '1 hour', {M.PER_HOUR});\n", ''),
}
# An active admin is removed: the membership DELETE (its last-admin guard takes the brokerage's row FOR UPDATE), then what BACKLOG-4306's trigger will take:
# the brokerage's row FOR KEY SHARE, and that person's rows in the action's own order, cut out of the action
assert 'PERFORM 1 FROM public.organizations o WHERE o.id = OLD.organization_id FOR UPDATE;' in GUARD_LAST and 'BEFORE DELETE' in GUARD_LAST
_of2 = lambda part: re.sub(r'\s*/\*.*?\*/', '', part).replace('v_members', 'ARRAY[v_z2]')
# sent as the portal sends it: the other admin's own DELETE under row security. As the owner of the database the guard would take no lock
_claims = "PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_z, 'role', 'authenticated')::text, true), set_config('request.jwt.claim.sub', v_z::text, true), set_config('request.jwt.claim.role', 'authenticated', true);\n"
STEPS['a-removal'] = ('    ' + _claims + "    EXECUTE 'SET LOCAL ROLE authenticated';\n    DELETE FROM public.organization_members m WHERE m.id = v_m2 AND m.user_id = v_z2 AND m.organization_id = v_o;\n"
                      "    GET DIAGNOSTICS v_n = ROW_COUNT;\n    EXECUTE 'RESET ROLE';\n    IF v_n <> 1 THEN RAISE EXCEPTION 'the admin removed % members', v_n; END IF;\n",
                      _of2(M.S_ORG).replace('p_org', 'v_o') + ''.join(_of2(p) for p in (M.S_REQ, M.S_COD, M.S_TOK, M.S_CON)) + '    DELETE FROM public.mcp_connections c WHERE c.user_id = ANY (ARRAY[v_z2]);\n')
assert "'org_disconnect:' || p_org::text, interval '1 hour', " in M.FN[M.F]
_c = lambda: f"  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_z, 'role', 'authenticated')::text, true), set_config('request.jwt.claim.sub', v_z::text, true), set_config('request.jwt.claim.role', 'authenticated', true);\n"
_conn = {'secret': lit(SECRET), 'client': lit(CLIENT), 'res': lit(RES)}
REAL = {   # the real call of the full form, and what it must answer
    'f-approve': f"public.mcp_authorize_approve({_req}, {hx('bind')}, 'race-4305-nonce', {hx('code-full')})",
    'f-exchange': f"public.mcp_exchange_code({_conn['secret']}, {hx(CODE_NEW)}, {lit(VERIFIER)}, {_conn['client']}, {lit(REDIR)}, {_conn['res']}, {hx('at-new')}, {hx('rt-new')})",
    'f-refresh': f"public.mcp_refresh({_conn['secret']}, {hx(TOK_LIVE)}, {_conn['client']}, {_conn['res']}, {hx('at-next')}, {hx('rt-next')})",
    'f-tool': f"public.mcp_get_status({_conn['secret']}, {hx('at-live')}, {_conn['res']})",
    'f-personal': 'public.mcp_disconnect_all_mine()',
    'f-second': 'public.disconnect_org_ai_apps(v_o)',
    'f-removal': None,      # no function removes a member: the statements of the limited form, on the committed database
}

# ------------------------------------------------------------------------------------------------ session B
_raw = lambda s: edit(s, 'lock_not_available OR deadlock_detected', 'division_by_zero', 'no second try')
B_TEXT = {'b-press': M.FN[M.F], 'b-order': _raw(M.FN[M.F]),
          # the likely wrong builds: the connections first (their tokens go with them); the connections, then the requests, as the personal disconnect
          'b-wrong-tokens': _raw(edit(edit(edit(M.FN[M.F], M.S_COD, ''), M.S_TOK, ''), M.S_CON, M.S_CON)),
          'b-wrong-brokerage': _raw(edit(M.FN[M.F], M.S_ORG, '')),
          'b-wrong-requests': _raw(edit(edit(M.FN[M.F], M.S_REQ, ''), M.S_EVT, M.S_REQ + M.S_EVT))}

# ------------------------------------------------------------------------------------------------ the fixture
TOUCHED = ['auth.users', 'public.users', 'public.organizations', 'public.organization_plans', 'public.organization_members', 'public.mcp_oauth_clients', M.REQ, M.CONN, M.COD, M.TOK, M.LOG, 'public.mcp_rate_counters', 'public.ai_app_connect_notices']
MADE = {'auth.users.id': 2, 'public.organizations.id': 1, 'public.organization_plans.id': 1, 'public.organization_plans.organization_id': 1, 'public.organization_members.id': 2,
        'public.organization_members.organization_id': 2, 'public.organization_members.user_id': 2, 'public.mcp_authorization_requests.claimed_by': 3, 'public.mcp_connections.id': 5, 'public.mcp_connections.user_id': 5,
        'public.mcp_authorization_codes.connection_id': 3, 'public.mcp_tokens.connection_id': 7}
ADDS = {'auth.users': 2, 'public.organizations': 1, 'public.organization_plans': 1, 'public.organization_members': 2, 'public.mcp_oauth_clients': 1, M.REQ: 3, M.CONN: 5, M.COD: 3, M.TOK: 7}
js = lambda x: lit(json.dumps(x, separators=(',', ':'), sort_keys=True)) + '::jsonb'
DECL = ("DECLARE\n" + ''.join(f"  {v} uuid := '{ID[k]}';   -- {OUT}\n" for v, k in (('v_z', 'person'), ('v_o', 'org'), ('v_m', 'member'), ('v_p', 'plan'), ('v_c', 'c_live'), ('v_z2', 'person2'), ('v_m2', 'member2')))
        + "  v_have jsonb := '{}'; v_pick record; v_row jsonb; v_n bigint; v_k bigint; v_race text[]; v_t text; v_unread text[] := '{}'; v_t0 timestamptz := clock_timestamp();\n")
IDS = 'ARRAY[' + ', '.join(f"'{i}'::uuid /* {OUT} */" for i in ID.values()) + ']'
# one scan per table: every uuid column of public, auth.users.id, and in any other schema every column with a foreign key to a table of the fixture
CENSUS = ("  v_have := '{}';\n  FOR v_pick IN\n"
          "    SELECT format('%I.%I', ns.nspname, cl.relname) AS tbl, string_agg(format('%L, count(*) FILTER (WHERE %I = ANY ($1))', att.attname, att.attname), ', ' ORDER BY att.attnum) AS cols\n"
          "      FROM pg_catalog.pg_class cl JOIN pg_catalog.pg_namespace ns ON ns.oid = cl.relnamespace\n"
          "      JOIN pg_catalog.pg_attribute att ON att.attrelid = cl.oid AND att.attnum > 0 AND NOT att.attisdropped AND att.atttypid = 'uuid'::regtype\n"
          "     WHERE cl.relkind IN ('r', 'p') AND NOT cl.relispartition AND (ns.nspname = 'public' OR (ns.nspname, cl.relname, att.attname) = ('auth', 'users', 'id')\n"
          "         OR EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.contype = 'f' AND k.conrelid = cl.oid AND att.attnum = ANY (k.conkey)\n"
          "                       AND k.confrelid IN ('auth.users'::regclass, 'public.users'::regclass, 'public.organizations'::regclass, 'public.organization_members'::regclass, 'public.organization_plans'::regclass)))\n"
          "     GROUP BY ns.nspname, cl.relname ORDER BY 1\n  LOOP\n"
          "    IF NOT (has_schema_privilege(split_part(v_pick.tbl, '.', 1), 'USAGE') AND has_table_privilege(v_pick.tbl, 'SELECT')) THEN v_unread := v_unread || v_pick.tbl; CONTINUE; END IF;\n"
          "    EXECUTE format('SELECT jsonb_build_object(%s) FROM %s', v_pick.cols, v_pick.tbl) INTO v_row USING v_ids;\n"
          "    v_have := v_have || (SELECT coalesce(jsonb_object_agg(v_pick.tbl || '.' || x.key, x.value ORDER BY x.key) FILTER (WHERE x.value <> '0'::jsonb), '{}') FROM jsonb_each(v_row) x);\n"
          "  END LOOP;\n")
DECLC = DECL + f"  v_ids uuid[] := {IDS};\n"
COUNTS = 'jsonb_build_object(' + ', '.join(f"'{t}', (SELECT count(*) FROM {t})" for t in TOUCHED) + ')'
OUTSIDE = f"(SELECT count(*) FROM {M.CONN} c LEFT JOIN auth.users acc ON acc.id = c.user_id WHERE lower(coalesce(acc.email, '')) NOT IN ('{MAIL}', '{MAIL2}'))"
OTHERS = f"ARRAY(SELECT lower(acc.email) FROM auth.users acc WHERE lower(acc.email) LIKE '{LIKE}' ORDER BY 1)"


def refuse(who, cond, mark, why, args=''):
    why = why.replace("'", "''")
    return f"  IF {cond} THEN   /*RACE:{mark}*/\n    RAISE EXCEPTION 'race {who} REFUSED, nothing kept: {why}'{args};\n  END IF;\n"


def head(k, says, lock='3s'):
    return (f"-- race-4305-{NAMES[k]}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            "-- NOT PART OF THE ROLLED-BACK SITTINGS: a committed fixture on the hosted TEST database; needs its own before-note.\n"
            f"-- Send list, sessions and stop rules: {REL}/README.md, \"Two sessions\". One call per file.\n" + ''.join(f'-- {l}\n' for l in says)
            + f"SET LOCAL statement_timeout = '25s';\nSET LOCAL lock_timeout = '{lock}';\nSET LOCAL idle_in_transaction_session_timeout = '60s';\n" + GUARD)


def state():
    # one SELECT, so that it can be read again at any time; the guard is in the WHERE of nothing: it writes nothing and names only the fixture's own account
    return (f"-- race-4305-{NAMES['state']}.sql (generated by {REL}/gen.py; do not hand-edit). One SELECT, writes nothing. TEST DATABASE ONLY.\n"
            "-- Answer (HTTP 200), one row. Before the setup and after the teardown: clean true, race_accounts [], the SAME counts and the SAME\n"
            "-- outside_connections (AI app connections of accounts that are not the fixture's; none may be ended by any file here).\n"
            f"SELECT jsonb_build_object('race', 'state', 'clean', NOT EXISTS (SELECT 1 FROM auth.users acc WHERE lower(acc.email) LIKE '{LIKE}') AND NOT EXISTS (SELECT 1 FROM public.organizations g WHERE g.slug = '{SLUG}')\n"
            f"         AND NOT EXISTS (SELECT 1 FROM public.mcp_oauth_clients w WHERE w.client_id = '{CLIENT}'),\n"
            f"       'race_accounts', {OTHERS}, 'outside_connections', {OUTSIDE},\n"
            f"       'ledger_max', (SELECT max(m.version) FROM {M.LEDGER} m), 'action_there', pg_catalog.to_regprocedure('{M.SIGS[M.F]}') IS NOT NULL,\n"
            f"       'counts', {COUNTS}, 'minute', {MINUTE}) AS answer;\n")


FACTS = f'{REL}/facts-4305-admin-removed.sql'
GUARD_BODY = re.search(r'(?s)FUNCTION public\._guard_last_admin\(\)\nRETURNS trigger.*?AS \$function\$(.*?)\$function\$;', GUARD_LAST).group(1)


def facts():
    """what the "admin removed" pair rests on and this kit does not create; one row, nothing about people"""
    mem = "pg_catalog.to_regclass('public.organization_members')"
    trig = lambda name, fn, before, ev: (  # tgtype: 1 row, 2 before, 4 insert, 8 delete, 16 update
        f"EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = {mem} AND t.tgname = '{name}' AND NOT t.tgisinternal AND t.tgenabled IN ('O', 'A')"
        f" AND t.tgfoid = pg_catalog.to_regprocedure('public.{fn}()') AND (t.tgtype::integer & 1) = 1 AND (t.tgtype::integer & 2) = {2 if before else 0} AND (t.tgtype::integer & {ev}) = {ev} AND t.tgqual IS NULL)")
    terms = [
        ('a: the policy of brokerage admins, for ALL, authenticated only',
         f"EXISTS (SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid = {mem} AND p.polname = 'organization_members_all_public' AND p.polcmd = '*' AND p.polpermissive"
         " AND ARRAY(SELECT pg_catalog.pg_get_userbyid(r.x)::text FROM unnest(p.polroles) r(x) ORDER BY 1) = ARRAY['authenticated']"
         " AND strpos(pg_catalog.pg_get_expr(p.polqual, p.polrelid), 'is_org_admin(') > 0 AND strpos(pg_catalog.pg_get_expr(p.polqual, p.polrelid), 'service_role') > 0)"),
        ('a: no restrictive policy on the table', f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid = {mem} AND NOT p.polpermissive)"),
        ('b: authenticated may SELECT and DELETE', f"pg_catalog.has_table_privilege('authenticated', {mem}, 'SELECT') AND pg_catalog.has_table_privilege('authenticated', {mem}, 'DELETE')"),
        ('b: row security is on', f"(SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = {mem})"),
        ('c: _guard_last_admin_del, before delete, enabled', trig('_guard_last_admin_del', '_guard_last_admin', True, 8)),
        ('c: _guard_last_admin_upd, before update, enabled', trig('_guard_last_admin_upd', '_guard_last_admin', True, 16)),
        ('c: the guard is the text of 20261021040000 (the brokerage FOR UPDATE, the roles)',
         f"(SELECT pg_catalog.md5(p.prosrc) = '{M.md5(GUARD_BODY)}' FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._guard_last_admin()'))"),
        ('d: org_billing_contact_member_delete_guard, before delete, enabled', trig('org_billing_contact_member_delete_guard', '_org_billing_contact_member_delete_guard', True, 8)),
        ('d: org_member_change_log, after delete, enabled', trig('org_member_change_log', '_org_member_change_log', False, 8)),
    ]
    return (f"-- {FACTS.split('/')[-1]} (generated by {REL}/gen.py; do not hand-edit). One SELECT over the catalogs, writes nothing. TEST DATABASE ONLY.\n"
            "-- Send before the second limited sitting and again before the full form. Answer (HTTP 200), one row: ok true and red []. Anything else: the pair\n"
            '-- "admin removed" would show nothing or something else; stop and report. delete_triggers and policies are for the note: another name there is a new fact.\n'
            "WITH term(k, good) AS (VALUES\n" + ',\n'.join(f'  ({lit(k)}, ({q}) IS TRUE)' for k, q in terms) + ")\n"
            "SELECT jsonb_build_object('facts', 'admin removed', 'ok', (SELECT bool_and(t.good) FROM term t), 'red', ARRAY(SELECT t.k FROM term t WHERE NOT t.good ORDER BY t.k),\n"
            f"       'delete_triggers', ARRAY(SELECT t.tgname::text FROM pg_catalog.pg_trigger t WHERE t.tgrelid = {mem} AND NOT t.tgisinternal AND t.tgenabled <> 'D' AND (t.tgtype::integer & 8) = 8 ORDER BY 1),\n"
            f"       'policies', ARRAY(SELECT p.polname::text FROM pg_catalog.pg_policy p WHERE p.polrelid = {mem} ORDER BY 1),\n"
            f"       'policy', (SELECT pg_catalog.pg_get_expr(p.polqual, p.polrelid) FROM pg_catalog.pg_policy p WHERE p.polrelid = {mem} AND p.polname = 'organization_members_all_public')) AS answer;\n")


def setup():
    conn = lambda cid, st, redir, prov, at, act, who='v_z': (f"({lit(ID[cid])}::uuid /* {OUT} */, {who}, '{CLIENT}', '{prov}', 'Race fixture', {redir}, '{RES}', 'mcp:read', v_n, '{st}', {at}, {act})")
    body = (refuse('setup', f'{MINUTE} > 10', 'minute', 'minute % is not in 0 to 10: wait for the next hour', f', {MINUTE}')
            + refuse('setup', f'{HOUR} = 4', 'hour', 'not in the hour of 04 UTC')
            + f"  v_race := {OTHERS};\n" + refuse('setup', 'cardinality(v_race) > 0', 'other', 'the account of a two-session fixture is there, one sitting at a time: %', ', v_race')
            + refuse('setup', f"NOT EXISTS (SELECT 1 FROM {M.LEDGER} m WHERE m.version = '{M.NTV}')", 'ledger', f'migration {M.NTV} is not applied')
            + CENSUS + refuse('setup', "clock_timestamp() - v_t0 > interval '6 seconds'", 'slow', 'the count of the fixed ids took more than 6 s; the teardown needs two within 25 s')
            + refuse('setup', "v_unread <> '{}'", 'unread', 'tables that cannot be read here: %', ', v_unread')
            + refuse('setup', f"v_have <> '{{}}'::jsonb OR EXISTS (SELECT 1 FROM public.organizations g WHERE g.slug = '{SLUG}') OR EXISTS (SELECT 1 FROM public.mcp_oauth_clients w WHERE w.client_id = '{CLIENT}')", 'exists', 'a fixed id, the slug or the client is already there: %', ', v_have')
            + "  -- triggers off, so nothing else is written. The four token columns are empty text, as the sign-in service writes them\n  SET LOCAL session_replication_role = replica;\n"
              "  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at, confirmation_token, recovery_token, email_change_token_new, email_change)\n"
              f"  VALUES (v_z, '{MAIL}', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{\"provider\":\"email\"}}', '{{}}', now(), now(), '', '', '', ''),\n"
              f"         (v_z2, '{MAIL2}', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{\"provider\":\"email\"}}', '{{}}', now(), now(), '', '', '', '');\n"
              f"  INSERT INTO public.organizations (id, name, slug) VALUES (v_o, 'Fixture 4305 race', '{SLUG}');\n"
              "  INSERT INTO public.organization_plans (id, organization_id, plan_id, feature_overrides) VALUES (v_p, v_o, (SELECT l.id FROM public.plans l WHERE l.tier = 'team' ORDER BY l.sort_order, l.name LIMIT 1), '{}');\n"
              "  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (v_m, v_o, v_z, 'admin', 'active'), (v_m2, v_o, v_z2, 'admin', 'active');\n"
              f"  INSERT INTO public.mcp_oauth_clients (client_id, client_name, redirect_uris, ip_sha256) VALUES ('{CLIENT}', 'Race fixture', ARRAY['{REDIR}'], {dig('ip')});\n"
              "  SELECT s.notice_version INTO v_n FROM public.mcp_settings s WHERE s.id;\n"
              "  -- a connection in use; one of another app; one approved and not exchanged, to the same address as the first (dated\n  -- 15 minutes ahead: an approval ends pending ones older than 15 minutes, and the sitting may last that long); one approved an hour ago\n"
              f"  INSERT INTO {M.CONN} (id, user_id, client_id, provider, client_name, redirect_uri, resource, scope, notice_version, status, consented_at, activated_at) VALUES\n    "
              + ',\n    '.join([conn('c_live', 'active', lit(REDIR), 'anthropic', "now() - interval '2 days'", "now() - interval '2 days'"), conn('c_other', 'active', "(SELECT min(w.redirect_uri) FROM public.mcp_redirect_allowlist w WHERE w.provider = 'openai')", 'openai', "now() - interval '1 day'", "now() - interval '1 day'"),
                                conn('c_pending', 'pending', lit(REDIR), 'anthropic', "now() + interval '15 minutes'", 'NULL'), conn('c_old', 'pending', lit(REDIR), 'anthropic', "now() - interval '1 hour'", 'NULL'), conn('c_second', 'active', lit(REDIR), 'anthropic', "now() - interval '3 days'", "now() - interval '3 days'", 'v_z2')]) + ";\n"
              f"  INSERT INTO {M.COD} (code_sha256, connection_id, client_id, redirect_uri, code_challenge, resource, created_at, expires_at, used_at) VALUES\n"
              + ',\n'.join(f"    (sha256({dig(n)}), '{ID[c]}' /* {OUT} */, '{CLIENT}', '{REDIR}', '{CHALLENGE}', '{RES}', {made}, {end}, {used})" for n, c, made, end, used in
                           ((CODE_USED, 'c_live', "now() - interval '2 days'", "now() - interval '2 days' + interval '60 seconds'", "now() - interval '2 days'"), (CODE_NEW, 'c_pending', 'now()', "now() + interval '1 hour'", 'NULL'), ('code-old', 'c_old', "now() - interval '1 hour'", "now() - interval '59 minutes'", 'NULL'))) + ";\n"
              f"  INSERT INTO {M.TOK} (token_sha256, connection_id, kind, pepper_version, issued_at, expires_at, used_at)\n"
              "  SELECT sha256(x.d), x.c, x.kind, s.pepper_version, x.made, x.ends, x.used FROM public.mcp_settings s, (VALUES\n"
              + ',\n'.join(f"    ({dig(n)}, '{ID[c]}'::uuid /* {OUT} */, '{kind}', {made}, {end}, {used})" for n, c, kind, made, end, used in
                           (('at-live', 'c_live', 'access', 'now()', "now() + interval '1 hour'", 'NULL::timestamptz'), (TOK_LIVE, 'c_live', 'refresh', 'now()', "now() + interval '30 days'", 'NULL'),
                            (TOK_OLD, 'c_live', 'refresh', "now() - interval '32 days'", "now() - interval '2 days'", "now() - interval '2 days'"), ('at-other', 'c_other', 'access', 'now()', "now() + interval '1 hour'", 'NULL'), ('rt-other', 'c_other', 'refresh', 'now()', "now() + interval '30 days'", 'NULL'),
                            ('at-second', 'c_second', 'access', 'now()', "now() + interval '1 hour'", 'NULL'), ('rt-second', 'c_second', 'refresh', 'now()', "now() + interval '30 days'", 'NULL')))
              + ") x(d, c, kind, made, ends, used) WHERE s.id;\n"
              "  -- three requests the person looks at\n"
              f"  INSERT INTO {M.REQ} (id, client_id, redirect_uri, code_challenge, resource, scope, browser_binding_sha256, status, claimed_by, consent_nonce_sha256, expires_at, message_scope_shown, message_scope_generation_shown, access_shown)\n"
              f"  SELECT 'race4305request' || lpad(g::text, 7, '0'), '{CLIENT}', '{REDIR}', '{CHALLENGE}', '{RES}', 'mcp:read', {dig('bind')}, 'pending', v_z, sha256(convert_to('race-4305-nonce', 'UTF8')), now() + interval '1 hour', 'deal', 0, 'personal' FROM generate_series(1, 3) g;\n"
              "  SET LOCAL session_replication_role = origin;\n"
            + CENSUS + refuse('setup', f'v_have IS DISTINCT FROM {js(MADE)}', 'made', 'the rows made are not the expected ones: %', ', v_have'))
    return (head('setup', ['COMMITS. Answer (HTTP 200): one row {"race": "setup done", "counts"}. HTTP 400, "race setup REFUSED, nothing kept": nothing was written.', 'Lost answer: the state read, never this file again.'])
            + "DO $race$\n" + DECLC + "BEGIN\n" + body + "END\n$race$;\n" + f"SELECT jsonb_build_object('race', 'setup done', 'counts', {COUNTS}, 'outside_connections', {OUTSIDE}) AS answer;\n")


CHECK_FIX = lambda step: (refuse(f'step {step}', f"NOT EXISTS (SELECT 1 FROM public.organizations g JOIN public.organization_members m ON m.organization_id = g.id JOIN auth.users acc ON acc.id = m.user_id WHERE g.id = v_o AND g.slug = '{SLUG}' AND m.user_id = v_z AND acc.email = '{MAIL}')"
                                 " OR (SELECT count(*) FILTER (WHERE m.user_id IN (v_z, v_z2)) * 10 + count(*) FROM public.organization_members m WHERE m.organization_id = v_o) <> 22", 'fixture', "the brokerage of the fixed id is not the fixture's")
                          + refuse(f'step {step}', f'{MINUTE} > 16', 'late', 'minute % is past 16: send the teardown', f', {MINUTE}'))
LEDGER = lambda step, there: refuse(f'step {step}', f"{'NOT ' if there else ''}EXISTS (SELECT 1 FROM {M.LEDGER} m WHERE m.version = '{V}')", 'form', f"migration {V} is {'not applied: this is the full form' if there else 'applied: send the full form'}")
SECRET_ON = f"  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to('{SECRET}', 'UTF8')), enabled = true, connect_requires_cloud = false WHERE id;\n"
# until another session waits for this one, at most 8 s
WAIT = ("    FOR i IN 1..160 LOOP\n      v_seen := EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE NOT l.granted AND pg_catalog.pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(l.pid)));\n"
        "      EXIT WHEN v_seen;\n      PERFORM pg_catalog.pg_sleep(0.05);\n    END LOOP;\n")
A_DECL = "  v_seen boolean := false; v_req_id text; v_req public.mcp_authorization_requests%ROWTYPE; v_conn uuid; v_code public.mcp_authorization_codes%ROWTYPE; v_user uuid; v_redir text; v_scope text; v_pepper smallint; v_uses text;\n"
ROW = lambda step: f"jsonb_build_object('step', '{step}', 't', v_t, 'someone_waited', v_seen)"


def side_a(k):
    first, rest = STEPS[k]
    step, commits = NAMES[k].split('-')[0].upper(), k == 'a-approve'
    pre = {'a-approve': f"  v_req_id := {_req};\n" + refuse(f'step {step}', 'v_req_id IS NULL', 'request', 'no request is left')}.get(k, "  SELECT s.pepper_version INTO v_pepper FROM public.mcp_settings s WHERE s.id;\n" if k in ('a-refresh', 'a-exchange') else '')
    pre += f"  v_conn := v_c;\n  v_user := v_z;\n" if k == 'a-refresh' else ''
    body = (LEDGER(step, False) + CHECK_FIX(step) + pre + "  BEGIN\n" + first + WAIT + rest + "    v_t := coalesce(v_t, 'ok');\n  EXCEPTION WHEN OTHERS THEN v_t := SQLSTATE || ' ' || left(SQLERRM, 80);\n  END;\n")
    if k == 'a-removal':
        body = body.replace(LEDGER(step, False), '')
    says = [f"Session A; its session B file 1 s later. Runs the locking statements of the {NAMES[k][3:].replace('-COMMITS', '').replace('-', ' ')}, stops after the first lock until B waits, then goes on."]
    if commits:
        return (head(k, says + ['COMMITS one approved request and its connection. Answer (HTTP 200): {"race": "A", "step", "t": "ok", "someone_waited": true}.'], '12s') + "DO $race$\n" + DECL + A_DECL + "BEGIN\n" + body
                + refuse(f'step {step}', "v_t <> 'ok'", 'approve', '%', ', v_t') + f"  PERFORM set_config('race4305.answer', {ROW(step)}::text, true);\nEND\n$race$;\nSELECT jsonb_build_object('race', 'A') || pg_catalog.current_setting('race4305.answer')::jsonb AS answer;\n")
    return head(k, says + ['Rolled back. Answer (HTTP 400): RACE-A-ANSWER {"step", "t", "someone_waited"}.'], '12s') + "DO $race$\n" + DECL + A_DECL + "BEGIN\n" + body + f"  RAISE EXCEPTION 'RACE-A-ANSWER %', {ROW(step)};\nEND\n$race$;\n"


def full_a(k):
    if REAL[k] is None:
        return side_a('a-removal').replace(NAMES['a-removal'], NAMES[k]).replace(f"'step', '{NAMES['a-removal'].split('-')[0].upper()}'", f"'step', '{NAMES[k].split('-')[1].upper()}'")
    step = NAMES[k].split('-')[1].upper()
    body = (LEDGER(step, True) + CHECK_FIX(step) + (SECRET_ON if k not in ('f-personal', 'f-second') else '') + _c()
            + f"  BEGIN\n    v_row := to_jsonb({REAL[k]});\n    v_t := CASE WHEN v_row ->> 'ok' = 'true' THEN 'ok' ELSE left(v_row::text, 200) END;\n" + WAIT + "  EXCEPTION WHEN OTHERS THEN v_t := SQLSTATE || ' ' || left(SQLERRM, 80);\n  END;\n")
    return (head(k, ['Session A; race-4305-full-b-press.sql 1 s later in session B. The real function, then its locks are held until B waits.', 'Rolled back. Answer (HTTP 400): RACE-A-ANSWER {"step", "t": "ok", "someone_waited": true}.'], '12s')
            + "DO $race$\n" + DECL + A_DECL + "BEGIN\n" + body + f"  RAISE EXCEPTION 'RACE-A-ANSWER %', {ROW(step)};\nEND\n$race$;\n")


B_END = (f"  v_t0 := clock_timestamp();\n  BEGIN\n    v_row := public.disconnect_org_ai_apps(v_o);\n    v_t := 'ok';\n  EXCEPTION WHEN OTHERS THEN v_t := SQLSTATE;\n  END;\n"
         "  RAISE EXCEPTION 'RACE-B-ANSWER %', jsonb_build_object('build', v_build, 't', v_t, 'answer', v_row, 'press_s', round(extract(epoch FROM clock_timestamp() - v_t0)::numeric, 2),\n"
         f"    'left', (SELECT count(*) FROM {M.CONN} c WHERE c.user_id IN (v_z, v_z2)), 'outside', {OUTSIDE},\n"
         f"    'body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{M.SIGS[M.F]}')));\n")


def side_b(k):
    full = k == 'f-press'
    said = {'b-press': 'the function as committed in the migration', 'b-order': 'the same steps without the second try, so that a wrong order cannot hide behind it', 'f-press': 'the committed function',
            'b-wrong-tokens': 'WRONG ON PURPOSE: connections before codes and tokens, no second try. Exactly one of the two sessions must answer 40P01',
            'b-wrong-brokerage': 'WRONG ON PURPOSE: without the lock on the brokerage, no second try. Exactly one of the two sessions must answer 40P01',
            'b-wrong-requests': 'WRONG ON PURPOSE: connections before requests, no second try. It must leave the connection that A approved ("left": 1)'}[k]
    body = LEDGER('B', full) + CHECK_FIX('B') + f"  v_build := '{k}';\n"
    if not full:
        body += f"  FOREACH v_s IN ARRAY {H.H1.arr(H.H1.statements(M.MIGRATION), '$m$')} LOOP EXECUTE v_s; END LOOP;\n"
        if k != 'b-press':
            body += f"  EXECUTE $f${B_TEXT[k][:B_TEXT[k].index(chr(10) + 'REVOKE ')]}$f$;\n"
    return (head(k, [f'Session B, 1 s after its session A file. {said[0].upper() + said[1:]}.', 'Rolled back. Answer (HTTP 400): RACE-B-ANSWER {"build", "t", "answer", "press_s", "left", "outside", "body"}.']
                 + ([] if full else [f"The migration runs inside this call: mcp_call_log is locked until it ends, about as long as the press waits."]), '3s')
            + "DO $race$\n" + DECL + "  v_build text; v_s text;\nBEGIN\n" + body + _c() + B_END + "END\n$race$;\n")


# after k approvals (0 to 2) the hour-old pending connection is gone and k new ones are there, each with its code
AFTER = (f"  v_k := (SELECT count(*) FROM {M.REQ} q WHERE q.claimed_by = v_z AND q.status = 'approved');\n"
         f"  v_row := {js(MADE)} || jsonb_build_object('public.mcp_connections.id', 5 - least(v_k, 1), 'public.mcp_connections.user_id', 5 + v_k - least(v_k, 1), 'public.mcp_authorization_codes.connection_id', 3 - least(v_k, 1));\n")
DELETES = [(M.TOK, f'x.connection_id IN (SELECT c.id FROM {M.CONN} c WHERE c.user_id IN (v_z, v_z2))', '7'), (M.COD, f'x.connection_id IN (SELECT c.id FROM {M.CONN} c WHERE c.user_id = v_z)', '3 + v_k - least(v_k, 1)'),
           (M.CONN, 'x.user_id IN (v_z, v_z2)', '5 + v_k - least(v_k, 1)'), (M.REQ, f"x.claimed_by = v_z AND x.client_id = '{CLIENT}'", '3'), ('public.mcp_oauth_clients', f"x.client_id = '{CLIENT}'", '1'),
           ('public.organization_members', '(x.id, x.user_id) IN ((v_m, v_z), (v_m2, v_z2)) AND x.organization_id = v_o', '2'), ('public.organization_plans', 'x.id = v_p AND x.organization_id = v_o', '1'),
           ('public.organizations', f"x.id = v_o AND x.slug = '{SLUG}'", '1'), ('auth.users', f"(x.id, x.email::text) IN ((v_z, '{MAIL}'), (v_z2, '{MAIL2}'))", '2')]


def down():
    # v_row is overwritten by the census: the expected rows are kept in v_t
    body = (AFTER + "  v_t := v_row::text;\n" + CENSUS + refuse('teardown', 'v_have IS DISTINCT FROM v_t::jsonb', 'found', "the rows of the fixed ids are not exactly the fixture's: %, expected %", ', v_have, v_t')
            + "  SET LOCAL session_replication_role = replica;\n"
            + ''.join(f"  DELETE FROM {t} x WHERE {c};\n  GET DIAGNOSTICS v_n = ROW_COUNT;\n" + refuse('teardown', f'v_n <> {n}', 'exact', f'% rows of {t}, expected %', f', v_n, {n}') for t, c, n in DELETES)
            + "  SET LOCAL session_replication_role = origin;\n" + CENSUS + refuse('teardown', "v_have <> '{}'::jsonb", 'empty', 'rows are left: %', ', v_have'))
    return (head('down', ['COMMITS. ALWAYS sent once the setup was, also after a stop, before minute 18; it has no time check of its own.',
                          'Answer (HTTP 200): one row {"race": "teardown done", "counts", "outside_connections"}: those of the first state read. HTTP 400, "race teardown REFUSED,',
                          'nothing kept": stop and report what it names; delete nothing by hand. Lost answer: the state read, never this file again.'])
            + "DO $race$\n" + DECLC + "BEGIN\n" + body + "END\n$race$;\n" + f"SELECT jsonb_build_object('race', 'teardown done', 'counts', {COUNTS}, 'outside_connections', {OUTSIDE}) AS answer;\n")


def files():
    out = {FACTS: facts(), path('state'): state(), path('setup'): setup(), path('down'): down()}
    out.update({path(k): side_a(k) for k in STEPS})
    out.update({path(k): side_b(k) for k in ('b-order', 'b-press', 'b-wrong-tokens', 'b-wrong-requests', 'b-wrong-brokerage', 'f-press')})
    out.update({path(k): full_a(k) for k in REAL})
    return out


def sends(show):
    print('-- read before limited-2 and again before full: 1 read each time, not counted in their sends')
    show(FACTS)
    for form, when in (('limited-1', 'BEFORE the apply'), ('limited-2', 'BEFORE the apply, another hour than the first'), ('full', 'AFTER the apply, before any production card')):
        print(f'-- two sessions, {form}, {when}: {len(SEND[form])} sends')
        for k in SEND[form]:
            show(path(k))


def problems(files):
    bad = []
    for k in NAMES:
        t = files[path(k)]
        if k == 'state':
            continue
        if GUARD not in t:
            bad.append(f'{path(k)}: may run on another database')
        # the action for the fixture's brokerage only, however it is spelled; no other fixed id; connections changed by the known statements only
        own = re.sub(r'(?m)--.*$|/\*(?!RACE).*?\*/', '', re.sub(r'(?s)\$(m|f)\$.*?\$\1\$', "''", t))
        if 'public.disconnect_org_ai_apps(v_o)' in own and (f"v_o uuid := '{ID['org']}'" not in own or '/*RACE:fixture*/' not in own):
            bad.append(f"{path(k)}: calls the action for something other than the fixture's brokerage")
        if re.search(r'(?i)disconnect_org_|org_ai_apps', own.replace('public.disconnect_org_ai_apps(v_o)', '').replace(M.SIGS[M.F], '')) or len(re.findall(r'\bv_o\s*:=|\bv_z2?\s*:=|INTO\s+v_(?:o|z2?)\b', own)):
            bad.append(f"{path(k)}: calls the action for something other than the fixture's brokerage")
        if set(re.findall(r'(?i)[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', own)) - set(ID.values()) - {'00000000-0000-0000-0000-000000000000'}:
            bad.append(f'{path(k)}: names a fixed id that is not of the fixture')
        left = own
        for known in [l for st in STEPS.values() for part in st for l in part.split('\n') if l.strip()] + [f'  DELETE FROM {tab} x WHERE {c};' for tab, c, _ in DELETES] + [SECRET_ON.rstrip('\n')]:
            left = left.replace(known, '')
        m = re.search(r'(?i)\b(' + ('' if k == 'setup' else 'INSERT\\s+INTO|') + r'UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE|COPY)\s+(TABLE\s+)?(ONLY\s+)?("?public"?\s*\.\s*)?"?mcp_\w+', left)
        if m:
            bad.append(f'{path(k)}: changes connections with another statement: {m.group(0)}')
        commits = k in ('setup', 'down', 'a-approve')
        if commits != ('COMMITS' in NAMES[k]) or commits == bool(re.search(r"RAISE EXCEPTION 'RACE-[AB]-ANSWER ", t)):
            bad.append(f'{path(k)}: the name does not say whether it commits')
        if re.search(r'\bCOMMIT\b', t):
            bad.append(f'{path(k)}: names COMMIT')
        if k[0] in 'abf' and '/*RACE:late*/' not in t:
            bad.append(f'{path(k)}: has no time check')
    if any(f'/*RACE:{m}*/' not in files[path('setup')] for m in ('minute', 'hour', 'other', 'exists', 'made')) or any(f"{c}" not in files[path('setup')] for c in ('confirmation_token', 'recovery_token', 'email_change_token_new')):
        bad.append(f"{path('setup')}: a check or a token column is missing")
    if any(len(x) > 20 for x in SEND.values()):
        bad.append('race: more than 20 sends in a sitting')
    return bad


def plants(f):
    sub = lambda k, a, b: {**f, path(k): f[path(k)].replace(a, b)}
    late = '  v_t0 := clock_timestamp();\n  BEGIN\n'
    assert late in f[path('b-press')]
    return [('a two-session file that calls the action differently', sub('b-press', late, "  PERFORM to_jsonb(public.disconnect_org_ai_apps(o.id)) FROM public.organizations o;\n" + late), "other than the fixture's brokerage"),
            ('a two-session file that takes the brokerage from the table', sub('f-press', late, '  SELECT o.id INTO v_o FROM public.organizations o LIMIT 1;\n' + late), "other than the fixture's brokerage"),
            ('a two-session file with another id', sub('f-press', late, "  PERFORM '12345678-1234-1234-1234-123456789012'::uuid;\n" + late), 'a fixed id that is not of the fixture'),   # pii-allow-uuid: a made-up id in a planted fault
            ('a two-session file that deletes connections', sub('b-press', late, '  DELETE FROM public.mcp_connections;\n' + late), 'changes connections with another statement'),
            ('a two-session file without the guard', sub('b-press', GUARD, ''), 'may run on another database'),
            ('the action for another brokerage', sub('f-press', 'public.disconnect_org_ai_apps(v_o)', 'public.disconnect_org_ai_apps(v_z)'), "other than the fixture's brokerage"),
            ('the action without the check of the fixture', sub('f-second', '/*RACE:fixture*/', ''), "other than the fixture's brokerage"),
            ('a session file that does not roll back', sub('a-refresh', "RAISE EXCEPTION 'RACE-A-ANSWER %'", "RAISE WARNING 'x %'"), 'whether it commits'),
            ('a setup that takes any hour', sub('setup', '/*RACE:hour*/', ''), 'a check or a token column is missing'), ('a session file without its time check', sub('f-tool', '/*RACE:late*/', ''), 'has no time check')]


# ------------------------------------------------------------------------------------------------ judge
def plain(text):
    """JSON documents that start a line (the sender's bodies) become their message or rows; other lines stay"""
    out, i, text = [], 0, text.replace('\r\n', '\n')
    while i < len(text):
        e = text.find('\n', i)
        e = len(text) if e < 0 else e
        if text[i:i + 1] in ('{', '['):
            try:
                v, e = json.JSONDecoder().raw_decode(text, i)
            except ValueError:
                v = None
            if v is not None:
                while isinstance(v, dict) and set(v) & {'message', 'error', 'result'}:
                    v = v.get('message', v.get('error', v.get('result')))
                out.append(plain(v) if isinstance(v, str) else json.dumps(v))
                i = e
                continue
        out.append(text[i:e])
        i = e + 1
    return '\n'.join(out)


def answers(text):
    out, text = [], plain(text)
    for m in re.finditer(r'RACE-([AB])-ANSWER\s+(?=\{)|(?=\{\s*"race"\s*:\s*")|(?=\{[^{}]*"race"\s*:\s*")', text):
        if m.group(1) is None and (m.start() > 0 and text[:m.start()].count('RACE-') and False):
            continue
        a = json.JSONDecoder().raw_decode(text, m.end())[0]
        out.append((m.group(1) or a['race'], a))
    return out


def judge(text, form='limited-1'):
    """every answer of a sitting, in send order"""
    if form not in SEND:
        return [f'no such form: {form}'], []
    try:
        got, bad, lines = answers(text), [], []
    except ValueError as x:
        return [f'unreadable answer: {x}'], []
    pairs = SITTINGS[form]
    want = ['state', 'setup done'] + ['A', 'B'] * len(pairs) + ['teardown done', 'state']
    if [n for n, _ in got] != want:
        return [f'answers {[n for n, _ in got]}, expected {want} (send order)'], []
    a = [x for _, x in got]
    need = lambda ok, what: None if ok else bad.append(what)
    first, made, gone, last = a[0], a[1], a[-2], a[-1]
    for k, s in (('first', first), ('last', last)):
        need(s.get('clean') is True and s.get('race_accounts') == [], f'{k} state read: not clean')
        need(s.get('action_there') is (form == 'full'), f'{k} state read: the action is {"not " if form == "full" else ""}there')
    need(bool(first.get('counts')) and first.get('counts') == last.get('counts') == gone.get('counts'), 'the counts after the teardown are not those before the setup')
    need({t: n + ADDS.get(t, 0) for t, n in (first.get('counts') or {}).items()} == made.get('counts'), 'the setup did not add exactly its rows')
    outside = {json.dumps(x.get('outside_connections', x.get('outside'))) for x in [first, made, gone, last] + a[3:-2:2]}
    need(len(outside) == 1 and 'null' not in outside, f'connections of other accounts changed: {sorted(outside)}')
    done = 0
    for (ka, kb), x, y in zip(pairs, a[2:-2:2], a[3:-2:2]):
        step = NAMES[ka].split('-')[1 if ka[0] == 'f' else 0].upper()
        say = f'{ka} / {kb}'
        lines.append(f"{say}: A {x.get('t')}, waited for {x.get('someone_waited')}; B {y.get('t')} {json.dumps(y.get('answer'))} in {y.get('press_s')} s, left {y.get('left')}")
        body = M.FN_MD5[M.F] if kb in ('b-press', 'f-press') else M.md5(M.prosrc(B_TEXT[kb])) if kb in B_TEXT else None
        need(x.get('step') == step and y.get('build') == kb, f'{say}: answers of other files')
        need(y.get('body') == body, f'{say}: the build under test was not in place')
        need(x.get('someone_waited') is True, f'{say}: B did not wait for A: the pair shows nothing; send both again')
        done += ka == 'a-approve'
        ok = {'ok': True, 'disconnected': 3, 'people': 2}
        if kb in ('b-wrong-tokens', 'b-wrong-brokerage'):
            need([str(x.get('t'))[:5], y.get('t')].count('40P01') == 1, f'{say}: not exactly one 40P01: the pair cannot see a wrong order')
        elif kb == 'b-wrong-requests':
            need(x.get('t') == 'ok' and y.get('t') == 'ok' and y.get('left') == 1, f'{say}: the wrong order did not leave the approved connection: the pair is blind')
        else:
            need(y.get('t') == 'ok' and y.get('answer') == ok and y.get('left') == 0, f'{say}: B {y.get("t")} {json.dumps(y.get("answer"))}, left {y.get("left")}')
            need(x.get('t') == 'ok' or (ka == 'a-personal' and str(x.get('t')).startswith('40P01')), f'{say}: A {x.get("t")}')
    return bad, lines


def selftest():
    """the judge on planted answers"""
    def sitting(form):
        pairs = SITTINGS[form]
        c0 = {t: 7 for t in TOUCHED}
        st = {'race': 'state', 'clean': True, 'race_accounts': [], 'outside_connections': 5, 'action_there': form == 'full', 'counts': c0}
        out = [('', st), ('', {'race': 'setup done', 'counts': {t: 7 + ADDS.get(t, 0) for t in TOUCHED}, 'outside_connections': 5})]
        for ka, kb in pairs:
            wt, wr = kb in ('b-wrong-tokens', 'b-wrong-brokerage'), kb == 'b-wrong-requests'
            x = {'step': NAMES[ka].split('-')[1 if ka[0] == 'f' else 0].upper(), 't': 'ok', 'someone_waited': True}
            out.append(('', {'race': 'A', **x}) if ka == 'a-approve' else ('A', x))
            out.append(('B', {'build': kb, 't': '40P01' if wt else 'ok', 'answer': None if wt else {'ok': True, 'disconnected': 3, 'people': 2}, 'press_s': 1.1, 'left': 5 if wt else 1 if wr else 0, 'outside': 5,
                              'body': M.FN_MD5[M.F] if kb in ('b-press', 'f-press') else M.md5(M.prosrc(B_TEXT[kb]))}))
        return out + [('', {'race': 'teardown done', 'counts': c0, 'outside_connections': 5}), ('', st)]
    text = lambda s: ''.join(json.dumps({'message': f'ERROR: P0001: RACE-{n}-ANSWER {json.dumps(a)}\nCONTEXT: x'}) + '\n' if n else json.dumps([{'answer': a}]) + '\n' for n, a in s)
    for form in SEND:
        s = sitting(form)
        yield not judge(text(s), form)[0], f'race judge, {form}: a good sitting {judge(text(s), form)[0][:3]}'
        alter = lambda i, **k: text(s[:i] + [(s[i][0], {**s[i][1], **k})] + s[i + 1:])
        for what, t in (('B did not wait', alter(4, someone_waited=False)), ('a deadlock in a right order', alter(5, t='40P01', answer=None)), ('a connection left', alter(5, left=1)), ('busy', alter(5, answer={'ok': False, 'error': 'busy'})),
                        ('another build in place', alter(7, body='0')), ('connections of others changed', alter(5, outside=4)), ('a row left behind', alter(len(s) - 1, counts={**s[0][1]['counts'], M.CONN: 8})),
                        ('an answer missing', text(s[:-1])), ('the account still there', alter(len(s) - 1, clean=False, race_accounts=[MAIL])), ('the other form', alter(0, action_there=form != 'full'))):
            yield bool(judge(t, form)[0]), f'race judge, {form}: refuses: {what}'
        if form == 'limited-2':
            pos = {kb: 3 + 2 * n for n, (_, kb) in enumerate(SITTINGS[form])}
            for i, what in ((pos['b-wrong-tokens'], 'tokens'), (pos['b-wrong-brokerage'], 'the brokerage')):
                yield bool(judge(alter(i, t='ok', answer={'ok': True, 'disconnected': 3, 'people': 2}), form)[0]), f'race judge: refuses: no deadlock in the wrong order ({what})'
            yield bool(judge(alter(pos['b-wrong-requests'], left=0), form)[0]), 'race judge: refuses: nothing left in the other wrong order'
