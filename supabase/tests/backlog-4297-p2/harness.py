"""BACKLOG-4297 phase 2: the rolled-back calls for the hosted test database, and the mutations. Imported by gen.py. WRITTEN, NOT SENT.

One call = one transaction ending in RAISE EXCEPTION 'CONTROLS-ANSWER <json>'. Fixtures and helpers are phase 1's (../backlog-4297/gen.py,
which takes them from ../backlog-4276/harness_t1.py), pinned by md5. Every unit runs the same body (pg_temp.unit) in a subtransaction
that undoes itself: the migration as committed, or with one named mutation."""
import importlib.util
import os
import re

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import migration as M
from migration import ACK, KEY, NEWFN, P1V, REL, V, edit, lit, md5

_spec = importlib.util.spec_from_file_location('p1_4297', os.path.join(M.HERE, '..', 'backlog-4297', 'gen.py'))
P1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P1)
H1 = P1.H1
PINS = {'helpers': (md5(P1.HELPERS), 'a286895e4918325ae6a4922483c26454'), 'fixtures': (md5(P1.FIXTURES), '5f56d591e62210a3f7ac35b3d5dd2f7e')}
assert all(a == b for a, b in PINS.values()), ('phase 1 helpers or fixtures changed: re-read them and re-pin', PINS)
MARK = 'CONTROLS-ANSWER'
STATEMENT_S, NO_NEW_UNIT_S = 25, 20
arrk = P1.arrk

HEAD = (edit(H1.HEAD.replace('supabase/tests/backlog-4276/gen_t1.py', f'{REL}/gen.py'), "statement_timeout = '120s'", f"statement_timeout = '{STATEMENT_S}s'", 'timeout')
        + "SET LOCAL transaction_timeout = '30s';\n")

# ------------------------------------------------------------------------------------------------ the 20 tools, read from the migrations
_last = {}
for _f in M.later_migrations():
    if _f[:14] == V:
        continue
    _t = M.rd('supabase/migrations/' + _f)
    for _m in re.finditer(r'(?m)^CREATE OR REPLACE FUNCTION public\.(\w+)\(', _t):
        _j = _t.find('\n$fn$;\n', _m.start())
        if _j > 0:
            _last[_m.group(1)] = (_f, _t[_m.start():_j + 7])


def _nargs(stmt):
    i = stmt.index('(')
    return P1._arity(stmt, i)


def tools():
    """tool name -> (function, number of arguments after secret, digest, resource): every function whose latest text enters a tool call"""
    out = {}
    for fn, (_, s) in sorted(_last.items()):
        for tool in re.findall(r"public\._mcp_enter\(p_at_digest, p_resource, '(\w+)'\)", s) + re.findall(r"public\._mcp_todo_call\(p_secret, p_at_digest, p_resource, '(\w+)'", s):
            assert tool not in out, tool
            out[tool] = (fn, _nargs(s) - 3)
        for ans in re.finditer(r"public\._mcp_enter\([^)]*\);[^\n]*\n(.*\n.*\n)", s):
            assert ans.group(1).split() == "IF g.outcome IS DISTINCT FROM 'ok' THEN RETURN public._mcp_refuse(g.outcome);".split(), (fn, 'does not answer the gate outcome as it is')
    return out


TOOLS = tools()
TEAM = ['list_team_brokerages', 'list_team_submissions', 'get_team_submission', 'list_missing_items', 'team_report']
WRITES = ['update_todo', 'add_todo', 'remove_todo', 'restore_todo', 'attach_template']
# stay as they are, on purpose: a 401 there makes an AI app drop its token; a refused refresh ends the connection; leaving must always work
NOT_GATED = ['mcp_check_access', 'mcp_write_access', 'mcp_message_access', 'mcp_template_access', 'mcp_team_access', 'mcp_refresh', 'mcp_exchange_code',
             'mcp_register_client', 'mcp_authorize_begin', 'mcp_authorize_deny', 'mcp_disconnect', 'mcp_disconnect_all_mine', 'mcp_list_my_connections',
             'mcp_list_my_connection_access', '_mcp_connect_offer']
ACCESS = ['mcp_check_access', 'mcp_write_access', 'mcp_message_access', 'mcp_template_access', 'mcp_team_access']

# ------------------------------------------------------------------------------------------------ helpers and fixtures
HELPERS = P1.HELPERS + r"""-- phase 2 helpers
CREATE TEMP TABLE t_tools (tool text PRIMARY KEY, fn text, extra text) ON COMMIT DROP;
INSERT INTO pg_temp.t_tools (tool, fn, extra) VALUES
""" + ',\n'.join(f"  ({lit(t)}, {lit(fn)}, {lit(', '.join(['NULL'] * n))})" for t, (fn, n) in sorted(TOOLS.items())) + r""";
-- each tool's answer through the connection of chain k: its error, or ok
CREATE FUNCTION pg_temp.tools(k text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE t record; a jsonb; o jsonb := '{}';
BEGIN
  FOR t IN SELECT x.tool, x.fn, x.extra FROM pg_temp.t_tools x ORDER BY x.tool LOOP
    a := pg_temp.tool(t.fn, k, t.extra);
    o := o || jsonb_build_object(t.tool, coalesce(a ->> 'error', CASE WHEN a ->> 'ok' = 'true' THEN 'ok' ELSE left(a::text, 120) END));
  END LOOP;
  RETURN o;
END $h$;
-- the answers a connection gets where nothing is gated
CREATE FUNCTION pg_temp.acc(k text, u text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE x text; o jsonb := '{}';
BEGIN
  FOREACH x IN ARRAY ARRAY[""" + ', '.join(lit(x) for x in ACCESS) + r"""] LOOP
    o := o || jsonb_build_object(x, pg_temp.tool(x, k, ''));
  END LOOP;
  RETURN o || jsonb_build_object('list', pg_temp.as_user(u, 'SELECT public.mcp_list_my_connections()'),
                                 'list_access', pg_temp.as_user(u, 'SELECT public.mcp_list_my_connection_access()'));
END $h$;
-- every function of public: body, owner, mode, grants (sorted)
CREATE FUNCTION pg_temp.inv() RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_object_agg(p.proname || '(' || replace(oidvectortypes(p.proargtypes), ', ', ',') || ')', md5(p.prosrc) || ' ' || p.proowner::text || ' ' || p.prosecdef::text || ' ' || p.provolatile::text || ' '
           || coalesce(p.proconfig::text, '-') || ' ' || coalesce((SELECT string_agg(a::text, ',' ORDER BY a::text) FROM unnest(p.proacl) a), 'default'))
    FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.prokind = 'f'
$h$;
-- signature -> what differs between two inventories: new, gone, body, other (owner, mode, configuration or grants)
CREATE FUNCTION pg_temp.inv_diff(a jsonb, b jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $h$
  SELECT coalesce(jsonb_object_agg(k, CASE WHEN NOT a ? k THEN 'new' WHEN NOT b ? k THEN 'gone'
                                           WHEN substr(a ->> k, 33) = substr(b ->> k, 33) THEN 'body' ELSE 'other' END), '{}')
    FROM (SELECT jsonb_object_keys(a) UNION SELECT jsonb_object_keys(b)) x(k) WHERE a -> k IS DISTINCT FROM b -> k
$h$;
CREATE FUNCTION pg_temp.conn_rows() RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object('conns', (SELECT coalesce(jsonb_agg(to_jsonb(c) ORDER BY c.id), '[]') FROM public.mcp_connections c WHERE c.user_id IN (SELECT v FROM pg_temp.t_fx)),
                            'tokens', (SELECT count(*) FROM public.mcp_tokens t JOIN public.mcp_connections c ON c.id = t.connection_id WHERE c.user_id IN (SELECT v FROM pg_temp.t_fx)))
$h$;
CREATE FUNCTION pg_temp.req_row(k text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT to_jsonb(r) FROM public.mcp_authorization_requests r WHERE r.id = pg_temp.tx('rid:' || k)
$h$;
CREATE FUNCTION pg_temp.my(u text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
BEGIN RETURN pg_temp.as_user(u, 'SELECT public.get_my_ai_connections_allowed()'); END $h$;
CREATE FUNCTION pg_temp.c_deny(k text, u text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.j(pg_temp.call_as(pg_temp.f(u), format('SELECT public.mcp_authorize_deny(%L, %L::bytea, %L)', pg_temp.tx('rid:' || k), pg_temp.hx(pg_temp.bind(k)),
                                                        pg_temp.tx('nonce:' || k)), 'authenticated'))
$h$;
-- a refresh with chain k's refresh token; the new pair is chain n's
CREATE FUNCTION pg_temp.c_refresh(k text, n text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.mcp_refresh(%L, %L::bytea, %L, %L, %L::bytea, %L::bytea)', pg_temp.secret(), pg_temp.hx(pg_temp.rg(k)),
                                                pg_temp.client(), pg_temp.res(), pg_temp.hx(pg_temp.dg(n)), pg_temp.hx(pg_temp.rg(n))), 'anon'))
$h$;
-- the plan's override of the switch key, as the billing flow writes it (triggers off)
CREATE FUNCTION pg_temp.set_plan(o text, on_ boolean) RETURNS void LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  SET LOCAL session_replication_role = replica;
  UPDATE public.organization_plans op SET feature_overrides = CASE WHEN on_ THEN op.feature_overrides || '{"KEY": {"enabled": true}}'::jsonb ELSE op.feature_overrides - 'KEY' END
   WHERE op.organization_id = pg_temp.f(o);
  SET LOCAL session_replication_role = origin;
END $h$;
-- the statements, then everything undone: what they answered
CREATE FUNCTION pg_temp.run_undo(stmts text[], ack text) RETURNS text LANGUAGE plpgsql VOLATILE AS $h$
DECLARE t text;
BEGIN
  BEGIN
    PERFORM set_config('ACKNAME', coalesce(ack, ''), true);
    t := pg_temp.run(stmts);
    RAISE EXCEPTION 'undo-run';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-run' THEN t := 'PROBE ' || SQLSTATE || ' ' || left(SQLERRM, 200); END IF;
  END;
  PERFORM set_config('ACKNAME', '', true);
  RETURN t;
END $h$;
-- plpgsql: its table is made after the helpers, and a sql body is resolved when it is created
CREATE FUNCTION pg_temp.stmts(p_key text) RETURNS text[] LANGUAGE plpgsql STABLE AS $h$
BEGIN RETURN (SELECT x.v FROM pg_temp.t_sql x WHERE x.k = p_key); END $h$;
""".replace('ACKNAME', ACK).replace('KEY', KEY)

EXTRA = ['PE', 'NL', 'SX', 'XS', 'AN']
EXTRA_MEMBERS = [('OT', 'PE', 'agent', 'pending'), ('OT', 'NL', 'agent', None), ('OT', 'SX', 'agent', 'suspended'), ('OX', 'SX', 'agent', 'active'),
                 ('OT', 'XS', 'agent', 'active'), ('OX', 'XS', 'agent', 'suspended'), ('ON', 'AN', 'admin', 'active')]
_u = ', '.join(lit(u) for u in EXTRA)
FIXTURES = edit(edit(P1.FIXTURES,
                     f"  PERFORM pg_temp.fx_check('{P1V} not in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{P1V}'), NULL);\n",
                     f"  PERFORM pg_temp.fx_check('{P1V} in the ledger, nothing at or above {V}', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{P1V}')\n"
                     f"                           AND NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{V}'), (SELECT max(m.version) FROM supabase_migrations.schema_migrations m));\n", 'ledger line'),
                "  PERFORM pg_temp.fx_check('no BACKLOG-4297 object yet', pg_catalog.to_regclass('public.org_ai_connection_settings') IS NULL\n"
                "                           AND pg_catalog.to_regprocedure('public.ai_connections_allowed(uuid)') IS NULL, NULL);\n",
                "  PERFORM pg_temp.fx_check('phase 1 objects there, phase 2 not', pg_catalog.to_regclass('public.org_ai_connection_settings') IS NOT NULL\n"
                f"                           AND pg_catalog.to_regprocedure('{M.NEWSIG}') IS NULL, NULL);\n", 'object line') + (
    "-- phase 2: pending (PE) and status NULL (NL) in OT; suspended in OT and active in OX (SX), and the other way round (XS); admin of ON, whose plan\n"
    "-- lacks the switch (AN). OT and OX have it by override; OT's AI team tools are on\n"
    "DO $fx4297p2$\nDECLARE r jsonb;\nBEGIN\n"
    f"  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY[{_u}]) x;\n"
    "  SET LOCAL session_replication_role = replica;\n"
    "  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)\n"
    "  SELECT pg_temp.f(u), 'fx4297p2-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'authenticated', 'authenticated',\n"
    "         '00000000-0000-0000-0000-000000000000', '{\"provider\":\"email\"}', '{}', now(), now()\n"
    f"    FROM unnest(ARRAY[{_u}]) u;\n"
    "  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)\n"
    "  SELECT pg_temp.f(u), 'fx4297p2-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4297 ' || u\n"
    f"    FROM unnest(ARRAY[{_u}]) u ON CONFLICT (id) DO NOTHING;\n"
    "  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)\n"
    "  SELECT gen_random_uuid(), pg_temp.f(m[1]), pg_temp.f(m[2]), m[3], m[4], now() - interval '10 days'\n"
    f"    FROM (VALUES {', '.join('(ARRAY[' + ', '.join('NULL' if x is None else lit(x) for x in m) + ']::text[])' for m in EXTRA_MEMBERS)}) x(m);\n"
    "  -- what the team tools' own rule asks of the plan besides ai_team_tools (_mcp_team_org, 20261220160000)\n"
    "  UPDATE public.organization_plans op SET feature_overrides = op.feature_overrides || '{\"broker_portal_access\": {\"enabled\": true}, \"broker_reports\": {\"enabled\": true}}'::jsonb\n"
    "   WHERE op.organization_id = pg_temp.f('OT');\n"
    "  SET LOCAL session_replication_role = origin;\n"
    "  PERFORM pg_temp.set_plan('OT', true);\n  PERFORM pg_temp.set_plan('OX', true);\n"
    "  r := pg_temp.setsw('AD', 'OT', true);\n"
    "  PERFORM pg_temp.fx_check('AI team tools on in OT', r ->> 'ok' = 'true', r::text);\n"
    f"  PERFORM pg_temp.fx_check('{len(TOOLS)} tools', (SELECT count(*) FROM pg_temp.t_tools) = 20, NULL);\n"
    "  PERFORM pg_temp.fx_check('the status-less member', EXISTS (SELECT 1 FROM public.organization_members m WHERE m.user_id = pg_temp.f('NL') AND m.license_status IS NULL), NULL);\n"
    "  -- the connections of the call, made before the migration: AG personal, BC personal and team\n"
    "  r := pg_temp.chain('K_AG', 'AG', 'mcp:read');\n"
    "  PERFORM pg_temp.fx_check('AG connects', r -> 'exchange_ok' = 'true'::jsonb, r::text);\n"
    "  r := pg_temp.chain('K_BC', 'BC', 'mcp:read');\n"
    "  PERFORM pg_temp.fx_check('BC connects with team access', r -> 'exchange_ok' = 'true'::jsonb\n"
    "                           AND (SELECT c.team_access FROM public.mcp_connections c WHERE c.id = pg_temp.f('K_BC')) IS TRUE, r::text);\n"
    "END\n$fx4297p2$;\n")

COUNTS = ['AD', 'BK', 'BC', 'IT', 'AG', 'AG2', 'SP', 'TW', 'PE', 'UA', 'NL', 'XS']   # OT off: refused (active, pending, unassigned, no status)
FREE = ['SA', 'SU', 'EX', 'SX', 'X', 'IX', 'PA', 'NS', 'NP', 'NB', 'AN']              # deactivated in OT, or not in OT
P = lambda name, cond, detail: f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"
refused = lambda name, call, err: f"  a := {call};\n" + P(name, f"a = '{{\"ok\": false, \"error\": \"{err}\"}}'::jsonb", 'a')
noexec = lambda v, fn: f"{v} #>> '{{}}' LIKE 'ERR 42501 permission denied for function {fn}%'"
as_role = lambda call, role: f"pg_temp.j(pg_temp.call_as(NULL, {call}, '{role}'))"
MY = "'SELECT public.get_my_ai_connections_allowed()'"
CHANGED = {M.SIGS[fn].replace('public.', ''): 'body' for fn in M.REPLACED}
CHANGED[M.NEWSIG.replace('public.', '')] = 'new'
WANT_DIFF = '{' + ', '.join(f'"{k}": "{v}"' for k, v in sorted(CHANGED.items())) + '}'

BODY = (
    "  -- a brokerage already off (phase 1's setter, no plan rule yet): the migration refuses\n"
    "  a := pg_temp.setc('AD', 'OT', false);\n"
    "  t := pg_temp.run_undo(mig, NULL);\n"
    + P('C_refuses_while_off', f"a -> 'ok' = 'true'::jsonb AND t LIKE 'ERR P0001 MIGRATION {V} REFUSED%no brokerage has connections off%'", "t")
    + "  a := pg_temp.setc('AD', 'OT', true);\n"
    "  i0 := pg_temp.inv();\n"
    "  applied := pg_temp.run(mig);\n"
    "  IF applied = 'ok' AND extra IS NOT NULL THEN applied := pg_temp.run(extra); END IF;\n"
    + P('T_applied', "applied = 'ok'", "applied")
    + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
    "  d := pg_temp.inv_diff(i0, pg_temp.inv());\n"
    + P('C_changes_exactly', f"d = '{WANT_DIFF}'::jsonb", "d")
    + "  -- on: the connections made before the migration work\n"
    "  m0 := pg_temp.tools('K_BC');\n"
    + P('C_on_tools_work', "NOT EXISTS (SELECT 1 FROM jsonb_each_text(m0) e WHERE e.value = 'org_off') AND m0 ->> 'list_deals' = 'ok'"
        " AND m0 ->> 'get_status' = 'ok' AND m0 ->> 'list_team_brokerages' = 'ok'", "m0")
    + "  acc0 := pg_temp.acc('K_BC', 'BC');\n"
    + "  -- begun while on: an approval page left open (BC, K_WAIT), one to deny (AG, K_DENY)\n"
    "  a := pg_temp.c_begin('K_WAIT', 'mcp:read');\n  b := pg_temp.c_view('K_WAIT', 'BC');\n"
    "  c := pg_temp.c_begin('K_DENY', 'mcp:read');\n  d := pg_temp.c_view('K_DENY', 'AG');\n"
    + P('C_on_page_works', "b -> 'ok' = 'true'::jsonb AND d -> 'ok' = 'true'::jsonb", "jsonb_build_array(a, b, c, d)")
    + "  -- the switch: who may not (nothing written)\n"
    "  n0 := pg_temp.caudit_n('OT');\n"
    + refused('C_set_broker_refused', "pg_temp.setc('BK', 'OT', false)", 'not_allowed')
    + refused('C_set_other_admin_refused', "pg_temp.setc('X', 'OT', false)", 'not_allowed')
    + refused('C_set_suspended_admin_refused', "pg_temp.setc('SA', 'OT', false)", 'not_allowed')
    + refused('C_set_null_uid_refused', as_role("format('SELECT public.set_org_ai_connections(%L::uuid, false)', pg_temp.s('OT'))", 'authenticated'), 'not_signed_in')
    + "  INSERT INTO public.impersonation_sessions (admin_user_id, target_user_id, status, expires_at, session_expires_at)\n"
      "  VALUES (pg_temp.f('SP'), pg_temp.f('AG'), 'active', now() + interval '1 hour', now() + interval '1 hour');\n"
    + refused('C_set_support_refused', "pg_temp.setc('SP', 'OT', false)", 'impersonating')
    + refused('C_get_support_refused', "pg_temp.getc('SP', 'OT')", 'impersonating')
    + refused('C_my_support_refused', "pg_temp.my('SP')", 'impersonating')
    + "  DELETE FROM public.impersonation_sessions WHERE admin_user_id = pg_temp.f('SP');\n"
    + P('C_refusals_write_nothing', "pg_temp.caudit_n('OT') = n0 AND pg_temp.cs('OT') IS TRUE", "pg_temp.caudit_n('OT') - n0")
    + "  -- the plan: ON has no switch in its plan\n"
    + refused('C_off_without_plan_refused', "pg_temp.setc('AN', 'ON', false)", 'not_in_plan')
    + P('C_off_without_plan_writes_nothing', "pg_temp.cs('ON') IS NULL AND pg_temp.caudit_n('ON') = 0", "pg_temp.cs('ON')")
    + "  a := pg_temp.getc('AN', 'ON');\n"
    + P('C_get_never_set_no_plan', "a = '{\"ok\": true, \"connections_enabled\": true, \"plan_allows\": false, \"updated_by\": null, \"updated_at\": null}'::jsonb", "a")
    + "  -- AD turns OT off\n"
    "  c0 := pg_temp.conn_rows();\n  q0 := pg_temp.req_row('K_WAIT');\n"
    "  a := pg_temp.setc('AD', 'OT', false);\n"
    + P('C_set_off_with_plan', "a = '{\"ok\": true, \"connections_enabled\": false}'::jsonb AND pg_temp.cs('OT') IS FALSE AND pg_temp.caudit_n('OT') = n0 + 1", "a")
    + "  b := pg_temp.getc('IT', 'OT');\n"
    + P('C_get_five_keys', "pg_temp.keys(b) = 'connections_enabled,ok,plan_allows,updated_at,updated_by' AND b -> 'ok' = 'true'::jsonb AND b -> 'connections_enabled' = 'false'::jsonb"
        " AND b -> 'plan_allows' = 'true'::jsonb AND b ->> 'updated_by' = pg_temp.s('AD') AND (b ->> 'updated_at')::timestamptz = pg_temp.cs_at('OT')", "b")
    + "  -- rule 6: who the switch covers\n"
    f"  m1 := pg_temp.al_map({arrk(COUNTS)});\n"
    + P('C_off_counts', f"pg_temp.all_are(m1, false, {len(COUNTS)})", "m1")
    + f"  m1 := pg_temp.al_map({arrk(FREE)});\n"
    + P('C_off_free', f"pg_temp.all_are(m1, true, {len(FREE)})", "m1")
    + "  -- every tool refuses, logged as refused, before the counters; the connection and its tokens stay as they were\n"
    "  n1 := coalesce((SELECT max(l.id) FROM public.mcp_call_log l), 0);\n"
    "  m1 := pg_temp.tools('K_BC');\n"
    + P('C_off_every_tool', "(SELECT count(*) FROM jsonb_each_text(m1) e WHERE e.value = 'org_off') = 20", "m1")
    + "  d := (SELECT jsonb_agg(jsonb_build_object('tool', l.tool, 'outcome', l.outcome, 'ended', l.ended_at IS NOT NULL, 'event', l.event) ORDER BY l.tool) FROM public.mcp_call_log l\n"
      "         WHERE l.id > n1 AND l.connection_id = pg_temp.f('K_BC'));\n"
    + P('C_off_logged_refused', "d = (SELECT jsonb_agg(jsonb_build_object('tool', x.tool, 'outcome', 'refused', 'ended', true, 'event', 'call') ORDER BY x.tool) FROM pg_temp.t_tools x)", "left(d::text, 200)")
    + P('C_off_no_counter', "NOT EXISTS (SELECT 1 FROM public.mcp_rate_counters r WHERE r.bucket IN ('call_conn:' || pg_temp.s('K_BC'), 'call_user:' || pg_temp.s('BC')))", "'counter'")
    + P('C_off_connections_untouched', "pg_temp.conn_rows() = c0", "jsonb_build_object('before', c0 -> 'tokens', 'after', pg_temp.conn_rows() -> 'tokens')")
    + "  -- MCP itself off comes first\n"
    "  UPDATE public.mcp_settings SET enabled = false WHERE id;\n"
    "  a := pg_temp.tool('mcp_list_deals', 'K_BC', 'NULL, NULL, NULL, NULL');\n"
    "  UPDATE public.mcp_settings SET enabled = true WHERE id;\n"
    + P('C_disabled_first', "a ->> 'error' = 'disabled'", "a")
    + "  -- the connect page: a new one, and one opened before\n"
    "  a := pg_temp.c_begin('K_NEW', 'mcp:read');\n  b := pg_temp.c_view('K_NEW', 'BC');\n  c := pg_temp.c_approve('K_WAIT', 'BC');\n"
    + P('C_off_view', "a ->> 'request_id' IS NOT NULL AND b = '{\"ok\": false, \"error\": \"org_off\"}'::jsonb AND pg_temp.req_row('K_NEW') -> 'claimed_by' = 'null'::jsonb", "jsonb_build_array(a, b)")
    + P('C_off_approve', "c = '{\"ok\": false, \"error\": \"org_off\"}'::jsonb AND pg_temp.req_row('K_WAIT') = q0", "c")
    + "  -- not gated, on purpose\n"
    "  d := pg_temp.acc('K_BC', 'BC');\n"
    + P('C_off_access_same', "d = acc0 AND acc0 -> 'mcp_check_access' = '{\"ok\": true}'::jsonb", "jsonb_build_object('before', left(acc0::text, 300), 'after', left(d::text, 300))")
    + "  a := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.mcp_register_client(%L, %L, %L, ARRAY[%L], %L::bytea)', pg_temp.secret(),\n"
      "         'kpr_c_' || substr(md5('p2-client-' || pg_temp.s('RUN')), 1, 22), 'Fixture app 2', pg_temp.redir(), pg_temp.hx(pg_temp.ip('REG'))), 'anon'));\n"
    + P('C_off_register_works', "a -> 'ok' = 'true'::jsonb", "a")
    + "  a := pg_temp.c_deny('K_DENY', 'AG');\n"
    + P('C_off_deny_works', "a -> 'ok' = 'true'::jsonb", "a")
    + "  a := pg_temp.c_refresh('K_AG', 'K_AGN');\n  PERFORM pg_temp.put('K_AGN', pg_temp.f('K_AG'));\n"
    "  b := pg_temp.tool('mcp_check_access', 'K_AGN', '');\n  c := pg_temp.tool('mcp_list_deals', 'K_AGN', 'NULL, NULL, NULL, NULL');\n"
    + P('C_off_refresh_works', "a -> 'ok' = 'true'::jsonb AND b = '{\"ok\": true}'::jsonb AND c ->> 'error' = 'org_off'", "jsonb_build_array(a, b, c)")
    + "  -- the person's own answer: two keys\n"
    "  a := pg_temp.my('AG');\n  b := pg_temp.my('SU');\n  c := pg_temp.my('NB');\n"
    + P('C_my_two_keys', "a = '{\"ok\": true, \"allowed\": false}'::jsonb AND b = '{\"ok\": true, \"allowed\": true}'::jsonb AND c = b", "jsonb_build_array(a, b, c)")
    + refused('C_my_null_uid_refused', as_role(MY, 'authenticated'), 'not_signed_in')
    + f"  a := {as_role(MY, 'anon')};\n  b := {as_role(MY, 'service_role')};\n"
    + P('C_my_no_other_role', noexec('a', NEWFN) + ' AND ' + noexec('b', NEWFN), "jsonb_build_array(a, b)")
    + "  -- OT loses the plan while off: still off, says so, can turn itself on, and then not off again\n"
    "  PERFORM pg_temp.set_plan('OT', false);\n"
    "  a := pg_temp.getc('AD', 'OT');\n  b := pg_temp.tool('mcp_list_deals', 'K_AG', 'NULL, NULL, NULL, NULL');\n  c := pg_temp.setc('IT', 'OT', true);\n  d := pg_temp.setc('AD', 'OT', false);\n"
    + P('C_lost_plan_stays_off', "a -> 'plan_allows' = 'false'::jsonb AND a -> 'connections_enabled' = 'false'::jsonb AND b ->> 'error' = 'org_off'", "jsonb_build_array(a, b)")
    + P('C_on_without_plan', "c = '{\"ok\": true, \"connections_enabled\": true}'::jsonb AND d ->> 'error' = 'not_in_plan' AND pg_temp.cs('OT') IS TRUE", "jsonb_build_array(c, d)")
    + "  PERFORM pg_temp.set_plan('OT', true);\n"
    + "  -- on again: the same tokens, no new consent; the page opened before can be allowed\n"
    "  m1 := pg_temp.tools('K_BC');\n  a := pg_temp.tool('mcp_list_deals', 'K_AG', 'NULL, NULL, NULL, NULL');\n  b := pg_temp.tool('mcp_list_deals', 'K_AGN', 'NULL, NULL, NULL, NULL');\n"
    "  c := pg_temp.c_approve('K_WAIT', 'BC');\n"
    + P('C_on_again', "m1 = m0 AND a -> 'ok' = 'true'::jsonb AND b -> 'ok' = 'true'::jsonb", "jsonb_build_array(m1, a ->> 'error', b ->> 'error')")
    + P('C_on_again_page', "c -> 'ok' = 'true'::jsonb", "c")
    + "  -- two brokerages: OX off, OT on\n"
    "  a := pg_temp.setc('X', 'OX', false);\n  m1 := pg_temp.al_map(ARRAY['TW', 'SX', 'X', 'IX']);\n  d := pg_temp.al_map(ARRAY['XS', 'AG', 'SA', 'AD']);\n"
    + P('C_other_brokerage_off', "a -> 'ok' = 'true'::jsonb AND pg_temp.all_are(m1, false, 4) AND pg_temp.all_are(d, true, 4)", "jsonb_build_array(a, m1, d)")
    + "  a := pg_temp.setc('X', 'OX', true);\n"
    + "  -- a code approved while on is exchanged while off: the connection is made, its tools refuse; leaving works\n"
    "  a := pg_temp.setc('AD', 'OT', false);\n  b := pg_temp.c_exchange('K_WAIT');\n  c := pg_temp.tool('mcp_list_deals', 'K_WAIT', 'NULL, NULL, NULL, NULL');\n"
    + P('C_off_exchange_works', "b -> 'ok' = 'true'::jsonb AND c ->> 'error' = 'org_off'", "jsonb_build_array(b, c)")
    + "  a := pg_temp.as_user('AG', format('SELECT public.mcp_disconnect(%L::uuid)', pg_temp.s('K_AG')));\n  b := pg_temp.as_user('BC', 'SELECT public.mcp_disconnect_all_mine()');\n"
    + P('C_off_disconnect_works', "a -> 'ok' = 'true'::jsonb AND b -> 'ok' = 'true'::jsonb AND pg_temp.active_conns('AG') = 0 AND pg_temp.active_conns('BC') = 0", "jsonb_build_array(a, b)")
    + P('C_tables_no_api_role', "NOT EXISTS (SELECT 1 FROM unnest(ARRAY['anon', 'authenticated', 'service_role']) x, unnest(ARRAY['public.org_ai_connection_settings', 'public.org_ai_connection_settings_audit']) y"
        " WHERE has_table_privilege(x::name, y, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'))", "'privileges'")
    + "  t := pg_temp.run_undo(pg_temp.stmts('mig'), NULL);\n"
    + P('C_rerun_refused', f"t LIKE 'ERR P0001 MIGRATION {V} REFUSED%'", "t")
    + "  -- the rollback, OT off: refused while an override names the key; without and with a wrong acknowledgement; then it runs\n"
    "  t := pg_temp.run_undo(rb, '1');\n"
    + P('C_rb_refuses_plan', f"t LIKE 'ERR P0001 ROLLBACK {V} REFUSED%override names {KEY}%'", "t")
    + "  PERFORM pg_temp.set_plan('OT', false);\n  PERFORM pg_temp.set_plan('OX', false);\n"
    "  t := pg_temp.run_undo(rb, NULL);\n"
    + P('C_rb_refuses_while_off', f"t LIKE 'ERR P0001 ROLLBACK {V} REFUSED%1 brokerage(s) off, none acknowledged%'", "t")
    + "  t := pg_temp.run_undo(rb, '2');\n"
    + P('C_rb_refuses_wrong_count', f"t LIKE 'ERR P0001 ROLLBACK {V} REFUSED%acknowledged 2 brokerage(s) off, found 1%'", "t")
    + f"  PERFORM set_config('{ACK}', '1', true);\n  t := pg_temp.run(rb);\n  PERFORM set_config('{ACK}', '', true);\n"
    "  a := pg_temp.c_view('K_NEW', 'BC');\n"
    + P('C_rb_back_as_before', f"t = 'ok' AND pg_temp.inv_diff(i0, pg_temp.inv()) = '{{}}'::jsonb AND pg_temp.cs('OT') IS FALSE AND a -> 'ok' = 'true'::jsonb"
        f" AND NOT EXISTS (SELECT 1 FROM public.feature_definitions f WHERE f.key = '{KEY}')", "jsonb_build_array(t, a, pg_temp.inv_diff(i0, pg_temp.inv()))"))
CHECKS = re.findall(r"jsonb_build_object\('([CT]_\w+)', pg_temp\.pass", BODY)

# ------------------------------------------------------------------------------------------------ mutations
N = M.NEW
e = lambda fn, old, new, what='mutation': edit(N[fn], old, new, f'{fn} {what}')
last = lambda fn: M.stmt_of(M.rd('supabase/migrations/' + _last[fn][0]), fn)
ALLOWED = 'public.ai_connections_allowed'


def gated(fn, anchor, who):
    """a function that must stay as it is, with the switch added at its start"""
    s = last(fn)
    return edit(s, anchor, f"  IF {ALLOWED}({who}) IS NOT TRUE THEN\n    RETURN public._mcp_refuse('org_off');\n  END IF;\n" + anchor, fn)


_CONN = "(SELECT c.user_id FROM public.mcp_tokens t JOIN public.mcp_connections c ON c.id = t.connection_id WHERE t.token_sha256 = sha256({}))"
_SECRET = "  IF public._mcp_secret_ok(p_secret) IS NOT TRUE THEN\n"
_BR = "          AND o.personal_owner_user_id IS NULL                                               /*ALLOW:brokerage*/\n"
_GATE = M.ENTER_GATE.split('\n', 2)[2]     # without its comment lines
_R6 = 'NOT public.member_status_is_deactivated(m.license_status)'
pred = lambda new: e('ai_connections_allowed', _R6, new)
# name -> (statements on top of the committed migration, or {'mig': text} / {'rb': text}, checks that must go red)
MUT = {
    # rule 6: the wrong predicates
    'M_pred_deactivated_counts': (e('ai_connections_allowed', M.RULE6, ''), ['C_off_free', 'C_my_two_keys', 'C_other_brokerage_off']),
    'M_pred_active_only': (pred("m.license_status = 'active'"), ['C_off_counts']),
    'M_pred_seat_only': (pred('public.member_status_holds_seat(m.license_status)'), ['C_off_counts']),
    'M_pred_suspended_only': (pred("m.license_status IS DISTINCT FROM 'suspended'"), ['C_off_free']),
    'M_pred_null_escapes': (pred("m.license_status NOT IN ('suspended', 'expired')"), ['C_off_counts']),
    'M_pred_inverted': (pred('public.member_status_is_deactivated(m.license_status)'), ['C_off_counts', 'C_off_free', 'C_off_every_tool']),
    'M_pred_deactivated_anywhere_exempts': (e('ai_connections_allowed', M.RULE6, "          AND NOT EXISTS (SELECT 1 FROM public.organization_members z WHERE z.user_id = p_user AND public.member_status_is_deactivated(z.license_status))\n"),
                                            ['C_off_counts', 'C_other_brokerage_off']),
    'M_pred_first_brokerage_only': (e('ai_connections_allowed', _BR, _BR + "          AND m.organization_id = (SELECT z.organization_id FROM public.organization_members z WHERE z.user_id = p_user ORDER BY z.organization_id LIMIT 1)\n"),
                                    ['C_off_counts|C_other_brokerage_off']),
    'M_pred_agents_only': (e('ai_connections_allowed', _BR, _BR + "          AND m.role = 'agent'\n"), ['C_off_counts', 'C_off_every_tool']),
    # the tool gate
    'M_enter_no_switch': (e('_mcp_enter', _GATE, ''), ['C_off_every_tool', 'C_off_logged_refused', 'C_off_refresh_works']),
    'M_enter_logs_org_off': (e('_mcp_enter', M.LOG_NEW, M.LOG_OLD), ['C_off_every_tool', 'C_off_logged_refused']),
    'M_enter_team_tools_only': (e('_mcp_enter', '  ELSIF public.ai', "  ELSIF p_tool IN ('list_team_brokerages', 'list_team_submissions', 'get_team_submission', 'list_missing_items', 'team_report') AND public.ai"),
                                ['C_off_every_tool', 'C_off_refresh_works']),
    'M_enter_after_counters': (edit(e('_mcp_enter', _GATE, ''), "    g.outcome := coalesce(v_b, 'busy');\n",
                                    f"    g.outcome := coalesce(v_b, 'busy');\n    IF g.outcome = 'ok' AND {ALLOWED}(g.user_id) IS NOT TRUE THEN g.outcome := 'org_off'; END IF;\n", 'after counters'), ['C_off_no_counter']),
    'M_enter_before_enabled': (edit(e('_mcp_enter', _GATE, ''), "  IF (SELECT s.enabled FROM public.mcp_settings s WHERE s.id) IS NOT TRUE THEN\n",
                                    f"  IF {ALLOWED}(g.user_id) IS NOT TRUE THEN\n    g.outcome := 'org_off';\n  ELSIF (SELECT s.enabled FROM public.mcp_settings s WHERE s.id) IS NOT TRUE THEN\n", 'before enabled'), ['C_disabled_first']),
    'M_enter_ends_connection': (e('_mcp_enter', "    g.outcome := 'org_off';\n", "    g.outcome := 'org_off';\n    DELETE FROM public.mcp_connections WHERE id = g.connection_id;\n"),
                                ['C_off_connections_untouched', 'C_on_again']),
    'M_enter_auth_uid': (e('_mcp_enter', f'{ALLOWED}(g.user_id)', f'{ALLOWED}(auth.uid())'), ['C_on_tools_work', 'C_on_again']),
    # the connect page
    'M_view_no_switch': (e('mcp_authorize_view', M.PAGE_GATE, ''), ['C_off_view']),
    'M_approve_no_switch': (e('mcp_authorize_approve', M.PAGE_GATE, ''), ['C_off_approve']),
    # gates where none belongs
    'M_refresh_gated': (gated('mcp_refresh', '  IF (octet_length(p_rt_digest) = 32 ', _CONN.format('p_rt_digest')), ['C_changes_exactly', 'C_off_refresh_works']),
    'M_check_access_gated': (gated('mcp_check_access', '  IF EXISTS (SELECT 1\n', _CONN.format('p_at_digest')), ['C_changes_exactly', 'C_off_access_same']),
    'M_write_access_gated': (gated('mcp_write_access', '  SELECT c.id INTO v_conn\n', _CONN.format('p_at_digest')), ['C_changes_exactly', 'C_off_access_same']),
    'M_exchange_gated': (gated('mcp_exchange_code', _SECRET, "(SELECT c.user_id FROM public.mcp_authorization_codes k JOIN public.mcp_connections c ON c.id = k.connection_id WHERE k.code_sha256 = sha256(p_code_digest))"),
                         ['C_changes_exactly', 'C_off_exchange_works']),
    'M_deny_gated': (gated('mcp_authorize_deny', '  UPDATE public.mcp_authorization_requests r\n', 'v_uid'), ['C_changes_exactly', 'C_off_deny_works']),
    'M_disconnect_gated': (gated('mcp_disconnect', '  DELETE FROM public.mcp_connections c\n', 'v_uid'), ['C_changes_exactly', 'C_off_disconnect_works']),
    # the setter, the getter, the reader
    'M_set_no_plan_rule': (e('set_org_ai_connections', M.SET_PLAN, ''), ['C_off_without_plan_refused', 'C_off_without_plan_writes_nothing', 'C_on_without_plan']),
    'M_set_on_needs_plan': (e('set_org_ai_connections', 'p_enabled IS FALSE AND NOT', 'NOT'), ['C_on_without_plan']),
    'M_set_no_support': (e('set_org_ai_connections', 'public._mcp_impersonating(v_uid) IS NOT FALSE', 'false'), ['C_set_support_refused', 'C_refusals_write_nothing']),
    'M_set_no_member_check': (e('set_org_ai_connections', '  IF NOT EXISTS (SELECT 1\n', '  IF false AND NOT EXISTS (SELECT 1\n'),
                              ['C_set_broker_refused', 'C_set_other_admin_refused', 'C_set_suspended_admin_refused', 'C_refusals_write_nothing']),
    'M_get_plan_always': (e('get_org_ai_connections', f"'plan_allows', {M.PLAN}", "'plan_allows', true"), ['C_get_never_set_no_plan', 'C_lost_plan_stays_off']),
    'M_get_sixth_key': (e('get_org_ai_connections', "      'ok', true,\n", "      'ok', true, 'org', p_org,\n"), ['C_get_never_set_no_plan', 'C_get_five_keys']),
    'M_get_no_support': (e('get_org_ai_connections', 'public._mcp_impersonating(v_uid) IS NOT FALSE', 'false'), ['C_get_support_refused']),
    'M_my_third_key': (e(NEWFN, "'ok', true, 'allowed'", "'ok', true, 'user', v_uid, 'allowed'"), ['C_my_two_keys']),
    'M_my_no_support': (e(NEWFN, 'public._mcp_impersonating(v_uid) IS NOT FALSE', 'false'), ['C_my_support_refused']),
    'M_my_no_signed_in': (e(NEWFN, 'IF v_uid IS NULL THEN', 'IF false THEN'), ['C_my_null_uid_refused']),
    'M_my_anon': (f'GRANT EXECUTE ON FUNCTION {M.NEWSIG} TO anon;\n', ['C_my_no_other_role']),
    'M_table_readable': ('GRANT SELECT ON TABLE public.org_ai_connection_settings TO authenticated;\n', ['C_tables_no_api_role']),
    # the pre-check and the rollback
    'M_pre_ignores_off': ({'mig': edit(M.MIGRATION, ",\n    ('no brokerage has connections off', " + M.NONE_OFF + ")\n  ) c(k, ok)\n   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
                                       f"    RAISE EXCEPTION 'MIGRATION", "\n  ) c(k, ok)\n   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n    RAISE EXCEPTION 'MIGRATION", 'pre-check')}, ['C_refuses_while_off']),
    'M_rb_off_ignored': ({'rb': edit(M.ROLLBACK, M.RB_ACK_MISSING, '  IF false THEN\n', 'ack')}, ['C_rb_refuses_while_off']),
    'M_rb_any_count': ({'rb': edit(M.ROLLBACK, M.RB_ACK_COMPARE, '  ELSIF false THEN\n', 'count')}, ['C_rb_refuses_wrong_count']),
    'M_rb_plan_ignored': ({'rb': edit(M.ROLLBACK, M.RB_PLAN, '', 'plan')}, ['C_rb_refuses_plan']),
}
_names = list(MUT)
CALLS = {'s0': ['M_enter_no_switch'], 'c1': _names[:9], 'c2': _names[10:18], 'c3': _names[18:27], 'c4': _names[27:34], 'c5': _names[34:]}
FNAME = {'s0': 'harness-4297p2-s0-structure.sql', **{f'c{i}': f'harness-4297p2-controls-{i}.sql' for i in (1, 2, 3, 4, 5)}}


def call_file(call):
    units = ['clean'] + CALLS[call]
    stmts = lambda t: H1.arr(H1.statements(t), '$m$')
    rows = [f"('mig', {stmts(M.MIGRATION)})", f"('rb', {stmts(M.ROLLBACK)})"]
    keys = {'clean': ('mig', None, 'rb')}
    for u in CALLS[call]:
        what = MUT[u][0]
        if isinstance(what, str):
            rows.append(f"('{u}', {stmts(what)})")
            keys[u] = ('mig', u, 'rb')
        else:
            (part, text), = what.items()
            rows.append(f"('{u}', {stmts(text)})")
            keys[u] = (u, None, 'rb') if part == 'mig' else ('mig', None, u)
    q = lambda k: 'NULL' if k is None else f"pg_temp.stmts('{k}')"
    unit = ("CREATE FUNCTION pg_temp.unit(mig text[], extra text[], rb text[]) RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; a jsonb; b jsonb; c jsonb; d jsonb; m0 jsonb; m1 jsonb; i0 jsonb; c0 jsonb; q0 jsonb; acc0 jsonb; applied text; t text; n0 bigint; n1 bigint;\n"
            "BEGIN\n" + BODY + "  RETURN res;\nEND $h$;\n")
    main = [f"DO $units{call}$\nDECLARE res jsonb := '{{}}'; um jsonb := '{{}}'; r jsonb; meta jsonb; t0 timestamptz;\nBEGIN",
            f"  meta := jsonb_build_object('call', '{call}', 'started', clock_timestamp(), 'migration_md5', '{M.MIG_MD5}', 'rollback_md5', '{md5(M.ROLLBACK)}');"]
    for u in units:
        main += ["  r := NULL;", "  t0 := clock_timestamp();",
                 f"  IF t0 - now() > interval '{NO_NEW_UNIT_S} seconds' THEN r := to_jsonb('NOT RUN: {NO_NEW_UNIT_S} s used'::text);", "  ELSE", "  BEGIN"]
        main += [] if u == 'clean' else [f"    RAISE NOTICE 'MUTATION APPLIED {u}';"]
        main += [f"    r := pg_temp.unit({', '.join(q(k) for k in keys[u])});", "    RAISE EXCEPTION 'undo-unit';", "  EXCEPTION WHEN OTHERS THEN",
                 "    IF SQLERRM <> 'undo-unit' THEN r := to_jsonb('ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;", "  END;", "  END IF;",
                 f"  um := um || jsonb_build_object('{u}', pg_temp.ms(t0, clock_timestamp()));", f"  res := res || jsonb_build_object('{u}', r);"]
    main += ["  meta := meta || jsonb_build_object('ended', clock_timestamp(), 'unit_ms', um, 'total_s', round(pg_temp.ms(now(), clock_timestamp()) / 1000, 3));",
             f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'units', res)::text;", f"END\n$units{call}$;\n"]
    return (HEAD + f"-- BACKLOG-4297 phase 2, call {call} (send order {', '.join(CALLS)}; stop unless s0 is OK).\n-- Units: {', '.join(units)}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/gen.py judge <saved answers> [s0]\n"
            + HELPERS + "CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\nINSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n"
            + FIXTURES + unit + '\n'.join(main))


def files():
    return {f'{REL}/{FNAME[c]}': call_file(c) for c in CALLS}
