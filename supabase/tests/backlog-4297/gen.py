#!/usr/bin/env python3
"""BACKLOG-4297 P1: migration 20270101100000 "AI app connections switch" (the master switch foundation) and its
rolled-back controls. ADDS objects only: no existing function, policy or table is changed.

Writes (python3 -I gen.py):
  supabase/migrations/20270101100000_backlog_4297_ai_connections_switch.sql   the migration
  supabase/tests/backlog-4297/apply-20270101100000.sql                        the migration text unchanged, then its ledger row
  supabase/tests/backlog-4297/rollback-20270101100000.sql                     keeps every row in two holding tables, drops what
                                                                              the migration added, deletes the ledger row
                                                                              (a brokerage off: only with their exact number)
  supabase/tests/backlog-4297/postcheck-20270101100000.sql                    read-only, one row, after the apply commits
  supabase/tests/backlog-4297/harness-4297-s0-structure.sql                   staged rolled-back calls:
  supabase/tests/backlog-4297/harness-4297-controls-1.sql                     s0 first (every mechanism once: the clean
  supabase/tests/backlog-4297/harness-4297-controls-2.sql                     unit and one mutation), then c1, c2, c3
  supabase/tests/backlog-4297/harness-4297-controls-3.sql

What the migration adds:
  - public.org_ai_connection_settings: one row per brokerage, connections_enabled (default true), updated_by,
    updated_at. A brokerage with no row is ON. RLS on, no policy, no privilege for PUBLIC, anon, authenticated or
    service_role (TRUNCATE included).
  - public.org_ai_connection_settings_audit: one row per successful change (before, after, who, when). Same privileges.
  - public.ai_connections_allowed(p_user uuid) -> boolean. SECURITY INVOKER, no API role may execute it (its callers
    will be the SECURITY DEFINER connection functions, owner postgres, in a later migration). True unless the person
    belongs to at least one brokerage (organizations.personal_owner_user_id IS NULL) whose row says off; any
    membership row counts, whatever its role or license status. NULL person: false. It reads its argument only,
    never auth.uid() (tool calls arrive with no signed-in user).
  - public.set_org_ai_connections(p_org uuid, p_enabled boolean) -> jsonb. SECURITY DEFINER, EXECUTE authenticated
    only. Refuses: not signed in; a support session (_mcp_impersonating); missing input; anyone who is not an active
    'admin' or 'it_admin' member of that brokerage; a personal organization. On success one row written and one audit row.
  - public.get_org_ai_connections(p_org uuid) -> jsonb. SECURITY DEFINER, EXECUTE authenticated only, the setter's
    refusals in the setter's order (the member check byte for byte). connections_enabled is true when no row exists.

  python3 -I gen.py                         write the files
  python3 -I gen.py check                   regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen.py bodies                  every body md5
  python3 -I gen.py footprint               what the harness calls write, for the send note
  python3 -I gen.py judge <answers> [s0]    verdict on the saved answers (all calls, or s0 alone)
  python3 -I gen.py selftest [--control-green-ok]   planted answers, every mutation proven to apply, every static rule
                                                    red on a plant (--control-green-ok: the negative control, exits 1)
"""
import hashlib
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4297'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"

V = '20270101100000'
NAME = 'backlog_4297_ai_connections_switch'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
RANGE_END = '20270101190000'   # the claimed range (247 row 326a001d): a later 4297 version blocks the rollback


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# BACKLOG-4276 T1's harness helpers and fixtures (already-sent call shape), reused; pinned so a change there stops here
H1 = _load('harness_t1_4297', os.path.join(HERE, '..', 'backlog-4276', 'harness_t1.py'))
H1_HELPERS_MD5 = 'dc24ae38808f1c366102aa27bd12e5e8'
H1_FIXTURES_MD5 = '5de016ad0f57c8548f2ec7aeb52c6ac6'


def once(hay, needle, what):
    n = hay.count(needle)
    if n != 1:
        raise SystemExit(f'{what}: the anchor matches {n} times, not once: STOP')
    return hay.index(needle)


def edit(text, old, new, what):
    once(text, old, what)
    return text.replace(old, new)


def prosrc(stmt, dollar='$fn$'):
    a = stmt.index(dollar) + len(dollar)
    b = stmt.rindex(dollar)
    return stmt[a:b]


# ------------------------------------------------------------------------------------------------ dependencies
M_OAUTH = 'supabase/migrations/20261112170000_backlog_4238_mcp_oauth_server.sql'
DEP_PINS = {'public._mcp_impersonating(uuid)': '4acea2daf391be7e3d2e5d7cca11c069'}
_t = rd(M_OAUTH)
_i = _t.rindex('CREATE OR REPLACE FUNCTION public._mcp_impersonating(')
assert md5(prosrc(_t[_i:_t.index('\n$fn$;\n', _i) + 7])) == DEP_PINS['public._mcp_impersonating(uuid)'], 'impersonating pin'
for _f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
    if '20261112170000' < _f[:14] and _f[:14] != V:
        assert 'FUNCTION public._mcp_impersonating(' not in rd('supabase/migrations/' + _f), (_f, 'a later migration writes _mcp_impersonating')

T_SET = 'public.org_ai_connection_settings'
T_AUD = 'public.org_ai_connection_settings_audit'
SIG_ALLOW = 'public.ai_connections_allowed(uuid)'
SIG_SET = 'public.set_org_ai_connections(uuid,boolean)'
SIG_GET = 'public.get_org_ai_connections(uuid)'
NEW_FUNCS = ['ai_connections_allowed', 'set_org_ai_connections', 'get_org_ai_connections']
NEW_TABLES = ['org_ai_connection_settings', 'org_ai_connection_settings_audit']

# ------------------------------------------------------------------------------------------------ the statements
TABLES = f"""CREATE TABLE {T_SET} (
  organization_id     uuid PRIMARY KEY REFERENCES public.organizations(id) ON DELETE CASCADE,
  connections_enabled boolean NOT NULL DEFAULT true,
  updated_by          uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
  updated_at          timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE {T_SET} ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {T_SET} FROM PUBLIC, anon, authenticated, service_role;

CREATE TABLE {T_AUD} (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE CASCADE,
  changed_by      uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
  enabled_before  boolean NULL,
  enabled_after   boolean NOT NULL,
  changed_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX org_ai_connection_settings_audit_org_idx ON {T_AUD} (organization_id, changed_at);
ALTER TABLE {T_AUD} ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {T_AUD} FROM PUBLIC, anon, authenticated, service_role;
"""

ALLOW_SELECT = ("  SELECT p_user IS NOT NULL                                                                   /*ALLOW:person*/\n"
                "     AND NOT EXISTS (\n"
                "       SELECT 1\n"
                "         FROM public.organization_members m\n"
                "         JOIN public.organizations o ON o.id = m.organization_id\n"
                "         JOIN public.org_ai_connection_settings s ON s.organization_id = m.organization_id      /*ALLOW:row*/\n"
                "        WHERE m.user_id = p_user                                                             /*ALLOW:member*/\n"
                "          AND o.personal_owner_user_id IS NULL                                               /*ALLOW:brokerage*/\n"
                "          AND s.connections_enabled IS FALSE)                                                /*ALLOW:off*/\n")
ALLOW = ("CREATE OR REPLACE FUNCTION public.ai_connections_allowed(p_user uuid)\n"
         "RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $fn$\n"
         + ALLOW_SELECT +
         "$fn$;\n"
         "REVOKE ALL ON FUNCTION public.ai_connections_allowed(uuid) FROM PUBLIC, anon, authenticated, service_role;\n")

GUARD_SIGNED_IN = ("  IF v_uid IS NULL THEN\n"
                   "    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');                             /*SET:signed_in*/\n"
                   "  END IF;\n")
GUARD_SUPPORT = ("  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                         /*SET:support*/\n"
                 "    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');\n"
                 "  END IF;\n")
MEMBER_CHECK = ("  IF NOT EXISTS (SELECT 1\n"
                "                   FROM public.organization_members m\n"
                "                   JOIN public.organizations o ON o.id = m.organization_id\n"
                "                  WHERE m.organization_id = p_org                                                /*SET:org*/\n"
                "                    AND m.user_id = v_uid                                                        /*SET:caller*/\n"
                "                    AND m.role IN ('admin', 'it_admin')                                          /*SET:role*/\n"
                "                    AND m.license_status = 'active'                                              /*SET:active*/\n"
                "                    AND o.personal_owner_user_id IS NULL) THEN                                   /*SET:brokerage*/\n"
                "    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');\n"
                "  END IF;\n")

SETTER = ("CREATE OR REPLACE FUNCTION public.set_org_ai_connections(p_org uuid, p_enabled boolean)\n"
          "RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$\n"
          "DECLARE\n"
          "  v_uid uuid := auth.uid();\n"
          "  v_old boolean;\n"
          "  v_created boolean;\n"
          "BEGIN\n"
          + GUARD_SIGNED_IN + GUARD_SUPPORT +
          "  IF p_org IS NULL OR p_enabled IS NULL THEN\n"
          "    RETURN jsonb_build_object('ok', false, 'error', 'invalid_input');\n"
          "  END IF;\n"
          + MEMBER_CHECK +
          "  -- create the row, or wait for a concurrent call that is creating it; enabled_before is NULL only for the call that\n"
          "  -- created the row (never set before: on). Otherwise read the row under a row lock, then change it.\n"
          "  INSERT INTO public.org_ai_connection_settings (organization_id, connections_enabled, updated_by, updated_at)\n"
          "  VALUES (p_org, p_enabled, v_uid, now())\n"
          "  ON CONFLICT (organization_id) DO NOTHING                                                       /*SET:create*/\n"
          "  RETURNING true INTO v_created;\n"
          "  IF v_created IS NULL THEN\n"
          "    SELECT s.connections_enabled INTO v_old FROM public.org_ai_connection_settings s WHERE s.organization_id = p_org FOR UPDATE;   /*SET:lock*/\n"
          "    UPDATE public.org_ai_connection_settings s\n"
          "       SET connections_enabled = p_enabled, updated_by = v_uid, updated_at = now()\n"
          "     WHERE s.organization_id = p_org;\n"
          "  END IF;\n"
          "  INSERT INTO public.org_ai_connection_settings_audit (organization_id, changed_by, enabled_before, enabled_after)\n"
          "  VALUES (p_org, v_uid, v_old, p_enabled);                                                       /*SET:audit*/\n"
          "  RETURN jsonb_build_object('ok', true, 'connections_enabled', p_enabled);\n"
          "END\n"
          "$fn$;\n"
          "REVOKE ALL ON FUNCTION public.set_org_ai_connections(uuid, boolean) FROM PUBLIC, anon, authenticated, service_role;\n"
          "GRANT EXECUTE ON FUNCTION public.set_org_ai_connections(uuid, boolean) TO authenticated;\n")

GET_DEFAULT = "      'connections_enabled', coalesce(v_on, true),                                                 /*GET:default*/\n"
GETTER = ("CREATE OR REPLACE FUNCTION public.get_org_ai_connections(p_org uuid)\n"
          "RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $fn$\n"
          "DECLARE\n"
          "  v_uid uuid := auth.uid();\n"
          "  v_on boolean;\n"
          "  v_by uuid;\n"
          "  v_at timestamptz;\n"
          "BEGIN\n"
          + GUARD_SIGNED_IN + GUARD_SUPPORT +
          "  IF p_org IS NULL THEN\n"
          "    RETURN jsonb_build_object('ok', false, 'error', 'invalid_input');\n"
          "  END IF;\n"
          "  -- the setter's member check, byte for byte\n"
          + MEMBER_CHECK +
          "  SELECT s.connections_enabled, s.updated_by, s.updated_at INTO v_on, v_by, v_at\n"
          "    FROM public.org_ai_connection_settings s WHERE s.organization_id = p_org;                      /*GET:row*/\n"
          "  RETURN jsonb_build_object(\n"
          "      'ok', true,\n"
          + GET_DEFAULT +
          "      'updated_by', v_by,\n"
          "      'updated_at', v_at);\n"
          "END\n"
          "$fn$;\n"
          "REVOKE ALL ON FUNCTION public.get_org_ai_connections(uuid) FROM PUBLIC, anon, authenticated, service_role;\n"
          "GRANT EXECUTE ON FUNCTION public.get_org_ai_connections(uuid) TO authenticated;\n")
GET_KEYS = 'connections_enabled,ok,updated_at,updated_by'

STMTS = {'ai_connections_allowed': ALLOW, 'set_org_ai_connections': SETTER, 'get_org_ai_connections': GETTER}
SIGS = {'ai_connections_allowed': SIG_ALLOW, 'set_org_ai_connections': SIG_SET, 'get_org_ai_connections': SIG_GET}
POST_PINS = {fn: md5(prosrc(s)) for fn, s in STMTS.items()}
# secdef, volatility, the roles that may execute
MODES = {'ai_connections_allowed': (False, 's', ()), 'set_org_ai_connections': (True, 'v', ('authenticated',)),
         'get_org_ai_connections': (True, 's', ('authenticated',))}


def pins_values(d):
    return ',\n'.join(f"      ({lit(sig)}, {lit(v)})" for sig, v in d.items())


HEADER = f"""-- ============================================================================
-- Migration {V}: the brokerage switch for AI app connections, foundation (BACKLOG-4297 P1)
-- (generated by {REL}/gen.py; do not hand-edit: `python3 -I {REL}/gen.py check`)
--
-- ADDS objects only. No existing function, policy or table is changed; nothing calls the new predicate yet, so no
-- connection path behaves differently after this migration (wiring is a later migration, designed on the tracker).
-- New tables (RLS on, no policy, no privilege for PUBLIC, anon, authenticated or service_role, TRUNCATE included;
--   only the functions below read or write them):
--   org_ai_connection_settings        one row per brokerage: connections_enabled (default true), updated_by, updated_at.
--                                     No row = on.
--   org_ai_connection_settings_audit  one row per successful call of set_org_ai_connections (before, after, who, when)
-- New functions:
--   ai_connections_allowed(p_user)        SECURITY INVOKER, no API role. False for a NULL person; otherwise true unless
--     the person has a membership row (any role, any license status) in a brokerage (personal_owner_user_id IS NULL)
--     whose row says off. Off in any one brokerage wins. Reads its argument only, never auth.uid().
--   set_org_ai_connections(p_org, p_enabled)  SECURITY DEFINER, EXECUTE authenticated only. Refused: not signed in; a
--     support session (_mcp_impersonating); missing input; anyone who is not an active 'admin' or 'it_admin' member of
--     p_org, a brokerage. On success: the row and one audit row; on any refusal: nothing.
--   get_org_ai_connections(p_org)            SECURITY DEFINER, EXECUTE authenticated only. The setter's refusals, in its
--     order. Keys: ok, connections_enabled (true when no row), updated_by, updated_at.
-- Locks: lock_timeout 3s; new objects only (no lock on an existing table beyond the foreign keys' SHARE ROW EXCLUSIVE on
--   public.organizations and auth.users while the CREATE TABLE statements run).
-- Rollback: {REL}/rollback-{V}.sql (refuses while a brokerage is off, while another public function names the predicate
--   or the tables, or while a later BACKLOG-4297 version is in the ledger).
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

PRE = f"""DO $pre4297p1$
DECLARE bad text[] := '{{}}'; v text; r record;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN
    bad := bad || 'ledger {V} already present'::text;
  END IF;
  FOR r IN SELECT * FROM (VALUES
{pins_values(DEP_PINS)}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  IF pg_catalog.to_regclass('{T_SET}') IS NOT NULL OR pg_catalog.to_regclass('{T_AUD}') IS NOT NULL
     OR EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace
                 AND p.proname IN ('ai_connections_allowed', 'set_org_ai_connections', 'get_org_ai_connections')) THEN
    bad := bad || 'an object of {V} already exists'::text;
  END IF;
  IF pg_catalog.to_regclass('public.organization_members') IS NULL OR pg_catalog.to_regclass('public.organizations') IS NULL THEN
    bad := bad || 'organization_members or organizations missing'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4297p1$;
"""


def fn_rows(pins):
    rows = []
    for fn, sig in SIGS.items():
        secdef, vol, roles = MODES[fn]
        rows.append(f"    ('{fn} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)})) IS NOT DISTINCT FROM {lit(pins[fn])})")
        rows.append(f"    ('{fn} owner mode config', (SELECT p.prosecdef = {str(secdef).lower()} AND p.provolatile = '{vol}' AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres'"
                    f" AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)})) IS TRUE)")
        for role in ('public', 'anon', 'authenticated', 'service_role'):
            want = 'true' if role in roles else 'false'
            rows.append(f"    ('{fn} execute {role}', has_function_privilege({lit(role)}, pg_catalog.to_regprocedure({lit(sig)}), 'EXECUTE') = {want})")
    return rows


def table_rows():
    rows = []
    for t in (T_SET, T_AUD):
        short = t.split('.')[1]
        for role in ('anon', 'authenticated', 'service_role'):
            rows.append(f"    ('{short} no privilege {role}', NOT has_table_privilege({lit(role)}, {lit(t)}, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'))")
        rows.append(f"    ('{short} no privilege public', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c, aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a"
                    f" WHERE c.oid = {lit(t)}::regclass AND a.grantee = 0))")
        rows.append(f"    ('{short} row security', (SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = {lit(t)}::regclass) IS TRUE)")
        rows.append(f"    ('{short} no policy', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid = {lit(t)}::regclass))")
    rows.append("    ('connections_enabled default true', (SELECT pg_catalog.pg_get_expr(d.adbin, d.adrelid) FROM pg_catalog.pg_attrdef d"
                " JOIN pg_catalog.pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum"
                f" WHERE d.adrelid = {lit(T_SET)}::regclass AND a.attname = 'connections_enabled') = 'true')")
    rows.append(f"    ('_mcp_impersonating unchanged', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_impersonating(uuid)')) IS NOT DISTINCT FROM {lit(DEP_PINS['public._mcp_impersonating(uuid)'])})")
    return rows


POST = f"""DO $post4297p1$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(',' + chr(10)).join(fn_rows(POST_PINS) + table_rows())}
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4297p1$;
"""

MIGRATION = (HEADER + '\n' + PRE + '\n'
             + '-- ============================================================================ new: tables\n' + TABLES + '\n'
             + '-- ============================================================================ new: the predicate (no API role)\n' + ALLOW + '\n'
             + '-- ============================================================================ new: the switch\n'
             + '-- Intended caller: a signed-in brokerage admin or IT admin (broker portal). Every check is inside.\n' + SETTER + '\n'
             + '-- ============================================================================ new: the switch, read side\n'
             + '-- Intended caller: the same people (settings page). Every check is inside.\n' + GETTER + '\n'
             + '-- ============================================================================ post-check\n' + POST)
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4297p1\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row and the objects are present).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
HOLD_SET = 'public._rollback_4297_ai_connection_settings'
HOLD_AUD = 'public._rollback_4297_ai_connection_settings_audit'
ACK = 'keepr.rollback_4297_ack_off_count'
# the order in which the setter, the reader and the predicate reach them: organizations before the switch tables, so none of
# them can hold one lock the rollback needs while it waits for another (SR 08249884)
RB_LOCK = f"LOCK TABLE public.organizations, auth.users, {T_SET}, {T_AUD} IN ACCESS EXCLUSIVE MODE;\n"
RB_ACK_MISSING = "  IF v_off > 0 AND v_ack IS NULL THEN                                                            /*RB:ack_missing*/\n"
RB_ACK_COMPARE = "  ELSIF v_ack IS NOT NULL AND v_ack IS DISTINCT FROM v_off::text THEN                            /*RB:ack_compare*/\n"
RB_OFF = ("  v_off := (SELECT count(*) FROM public.org_ai_connection_settings s WHERE s.connections_enabled IS FALSE);\n"
          f"  v_ack := nullif(pg_catalog.current_setting('{ACK}', true), '');\n"
          + RB_ACK_MISSING +
          f"    bad := bad || format('%s brokerage(s) off, none acknowledged: this would allow AI app connections for them again; {ACK} not set', v_off);\n"
          + RB_ACK_COMPARE +
          "    bad := bad || format('acknowledged %s brokerage(s) off, found %s', v_ack, v_off);\n"
          "  END IF;\n")
RB_PRE = f"""DO $pre4297p1rb$
DECLARE bad text[] := '{{}}'; v text; r record; v_off bigint; v_ack text;
BEGIN
  FOR r IN SELECT * FROM (VALUES
{pins_values({SIGS[fn]: POST_PINS[fn] for fn in SIGS})}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}' AND m.version <= '{RANGE_END}') THEN
    bad := bad || 'a later BACKLOG-4297 version is in the ledger: roll it back first'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_proc p
              WHERE p.pronamespace = 'public'::regnamespace
                AND p.proname NOT IN ('ai_connections_allowed', 'set_org_ai_connections', 'get_org_ai_connections')
                AND p.prosrc ~ '(ai_connections_allowed|org_ai_connection_settings)') THEN                /*RB:callers*/
    bad := bad || ('another function names the predicate or the tables: ' || (SELECT string_agg(p.oid::regprocedure::text, ', ')
                   FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace
                    AND p.proname NOT IN ('ai_connections_allowed', 'set_org_ai_connections', 'get_org_ai_connections')
                    AND p.prosrc ~ '(ai_connections_allowed|org_ai_connection_settings)'));
  END IF;
{RB_OFF}  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4297p1rb$;
"""
RB_HOLD = (f"CREATE TABLE IF NOT EXISTS {HOLD_SET} (\n"
           "  rolled_back_at timestamptz NOT NULL, organization_id uuid NOT NULL, connections_enabled boolean NOT NULL, updated_by uuid NULL, updated_at timestamptz NOT NULL\n"
           ");\n"
           f"CREATE TABLE IF NOT EXISTS {HOLD_AUD} (\n"
           "  rolled_back_at timestamptz NOT NULL, id uuid NOT NULL, organization_id uuid NOT NULL, changed_by uuid NULL, enabled_before boolean NULL,\n"
           "  enabled_after boolean NOT NULL, changed_at timestamptz NOT NULL\n"
           ");\n"
           + ''.join(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;\nREVOKE ALL ON TABLE {t} FROM PUBLIC, anon, authenticated, service_role;\n" for t in (HOLD_SET, HOLD_AUD)))


def _cols_guard(src, cols):
    """a column of src that the copy does not name would be lost without a word"""
    return ("  IF (SELECT string_agg(a.attname::text, ', ' ORDER BY a.attname::text COLLATE \"C\") FROM pg_catalog.pg_attribute a\n"
            f"       WHERE a.attrelid = '{src}'::regclass AND a.attnum > 0 AND NOT a.attisdropped) IS DISTINCT FROM '{', '.join(sorted(cols.split(', ')))}' THEN\n"
            f"    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: {src} has other columns than the copy keeps';\n"
            "  END IF;\n")


def _copy(hold, src, cols):
    return (_cols_guard(src, cols)
            + f"  INSERT INTO {hold} (rolled_back_at, {cols})\n"
            f"  SELECT now(), {cols} FROM {src};\n"
            "  GET DIAGNOSTICS n = ROW_COUNT;\n"
            f"  IF n IS DISTINCT FROM (SELECT count(*) FROM {src}) THEN\n"
            f"    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: % of the rows of {src} copied', n;\n"
            "  END IF;\n")


RB_COPY_BODY = (_copy(HOLD_SET, T_SET, 'organization_id, connections_enabled, updated_by, updated_at')
                + _copy(HOLD_AUD, T_AUD, 'id, organization_id, changed_by, enabled_before, enabled_after, changed_at'))
RB_COPY = "DO $copy4297p1rb$\nDECLARE n bigint;\nBEGIN\n" + RB_COPY_BODY + "END\n$copy4297p1rb$;\n"
RB_DROP = ("DROP FUNCTION public.get_org_ai_connections(uuid);                                             /*RB:drop*/\n"
           "DROP FUNCTION public.set_org_ai_connections(uuid, boolean);\n"
           "DROP FUNCTION public.ai_connections_allowed(uuid);\n"
           "DROP TABLE public.org_ai_connection_settings_audit;\n"
           "DROP TABLE public.org_ai_connection_settings;\n")
ALL_PRIVS = 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'


def hold_rows():
    rows = []
    for t in (HOLD_SET, HOLD_AUD):
        short = t.split('.')[1]
        rows += [f"    ('{short} no privilege {role}', NOT has_table_privilege({lit(role)}, {lit(t)}, '{ALL_PRIVS}'))" for role in ('anon', 'authenticated', 'service_role')]
        rows.append(f"    ('{short} no privilege public', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c, aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a"
                    f" WHERE c.oid = {lit(t)}::regclass AND a.grantee = 0))")
        rows.append(f"    ('{short} owner, row security, no policy', (SELECT c.relrowsecurity AND pg_catalog.pg_get_userbyid(c.relowner) = 'postgres'"
                    f" AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid = c.oid) FROM pg_catalog.pg_class c WHERE c.oid = {lit(t)}::regclass) IS TRUE)")
    return rows


RB_POST = f"""DO $post4297p1rb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    ('functions gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace
                                    AND p.proname IN ('ai_connections_allowed', 'set_org_ai_connections', 'get_org_ai_connections'))),
    ('tables gone', pg_catalog.to_regclass('{T_SET}') IS NULL AND pg_catalog.to_regclass('{T_AUD}') IS NULL),
    ('_mcp_impersonating unchanged', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_impersonating(uuid)')) IS NOT DISTINCT FROM {lit(DEP_PINS['public._mcp_impersonating(uuid)'])}),
    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}')),
{(',' + chr(10)).join(hold_rows())}
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;
  END IF;
END
$post4297p1rb$;
"""
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: copies every row of the two tables into {HOLD_SET} and\n"
            f"-- {HOLD_AUD} (created if missing, appended to otherwise; owner only), drops the three functions and\n"
            "-- the two tables, deletes the ledger row. From then on AI app connections are allowed again for a brokerage that was off.\n"
            "-- Takes ACCESS EXCLUSIVE on organizations, auth.users and both tables first, so no switch can change between the check and\n"
            "-- the drop, and no call can hold organizations while it waits for them. Sign-ins and reads of both wait until COMMIT.\n"
            "-- Pre-check, else nothing changes: the functions are the ones this migration wrote; no later BACKLOG-4297 version\n"
            "-- in the ledger; no other public function names the predicate or the tables; no brokerage has the switch off, or their\n"
            "-- exact number is acknowledged. To acknowledge (the owner's decision, see the README), send this line before the file,\n"
            f"-- in the same call, <n> being the number of brokerages off:  SET LOCAL {ACK} = '<n>';\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_LOCK + RB_PRE + '\n' + RB_HOLD + RB_COPY + '\n' + RB_DROP
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)

# ------------------------------------------------------------------------------------------------ read-only post-check
# Run after the apply commits: the migration's own post-check rows, the exact grants (any grantee), columns, constraints and
# indexes of the two tables, the default-on rule and the ledger row. ../backlog-4263-prod/postcheck-<V>.sql covers the new
# objects too, but not the _mcp_impersonating pin or the column default, and only reports a grant to an unexpected role.
PC_P = f'{REL}/postcheck-{V}.sql'
cls = lambda t: f'pg_catalog.to_regclass({lit(t)})'
fnproc = lambda sig: f'pg_catalog.to_regprocedure({lit(sig)})'
NOBODY = '00000000-0000-0000-0000-000000000000'


def null_safe(row):
    """a migration post-check row with a missing table read as a failed check, not as an error that ends the query"""
    row = re.sub(r"'(public\.[a-z_]+)'::regclass", lambda m: cls(m.group(1)), row)
    return re.sub(r"(has_table_privilege\('\w+', )'(public\.[a-z_]+)'", lambda m: f'{m.group(1)}{cls(m.group(2))}::oid', row)


def exact_grants(oid, cat, acl, own, kind, want):
    """the grants beside the owner's are exactly `want` (role:privilege); a NULL acl counts as its built-in default"""
    return (f"{oid} IS NOT NULL AND (SELECT coalesce(array_agg(g.x ORDER BY g.x COLLATE \"C\"), ARRAY[]::text[]) FROM (SELECT (CASE WHEN a.grantee = 0 THEN 'PUBLIC'"
            f" ELSE pg_catalog.pg_get_userbyid(a.grantee)::text END) || ':' || a.privilege_type AS x FROM pg_catalog.{cat} o"
            f" CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(o.{acl}, pg_catalog.acldefault('{kind}', o.{own}))) a"
            f" WHERE o.oid = {oid} AND a.grantee <> o.{own}) g) = ARRAY[{', '.join(lit(w) for w in sorted(want))}]::text[]")


fn_grants_row = lambda fn, want: f"    ('{fn} exact grants', {exact_grants(fnproc(SIGS[fn]), 'pg_proc', 'proacl', 'proowner', 'f', want)})"
tab_grants_row = lambda t, want: f"    ('{t} exact grants', {exact_grants(cls('public.' + t), 'pg_class', 'relacl', 'relowner', 'r', want)})"
owner_row = lambda t: (f"    ('{t} owner, RLS on, not forced', (SELECT c.relrowsecurity AND NOT c.relforcerowsecurity AND pg_catalog.pg_get_userbyid(c.relowner) = 'postgres'"
                       f" FROM pg_catalog.pg_class c WHERE c.oid = {cls('public.' + t)}) IS TRUE)")
columns_row = lambda t, want: (
    f"    ('{t} columns', (SELECT string_agg(a.attname::text || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod) || CASE WHEN a.attnotnull THEN ' not null' ELSE '' END"
    " || coalesce(' default ' || pg_catalog.pg_get_expr(d.adbin, d.adrelid), ''), ', ' ORDER BY a.attnum) FROM pg_catalog.pg_attribute a"
    " LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum"
    f" WHERE a.attrelid = {cls('public.' + t)} AND a.attnum > 0 AND NOT a.attisdropped) IS NOT DISTINCT FROM {lit(want)})")
constraints_row = lambda t, want: (
    f"    ('{t} constraints', (SELECT string_agg(k.conname::text || ' (' || (SELECT string_agg(a.attname::text, '+' ORDER BY a.attnum) FROM pg_catalog.pg_attribute a"
    " WHERE a.attrelid = k.conrelid AND a.attnum = ANY (k.conkey)) || ')' || CASE WHEN k.contype = 'f' THEN ' to ' || (SELECT n.nspname::text || '.' || c.relname::text"
    " FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE c.oid = k.confrelid) || ' on delete ' || k.confdeltype::text ELSE '' END"
    " || CASE WHEN k.convalidated THEN '' ELSE ' NOT VALID' END, ', ' ORDER BY k.conname::text COLLATE \"C\") FROM pg_catalog.pg_constraint k"
    f" WHERE k.conrelid = {cls('public.' + t)} AND k.contype IN ('p', 'u', 'c', 'f', 'x')) IS NOT DISTINCT FROM {lit(want)})")
indexes_row = lambda t, want: (
    f"    ('{t} indexes', (SELECT string_agg(i.relname::text || CASE WHEN x.indisunique THEN ' unique' ELSE '' END || ' (' || (SELECT string_agg(pg_catalog.pg_get_indexdef(x.indexrelid, n, true), '+' ORDER BY n)"
    " FROM pg_catalog.generate_series(1, x.indnkeyatts::integer) n) || ')' || CASE WHEN x.indisvalid THEN '' ELSE ' INVALID' END, ', ' ORDER BY i.relname::text COLLATE \"C\")"
    " FROM pg_catalog.pg_index x JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid"
    f" WHERE x.indrelid = {cls('public.' + t)}) IS NOT DISTINCT FROM {lit(want)})")
# the predicate is one SELECT (STABLE, SECURITY INVOKER, reads only): calling it changes nothing
DEFAULT_ROWS = [f"    ('default on: a person in no brokerage is allowed', public.ai_connections_allowed('{NOBODY}'::uuid) IS TRUE)",
                "    ('default on: no person is not allowed', public.ai_connections_allowed(NULL::uuid) IS FALSE)"]
LEDGER_ROW = f"    ('ledger {V} present', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))"
PC_TABLES = {
    'org_ai_connection_settings': (
        'organization_id uuid not null, connections_enabled boolean not null default true, updated_by uuid, updated_at timestamp with time zone not null default now()',
        'org_ai_connection_settings_organization_id_fkey (organization_id) to public.organizations on delete c, org_ai_connection_settings_pkey (organization_id),'
        ' org_ai_connection_settings_updated_by_fkey (updated_by) to auth.users on delete n',
        'org_ai_connection_settings_pkey unique (organization_id)'),
    'org_ai_connection_settings_audit': (
        'id uuid not null default gen_random_uuid(), organization_id uuid not null, changed_by uuid, enabled_before boolean, enabled_after boolean not null,'
        ' changed_at timestamp with time zone not null default now()',
        'org_ai_connection_settings_audit_changed_by_fkey (changed_by) to auth.users on delete n,'
        ' org_ai_connection_settings_audit_organization_id_fkey (organization_id) to public.organizations on delete c, org_ai_connection_settings_audit_pkey (id)',
        'org_ai_connection_settings_audit_org_idx (organization_id+changed_at), org_ai_connection_settings_audit_pkey unique (id)')}
PC_FN_GRANTS = {'ai_connections_allowed': [], 'set_org_ai_connections': ['authenticated:EXECUTE'], 'get_org_ai_connections': ['authenticated:EXECUTE']}
PC_TABLE_GRANTS = {'org_ai_connection_settings': [], 'org_ai_connection_settings_audit': []}
POSTCHECK = (f"-- postcheck-{V}.sql (generated by {REL}/gen.py; do not hand-edit). Read-only; run after apply-{V}.sql commits.\n"
             "-- One row. Pass: all_ok = true and failed = {}. An error instead of a row (a function is missing) is a failure too.\n"
             "SELECT bool_and(c.ok IS TRUE) AS all_ok,\n  count(*) AS checks,\n"
             "  coalesce(array_agg(c.k ORDER BY c.k) FILTER (WHERE c.ok IS NOT TRUE), ARRAY[]::text[]) AS failed\n"
             "FROM (VALUES\n"
             + ',\n'.join([null_safe(x) for x in fn_rows(POST_PINS) + table_rows()]
                          + [fn_grants_row(fn, g) for fn, g in PC_FN_GRANTS.items()]
                          + [x for t, (c, k, i) in PC_TABLES.items()
                             for x in (owner_row(t), tab_grants_row(t, PC_TABLE_GRANTS[t]), columns_row(t, c), constraints_row(t, k), indexes_row(t, i))]
                          + DEFAULT_ROWS + [LEDGER_ROW])
             + "\n) c(k, ok);\n")

# every function the post-check may call: catalog readers and the predicate
PC_CALLS = {'md5', 'count', 'bool_and', 'array_agg', 'string_agg', 'coalesce', 'has_function_privilege', 'has_table_privilege', 'aclexplode', 'acldefault',
            'to_regclass', 'to_regprocedure', 'pg_get_userbyid', 'pg_get_expr', 'pg_get_indexdef', 'format_type', 'generate_series', 'ai_connections_allowed'}
_SQL_WORDS = {'values', 'select', 'exists', 'in', 'any', 'from', 'and', 'filter', 'as', 'c', 'where', 'then', 'not'}


def table_shape(mig, t):
    """(columns, constraints, indexes) of table t as the post-check words them, read from the migration's CREATE statements"""
    typ = {'timestamptz': 'timestamp with time zone'}
    cols, cons, idx = [], [], []
    for line in re.search(r'CREATE TABLE public\.' + t + r' \(\n(.*?)\n\);', mig, re.S).group(1).split('\n'):
        m = re.fullmatch(r'\s+(\w+)\s+(\w+)(.*?),?', line)
        name, ty, rest = m.groups()
        d = re.search(r'DEFAULT (\S+)', rest)
        cols.append(f"{name} {typ.get(ty, ty)}{' not null' if 'NOT NULL' in rest or 'PRIMARY KEY' in rest else ''}{' default ' + d.group(1) if d else ''}")
        if 'PRIMARY KEY' in rest:
            cons.append(f'{t}_pkey ({name})')
            idx.append(f'{t}_pkey unique ({name})')
        f = re.search(r'REFERENCES (\w+\.\w+)\(id\) ON DELETE (CASCADE|SET NULL)', rest)
        if f:
            cons.append(f"{t}_{name}_fkey ({name}) to {f.group(1)} on delete {'c' if f.group(2) == 'CASCADE' else 'n'}")
        elif 'REFERENCES' in rest or 'CHECK' in rest or 'UNIQUE' in rest:
            raise SystemExit(f'{t}.{name}: a constraint this reader does not know: STOP')
    idx += [f"{n} ({c.replace(', ', '+')})" for n, c in re.findall(r'CREATE INDEX (\w+) ON public\.' + t + r' \(([^)]*)\);', mig)]
    return tuple(', '.join(sorted(x) if x is not cols else x) for x in (cols, cons, idx))


def postcheck_problems(pc, mig):
    """the read-only file against the migration text: its own post-check rows, its GRANT lines, its CREATE statements"""
    bad = []
    code = '\n'.join(l for l in pc.split('\n') if not l.startswith('--'))
    bare = re.sub(r"'(?:[^']|'')*'", "''", code)
    if not code.startswith('SELECT ') or bare.count(';') != 1 or not bare.endswith(';\n'):
        bad.append('postcheck: not one SELECT statement')
    if re.search(r'(?i)\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|CREATE|ALTER|DROP|GRANT|REVOKE|DO|SET|CALL|LOCK|COPY|INTO|EXECUTE|SHARE)\b', bare):
        bad.append('postcheck: not read-only')
    calls = {m.lower() for m in re.findall(r'(\w+)\s*\(', bare)} - PC_CALLS - _SQL_WORDS
    if calls:
        bad.append(f'postcheck: calls a function that is not on the read-only list: {sorted(calls)}')
    lines = [l.rstrip(',') for l in code.split('\n') if l.startswith("    ('")]
    own = mig.split('DO $post4297p1$')[1].split('(VALUES\n')[1].split('\n  ) c(k, ok)')[0].split('\n')
    want = [null_safe(l.rstrip(',')) for l in own]
    for fn in re.findall(r'^REVOKE ALL ON FUNCTION public\.(\w+)\([^)]*\) FROM ', mig, re.M):
        roles = re.findall(r'^GRANT EXECUTE ON FUNCTION public\.' + fn + r'\([^)]*\) TO ([\w, ]+);$', mig, re.M)
        want.append(fn_grants_row(fn, [f'{x.strip()}:EXECUTE' for g in roles for x in g.split(',')]))
    for t in re.findall(r'^REVOKE ALL ON TABLE public\.(\w+) FROM ', mig, re.M):
        if re.search(r'^GRANT [^;]* ON (?:TABLE )?public\.' + t + r'\b', mig, re.M):
            bad.append(f'postcheck: the migration grants on {t}; the exact table grants must be read from it')
        c, k, i = table_shape(mig, t)
        want += [owner_row(t), tab_grants_row(t, []), columns_row(t, c), constraints_row(t, k), indexes_row(t, i)]
    want += DEFAULT_ROWS + [LEDGER_ROW]
    bad += [f'postcheck: lacks the check {w.strip()[:90]}' for w in want if w not in lines]
    bad += [f'postcheck: a check the migration does not back {l.strip()[:90]}' for l in lines if l not in want]
    if len(lines) != len(want) or len({re.match(r"    \('([^']+)'", l).group(1) for l in lines}) != len(lines):
        bad.append(f'postcheck: {len(lines)} checks, expected {len(want)}, each with its own name')
    return bad


FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, PC_P: POSTCHECK}

# ------------------------------------------------------------------------------------------------ the harness
HEAD = H1.HEAD.replace('supabase/tests/backlog-4276/gen_t1.py', f'{REL}/gen.py')
HELPERS = H1.HELPERS.replace('p4276t1', 'p4297') + r"""-- an object's keys, sorted, comma-joined (as backlog-4276/harness_t4.py; anything but an object has none: NULL)
CREATE FUNCTION pg_temp.keys(a jsonb) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT string_agg(k, ',' ORDER BY k) FROM jsonb_object_keys(CASE WHEN jsonb_typeof(a) = 'object' THEN a ELSE '{}'::jsonb END) k
$h$;
-- milliseconds from a to b (NULL when either is)
CREATE FUNCTION pg_temp.ms(a timestamptz, b timestamptz) RETURNS numeric LANGUAGE sql IMMUTABLE AS $h$
  SELECT round((extract(epoch FROM (b - a)) * 1000)::numeric, 1)
$h$;
-- BACKLOG-4297 helpers: plpgsql, so that no body names an object the migration adds later in the call at CREATE time
CREATE FUNCTION pg_temp.al(u text) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $h$
DECLARE v boolean;
BEGIN
  EXECUTE 'SELECT public.ai_connections_allowed($1)' INTO v USING pg_temp.f(u);
  RETURN v;
END $h$;
CREATE FUNCTION pg_temp.al_null() RETURNS boolean LANGUAGE plpgsql VOLATILE AS $h$
DECLARE v boolean;
BEGIN
  EXECUTE 'SELECT public.ai_connections_allowed(NULL::uuid)' INTO v;
  RETURN v;
END $h$;
-- the person u's answer while the claims of user c are set (c NULL: no claims)
CREATE FUNCTION pg_temp.al_as(u text, c text) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $h$
DECLARE v boolean;
BEGIN
  PERFORM pg_temp.claims(pg_temp.f(c));
  v := pg_temp.al(u);
  PERFORM pg_temp.claims(NULL);
  RETURN v;
END $h$;
CREATE FUNCTION pg_temp.al_map(ks text[]) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE k text; out jsonb := '{}';
BEGIN
  FOREACH k IN ARRAY ks LOOP
    out := out || jsonb_build_object(k, pg_temp.al(k));
  END LOOP;
  RETURN out;
END $h$;
-- every value of a map equals want, and the map has n keys
CREATE FUNCTION pg_temp.all_are(m jsonb, want boolean, n int) RETURNS boolean LANGUAGE sql IMMUTABLE AS $h$
  SELECT (SELECT count(*) FROM jsonb_each(m)) = n AND NOT EXISTS (SELECT 1 FROM jsonb_each(m) e WHERE e.value IS DISTINCT FROM to_jsonb(want))
$h$;
CREATE FUNCTION pg_temp.setc(u text, o text, on_ boolean) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.as_user(u, format('SELECT public.set_org_ai_connections(%L::uuid, %L::boolean)', pg_temp.s(o), on_));
END $h$;
CREATE FUNCTION pg_temp.getc(u text, o text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.as_user(u, format('SELECT public.get_org_ai_connections(%L::uuid)', pg_temp.s(o)));
END $h$;
CREATE FUNCTION pg_temp.caudit_n(o text) RETURNS bigint LANGUAGE plpgsql VOLATILE AS $h$
DECLARE n bigint;
BEGIN
  SELECT count(*) INTO n FROM public.org_ai_connection_settings_audit a WHERE a.organization_id = pg_temp.f(o);
  RETURN n;
END $h$;
-- every audit row of brokerage o. All rows of one call carry the same changed_at (now() is the transaction's start), so
-- "the last row" cannot be read from the table: the checks compare the whole set
CREATE FUNCTION pg_temp.caudit_rows(o text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  SELECT coalesce(jsonb_agg(jsonb_build_object('by', a.changed_by, 'before', a.enabled_before, 'after', a.enabled_after)), '[]') INTO r
    FROM public.org_ai_connection_settings_audit a WHERE a.organization_id = pg_temp.f(o);
  RETURN r;
END $h$;
CREATE FUNCTION pg_temp.cs(o text) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $h$
DECLARE v boolean;
BEGIN
  SELECT s.connections_enabled INTO v FROM public.org_ai_connection_settings s WHERE s.organization_id = pg_temp.f(o);
  RETURN v;
END $h$;
CREATE FUNCTION pg_temp.cs_at(o text) RETURNS timestamptz LANGUAGE plpgsql VOLATILE AS $h$
DECLARE v timestamptz;
BEGIN
  SELECT s.updated_at INTO v FROM public.org_ai_connection_settings s WHERE s.organization_id = pg_temp.f(o);
  RETURN v;
END $h$;
-- every row of the two tables, for comparison with what a rollback keeps
CREATE FUNCTION pg_temp.rows_now() RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE x jsonb; y jsonb;
BEGIN
  SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.organization_id), '[]') INTO x FROM public.org_ai_connection_settings s;
  SELECT coalesce(jsonb_agg(to_jsonb(a) ORDER BY a.id), '[]') INTO y FROM public.org_ai_connection_settings_audit a;
  RETURN jsonb_build_object('settings', x, 'audit', y);
END $h$;
-- what the holding tables hold from this call (rolled_back_at is the call's now())
CREATE FUNCTION pg_temp.rows_kept() RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE x jsonb; y jsonb;
BEGIN
  SELECT coalesce(jsonb_agg(to_jsonb(s) - 'rolled_back_at' ORDER BY s.organization_id), '[]') INTO x FROM public._rollback_4297_ai_connection_settings s WHERE s.rolled_back_at = now();
  SELECT coalesce(jsonb_agg(to_jsonb(a) - 'rolled_back_at' ORDER BY a.id), '[]') INTO y FROM public._rollback_4297_ai_connection_settings_audit a WHERE a.rolled_back_at = now();
  RETURN jsonb_build_object('settings', x, 'audit', y);
END $h$;
CREATE FUNCTION pg_temp.hold_private() RETURNS boolean LANGUAGE sql VOLATILE AS $h$
  SELECT count(*) = 2 AND bool_and(c.relrowsecurity AND pg_catalog.pg_get_userbyid(c.relowner) = 'postgres'
           AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid = c.oid)
           AND NOT EXISTS (SELECT 1 FROM unnest(ARRAY['anon', 'authenticated', 'service_role']) x WHERE has_table_privilege(x::name, c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'))
           AND NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(coalesce(c.relacl, pg_catalog.acldefault('r', c.relowner))) g WHERE g.grantee = 0))
    FROM pg_catalog.pg_class c
   WHERE c.oid IN (pg_catalog.to_regclass('public._rollback_4297_ai_connection_settings'), pg_catalog.to_regclass('public._rollback_4297_ai_connection_settings_audit'))
$h$;
-- the rollback with acknowledgement ack (NULL: none); undo true: its effects are undone after they have been read
CREATE FUNCTION pg_temp.rollback_with(stmts text[], ack text, undo boolean) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE t text; r jsonb;
BEGIN
  BEGIN
    PERFORM set_config('keepr.rollback_4297_ack_off_count', coalesce(ack, ''), true);
    t := pg_temp.run(stmts);
    r := jsonb_build_object('t', t, 'gone', pg_catalog.to_regclass('public.org_ai_connection_settings') IS NULL AND pg_catalog.to_regclass('public.org_ai_connection_settings_audit') IS NULL);
    IF t = 'ok' THEN r := r || jsonb_build_object('kept', pg_temp.rows_kept(), 'private', pg_temp.hold_private()); END IF;
    IF undo THEN RAISE EXCEPTION 'undo-rollback'; END IF;
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-rollback' THEN r := jsonb_build_object('t', 'PROBE ' || SQLSTATE || ' ' || left(SQLERRM, 200)); END IF;
  END;
  PERFORM set_config('keepr.rollback_4297_ack_off_count', '', true);
  RETURN r;
END $h$;
CREATE FUNCTION pg_temp.active_conns(u text) RETURNS bigint LANGUAGE sql VOLATILE AS $h$
  SELECT count(*) FROM public.mcp_connections c WHERE c.user_id = pg_temp.f(u) AND c.status = 'active'
$h$;
"""

# T1's fixtures through its Keepr Cloud steps; its last line (a 20261220150000 ledger check) is replaced by this call's
_FX_LAST = "  PERFORM pg_temp.fx_check('20261220150000 not in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220150000'), NULL);\n"
once(H1.FIXTURES, _FX_LAST, 'T1 fixture last line')
EXTRA_USERS = ['TW', 'NB', 'UA', 'EX', 'IX']
EXTRA_MEMBERS = [('OT', 'TW', 'agent', 'active'), ('OX', 'TW', 'agent', 'active'), ('OT', 'UA', 'agent', 'unassigned'),
                 ('OT', 'EX', 'agent', 'expired'), ('OX', 'IX', 'it_admin', 'active')]
FIXTURES = (H1.FIXTURES.replace(_FX_LAST,
                                f"  PERFORM pg_temp.fx_check('{V} not in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'), NULL);\n")
            .replace('fx4276t1', 'fx4297').replace('Fixture 4276', 'Fixture 4297')
            + "-- BACKLOG-4297: a member of two brokerages (TW), a person with no membership (NB), an unassigned (UA) and an\n"
              "-- expired (EX) member of OT, an IT admin of OX (IX)\n"
              "DO $fx4297b$\n"
              "BEGIN\n"
              f"  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY[{', '.join(lit(u) for u in EXTRA_USERS)}]) x;\n"
              "  SET LOCAL session_replication_role = replica;\n"
              "  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)\n"
              "  SELECT pg_temp.f(u), 'fx4297-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'authenticated', 'authenticated',\n"
              "         '00000000-0000-0000-0000-000000000000', '{\"provider\":\"email\"}', '{}', now(), now()\n"
              f"    FROM unnest(ARRAY[{', '.join(lit(u) for u in EXTRA_USERS)}]) u;\n"
              "  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)\n"
              "  SELECT pg_temp.f(u), 'fx4297-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4297 ' || u\n"
              f"    FROM unnest(ARRAY[{', '.join(lit(u) for u in EXTRA_USERS)}]) u ON CONFLICT (id) DO NOTHING;\n"
              "  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)\n"
              "  SELECT gen_random_uuid(), pg_temp.f(m[1]), pg_temp.f(m[2]), m[3], m[4], now() - interval '10 days'\n"
              f"    FROM (VALUES {', '.join(f'(ARRAY[{lit(o)}, {lit(u)}, {lit(r)}, {lit(s)}])' for o, u, r, s in EXTRA_MEMBERS)}) x(m);\n"
              "  SET LOCAL session_replication_role = origin;\n"
              "  PERFORM pg_temp.fx_check('no BACKLOG-4297 object yet', pg_catalog.to_regclass('public.org_ai_connection_settings') IS NULL\n"
              "                           AND pg_catalog.to_regprocedure('public.ai_connections_allowed(uuid)') IS NULL, NULL);\n"
              "  PERFORM pg_temp.fx_check('the members', (SELECT count(*) FROM public.organization_members m WHERE m.user_id IN (SELECT v FROM pg_temp.t_fx) AND m.organization_id IN (SELECT v FROM pg_temp.t_fx)) = "
              f"{len(H1.MEMBERS) + len(EXTRA_MEMBERS)}, NULL);\n"
              "END\n$fx4297b$;\n")
assert 'fx4276t1' not in FIXTURES and 'p4276t1' not in HELPERS

ALL_KEYS = H1.USERS + EXTRA_USERS
OT_ACTIVE = ['AD', 'BK', 'BC', 'IT', 'AG', 'AG2', 'SP', 'TW']      # active members of OT, every role
OT_NONACTIVE = ['SA', 'SU', 'UA', 'EX']                         # suspended, suspended, unassigned, expired
OUTSIDERS = ['X', 'IX', 'PA', 'NS', 'NP', 'NB']                 # other brokerages, personal organization only, none


def P(name, cond, detail):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"


def arrk(ks):
    return 'ARRAY[' + ', '.join(lit(k) for k in ks) + ']'


def no_execute(var, fn):
    """42501 for the function itself: a role that may execute it but not read a table inside also answers 42501"""
    return f"{var} #>> '{{}}' LIKE 'ERR 42501 permission denied for function {fn}%%'"


def refused(name, call, err):
    return f"  a := {call};\n" + P(name, f"a = '{{\"ok\": false, \"error\": \"{err}\"}}'::jsonb", "a")


def rb_run(ack, undo):
    """run the rollback; rb_at is when the first run that succeeded began (its DROP TABLEs take ACCESS EXCLUSIVE)"""
    return ("  rt := clock_timestamp();\n"
            f"  ra := pg_temp.rollback_with(%(RB)s, {'NULL' if ack is None else lit(ack)}, {'true' if undo else 'false'});\n"
            "  t := ra ->> 't';\n"
            "  IF t = 'ok' AND rb_at IS NULL THEN rb_at := rt; END IF;\n")


RB_REFUSED = f"t LIKE 'ERR P0001 ROLLBACK {V} REFUSED%%"
KEPT = "ra -> 'kept' = qs AND jsonb_array_length(qs -> 'settings') = 2 AND jsonb_array_length(qs -> 'audit') > 0"
KEPT_DETAIL = "jsonb_build_object('t', t, 'kept', jsonb_array_length(ra #> '{kept,settings}'), 'of', jsonb_array_length(qs -> 'settings'), 'audit', jsonb_array_length(ra #> '{kept,audit}'), 'audit_of', jsonb_array_length(qs -> 'audit'))"

CHECK_BODY = (
    "  -- the migration (as committed, or with this unit's statements on top)\n"
    "  applied := pg_temp.run(%(MIG)s);\n"
    + P('T_applied', "applied = 'ok'", "applied")
    + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
    + "  -- an existing connection: AG (Keepr Cloud, agent of OT) connects through the real chain\n"
    + "  ch := pg_temp.chain('K_AG', 'AG', 'mcp:read');\n"
    + P('T_conn_made', "ch -> 'exchange_ok' = 'true'::jsonb AND pg_temp.active_conns('AG') = 1", "ch")
    + "  -- never set: everyone is allowed; the reader says on\n"
    + f"  m := pg_temp.al_map({arrk(ALL_KEYS)});\n"
    + P('C_never_set_all', f"pg_temp.all_are(m, true, {len(ALL_KEYS)})", "m")
    + "  a := pg_temp.getc('AD', 'OT');\n"
    + P('C_get_never_set', f"pg_temp.keys(a) = '{GET_KEYS}' AND a -> 'ok' = 'true'::jsonb AND a -> 'connections_enabled' = 'true'::jsonb"
        " AND a -> 'updated_by' = 'null'::jsonb AND a -> 'updated_at' = 'null'::jsonb", "a")
    + "  -- the setter's refusals (nothing written)\n"
    + "  n0 := pg_temp.caudit_n('OT');\n"
    + refused('C_set_broker_refused', "pg_temp.setc('BK', 'OT', false)", 'not_allowed')
    + refused('C_set_agent_refused', "pg_temp.setc('AG', 'OT', false)", 'not_allowed')
    + refused('C_set_other_brokerage_refused', "pg_temp.setc('X', 'OT', false)", 'not_allowed')
    + refused('C_set_other_it_admin_refused', "pg_temp.setc('IX', 'OT', false)", 'not_allowed')
    + refused('C_set_suspended_admin_refused', "pg_temp.setc('SA', 'OT', false)", 'not_allowed')
    + refused('C_set_outsider_refused', "pg_temp.setc('NB', 'OT', false)", 'not_allowed')
    + refused('C_set_personal_refused', "pg_temp.setc('PA', 'OP', false)", 'not_allowed')
    + refused('C_set_null_uid_refused',
              "pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.set_org_ai_connections(%%L::uuid, false)', pg_temp.s('OT')), 'authenticated'))",
              'not_signed_in')
    + refused('C_set_invalid_input', "pg_temp.as_user('AD', 'SELECT public.set_org_ai_connections(NULL::uuid, false)')", 'invalid_input')
    + "  INSERT INTO public.impersonation_sessions (admin_user_id, target_user_id, status, expires_at, session_expires_at)\n"
      "  VALUES (pg_temp.f('SP'), pg_temp.f('AG'), 'active', now() + interval '1 hour', now() + interval '1 hour');\n"
    + refused('C_set_support_refused', "pg_temp.setc('SP', 'OT', false)", 'impersonating')
    + refused('C_get_support_refused', "pg_temp.getc('SP', 'OT')", 'impersonating')
    + "  DELETE FROM public.impersonation_sessions WHERE admin_user_id = pg_temp.f('SP');\n"
    + refused('C_get_broker_refused', "pg_temp.getc('BK', 'OT')", 'not_allowed')
    + refused('C_get_outsider_refused', "pg_temp.getc('NB', 'OT')", 'not_allowed')
    + refused('C_get_other_admin_refused', "pg_temp.getc('X', 'OT')", 'not_allowed')
    + refused('C_get_other_it_admin_refused', "pg_temp.getc('IX', 'OT')", 'not_allowed')
    + P('C_refusals_no_audit', "pg_temp.caudit_n('OT') = n0 AND pg_temp.caudit_n('OP') = 0 AND pg_temp.cs('OT') IS NULL AND pg_temp.cs('OP') IS NULL",
        "jsonb_build_object('ot', pg_temp.caudit_n('OT'), 'op', pg_temp.caudit_n('OP'), 'row', pg_temp.cs('OT'))")
    + P('C_refusals_change_nothing', "pg_temp.al('AG') IS TRUE AND pg_temp.al('BK') IS TRUE", "pg_temp.al('AG')")
    + "  -- API roles\n"
    + "  b := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.set_org_ai_connections(%%L::uuid, false)', pg_temp.s('OT')), 'anon'));\n"
    + P('C_set_anon_no_execute', no_execute('b', 'set_org_ai_connections'), "b")
    + "  b := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.get_org_ai_connections(%%L::uuid)', pg_temp.s('OT')), 'anon'));\n"
    + P('C_get_anon_no_execute', no_execute('b', 'get_org_ai_connections'), "b")
    + "  b := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.set_org_ai_connections(%%L::uuid, false)', pg_temp.s('OT')), 'service_role'));\n"
    + P('C_set_service_role_no_execute', no_execute('b', 'set_org_ai_connections'), "b")
    + "  b := pg_temp.j(pg_temp.call_as(NULL, format('SELECT to_jsonb(public.ai_connections_allowed(%%L::uuid))', pg_temp.s('AG')), 'anon'));\n"
    + "  c := pg_temp.j(pg_temp.call_as(pg_temp.f('AG'), format('SELECT to_jsonb(public.ai_connections_allowed(%%L::uuid))', pg_temp.s('AG')), 'authenticated'));\n"
    + "  d := pg_temp.j(pg_temp.call_as(NULL, format('SELECT to_jsonb(public.ai_connections_allowed(%%L::uuid))', pg_temp.s('AG')), 'service_role'));\n"
    + P('C_pred_no_api_execute', ' AND '.join(no_execute(v, 'ai_connections_allowed') for v in 'bcd'),
        "jsonb_build_array(b, c, d)")
    + P('C_tables_no_api',
        "NOT has_table_privilege('anon', 'public.org_ai_connection_settings', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')"
        " AND NOT has_table_privilege('authenticated', 'public.org_ai_connection_settings', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')"
        " AND NOT has_table_privilege('service_role', 'public.org_ai_connection_settings', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')"
        " AND NOT has_table_privilege('anon', 'public.org_ai_connection_settings_audit', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')"
        " AND NOT has_table_privilege('authenticated', 'public.org_ai_connection_settings_audit', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')", "'privileges'")
    + "  -- AD (admin) turns OT off\n"
    + "  a := pg_temp.setc('AD', 'OT', false);\n"
    + P('C_set_admin_off', "a = '{\"ok\": true, \"connections_enabled\": false}'::jsonb AND pg_temp.caudit_n('OT') = n0 + 1"
        " AND pg_temp.caudit_rows('OT') @> jsonb_build_array(jsonb_build_object('by', pg_temp.f('AD'), 'before', NULL, 'after', false)) AND pg_temp.cs('OT') IS FALSE",
        "jsonb_build_array(a, pg_temp.caudit_rows('OT'))")
    + f"  m := pg_temp.al_map({arrk(OT_ACTIVE)});\n"
    + P('C_off_active_members', f"pg_temp.all_are(m, false, {len(OT_ACTIVE)})", "m")
    + f"  m := pg_temp.al_map({arrk(OT_NONACTIVE)});\n"
    + P('C_off_nonactive_members', f"pg_temp.all_are(m, false, {len(OT_NONACTIVE)})", "m")
    + f"  m := pg_temp.al_map({arrk(OUTSIDERS)});\n"
    + P('C_off_outsiders_unaffected', f"pg_temp.all_are(m, true, {len(OUTSIDERS)})", "m")
    + P('C_null_person_false', "pg_temp.al_null() IS FALSE", "pg_temp.al_null()")
    + P('C_caller_independent', "pg_temp.al_as('AG', 'NB') IS FALSE AND pg_temp.al_as('AG', NULL) IS FALSE AND pg_temp.al_as('NB', 'AG') IS TRUE"
        " AND pg_temp.al_as('AG', 'AG') IS FALSE",
        "jsonb_build_array(pg_temp.al_as('AG', 'NB'), pg_temp.al_as('AG', NULL), pg_temp.al_as('NB', 'AG'))")
    + P('C_conn_kept_off', "pg_temp.active_conns('AG') = 1 AND pg_temp.al('AG') IS FALSE", "pg_temp.active_conns('AG')")
    + "  -- a forged off row for a personal organization does not count (the setter cannot write one)\n"
    + "  -- (a mutant whose setter accepts a personal organization has already written the row: a plain INSERT would stop the unit)\n"
    + "  INSERT INTO public.org_ai_connection_settings (organization_id, connections_enabled) VALUES (pg_temp.f('OP'), false)\n"
      "  ON CONFLICT (organization_id) DO UPDATE SET connections_enabled = false;\n"
    + P('C_personal_row_ignored', "pg_temp.al('PA') IS TRUE", "pg_temp.al('PA')")
    + "  DELETE FROM public.org_ai_connection_settings WHERE organization_id = pg_temp.f('OP');\n"
    + "  b := pg_temp.getc('IT', 'OT');\n"
    + P('C_get_after_off', "b -> 'ok' = 'true'::jsonb AND b -> 'connections_enabled' = 'false'::jsonb AND b ->> 'updated_by' = pg_temp.s('AD')"
        " AND (b ->> 'updated_at')::timestamptz = pg_temp.cs_at('OT')", "b")
    + "  -- IT (IT admin) turns OT on again: everything is back, the connection was never removed\n"
    + "  a := pg_temp.setc('IT', 'OT', true);\n"
    + P('C_set_it_admin_on', "a = '{\"ok\": true, \"connections_enabled\": true}'::jsonb AND pg_temp.caudit_n('OT') = n0 + 2"
        " AND pg_temp.caudit_rows('OT') @> jsonb_build_array(jsonb_build_object('by', pg_temp.f('IT'), 'before', false, 'after', true))",
        "jsonb_build_array(a, pg_temp.caudit_rows('OT'))")
    + f"  m := pg_temp.al_map({arrk(ALL_KEYS)});\n"
    + P('C_on_all', f"pg_temp.all_are(m, true, {len(ALL_KEYS)})", "m")
    + P('C_conn_restored', "pg_temp.active_conns('AG') = 1 AND pg_temp.al('AG') IS TRUE", "pg_temp.active_conns('AG')")
    + "  -- two brokerages: TW is an agent of OT and of OX. Off in either one wins\n"
    + "  a := pg_temp.setc('X', 'OX', false);\n"
    + P('C_two_one_off', "a -> 'ok' = 'true'::jsonb AND pg_temp.al('TW') IS FALSE AND pg_temp.al('X') IS FALSE AND pg_temp.al('AD') IS TRUE",
        "jsonb_build_array(a, pg_temp.al('TW'), pg_temp.al('X'), pg_temp.al('AD'))")
    + "  a := pg_temp.setc('X', 'OX', true);\n"
    + "  b := pg_temp.setc('AD', 'OT', false);\n"
    + P('C_two_other_off', "a -> 'ok' = 'true'::jsonb AND b -> 'ok' = 'true'::jsonb AND pg_temp.al('TW') IS FALSE AND pg_temp.al('X') IS TRUE",
        "jsonb_build_array(a, b, pg_temp.al('TW'), pg_temp.al('X'))")
    + "  a := pg_temp.setc('AD', 'OT', true);\n"
    + P('C_two_both_on', "a -> 'ok' = 'true'::jsonb AND pg_temp.al('TW') IS TRUE", "jsonb_build_array(a, pg_temp.al('TW'))")
    + "  -- a second run refuses\n"
    + "  t := pg_temp.run(%(COMMITTED)s);\n"
    + P('C_rerun_refused', f"t LIKE 'ERR P0001 MIGRATION {V} REFUSED%%'", "t")
    + "  -- the rollback, one brokerage (OT) off: refused without an acknowledgement and with a wrong number; runs with the exact one\n"
    + "  a := pg_temp.setc('AD', 'OT', false);\n"
    + "  qs := pg_temp.rows_now();\n"
    + rb_run(None, True)
    + P('C_rb_refuses_while_off', RB_REFUSED + "1 brokerage(s) off, none acknowledged%%' AND ra -> 'gone' = 'false'::jsonb", "ra")
    + rb_run('2', True)
    + P('C_rb_refuses_wrong_count', RB_REFUSED + "acknowledged 2 brokerage(s) off, found 1%%' AND ra -> 'gone' = 'false'::jsonb", "ra")
    + rb_run('1', True)
    + P('C_rb_ack_runs', "t = 'ok' AND ra -> 'gone' = 'true'::jsonb", "t")
    + P('C_rb_ack_keeps_rows', KEPT + " AND EXISTS (SELECT 1 FROM jsonb_array_elements(ra #> '{kept,settings}') e WHERE e.value ->> 'organization_id' = pg_temp.s('OT')"
        " AND e.value -> 'connections_enabled' = 'false'::jsonb AND e.value ->> 'updated_by' = pg_temp.s('AD'))", KEPT_DETAIL)
    + P('C_rb_hold_private', "ra -> 'private' = 'true'::jsonb", "jsonb_build_object('t', t, 'private', ra -> 'private')")
    + "  -- a column added by hand to a switch table: refused, not dropped without a word\n"
    + "  ra := pg_temp.rollback_with(ARRAY['ALTER TABLE public.org_ai_connection_settings ADD COLUMN zz_extra integer']::text[] || %(RB)s, '1', true);\n"
    + "  t := ra ->> 't';\n"
    + P('C_rb_refuses_extra_column', RB_REFUSED + "public.org_ai_connection_settings has other columns than the copy keeps%%' AND ra -> 'gone' = 'false'::jsonb", "ra")
    + "  -- nobody off: a number left over from before is refused; without one it runs and still keeps every row\n"
    + "  a := pg_temp.setc('AD', 'OT', true);\n"
    + "  qs := pg_temp.rows_now();\n"
    + rb_run('1', True)
    + P('C_rb_refuses_stale_count', RB_REFUSED + "acknowledged 1 brokerage(s) off, found 0%%' AND ra -> 'gone' = 'false'::jsonb", "ra")
    + rb_run(None, False)
    + P('C_rb_runs',
        "t = 'ok' AND pg_catalog.to_regclass('public.org_ai_connection_settings') IS NULL AND pg_catalog.to_regclass('public.org_ai_connection_settings_audit') IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace"
        " AND p.proname IN ('ai_connections_allowed', 'set_org_ai_connections', 'get_org_ai_connections'))"
        f" AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = 'public._mcp_impersonating(uuid)'::regprocedure) = '{DEP_PINS['public._mcp_impersonating(uuid)']}'"
        " AND pg_temp.active_conns('AG') = 1", "t")
    + P('C_rb_zero_off_keeps_rows', KEPT, KEPT_DETAIL)
    + "  -- applied again with the holding tables present (its pre-check does not mind them), then rolled back again: appended\n"
    + "  IF res ->> 'C_rb_runs' = 'PASS' THEN\n"
    + "  qs := pg_temp.rows_kept();\n"
    + "  c := to_jsonb(pg_temp.run(%(COMMITTED)s));\n"
    + "  a := pg_temp.setc('AD', 'OT', false);\n"
    + rb_run('1', False)
    + "  d := pg_temp.rows_kept();\n"
    + P('C_rb_reapply_appends', "c = '\"ok\"'::jsonb AND t = 'ok' AND jsonb_array_length(d -> 'settings') = jsonb_array_length(qs -> 'settings') + 1"
        " AND jsonb_array_length(d -> 'audit') = jsonb_array_length(qs -> 'audit') + 1 AND d -> 'audit' @> (qs -> 'audit')",
        "jsonb_build_object('apply', c, 't', t, 'before', jsonb_array_length(qs -> 'settings'), 'after', jsonb_array_length(d -> 'settings'))")
    + "  ELSE\n"
    + "  res := res || '{\"C_rb_reapply_appends\": \"FAIL: the rollback before it did not run\"}'::jsonb;\n"
    + "  END IF;\n"
)


def check_names():
    return re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", CHECK_BODY)


PRED_OFF_ROWS = ['C_off_active_members', 'C_off_nonactive_members', 'C_null_person_false', 'C_two_one_off', 'C_two_other_off', 'C_conn_kept_off']


def mutations():
    """name -> (statements put on top of the committed migration, the rollback text, checks that must go red). Each
    mutation is exact-text edits on one statement; an edit that does not match exactly once stops the generator."""
    A = lambda name, old, new: edit(ALLOW, old, new, name)
    S = lambda name, old, new: edit(SETTER, old, new, name)
    G = lambda name, old, new: edit(GETTER, old, new, name)
    out = {
        # the control the item names: the predicate answers true always
        'M_pred_always_true': (A('M_pred_always_true', ALLOW_SELECT, "  SELECT true\n"), PRED_OFF_ROWS),
        # the control the item names: the default flipped (no row = off)
        'M_pred_default_off': (edit(A('M_pred_default_off a', "         JOIN public.org_ai_connection_settings s ON", "         LEFT JOIN public.org_ai_connection_settings s ON"),
                                    "s.connections_enabled IS FALSE)", "s.connections_enabled IS NOT TRUE)", 'M_pred_default_off b'),
                               ['C_never_set_all', 'C_off_outsiders_unaffected', 'C_on_all']),
        'M_get_default_off': (G('M_get_default_off', "coalesce(v_on, true)", "coalesce(v_on, false)"), ['C_get_never_set']),
        # the control the item names: the setter's caller check dropped
        'M_set_no_member_check': (S('M_set_no_member_check', "  IF NOT EXISTS (SELECT 1\n", "  IF false AND NOT EXISTS (SELECT 1\n"),
                                  ['C_set_broker_refused', 'C_set_agent_refused', 'C_set_other_brokerage_refused', 'C_set_suspended_admin_refused',
                                   'C_set_outsider_refused', 'C_set_personal_refused', 'C_refusals_no_audit']),
        'M_set_no_support': (S('M_set_no_support', "  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN", "  IF false THEN"), ['C_set_support_refused']),
        'M_set_no_signed_in': (S('M_set_no_signed_in', "  IF v_uid IS NULL THEN\n", "  IF false THEN\n"), ['C_set_null_uid_refused']),
        'M_set_admin_only': (S('M_set_admin_only', "AND m.role IN ('admin', 'it_admin')   ", "AND m.role = 'admin'   "), ['C_set_it_admin_on']),
        'M_set_any_role': (S('M_set_any_role', "AND m.role IN ('admin', 'it_admin')   ", "AND true   "), ['C_set_broker_refused', 'C_set_agent_refused']),
        'M_set_inactive_ok': (S('M_set_inactive_ok', "AND m.license_status = 'active'   ", "AND true   "), ['C_set_suspended_admin_refused']),
        'M_set_personal_ok': (S('M_set_personal_ok', "AND o.personal_owner_user_id IS NULL) THEN", "AND true) THEN"), ['C_set_personal_refused']),
        'M_audit_on_refusal': (S('M_audit_on_refusal', "    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');\n",
                                 "    INSERT INTO public.org_ai_connection_settings_audit (organization_id, changed_by, enabled_before, enabled_after) VALUES (p_org, v_uid, NULL, p_enabled);\n"
                                 "    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');\n"), ['C_refusals_no_audit']),
        'M_get_no_member_check': (G('M_get_no_member_check', "  IF NOT EXISTS (SELECT 1\n", "  IF false AND NOT EXISTS (SELECT 1\n"),
                                  ['C_get_broker_refused', 'C_get_outsider_refused']),
        # SR review b1693a88 S1, the reviewer's exact text in both statements: an IT admin of ANY brokerage may set or read ANY brokerage
        'M_set_any_org_it_admin': (S('M_set_any_org_it_admin s', "AND m.user_id = v_uid ", "AND m.user_id = v_uid OR m.user_id = v_uid AND m.role = 'it_admin' ")
                                   + G('M_set_any_org_it_admin g', "AND m.user_id = v_uid ", "AND m.user_id = v_uid OR m.user_id = v_uid AND m.role = 'it_admin' "),
                                   ['C_set_other_it_admin_refused', 'C_get_other_it_admin_refused', 'C_refusals_no_audit']),
        'M_get_no_support': (G('M_get_no_support', "  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN", "  IF false THEN"), ['C_get_support_refused']),
        # the likely wrong predicates
        'M_pred_auth_uid': (A('M_pred_auth_uid', "WHERE m.user_id = p_user ", "WHERE m.user_id = auth.uid() "),
                            ['C_off_active_members', 'C_caller_independent', 'C_conn_kept_off']),
        'M_pred_active_only': (A('M_pred_active_only', "          AND o.personal_owner_user_id IS NULL ",
                                 "          AND m.license_status = 'active' AND o.personal_owner_user_id IS NULL "), ['C_off_nonactive_members']),
        'M_pred_role_filter': (A('M_pred_role_filter', "          AND o.personal_owner_user_id IS NULL ",
                                 "          AND m.role IN ('broker', 'admin', 'it_admin') AND o.personal_owner_user_id IS NULL "),
                               ['C_off_active_members', 'C_conn_kept_off']),
        'M_pred_on_wins': (edit(A('M_pred_on_wins a', "     AND NOT EXISTS (\n",
                                  "     AND (EXISTS (SELECT 1 FROM public.organization_members m2 JOIN public.org_ai_connection_settings s2 ON s2.organization_id = m2.organization_id\n"
                                  "                   WHERE m2.user_id = p_user AND s2.connections_enabled) OR NOT EXISTS (\n"),
                                "s.connections_enabled IS FALSE)                                                /*ALLOW:off*/\n",
                                "s.connections_enabled IS FALSE))                                               /*ALLOW:off*/\n", 'M_pred_on_wins b'),
                           ['C_two_other_off']),
        'M_pred_personal_counts': (A('M_pred_personal_counts', "          AND o.personal_owner_user_id IS NULL ", "          AND true "),
                                   ['C_personal_row_ignored']),
        'M_pred_grant_authenticated': (ALLOW + "GRANT EXECUTE ON FUNCTION public.ai_connections_allowed(uuid) TO authenticated;\n", ['C_pred_no_api_execute']),
        'M_table_truncate': ("GRANT TRUNCATE ON TABLE public.org_ai_connection_settings TO authenticated;\n", ['C_tables_no_api']),
        # the rollback: no acknowledgement needed; any number accepted; nothing copied; only the brokerages that are off copied;
        # an earlier holding table replaced; the holding table readable by signed-in users (after the rollback's own check)
        'M_rb_off_ignored': ('rollback', ['C_rb_refuses_while_off']),
        'M_rb_any_count': ('rollback', ['C_rb_refuses_wrong_count', 'C_rb_refuses_stale_count']),
        'M_rb_no_copy': ('rollback', ['C_rb_ack_keeps_rows', 'C_rb_zero_off_keeps_rows', 'C_rb_reapply_appends']),
        'M_rb_copy_off_only': ('rollback', ['C_rb_ack_keeps_rows', 'C_rb_zero_off_keeps_rows']),
        'M_rb_extra_column_lost': ('rollback', ['C_rb_refuses_extra_column']),
        'M_rb_hold_replaced': ('rollback', ['C_rb_reapply_appends']),
        'M_rb_hold_readable': ('rollback', ['C_rb_hold_private']),
    }
    guard = f"  IF n IS DISTINCT FROM (SELECT count(*) FROM {T_SET}) THEN\n"
    rb = {
        'M_rb_off_ignored': edit(ROLLBACK, RB_ACK_MISSING, "  IF false THEN\n", 'M_rb_off_ignored'),
        'M_rb_any_count': edit(ROLLBACK, RB_ACK_COMPARE, "  ELSIF false THEN\n", 'M_rb_any_count'),
        'M_rb_no_copy': edit(ROLLBACK, RB_COPY_BODY, "  n := 0;\n", 'M_rb_no_copy'),
        'M_rb_copy_off_only': edit(edit(ROLLBACK, f"updated_at FROM {T_SET};\n", f"updated_at FROM {T_SET} WHERE connections_enabled IS FALSE;\n", 'M_rb_copy_off_only a'),
                                   guard, "  IF false THEN\n", 'M_rb_copy_off_only b'),
        'M_rb_extra_column_lost': edit(ROLLBACK, _cols_guard(T_SET, 'organization_id, connections_enabled, updated_by, updated_at'), '', 'M_rb_extra_column_lost'),
        'M_rb_hold_replaced': edit(ROLLBACK, f"CREATE TABLE IF NOT EXISTS {HOLD_SET} (\n",
                                   f"DROP TABLE IF EXISTS {HOLD_SET};\nCREATE TABLE IF NOT EXISTS {HOLD_SET} (\n", 'M_rb_hold_replaced'),
        'M_rb_hold_readable': ROLLBACK + f"GRANT SELECT ON TABLE {HOLD_SET} TO authenticated;\n",
    }
    res = {}
    for name, (variant, red) in out.items():
        if variant == 'rollback':
            res[name] = ('', rb[name], red)
        else:
            assert variant not in STMTS.values(), (name, 'the mutated statement equals the committed one')
            res[name] = (variant, ROLLBACK, red)
    return res


# send order: s0 (structure: the clean unit and the item's first control), then c1, c2, c3
CALLS = {
    's0': (['M_pred_always_true'], 'harness-4297-s0-structure.sql'),
    'c1': (['M_pred_default_off', 'M_get_default_off', 'M_set_no_member_check', 'M_set_no_support', 'M_set_no_signed_in', 'M_set_admin_only', 'M_set_any_role'],
           'harness-4297-controls-1.sql'),
    'c2': (['M_set_inactive_ok', 'M_set_personal_ok', 'M_audit_on_refusal', 'M_get_no_member_check', 'M_get_no_support', 'M_pred_auth_uid', 'M_pred_active_only'],
           'harness-4297-controls-2.sql'),
    'c3': (['M_set_any_org_it_admin', 'M_pred_role_filter', 'M_pred_on_wins', 'M_pred_personal_counts', 'M_pred_grant_authenticated', 'M_table_truncate', 'M_rb_off_ignored',
            'M_rb_any_count', 'M_rb_no_copy', 'M_rb_copy_off_only', 'M_rb_extra_column_lost', 'M_rb_hold_replaced', 'M_rb_hold_readable'],
           'harness-4297-controls-3.sql'),
}
MARK = 'CONTROLS-ANSWER'
# per statement (the units block is one statement): s0 as the coordinator allowed; a later call must stay under 30 s
TIMEOUT_S = {'s0': 120, 'c1': 25, 'c2': 25, 'c3': 25}
FX0 = "SELECT pg_temp.put_tx('fx0', clock_timestamp()::text);\n"
FX1 = "SELECT pg_temp.put_tx('fx1', clock_timestamp()::text);\n"


def head_for(call):
    return edit(HEAD, "SET LOCAL statement_timeout = '120s';", f"SET LOCAL statement_timeout = '{TIMEOUT_S[call]}s';", 'statement_timeout')


MIG_REF = "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')"


def unit_fn(fname, rbkey, extra=''):
    m = MIG_REF + (' || ' + H1.arr(H1.statements(extra), '$m$') if extra else '')
    sub = {'MIG': m, 'COMMITTED': MIG_REF, 'RB': f"(SELECT v FROM pg_temp.t_sql WHERE k = '{rbkey}')"}
    return (f"CREATE FUNCTION pg_temp.{fname}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; a jsonb; b jsonb; c jsonb; d jsonb; m jsonb; ch jsonb; applied text; t text; n0 bigint;\n"
            "  rt timestamptz; rb_at timestamptz; ra jsonb; qs jsonb;\n"
            "BEGIN\n" + CHECK_BODY % sub + "  RETURN res || jsonb_build_object('_rb_at', rb_at);\nEND $h$;\n")


def units_block(call, names):
    """unit_ms: the whole unit, undo included; the migration is its first step, so this bounds the time SHARE ROW EXCLUSIVE
    is held. exclusive_ms: from the start of the rollback run that succeeded to the end of the undo (null: none ran)"""
    out = [f"DO $units{call}$\nDECLARE res jsonb := '{{}}'; um jsonb := '{{}}'; xm jsonb := '{{}}'; r jsonb; meta jsonb; t0 timestamptz; t1 timestamptz;\nBEGIN",
           f"  meta := jsonb_build_object('call', '{call}', 'started', clock_timestamp(), 'migration_md5', '{MIG_MD5}', 'rollback_md5', '{md5(ROLLBACK)}',",
           "    'fixture_ms', pg_temp.ms(pg_temp.tx('fx0')::timestamptz, pg_temp.tx('fx1')::timestamptz));"]
    for u in names:
        out += ["  r := NULL;",
                "  t0 := clock_timestamp();",
                "  BEGIN",
                *([] if u == 'clean' else [f"    RAISE NOTICE 'MUTATION APPLIED {u}';"]),
                f"    r := pg_temp.u_{u.lower()}();",
                "    RAISE EXCEPTION 'undo-unit';",
                "  EXCEPTION WHEN OTHERS THEN",
                "    IF SQLERRM <> 'undo-unit' THEN r := to_jsonb('ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;",
                "  END;",
                "  t1 := clock_timestamp();",
                f"  um := um || jsonb_build_object('{u}', pg_temp.ms(t0, t1));",
                f"  xm := xm || jsonb_build_object('{u}', pg_temp.ms((r ->> '_rb_at')::timestamptz, t1));",
                f"  res := res || jsonb_build_object('{u}', CASE WHEN jsonb_typeof(r) = 'object' THEN r - '_rb_at' ELSE r END);"]
    out += ["  meta := meta || jsonb_build_object('ended', clock_timestamp(), 'unit_ms', um, 'exclusive_ms', xm,",
            "    'total_s', round(pg_temp.ms(now(), clock_timestamp()) / 1000, 3));",
            f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'units', res)::text;",
            f"END\n$units{call}$;\n"]
    return '\n'.join(out)


def harness_files():
    muts = mutations()
    out = {}
    for call, (grp, fname) in CALLS.items():
        units = ['clean'] + grp
        rbs = {'rb': ROLLBACK}
        fns = unit_fn('u_clean', 'rb')
        for u in grp:
            extra, rb, _ = muts[u]
            key = 'rb' if rb == ROLLBACK else 'rb:' + u
            rbs[key] = rb
            fns += unit_fn('u_' + u.lower(), key, extra)
        rows = [f"('mig', {H1.arr(H1.statements(MIGRATION), '$m$')})"] + [f"('{k}', {H1.arr(H1.statements(v), '$r$')})" for k, v in rbs.items()]
        store = ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
                 "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n")
        out[f'{REL}/{fname}'] = (
            head_for(call) + f"-- BACKLOG-4297 P1 controls, call {call} (send order s0, c1, c2, c3; stop unless s0 is OK): fixtures, then per unit\n"
            f"-- migration {V} (md5 {MIG_MD5}) as committed or with one named mutation on top, and its rollback.\n"
            f"-- Units: {', '.join(units)}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/gen.py judge <saved answers> [s0]\n"
            + HELPERS + store + FX0 + FIXTURES + FX1 + fns + units_block(call, units))
    return out


def all_files():
    out = dict(FILES)
    out.update(harness_files())
    return out


# ------------------------------------------------------------------------------------------------ static rules
def _stmt_in(text, fn):
    head = f'CREATE OR REPLACE FUNCTION public.{fn}('
    if text.count(head) != 1:
        return None
    i = text.index(head)
    j = text.index('\n$fn$;\n', i) + 7
    tail = ''
    for line in text[j:].split('\n'):
        if line.startswith('REVOKE ') or line.startswith('GRANT '):
            tail += line + '\n'
        else:
            break
    return text[i:j] + tail


def _earlier_objects():
    """function and table names written by any earlier migration file (to prove this one adds only)"""
    fns, tabs = set(), set()
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
        if f[:14] >= V or not f.endswith('.sql'):
            continue
        t = rd('supabase/migrations/' + f)
        fns |= set(re.findall(r'(?i)FUNCTION\s+(?:public\.)?"?([a-z_0-9]+)"?\s*\(', t))
        tabs |= set(re.findall(r'(?i)CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:public\.)?"?([a-z_0-9]+)', t))
    return fns, tabs


README = f'{REL}/README.md'
RAW_S0 = f'{REL}/answers/s0-20261224.raw'
README_SECTION = '## Locks and tables written'


def written_tables(files):
    """every table a call file writes by its own statements or by the embedded migration and rollback (INSERT, UPDATE,
    DELETE, DROP TABLE): the README's tables-written section must name each one"""
    out = set()
    for p, t in files.items():
        if '/harness-4297-' not in p:
            continue
        for m in re.finditer(r'(?:\bINSERT\s+INTO|(?<!DO )\bUPDATE|\bDELETE\s+FROM|\bDROP\s+TABLE)\s+' + H1.TABLE, t):
            out.add(m.group(1))
    return out


def readme_problems(files, readme):
    if README_SECTION not in readme:
        return [f'README: no section {README_SECTION!r}']
    sec = readme.split(README_SECTION, 1)[1].split('\n## ', 1)[0]
    bad = []
    for t in sorted(written_tables(files)):
        name = t.split('.', 1)[1] if t.startswith('public.') else t
        pre = r'(?:public\.)?' if t.startswith('public.') else ''
        if not re.search(r'(?<![a-z_.])' + pre + re.escape(name) + r'(?![a-z_])', sec):
            bad.append(f'README: the tables-written section does not name {t}')
    return bad


_TOKEN = re.compile(r"--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'", re.S)


def _arity(t, i):
    """how many arguments the list opening at t[i] == '(' holds (t has no comment and no string text left)"""
    depth, commas, seen = 0, 0, False
    for ch in t[i:]:
        if ch in '([':
            seen = seen or depth > 0
            depth += 1
        elif ch in ')]':
            depth -= 1
            if depth == 0:
                return commas + 1 if seen else 0
        elif ch == ',' and depth == 1:
            commas += 1
        elif not ch.isspace():
            seen = True
    raise SystemExit('an argument list never closes: STOP')


def pg_temp_problems(p, text):
    """every pg_temp function a file calls is defined in that file with that many arguments (temporary objects exist in
    no migration, and a plpgsql body is resolved only when it runs, so nothing else notices a missing one)"""
    bad = []
    for m in re.finditer(r'(?s)(\$[mr]\$).*?\1', text):
        if 'pg_temp' in m.group(0):
            bad.append(f'{p}: an embedded migration or rollback statement names pg_temp')
    t = _TOKEN.sub(lambda m: "''" if m.group(0)[0] == "'" else ' ', H1.harness_own(text))
    if any(re.search(r'pg_temp\.\w+\s*\(', m.group(0)) for m in _TOKEN.finditer(H1.harness_own(text)) if m.group(0)[0] == "'"):
        bad.append(f'{p}: a pg_temp call inside a string, which this rule cannot count')
    tables = set(re.findall(r'CREATE TEMP TABLE (\w+)', t))
    defs, at = {}, set()
    for m in re.finditer(r'CREATE (?:OR REPLACE )?FUNCTION pg_temp\.(\w+)\s*\(', t):
        n = _arity(t, m.end() - 1)
        defs.setdefault(m.group(1), set()).add(n)
        at.add(m.end())
        if re.match(r'[^)]*(\bDEFAULT\b|=|\bVARIADIC\b|\bOUT\b)', t[m.end():]):
            bad.append(f'{p}: pg_temp.{m.group(1)} has a default, VARIADIC or OUT argument, which this rule does not count')
    missing = {}
    for m in re.finditer(r'pg_temp\.(\w+)\s*\(', t):
        if m.end() in at or m.group(1) in tables:
            continue
        n = _arity(t, m.end() - 1)
        if n not in defs.get(m.group(1), ()):
            missing[(m.group(1), n)] = missing.get((m.group(1), n), 0) + 1
    for (name, n), k in sorted(missing.items()):
        have = ', '.join(str(x) for x in sorted(defs[name])) + ' argument(s)' if name in defs else 'not at all'
        bad.append(f'{p}: calls pg_temp.{name} with {n} argument(s) in {k} place(s), defined {have}')
    return bad


def version_problems(files, on_disk=None):
    """one version everywhere: file names, the migration's own pre-check, the ledger INSERT, the rollback's DELETE and this
    kit's constant. The migration names no other version (it must not depend on independent work), the rollback only the
    end of its own claimed range"""
    bad = []
    by = {kind: [p for p in files if re.search(pat, p)] for kind, pat in
          (('migration', r'^supabase/migrations/'), ('apply', r'/apply-\d+\.sql$'), ('rollback', r'/rollback-\d+\.sql$'),
           ('post-check', r'/postcheck-\d+\.sql$'))}
    if any(len(ps) != 1 for ps in by.values()):
        return [f'version: not one migration, apply, rollback and post-check file: {by}']
    name = {k: re.search(r'\d{14}', ps[0]).group(0) for k, ps in by.items()}
    text = {k: files[ps[0]] for k, ps in by.items()}
    ledger = 'supabase_migrations.schema_migrations'
    seen = {**{f'{k} file name': [v] for k, v in name.items()},
            'migration pre-check': re.findall(ledger + r" m WHERE m\.version = '(\d+)'", text['migration']),
            'apply ledger INSERT': re.findall(r'INSERT INTO ' + ledger + r" \(version, name, statements\)\s+VALUES \('(\d+)'", text['apply']),
            'post-check ledger row': re.findall(ledger + r" m WHERE m\.version = '(\d+)'", text['post-check']),
            'rollback ledger DELETE': re.findall(r'DELETE FROM ' + ledger + r" WHERE version = '(\d+)';", text['rollback'])}
    for what, got in seen.items():
        if got != [V]:
            bad.append(f'version: {what} says {got}, the kit says {V}')
    other = sorted(set(re.findall(r'\b20\d{12}\b', text['migration'])) - {V})
    if other:
        bad.append(f'version: the migration names other versions {other}')
    later = re.findall(r"m\.version > '(\d+)' AND m\.version <= '(\d+)'", text['rollback'])
    if later != [(V, RANGE_END)] or not V < RANGE_END or V[:8] != RANGE_END[:8]:
        bad.append(f'version: the rollback refuses for later versions {later}, expected only {V} to {RANGE_END}')
    if set(re.findall(r'\b20\d{12}\b', text['rollback'])) - {V, RANGE_END}:
        bad.append('version: the rollback names a version outside its own range')
    disk = os.listdir(os.path.join(REPO, 'supabase', 'migrations')) if on_disk is None else on_disk
    mine = sorted(f for f in disk if f.endswith(f'_{NAME}.sql'))
    if mine not in ([], [f'{V}_{NAME}.sql']):
        bad.append(f'version: the migrations folder holds {mine}')
    return bad


def static_problems(files, readme=None):
    bad = version_problems(files) + postcheck_problems(files.get(PC_P, ''), files.get(MIG, MIGRATION)) + readme_problems(files, rd(README) if readme is None else readme)
    if bad and bad[0].startswith('version: not one'):
        return bad
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    for fn, want in STMTS.items():
        got = _stmt_in(mig, fn)
        if got != want or md5(prosrc(got or '$fn$$fn$')) != POST_PINS[fn]:
            bad.append(f'{fn}: the statement in the migration is not the generated one')
    # ADDS only: every function and table it creates is new; nothing else is created, replaced, altered or dropped
    made_fns = re.findall(r'CREATE OR REPLACE FUNCTION public\.([a-z_0-9]+)\(', mig)
    if sorted(made_fns) != sorted(NEW_FUNCS):
        bad.append(f'migration: creates functions {made_fns}, expected exactly {NEW_FUNCS}')
    made_tabs = re.findall(r'CREATE TABLE public\.([a-z_0-9]+) ', mig)
    if sorted(made_tabs) != sorted(NEW_TABLES):
        bad.append(f'migration: creates tables {made_tabs}, expected exactly {NEW_TABLES}')
    efn, etab = _earlier_objects()
    for n in NEW_FUNCS:
        if n in efn:
            bad.append(f'migration: {n} exists in an earlier migration (this run adds only)')
    for n in NEW_TABLES:
        if n in etab:
            bad.append(f'migration: table {n} exists in an earlier migration (this run adds only)')
    for m in re.finditer(r'(?im)^\s*(ALTER\s+TABLE|ALTER\s+FUNCTION|DROP\s+\w+|CREATE\s+(?:OR\s+REPLACE\s+)?(?:POLICY|TRIGGER|VIEW|RULE))\s+([^\s;]+)', mig):
        target = m.group(2).replace('public.', '')
        if not (m.group(1).upper().startswith('ALTER TABLE') and target in NEW_TABLES):
            bad.append(f'migration: {m.group(1)} {m.group(2)} (this run adds objects only)')
    for t in (T_SET, T_AUD):
        if f'REVOKE ALL ON TABLE {t} FROM PUBLIC, anon, authenticated, service_role;' not in mig:
            bad.append(f'{t}: REVOKE ALL from every API role missing')
        if f'ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;' not in mig:
            bad.append(f'{t}: row security not enabled')
    grants = [l for l in mig.split('\n') if l.startswith('GRANT ')]
    if grants != ["GRANT EXECUTE ON FUNCTION public.set_org_ai_connections(uuid, boolean) TO authenticated;",
                  "GRANT EXECUTE ON FUNCTION public.get_org_ai_connections(uuid) TO authenticated;"]:
        bad.append(f'migration: GRANT lines are {grants}')
    for fn in NEW_FUNCS:
        s = _stmt_in(mig, fn) or ''
        rv = [l for l in s.split('\n') if l.startswith('REVOKE ')]
        if len(rv) != 1 or not rv[0].endswith('FROM PUBLIC, anon, authenticated, service_role;'):
            bad.append(f'{fn}: not REVOKE ALL from PUBLIC, anon, authenticated, service_role')
    a = _stmt_in(mig, 'ai_connections_allowed') or ''
    if 'SECURITY INVOKER' not in a.split('\n')[1] or 'auth.uid()' in a or 'auth.' in prosrc(a or '$fn$$fn$'):
        bad.append('ai_connections_allowed: must be SECURITY INVOKER and read only its argument (no auth.uid())')
    for fn in ('set_org_ai_connections', 'get_org_ai_connections'):
        s = _stmt_in(mig, fn) or ''
        if "SECURITY DEFINER SET search_path = ''" not in s:
            bad.append(f'{fn}: not SECURITY DEFINER with an empty search_path')
        if s.count(MEMBER_CHECK) != 1:
            bad.append(f'{fn}: the member check is not the shared block byte for byte')
        try:
            order = [s.index(GUARD_SIGNED_IN), s.index(GUARD_SUPPORT), s.index("  IF p_org IS NULL"), s.index(MEMBER_CHECK),
                     s.index('public.org_ai_connection_settings ')]
            if order != sorted(order):
                bad.append(f'{fn}: a refusal runs after the table is touched')
        except ValueError as e:
            bad.append(f'{fn}: a guard is missing ({e})')
        for line in s.split('\n'):
            if "'ok', false" in line and not re.fullmatch(r"\s*RETURN jsonb_build_object\('ok', false, 'error', '[a-z_]+'\);\s*(/\*[A-Z:_a-z]+\*/)?", line):
                bad.append(f'{fn}: a refusal answers more than ok and error: {line.strip()[:80]}')
    g = _stmt_in(mig, 'get_org_ai_connections') or ''
    for word in ('INSERT ', 'UPDATE ', 'DELETE '):
        if word in g:
            bad.append(f'get_org_ai_connections: writes ({word.strip()})')
    if GET_DEFAULT not in g:
        bad.append('get_org_ai_connections: no row is not read as on')
    # the lock is held before anything is read (a race between two sessions cannot be shown inside one call: a session never
    # waits for its own lock, so the order of the statements is what is checked)
    top = H1.statements(rb)
    want_lock = ('LOCK TABLE public.organizations, auth.users, public.org_ai_connection_settings, public.org_ai_connection_settings_audit'
                 ' IN ACCESS EXCLUSIVE MODE;')
    if top[:2] != ["SET LOCAL lock_timeout = '3s';", want_lock] or not top[2].startswith('DO $pre4297p1rb$'):
        bad.append('rollback: does not start with lock_timeout, then ACCESS EXCLUSIVE on organizations, auth.users and both switch tables in that order, then the pre-check')
    order = [rb.find(x) for x in (RB_LOCK, RB_OFF, '$pre4297p1rb$;', RB_HOLD, RB_COPY, RB_DROP, RB_POST)]
    if -1 in order or order != sorted(order):
        bad.append('rollback: lock, count and acknowledgement, copy, drop, post-check are not all there in that order')
    for t in (HOLD_SET, HOLD_AUD):
        if re.findall(r'(?m)^GRANT .*', rb) or f'REVOKE ALL ON TABLE {t} FROM PUBLIC, anon, authenticated, service_role;' not in rb \
                or f'ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;' not in rb or re.search(r'(?m)^\s*(?:DROP TABLE|TRUNCATE|DELETE FROM|UPDATE)\b[^;]*' + re.escape(t) + r'\b', rb):
            bad.append(f'rollback: {t} is not private, or is not only appended to')
    if '_rollback_4297' in mig:
        bad.append('migration: names a holding table')
    # harness
    hs = {p: t for p, t in files.items() if '/harness-4297-' in p}
    if len(hs) != len(CALLS):
        bad.append(f'harness: {len(hs)} files, expected {len(CALLS)}')
    committed = f"('mig', {H1.arr(H1.statements(MIGRATION), '$m$')})"
    for p, t in files.items():
        if p != MIG:
            bad += pg_temp_problems(p, t)
    for p, t in hs.items():
        own = H1.harness_own(t)
        for m in re.finditer(r'\b(UPDATE|DELETE FROM)\s+' + H1.TABLE + r'([^;]*);', own):
            w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
            cond = w.group(1) if w else ''
            if not (re.fullmatch(r'\s*id\s*', cond) or 'pg_temp.' in cond):
                bad.append(f'{p}: not keyed to rows of this call: {m.group(0)[:120]!r}')
        if 'COMMIT' in re.sub(r'ON COMMIT DROP|COMMITTED', '', own):
            bad.append(f'{p}: COMMIT in the harness')
        if not own.rstrip().endswith('$;') or f"RAISE EXCEPTION '{MARK}" not in own:
            bad.append(f'{p}: does not end in the answer RAISE')
        if t.count(committed) != 1:
            bad.append(f'{p}: the stored migration is not the committed one')
        if t.count('applied := pg_temp.run(' + MIG_REF) != t.count('CREATE FUNCTION pg_temp.u_'):
            bad.append(f'{p}: a unit does not apply the committed migration first')
        for m in re.finditer(r'(?s)CREATE FUNCTION (pg_temp\.\w+)\([^)]*\)[^$]*?LANGUAGE sql[^$]*?\$h\$(.*?)\$h\$', own):
            if re.search(r'ai_connections_allowed|org_ai_connection_settings|set_org_ai_connections|get_org_ai_connections', m.group(2)):
                bad.append(f'{p}: LANGUAGE sql helper {m.group(1)} names an object the migration adds')
    for call, (_, fname) in CALLS.items():
        t = hs.get(f'{REL}/{fname}', '')
        if re.findall(r"statement_timeout = '(\w+)'", t) != [f'{TIMEOUT_S[call]}s']:
            bad.append(f'{fname}: statement_timeout is not {TIMEOUT_S[call]}s, once')
    names = check_names()
    if len(set(names)) != len(names):
        bad.append('duplicate check names')
    for u, (_, _, red) in mutations().items():
        for c in red:
            if c not in names:
                bad.append(f'{u}: names a check that does not exist: {c}')
    return bad


# ------------------------------------------------------------------------------------------------ footprint, judge, selftest
def footprint():
    text = '\n'.join(harness_files().values())
    own = H1.harness_own(text)
    ins = sorted({m.group(1) for m in re.finditer(r'\bINSERT\s+INTO\s+' + H1.TABLE, own)})
    upd = sorted({m.group(1) for m in re.finditer(r'(?<!DO )\bUPDATE\s+' + H1.TABLE, own)})
    dele = sorted({m.group(1) for m in re.finditer(r'\bDELETE\s+FROM\s+' + H1.TABLE, own)})
    return '\n'.join([
        f'calls: {len(CALLS)} (send order: ' + ', '.join(f'{c} {f}' for c, (_, f) in CALLS.items()) + '); each ends in RAISE (rolled back)',
        'harness writes directly (INSERT): ' + ', '.join(ins),
        'harness writes directly (UPDATE): ' + ', '.join(upd),
        'harness writes directly (DELETE): ' + ', '.join(dele),
        'product functions called (T1 fixture and chain): mcp_register_client, assign_member_addon, set_my_cloud_autosave, mcp_authorize_begin,'
        ' mcp_authorize_view, mcp_authorize_approve, mcp_exchange_code (write mcp_oauth_clients, member_addons, cloud_autosave_settings,'
        ' mcp_authorization_requests, mcp_authorization_codes, mcp_connections, mcp_tokens, mcp_rate_counters and what those write)',
        'product functions under test: set_org_ai_connections (writes org_ai_connection_settings, org_ai_connection_settings_audit),'
        ' get_org_ai_connections, ai_connections_allowed (read)',
        'locks: the fixture UPDATE of the mcp_settings row (row lock until the call ends); the shared mcp_rate_counters row reg_all, bumped by'
        ' mcp_register_client (row lock until the call ends: another app registration waits); the migration per unit: SHARE ROW EXCLUSIVE on'
        ' public.organizations and auth.users (foreign keys) until the unit is undone; the rollback, in a unit where it runs: ACCESS EXCLUSIVE on'
        ' the two new tables and on public.organizations and auth.users (DROP of their foreign keys) until the unit is undone',
        'every rollback run, refused ones included, takes that lock on public.organizations, auth.users and both switch tables as its first step',
        f'the rollback creates and fills {HOLD_SET} and {HOLD_AUD} (undone with the unit)',
        'the rollback under test (per unit, rolled back): DROP of the three new functions and the two new tables; DELETE FROM'
        ' supabase_migrations.schema_migrations (0 rows: the units apply the migration without its ledger row), RowExclusive on that table',
        f'the migration under test (per unit, rolled back): {", ".join(NEW_TABLES)} and {", ".join(NEW_FUNCS)}; no existing object',
        'tables a call file writes (derived, embedded migration and rollback included): ' + ', '.join(sorted(written_tables(harness_files()))),
    ])


def unwrap(text):
    """the sender's saved file as text: a line that is the Management API's JSON body {"message": "..."} becomes its message
    (line by line, so that answers of several calls may stand in one file); every other line stays"""
    out = []
    for line in text.replace('\r\n', '\n').split('\n'):
        try:
            body = json.loads(line)
        except ValueError:
            body = None
        out.append(body['message'] if isinstance(body, dict) and isinstance(body.get('message'), str) else line)
    return '\n'.join(out)


def _metas(text):
    """(every readable answer of the file, the problems)"""
    text, out, bad = unwrap(text), [], []
    for m in re.finditer(MARK + r'\s+(?=\{)', text):
        try:
            out.append(json.JSONDecoder().raw_decode(text, m.end())[0])
        except ValueError as e:
            bad.append(f'unreadable answer: {e}')
    return out, bad


def _answers(text):
    found, bad = _metas(text)
    out = {}
    for a in found:
        meta = a.get('meta', {})
        if meta.get('migration_md5') != MIG_MD5:
            bad.append(f"migration md5 {meta.get('migration_md5')} is not {MIG_MD5}")
        if meta.get('call') in out:
            bad.append(f"{meta.get('call')}: answered more than once in this file")
        out[meta.get('call')] = a.get('units', {})
    return out, bad


def timing_lines(text):
    out = []
    for a in _metas(text)[0]:
        m = a.get('meta', {})
        out.append(f"{m.get('call')}: total_s {m.get('total_s')}; fixture_ms {m.get('fixture_ms')}; unit_ms {json.dumps(m.get('unit_ms'))};"
                   f" exclusive_ms {json.dumps(m.get('exclusive_ms'))}")
    return out


def report(text, only=None):
    """(exit code, the lines `judge` prints): the timings, the verdict, then every problem"""
    probs, lines = judge(text, only), timing_lines(text)
    if not probs:
        return 0, lines + ['s0: structure OK' if only == 's0' else 'BACKLOG-4297 P1 controls: OK (clean all PASS; every mutation unit red on its checks)']
    what = f'{only}: ' + ('structure ' if only == 's0' else '') if only else 'BACKLOG-4297 P1 controls: '
    units = _answers(text)[0].get(only) if only else None
    errs = [v for v in units.values() if isinstance(v, str) and v.startswith('ERROR ')] if isinstance(units, dict) else []
    if errs and len(errs) == len(units):
        states = ', '.join(sorted({e.split(' ')[1] for e in errs}))
        verdict = f'{what}RED: every unit errored ({", ".join(sorted(units))}), {states}'
    else:
        verdict = f'{what}RED: {len(probs)} problem(s)'
    return 1, lines + [verdict] + probs


def judge(text, only=None):
    names = check_names()
    muts = mutations()
    calls, bad = _answers(text)
    if any(re.search(r'\bHTTP 200\b', l) and MARK not in l for l in text.split('\n')):
        bad.append('HTTP 200 in the saved answers: a call COMMITTED. Stop and report')
    if not calls:
        return bad + ['no CONTROLS-ANSWER in the answer']
    want_calls = [only] if only else list(CALLS)
    for call in want_calls:
        units = calls.get(call)
        if not isinstance(units, dict):
            bad.append(f'{call}: no answer')
            continue
        for u in ['clean'] + CALLS[call][0]:
            got = units.get(u)
            if not isinstance(got, dict):
                bad.append(f'{call} {u}: {str(got)[:200]}')
                continue
            if u == 'clean':
                bad += [f'{call} clean: {c} missing' for c in names if c not in got]
                bad += [f'{call} clean: {c} {got[c][:200]}' for c in names if c in got and got[c] != 'PASS']
            else:
                if got.get('T_applied') != 'PASS':
                    bad.append(f'{call} {u}: the variant did not apply ({str(got.get("T_applied"))[:120]})')
                for c in muts[u][2]:
                    if got.get(c) == 'PASS':
                        bad.append(f'{call} {u}: {c} stayed green (not a control)')
                    elif c not in got:
                        bad.append(f'{call} {u}: {c} missing')
    if only is None:
        extra = sorted(set(calls) - set(CALLS))
        bad += [f'unknown call {c}' for c in extra]
    return bad


def postcheck_plants():
    """(what, the post-check text, the words of a problem)"""
    one = lambda old, new: edit(POSTCHECK, old, new, 'post-check plant')
    row = lambda name: next(l for l in POSTCHECK.split('\n') if l.startswith(f"    ('{name}'"))
    return [('one grant altered in the expectation', POSTCHECK.replace(row('set_org_ai_connections exact grants'),
                row('set_org_ai_connections exact grants').replace("ARRAY['authenticated:EXECUTE']", "ARRAY['anon:EXECUTE', 'authenticated:EXECUTE']")), 'lacks the check'),
            ('a table grant accepted', POSTCHECK.replace(row('org_ai_connection_settings exact grants'),
                row('org_ai_connection_settings exact grants').replace('= ARRAY[]::text[])', "= ARRAY['service_role:SELECT']::text[])")), 'lacks the check'),
            ('a check removed', one(row('_mcp_impersonating unchanged') + '\n', ''), 'lacks the check'),
            ('the column default flipped', one('boolean not null default true', 'boolean not null default false'), 'lacks the check'),
            ('a write added', one('FROM (VALUES', 'INTO TEMP zz FROM (VALUES'), 'not read-only'),
            ('a call that is not on the list', one('SELECT bool_and(', "SELECT pg_catalog.set_config('a', 'b', false), bool_and("), 'not on the read-only list'),
            ('a second statement', POSTCHECK + 'SELECT 1;\n', 'not one SELECT')]


def static_plants():
    base = all_files()
    mk, rk = MIG, f'{REL}/rollback-{V}.sql'
    h0 = f'{REL}/{CALLS["s0"][1]}'
    sub = lambda k, old, new: {**base, k: edit(base[k], old, new, 'plant')}
    return [
        ('setter granted to anon', sub(mk, 'GRANT EXECUTE ON FUNCTION public.set_org_ai_connections(uuid, boolean) TO authenticated;\n',
                                       'GRANT EXECUTE ON FUNCTION public.set_org_ai_connections(uuid, boolean) TO authenticated, anon;\n')),
        ('predicate granted to authenticated', sub(mk, "REVOKE ALL ON FUNCTION public.ai_connections_allowed(uuid) FROM PUBLIC, anon, authenticated, service_role;\n",
                                                   "REVOKE ALL ON FUNCTION public.ai_connections_allowed(uuid) FROM PUBLIC, anon, authenticated, service_role;\n"
                                                   "GRANT EXECUTE ON FUNCTION public.ai_connections_allowed(uuid) TO authenticated;\n")),
        ('predicate reads auth.uid()', sub(mk, "WHERE m.user_id = p_user ", "WHERE m.user_id = auth.uid() ")),
        ('predicate SECURITY DEFINER', sub(mk, "RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER", "RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER")),
        ('member check drifted in the getter', {**base, mk: base[mk].replace(
            "  -- the setter's member check, byte for byte\n" + MEMBER_CHECK,
            "  -- the setter's member check, byte for byte\n" + MEMBER_CHECK.replace("('admin', 'it_admin')", "('admin', 'it_admin', 'broker')"), 1)}),
        ('support guard removed from the setter', {**base, mk: base[mk].replace(SETTER, SETTER.replace(GUARD_SUPPORT, ''), 1)}),
        ('table revoke missing', sub(mk, f'REVOKE ALL ON TABLE {T_AUD} FROM PUBLIC, anon, authenticated, service_role;\n', '')),
        ('an existing function replaced', sub(mk, '-- ============================================================================ post-check\n',
                                              'CREATE OR REPLACE FUNCTION public._mcp_enter(p bytea)\nRETURNS void LANGUAGE sql AS $fn$ SELECT 1 $fn$;\n'
                                              '-- ============================================================================ post-check\n')),
        ('an existing table altered', sub(mk, '-- ============================================================================ post-check\n',
                                          'ALTER TABLE public.org_ai_settings ADD COLUMN x boolean;\n'
                                          '-- ============================================================================ post-check\n')),
        ('a refusal that leaks the state', sub(mk, "    RETURN jsonb_build_object('ok', false, 'error', 'invalid_input');\n  END IF;\n  -- the setter's",
                                               "    RETURN jsonb_build_object('ok', false, 'error', 'invalid_input', 'on', v_on);\n  END IF;\n  -- the setter's")),
        ('rollback off-row refusal removed', sub(rk, RB_OFF, '')),
        ('rollback drop removed', sub(rk, RB_DROP, '')),
        ('rollback without the lock', sub(rk, RB_LOCK, '')),
        ('rollback locking after the check', {**base, rk: edit(edit(base[rk], RB_LOCK, '', 'plant'), RB_HOLD, RB_LOCK + RB_HOLD, 'plant')}),
        ('rollback locking the switch tables before organizations', sub(rk, RB_LOCK, f'LOCK TABLE {T_SET}, {T_AUD}, public.organizations, auth.users IN ACCESS EXCLUSIVE MODE;\n')),
        ('rollback locking the settings table only', sub(rk, RB_LOCK, RB_LOCK.replace(f', {T_AUD}', ''))),
        ('rollback with a lock that lets readers and writers in', sub(rk, RB_LOCK, RB_LOCK.replace('ACCESS EXCLUSIVE', 'ACCESS SHARE'))),
        ('rollback without the copy', sub(rk, RB_COPY, '')),
        ('rollback holding table readable', {**base, rk: base[rk] + f'GRANT SELECT ON TABLE {HOLD_SET} TO authenticated;\n'}),
        ('harness commits', {**base, h0: base[h0].replace("-- harness helpers", "COMMIT;\n-- harness helpers", 1)}),
        ('harness sql helper names the table', {**base, h0: base[h0].replace(
            "CREATE FUNCTION pg_temp.active_conns(u text)",
            "CREATE FUNCTION pg_temp.bad(o text) RETURNS bigint LANGUAGE sql VOLATILE AS $h$ SELECT count(*) FROM public.org_ai_connection_settings $h$;\n"
            "CREATE FUNCTION pg_temp.active_conns(u text)", 1)}),
    ]


def pg_temp_plants():
    """each must be the one and only problem, in these words"""
    base = all_files()
    h0 = f'{REL}/{CALLS["s0"][1]}'
    t = base[h0]
    i = once(t, 'CREATE FUNCTION pg_temp.keys(', 'keys helper')
    j = t.index('\n$h$;\n', i) + 6
    nth = lambda old, new: {**base, h0: t.replace(old, new, 1) if old in t else once(t, old, 'plant')}
    return [('the keys helper removed from s0', {**base, h0: t[:i] + t[j:]}, 'calls pg_temp.keys with 1 argument(s) in 2 place(s), defined not at all'),
            ('a call with one argument too many', nth("pg_temp.cs('OT') IS FALSE", "pg_temp.cs('OT', 1) IS FALSE"),
             'calls pg_temp.cs with 2 argument(s) in 1 place(s), defined 1 argument(s)'),
            ('a call to an unknown name in a DO block', nth("  PERFORM pg_temp.put('RUN'", "  PERFORM pg_temp.putt('RUN'"),
             'calls pg_temp.putt with 2 argument(s) in 1 place(s), defined not at all')]


def version_plants():
    """(what, the files, the migrations folder or None for the real one, the words of a problem)"""
    base = all_files()
    ap, rk, pc = f'{REL}/apply-{V}.sql', f'{REL}/rollback-{V}.sql', PC_P
    W = '20261228100000'   # the version this migration had before it was renumbered
    sub = lambda k, old, new: {**base, k: edit(base[k], old, new, 'version plant')}
    moved = lambda k: {(p.replace(V, W) if p == k else p): t for p, t in base.items()}
    return [('the migration file under another version', moved(MIG), None, 'migration file name says'),
            ('the apply file under another version', moved(ap), None, 'apply file name says'),
            ('the rollback file under another version', moved(rk), None, 'rollback file name says'),
            ('the post-check file under another version', moved(pc), None, 'post-check file name says'),
            ('the post-check reading another version', sub(pc, f"m.version = '{V}'", f"m.version = '{W}'"), None, 'post-check ledger row says'),
            ('the pre-check on another version', sub(MIG, f"m WHERE m.version = '{V}'", f"m WHERE m.version = '{W}'"), None, 'migration pre-check says'),
            ('the ledger INSERT of another version', sub(ap, f"VALUES ('{V}'", f"VALUES ('{W}'"), None, 'apply ledger INSERT says'),
            ('the rollback DELETE of another version', sub(rk, f"WHERE version = '{V}'", f"WHERE version = '{W}'"), None, 'rollback ledger DELETE says'),
            ('the rollback refusing from an earlier version on', sub(rk, f"m.version > '{V}'", f"m.version > '{W}'"), None, 'the rollback refuses for later versions'),
            ('the migration requiring an independent version', sub(MIG, 'SET LOCAL lock_timeout', "-- needs 20261229100000\nSET LOCAL lock_timeout"), None, 'names other versions'),
            ('the old file left in the migrations folder', base, [f'{W}_{NAME}.sql', f'{V}_{NAME}.sql'], 'the migrations folder holds')]


def selftest(green_ok=False):
    names = check_names()
    muts = mutations()
    good = {}
    for call, (grp, _) in CALLS.items():
        units = {'clean': {c: 'PASS' for c in names}}
        for u in grp:
            units[u] = {c: ('FAIL: x' if c in muts[u][2] else 'PASS') for c in names}
        good[call] = units
    wrap = lambda calls, m=MIG_MD5: '\n'.join('ERROR: P0001: ' + MARK + ' ' + json.dumps({'meta': {'call': c, 'migration_md5': m}, 'units': u})
                                              for c, u in calls.items())
    first = CALLS['c1'][0][0]
    cases = [('a good answer', wrap(good), None, False),
             ('s0 alone, judged as s0', wrap({'s0': good['s0']}), 's0', False),
             ('s0 alone, judged as every call', wrap({'s0': good['s0']}), None, True),
             ('another migration md5', wrap(good, '0' * 32), None, True),
             ('a clean check red', wrap({**good, 'c2': {**good['c2'], 'clean': {**good['c2']['clean'], 'C_two_other_off': 'FAIL: ok'}}}), None, True),
             ('a mutation that stays green', wrap({**good, 'c1': {**good['c1'], first: {c: 'PASS' for c in names}}}), None, not green_ok),
             ('a variant that did not apply', wrap({**good, 'c1': {**good['c1'], first: {**good['c1'][first], 'T_applied': 'FAIL: ERR'}}}), None, True),
             ('a unit errored', wrap({**good, 'c3': {**good['c3'], 'M_pred_on_wins': 'ERROR 42601 x'}}), None, True),
             ('a check missing', wrap({**good, 'c1': {**good['c1'], 'clean': {k: v for k, v in good['c1']['clean'].items() if k != 'C_rb_runs'}}}), None, True),
             ('no answer', 'kt-sql: HTTP 200', None, True)]
    if green_ok:
        print('NEGATIVE CONTROL: a mutation unit that stays green is expected to be judged fine; this selftest must exit 1')
    wrong = 0
    for what, text, only, expect_bad in cases:
        got = bool(judge(text, only))
        ok = got == expect_bad
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (' (problems found)' if got else ' (clean)'))
    # the real saved answer of 2026-12-24 (the sender's file, untouched): its own text decides, not "some problem found"
    raw = rd(RAW_S0)
    # (that call carried this migration under its earlier version 20261228100000, so its md5 is refused as well)
    want = ['s0: structure RED: every unit errored (M_pred_always_true, clean), 42883',
            f'migration md5 9ba3c53eb3a0dd67b91172760d87ff82 is not {MIG_MD5}',
            's0 clean: ERROR 42883 function pg_temp.keys(jsonb) does not exist',
            's0 M_pred_always_true: ERROR 42883 function pg_temp.keys(jsonb) does not exist']
    # the same sender shape around a good answer must be read as good
    body = lambda text: json.dumps({'message': 'Failed to run sql query: ' + text + '\nCONTEXT:  PL/pgSQL function inline_code_block line 19 at RAISE\n'}) + '\nkt-sql: HTTP 400\n'
    raws = [('the real s0 answer, as saved', report(raw, 's0')[0] == 1 and report(raw, 's0')[1][1:] == want),
            ('a good s0 answer in the same shape', report(body(wrap({'s0': good['s0']})), 's0')[0] == 0),
            ('all four calls appended to one file', report(''.join(body(wrap({c: u})) for c, u in good.items()))[0] == 0),
            ('a good answer beside an HTTP 200 line', report(body(wrap({'s0': good['s0']})) + 'kt-sql: HTTP 200\n', 's0')[0] == 1),
            ('the same call twice in one file', report(body(wrap({'s0': good['s0']})) * 2, 's0')[0] == 1)]
    for what, ok in raws:
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + 'raw file: ' + what)
    # every named check of every mutant alone staying green is caught
    one = [(call, u, c) for call, (grp, _) in CALLS.items() for u in grp for c in muts[u][2]]
    missed = [f'{u}: only {c} stays green' for call, u, c in one
              if not judge(wrap({**good, call: {**good[call], u: {**good[call][u], c: 'PASS'}}}))]
    wrong += len(missed)
    print(f'ok  each named check alone staying green is caught ({len(one)} plants)' if not missed else 'BAD ' + '; '.join(missed))
    # every mutation applied: its text differs from the committed statement(s) it stands on
    base_lines = set(MIGRATION.split('\n')) | set(ROLLBACK.split('\n'))
    for u, (stmt, rb, red) in muts.items():
        text = stmt if stmt else rb
        diff = [l for l in text.split('\n') if l.strip() and l not in base_lines]
        if not red or (stmt == '' and rb == ROLLBACK) or (stmt and not diff):
            wrong += 1
            print(f'BAD {u}: the mutation did not apply')
            continue
        if stmt == '':
            gone = [l for l in ROLLBACK.split('\n') if l.strip() and l not in rb.split('\n')]
            what = [f'+ {l.strip()[:100]}' for l in diff[:1]] + [f'- {l.strip()[:100]}' for l in gone[:1]]
            if not what:
                wrong += 1
            print(('MUTATION APPLIED ' if what else 'BAD no line changed ') + f"{u}: {' | '.join(what)}")
        else:
            print(f'MUTATION APPLIED {u}: {diff[0].strip()[:110]}')
    readme = rd(README)
    plant_rm = readme.replace('supabase_migrations.schema_migrations', 'the ledger')
    assert plant_rm != readme, 'README plant did not apply'
    got = static_problems(all_files(), plant_rm)
    wrong += 0 if got else 1
    print(('STATIC RED ' if got else 'BAD static stayed green: ') + 'README omits supabase_migrations.schema_migrations' + (f': {got[0][:100]}' if got else ''))
    for what, plant, say in pg_temp_plants():
        got = static_problems(plant)
        ok = len(got) == 1 and say in got[0]
        wrong += 0 if ok else 1
        print(('STATIC RED ' if ok else 'BAD static: ') + what + f': {got}'[:200])
    for what, plant, say in postcheck_plants():
        assert plant != POSTCHECK, ('the post-check plant did not apply', what)
        got = postcheck_problems(plant, MIGRATION)
        ok = any(say in g for g in got)
        wrong += 0 if ok else 1
        print(('POSTCHECK RED ' if ok else 'BAD postcheck: ') + what + f': {got}'[:180])
    for what, plant, disk, say in version_plants():
        got = version_problems(plant, disk)
        ok = any(say in g for g in got)
        wrong += 0 if ok else 1
        print(('VERSION RED ' if ok else 'BAD version: ') + what + f': {got}'[:200])
    for what, plant in static_plants():
        got = static_problems(plant)
        ok = bool(got)
        wrong += 0 if ok else 1
        print(('STATIC RED ' if ok else 'BAD static stayed green: ') + what + (f': {got[0][:100]}' if got else ''))
    print(f"post-check: {POSTCHECK.count(chr(10) + '    (' + chr(39))} checks")
    print(f'checks per unit: {len(names)}; mutation units: {len(muts)}; calls: {len(CALLS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def main(argv):
    got_h, got_f = md5(H1.HELPERS), md5(H1.FIXTURES)
    if (got_h, got_f) != (H1_HELPERS_MD5, H1_FIXTURES_MD5):
        print(f'backlog-4276/harness_t1.py helpers or fixtures changed (helpers {got_h}, fixtures {got_f}): STOP, re-read them and re-pin')
        return 1
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'write':
        files = all_files()
        os.makedirs(os.path.join(REPO, REL), exist_ok=True)
        for p, t in files.items():
            with open(os.path.join(REPO, p), 'w', encoding='utf-8') as f:
                f.write(t)
            print(f'wrote {p} ({md5(t)})')
        bad = static_problems(files)
        print('\n'.join(bad) if bad else 'static rules: OK')
        return 1 if bad else 0
    if cmd == 'check':
        files = all_files()
        bad = []
        for p, t in files.items():
            fp = os.path.join(REPO, p)
            if not os.path.exists(fp) or open(fp, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen.py writes')
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        for fn, v in POST_PINS.items():
            print(f'{fn:28} post {v}')
        for sig, v in DEP_PINS.items():
            print(f'{sig:28} dep  {v}')
        print(f'migration file md5 {MIG_MD5}; rollback md5 {md5(ROLLBACK)}')
        return 0
    if cmd == 'footprint':
        print(footprint())
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        only = argv[3] if len(argv) == 4 else None
        if only is not None and only not in CALLS:
            print(f'unknown call {only}')
            return 2
        code, lines = report(open(argv[2], encoding='utf-8').read(), only)
        print('\n'.join(lines))
        return code
    if cmd == 'selftest':
        return selftest('--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
