"""BACKLOG-4306: the two-session files, their committed fixture and their judge. Imported by gen.py.

Limited form: session A runs the statements of the other call, cut out of the migrations; session B runs the migration in its own rolled-back transaction, then
sends the DELETE or UPDATE. Full form: the real functions, triggers and statements on both sides.
The fixture is three invented admins in one invented brokerage; two of them have AI apps. Every file names that brokerage by its fixed id."""
import json
import re

import calls4306 as H
import mig4306 as M
from mig4306 import CONN, COD, DUE, LEDGER, LOG, MEM, REL, REQ, TOK, V, edit, lit
import race as R5

OUT = R5.OUT
ID = {k: f'00000000-0000-4306-8101-{n:012d}' for n, k in enumerate(('person', 'org', 'member', 'plan', 'c_live', 'c_other', 'c_pending', 'c_old', 'person2', 'member2', 'c_second', 'person3', 'member3', 'due'), 1)}   # pii-allow-uuid: invented fixture ids, zeros
MAILS = {'person': 'race-4306@example.test', 'person2': 'race-4306b@example.test', 'person3': 'race-4306c@example.test'}
SLUG, LIKE, CLIENT = 'fx4306race', R5.LIKE, 'kpr_c_race4306aaaaaaaaaaaaaa'
RES, REDIR, SECRET, VERIFIER, CHALLENGE, dig = R5.RES, R5.REDIR, R5.SECRET, R5.VERIFIER, R5.CHALLENGE, R5.dig      # digests of invented strings, as in the 4305 kit
CODE_USED, CODE_NEW, TOK_OLD, TOK_LIVE = R5.CODE_USED, R5.CODE_NEW, R5.TOK_OLD, R5.TOK_LIVE
MINUTE, HOUR = R5.MINUTE, R5.HOUR
GUARD = H.HEAD[H.HEAD.index('DO $guard4306$'):]
UP = lambda t: t.replace(R5.CLIENT, CLIENT)
NAMES = {
    'state': 'state-read', 'setup': '0-setup-COMMITS', 'down': '9-teardown-COMMITS',
    # the other call, in steps (limited form)
    'a-approve': 'a-approve-COMMITS', 'a-exchange': 'a-exchange', 'a-refresh': 'a-refresh', 'a-tool': 'a-tool-call', 'a-personal': 'a-personal-disconnect', 'a-press': 'a-press', 'a-held': 'a-tool-call-held', 'a-press-held': 'a-press-held',
    'b-remove': 'b-remove-one-try', 'b-remove-agent': 'b-remove-agent-one-try', 'b-remove-real': 'b-remove', 'b-deact': 'b-deactivate-one-try', 'b-deact-real': 'b-deactivate', 'b-work': 'b-job',
    'b-wrong-tokens': 'b-WRONG-connections-before-tokens', 'b-wrong-requests': 'b-WRONG-connections-before-requests', 'b-wrong-deact': 'b-WRONG-deactivation-all-or-nothing',
    # the real calls (full form)
    'f-approve': 'full-a-approve', 'f-exchange': 'full-a-exchange', 'f-refresh': 'full-a-refresh', 'f-tool': 'full-a-tool-call', 'f-personal': 'full-a-personal-disconnect', 'f-press': 'full-a-press', 'f-remove': 'full-a-admin-removed',
    'f-held': 'full-a-tool-call-held', 'f-work': 'full-a-job', 'f-brokerage': 'full-a-brokerage-deleted',
    'c-due': 'full-c-due-row-COMMITS', 'f-due': 'full-a-due-row-held', 'g-taken': 'full-b-due-row', 'g-wrong-taken': 'full-b-WRONG-waits-for-the-due-row',
    'g-remove': 'full-b-remove', 'g-remove-2': 'full-b-remove-second-admin', 'g-remove-agent': 'full-b-remove-agent', 'g-press': 'full-b-press', 'g-deact': 'full-b-deactivate', 'g-work': 'full-b-job'}
path = lambda k: f'{REL}/race-4306-{NAMES[k]}.sql'
SITTINGS = {
    'limited-1': [('a-approve', 'b-remove'), ('a-exchange', 'b-remove'), ('a-refresh', 'b-remove'), ('a-tool', 'b-remove'), ('a-press', 'b-remove'), ('a-press', 'b-remove-agent'), ('a-personal', 'b-remove-real'), ('a-refresh', 'b-deact')],
    'limited-2': [('a-held', 'b-deact-real'), ('a-approve', 'b-deact'), ('a-personal', 'b-deact-real'), ('a-press-held', 'b-deact'), ('a-held', 'b-work'), ('a-refresh', 'b-wrong-tokens'), ('a-approve', 'b-wrong-requests'), ('a-held', 'b-wrong-deact')],
    'full-1': [('f-approve', 'g-remove'), ('f-exchange', 'g-remove'), ('f-refresh', 'g-remove'), ('f-tool', 'g-remove'), ('f-personal', 'g-remove'), ('f-press', 'g-remove'), ('f-remove', 'g-press'), ('f-remove', 'g-remove-2')],
    'full-2': [('f-held', 'g-deact'), ('f-held', 'g-work'), ('f-remove', 'g-work'), ('f-work', 'g-remove'), ('f-brokerage', 'g-remove-agent'), ('f-due', 'g-taken'), ('f-due', 'g-wrong-taken')]}
BEFORE = {('f-due', 'g-taken'): 'c-due'}      # sent before its pair: commits a row that is due
SEND = {form: ['state', 'setup', *(k for p in pairs for k in (*([BEFORE[p]] if p in BEFORE else []), *p)), 'down', 'state'] for form, pairs in SITTINGS.items()}
is_full = lambda form: form.startswith('full')

# ------------------------------------------------------------------------------------------------ the fixture
TOUCHED = R5.TOUCHED
MADE = {**R5.MADE, 'auth.users.id': 3, 'public.organization_members.id': 3, 'public.organization_members.organization_id': 3, 'public.organization_members.user_id': 3}
ADDS = {**R5.ADDS, 'auth.users': 3, 'public.organization_members': 3}
VARS = (('v_z', 'person'), ('v_o', 'org'), ('v_m', 'member'), ('v_p', 'plan'), ('v_c', 'c_live'), ('v_z2', 'person2'), ('v_m2', 'member2'), ('v_z3', 'person3'), ('v_m3', 'member3'), ('v_d', 'due'))
DECL = ("DECLARE\n" + ''.join(f"  {v} uuid := '{ID[k]}';   -- {OUT}\n" for v, k in VARS)
        + "  v_have jsonb := '{}'; v_pick record; v_row jsonb; v_n bigint; v_k bigint; v_race text[]; v_t text; v_unread text[] := '{}'; v_t0 timestamptz := clock_timestamp();\n")
IDS = 'ARRAY[' + ', '.join(f"'{i}'::uuid /* {OUT} */" for i in ID.values()) + ']'
DECLC = DECL + f"  v_ids uuid[] := {IDS};\n"
CENSUS, COUNTS, js = R5.CENSUS, R5.COUNTS, R5.js
OUTSIDE = f"(SELECT count(*) FROM {CONN} c LEFT JOIN auth.users acc ON acc.id = c.user_id WHERE lower(coalesce(acc.email, '')) NOT IN ({', '.join(lit(m) for m in MAILS.values())}))"
OTHERS = R5.OTHERS
refuse = R5.refuse


def head(k, says, lock='3s'):
    return (f"-- race-4306-{NAMES[k]}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            "-- NOT PART OF THE ROLLED-BACK SITTINGS: a committed fixture on the hosted TEST database; needs its own before-note.\n"
            f"-- Send list, sessions and stop rules: {REL}/README.md, \"Two sessions\". One call per file.\n" + ''.join(f'-- {l}\n' for l in says)
            + f"SET LOCAL statement_timeout = '25s';\nSET LOCAL lock_timeout = '{lock}';\nSET LOCAL idle_in_transaction_session_timeout = '60s';\n" + GUARD)


def state():
    return (f"-- race-4306-{NAMES['state']}.sql (generated by {REL}/gen.py; do not hand-edit). One SELECT, writes nothing. TEST DATABASE ONLY.\n"
            "-- Answer (HTTP 200), one row. Before the setup and after the teardown: clean true, race_accounts [], the SAME counts and the SAME\n"
            "-- outside_connections (AI app connections of accounts that are not the fixture's; none may be ended by any file here).\n"
            f"SELECT jsonb_build_object('race', 'state', 'clean', NOT EXISTS (SELECT 1 FROM auth.users acc WHERE lower(acc.email) LIKE '{LIKE}') AND NOT EXISTS (SELECT 1 FROM public.organizations g WHERE g.slug = '{SLUG}')\n"
            f"         AND NOT EXISTS (SELECT 1 FROM public.mcp_oauth_clients w WHERE w.client_id = '{CLIENT}'),\n"
            f"       'race_accounts', {OTHERS}, 'outside_connections', {OUTSIDE},\n"
            f"       'ledger_max', (SELECT max(m.version) FROM {LEDGER} m), 'triggers_there', pg_catalog.to_regprocedure('{M.SIGS[M.TR]}') IS NOT NULL,\n"
            f"       'counts', {COUNTS}, 'minute', {MINUTE}) AS answer;\n")


def _r5(text):
    """a text of the 4305 fixture with this item's ids, names and client"""
    for k, i in R5.ID.items():
        text = text.replace(i, ID[k])
    return UP(text).replace(R5.SLUG, SLUG).replace(R5.MAIL2, MAILS['person2']).replace(R5.MAIL, MAILS['person']).replace('Fixture 4305', 'Fixture 4306').replace('race4305request', 'race4306request').replace(R5.V, V)


def setup():
    t = R5.setup()
    body = _r5(t[t.index('BEGIN\n', t.index('DO $race$')):t.index('END\n$race$;\n')])
    third = "'{\"provider\":\"email\"}', '{}', now(), now(), '', '', '', '')"
    mail2 = f"(v_z2, '{MAILS['person2']}', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', {third};"
    body = edit(body, mail2, mail2[:-1] + ',\n         ' + mail2.replace('v_z2', 'v_z3').replace(MAILS['person2'], MAILS['person3']), 'the third account')
    body = edit(body, "(v_m2, v_o, v_z2, 'admin', 'active');", "(v_m2, v_o, v_z2, 'admin', 'active'), (v_m3, v_o, v_z3, 'admin', 'active');", 'the third admin')
    body = edit(body, R5.js(R5.MADE), js(MADE), 'the rows made')
    body = edit(edit(body, R5.IDS, IDS, 'ids') if R5.IDS in body else body, R5.M.NTV + "'", M.BEFORE + "'", 'the ledger').replace(f'migration {R5.M.NTV}', f'migration {M.BEFORE}')
    return (head('setup', ['COMMITS. Answer (HTTP 200): one row {"race": "setup done", "counts"}. HTTP 400, "race setup REFUSED, nothing kept": nothing was written.', 'Lost answer: the state read, never this file again.'])
            + "DO $race$\n" + DECLC + body + "END\n$race$;\n" + f"SELECT jsonb_build_object('race', 'setup done', 'counts', {COUNTS}, 'outside_connections', {OUTSIDE}) AS answer;\n")


DELETES = [(t, _r5(c), '3' if t in (MEM, 'auth.users') else n) for t, c, n in R5.DELETES]
DELETES = [(t, {MEM: '(x.id, x.user_id) IN ((v_m, v_z), (v_m2, v_z2), (v_m3, v_z3)) AND x.organization_id = v_o',
                'auth.users': "(x.id, x.email::text) IN (" + ', '.join(f"({v}, '{MAILS[k]}')" for v, k in (('v_z', 'person'), ('v_z2', 'person2'), ('v_z3', 'person3'))) + ')'}.get(t, c), n) for t, c, n in DELETES]
AFTER = R5.AFTER.replace(R5.js(R5.MADE), js(MADE))


def down():
    body = (f"  IF pg_catalog.to_regclass('{DUE}') IS NOT NULL THEN\n" + DUE_GONE + "  END IF;\n" + AFTER + "  v_t := v_row::text;\n" + CENSUS + refuse('teardown', 'v_have IS DISTINCT FROM v_t::jsonb', 'found', "the rows of the fixed ids are not exactly the fixture's: %, expected %", ', v_have, v_t')
            + "  SET LOCAL session_replication_role = replica;\n"
            + ''.join(f"  DELETE FROM {t} x WHERE {c};\n  GET DIAGNOSTICS v_n = ROW_COUNT;\n" + refuse('teardown', f'v_n <> {n}', 'exact', f'% rows of {t}, expected %', f', v_n, {n}') for t, c, n in DELETES)
            + "  SET LOCAL session_replication_role = origin;\n" + CENSUS + refuse('teardown', "v_have <> '{}'::jsonb", 'empty', 'rows are left: %', ', v_have'))
    return (head('down', ['COMMITS. ALWAYS sent once the setup was, also after a stop, before minute 18; it has no time check of its own.',
                          'Answer (HTTP 200): one row {"race": "teardown done", "counts", "outside_connections"}: those of the first state read. HTTP 400, "race teardown REFUSED,',
                          'nothing kept": stop and report what it names; delete nothing by hand. Lost answer: the state read, never this file again.'])
            + "DO $race$\n" + DECLC + "BEGIN\n" + body + "END\n$race$;\n" + f"SELECT jsonb_build_object('race', 'teardown done', 'counts', {COUNTS}, 'outside_connections', {OUTSIDE}) AS answer;\n")


CHECK_FIX = lambda step: (refuse(f'step {step}', f"NOT EXISTS (SELECT 1 FROM public.organizations g JOIN {MEM} m ON m.organization_id = g.id JOIN auth.users acc ON acc.id = m.user_id WHERE g.id = v_o AND g.slug = '{SLUG}' AND m.user_id = v_z AND acc.email = '{MAILS['person']}')"
                                 f" OR (SELECT count(*) FILTER (WHERE m.user_id IN (v_z, v_z2, v_z3)) * 10 + count(*) FROM {MEM} m WHERE m.organization_id = v_o) <> 33", 'fixture', "the brokerage of the fixed id is not the fixture's")
                          + refuse(f'step {step}', f'{MINUTE} > 16', 'late', 'minute % is past 16: send the teardown', f', {MINUTE}'))
LEDGER_IS = lambda step, there: refuse(f'step {step}', f"{'NOT ' if there else ''}EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{V}')", 'form', f"migration {V} is {'not applied: this is the full form' if there else 'applied: send the full form'}")

# ------------------------------------------------------------------------------------------------ what a session does
_claims = lambda who, role: (f"PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', {who}, 'role', '{role}')::text, true), set_config('request.jwt.claim.sub', coalesce({who}::text, ''), true),"
                             f" set_config('request.jwt.claim.role', '{role}', true);\n")
AS_ADMIN = '    ' + _claims('v_z3', 'authenticated')
_one_row = "    GET DIAGNOSTICS v_n = ROW_COUNT;\n    EXECUTE 'RESET ROLE';\n    IF v_n <> 1 THEN RAISE EXCEPTION 'not one membership: %', v_n; END IF;\n"
DELETE_1 = lambda m, z: f"    DELETE FROM {MEM} m WHERE m.id = {m} AND m.user_id = {z} AND m.organization_id = v_o;\n"
REMOVE = lambda m, z: AS_ADMIN + "    EXECUTE 'SET LOCAL ROLE authenticated';\n" + DELETE_1(m, z) + _one_row + f"    v_row := to_jsonb(v_n);\n"
UPDATE_1 = f"    UPDATE {MEM} m SET license_status = 'suspended', scim_synced_at = clock_timestamp() WHERE m.id = v_m AND m.user_id = v_z AND m.organization_id = v_o;\n"
DEACTIVATE = '    ' + _claims('NULL::uuid', 'service_role') + "    EXECUTE 'SET LOCAL ROLE service_role';\n" + UPDATE_1 + _one_row + "    v_row := to_jsonb(v_n);\n"
# a due row whose cut-off is before everything
DUE_0 = f"  INSERT INTO {DUE} (id, organization_id, user_id, cut_off) VALUES (v_d, v_o, v_z, '-infinity');\n"
DUE_GONE = f"    EXECUTE 'DELETE FROM {DUE} x WHERE x.id = $1 AND x.user_id = $2 AND x.cut_off = ''-infinity''' USING v_d, v_z;\n"
TAKE = f"    v_row := to_jsonb(public.{M.W}(v_d, v_o, v_z, '-infinity', NULL));\n"
HELD_ROW = f"    BEGIN\n      PERFORM 1 FROM {DUE} d WHERE d.id = v_d FOR UPDATE NOWAIT;\n      v_held := false;\n    EXCEPTION WHEN lock_not_available THEN v_held := true;\n    END;\n"
DUE_1 = f"    INSERT INTO {DUE} (id, organization_id, user_id, cut_off) VALUES (v_d, v_o, v_z, clock_timestamp() + interval '1 hour');\n"
WORK = DUE_1 + f"    v_row := to_jsonb(public.{M.W}(v_d, v_o, v_z, clock_timestamp() + interval '1 hour', NULL));\n"
PRESS = AS_ADMIN + "    v_row := public.disconnect_org_ai_apps(v_o);\n"
AGENT = f"  UPDATE {MEM} m SET role = 'agent' WHERE m.id = v_m AND m.user_id = v_z AND m.organization_id = v_o;\n"
DO = {'b-remove': REMOVE('v_m', 'v_z'), 'b-remove-agent': REMOVE('v_m', 'v_z'), 'b-remove-real': REMOVE('v_m', 'v_z'), 'b-deact': DEACTIVATE, 'b-deact-real': DEACTIVATE, 'b-work': WORK, 'b-wrong-tokens': REMOVE('v_m', 'v_z'),
      'b-wrong-requests': REMOVE('v_m', 'v_z'), 'b-wrong-deact': DEACTIVATE, 'g-remove': REMOVE('v_m', 'v_z'), 'g-remove-agent': REMOVE('v_m', 'v_z'), 'g-remove-2': REMOVE('v_m2', 'v_z2'), 'g-press': PRESS, 'g-deact': DEACTIVATE, 'g-work': WORK, 'g-taken': TAKE + HELD_ROW, 'g-wrong-taken': TAKE + HELD_ROW}
# one try and a long lock limit
_call_tr, _call_td = f"NULL, {M.RM_LOCK}, v_t0 + interval '{M.RM_STOP} seconds'", f"NULL, {M.DE_LOCK}, clock_timestamp() + interval '{M.DE_STOP} seconds'"
TR_ONE = edit(edit(M.FN[M.TR], _call_tr, "NULL, 12000, v_t0 + interval '20 seconds'"), 'lock_not_available OR deadlock_detected', 'division_by_zero')
TD_ONE = edit(edit(M.FN[M.TD], _call_td, "NULL, 12000, clock_timestamp() + interval '20 seconds'"), 'WHEN query_canceled OR OTHERS THEN   /*NEVER:raise*/', 'WHEN division_by_zero THEN')
_h = M.FN[M.H]
BUILD = {'b-remove': [TR_ONE], 'b-remove-agent': [TR_ONE], 'b-remove-real': [], 'b-deact': [TD_ONE], 'b-deact-real': [], 'b-work': [],
         'b-wrong-tokens': [TR_ONE, edit(edit(_h, M.S_COD, ''), M.S_TOK, '')], 'b-wrong-requests': [TR_ONE, edit(edit(_h, M.S_REQ, ''), M.S_EVT, M.S_REQ + M.S_EVT)],
         'g-wrong-taken': [edit(M.FN[M.W], 'FOR UPDATE SKIP LOCKED', 'FOR UPDATE')],
         'b-wrong-deact': [edit(M.FN[M.TD], 'WHEN query_canceled OR OTHERS THEN   /*NEVER:raise*/', 'WHEN division_by_zero THEN')]}
fn_of = lambda t: re.match(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', t).group(1)
BODIES = lambda k: {f: M.md5(M.prosrc({fn_of(x): x for x in BUILD.get(k, [])}.get(f, M.FN[f]))) for f in (M.H, M.TR, M.TD, M.W)}

WAIT, A_DECL = R5.WAIT, R5.A_DECL
HOLD = "    IF v_seen THEN PERFORM pg_catalog.pg_sleep(3); END IF;\n"
_five = lambda part: re.sub(r'\s*/\*.*?\*/', '', part).replace('v_members', 'ARRAY[v_z, v_z2]').replace('p_org', 'v_o')
M5 = M.M5
STEPS = {k: tuple(UP(x) for x in R5.STEPS[k]) for k in ('a-approve', 'a-exchange', 'a-refresh', 'a-tool', 'a-personal')}
STEPS['a-press'] = (f"    v_t := public._mcp_bump('org_disconnect:' || v_o::text, interval '1 hour', {M5.PER_HOUR});\n" + _five(M5.S_ORG) + _five(M5.S_REQ),
                    ''.join(_five(p) for p in (M5.S_COD, M5.S_TOK, M5.S_CON)) + f'    DELETE FROM {CONN} c WHERE c.user_id = ANY (ARRAY[v_z, v_z2]);\n')
STEPS['a-held'], STEPS['a-press-held'] = STEPS['a-tool'], STEPS['a-press']
HELD = ('a-held', 'a-press-held')
ROW = lambda k: f"jsonb_build_object('step', '{k}', 't', v_t, 'someone_waited', v_seen)"


def side_a(k):
    first, rest = STEPS[k]
    pre = {'a-approve': f"  v_req_id := {R5._req};\n" + refuse(f'step {k}', 'v_req_id IS NULL', 'request', 'no request is left')}.get(k, "  SELECT s.pepper_version INTO v_pepper FROM public.mcp_settings s WHERE s.id;\n" if k in ('a-refresh', 'a-exchange') else '')
    pre += "  v_conn := v_c;\n  v_user := v_z;\n" if k == 'a-refresh' else ''
    body = (LEDGER_IS(k, False) + CHECK_FIX(k) + pre + "  BEGIN\n" + first + WAIT + (HOLD if k in HELD else '') + rest + "    v_t := coalesce(v_t, 'ok');\n  EXCEPTION WHEN OTHERS THEN v_t := SQLSTATE || ' ' || left(SQLERRM, 80);\n  END;\n")
    says = [f"Session A; its session B file 2 s later. Runs the statements of: {NAMES[k][2:].replace('-COMMITS', '').replace('-', ' ')}."]
    if k == 'a-approve':
        return (head(k, says + ['COMMITS one approved request and its connection. Answer (HTTP 200): {"race": "A", "step", "t": "ok", "someone_waited": true}.'], '12s') + "DO $race$\n" + DECL + A_DECL + "BEGIN\n" + body
                + refuse(f'step {k}', "v_t <> 'ok'", 'approve', '%', ', v_t') + f"  PERFORM set_config('race4306.answer', {ROW(k)}::text, true);\nEND\n$race$;\nSELECT jsonb_build_object('race', 'A') || pg_catalog.current_setting('race4306.answer')::jsonb AS answer;\n")
    return head(k, says + ['Rolled back. Answer (HTTP 400): RACE-A-ANSWER {"step", "t", "someone_waited"}.'], '12s') + "DO $race$\n" + DECL + A_DECL + "BEGIN\n" + body + f"  RAISE EXCEPTION 'RACE-A-ANSWER %', {ROW(k)};\nEND\n$race$;\n"


SECRET_ON = R5.SECRET_ON
REAL = {**{k: UP(R5.REAL[k]) for k in ('f-approve', 'f-exchange', 'f-refresh', 'f-tool', 'f-personal')}, 'f-held': UP(R5.REAL['f-tool'])}


def full_a(k):
    pre, says = '', 'The real function'
    if k in REAL:
        pre = (SECRET_ON if k != 'f-personal' else '') + '  ' + _claims('v_z', 'authenticated')
        act = f"    v_row := to_jsonb({REAL[k]});\n    v_t := CASE WHEN v_row ->> 'ok' = 'true' THEN 'ok' ELSE left(v_row::text, 200) END;\n" + WAIT + (HOLD if k == 'f-held' else '')
    elif k == 'f-brokerage':
        says = 'Deletes the brokerage'
        act = "    PERFORM 1 FROM public.organizations g WHERE g.id = v_o FOR UPDATE;\n" + WAIT + f"    DELETE FROM public.organizations g WHERE g.id = v_o AND g.slug = '{SLUG}';\n    v_t := 'ok';\n"
    else:
        act = {'f-due': TAKE, 'f-press': PRESS, 'f-remove': REMOVE('v_m', 'v_z'), 'f-work': WORK}[k] + "    v_t := CASE WHEN v_row ->> 'ok' = 'true' OR v_row IN ('1'::jsonb, '\"ended\"'::jsonb) THEN 'ok' ELSE left(v_row::text, 200) END;\n" + WAIT
    body = LEDGER_IS(k, True) + CHECK_FIX(k) + pre + "  BEGIN\n" + act + "  EXCEPTION WHEN OTHERS THEN v_t := SQLSTATE || ' ' || left(SQLERRM, 80);\n  END;\n"
    return (head(k, [f'Session A; its session B file 2 s later. {says}.', 'Rolled back. Answer (HTTP 400): RACE-A-ANSWER {"step", "t": "ok", "someone_waited": true}.'], '12s')
            + "DO $race$\n" + DECL + A_DECL + "BEGIN\n" + body + f"  RAISE EXCEPTION 'RACE-A-ANSWER %', {ROW(k)};\nEND\n$race$;\n")


B_END = lambda k: ("  v_t0 := clock_timestamp();\n  BEGIN\n" + DO[k] + "    v_t := 'ok';\n  EXCEPTION WHEN OTHERS THEN v_t := SQLSTATE || CASE WHEN SQLERRM = 'ai_apps_busy' THEN ' ai_apps_busy' ELSE '' END;\n  END;\n"
         "  RAISE EXCEPTION 'RACE-B-ANSWER %', jsonb_build_object('build', v_build, 't', v_t, 'answer', v_row, 'row_held', v_held, 'took_s', round(extract(epoch FROM clock_timestamp() - v_t0)::numeric, 2),\n"
         f"    'left', (SELECT count(*) FROM {CONN} c WHERE c.user_id = v_z), 'left_2', (SELECT count(*) FROM {CONN} c WHERE c.user_id = v_z2), 'status', coalesce((SELECT m.license_status::text FROM {MEM} m WHERE m.id = v_m), 'gone'),\n"
         f"    'due', (SELECT coalesce(jsonb_agg(jsonb_build_array(d.attempts, d.last_error) ORDER BY d.attempts), '[]') FROM {DUE} d WHERE d.user_id = v_z), 'outside', {OUTSIDE},\n"
         f"    'bodies', (SELECT jsonb_object_agg(p.proname, md5(p.prosrc) ORDER BY p.proname) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ({', '.join(lit(f) for f in (M.H, M.TR, M.TD, M.W))})));\n")
SAID = {'b-remove': 'An admin removes the person, who is an active admin; one try', 'b-remove-agent': 'An admin removes the person, who is an agent; one try',
        'b-remove-real': 'An admin removes the person, the trigger as in the migration', 'b-deact': 'A directory deactivates the person; one try', 'b-deact-real': 'A directory deactivates the person, the trigger as in the migration',
        'b-work': "The job's worker with a row that is due for the person", **{k: 'A build that is wrong on purpose' for k in ('b-wrong-tokens', 'b-wrong-requests', 'b-wrong-deact', 'g-wrong-taken')},
        'g-remove': 'An admin removes the person', 'g-remove-agent': 'An admin removes the person, who is an agent', 'g-remove-2': 'An admin removes the second admin', 'g-press': "An admin disconnects everyone's AI apps", 'g-deact': 'A directory deactivates the person',
        'g-work': "The job's worker with a row that is due for the person", 'g-taken': 'The worker with the committed due row'}


def side_b(k):
    full = k[0] == 'g'
    body = LEDGER_IS('B', full) + CHECK_FIX('B') + f"  v_build := '{k}';\n"
    if not full:
        body += f"  FOREACH v_s IN ARRAY {H.H1.arr(H.H1.statements(M.MIGRATION), '$m$')} LOOP EXECUTE v_s; END LOOP;\n"
        body += "  PERFORM set_config('lock_timeout', '12s', true);\n"
    body += ''.join(f"  EXECUTE $f${t[:t.index(chr(10) + 'REVOKE ')]}$f$;\n" for t in BUILD.get(k, []))
    body += AGENT if k.endswith('-agent') else ''
    return (head(k, [f'Session B, 2 s after its session A file. {SAID[k]}.', 'Rolled back. Answer (HTTP 400): RACE-B-ANSWER {"build", "t", "answer", "took_s", "left", "left_2", "status", "due", "outside", "bodies"}.']
                 + ([] if full else ['The migration runs inside this call.']), '12s')
            + "DO $race$\n" + DECL + "  v_build text; v_s text; v_held boolean;\nBEGIN\n" + body + B_END(k) + "END\n$race$;\n")


def due_row():
    body = LEDGER_IS('c-due', True) + CHECK_FIX('c-due') + DUE_0
    return (head('c-due', ['COMMITS one row that is due for the person, with a cut-off before everything. The teardown removes it.',
                           'Answer (HTTP 200): one row {"race": "due row done"}. Lost answer: the teardown, never this file again.'])
            + "DO $race$\n" + DECL + "BEGIN\n" + body + "END\n$race$;\nSELECT jsonb_build_object('race', 'due row done') AS answer;\n")


def files():
    out = {path('c-due'): due_row(), path('state'): state(), path('setup'): setup(), path('down'): down()}
    for k in NAMES:
        if k[1] == '-' and k[0] != 'c':
            out[path(k)] = side_a(k) if k[0] == 'a' else full_a(k) if k[0] == 'f' else side_b(k)
    return out


WHEN_SENT = {'limited-1': 'before the apply', 'limited-2': 'before the apply, another hour than the first', 'full-1': 'after the apply', 'full-2': 'after the apply, another hour than full-1'}


def problems(files):
    bad = []
    writes = [l for st in STEPS.values() for part in st for l in part.split('\n') if l.strip()] + [f'  DELETE FROM {tab} x WHERE {c};' for tab, c, _ in DELETES] + [SECRET_ON.rstrip('\n')]
    writes += [x.rstrip('\n') for x in (DELETE_1('v_m', 'v_z'), DELETE_1('v_m2', 'v_z2'), UPDATE_1, DUE_1, DUE_0, DUE_GONE,  AGENT, f"    DELETE FROM public.organizations g WHERE g.id = v_o AND g.slug = '{SLUG}';")]
    for k in NAMES:
        t = files[path(k)]
        if k == 'state':
            continue
        if GUARD not in t:
            bad.append(f'{path(k)}: may run on another database')
        own = re.sub(r'(?m)--.*$|/\*(?!RACE).*?\*/', '', re.sub(r'(?s)\$(m|f)\$.*?\$\1\$', "''", t))
        if set(re.findall(r'(?i)[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', own)) - set(ID.values()) - {'00000000-0000-0000-0000-000000000000'} or re.search(r'\bv_(?:o|z[23]?|m[23]?|d)\s*:=|INTO\s+v_(?:o|z[23]?|m[23]?|d)\b', own):
            bad.append(f'{path(k)}: names a person or a brokerage that is not of the fixture')
        if k not in ('setup', 'down') and '/*RACE:fixture*/' not in own:
            bad.append(f'{path(k)}: does not check the fixture')
        left = own
        for known in writes:
            left = left.replace(known, '')
        m = re.search(r'(?i)\b(' + ('' if k == 'setup' else 'INSERT\\s+INTO|') + r'UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE|COPY)\s+(TABLE\s+)?(ONLY\s+)?("?(public|auth)"?\s*\.\s*)?"?(mcp_|organization|users|ai_member|org_ai)\w*', left)
        if m:
            bad.append(f'{path(k)}: writes with another statement: {m.group(0)}')
        if re.search(rf'(?i){M.R}|{M.S}', own):
            bad.append(f'{path(k)}: runs the whole job, which takes real people too')
        commits = k in ('setup', 'down', 'a-approve', 'c-due')
        if commits != ('COMMITS' in NAMES[k]) or commits == bool(re.search(r"RAISE EXCEPTION 'RACE-[AB]-ANSWER ", t)) or re.search(r'\bCOMMIT\b', t):
            bad.append(f'{path(k)}: the name does not say whether it commits')
        if k[1] == '-' and '/*RACE:late*/' not in t:
            bad.append(f'{path(k)}: has no time check')
    if any(f'/*RACE:{m}*/' not in files[path('setup')] for m in ('minute', 'hour', 'other', 'exists', 'made')):
        bad.append(f"{path('setup')}: a check is missing")
    return bad + [f'{f}: more than 20 sends' for f, x in SEND.items() if len(x) > 20]


def plants(f):
    sub = lambda k, a, b: {**f, path(k): edit(f[path(k)], a, b, 'plant')}
    late = '  v_t0 := clock_timestamp();\n  BEGIN\n'
    return [('a two-session file with another id', sub('g-remove', late, "  PERFORM '12345678-1234-1234-1234-123456789012'::uuid;\n" + late), 'not of the fixture'),   # pii-allow-uuid: a made-up id in a planted fault
            ('a brokerage read from the table', sub('g-press', late, '  SELECT o.id INTO v_o FROM public.organizations o LIMIT 1;\n' + late), 'not of the fixture'),
            ('a removal of everybody', sub('g-remove', DELETE_1('v_m', 'v_z'), f'    DELETE FROM {MEM};\n'), 'writes with another statement'),
            ('the whole job', sub('g-work', late, f'  PERFORM public.{M.R}();\n' + late), 'runs the whole job'), ('no guard', sub('b-remove', GUARD, ''), 'may run on another database'),
            ('no check of the fixture', sub('f-press', '/*RACE:fixture*/', ''), 'does not check the fixture'), ('a file that does not roll back', sub('a-refresh', "RAISE EXCEPTION 'RACE-A-ANSWER %'", "RAISE WARNING 'x %'"), 'whether it commits'),
            ('no time check', sub('f-tool', '/*RACE:late*/', ''), 'has no time check'), ('a setup in any hour', sub('setup', '/*RACE:hour*/', ''), 'a check is missing')]


# ------------------------------------------------------------------------------------------------ judge
def expect(ka, kb, x, y):
    """what a pair must answer; [] when it does"""
    bad, t, b = [], str(x.get('t')), str(y.get('t'))
    need = lambda ok, what: None if ok else bad.append(what)
    due, left, st = y.get('due'), y.get('left'), y.get('status')
    a_ok = t == 'ok' or (ka == 'a-personal' and t.startswith('40P01'))
    if kb == 'b-wrong-tokens':
        need([t[:5], b].count('40P01') == 1, 'the wrong build: not exactly one 40P01')
    elif kb == 'b-wrong-requests':
        need(t == 'ok' and b == 'ok' and left == 1, 'the wrong build: the approved connection is gone')
    elif kb == 'b-wrong-deact':
        need(t == 'ok' and b == '55P03' and st == 'active', 'the wrong build: the deactivation did not fail')
    elif ka == 'f-brokerage':
        need((t == 'ok' and b == 'P0001 ai_apps_busy') or (t.startswith('40P01') and b == 'ok' and st == 'gone' and left == 0), 'neither of the two expected answers')
    elif kb in ('b-remove', 'b-remove-agent', 'b-remove-real', 'g-remove'):
        need(a_ok and b == 'ok' and st == 'gone' and left == 0 and y.get('left_2') == 1, 'not removed, or not without connections, or somebody else lost one')
    elif ka == 'f-due':
        need(t == 'ok', 'session A did not have the due row')
        if kb == 'g-taken':
            need(b == 'ok' and y.get('answer') == 'taken' and y.get('row_held') is True and x.get('someone_waited') is False and y.get('took_s', 99) < 1, 'the worker did not answer taken')
        else:
            need(b == 'ok' and y.get('answer') == 'ended' and x.get('someone_waited') is True, 'the wrong build: the worker did not answer ended')
    elif kb == 'g-remove-2':
        need(a_ok and b == 'ok' and y.get('left_2') == 0, 'the second admin was not removed without connections')
    elif kb == 'g-press':
        need(a_ok and b == 'ok' and y.get('answer') == {'ok': True, 'disconnected': 3, 'people': 2} and left == y.get('left_2') == 0, 'the press did not end everybody')
    elif kb in ('b-deact', 'b-deact-real', 'g-deact'):
        held = ka in ('a-held', 'f-held')
        need(a_ok and b == 'ok' and st == 'suspended', 'the deactivation did not stand')
        need((due == [[0, None]] and left > 0) if held else (due == [] and left == 0) or (ka == 'a-personal' and kb == 'b-deact-real' and due == [[0, None]]), 'neither ended nor due, as it must be here')
        need(ka == 'a-press-held' or y.get('took_s', 99) < 3, 'the deactivation took 3 s or longer')
    elif kb in ('b-work', 'g-work'):
        held = ka in ('a-held', 'f-held', 'f-remove')
        need(a_ok and b == 'ok', 'the worker raised')
        need((y.get('answer') == 'failed' and due == [[1, '55P03']] and left > 0) if ka != 'f-remove' else (y.get('answer') in ('failed', 'ended') and (due == [[1, '55P03']] or (due == [] and left == 0))), 'the row was neither kept nor worked off')
    else:
        bad.append('no expectation')
    return bad


def judge(text, form):
    if form not in SEND:
        return [f'no such form: {form}'], []
    try:
        got, bad, lines = R5.answers(text), [], []
    except ValueError as x:
        return [f'unreadable answer: {x}'], []
    pairs = SITTINGS[form]
    want = ['state', 'setup done'] + [w for p in pairs for w in (*(['due row done'] if p in BEFORE else []), 'A', 'B')] + ['teardown done', 'state']
    if [n for n, _ in got] != want:
        return [f'answers {[n for n, _ in got]}, expected {want} (send order)'], []
    a = [x for n, x in got if n != 'due row done']
    need = lambda ok, what: None if ok else bad.append(what)
    first, made, gone, last = a[0], a[1], a[-2], a[-1]
    for k, s in (('first', first), ('last', last)):
        need(s.get('clean') is True and s.get('race_accounts') == [], f'{k} state read: not clean')
        need(s.get('triggers_there') is is_full(form), f'{k} state read: the triggers are {"not " if is_full(form) else ""}there')
    need(bool(first.get('counts')) and first.get('counts') == last.get('counts') == gone.get('counts'), 'the counts after the teardown are not those before the setup')
    need({t: n + ADDS.get(t, 0) for t, n in (first.get('counts') or {}).items()} == made.get('counts'), 'the setup did not add exactly its rows')
    outside = {json.dumps(x.get('outside_connections', x.get('outside'))) for x in [first, made, gone, last] + a[3:-2:2]}
    need(len(outside) == 1 and 'null' not in outside, f'connections of other accounts changed: {sorted(outside)}')
    for (ka, kb), x, y in zip(pairs, a[2:-2:2], a[3:-2:2]):
        say = f'{ka} / {kb}'
        lines.append(f"{say}: A {x.get('t')}, waited for {x.get('someone_waited')}; B {y.get('t')} {json.dumps(y.get('answer'))} in {y.get('took_s')} s, left {y.get('left')}/{y.get('left_2')}, {y.get('status')}, due {json.dumps(y.get('due'))}")
        need(x.get('step') == ka and y.get('build') == kb, f'{say}: answers of other files')
        need(y.get('bodies') == BODIES(kb), f'{say}: the build under test was not in place')
        need(x.get('someone_waited') is True or (ka, kb) == ('f-due', 'g-taken'), f'{say}: B did not wait for A: send both again')
        bad += [f'{say}: {w}' for w in expect(ka, kb, x, y)]
    return bad, lines


def selftest():
    """the judge on planted answers"""
    def pair(ka, kb):
        x, y = {'step': ka, 't': 'ok', 'someone_waited': True}, {'build': kb, 't': 'ok', 'answer': 1, 'took_s': 0.4, 'left': 0, 'left_2': 1, 'status': 'gone', 'due': [], 'outside': 5, 'bodies': BODIES(kb)}
        held = ka in ('a-held', 'f-held')
        if 'deact' in kb:
            y.update(status='suspended', **({'due': [[0, None]], 'left': 3} if held else {}))
        if 'work' in kb:
            y.update(status='active', answer='failed', due=[[1, '55P03']], left=3)
        y.update({'b-wrong-tokens': {'t': '40P01', 'left': 3, 'status': 'active'}, 'b-wrong-requests': {'left': 1}, 'b-wrong-deact': {'t': '55P03', 'status': 'active', 'due': []}, 'g-remove-2': {'left_2': 0, 'left': 3, 'status': 'active'},
                  'g-press': {'answer': {'ok': True, 'disconnected': 3, 'people': 2}, 'left_2': 0, 'status': 'active'}}.get(kb, {}))
        if ka == 'f-due':
            y.update(answer='ended' if 'wrong' in kb else 'taken', row_held='wrong' not in kb, left=3, status='active')
            x['someone_waited'] = 'wrong' in kb
        if ka == 'f-brokerage':
            y.update(t='P0001 ai_apps_busy', left=3, status='active')
        return x, y

    def sitting(form):
        c0 = {t: 7 for t in TOUCHED}
        st = {'race': 'state', 'clean': True, 'race_accounts': [], 'outside_connections': 5, 'triggers_there': is_full(form), 'counts': c0}
        out = [('', st), ('', {'race': 'setup done', 'counts': {t: 7 + ADDS.get(t, 0) for t in TOUCHED}, 'outside_connections': 5})]
        for ka, kb in SITTINGS[form]:
            x, y = pair(ka, kb)
            out += [('', {'race': 'due row done'})] if (ka, kb) in BEFORE else []
            out += [('', {'race': 'A', **x}) if ka == 'a-approve' else ('A', x), ('B', y)]
        return out + [('', {'race': 'teardown done', 'counts': c0, 'outside_connections': 5}), ('', st)]
    text = lambda s: ''.join(json.dumps({'message': f'ERROR: P0001: RACE-{n}-ANSWER {json.dumps(a)}\nCONTEXT: x'}) + '\n' if n else json.dumps([{'answer': a}]) + '\n' for n, a in s)
    for form in SEND:
        s = sitting(form)
        yield not judge(text(s), form)[0], f'race judge, {form}: a good sitting {judge(text(s), form)[0][:3]}'
        alter = lambda i, **k: text(s[:i] + [(s[i][0], {**s[i][1], **k})] + s[i + 1:])
        for what, t in (('B did not wait', alter(4, someone_waited=False)), ('another build in place', alter(5, bodies={})), ('connections of others changed', alter(5, outside=4)), ('a row left behind', alter(len(s) - 1, counts={**s[0][1]['counts'], CONN: 8})),
                        ('an answer missing', text(s[:-1])), ('the other form', alter(0, triggers_there=not is_full(form)))):
            yield bool(judge(t, form)[0]), f'race judge, {form}: refuses: {what}'
        for n, (ka, kb) in enumerate(SITTINGS[form]):
            i = 3 + 2 * n + sum(p in BEFORE for p in SITTINGS[form][:n + 1])
            wrong = {'b-wrong-tokens': {'t': 'ok'}, 'b-wrong-requests': {'left': 0}, 'b-wrong-deact': {'t': 'ok', 'status': 'suspended'}, 'g-press': {'left_2': 1}, 'g-remove-2': {'left_2': 1}, 'g-taken': {'answer': 'ended'}, 'g-wrong-taken': {'answer': 'taken'}}.get(
                kb, {'t': '40P01'} if 'work' in kb or ka == 'f-brokerage' else {'status': 'active'})
            yield bool(judge(alter(i, **wrong), form)[0]), f'race judge, {form}: refuses in {ka} / {kb}: {wrong}'
