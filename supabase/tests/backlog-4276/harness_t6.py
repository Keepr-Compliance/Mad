"""BACKLOG-4276 q27 (T6): the rolled-back hosted-test calls for migration 20261229110000 (get_org_ai_team_tools admits
an active IT admin of that brokerage). Imported by gen_t6.py, which writes and checks them. WRITTEN, NOT SENT: the send
list is in README.md.

Each call is ONE transaction that ends in RAISE EXCEPTION, so nothing it does persists. It reuses T1's helpers and the
first part of T1's fixtures as T4 cuts them (harness_t1.py: invented '@example.test' users and organizations, plan Team
with ai_team_tools allowed by override everywhere but OQ, members), plus two more members: IX (active IT admin of OX)
and IS (suspended IT admin of OT). The fixture stops the call (fail closed) unless 20261220180000 is in the ledger,
20261229110000 is not, the getter is at 20261220180000's body and no fixture organization has a switch row.

Per unit, in a subtransaction that undoes itself: the migration as committed (its top-level statements, in order, through
EXECUTE), then for a mutation unit the unit's statement on top; then:
  AD (active admin of OT) turns OT on through the setter; IT (active IT admin of OT) reads exactly that (on, AD, the
  row's time, plan allowed, the five keys); AD reads the same; IX (IT admin of OX, no switch row) reads off, nobody;
  with OT's plan override off IT reads plan_allows false and the switch still on
  refused with ok/error only: BK (broker), AG (agent), X reading OT (admin of another brokerage), IX reading OT (IT admin
  of another brokerage), SA (suspended admin), IS (suspended IT admin), PA reading its personal organization OP, a
  signed-in role with no user id, IT with no organization, IT and SP during a support session; anon and service_role
  cannot execute it
  the setter still refuses IT (not_allowed, the switch unchanged) and is at its pinned body
  a second run refuses; the rollback runs: 20261220180000's body is back and IT is refused again, AD still reads
Calls: s0 (structure: clean, M_get_admin_only), then c1 (clean and the other mutation units).
Each mutation is an exact-text edit that stops the generator unless it matches exactly once.
"""
import json
import re

import harness_t1 as H1

MARK = 'CONTROLS-ANSWER'
assert H1.HEAD.count("statement_timeout = '120s'") == 1
HEAD = H1.HEAD.replace('gen_t1.py', 'gen_t6.py').replace("statement_timeout = '120s'", "statement_timeout = '45s'")
# the fixture's start, for meta.fixture_ms (a transaction-local setting; no table)
T0 = "DO $t0$ BEGIN PERFORM set_config('fx.t6_t0', clock_timestamp()::text, true); END $t0$;\n"
OWN_HELPERS = (
    "CREATE FUNCTION pg_temp.getsw(u text, o text) RETURNS jsonb LANGUAGE sql AS $h$\n"
    "  SELECT pg_temp.as_user(u, format('SELECT public.get_org_ai_team_tools(%L::uuid)', pg_temp.s(o)))\n"
    "$h$;\n"
    "CREATE FUNCTION pg_temp.keys(a jsonb) RETURNS text LANGUAGE sql IMMUTABLE AS $h$\n"
    "  SELECT string_agg(k, ',' ORDER BY k) FROM jsonb_object_keys(CASE WHEN jsonb_typeof(a) = 'object' THEN a ELSE '{}'::jsonb END) k\n"
    "$h$;\n")


def helper_defs(text):
    """[(name, statement)] of the CREATE FUNCTION pg_temp.<name> statements, in file order"""
    return [(m.group(1), m.group(0)) for m in re.finditer(r'(?ms)^CREATE FUNCTION pg_temp\.(\w+)\(.*?\$h\$;\n', text)]


def helpers_for(text):
    """T1's helpers this kit calls, directly or through another helper, in T1's order; T1's connection-chain and tool
    helpers (which name the MCP tables) are left out, so this kit depends on none of those tables"""
    defs = dict(helper_defs(H1.HELPERS))
    need, todo = set(), set(re.findall(r'pg_temp\.(\w+)\(', text + OWN_HELPERS)) & set(defs)
    while todo:
        n = todo.pop()
        need.add(n)
        todo |= (set(re.findall(r'pg_temp\.(\w+)\(', defs[n])) & set(defs)) - need
    tables = [l + '\n' for l in H1.HELPERS.split('\n') if l.startswith('CREATE TEMP TABLE')
              and any('pg_temp.' + l.split()[3] in defs[n] for n in need)]
    return ('-- harness helpers (temporary objects; dropped with the transaction)\n' + ''.join(tables)
            + ''.join(d for n, d in helper_defs(H1.HELPERS) if n in need) + OWN_HELPERS)


EXTRA_MEMBERS = [('OX', 'IX', 'it_admin', 'active'), ('OT', 'IS', 'it_admin', 'suspended')]
_FX_CUT = "  -- MCP settings for this call only"
assert H1.FIXTURES.count(_FX_CUT) == 1, 'T1 fixture cut anchor'
_EXTRA_USERS = ', '.join(f"'{u}'" for _, u, _, _ in EXTRA_MEMBERS)
FIXTURES = (H1.FIXTURES[:H1.FIXTURES.index(_FX_CUT)]
            + "  -- two more members for this call: IX (IT admin of OX), IS (suspended IT admin of OT)\n"
            + f"  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY[{_EXTRA_USERS}]) x;\n"
            + "  SET LOCAL session_replication_role = replica;\n"
            + "  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)\n"
            + "  SELECT pg_temp.f(u), 'fx4276t1-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'authenticated', 'authenticated',\n"
            + "         '00000000-0000-0000-0000-000000000000', '{\"provider\":\"email\"}', '{}', now(), now()\n"
            + f"    FROM unnest(ARRAY[{_EXTRA_USERS}]) u;\n"
            + "  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)\n"
            + "  SELECT pg_temp.f(u), 'fx4276t1-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4276 ' || u\n"
            + f"    FROM unnest(ARRAY[{_EXTRA_USERS}]) u ON CONFLICT (id) DO NOTHING;\n"
            + "  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)\n"
            + "  SELECT gen_random_uuid(), pg_temp.f(m[1]), pg_temp.f(m[2]), m[3], m[4], now() - interval '10 days'\n"
            + "    FROM (VALUES " + ', '.join(f"(ARRAY['{o}', '{u}', '{r}', '{s}'])" for o, u, r, s in EXTRA_MEMBERS) + ") x(m);\n"
            + "  SET LOCAL session_replication_role = origin;\n"
            + "  PERFORM pg_temp.fx_check('20261220180000 in the ledger', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220180000'), NULL);\n"
            + "  PERFORM pg_temp.fx_check('20261229110000 not in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261229110000'), NULL);\n"
            + "  PERFORM pg_temp.fx_check('getter at 20261220180000''s body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.get_org_ai_team_tools(uuid)')) IS NOT DISTINCT FROM '%(OLD_PIN)s', NULL);\n"
            + "  PERFORM pg_temp.fx_check('no switch row for the fixture organizations', NOT EXISTS (SELECT 1 FROM public.org_ai_settings s WHERE s.organization_id IN (SELECT v FROM pg_temp.t_fx)), NULL);\n"
            + "  PERFORM pg_temp.fx_check('the two extra members', (SELECT count(*) FROM public.organization_members om WHERE om.user_id IN (pg_temp.f('IX'), pg_temp.f('IS')) AND om.role = 'it_admin') = 2, NULL);\n"
            + "END\n$fx$;\n").replace('fx4276t1', 'fx4276t6')
assert 'fx4276t1' not in FIXTURES
KEYS = set(H1.USERS) | set(H1.ORGS) | {u for _, u, _, _ in EXTRA_MEMBERS} | {'RUN'}
assert 'mcp_settings' not in FIXTURES and 'assign_member_addon' not in FIXTURES


def P(name, cond, detail):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"


def refused(name, u, o, err):
    return (f"  a := pg_temp.getsw('{u}', '{o}');\n"
            + P(name, f"a = '{{\"ok\": false, \"error\": \"{err}\"}}'::jsonb", "a"))


KEYS5 = "pg_temp.keys(a) = 'ok,plan_allows,team_tools_enabled,updated_at,updated_by' AND a -> 'ok' = 'true'::jsonb"
ROW_AT = "(SELECT s.updated_at FROM public.org_ai_settings s WHERE s.organization_id = pg_temp.f('OT'))"
READS_ON = (KEYS5 + " AND a -> 'team_tools_enabled' = 'true'::jsonb AND a -> 'plan_allows' = 'true'::jsonb"
            " AND a ->> 'updated_by' = pg_temp.s('AD') AND (a ->> 'updated_at')::timestamptz = " + ROW_AT)
GETTER_MD5 = "(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.get_org_ai_team_tools(uuid)'))"
SETTER_MD5 = "(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.set_org_ai_team_tools(uuid,boolean)'))"


def support(name, who):
    return ("  INSERT INTO public.impersonation_sessions (admin_user_id, target_user_id, status, expires_at, session_expires_at)\n"
            f"  VALUES (pg_temp.f('{who}'), pg_temp.f('AG'), 'active', now() + interval '1 hour', now() + interval '1 hour');\n"
            + refused(name, who, 'OT', 'impersonating')
            + f"  DELETE FROM public.impersonation_sessions WHERE admin_user_id = pg_temp.f('{who}');\n")


CHECK_BODY = (
    "  -- the migration (as committed, or with this unit's statement on top)\n"
    "  applied := pg_temp.run(%(MIG)s);\n"
    + P('T_applied', "applied = 'ok'", "applied")
    + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
    + "  -- AD turns OT on through the setter; IT and AD read what the setter wrote\n"
    + "  a := pg_temp.setsw('AD', 'OT', true);\n"
    + P('T_setter_on', "a = '{\"ok\": true, \"team_tools_enabled\": true}'::jsonb", "a")
    + "  a := pg_temp.getsw('IT', 'OT');\n"
    + P('C_it_admin_reads', READS_ON, "a")
    + "  a := pg_temp.getsw('AD', 'OT');\n"
    + P('C_admin_reads', READS_ON, "a")
    + "  a := pg_temp.getsw('IX', 'OX');\n"
    + P('C_it_admin_no_row',
        KEYS5 + " AND a -> 'team_tools_enabled' = 'false'::jsonb AND a -> 'plan_allows' = 'true'::jsonb AND a -> 'updated_by' = 'null'::jsonb"
        " AND a -> 'updated_at' = 'null'::jsonb", "a")
    + "  UPDATE public.organization_plans SET feature_overrides = jsonb_set(feature_overrides, '{ai_team_tools,enabled}', 'false')\n"
      "   WHERE organization_id = pg_temp.f('OT');\n"
    + "  a := pg_temp.getsw('IT', 'OT');\n"
    + "  UPDATE public.organization_plans SET feature_overrides = jsonb_set(feature_overrides, '{ai_team_tools,enabled}', 'true')\n"
      "   WHERE organization_id = pg_temp.f('OT');\n"
    + P('C_it_admin_plan_off_reported', "a -> 'ok' = 'true'::jsonb AND a -> 'plan_allows' = 'false'::jsonb AND a -> 'team_tools_enabled' = 'true'::jsonb", "a")
    + "  -- refused, ok and error only\n"
    + refused('C_broker_refused', 'BK', 'OT', 'not_allowed')
    + refused('C_agent_refused', 'AG', 'OT', 'not_allowed')
    + refused('C_other_org_admin_refused', 'X', 'OT', 'not_allowed')
    + refused('C_other_org_it_admin_refused', 'IX', 'OT', 'not_allowed')
    + refused('C_suspended_admin_refused', 'SA', 'OT', 'not_allowed')
    + refused('C_suspended_it_admin_refused', 'IS', 'OT', 'not_allowed')
    + refused('C_personal_org_refused', 'PA', 'OP', 'not_allowed')
    + "  a := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.get_org_ai_team_tools(%%L::uuid)', pg_temp.s('OT')), 'authenticated'));\n"
    + P('C_null_uid_refused', "a = '{\"ok\": false, \"error\": \"not_signed_in\"}'::jsonb", "a")
    + "  a := pg_temp.as_user('IT', 'SELECT public.get_org_ai_team_tools(NULL::uuid)');\n"
    + P('C_no_org_refused', "a = '{\"ok\": false, \"error\": \"invalid_input\"}'::jsonb", "a")
    + support('C_support_it_admin_refused', 'IT')
    + support('C_support_admin_refused', 'SP')
    + "  b := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.get_org_ai_team_tools(%%L::uuid)', pg_temp.s('OT')), 'anon'));\n"
    + P('C_anon_no_execute', "b #>> '{}' LIKE 'ERR 42501%%'", "b")
    + "  b := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.get_org_ai_team_tools(%%L::uuid)', pg_temp.s('OT')), 'service_role'));\n"
    + P('C_service_role_no_execute', "b #>> '{}' LIKE 'ERR 42501%%'", "b")
    + "  -- the setter still refuses an IT admin, and is unchanged\n"
    + "  a := pg_temp.setsw('IT', 'OT', false);\n"
    + P('C_setter_refuses_it_admin', "a = '{\"ok\": false, \"error\": \"not_allowed\"}'::jsonb AND pg_temp.sw('OT') IS TRUE",
        "jsonb_build_object('a', a, 'sw', pg_temp.sw('OT'))")
    + P('C_setter_unchanged', SETTER_MD5 + " = '%(SET_PIN)s'", SETTER_MD5)
    + "  -- a second run refuses\n"
    + "  t := pg_temp.run(%(COMMITTED)s);\n"
    + P('C_rerun_refused', "t LIKE 'ERR P0001 MIGRATION 20261229110000 REFUSED%%'", "t")
    + "  -- the rollback (committed migration's statements in place: a mutation unit puts them back first)\n"
    + "  t := pg_temp.run(%(COMMITTED_PUT_BACK)s || %(RB)s);\n"
    + "  a := pg_temp.getsw('IT', 'OT');\n"
    + "  b := pg_temp.getsw('AD', 'OT');\n"
    + P('C_rb_runs',
        "t = 'ok' AND " + GETTER_MD5 + " = '%(OLD_PIN)s'"
        " AND a = '{\"ok\": false, \"error\": \"not_allowed\"}'::jsonb AND b -> 'team_tools_enabled' = 'true'::jsonb",
        "jsonb_build_object('t', t, 'md5', " + GETTER_MD5 + ", 'it', a, 'ad', b)")
)


HELPERS = helpers_for(CHECK_BODY + FIXTURES)


def check_names():
    return re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", CHECK_BODY)


def mutations(g):
    """name -> (the statement put on top of the committed migration, checks that must go red)"""
    E = lambda name, old, new: g.edit(g.GETTER, old, new, name)
    role = "AND m.role IN ('admin', 'it_admin')   "
    return {
        # the getter as before this migration: an IT admin refused
        'M_get_admin_only': (E('M_get_admin_only', role, "AND m.role = 'admin'   "),
                             ['C_it_admin_reads', 'C_it_admin_no_row', 'C_it_admin_plan_off_reported']),
        # the likely wrong builds: every role, or a wider role list
        'M_get_any_role': (E('M_get_any_role', role, "AND true   "), ['C_broker_refused', 'C_agent_refused']),
        'M_get_broker_too': (E('M_get_broker_too', role, "AND m.role IN ('admin', 'it_admin', 'broker')   "), ['C_broker_refused']),
        'M_get_any_org': (E('M_get_any_org', "WHERE m.organization_id = p_org ", "WHERE true "),
                          ['C_other_org_admin_refused', 'C_other_org_it_admin_refused']),
        'M_get_inactive_ok': (E('M_get_inactive_ok', "AND m.license_status = 'active'   ", "AND true   "),
                              ['C_suspended_admin_refused', 'C_suspended_it_admin_refused']),
        'M_get_personal_ok': (E('M_get_personal_ok', "AND o.personal_owner_user_id IS NULL) THEN", "AND true) THEN"), ['C_personal_org_refused']),
        'M_get_no_support': (E('M_get_no_support', "  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN", "  IF false THEN"),
                             ['C_support_it_admin_refused', 'C_support_admin_refused']),
        'M_get_no_signed_in': (E('M_get_no_signed_in', "  IF v_uid IS NULL THEN\n", "  IF false THEN\n"), ['C_null_uid_refused']),
        'M_get_grant_anon': (E('M_get_grant_anon', "GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated;\n",
                               "GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated, anon;\n"), ['C_anon_no_execute']),
        # the setter widened as well (what this migration must never do)
        'M_set_it_admin': (g.edit(g.G4.G1.SETTER, "AND m.role = 'admin'   ", "AND m.role IN ('admin', 'it_admin')   ", 'M_set_it_admin'),
                           ['C_setter_refuses_it_admin', 'C_setter_unchanged']),
    }


CALLS = {  # call -> (units after clean, file)
    's0': (['M_get_admin_only'], 'harness-4276t6-s0-structure.sql'),
    'c1': (['M_get_any_role', 'M_get_broker_too', 'M_get_any_org', 'M_get_inactive_ok', 'M_get_personal_ok', 'M_get_no_support',
            'M_get_no_signed_in', 'M_get_grant_anon', 'M_set_it_admin'], 'harness-4276t6-controls-1.sql'),
}


def unit_fn(g, fname, extra, put_back):
    m = "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')" + (' || ' + H1.arr(H1.statements(extra), '$m$') if extra else '')
    back = H1.arr(H1.statements(put_back), '$m$') if put_back else "ARRAY[]::text[]"
    sub = {'MIG': m, 'COMMITTED': "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')", 'COMMITTED_PUT_BACK': back,
           'RB': "(SELECT v FROM pg_temp.t_sql WHERE k = 'rb')", 'SET_PIN': g.SET_PIN, 'OLD_PIN': g.OLD_PIN}
    return (f"CREATE FUNCTION pg_temp.{fname}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; a jsonb; b jsonb; applied text; t text;\n"
            "BEGIN\n" + CHECK_BODY % sub + "  RETURN res;\nEND $h$;\n")


def put_back_for(g, unit):
    """the committed statement a mutation unit replaced, run again before the rollback (its pre-check pins the getter,
    its post-check the setter)"""
    if unit == 'clean':
        return ''
    return g.G4.G1.SETTER if unit == 'M_set_it_admin' else g.GETTER


def head(g, call):
    units = ', '.join(['clean'] + CALLS[call][0])
    return (HEAD + f"-- T6 controls, call {call} (send order s0, c1; stop unless s0 is OK). Needs: {g.PREV} APPLIED, {g.V} NOT\n"
            f"-- applied. Test database only. Units: {units}. Migration {g.V} md5 {g.MIG_MD5}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {g.REL}/gen_t6.py judge <saved answers> [s0]\n")


def calls(g):
    muts = mutations(g)
    store = {'mig': (g.MIGRATION, '$m$'), 'rb': (g.ROLLBACK, '$r$')}
    rows = [f"('{k}', {H1.arr(H1.statements(v), tag)})" for k, (v, tag) in store.items()]
    sql = ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
           "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n")
    out = {}
    for call, (grp, fname) in CALLS.items():
        units = ['clean'] + grp
        fns = unit_fn(g, 'u_clean', '', '')
        for u in grp:
            fns += unit_fn(g, 'u_' + u.lower(), muts[u][0], put_back_for(g, u))
        units_sql = units_block(g, units, call)
        out[f'{g.REL}/{fname}'] = (head(g, call) + T0 + HELPERS + sql + FIXTURES.replace('%(OLD_PIN)s', g.OLD_PIN) + fns + units_sql)
    return out


def units_block(g, units, call):
    """H1.units_block with the call's name, timing and the ledger's later versions in meta"""
    out = [f"DO $units{call}$\nDECLARE res jsonb := '{{}}'; ms jsonb := '{{}}'; meta jsonb; t timestamptz;\nBEGIN",
           f"  meta := jsonb_build_object('call', '{call}', 'started', clock_timestamp(), 'migration_md5', '{g.MIG_MD5}', 'rollback_md5', '{g.md5(g.ROLLBACK)}',",
           "    'fixture_ms', round((extract(epoch FROM clock_timestamp() - current_setting('fx.t6_t0')::timestamptz) * 1000)::numeric, 1),",
           f"    'later_version', (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{g.V}'));"]
    for u in units:
        out += ["  t := clock_timestamp();",
                "  BEGIN",
                f"    res := res || jsonb_build_object('{u}', pg_temp.u_{u.lower()}());",
                "    RAISE EXCEPTION 'undo-unit';",
                "  EXCEPTION WHEN OTHERS THEN",
                f"    IF SQLERRM <> 'undo-unit' THEN res := res || jsonb_build_object('{u}', 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;",
                "  END;",
                f"  ms := ms || jsonb_build_object('{u}', round((extract(epoch FROM clock_timestamp() - t) * 1000)::numeric, 1));"]
    out += ["  meta := meta || jsonb_build_object('ended', clock_timestamp(), 'unit_ms', ms,",
            "    'total_s', round(extract(epoch FROM clock_timestamp() - transaction_timestamp())::numeric, 3));",
            f"  RAISE EXCEPTION '{MARK} {call} %', jsonb_build_object('meta', meta, 'units', res)::text;",
            f"END\n$units{call}$;\n"]
    return '\n'.join(out)


def files(g):
    return calls(g)


def _args(text, i):
    """the number of top-level arguments of the call whose '(' is at i"""
    depth, n, seen, q = 0, 0, False, False
    for ch in text[i:]:
        if q:
            q = ch != "'"
        elif ch == "'":
            q = seen = True
        elif ch in '([':
            depth += 1
            seen = seen or depth > 1
        elif ch in ')]':
            depth -= 1
            if depth == 0:
                return n + 1 if seen else 0
        elif ch == ',' and depth == 1:
            n += 1
        elif not ch.isspace():
            seen = True
    raise SystemExit('unterminated call')


def first_run_problems(p, own):
    """what stopped other kits at their first stage on a database: a helper called but not defined (or with another
    argument count, or, for a sql helper, before its definition), a query run as an API role that names a temporary
    object, and a lookup key the fixture never wrote"""
    bad = []
    code = re.sub(r'(?m)--[^\n]*$', '', own)
    defs = {}
    for m in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)(\()', code):
        if m.group(1) in defs:
            bad.append(f'{p}: pg_temp.{m.group(1)} defined twice')
        defs[m.group(1)] = (_args(code, m.start(2)), m.start())
    for m in re.finditer(r'pg_temp\.(\w+)\s*(\()', code):
        if code[:m.start()].endswith('CREATE FUNCTION ') or code[:m.start()].endswith('INSERT INTO '):
            continue
        n = _args(code, m.start(2))
        if m.group(1) not in defs:
            bad.append(f'{p}: calls pg_temp.{m.group(1)}, which the file does not define')
        elif defs[m.group(1)][0] != n:
            bad.append(f'{p}: calls pg_temp.{m.group(1)} with {n} arguments, defined with {defs[m.group(1)][0]}')
        elif defs[m.group(1)][1] > m.start():
            bad.append(f'{p}: calls pg_temp.{m.group(1)} before it is defined')
    for m in re.finditer(r"'((?:[^']|'')*)'", code):
        if re.search(r'(?i)\b(select|insert|update|delete)\b', m.group(1)) and re.search(r'pg_temp|\bt_(fx|sql)\b', m.group(1)):
            bad.append(f'{p}: a query text names a temporary object (an API role cannot read it): {m.group(1)[:80]!r}')
    for m in re.finditer(r"pg_temp\.(f|s|sw|getsw|setsw|as_user)\('(\w+)'(?:, '(\w+)')?", code):
        for k in m.groups()[1:]:
            if k and k not in KEYS:
                bad.append(f'{p}: looks up {k!r}, which the fixture does not write')
    return bad


def static_problems(files_, g):
    bad = []
    hs = {p: t for p, t in files_.items() if '/harness-4276t6-' in p}
    if sorted(p.rsplit('/', 1)[1] for p in hs) != sorted(f for _, f in CALLS.values()):
        bad.append(f'harness: files {sorted(hs)}, expected {sorted(f for _, f in CALLS.values())}')
    for p, t in hs.items():
        own = H1.harness_own(t)
        bad += first_run_problems(p, own)
        for m in re.finditer(r'\b(UPDATE|DELETE FROM)\s+' + H1.TABLE + r'([^;]*);', own):
            w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
            cond = w.group(1) if w else ''
            if 'pg_temp.' not in cond:
                bad.append(f'{p}: not keyed to rows of this call: {m.group(0)[:120]!r}')
        if 'COMMIT' in re.sub(r'ON COMMIT DROP|COMMITTED', '', own):
            bad.append(f'{p}: COMMIT in the harness')
        if not own.rstrip().endswith('$;') or f"RAISE EXCEPTION '{MARK}" not in own:
            bad.append(f'{p}: does not end in the answer RAISE')
        if t.count(f"('mig', {H1.arr(H1.statements(g.MIGRATION), '$m$')})") != 1:
            bad.append(f'{p}: the stored migration is not the committed one')
        if t.count("applied := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = 'mig')") != t.count('CREATE FUNCTION pg_temp.u_'):
            bad.append(f'{p}: a unit does not apply the committed migration first')
        if 'org_ai_settings (' in own or 'INSERT INTO public.org_ai_settings' in own:
            bad.append(f'{p}: the harness writes a switch row itself (the setter must)')
        if "fx_check('20261229110000 not in the ledger'" not in own:
            bad.append(f'{p}: the fixture does not refuse a database with {g.V} applied')
    names = check_names()
    for u, (stmt, red) in mutations(g).items():
        if stmt in (g.GETTER, g.G4.G1.SETTER):
            bad.append(f'{u}: the mutated statement equals the committed one')
        for c in red:
            if c not in names:
                bad.append(f'{u}: names a check that does not exist: {c}')
    if len(set(names)) != len(names):
        bad.append('duplicate check names')
    in_calls = [u for grp, _ in CALLS.values() for u in grp]
    if sorted(in_calls) != sorted(mutations(g)) or len(set(in_calls)) != len(in_calls):
        bad.append('calls: every mutation unit in exactly one call')
    return bad


def footprint(g):
    text = '\n'.join(files(g).values())
    own = H1.harness_own(text)
    ins = sorted({m.group(1) for m in re.finditer(r'\bINSERT\s+INTO\s+' + H1.TABLE, own)})
    upd = sorted({m.group(1) for m in re.finditer(r'(?<!DO )\bUPDATE\s+' + H1.TABLE, own)})
    dele = sorted({m.group(1) for m in re.finditer(r'\bDELETE\s+FROM\s+' + H1.TABLE, own)})
    return '\n'.join([
        f'calls: {len(files(g))} ({", ".join(f for _, f in CALLS.values())}, in that order); each ends in RAISE (rolled back)',
        'harness writes directly (INSERT): ' + ', '.join(ins),
        'harness writes directly (UPDATE): ' + ', '.join(upd),
        'harness writes directly (DELETE): ' + ', '.join(dele),
        'product functions called: set_org_ai_team_tools (writes public.org_ai_settings, public.org_ai_settings_audit), get_org_ai_team_tools (reads)',
        'locks on existing tables: ROW EXCLUSIVE or weaker (the writes above and their foreign-key reads), held until the call ends; rows locked are the ones this call '
        'writes; no CREATE / ALTER / DROP of a table, policy or trigger, no TRUNCATE; per unit the CREATE OR REPLACE and grants of '
        'get_org_ai_team_tools (and, in M_set_it_admin, set_org_ai_team_tools) rewrite its catalog row, undone with the unit: another '
        'session replacing or granting on that function waits until then',
        'the migration under test (per unit, rolled back): CREATE OR REPLACE FUNCTION public.get_org_ai_team_tools(uuid) and its grants',
        'the rollback under test: CREATE OR REPLACE FUNCTION public.get_org_ai_team_tools(uuid) (20261220180000 body), '
        'DELETE supabase_migrations.schema_migrations (0 rows: the harness applies the migration without its ledger row)',
    ])


def unwrap(text):
    """the database's message out of the sender's raw saved file: a line that is a JSON object with a string 'message' is
    replaced by that message (kt-sql writes one such line, then 'kt-sql: HTTP 400'); any other line is kept as it is"""
    out = []
    for line in text.split('\n'):
        try:
            v = json.loads(line) if line.lstrip().startswith('{') else None
        except ValueError:
            v = None
        out.append(v['message'] if isinstance(v, dict) and isinstance(v.get('message'), str) else line)
    return '\n'.join(out)


def timing(answer):
    """one line per call: total, fixture and unit times (information, not judged)"""
    out = []
    for call, blob in re.findall(MARK + r' (s0|c1) (\{.*?\})\s*(?:$|\n)', unwrap(answer), re.S):
        try:
            m = json.loads(blob).get('meta', {})
        except ValueError:
            continue
        out.append(f"{call}: total {m.get('total_s')} s, fixture {m.get('fixture_ms')} ms, units {m.get('unit_ms')}")
    return out


def judge(answer, g, want=None, green_ok=False):
    bad = []
    answer = unwrap(answer)
    names = check_names()
    muts = mutations(g)
    seen = {}
    for call, blob in re.findall(MARK + r' (s0|c1) (\{.*?\})\s*(?:$|\n)', answer, re.S):
        try:
            a = json.loads(blob)
        except ValueError as e:
            bad.append(f'{call}: unreadable answer: {e}')
            continue
        if a.get('meta', {}).get('migration_md5') != g.MIG_MD5:
            bad.append(f"{call}: migration md5 {a.get('meta', {}).get('migration_md5')} is not {g.MIG_MD5}")
        if a.get('meta', {}).get('rollback_md5') != g.md5(g.ROLLBACK):
            bad.append(f"{call}: rollback md5 {a.get('meta', {}).get('rollback_md5')} is not {g.md5(g.ROLLBACK)}")
        if a.get('meta', {}).get('later_version'):
            bad.append(f"{call}: {a['meta']['later_version']} is in the ledger, later than {g.V}: the rollback refuses by design (C_rb_runs)")
        seen[call] = a.get('units', {})
    calls_wanted = ['s0'] if want == 's0' else list(CALLS)
    for call in calls_wanted:
        if call not in seen:
            bad.append(f'{call}: no {MARK} for this call')
            continue
        units = seen[call]
        for u in ['clean'] + CALLS[call][0]:
            got = units.get(u)
            if not isinstance(got, dict):
                bad.append(f'{call} {u}: {str(got)[:200]}')
                continue
            if u == 'clean':
                bad += [f'{call} clean: {c} missing' for c in names if c not in got]
                bad += [f'{call} clean: {c} {got[c][:200]}' for c in names if c in got and got[c] != 'PASS']
                continue
            if got.get('T_applied') != 'PASS':
                bad.append(f'{call} {u}: the variant did not apply ({str(got.get("T_applied"))[:120]})')
            for c in muts[u][1]:
                if c not in got:
                    bad.append(f'{call} {u}: {c} missing')
                elif got.get(c) == 'PASS' and not green_ok:
                    bad.append(f'{call} {u}: {c} stayed green (not a control)')
    return bad


def selftest(g, green_ok=False):
    names = check_names()
    muts = mutations(g)
    J = lambda text, want=None: judge(text, g, want, green_ok)

    def ans(call, units, m=g.MIG_MD5, **more):
        meta = {'migration_md5': m, 'rollback_md5': g.md5(g.ROLLBACK), 'later_version': None, **more}
        return f'ERROR: P0001: {MARK} {call} ' + json.dumps({'meta': meta, 'units': units}) + '\n'

    def raw(call, units, **more):
        # the shape of a real saved answer (kt-sql on the hosted test database, 2026-12-24)
        msg = 'Failed to run sql query: ERROR:  P0001: ' + ans(call, units, **more).split('P0001: ', 1)[1]
        return json.dumps({'message': msg + 'CONTEXT:  PL/pgSQL function inline_code_block line 33 at RAISE\n'}) + '\nkt-sql: HTTP 400\n'

    good = {}
    for call, (grp, _) in CALLS.items():
        good[call] = {'clean': {c: 'PASS' for c in names}}
        for u in grp:
            good[call][u] = {c: ('FAIL: x' if c in muts[u][1] else 'PASS') for c in names}
    full = lambda d: ''.join(ans(c, d[c]) for c in d)
    first = CALLS['c1'][0][0]
    red_c1 = {**good['c1'], 'clean': {**good['c1']['clean'], 'C_it_admin_reads': 'FAIL: {"ok": false, "error": "not_allowed"}'}}
    cases = [('a good answer', full(good), None, False),
             ("the sender's raw files, both calls good", raw('s0', good['s0']) + raw('c1', good['c1']), None, False),
             ("the sender's raw file of s0, judged as s0", raw('s0', good['s0']), 's0', False),
             ("the sender's raw files, a clean check red", raw('s0', good['s0']) + raw('c1', red_c1), None, True),
             ("the sender's raw file of a fixture refusal", json.dumps({'message': 'Failed to run sql query: ERROR:  P0001: FIXTURE getter failed: -\nCONTEXT:  x\n'})
              + '\nkt-sql: HTTP 400\n', 's0', True),
             ('another rollback md5', ans('s0', good['s0'], rollback_md5='0' * 32), 's0', True),
             ('a later version in the ledger', raw('s0', good['s0'], later_version='20270101100000'), 's0', True),
             ('s0 alone, judged as s0', ans('s0', good['s0']), 's0', False),
             ('s0 alone, judged as all calls', ans('s0', good['s0']), None, True),
             ('another migration md5', ans('s0', good['s0'], '0' * 32) + ans('c1', good['c1']), None, True),
             ('a clean check red', full({**good, 'c1': {**good['c1'], 'clean': {**good['c1']['clean'], 'C_it_admin_reads': 'FAIL: ok'}}}), None, True),
             ('a mutation that stays green', full({**good, 'c1': {**good['c1'], first: {c: 'PASS' for c in names}}}), None, True),
             ('the s0 mutation stays green', ans('s0', {**good['s0'], 'M_get_admin_only': {c: 'PASS' for c in names}}), 's0', True),
             ('a variant that did not apply', full({**good, 'c1': {**good['c1'], first: {**good['c1'][first], 'T_applied': 'FAIL: ERR'}}}), None, True),
             ('a unit errored', full({**good, 'c1': {**good['c1'], first: 'ERROR 42601 x'}}), None, True),
             ('a check missing', full({**good, 'c1': {**good['c1'], 'clean': {k: v for k, v in good['c1']['clean'].items() if k != 'C_rb_runs'}}}), None, True),
             ('no answer', 'kt-sql: HTTP 200', None, True)]
    wrong = 0
    for what, text, want, expect_bad in cases:
        got = bool(J(text, want))
        ok = got == expect_bad
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (' (problems found)' if got else ' (clean)'))
    # every named check of every mutant, one at a time: the answer where ONLY that check stays green must be called bad
    missed = []
    n_one = 0
    for call, (grp, _) in CALLS.items():
        for u in grp:
            for c in muts[u][1]:
                n_one += 1
                plant = {**good, call: {**good[call], u: {**good[call][u], c: 'PASS'}}}
                if not J(full(plant)):
                    missed.append(f'{u}: only {c} stays green')
    wrong += len(missed)
    print(f'ok  each named check alone staying green is caught ({n_one} plants)' if not missed else 'BAD ' + '; '.join(missed))
    for u, (stmt, red) in muts.items():
        base = (g.G4.G1.SETTER if u == 'M_set_it_admin' else g.GETTER).split('\n')
        diff = [l for l in stmt.split('\n') if l.strip() and l not in base]
        if not diff or not red:
            wrong += 1
            print(f'BAD {u}: the mutation did not apply')
            continue
        print(f'MUTATION APPLIED {u}: {diff[0].strip()[:110]}')
    for what, plant in static_plants(g):
        got = g.static_problems(plant)
        ok = bool(got)
        wrong += 0 if ok else 1
        print(('STATIC RED ' if ok else 'BAD static stayed green: ') + what + (f': {got[0][:100]}' if got else ''))
    print(f'checks per unit: {len(names)}; mutation units: {len(muts)}; calls: {len(CALLS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def static_plants(g):
    """(what, files) pairs: the generated files with one planted wrong edit each"""
    base = g.all_files()
    mk, rk = g.MIG, f'{g.REL}/rollback-{g.V}.sql'
    s0 = f'{g.REL}/harness-4276t6-s0-structure.sql'
    sub = lambda k, old, new: {**base, k: g.edit(base[k], old, new, 'plant')}
    return [
        ('role line widened to brokers', sub(mk, "AND m.role IN ('admin', 'it_admin')   ", "AND m.role IN ('admin', 'it_admin', 'broker')   ")),
        ('role line not widened', sub(mk, "AND m.role IN ('admin', 'it_admin')   ", "AND m.role = 'admin'   ")),
        ('support guard removed', sub(mk, g.G4.GUARD_SUPPORT, '')),
        ('grant to anon', sub(mk, 'TO authenticated;\n', 'TO authenticated, anon;\n')),
        ('revoke missing', sub(mk, g.GRANT_LINES[0] + '\n', '')),
        ('a refusal that leaks the switch', sub(mk, "RETURN jsonb_build_object('ok', false, 'error', 'impersonating');",
                                                "RETURN jsonb_build_object('ok', false, 'error', 'impersonating', 'team_tools_enabled', v_on);")),
        ('security invoker', sub(mk, 'STABLE SECURITY DEFINER', 'STABLE SECURITY INVOKER')),
        ('the setter written too', {**base, mk: base[mk] + '\n' + g.G4.G1.SETTER}),
        ('pre-check without the old getter pin', sub(mk, f"      ('{g.SIG}', '{g.OLD_PIN}'),\n", '')),
        ('rollback restore removed', sub(rk, g.OLD_GETTER, '')),
        ('harness writes a switch row', {**base, s0: base[s0].replace(
            "  a := pg_temp.setsw('AD', 'OT', true);\n",
            "  INSERT INTO public.org_ai_settings (organization_id, team_tools_enabled) VALUES (pg_temp.f('OT'), true);\n  a := pg_temp.setsw('AD', 'OT', true);\n", 1)}),
        ('a helper called but never defined', sub(s0, "CREATE FUNCTION pg_temp.keys(", "CREATE FUNCTION pg_temp.keyz(")),
        ('a helper called with another argument count', {**base, s0: base[s0].replace("pg_temp.getsw('IT', 'OT')", "pg_temp.getsw('IT')", 1)}),
        ('a query run as an API role that reads a temporary table', {**base, s0: base[s0].replace(
            "'SELECT public.get_org_ai_team_tools(NULL::uuid)'", "'SELECT public.get_org_ai_team_tools((SELECT v FROM pg_temp.t_fx LIMIT 1))'", 1)}),
        ('a lookup key the fixture never wrote', {**base, s0: base[s0].replace("pg_temp.getsw('IX', 'OX')", "pg_temp.getsw('IY', 'OX')", 1)}),
        ('fixture without the ledger refusal', sub(s0, "fx_check('20261229110000 not in the ledger'", "fx_check('20261229110000 maybe in the ledger'")),
    ]
