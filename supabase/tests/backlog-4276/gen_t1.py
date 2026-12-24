#!/usr/bin/env python3
"""BACKLOG-4276 PR-1 (T1): migration 20261220150000 "team settings" and its rolled-back controls.

Writes (python3 -I gen_t1.py):
  supabase/migrations/20261220150000_backlog_4276_team_settings.sql   the migration
  supabase/tests/backlog-4276/apply-20261220150000.sql                the migration text unchanged, then its ledger row
  supabase/tests/backlog-4276/rollback-20261220150000.sql             the five replaced statements back byte for byte
  supabase/tests/backlog-4276/harness-4276t1-controls.sql             ONE rolled-back call: controls C8, C12, connect
                                                                      rules, personal-tool gate, rerun, rollback; one
                                                                      unit per named mutation (WRITTEN, NOT SENT)

The five replaced function statements are taken from the migration that last wrote each one and changed only by the
anchored edits in EDITS (an anchor that does not match exactly once stops this script). Each source body's md5(prosrc)
is computed here and must equal the pin an earlier post-check already holds (PRE_PINS).

  python3 -I gen_t1.py                 write the files
  python3 -I gen_t1.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_t1.py bodies          every body md5 (pre and post)
  python3 -I gen_t1.py footprint       what the harness call writes (tables, functions), for the send note
  python3 -I gen_t1.py judge <answer>  verdict on a saved CONTROLS answer
  python3 -I gen_t1.py selftest        planted answers and every mutation proven to apply
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4276'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"

V = '20261220150000'
NAME = 'backlog_4276_team_settings'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
T2 = '20261220160000'  # BACKLOG-4276 T2 (claimed, 247 row 8b0944d2): this rollback refuses while it is applied

M_OAUTH = 'supabase/migrations/20261112170000_backlog_4238_mcp_oauth_server.sql'
M_TODO = 'supabase/migrations/20261118130000_backlog_4263_mcp_todo_write_tools.sql'
M_CONSENT = 'supabase/migrations/20261220100000_backlog_4271_message_consent.sql'
M_IDP = 'supabase/migrations/20261020160000_backlog_4012_idp_join_guard.sql'


def once(hay, needle, what):
    n = hay.count(needle)
    if n != 1:
        raise SystemExit(f'{what}: the anchor matches {n} times, not once: STOP')
    return hay.index(needle)


def edit(text, old, new, what):
    once(text, old, what)
    return text.replace(old, new)


def statement(path, fn, dollar='$fn$'):
    """the last CREATE OR REPLACE FUNCTION public.<fn>( statement of a migration, through its closing dollar-quote line,
    plus the REVOKE / GRANT lines right after it that name the function"""
    t = rd(path)
    head = f'CREATE OR REPLACE FUNCTION public.{fn}('
    i = t.rindex(head)
    end = f'\n{dollar};\n'
    j = t.index(end, i) + len(end)
    out = t[i:j]
    for line in t[j:].split('\n'):
        if (line.startswith('REVOKE ') or line.startswith('GRANT ')) and f'public.{fn}(' in line:
            out += line + '\n'
        else:
            break
    return out


def prosrc(stmt, dollar='$fn$'):
    a = stmt.index(dollar) + len(dollar)
    b = stmt.rindex(dollar)
    return stmt[a:b]


# ------------------------------------------------------------------------------------------------ replaced statements
SIG = {
    '_mcp_granted_scope': 'public._mcp_granted_scope(text)',
    'mcp_authorize_begin': 'public.mcp_authorize_begin(text,text,text,text,text,text,text,text,bytea,bytea)',
    'mcp_authorize_view': 'public.mcp_authorize_view(text,bytea)',
    'mcp_authorize_approve': 'public.mcp_authorize_approve(text,bytea,text,bytea)',
    '_mcp_enter': 'public._mcp_enter(bytea,text,text)',
}
SRC = {'_mcp_granted_scope': M_TODO, 'mcp_authorize_begin': M_TODO, 'mcp_authorize_view': M_CONSENT,
       'mcp_authorize_approve': M_CONSENT, '_mcp_enter': M_OAUTH}
# the pins earlier post-checks hold for these bodies (approve and view: 20261220100000's own post-check; begin and
# _mcp_granted_scope: backlog-4263-prod post-checks; _mcp_enter: backlog-4272-held-prod/postcheck-20261112170000.sql)
PRE_PINS = {'mcp_authorize_approve': '0cf729fcc4795b7c96d9df228db60631', 'mcp_authorize_view': '5b84c7d1ba227dc5d470642d75a2f28c',
            'mcp_authorize_begin': '98521f85e9e1d42c38f3f2e4f5fa743b', '_mcp_granted_scope': '4f7bb0215e9cab1bc998eeedd017bd3d',
            '_mcp_enter': 'f7add9ef223d29ebc1324bcf5ba93cd9'}
OLD = {fn: statement(SRC[fn], fn) for fn in SIG}
for _fn, _pin in PRE_PINS.items():
    assert md5(prosrc(OLD[_fn])) == _pin, (_fn, md5(prosrc(OLD[_fn])), 'the source body is not the pinned one')
# functions this file calls but does not change: pinned in the pre-check
DEP_SRC = {'public._org_feature_allowed(uuid,text)': (M_IDP, '_org_feature_allowed', '$function$'),
           'public._mcp_impersonating(uuid)': (M_OAUTH, '_mcp_impersonating', '$fn$'),
           'public._mcp_refuse(text)': (M_OAUTH, '_mcp_refuse', '$fn$'),
           'public._mcp_entitlement_now()': (M_OAUTH, '_mcp_entitlement_now', '$fn$')}
DEP_PINS = {sig: md5(prosrc(statement(p, fn, d), d)) for sig, (p, fn, d) in DEP_SRC.items()}
# _org_feature_allowed: 20261112200000 (BACKLOG-3513) pins the same body
assert DEP_PINS['public._org_feature_allowed(uuid,text)'] == 'fc1007396cdff5e197012dd542888a6a', DEP_PINS

# name -> [(old, new)]: each anchor must match exactly once in that statement
EDITS = {
    '_mcp_granted_scope': [
        ("  SELECT CASE WHEN p_requested = 'mcp:todos' AND public._mcp_writes_on() THEN 'mcp:todos' ELSE 'mcp:read' END   /*SCOPE:grant*/\n",
         "  SELECT CASE WHEN p_requested = 'mcp:todos' AND public._mcp_writes_on() THEN 'mcp:todos'\n"
         "              WHEN p_requested = 'mcp:team' THEN 'mcp:team'                                    /*SCOPE:team*/\n"
         "              ELSE 'mcp:read' END   /*SCOPE:grant*/\n")],
    'mcp_authorize_begin': [
        ("  IF p_scope IS NULL OR p_scope NOT IN ('mcp:read', 'mcp:todos') THEN                           /*SCOPE:accepted*/\n",
         "  IF p_scope IS NULL OR p_scope NOT IN ('mcp:read', 'mcp:todos', 'mcp:team') THEN               /*SCOPE:accepted*/\n")],
    'mcp_authorize_view': [
        ("  v_nonce := public._mcp_b64url(",
         "  -- BACKLOG-4276 T1: a request for 'mcp:team' is shown only to a caller who may have team tools now; any other\n"
         "  -- caller is refused, never shown another scope instead. Approve checks again.\n"
         "  IF (SELECT r.scope FROM public.mcp_authorization_requests r WHERE r.id = p_request_id) = 'mcp:team'   /*TEAM:view_read*/\n"
         "     AND public._mcp_team_connect_ok() IS NOT TRUE THEN                                          /*TEAM:view_check*/\n"
         "    RETURN public._mcp_refuse('not_entitled');\n"
         "  END IF;\n"
         "  v_nonce := public._mcp_b64url(")],
    'mcp_authorize_approve': [
        ("  v_lt   text;\nBEGIN\n", "  v_lt   text;\n  v_team boolean;\nBEGIN\n"),
        ("  IF (SELECT s.connect_requires_cloud FROM public.mcp_settings s WHERE s.id) IS NOT FALSE\n"
         "     AND (public._mcp_entitlement_now() -> 'entitled') IS DISTINCT FROM to_jsonb(true) THEN\n"
         "    RETURN public._mcp_refuse('not_entitled');\n"
         "  END IF;\n",
         "  -- BACKLOG-4276 T1: a request that recorded 'mcp:team' (team tools only, no personal data) needs no Keepr Cloud;\n"
         "  -- it needs a caller who may have team tools now. Every other request keeps the Keepr Cloud rule. The scope is\n"
         "  -- read here without a lock; the UPDATE below approves the request only while its scope is on the same side.\n"
         "  v_team := (SELECT r.scope FROM public.mcp_authorization_requests r WHERE r.id = p_request_id) IS NOT DISTINCT FROM 'mcp:team';   /*TEAM:read*/\n"
         "  IF v_team THEN\n"
         "    IF public._mcp_team_connect_ok() IS NOT TRUE THEN                                           /*TEAM:check*/\n"
         "      RETURN public._mcp_refuse('not_entitled');\n"
         "    END IF;\n"
         "  ELSIF (SELECT s.connect_requires_cloud FROM public.mcp_settings s WHERE s.id) IS NOT FALSE   /*TEAM:cloud*/\n"
         "     AND (public._mcp_entitlement_now() -> 'entitled') IS DISTINCT FROM to_jsonb(true) THEN\n"
         "    RETURN public._mcp_refuse('not_entitled');\n"
         "  END IF;\n"),
        ("     AND r.message_email_days_shown IS NOT DISTINCT FROM v_ed                                    /*CONSENT:email*/\n",
         "     AND r.message_email_days_shown IS NOT DISTINCT FROM v_ed                                    /*CONSENT:email*/\n"
         "     AND (r.scope IS NOT DISTINCT FROM 'mcp:team') = v_team                                      /*TEAM:same*/\n")],
    '_mcp_enter': [
        ("     AND c.status = 'active'\n     AND c.resource = p_resource;\n",
         "     AND c.status = 'active'\n     AND c.resource = p_resource\n"
         "     -- BACKLOG-4276 T1: a connection granted 'mcp:team' reads no personal data: every tool that enters here\n"
         "     -- answers it as not connected, except get_status (which returns no personal data)\n"
         "     AND (c.scope IN ('mcp:read', 'mcp:todos') OR p_tool = 'get_status');                      /*TEAM:personal*/\n")],
}


def apply_edits(fn):
    s = OLD[fn]
    for k, (old, new) in enumerate(EDITS[fn]):
        s = edit(s, old, new, f'{fn} edit {k}')
    return s


NEW = {fn: apply_edits(fn) for fn in SIG}

# ------------------------------------------------------------------------------------------------ new statements
TEAM_OK = """CREATE OR REPLACE FUNCTION public._mcp_team_connect_ok()
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
  SELECT EXISTS (
    SELECT 1
      FROM public.organization_members m
      JOIN public.organizations o ON o.id = m.organization_id
      JOIN public.org_ai_settings s ON s.organization_id = m.organization_id
     WHERE m.user_id = auth.uid()                                                                  /*TEAMOK:caller*/
       AND m.role IN ('broker', 'admin', 'it_admin')                                               /*TEAMOK:role*/
       AND m.license_status = 'active'                                                             /*TEAMOK:active*/
       AND o.personal_owner_user_id IS NULL                                                        /*TEAMOK:brokerage*/
       AND s.team_tools_enabled                                                                    /*TEAMOK:switch*/
       AND coalesce(public._org_feature_allowed(m.organization_id, 'ai_team_tools'), false))      /*TEAMOK:plan*/
$fn$;
REVOKE ALL ON FUNCTION public._mcp_team_connect_ok() FROM PUBLIC, anon, authenticated, service_role;
"""

SETTER = """CREATE OR REPLACE FUNCTION public.set_org_ai_team_tools(p_org uuid, p_enabled boolean)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_uid uuid := auth.uid();
  v_old boolean;
  v_created boolean;
BEGIN
  IF v_uid IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');                             /*SET:signed_in*/
  END IF;
  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                         /*SET:support*/
    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');
  END IF;
  IF p_org IS NULL OR p_enabled IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'invalid_input');
  END IF;
  IF NOT EXISTS (SELECT 1
                   FROM public.organization_members m
                   JOIN public.organizations o ON o.id = m.organization_id
                  WHERE m.organization_id = p_org                                                /*SET:org*/
                    AND m.user_id = v_uid
                    AND m.role = 'admin'                                                         /*SET:admin*/
                    AND m.license_status = 'active'                                              /*SET:active*/
                    AND o.personal_owner_user_id IS NULL) THEN                                   /*SET:brokerage*/
    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');
  END IF;
  -- create the row, or wait for a concurrent call that is creating it; enabled_before is NULL only for the call that
  -- created the row. Otherwise read the row under a row lock (it exists now, so a concurrent call waits here and then
  -- reads this call's value), then change it.
  INSERT INTO public.org_ai_settings (organization_id, team_tools_enabled, updated_by, updated_at)
  VALUES (p_org, p_enabled, v_uid, now())
  ON CONFLICT (organization_id) DO NOTHING                                                       /*SET:create*/
  RETURNING true INTO v_created;
  IF v_created IS NULL THEN
    SELECT s.team_tools_enabled INTO v_old FROM public.org_ai_settings s WHERE s.organization_id = p_org FOR UPDATE;   /*SET:lock*/
    UPDATE public.org_ai_settings s
       SET team_tools_enabled = p_enabled, updated_by = v_uid, updated_at = now()
     WHERE s.organization_id = p_org;
  END IF;
  INSERT INTO public.org_ai_settings_audit (organization_id, changed_by, enabled_before, enabled_after)
  VALUES (p_org, v_uid, v_old, p_enabled);                                                       /*SET:audit*/
  RETURN jsonb_build_object('ok', true, 'team_tools_enabled', p_enabled);
END
$fn$;
REVOKE ALL ON FUNCTION public.set_org_ai_team_tools(uuid, boolean) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.set_org_ai_team_tools(uuid, boolean) TO authenticated;
"""
NEW_SIG = {'_mcp_team_connect_ok': 'public._mcp_team_connect_ok()', 'set_org_ai_team_tools': 'public.set_org_ai_team_tools(uuid,boolean)'}
NEW_STMT = {'_mcp_team_connect_ok': TEAM_OK, 'set_org_ai_team_tools': SETTER}

# post-check facts per function: (security definer, EXECUTE holders among public/anon/authenticated/service_role)
FACTS = {'_mcp_granted_scope': (False, []), 'mcp_authorize_begin': (True, ['anon']), 'mcp_authorize_view': (True, ['authenticated']),
         'mcp_authorize_approve': (True, ['authenticated']), '_mcp_enter': (False, []), '_mcp_team_connect_ok': (False, []),
         'set_org_ai_team_tools': (True, ['authenticated'])}
ALL_SIG = {**SIG, **NEW_SIG}
POST_PINS = {**{fn: md5(prosrc(NEW[fn])) for fn in SIG}, **{fn: md5(prosrc(s)) for fn, s in NEW_STMT.items()}}

FEATURE_DESC = ("Lets the brokerage's brokers, admins and IT admins connect an AI app with team tools once a brokerage admin "
                "switches them on (BACKLOG-4276). Off unless the plan or an organization override allows it.")

HEADER = f"""-- ============================================================================
-- Migration {V}: settings for broker AI team tools (BACKLOG-4276 PR-1, T1)
-- (generated by {REL}/gen_t1.py; do not hand-edit: `python3 -I {REL}/gen_t1.py check`)
--
-- New data: feature key ai_team_tools (feature_definitions, default 'false', min_tier 'team', no plan row: off for every
--   organization until a plan row or an organization override turns it on).
-- New tables (RLS on, no policy, no privilege for PUBLIC, anon, authenticated or service_role; only the functions
--   below read or write them):
--   org_ai_settings        one row per brokerage: team_tools_enabled (default false), updated_by, updated_at
--   org_ai_settings_audit  one row per successful call of set_org_ai_team_tools (before, after, who, when)
-- New functions:
--   set_org_ai_team_tools(p_org, p_enabled)  SECURITY DEFINER, EXECUTE authenticated only. The caller must be signed in,
--     not in a support (impersonation) session (_mcp_impersonating, as the MCP consent functions), and an active
--     'admin' member of p_org, a brokerage (organizations.personal_owner_user_id IS NULL). Brokers and IT admins use
--     team tools but do not switch them. On success: the row is written and one audit row; on any refusal: nothing.
--   _mcp_team_connect_ok()  no API role. True when auth.uid() is an active broker, admin or IT admin of a brokerage
--     whose org_ai_settings.team_tools_enabled is on and whose plan allows ai_team_tools.
-- Scope: mcp_authorization_requests.scope and mcp_connections.scope also accept 'mcp:team' (CHECKs replaced).
--   A connection is never upgraded (trigger mcp_connections_scope_fixed, 20261203110000).
-- Replaced (pre-check pins each at its current body; post-check pins the new one):
--   _mcp_granted_scope     'mcp:team' is kept as asked (never turned into 'mcp:read'); who may have it is checked
--                          by view and approve
--   mcp_authorize_begin    (anon, portal secret) also accepts 'mcp:team'; begin has no signed-in caller, so it only
--                          records the request
--   mcp_authorize_view     a request for 'mcp:team' is refused (not_entitled) unless _mcp_team_connect_ok()
--   mcp_authorize_approve  a request for 'mcp:team' needs _mcp_team_connect_ok() and NOT Keepr Cloud (owner answer
--                          q13 A); every other request keeps the Keepr Cloud rule (connect_requires_cloud). The bypass
--                          is keyed on the request's own scope, never on who the caller is, so a team-qualified broker
--                          without Keepr Cloud who asks for 'mcp:read' is still refused. The approving UPDATE also
--                          requires the scope to be on the same side as when it was read.
--   _mcp_enter             a connection granted 'mcp:team' is answered not_connected by every personal tool
--                          (list_deals, get_deal, messages, templates, todos ...); get_status still answers
-- Not here: the team read tools (T2, {T2}); the approval-page wording for team tools and the notice version (PR-3,
--   owner wording); the switch page (PR-4). mcp_settings.notice_version is not changed.
-- Locks: lock_timeout 3s; ACCESS EXCLUSIVE on mcp_authorization_requests and mcp_connections for the CHECK swap.
-- Rollback: {REL}/rollback-{V}.sql (refuses while a connection holds 'mcp:team', while either table has a row, or
--   while {T2} is applied; deletes every 'mcp:team' authorization request). Rollback of 20261220100000 refuses while this migration is applied (its pre-check
--   pins the approve and view bodies this file replaces).
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""


def pins_values(d):
    return ',\n'.join(f"      ({lit(sig)}, {lit(v)})" for sig, v in d.items())


PRE = f"""DO $pre4276t1$
DECLARE bad text[] := '{{}}'; v text; r record;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN
    bad := bad || 'ledger {V} already present'::text;
  END IF;
  FOR r IN SELECT * FROM (VALUES
{pins_values({**{SIG[f]: PRE_PINS[f] for f in SIG}, **DEP_PINS})}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  IF pg_catalog.to_regclass('public.org_ai_settings') IS NOT NULL OR pg_catalog.to_regclass('public.org_ai_settings_audit') IS NOT NULL
     OR pg_catalog.to_regprocedure('public._mcp_team_connect_ok()') IS NOT NULL
     OR pg_catalog.to_regprocedure('public.set_org_ai_team_tools(uuid,boolean)') IS NOT NULL
     OR EXISTS (SELECT 1 FROM public.feature_definitions f WHERE f.key = 'ai_team_tools') THEN
    bad := bad || 'an object of {V} already exists'::text;
  END IF;
  FOR r IN SELECT * FROM (VALUES ('public.mcp_authorization_requests', 'mcp_authorization_requests_scope_check'),
                                 ('public.mcp_connections', 'mcp_connections_scope_check')) x(tab, cname) LOOP
    IF (SELECT array_agg(c.conname::text) FROM pg_catalog.pg_constraint c
         WHERE c.conrelid = r.tab::regclass AND c.contype = 'c'
           AND c.conkey = ARRAY[(SELECT a.attnum FROM pg_catalog.pg_attribute a WHERE a.attrelid = r.tab::regclass AND a.attname = 'scope')])
       IS DISTINCT FROM ARRAY[r.cname] THEN
      bad := bad || (r.tab || ': the scope CHECK is not exactly ' || r.cname);
    END IF;
  END LOOP;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276t1$;
"""

FEATURE = f"""INSERT INTO public.feature_definitions
  (key, name, description, category, value_type, default_value, min_tier, sort_order, is_built)
VALUES ('ai_team_tools', 'AI team tools', {lit(FEATURE_DESC)}, 'access', 'boolean', 'false', 'team', 137, false)
ON CONFLICT (key) DO NOTHING;
"""

TABLES = """CREATE TABLE public.org_ai_settings (
  organization_id    uuid PRIMARY KEY REFERENCES public.organizations(id) ON DELETE CASCADE,
  team_tools_enabled boolean NOT NULL DEFAULT false,
  updated_by         uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
  updated_at         timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE public.org_ai_settings ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.org_ai_settings FROM PUBLIC, anon, authenticated, service_role;

CREATE TABLE public.org_ai_settings_audit (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE CASCADE,
  changed_by     uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
  enabled_before boolean NULL,
  enabled_after  boolean NOT NULL,
  changed_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX org_ai_settings_audit_org_idx ON public.org_ai_settings_audit (organization_id, changed_at);
ALTER TABLE public.org_ai_settings_audit ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.org_ai_settings_audit FROM PUBLIC, anon, authenticated, service_role;
"""

SCOPE_CHECKS = f"""DO $scope4276t1$
DECLARE v_tab regclass; v_name text;
BEGIN
  FOREACH v_tab IN ARRAY ARRAY['public.mcp_authorization_requests'::regclass, 'public.mcp_connections'::regclass] LOOP
    FOR v_name IN
      SELECT c.conname FROM pg_catalog.pg_constraint c
       WHERE c.conrelid = v_tab AND c.contype = 'c'
         AND c.conkey = ARRAY[(SELECT a.attnum FROM pg_catalog.pg_attribute a WHERE a.attrelid = v_tab AND a.attname = 'scope')]
    LOOP
      EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', v_tab, v_name);
    END LOOP;
  END LOOP;
END
$scope4276t1$;
ALTER TABLE public.mcp_authorization_requests ADD CONSTRAINT mcp_authorization_requests_scope_check
  CHECK (scope IN ('mcp:read', 'mcp:todos', 'mcp:team'));
ALTER TABLE public.mcp_connections ADD CONSTRAINT mcp_connections_scope_check
  CHECK (scope IN ('mcp:read', 'mcp:todos', 'mcp:team'));
"""


def grant_rows(fn):
    sec, holders = FACTS[fn]
    rows = [f"    ({lit(fn + ' body')}, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(ALL_SIG[fn])})) IS NOT DISTINCT FROM {lit(POST_PINS[fn])})",
            f"    ({lit(fn + ' owner definer config')}, (SELECT p.prosecdef = {str(sec).lower()} AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(ALL_SIG[fn])})) IS TRUE)"]
    for role in ('public', 'anon', 'authenticated', 'service_role'):
        want = 'true' if role in holders else 'false'
        rows.append(f"    ({lit(fn + ' execute ' + role)}, has_function_privilege({lit(role)}, pg_catalog.to_regprocedure({lit(ALL_SIG[fn])}), 'EXECUTE') = {want})")
    return rows


def table_rows(t):
    rows = [f"    ({lit(t + ' rls on, no policy')}, (SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = {lit('public.' + t)}::regclass) IS TRUE AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy y WHERE y.polrelid = {lit('public.' + t)}::regclass))"]
    for role in ('anon', 'authenticated', 'service_role'):
        rows.append(f"    ({lit(t + ' no privilege ' + role)}, NOT has_table_privilege({lit(role)}, {lit('public.' + t)}, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'))")
    return rows


def check_rows(tab):
    return [f"    ({lit(tab + ' scope check')}, (SELECT count(*) = 1 AND bool_and(pg_catalog.pg_get_constraintdef(c.oid) LIKE '%mcp:read%' AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%mcp:todos%' AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%mcp:team%') FROM pg_catalog.pg_constraint c WHERE c.conrelid = {lit('public.' + tab)}::regclass AND c.contype = 'c' AND c.conkey = ARRAY[(SELECT a.attnum FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.conrelid AND a.attname = 'scope')]) IS TRUE)"]


POST_ROWS = ([r for fn in ALL_SIG for r in grant_rows(fn)] + table_rows('org_ai_settings') + table_rows('org_ai_settings_audit')
             + check_rows('mcp_authorization_requests') + check_rows('mcp_connections')
             + [f"    ('feature ai_team_tools', (SELECT f.default_value = 'false' AND f.value_type = 'boolean' AND f.min_tier = 'team' AND f.category = 'access' AND f.description = {lit(FEATURE_DESC)} FROM public.feature_definitions f WHERE f.key = 'ai_team_tools') IS TRUE)",
                "    ('feature ai_team_tools no plan row', NOT EXISTS (SELECT 1 FROM public.plan_features pf JOIN public.feature_definitions f ON f.id = pf.feature_id WHERE f.key = 'ai_team_tools'))"])

POST = f"""DO $post4276t1$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(',' + chr(10)).join(POST_ROWS)}
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4276t1$;
"""


def migration(new=None, extra_stmts=None):
    """the migration text; `new` overrides a replaced or new statement (the harness mutations)"""
    s = dict(NEW)
    s.update(NEW_STMT)
    if new:
        s.update(new)
    order = ['_mcp_team_connect_ok', '_mcp_granted_scope', 'mcp_authorize_begin', 'mcp_authorize_view', 'mcp_authorize_approve',
             '_mcp_enter', 'set_org_ai_team_tools']
    comments = {
        '_mcp_team_connect_ok': '-- ============================================================================ new: who may connect with team tools now\n',
        '_mcp_granted_scope': '-- ============================================================================ replaced: the scope a consent grants\n',
        'mcp_authorize_begin': '-- ============================================================================ replaced: OAuth (owner postgres)\n'
                               '-- Intentionally callable by anon: OAuth authorization request from a registered client (portal secret checked inside)\n',
        'mcp_authorize_view': '',
        'mcp_authorize_approve': '',
        '_mcp_enter': '-- ============================================================================ replaced: the entry of every personal tool\n',
        'set_org_ai_team_tools': '-- ============================================================================ new: the brokerage switch\n'
                                 '-- Intended caller: a signed-in brokerage admin (broker portal). Every check is inside.\n',
    }
    body = ''.join(comments[k] + s[k] + '\n' for k in order)
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ the plan key (data only)\n' + FEATURE + '\n'
            + '-- ============================================================================ tables\n' + TABLES + '\n'
            + '-- ============================================================================ scope CHECKs: also mcp:team\n' + SCOPE_CHECKS + '\n'
            + body
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

# line 1 ends with the marker the lost-answer read searches for (BACKLOG-4276 release list; the gen4a.py shape)
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_t1.py; do not hand-edit) marker: pre4276t1\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present, the replaced bodies are no longer the old ones).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_LOCK = "LOCK TABLE public.mcp_authorization_requests, public.mcp_connections IN SHARE ROW EXCLUSIVE MODE;   /*RB:lock*/\n"

RB_PRE = f"""DO $pre4276t1rb$
DECLARE bad text[] := '{{}}'; v text; r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES
{pins_values({ALL_SIG[f]: POST_PINS[f] for f in ALL_SIG})}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{T2}') THEN
    bad := bad || '{T2} is applied: roll it back first'::text;
  END IF;
  -- bodies first: a database without {V} (its tables absent) is refused here, before any statement names them
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  -- a connection (any status) is what a team consent grants: refuse while one holds 'mcp:team'
  IF EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.scope = 'mcp:team') THEN
    bad := bad || 'a connection holds mcp:team: roll forward'::text;                              /*RB:team_rows*/
  END IF;
  IF EXISTS (SELECT 1 FROM public.org_ai_settings) OR EXISTS (SELECT 1 FROM public.org_ai_settings_audit) THEN
    bad := bad || 'a brokerage switch or its audit history exists: roll forward'::text;          /*RB:settings_rows*/
  END IF;
  IF EXISTS (SELECT 1 FROM public.plan_features pf JOIN public.feature_definitions f ON f.id = pf.feature_id WHERE f.key = 'ai_team_tools')
     OR EXISTS (SELECT 1 FROM public.organization_plans op WHERE op.feature_overrides ? 'ai_team_tools') THEN
    bad := bad || 'a plan row or an organization override names ai_team_tools: roll forward'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276t1rb$;
-- an authorization request grants nothing by itself (approve writes the connection in the same transaction), and begin
-- records one for anyone: every 'mcp:team' request, pending, approved, denied or expired, is deleted here instead of
-- blocking the rollback; the scope CHECK put back below would reject any left
DELETE FROM public.mcp_authorization_requests q WHERE q.scope = 'mcp:team';                       /*RB:purge_requests*/
"""

RB_POST = f"""DO $post4276t1rb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(',' + chr(10)).join(f"    ({lit(fn + ' body')}, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG[fn])})) IS NOT DISTINCT FROM {lit(PRE_PINS[fn])})" for fn in SIG)},
    ('new functions gone', pg_catalog.to_regprocedure('public._mcp_team_connect_ok()') IS NULL AND pg_catalog.to_regprocedure('public.set_org_ai_team_tools(uuid,boolean)') IS NULL),
    ('tables gone', pg_catalog.to_regclass('public.org_ai_settings') IS NULL AND pg_catalog.to_regclass('public.org_ai_settings_audit') IS NULL),
    ('feature gone', NOT EXISTS (SELECT 1 FROM public.feature_definitions f WHERE f.key = 'ai_team_tools')),
    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;
  END IF;
END
$post4276t1rb$;
"""

ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen_t1.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: puts back {', '.join(SIG)} byte for byte with their grants, the scope CHECKs\n"
            "-- without 'mcp:team', drops the two new functions and both tables, deletes the feature key and the ledger row.\n"
            f"-- Pre-check: every body is the one {V} wrote; {T2} not applied; no connection (any status) holds 'mcp:team'; no\n"
            "-- switch or audit row; no plan row or override names ai_team_tools. Else nothing changes (roll forward).\n"
            "-- Then every 'mcp:team' authorization request is deleted (a request grants nothing; anyone can make one).\n"
            "-- One transaction. lock_timeout 3s first; then both scope tables are locked (SHARE ROW EXCLUSIVE) before the\n"
            "-- pre-check, so no begin or approve can write a 'mcp:team' row between the pre-check and the CHECK swap.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_LOCK + RB_PRE + '\n'
            + ''.join(OLD[fn] + '\n' for fn in ['mcp_authorize_view', 'mcp_authorize_approve', 'mcp_authorize_begin', '_mcp_granted_scope', '_mcp_enter'])
            + "DROP FUNCTION public.set_org_ai_team_tools(uuid, boolean);\n"
            "DROP FUNCTION public._mcp_team_connect_ok();\n"
            "DROP TABLE public.org_ai_settings_audit;\n"
            "DROP TABLE public.org_ai_settings;\n"
            "DELETE FROM public.feature_definitions WHERE key = 'ai_team_tools';\n"
            "ALTER TABLE public.mcp_authorization_requests DROP CONSTRAINT mcp_authorization_requests_scope_check;\n"
            "ALTER TABLE public.mcp_authorization_requests ADD CONSTRAINT mcp_authorization_requests_scope_check\n"
            "  CHECK (scope IN ('mcp:read', 'mcp:todos'));\n"
            "ALTER TABLE public.mcp_connections DROP CONSTRAINT mcp_connections_scope_check;\n"
            "ALTER TABLE public.mcp_connections ADD CONSTRAINT mcp_connections_scope_check\n"
            "  CHECK (scope IN ('mcp:read', 'mcp:todos'));\n"
            f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)

# ------------------------------------------------------------------------------------------------ the harness
sys.path.insert(0, HERE)
import harness_t1 as H  # noqa: E402

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK}


def all_files():
    out = dict(FILES)
    out.update(H.files(sys.modules[__name__]))
    return out


def static_problems(files):
    bad = []
    mig = files[MIG]
    # every new function revokes from PUBLIC and anon in the same file (repo rule: revoke by default)
    for fn, sig in NEW_SIG.items():
        args = sig[sig.index('('):].replace(',', ', ')
        if f'REVOKE ALL ON FUNCTION public.{fn}{args} FROM PUBLIC, anon' not in mig:
            bad.append(f'{fn}: no REVOKE from PUBLIC, anon')
    for t in ('org_ai_settings', 'org_ai_settings_audit'):
        if f'REVOKE ALL ON TABLE public.{t} FROM PUBLIC, anon, authenticated, service_role;' not in mig:
            bad.append(f'{t}: privileges not revoked')
        if f'ALTER TABLE public.{t} ENABLE ROW LEVEL SECURITY;' not in mig:
            bad.append(f'{t}: RLS not on')
    if re.search(r'UPDATE\s+public\.mcp_settings', mig) or re.search(r'notice_version\s*=', mig):
        bad.append('T1 must not change mcp_settings or notice_version')
    for fn in SIG:  # the rollback puts back the exact source statement
        if OLD[fn] not in files[f'{REL}/rollback-{V}.sql']:
            bad.append(f'rollback: {fn} not byte for byte')
    bad += token_function_problems(files)
    bad += team_ok_problems(mig)
    bad += setter_problems(mig)
    bad += rollback_problems(files[f'{REL}/rollback-{V}.sql'])
    bad += view_problems(mig)
    bad += H.static_problems(files, sys.modules[__name__])
    return bad


def _body(sql, fn):
    """the dollar-quoted body of public.<fn> in sql, comments removed, whitespace collapsed"""
    i = once(sql, f'CREATE OR REPLACE FUNCTION public.{fn}(', f'{fn} in the migration')
    a = sql.index('$fn$', i) + 4
    b = sql.index('\n$fn$;', a)
    body = re.sub(r'/\*.*?\*/', ' ', sql[a:b], flags=re.S)
    body = re.sub(r'--[^\n]*', ' ', body)
    return re.sub(r'\s+', ' ', body).strip()


# TEXT checks on the generated SQL (they read text; they execute nothing). _mcp_team_connect_ok: one EXISTS over one
# membership row m joined to ITS organization and ITS switch row; every predicate ANDed at the top level (no OR, no
# NOT, no other grouping), and exactly these six. An OR anywhere (precedence leak) or a changed switch test is red.
TEAM_OK_SHAPE = (r'SELECT EXISTS \( SELECT 1 FROM public\.organization_members m '
                 r'JOIN public\.organizations o ON o\.id = m\.organization_id '
                 r'JOIN public\.org_ai_settings s ON s\.organization_id = m\.organization_id WHERE (.*)\)')
TEAM_OK_CONJUNCTS = ["m.user_id = auth.uid()", "m.role IN ('broker', 'admin', 'it_admin')", "m.license_status = 'active'",
                     "o.personal_owner_user_id IS NULL", "s.team_tools_enabled",
                     "coalesce(public._org_feature_allowed(m.organization_id, 'ai_team_tools'), false)"]


def team_ok_problems(mig):
    body = _body(mig, '_mcp_team_connect_ok')
    m = re.fullmatch(TEAM_OK_SHAPE, body)
    if not m:
        return [f'_mcp_team_connect_ok: not one EXISTS over m / o / s bound to m.organization_id (text check): {body[:160]!r}']
    where = m.group(1).strip()
    bad = []
    if re.search(r'\b(OR|NOT)\b', where, re.I):
        bad.append('_mcp_team_connect_ok: OR or NOT in the WHERE (every predicate must be ANDed; text check)')
    got = [c.strip() for c in re.split(r'\s+AND\s+', where)]
    if sorted(got) != sorted(TEAM_OK_CONJUNCTS):
        bad.append(f'_mcp_team_connect_ok: the ANDed predicates are not exactly the six expected (text check): '
                   f'missing {sorted(set(TEAM_OK_CONJUNCTS) - set(got))}, extra {sorted(set(got) - set(TEAM_OK_CONJUNCTS))}')
    return bad


def setter_problems(mig):
    """TEXT check: the setter creates the row with DO NOTHING first, then reads it FOR UPDATE, then audits, so a second
    concurrent first call reads the first call's value (never a second before=NULL)"""
    b = _body(mig, 'set_org_ai_team_tools')
    marks = ['ON CONFLICT (organization_id) DO NOTHING', 'FOR UPDATE', 'INSERT INTO public.org_ai_settings_audit']
    pos = [b.find(x) for x in marks]
    bad = []
    if any(b.count(x) != 1 for x in marks) or not (0 <= pos[0] < pos[1] < pos[2]):
        bad.append('set_org_ai_team_tools: not create-or-wait (DO NOTHING), then FOR UPDATE, then audit, each once (text check)')
    if 'DO UPDATE' in b:
        bad.append('set_org_ai_team_tools: an upsert (DO UPDATE) can let two first calls both audit before=NULL (text check)')
    return bad


# TEXT check (S2b): view reads the request's scope by the request id it was given (p_request_id), the whole line; a
# wrong key (v_nonce is NULL at that point) would never refuse
VIEW_READ = ("  IF (SELECT r.scope FROM public.mcp_authorization_requests r WHERE r.id = p_request_id) = 'mcp:team'   /*TEAM:view_read*/\n"
             "     AND public._mcp_team_connect_ok() IS NOT TRUE THEN                                          /*TEAM:view_check*/\n"
             "    RETURN public._mcp_refuse('not_entitled');\n")


def view_problems(mig):
    i = once(mig, 'CREATE OR REPLACE FUNCTION public.mcp_authorize_view(', 'view in the migration')
    body = mig[i:mig.index('\n$fn$;', i)]
    if body.count(VIEW_READ) != 1:
        return ["view: the team refusal does not read the request's scope by p_request_id, whole line (text check)"]
    return []


def rollback_problems(rb):
    """TEXT check: the rollback refuses on 'mcp:team' connections only, and deletes every 'mcp:team' request before the
    scope CHECK is put back (an expired or live request never blocks it)"""
    bad = []
    if rb.count(RB_LOCK) != 1 or not (rb.index("SET LOCAL lock_timeout = '3s';") < rb.index(RB_LOCK) < rb.index('DO $pre4276t1rb$')):
        bad.append('rollback: both scope tables are not locked (SHARE ROW EXCLUSIVE) after lock_timeout and before the pre-check')
    pre = rb[rb.index('DO $pre4276t1rb$'):rb.index('$pre4276t1rb$;')]
    if 'mcp_authorization_requests' in pre:
        bad.append('rollback: the pre-check reads authorization requests (a request must not block the rollback)')
    if "IF EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.scope = 'mcp:team') THEN" not in pre:
        bad.append("rollback: no refusal on a connection (any status) holding 'mcp:team'")
    purge = "DELETE FROM public.mcp_authorization_requests q WHERE q.scope = 'mcp:team';"
    chk = 'ALTER TABLE public.mcp_authorization_requests ADD CONSTRAINT mcp_authorization_requests_scope_check'
    if rb.count(purge) != 1 or not (rb.index('$pre4276t1rb$;') < rb.find(purge) < rb.find(chk)):
        bad.append("rollback: every 'mcp:team' request is not deleted after the pre-check and before the scope CHECK")
    return bad


# Every function that takes an access token (p_at_digest), at its latest definition: a function that returns personal
# data must enter through _mcp_enter (directly or through _mcp_todo_call), where a team connection is answered
# not_connected. The others return no personal data (a yes/no, or the token exchange itself) and are named here.
# mcp_team_access (T2, 20261220160000): {ok, team} only, the same shape as mcp_template_access
TOKEN_NO_DATA = {'mcp_check_access', 'mcp_exchange_code', 'mcp_message_access', 'mcp_template_access', 'mcp_write_access',
                 'mcp_team_access'}
TOKEN_ENTRY = {'_mcp_enter', '_mcp_todo_call'}


def token_function_problems(files):
    latest = {}
    for f in sorted(x for x in os.listdir(os.path.join(REPO, 'supabase/migrations')) if x.endswith('.sql')):
        t = files.get(f'supabase/migrations/{f}') or rd(f'supabase/migrations/{f}')
        for m in re.finditer(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(([^)]*)\)', t):
            if 'p_at_digest' in m.group(2):
                j = t.find('\n$fn$;', m.start())
                latest[m.group(1)] = t[m.start():j]
    bad = []
    for n, body in sorted(latest.items()):
        if n in TOKEN_ENTRY or n in TOKEN_NO_DATA:
            continue
        if '_mcp_enter(' not in body and '_mcp_todo_call(' not in body:
            bad.append(f'{n} takes an access token but does not enter through _mcp_enter: a team connection could read through it')
    if not latest or 'mcp_list_deals' not in latest:
        bad.append('token function scan found nothing (positive control)')
    return bad


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'write':
        files = all_files()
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
                bad.append(f'{p} differs from what gen_t1.py writes')
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        for fn in SIG:
            print(f'{fn:24} pre {PRE_PINS[fn]}  post {POST_PINS[fn]}')
        for fn in NEW_STMT:
            print(f'{fn:24} new {POST_PINS[fn]}')
        for sig, v in DEP_PINS.items():
            print(f'{sig:40} dep {v}')
        print(f'migration file md5 {MIG_MD5}')
        return 0
    if cmd == 'footprint':
        print(H.footprint(sys.modules[__name__]))
        return 0
    if cmd == 'judge' and len(argv) == 3:
        probs = H.judge(open(argv[2], encoding='utf-8').read(), sys.modules[__name__])
        print('\n'.join(probs) if probs else 'T1 controls: OK (clean all PASS; every mutation unit red on its checks)')
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__])
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
