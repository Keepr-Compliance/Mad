"""BACKLOG-4276 PR-4 (T4): the rolled-back hosted-test call for migration 20261220180000 (get_org_ai_team_tools, the
brokerage switch's read side). Imported by gen_t4.py, which writes and checks it. WRITTEN, NOT SENT: the send list is on
the tracker.

The call is ONE transaction that ends in RAISE EXCEPTION, so nothing it does persists. It reuses T1's helpers and the
first part of T1's fixtures (harness_t1.py: invented '@example.test' users and organizations, plan Team with ai_team_tools
allowed by override everywhere but OQ, members), WITHOUT T1's MCP settings, fixture app and Keepr Cloud steps (the getter
needs none of them). Then, per unit, in a subtransaction that undoes itself:
  the migration as committed (its top-level statements, in order, through EXECUTE), then for a mutation unit the
  unit's getter statement on top (as harness_t1 does)
  AD (active admin of OT) turns OT on through the setter; the getter answers AD exactly that (on, AD, the row's time,
  plan allowed, the five keys); X (admin of OX, no switch row) reads off, nobody, plan allowed; with OT's plan override
  off AD reads plan_allows false and the switch still on
  refused with ok/error only: BK (broker of OT), AG (agent), IT (IT admin; the setter refuses IT admins too), X reading
  OT (admin of another brokerage), SA (suspended admin), PA reading its personal organization OP, a signed-in role with
  no user id, SP (active admin of OT) during a support session; SP without the session reads OT; no organization
  answers invalid_input; anon and service_role cannot execute it
  a second run refuses; the rollback runs: the getter is gone and the setter unchanged
Units: clean; M_get_no_admin (the admin check reverted: 247 term 2); M_get_any_org; M_get_inactive_ok;
M_get_personal_ok; M_get_no_support; M_get_no_signed_in; M_get_grant_anon; M_get_plan_true; M_get_any_row.
Each mutation is an exact-text edit that stops the generator unless it matches exactly once.

The call is valid only on a database with 20261220170000 applied and committed and 20261220180000 absent: the fixture
stops the call otherwise (fail closed).
"""
import json
import re

import harness_t1 as H1

HEAD = H1.HEAD.replace('gen_t1.py', 'gen_t4.py')
HELPERS = H1.HELPERS.replace('p4276t1', 'p4276t4') + (
    "CREATE FUNCTION pg_temp.getsw(u text, o text) RETURNS jsonb LANGUAGE sql AS $h$\n"
    "  SELECT pg_temp.as_user(u, format('SELECT public.get_org_ai_team_tools(%L::uuid)', pg_temp.s(o)))\n"
    "$h$;\n"
    "CREATE FUNCTION pg_temp.keys(a jsonb) RETURNS text LANGUAGE sql IMMUTABLE AS $h$\n"
    "  SELECT string_agg(k, ',' ORDER BY k) FROM jsonb_object_keys(CASE WHEN jsonb_typeof(a) = 'object' THEN a ELSE '{}'::jsonb END) k\n"
    "$h$;\n")

_FX_CUT = "  -- MCP settings for this call only"
assert H1.FIXTURES.count(_FX_CUT) == 1, 'T1 fixture cut anchor'
FIXTURES = (H1.FIXTURES[:H1.FIXTURES.index(_FX_CUT)]
            + "  PERFORM pg_temp.fx_check('20261220170000 in the ledger', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220170000'), NULL);\n"
            + "  PERFORM pg_temp.fx_check('20261220180000 not in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220180000'), NULL);\n"
            + "  PERFORM pg_temp.fx_check('no switch row for the fixture organizations', NOT EXISTS (SELECT 1 FROM public.org_ai_settings s WHERE s.organization_id IN (SELECT v FROM pg_temp.t_fx)), NULL);\n"
            + "END\n$fx$;\n").replace('fx4276t1', 'fx4276t4')
assert 'fx4276t1' not in FIXTURES and 'p4276t1' not in HELPERS
assert 'mcp_settings' not in FIXTURES and 'assign_member_addon' not in FIXTURES


def P(name, cond, detail):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"


def refused(name, u, o, err):
    return (f"  a := pg_temp.getsw('{u}', '{o}');\n"
            + P(name, f"a = '{{\"ok\": false, \"error\": \"{err}\"}}'::jsonb", "a"))


ROW_AT = "(SELECT s.updated_at FROM public.org_ai_settings s WHERE s.organization_id = pg_temp.f('OT'))"

CHECK_BODY = (
    "  -- the migration (as committed, or with this unit's getter on top)\n"
    "  applied := pg_temp.run(%(MIG)s);\n"
    + P('T_applied', "applied = 'ok'", "applied")
    + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
    + "  -- AD turns OT on through the setter; the getter reads what the setter wrote\n"
    + "  a := pg_temp.setsw('AD', 'OT', true);\n"
    + P('T_setter_on', "a = '{\"ok\": true, \"team_tools_enabled\": true}'::jsonb", "a")
    + "  a := pg_temp.getsw('AD', 'OT');\n"
    + P('C_admin_reads',
        "pg_temp.keys(a) = 'ok,plan_allows,team_tools_enabled,updated_at,updated_by' AND a -> 'ok' = 'true'::jsonb"
        " AND a -> 'team_tools_enabled' = 'true'::jsonb AND a -> 'plan_allows' = 'true'::jsonb AND a ->> 'updated_by' = pg_temp.s('AD')"
        f" AND (a ->> 'updated_at')::timestamptz = {ROW_AT}", "a")
    + "  a := pg_temp.getsw('X', 'OX');\n"
    + P('C_admin_no_row',
        "pg_temp.keys(a) = 'ok,plan_allows,team_tools_enabled,updated_at,updated_by' AND a -> 'ok' = 'true'::jsonb"
        " AND a -> 'team_tools_enabled' = 'false'::jsonb AND a -> 'plan_allows' = 'true'::jsonb AND a -> 'updated_by' = 'null'::jsonb"
        " AND a -> 'updated_at' = 'null'::jsonb", "a")
    + "  UPDATE public.organization_plans SET feature_overrides = jsonb_set(feature_overrides, '{ai_team_tools,enabled}', 'false')\n"
      "   WHERE organization_id = pg_temp.f('OT');\n"
    + "  a := pg_temp.getsw('AD', 'OT');\n"
    + "  UPDATE public.organization_plans SET feature_overrides = jsonb_set(feature_overrides, '{ai_team_tools,enabled}', 'true')\n"
      "   WHERE organization_id = pg_temp.f('OT');\n"
    + P('C_plan_off_reported', "a -> 'ok' = 'true'::jsonb AND a -> 'plan_allows' = 'false'::jsonb AND a -> 'team_tools_enabled' = 'true'::jsonb", "a")
    + "  -- refused, ok and error only\n"
    + refused('C_broker_refused', 'BK', 'OT', 'not_allowed')
    + refused('C_agent_refused', 'AG', 'OT', 'not_allowed')
    + refused('C_it_admin_refused', 'IT', 'OT', 'not_allowed')
    + refused('C_other_org_admin_refused', 'X', 'OT', 'not_allowed')
    + refused('C_suspended_admin_refused', 'SA', 'OT', 'not_allowed')
    + refused('C_personal_org_refused', 'PA', 'OP', 'not_allowed')
    + "  a := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.get_org_ai_team_tools(%%L::uuid)', pg_temp.s('OT')), 'authenticated'));\n"
    + P('C_null_uid_refused', "a = '{\"ok\": false, \"error\": \"not_signed_in\"}'::jsonb", "a")
    + "  a := pg_temp.as_user('AD', 'SELECT public.get_org_ai_team_tools(NULL::uuid)');\n"
    + P('C_no_org_refused', "a = '{\"ok\": false, \"error\": \"invalid_input\"}'::jsonb", "a")
    + "  INSERT INTO public.impersonation_sessions (admin_user_id, target_user_id, status, expires_at, session_expires_at)\n"
      "  VALUES (pg_temp.f('SP'), pg_temp.f('AG'), 'active', now() + interval '1 hour', now() + interval '1 hour');\n"
    + refused('C_support_refused', 'SP', 'OT', 'impersonating')
    + "  DELETE FROM public.impersonation_sessions WHERE admin_user_id = pg_temp.f('SP');\n"
    + "  a := pg_temp.getsw('SP', 'OT');\n"
    + P('C_support_admin_ok_without_session', "a -> 'ok' = 'true'::jsonb AND a -> 'team_tools_enabled' = 'true'::jsonb", "a")
    + "  b := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.get_org_ai_team_tools(%%L::uuid)', pg_temp.s('OT')), 'anon'));\n"
    + P('C_anon_no_execute', "b #>> '{}' LIKE 'ERR 42501%%'", "b")
    + "  b := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.get_org_ai_team_tools(%%L::uuid)', pg_temp.s('OT')), 'service_role'));\n"
    + P('C_service_role_no_execute', "b #>> '{}' LIKE 'ERR 42501%%'", "b")
    + "  -- a second run refuses\n"
    + "  t := pg_temp.run(%(COMMITTED)s);\n"
    + P('C_rerun_refused', "t LIKE 'ERR P0001 MIGRATION 20261220180000 REFUSED%%'", "t")
    + "  -- the rollback (committed migration's getter in place: the mutation units put the committed statement back first)\n"
    + "  t := pg_temp.run(%(COMMITTED_GETTER)s || %(RB)s);\n"
    + P('C_rb_runs',
        "t = 'ok' AND pg_catalog.to_regprocedure('public.get_org_ai_team_tools(uuid)') IS NULL"
        " AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = 'public.set_org_ai_team_tools(uuid,boolean)'::regprocedure) = '%(SET_PIN)s'"
        " AND pg_temp.sw('OT') IS TRUE",
        "t")
)


def check_names():
    return re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", CHECK_BODY)


def mutations(g):
    """name -> (the getter statement put on top of the committed migration, checks that must go red)"""
    E = lambda name, old, new: g.edit(g.GETTER, old, new, name)
    return {
        # 247 term 2: the admin check reverted
        'M_get_no_admin': (E('M_get_no_admin', "AND m.role = 'admin'   ", "AND true   "),
                           ['C_broker_refused', 'C_agent_refused', 'C_it_admin_refused']),
        # the likely wrong build: any admin of any brokerage reads this one
        'M_get_any_org': (E('M_get_any_org', "WHERE m.organization_id = p_org ", "WHERE true "), ['C_other_org_admin_refused']),
        'M_get_inactive_ok': (E('M_get_inactive_ok', "AND m.license_status = 'active'   ", "AND true   "), ['C_suspended_admin_refused']),
        'M_get_personal_ok': (E('M_get_personal_ok', "AND o.personal_owner_user_id IS NULL) THEN", "AND true) THEN"), ['C_personal_org_refused']),
        'M_get_no_support': (E('M_get_no_support', "  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN", "  IF false THEN"), ['C_support_refused']),
        'M_get_no_signed_in': (E('M_get_no_signed_in', "  IF v_uid IS NULL THEN\n", "  IF false THEN\n"), ['C_null_uid_refused']),
        'M_get_grant_anon': (E('M_get_grant_anon', "GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated;\n",
                               "GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated, anon;\n"), ['C_anon_no_execute']),
        'M_get_plan_true': (E('M_get_plan_true', "coalesce(public._org_feature_allowed(p_org, 'ai_team_tools'), false)", "true"), ['C_plan_off_reported']),
        # the switch row of another organization (the newest) read instead of this one's
        'M_get_any_row': (E('M_get_any_row', "WHERE s.organization_id = p_org;", "WHERE true ORDER BY s.updated_at DESC NULLS LAST LIMIT 1;"),
                          ['C_admin_no_row']),
    }


def unit_fn(g, fname, extra):
    m = "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')" + (' || ' + H1.arr(H1.statements(extra), '$m$') if extra else '')
    sub = {'MIG': m, 'COMMITTED': "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')",
           'COMMITTED_GETTER': "(SELECT v FROM pg_temp.t_sql WHERE k = 'getter')", 'RB': "(SELECT v FROM pg_temp.t_sql WHERE k = 'rb')",
           'SET_PIN': g.DEP_PINS['public.set_org_ai_team_tools(uuid,boolean)']}
    return (f"CREATE FUNCTION pg_temp.{fname}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; a jsonb; b jsonb; applied text; t text;\n"
            "BEGIN\n" + CHECK_BODY % sub + "  RETURN res;\nEND $h$;\n")


def calls(g):
    muts = mutations(g)
    store = {'mig': (g.MIGRATION, '$m$'), 'getter': (g.GETTER, '$m$'), 'rb': (g.ROLLBACK, '$r$')}
    rows = [f"('{k}', {H1.arr(H1.statements(v), tag)})" for k, (v, tag) in store.items()]
    sql = ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
           "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n")
    fns = unit_fn(g, 'u_clean', '')
    for u, (stmt, _) in muts.items():
        fns += unit_fn(g, 'u_' + u.lower(), stmt)
    units = ['clean'] + list(muts)
    return {f'{g.REL}/harness-4276t4-controls-1.sql': (
        HEAD + f"-- T4 controls (one call): fixtures, then per unit migration {g.V} (md5 {g.MIG_MD5}) as committed, with one\n"
        f"-- named getter mutation on top for the mutation units, and its rollback. Units: {', '.join(units)}.\n"
        + HELPERS + sql + FIXTURES + fns + H1.units_block(g, units, '1'))}


def files(g):
    return calls(g)


def static_problems(files_, g):
    bad = []
    hs = {p: t for p, t in files_.items() if '/harness-4276t4-' in p}
    if len(hs) != 1:
        bad.append(f'harness: {len(hs)} files, expected 1')
    for p, t in hs.items():
        own = H1.harness_own(t)
        for m in re.finditer(r'\b(UPDATE|DELETE FROM)\s+' + H1.TABLE + r'([^;]*);', own):
            w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
            cond = w.group(1) if w else ''
            if 'pg_temp.' not in cond:
                bad.append(f'{p}: not keyed to rows of this call: {m.group(0)[:120]!r}')
        if 'COMMIT' in re.sub(r'ON COMMIT DROP|COMMITTED', '', own):
            bad.append(f'{p}: COMMIT in the harness')
        if not own.rstrip().endswith('$;') or "RAISE EXCEPTION 'CONTROLS-ANSWER" not in own:
            bad.append(f'{p}: does not end in the answer RAISE')
        if t.count(f"('mig', {H1.arr(H1.statements(g.MIGRATION), '$m$')})") != 1:
            bad.append(f'{p}: the stored migration is not the committed one')
        if t.count("applied := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = 'mig')") != t.count('CREATE FUNCTION pg_temp.u_'):
            bad.append(f'{p}: a unit does not apply the committed migration first')
        if 'org_ai_settings (' in own or 'INSERT INTO public.org_ai_settings' in own:
            bad.append(f'{p}: the harness writes a switch row itself (the setter must)')
    names = check_names()
    for u, (stmt, red) in mutations(g).items():
        if stmt == g.GETTER:
            bad.append(f'{u}: the mutated getter equals the committed one')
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
    return '\n'.join([
        f'calls: {len(files(g))} ({", ".join(sorted(p.rsplit("/", 1)[1] for p in files(g)))}); ends in RAISE (rolled back)',
        'harness writes directly (INSERT): ' + ', '.join(ins),
        'harness writes directly (UPDATE): ' + ', '.join(upd),
        'harness writes directly (DELETE): ' + ', '.join(dele),
        'product functions called: set_org_ai_team_tools (writes public.org_ai_settings, public.org_ai_settings_audit), get_org_ai_team_tools (reads)',
        'locks: none taken explicitly; the fixture inserts take row locks on new rows only',
        'the migration under test (per unit, rolled back): CREATE FUNCTION public.get_org_ai_team_tools(uuid) and its grants',
        'the rollback under test: DROP FUNCTION public.get_org_ai_team_tools(uuid), DELETE supabase_migrations.schema_migrations (0 rows)',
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
            for c in muts[u][1]:
                if got.get(c) == 'PASS':
                    bad.append(f'{u}: {c} stayed green (not a control)')
                elif c not in got:
                    bad.append(f'{u}: {c} missing')
    return bad


def selftest(g):
    names = check_names()
    muts = mutations(g)
    good = {'clean': {c: 'PASS' for c in names}}
    for u, (_, red) in muts.items():
        good[u] = {c: ('FAIL: x' if c in red else 'PASS') for c in names}
    wrap = lambda units, m=g.MIG_MD5: 'ERROR: P0001: CONTROLS-ANSWER ' + json.dumps({'meta': {'migration_md5': m}, 'units': units})
    first = next(iter(muts))
    cases = [('a good answer', wrap(good), False),
             ('another migration md5', wrap(good, '0' * 32), True),
             ('a clean check red', wrap({**good, 'clean': {**good['clean'], 'C_admin_reads': 'FAIL: ok'}}), True),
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
    one = [(u, c) for u, m in muts.items() for c in m[1]]
    missed = [f'{u}: only {c} stays green' for u, c in one
              if not judge(wrap({**good, u: {**good[u], c: 'PASS'}}), g)]
    wrong += len(missed)
    print(f'ok  each named check alone staying green is caught ({len(one)} plants)' if not missed else 'BAD ' + '; '.join(missed))
    base = g.GETTER.split('\n')
    for u, (stmt, red) in muts.items():
        diff = [l for l in stmt.split('\n') if l.strip() and l not in base]
        if stmt == g.GETTER or not diff or not red:
            wrong += 1
            print(f'BAD {u}: the mutation did not apply')
            continue
        print(f'MUTATION APPLIED {u}: {diff[0].strip()[:110]}')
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
        ('member check drifted (admin or it_admin)', sub(mk, "AND m.role = 'admin'   ", "AND m.role IN ('admin', 'it_admin')   ")),
        ('support guard after the member check', sub(mk, g.GUARD_SUPPORT, '')),
        ('grant to anon', sub(mk, 'TO authenticated;\n', 'TO authenticated, anon;\n')),
        ('revoke missing', sub(mk, 'REVOKE ALL ON FUNCTION public.get_org_ai_team_tools(uuid) FROM PUBLIC, anon, authenticated, service_role;\n', '')),
        ('a refusal that leaks the switch', sub(mk, "RETURN jsonb_build_object('ok', false, 'error', 'impersonating');",
                                                "RETURN jsonb_build_object('ok', false, 'error', 'impersonating', 'team_tools_enabled', v_on);")),
        ('security invoker', sub(mk, 'STABLE SECURITY DEFINER', 'STABLE SECURITY INVOKER')),
        ('rollback drop removed', sub(rk, g.RB_DROP, '')),
        ('harness writes a switch row', {**base, f'{g.REL}/harness-4276t4-controls-1.sql': base[f'{g.REL}/harness-4276t4-controls-1.sql'].replace(
            "  a := pg_temp.setsw('AD', 'OT', true);\n",
            "  INSERT INTO public.org_ai_settings (organization_id, team_tools_enabled) VALUES (pg_temp.f('OT'), true);\n  a := pg_temp.setsw('AD', 'OT', true);\n", 1)}),
    ]
