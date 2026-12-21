"""BACKLOG-4276 PR-3 (T3): the rolled-back hosted-test call for migration 20261220170000 (approval page version 4, the
team wording; the connect notice's team flag). Imported by gen_t3.py, which writes and checks it. WRITTEN, NOT SENT: the
send list is on the tracker. Pattern: BACKLOG-4284 PR-5 control C9b (build_pr5.py).

The call is ONE transaction that ends in RAISE EXCEPTION, so nothing it does persists. It reuses T1's helpers and
fixtures (harness_t1.py: invented '@example.test' users and brokerages, plan overrides, one registered fixture app, Keepr
Cloud for AG and BC through the product functions), turns the OT brokerage switch on, and then, per unit, in a
subtransaction that undoes itself:
  before the bump  BK connects with team tools through the real approval chain (begin -> view -> approve -> exchange):
                   stamped 3; IT begins a team request and views it (page 3)
  the bump         migration 20261220170000 as committed (its top-level statements, in order, through EXECUTE), or the
                   unit's variant
  after the bump   the setting is 4; IT's request viewed on page 3 can no longer be approved; BK's version-3 team
                   connection is refused reconnect_needed on a team tool; AD connects with team tools (stamped 4,
                   team tools answer, mcp_team_access team true); BC connects personally (mcp:read, stamped 4, list_deals
                   answers); the notices: AD's team true, BC's and BK's false; the claim answer carries team for each;
                   a second run refuses; the rollback refuses while a version-4 connection exists, then (connections
                   gone) while a due team notice exists, then (notices gone) runs: version 3, the column gone, both
                   bodies back
Units: clean; M_no_bump (the bump's UPDATE removed, with the two post-check rows that read it); M_exchange_no_team (the
exchange writes team false); M_claim_no_team (the claim answers team false); M_rb_no_refuse_v4; M_rb_no_refuse_notice.
Each mutation is an exact-text edit that stops the generator unless it matches exactly once.

The call is valid only on a database with 20261220160000 applied and committed, 20261220170000 absent and
mcp_settings.notice_version = 3: the fixture stops the call otherwise (fail closed). T2's own harness needs the version
below 4, so its sitting comes before this migration is committed.
"""
import json
import re

import harness_t1 as H1

HEAD = H1.HEAD.replace('gen_t1.py', 'gen_t3.py')
HELPERS = H1.HELPERS.replace('p4276t1', 'p4276t3')

_FX_OLD = ("  PERFORM pg_temp.fx_check('20261220150000 not in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m"
           " WHERE m.version = '20261220150000'), NULL);\n")
_FX_NEW = ("  PERFORM pg_temp.fx_check('20261220160000 in the ledger', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220160000'), NULL);\n"
           "  PERFORM pg_temp.fx_check('20261220170000 not in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220170000'), NULL);\n"
           "  PERFORM pg_temp.fx_check('approval page is 3', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 3,\n"
           "                           (SELECT s.notice_version::text FROM public.mcp_settings s WHERE s.id));\n"
           "  -- DIRECT: the OT brokerage switch on (the setter is T1's control)\n"
           "  INSERT INTO public.org_ai_settings (organization_id, team_tools_enabled) VALUES (pg_temp.f('OT'), true);\n")
assert H1.FIXTURES.count(_FX_OLD) == 1, 'T1 fixture anchor'
FIXTURES = H1.FIXTURES.replace(_FX_OLD, _FX_NEW).replace('fx4276t1', 'fx4276t3')
assert 'fx4276t1' not in FIXTURES and 'p4276t1' not in HELPERS


def P(name, cond, detail):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"


def nv(k):
    return f"(SELECT c.notice_version FROM public.mcp_connections c WHERE c.id = pg_temp.f('{k}'))"


def notice(u, col):
    return f"(SELECT jsonb_agg(x.{col}) FROM public.ai_app_connect_notices x WHERE x.user_id = pg_temp.f('{u}'))"


CLAIM_LOOP = (
    "  -- the claim answer (as the notice job calls it: service role), up to 20 rounds of 50 so earlier due notices of\n"
    "  -- other accounts cannot crowd the fixture's out; each round leases what it returns (rolled back with the unit)\n"
    "  c := '[]'::jsonb;\n"
    "  FOR i IN 1..20 LOOP\n"
    "    b := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.ai_app_notice_claim(50)', 'service_role'));\n"
    "    EXIT WHEN jsonb_typeof(b) IS DISTINCT FROM 'array' OR jsonb_array_length(b) = 0;\n"
    "    c := c || (SELECT coalesce(jsonb_agg(e), '[]'::jsonb) FROM jsonb_array_elements(b) e\n"
    "                WHERE (e ->> 'user_id')::uuid IN (SELECT v FROM pg_temp.t_fx));\n"
    "    EXIT WHEN jsonb_array_length(c) >= 3;\n"
    "  END LOOP;\n")

CHECK_BODY = (
    "  -- before the bump: a team connection approved on page 3; a team request viewed on page 3\n"
    "  ch := pg_temp.chain('K_BK3', 'BK', 'mcp:team');\n"
    + P('T_before_team_v3', f"ch ->> 'exchange_ok' = 'true' AND {nv('K_BK3')} = 3", "ch")
    + "  a := pg_temp.c_begin('KQ', 'mcp:team');\n"
    + "  b := pg_temp.c_view('KQ', 'IT');\n"
    + P('T_before_request_viewed', "a ->> 'ok' = 'true' AND b ->> 'nonce' IS NOT NULL AND b ->> 'notice_version' = '3'", "jsonb_build_object('begin', a, 'view', b)")
    + "  -- the migration (as committed, or this unit's variant), then the unit's extra statements\n"
    + "  applied := pg_temp.run(%(MIG)s);\n"
    + P('T_applied', "applied = 'ok'", "applied")
    + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
    + P('C_version_4', "(SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 4", "(SELECT s.notice_version FROM public.mcp_settings s WHERE s.id)")
    + "  a := pg_temp.c_approve('KQ', 'IT');\n"
    + P('C_old_request_refused', "a ->> 'error' = 'request_invalid' AND pg_temp.conns('IT') = '[]'::jsonb", "jsonb_build_object('approve', a, 'conns', pg_temp.conns('IT'))")
    + "  a := pg_temp.tool('mcp_team_list_brokerages', 'K_BK3', '');\n"
    + P('C_v3_team_reconnect', "a ->> 'error' = 'reconnect_needed'", "a")
    + "  ch := pg_temp.chain('K_AD4', 'AD', 'mcp:team');\n"
    + P('C_v4_team_connects', f"ch ->> 'exchange_ok' = 'true' AND ch ->> 'exchange_scope' = 'mcp:team' AND {nv('K_AD4')} = 4", f"jsonb_build_object('chain', ch, 'nv', {nv('K_AD4')})")
    + "  a := pg_temp.tool('mcp_team_list_brokerages', 'K_AD4', '');\n"
    + P('C_v4_team_tools', "a ->> 'ok' = 'true' AND a #>> '{result,kind}' = 'keepr.team_brokerages'", "a")
    + "  a := pg_temp.tool('mcp_team_access', 'K_AD4', '');\n"
    + P('C_v4_team_access', "a = '{\"ok\": true, \"team\": true}'::jsonb", "a")
    + "  ch := pg_temp.chain('K_BC4', 'BC', 'mcp:read');\n"
    + P('C_v4_personal_connects', f"ch ->> 'exchange_ok' = 'true' AND ch ->> 'exchange_scope' = 'mcp:read' AND {nv('K_BC4')} = 4", f"jsonb_build_object('chain', ch, 'nv', {nv('K_BC4')})")
    + "  a := pg_temp.tool('mcp_list_deals', 'K_BC4', 'NULL, NULL, 10, NULL');\n"
    + P('C_v4_personal_tools', "a ->> 'ok' = 'true'", "a")
    + "  -- the connect notices: team for the team connection only\n"
    + P('C_notice_team', f"{notice('AD', 'team')} = '[true]'::jsonb AND {notice('BC', 'team')} = '[false]'::jsonb AND {notice('BK', 'team')} = '[false]'::jsonb",
        f"jsonb_build_object('AD', {notice('AD', 'team')}, 'BC', {notice('BC', 'team')}, 'BK', {notice('BK', 'team')})")
    + CLAIM_LOOP
    + P('C_claim_team',
        "jsonb_array_length(c) = 3 AND (SELECT bool_and(e ? 'team') FROM jsonb_array_elements(c) e)"
        " AND (SELECT jsonb_agg(e -> 'team' ORDER BY e ->> 'user_id') FROM jsonb_array_elements(c) e WHERE (e ->> 'user_id')::uuid = pg_temp.f('AD')) = '[true]'::jsonb"
        " AND (SELECT bool_and(NOT (e ->> 'team')::boolean) FROM jsonb_array_elements(c) e WHERE (e ->> 'user_id')::uuid <> pg_temp.f('AD'))",
        "c")
    + "  -- a second run refuses\n"
    + "  t := pg_temp.run(%(COMMITTED)s);\n"
    + P('C_rerun_refused', "t LIKE 'ERR P0001 MIGRATION 20261220170000 REFUSED%%'", "t")
    + "  -- the rollback: refused while a version-4 connection exists, then while a due team notice exists, then runs\n"
    + "  t := pg_temp.run(%(RB)s);\n"
    + P('C_rb_refuses_v4', "t LIKE 'ERR P0001 ROLLBACK 20261220170000 REFUSED%%version 4 or later%%'", "t")
    + "  DELETE FROM public.mcp_connections WHERE user_id IN (SELECT v FROM pg_temp.t_fx);\n"
    + "  t := pg_temp.run(%(RB)s);\n"
    + P('C_rb_refuses_due_team_notice', "t LIKE 'ERR P0001 ROLLBACK 20261220170000 REFUSED%%due connect notice%%' AND t NOT LIKE '%%version 4 or later%%'", "t")
    + "  DELETE FROM public.ai_app_connect_notices WHERE user_id IN (SELECT v FROM pg_temp.t_fx);\n"
    + "  t := pg_temp.run(%(RB)s);\n"
    + P('C_rb_runs',
        "t = 'ok' AND (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 3"
        " AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute x WHERE x.attrelid = 'public.ai_app_connect_notices'::regclass AND x.attname = 'team' AND NOT x.attisdropped)"
        " AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = 'public.mcp_exchange_code(text,bytea,text,text,text,text,bytea,bytea)'::regprocedure) = '%(EX_PRE)s'"
        " AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = 'public.ai_app_notice_claim(integer)'::regprocedure) = '%(CL_PRE)s'",
        "t")
)


def check_names():
    return re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", CHECK_BODY)


def mutations(g):
    """name -> (migration text, extra statements after it, rollback text, checks that must go red)"""
    E = g.edit
    no_bump = E(E(E(g.MIGRATION, g.BUMP_UPDATE, '', 'M_no_bump update'),
                  "    ('version is 4', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 4),\n", '', 'M_no_bump post version'),
                "    ('no live pending request', NOT EXISTS (SELECT 1 FROM public.mcp_authorization_requests q WHERE q.status = 'pending' AND q.expires_at > '-infinity')),\n",
                '', 'M_no_bump post pending')
    ex = E(g.NEW['mcp_exchange_code'], "         c.scope = 'mcp:team'                                                                     /*NOTICE:team*/\n",
           "         false                                                                     /*NOTICE:team*/\n", 'M_exchange_no_team')
    cl = E(g.NEW['ai_app_notice_claim'], "                                               'team', u.team) ORDER BY",
           "                                               'team', false) ORDER BY", 'M_claim_no_team')
    rb_v4 = E(g.ROLLBACK, g.RB_REFUSE_V4, "    NULL;   /*RB:refuse_v4*/\n", 'M_rb_no_refuse_v4')
    rb_nt = E(g.ROLLBACK, g.RB_REFUSE_NOTICE, "    NULL;   /*RB:refuse_notice*/\n", 'M_rb_no_refuse_notice')
    return {
        'M_no_bump': (no_bump, '', g.ROLLBACK, ['C_version_4', 'C_old_request_refused', 'C_v4_team_connects', 'C_v4_team_tools']),
        'M_exchange_no_team': (g.MIGRATION, ex, g.ROLLBACK, ['C_notice_team', 'C_claim_team']),
        'M_claim_no_team': (g.MIGRATION, cl, g.ROLLBACK, ['C_claim_team']),
        'M_rb_no_refuse_v4': (g.MIGRATION, '', rb_v4, ['C_rb_refuses_v4']),
        'M_rb_no_refuse_notice': (g.MIGRATION, '', rb_nt, ['C_rb_refuses_due_team_notice']),
    }


def _key(prefix, text, base, name):
    return prefix if text == base else f'{prefix}:{name}'


def unit_fn(g, fname, mig_key, extra, rb_key):
    m = f"(SELECT v FROM pg_temp.t_sql WHERE k = '{mig_key}')" + (' || ' + H1.arr(H1.statements(extra), '$m$') if extra else '')
    sub = {'MIG': m, 'COMMITTED': "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')", 'RB': f"(SELECT v FROM pg_temp.t_sql WHERE k = '{rb_key}')",
           'EX_PRE': g.PRE_PINS['mcp_exchange_code'], 'CL_PRE': g.PRE_PINS['ai_app_notice_claim']}
    return (f"CREATE FUNCTION pg_temp.{fname}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; a jsonb; b jsonb; c jsonb; ch jsonb; applied text; t text; i integer;\n"
            "BEGIN\n" + CHECK_BODY % sub + "  RETURN res;\nEND $h$;\n")


def calls(g):
    muts = mutations(g)
    store = {'mig': g.MIGRATION, 'rb': g.ROLLBACK}
    fns = unit_fn(g, 'u_clean', 'mig', '', 'rb')
    for u, (mig, extra, rb, _) in muts.items():
        mk, rk = _key('mig', mig, g.MIGRATION, u), _key('rb', rb, g.ROLLBACK, u)
        store[mk], store[rk] = mig, rb
        fns += unit_fn(g, 'u_' + u.lower(), mk, extra, rk)
    rows = [f"('{k}', {H1.arr(H1.statements(v), '$m$' if k.startswith('mig') else '$r$')})" for k, v in store.items()]
    sql = ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
           "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n")
    units = ['clean'] + list(muts)
    return {f'{g.REL}/harness-4276t3-controls-1.sql': (
        HEAD + f"-- T3 controls (one call): fixtures, then per unit migration {g.V} (md5 {g.MIG_MD5}) as committed or with one\n"
        f"-- named mutation, and its rollback. Units: {', '.join(units)}.\n"
        + HELPERS + sql + FIXTURES + fns + H1.units_block(g, units, '1'))}


def files(g):
    return calls(g)


def static_problems(files_, g):
    bad = []
    hs = {p: t for p, t in files_.items() if '/harness-4276t3-' in p}
    if len(hs) != 1:
        bad.append(f'harness: {len(hs)} files, expected 1')
    for p, t in hs.items():
        own = H1.harness_own(t)
        for m in re.finditer(r'\b(UPDATE|DELETE FROM)\s+' + H1.TABLE + r'([^;]*);', own):
            w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
            cond = w.group(1) if w else ''
            if not (re.fullmatch(r'\s*id\s*', cond) or 'pg_temp.' in cond):
                bad.append(f'{p}: not keyed to the settings row or to rows of this call: {m.group(0)[:120]!r}')
        if 'COMMIT' in re.sub(r'ON COMMIT DROP|COMMITTED', '', own):
            bad.append(f'{p}: COMMIT in the harness')
        if not own.rstrip().endswith('$;') or "RAISE EXCEPTION 'CONTROLS-ANSWER" not in own:
            bad.append(f'{p}: does not end in the answer RAISE')
        if t.count(f"('mig', {H1.arr(H1.statements(g.MIGRATION), '$m$')})") != 1:
            bad.append(f'{p}: the stored migration is not the committed one')
        if 'notice_version = 4' in own or 'notice_version = 3' in own.replace("s.notice_version FROM", ''):
            bad.append(f'{p}: the harness sets the approval-page version itself')
    names = check_names()
    for u, (_, _, _, red) in mutations(g).items():
        for c in red:
            if c not in names:
                bad.append(f'{u}: names a check that does not exist: {c}')
    if len(set(names)) != len(names):
        bad.append('duplicate check names')
    return bad


def footprint(g):
    text = '\n'.join(files(g).values())
    own = H1.harness_own(text)
    ins = sorted({m.group(1) for m in re.finditer(r'\bINSERT\s+INTO\s+' + H1.TABLE, own)})
    upd = sorted({m.group(1) for m in re.finditer(r'(?<!DO )\bUPDATE\s+' + H1.TABLE, own)})
    dele = sorted({m.group(1) for m in re.finditer(r'\bDELETE\s+FROM\s+' + H1.TABLE, own)})
    fns = sorted(set(re.findall(r'public\.(mcp_[a-z_]+|ai_app_notice_claim|assign_member_addon|set_my_cloud_autosave)\(', own))
                 | set(re.findall(r"pg_temp\.tool\('(mcp_[a-z_]+)'", own)))
    return '\n'.join([
        f'calls: {len(files(g))} ({", ".join(sorted(p.rsplit("/", 1)[1] for p in files(g)))}); ends in RAISE (rolled back)',
        'harness writes directly (INSERT): ' + ', '.join(ins),
        'harness writes directly (UPDATE): ' + ', '.join(upd),
        'harness writes directly (DELETE): ' + ', '.join(dele),
        'product functions called (they write through themselves): ' + ', '.join(fns),
        'ai_app_notice_claim (service role) leases up to 20 x 50 due notices of ANY account, gives up / deletes by its own rules: all rolled back',
        f'the migration under test (per unit, rolled back): ADD COLUMN public.ai_app_connect_notices.team (ACCESS EXCLUSIVE until the unit ends), '
        'replaces public.mcp_exchange_code and public.ai_app_notice_claim, UPDATE public.mcp_settings (notice_version 3 -> 4), '
        'LOCK public.mcp_authorization_requests IN EXCLUSIVE MODE',
        'the rollback under test: puts both functions back, DROP COLUMN team, notice_version 4 -> 3, DELETE supabase_migrations.schema_migrations (0 rows)',
    ])


def judge(answer, g):
    bad = []
    names = check_names()
    muts = mutations(g)
    found = re.findall(r'CONTROLS-ANSWER (\{.*?\})\s*(?:$|\n)', answer, re.S) or re.findall(r'CONTROLS-ANSWER (\{.*\})', answer, re.S)
    if not found:
        return ['no CONTROLS-ANSWER in the answer']
    seen = {}
    for blob in found:
        try:
            a = json.loads(blob)
        except ValueError as e:
            bad.append(f'unreadable answer: {e}')
            continue
        if a.get('meta', {}).get('migration_md5') != g.MIG_MD5:
            bad.append(f"migration md5 {a.get('meta', {}).get('migration_md5')} is not {g.MIG_MD5}")
        seen.update(a.get('units', {}))
    for u in ['clean'] + list(muts):
        got = seen.get(u)
        if not isinstance(got, dict):
            bad.append(f'{u}: {str(got)[:200]}')
            continue
        if u == 'clean':
            bad += [f'clean: {c} missing' for c in names if c not in got]
            bad += [f'clean: {c} {got[c][:200]}' for c in names if c in got and got[c] != 'PASS']
        else:
            if got.get('T_applied') != 'PASS':
                bad.append(f'{u}: the variant did not apply ({str(got.get("T_applied"))[:120]})')
            for c in muts[u][3]:
                if got.get(c) == 'PASS':
                    bad.append(f'{u}: {c} stayed green (not a control)')
                elif c not in got:
                    bad.append(f'{u}: {c} missing')
    return bad


def selftest(g):
    names = check_names()
    muts = mutations(g)
    good = {'clean': {c: 'PASS' for c in names}}
    for u, (_, _, _, red) in muts.items():
        good[u] = {c: ('FAIL: x' if c in red else 'PASS') for c in names}
    wrap = lambda units, m=g.MIG_MD5: 'ERROR: P0001: CONTROLS-ANSWER ' + json.dumps({'meta': {'migration_md5': m}, 'units': units})
    first = next(iter(muts))
    cases = [('a good answer', wrap(good), False),
             ('another migration md5', wrap(good, '0' * 32), True),
             ('a clean check red', wrap({**good, 'clean': {**good['clean'], 'C_claim_team': 'FAIL: ok'}}), True),
             ('a mutation that stays green', wrap({**good, first: {c: 'PASS' for c in names}}), True),
             ('a variant that did not apply', wrap({**good, first: {**good[first], 'T_applied': 'FAIL: ERR'}}), True),
             ('a unit errored', wrap({**good, first: 'ERROR 42601 x'}), True),
             ('a check missing', wrap({**good, 'clean': {k: v for k, v in good['clean'].items() if k != 'C_rb_runs'}}), True),
             ('no answer', 'kt-sql: HTTP 200', True)]
    wrong = 0
    for what, text, expect_bad in cases:
        got = bool(judge(text, g))
        ok = got == expect_bad
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (' (problems found)' if got else ' (clean)'))
    # every named check of every mutant, one at a time: the answer where ONLY that check stays green
    # must be called bad (SR 4276 PR 3788 S1: a judge that read only the first named check passed the selftest)
    one = [(u, c) for u, m in muts.items() for c in m[3]]
    missed = [f'{u}: only {c} stays green' for u, c in one
              if not judge(wrap({**good, u: {**good[u], c: 'PASS'}}), g)]
    wrong += len(missed)
    print(f'ok  each named check alone staying green is caught ({len(one)} plants)' if not missed else 'BAD ' + '; '.join(missed))
    for u, (mig, extra, rb, red) in muts.items():
        changed = (mig != g.MIGRATION) + (extra != '') + (rb != g.ROLLBACK)
        if changed != 1 or not red:
            wrong += 1
            print(f'BAD {u}: {changed} parts changed')
            continue
        text, base = (mig, g.MIGRATION) if mig != g.MIGRATION else (extra, g.MIGRATION) if extra else (rb, g.ROLLBACK)
        diff = [l for l in text.split('\n') if l.strip() and l not in base.split('\n')]
        gone = [l for l in base.split('\n') if l.strip() and l not in text.split('\n')] if text is not extra else []
        print(f'MUTATION APPLIED {u}: {(diff[0].strip() if diff else ("- " + gone[0].strip()) if gone else "?")[:110]}')
    # every static rule goes red on a plant
    for what, plant in static_plants(g):
        got = g.static_problems(plant)
        ok = bool(got)
        wrong += 0 if ok else 1
        print(('STATIC RED ' if ok else 'BAD static stayed green: ') + what + (f': {got[0][:100]}' if got else ''))
    print(f'checks per unit: {len(names)}; mutation units: {len(muts)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def static_plants(g):
    """(what, files) pairs: the generated files with one planted wrong edit each"""
    base = g.all_files()
    mk, rk = g.MIG, f'{g.REL}/rollback-{g.V}.sql'
    sub = lambda k, old, new: {**base, k: g.edit(base[k], old, new, 'plant')}
    return [
        ('bump to 5', sub(mk, g.BUMP_UPDATE, g.BUMP_UPDATE.replace('= 4,', '= 5,'))),
        ('bump guard removed', sub(mk, "  IF v IS DISTINCT FROM 3 THEN ", "  IF false THEN ")),
        ('exchange does not write team', sub(mk, g.NOTICE_NEW, g.NOTICE_NEW.replace("c.scope = 'mcp:team'", 'false'))),
        ('exchange q24 lines changed', sub(mk, g.Q24, g.Q24.replace("c.status = 'active';", "c.status = 'active' AND c.scope = 'mcp:read';"))),
        ('claim without team', sub(mk, g.CLAIM_KEYS_NEW, g.CLAIM_KEYS_OLD)),
        ('exchange grant dropped', sub(mk, 'GRANT EXECUTE ON FUNCTION public.mcp_exchange_code(text, bytea, text, text, text, text, bytea, bytea) TO anon;\n', '')),
        ('rollback v4 refusal removed', sub(rk, g.RB_REFUSE_V4, '    NULL;\n')),
        ('rollback notice refusal removed', sub(rk, g.RB_REFUSE_NOTICE, '    NULL;\n')),
        ('rollback version line removed', sub(rk, g.RB_VERSION, '')),
    ]
