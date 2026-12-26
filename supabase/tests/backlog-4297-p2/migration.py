"""BACKLOG-4297 phase 2: the texts of migration 20270105100000, its rollback, and its read-only pre- and post-check. Imported by gen.py.

Every replaced function is its latest text in supabase/migrations (base md5 asserted) with exact-once edits, so the rollback can put
the base text back byte for byte."""
import hashlib
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4297-p2'
MIGDIR = os.path.join(REPO, 'supabase', 'migrations')
V = '20270105100000'
NAME = 'backlog_4297_ai_connections_enforce'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
P1V = '20270101100000'
KEY = 'ai_connections_switch'
T_SET = 'public.org_ai_connection_settings'
T_AUD = 'public.org_ai_connection_settings_audit'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"


def edit(text, old, new, what):
    n = text.count(old)
    if n != 1:
        raise SystemExit(f'{what}: the text to replace is there {n} times, not once: STOP')
    return text.replace(old, new)


def stmt_of(text, fn):
    """CREATE OR REPLACE FUNCTION public.<fn> through its $fn$; line, plus the REVOKE / GRANT lines right after it"""
    i = text.index(f'CREATE OR REPLACE FUNCTION public.{fn}(')
    j = text.index('\n$fn$;\n', i) + 7
    out = text[i:j]
    for line in text[j:].split('\n'):
        if not line.startswith(('REVOKE ', 'GRANT ')):
            break
        out += line + '\n'
    return out


def prosrc(stmt):
    return stmt[stmt.index('$fn$') + 4:stmt.rindex('$fn$')]


def later_migrations():
    return [f for f in sorted(os.listdir(MIGDIR)) if f.endswith('.sql') and f[:14] >= '20261112']


def last_file(fn):
    return [f for f in later_migrations() if f[:14] != V and f'CREATE OR REPLACE FUNCTION public.{fn}(' in rd('supabase/migrations/' + f)][-1]


# fn -> (signature, last writer, md5 of its body, security definer, volatility, roles that may execute)
REPLACED = {
    'ai_connections_allowed': ('public.ai_connections_allowed(uuid)', P1V, '0144861d7efeb21b6e866828e43f6189', False, 's', ()),
    '_mcp_enter': ('public._mcp_enter(bytea,text,text)', '20261220200000', 'e32468726af56717140dd8ed362e32e4', False, 'v', ()),
    'mcp_authorize_view': ('public.mcp_authorize_view(text,bytea)', '20261220200000', None, True, 'v', ('authenticated',)),
    'mcp_authorize_approve': ('public.mcp_authorize_approve(text,bytea,text,bytea)', '20261220200000', None, True, 'v', ('authenticated',)),
    'set_org_ai_connections': ('public.set_org_ai_connections(uuid,boolean)', P1V, 'c7af1bb3d6ec72f0c1963c6be603ae71', True, 'v', ('authenticated',)),
    'get_org_ai_connections': ('public.get_org_ai_connections(uuid)', P1V, 'bd7362197345ea0c9bf75b8b033e4800', True, 's', ('authenticated',)),
}
NEWFN = 'get_my_ai_connections_allowed'
NEWSIG = 'public.get_my_ai_connections_allowed()'
OLD = {}
for _fn, (_sig, _v, _m, *_r) in REPLACED.items():
    _f = last_file(_fn)
    assert _f[:14] == _v, (_fn, 'last written by', _f, 'expected', _v)
    OLD[_fn] = stmt_of(rd('supabase/migrations/' + _f), _fn)
    assert _m is None or md5(prosrc(OLD[_fn])) == _m, (_fn, 'body md5', md5(prosrc(OLD[_fn])))
OLD_MD5 = {fn: md5(prosrc(s)) for fn, s in OLD.items()}
# read by the new texts; not changed
DEPS = {'public._mcp_impersonating(uuid)': '4acea2daf391be7e3d2e5d7cca11c069',
        'public._mcp_refuse(text)': '7405e2d7da7678ee28bf5fc298ec407d',
        'public._org_feature_allowed(uuid,text)': 'fc1007396cdff5e197012dd542888a6a'}
# member_status_is_deactivated: $function$ quoted; its body md5 is computed from the migration that wrote it
_t = rd('supabase/migrations/20261015152446_backlog_3851_license_model.sql')
_i = _t.index('CREATE OR REPLACE FUNCTION public.member_status_is_deactivated(')
DEACT_BODY = _t[_t.index('$function$', _i) + 10:_t.index('$function$;', _i)]
DEPS['public.member_status_is_deactivated(text)'] = md5(DEACT_BODY)
for _f in sorted(os.listdir(MIGDIR)):
    if _f[:14] > '20261015152446' and _f.endswith('.sql') and _f[:14] != V:
        assert not re.search(r'FUNCTION public\.member_status_is_deactivated\(p_', rd('supabase/migrations/' + _f)), (_f, 'writes member_status_is_deactivated')

# ------------------------------------------------------------------------------------------------ the new texts
NEW = {}
RULE6 = "          AND NOT public.member_status_is_deactivated(m.license_status)                      /*ALLOW:deactivated*/\n"
_a = "          AND o.personal_owner_user_id IS NULL                                               /*ALLOW:brokerage*/\n"
NEW['ai_connections_allowed'] = edit(OLD['ai_connections_allowed'], _a, _a + RULE6, 'rule 6')

ENTER_GATE = ("  -- BACKLOG-4297: a brokerage of this person has AI app connections off. Refused here, before the counters; the connection and its\n"
              "  -- tokens stay as they are. The log keeps 'refused' (mcp_call_log's CHECK does not list org_off)\n"
              "  ELSIF public.ai_connections_allowed(g.user_id) IS NOT TRUE THEN                               /*ORG:enter*/\n"
              "    g.outcome := 'org_off';\n")
LOG_OLD = "          CASE WHEN g.outcome = 'ok' THEN 'pending' ELSE g.outcome END,\n"
LOG_NEW = "          CASE WHEN g.outcome = 'ok' THEN 'pending' WHEN g.outcome = 'org_off' THEN 'refused' ELSE g.outcome END,   /*ORG:log*/\n"
_d = "    g.outcome := 'disabled';\n"
NEW['_mcp_enter'] = edit(edit(OLD['_mcp_enter'], _d, _d + ENTER_GATE, 'enter gate'), LOG_OLD, LOG_NEW, 'enter log')

PAGE_GATE = ("  -- BACKLOG-4297: a brokerage of this person has AI app connections off; nothing of the request is read or changed\n"
             "  IF public.ai_connections_allowed(v_uid) IS NOT TRUE THEN                                      /*ORG:page*/\n"
             "    RETURN public._mcp_refuse('org_off');\n"
             "  END IF;\n")
_p = "    RETURN public._mcp_refuse('disabled');\n  END IF;\n"
for _fn in ('mcp_authorize_view', 'mcp_authorize_approve'):
    NEW[_fn] = edit(OLD[_fn], _p, _p + PAGE_GATE, _fn)

NOT_ALLOWED = "    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');\n  END IF;\n"
PLAN = f"coalesce(public._org_feature_allowed(p_org, '{KEY}'), false)"
SET_PLAN = ("  -- turning off needs the plan; turning on never does (a brokerage that lost the plan while off can turn itself on)\n"
            f"  IF p_enabled IS FALSE AND NOT {PLAN} THEN      /*SET:plan*/\n"
            "    RETURN jsonb_build_object('ok', false, 'error', 'not_in_plan');\n"
            "  END IF;\n")
NEW['set_org_ai_connections'] = edit(OLD['set_org_ai_connections'], NOT_ALLOWED, NOT_ALLOWED + SET_PLAN, 'setter plan')
_g = "      'connections_enabled', coalesce(v_on, true),                                                 /*GET:default*/\n"
NEW['get_org_ai_connections'] = edit(OLD['get_org_ai_connections'], _g, _g + f"      'plan_allows', {PLAN},   /*GET:plan*/\n", 'getter plan')

READER = ("CREATE OR REPLACE FUNCTION public.get_my_ai_connections_allowed()\n"
          "RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $fn$\n"
          "DECLARE\n"
          "  v_uid uuid := auth.uid();\n"
          "BEGIN\n"
          "  IF v_uid IS NULL THEN\n"
          "    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');                             /*MY:signed_in*/\n"
          "  END IF;\n"
          "  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                         /*MY:support*/\n"
          "    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');\n"
          "  END IF;\n"
          "  RETURN jsonb_build_object('ok', true, 'allowed', public.ai_connections_allowed(v_uid) IS TRUE);   /*MY:answer*/\n"
          "END\n"
          "$fn$;\n"
          f"REVOKE ALL ON FUNCTION {NEWSIG} FROM PUBLIC, anon, authenticated, service_role;\n"
          f"GRANT EXECUTE ON FUNCTION {NEWSIG} TO authenticated;\n")
NEW[NEWFN] = READER
SIGS = {**{fn: r[0] for fn, r in REPLACED.items()}, NEWFN: NEWSIG}
MODES = {**{fn: r[3:] for fn, r in REPLACED.items()}, NEWFN: (True, 's', ('authenticated',))}
NEW_MD5 = {fn: md5(prosrc(s)) for fn, s in NEW.items()}

F_DESC = ("Lets the brokerage''s admins and IT admins turn AI app connections off for everyone in the brokerage (BACKLOG-4297). Off unless the plan "
          "or an organization override allows it. Turning connections back on never needs it.")
FEATURE = ("INSERT INTO public.feature_definitions\n"
           "  (key, name, description, category, value_type, default_value, min_tier, sort_order, is_built)\n"
           f"VALUES ('{KEY}', 'AI app connections switch', '{F_DESC}', 'access', 'boolean', 'false', 'team', 138, false)\n"
           "ON CONFLICT (key) DO NOTHING;\n")

# ------------------------------------------------------------------------------------------------ the terms (name, condition)
body_ok = lambda sig, want: f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)})) IS NOT DISTINCT FROM {lit(want)}"
LEDGER = 'supabase_migrations.schema_migrations'
NONE_OFF = f"NOT EXISTS (SELECT 1 FROM {T_SET} s WHERE s.connections_enabled IS FALSE)"
OUTCOME = ("(SELECT count(*) FROM pg_catalog.pg_constraint c WHERE c.conrelid = pg_catalog.to_regclass('public.mcp_call_log') AND c.contype = 'c'"
           " AND c.conname = 'mcp_call_log_outcome_check' AND c.convalidated AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%''refused''%') = 1")
PRE_TERMS = ([(f'ledger {P1V} present', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{P1V}')"),
              (f'ledger has nothing at or above {V}', f"NOT EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version >= '{V}')")]
             + [(f'{r[0]} is the text this migration starts from', body_ok(r[0], OLD_MD5[fn])) for fn, r in REPLACED.items()]
             + [(f'{sig} as read', body_ok(sig, w)) for sig, w in DEPS.items()]
             + [(f'{NEWSIG} absent', f"pg_catalog.to_regprocedure('{NEWSIG}') IS NULL"),
                (f'feature {KEY} absent', f"NOT EXISTS (SELECT 1 FROM public.feature_definitions f WHERE f.key = '{KEY}')"),
                ('the call log accepts refused', OUTCOME),
                ('no brokerage has connections off', NONE_OFF)])


def fn_terms(fn):
    sig = SIGS[fn]
    secdef, vol, roles = MODES[fn]
    oid = f'pg_catalog.to_regprocedure({lit(sig)})'
    want = ', '.join(lit(r + ':EXECUTE') for r in sorted(roles))
    return [(f'{fn} body', body_ok(sig, NEW_MD5[fn])),
            (f'{fn} owner mode config', f"(SELECT p.prosecdef = {str(secdef).lower()} AND p.provolatile = '{vol}' AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres'"
             f" AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = {oid}) IS TRUE"),
            (f'{fn} exact grants', f"{oid} IS NOT NULL AND (SELECT coalesce(array_agg(g.x ORDER BY g.x COLLATE \"C\"), ARRAY[]::text[]) FROM (SELECT (CASE WHEN a.grantee = 0 THEN 'PUBLIC'"
             " ELSE pg_catalog.pg_get_userbyid(a.grantee)::text END) || ':' || a.privilege_type AS x FROM pg_catalog.pg_proc o"
             " CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(o.proacl, pg_catalog.acldefault('f', o.proowner))) a"
             f" WHERE o.oid = {oid} AND a.grantee <> o.proowner) g) = ARRAY[{want}]::text[]")]


def table_terms():
    out = []
    for t in (T_SET, T_AUD):
        short = t.split('.')[1]
        out.append((f'{short} no API role, row security, no policy',
                    "(SELECT c.relrowsecurity AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid = c.oid)"
                    " AND NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(coalesce(c.relacl, pg_catalog.acldefault('r', c.relowner))) a WHERE a.grantee <> c.relowner)"
                    f" FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('{t}')) IS TRUE"))
    return out


FEATURE_ROW = (f'feature {KEY}', "(SELECT f.value_type = 'boolean' AND f.default_value = 'false' AND f.min_tier = 'team' AND f.category = 'access'"
               f" FROM public.feature_definitions f WHERE f.key = '{KEY}') IS TRUE")
POST_TERMS = ([t for fn in SIGS for t in fn_terms(fn)] + table_terms()
              + [(f'{sig} unchanged', body_ok(sig, w)) for sig, w in DEPS.items()] + [('the call log accepts refused', OUTCOME), FEATURE_ROW])
# only true while this migration runs: plan rows and switches come later
POST_ONCE = [(f'feature {KEY} no plan row', f"NOT EXISTS (SELECT 1 FROM public.plan_features pf JOIN public.feature_definitions f ON f.id = pf.feature_id WHERE f.key = '{KEY}')"),
             ('no brokerage has connections off', NONE_OFF)]
values = lambda terms: ',\n'.join(f'    ({lit(k)}, {c})' for k, c in terms)


def check_block(tag, terms, say):
    return (f"DO ${tag}$\nDECLARE bad text[];\nBEGIN\n"
            f"  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n{values(terms)}\n  ) c(k, ok)\n"
            "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
            f"    RAISE EXCEPTION '{say}: %', bad;\n  END IF;\nEND\n${tag}$;\n")


LOCK = f"LOCK TABLE {T_SET} IN SHARE MODE;\n"
HEADER = f"""-- ============================================================================
-- Migration {V}: the brokerage switch for AI app connections takes effect (BACKLOG-4297 phase 2)
-- (generated by {REL}/gen.py; do not hand-edit: `python3 -I {REL}/gen.py check`)
--
-- Replaced (each from its latest text; signature, owner, mode and grants unchanged):
--   ai_connections_allowed(p_user)     a deactivated membership (member_status_is_deactivated: suspended, expired) no longer counts
--   _mcp_enter                         answers org_off after the enabled check and before the counters; logged as 'refused'
--   mcp_authorize_view, _approve       answer org_off after the enabled check, before the request is read
--   set_org_ai_connections             turning off needs the plan key (not_in_plan); turning on never does
--   get_org_ai_connections             also answers plan_allows
-- New: get_my_ai_connections_allowed()  the signed-in person's own answer; EXECUTE authenticated only; the caller is checked inside.
-- New data: feature key {KEY} (default 'false', min_tier 'team', no plan row).
--
-- ANSWER SHAPES ARE EXACT. get_org_ai_connections answers the five keys ok, connections_enabled, plan_allows, updated_by, updated_at;
--   get_my_ai_connections_allowed answers the two keys ok, allowed. One more key in either makes the released settings card or
--   the released desktop line disappear.
-- NOT CHANGED: mcp_check_access, the *_access functions, mcp_refresh, mcp_exchange_code, mcp_register_client, mcp_authorize_begin,
--   mcp_authorize_deny, mcp_disconnect, mcp_disconnect_all_mine and the lists. No connection or token is changed or removed.
-- Pre-check: refuses when a brokerage already has connections off, or when this version or a later one is in the ledger.
-- Locks: lock_timeout 3s; SHARE on org_ai_connection_settings until commit. Readers do not wait. The setter waits, and so does deleting
--   an organization or an auth user (their foreign keys write that table).
-- Rollback: {REL}/rollback-{V}.sql
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""
_s = lambda t: f'-- ============================================================================ {t}\n'
PRE = check_block('pre4297p2', PRE_TERMS, f'MIGRATION {V} REFUSED, nothing changed')
MIGRATION = (HEADER + '\n' + '-- before the pre-check: no brokerage can be turned off between that check and the commit\n' + LOCK + '\n' + PRE + '\n'
             + _s('the plan key (data only)') + FEATURE + '\n'
             + _s('who is allowed (no API role)') + NEW['ai_connections_allowed'] + '\n'
             + _s('every tool call') + NEW['_mcp_enter'] + '\n'
             + _s('the connect page') + NEW['mcp_authorize_view'] + '\n' + NEW['mcp_authorize_approve'] + '\n'
             + _s('the switch') + '-- Intended caller: an active admin or IT admin of the brokerage (broker portal). Every check is inside.\n'
             + NEW['set_org_ai_connections'] + '\n' + NEW['get_org_ai_connections'] + '\n'
             + _s('new: the signed-in person') + '-- Intended caller: any signed-in person (desktop app), about themself only.\n' + READER + '\n'
             + _s('post-check') + check_block('post4297p2', POST_TERMS + POST_ONCE, f'POST-CHECK {V} FAILED'))
MIG_MD5 = md5(MIGRATION)
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4297p2\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row and the objects are present).\n\n"
         + MIGRATION + f"\nINSERT INTO {LEDGER} (version, name, statements)\nVALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
ACK = 'keepr.rollback_4297p2_ack_off_count'
RB_ACK_MISSING = "  IF v_off > 0 AND v_ack IS NULL THEN                                                            /*RB:ack_missing*/\n"
RB_ACK_COMPARE = "  ELSIF v_ack IS NOT NULL AND v_ack IS DISTINCT FROM v_off::text THEN                            /*RB:ack_compare*/\n"
RB_PLAN = (f"  IF EXISTS (SELECT 1 FROM public.plan_features pf JOIN public.feature_definitions f ON f.id = pf.feature_id WHERE f.key = '{KEY}')\n"
           f"     OR EXISTS (SELECT 1 FROM public.organization_plans op WHERE op.feature_overrides ? '{KEY}') THEN                /*RB:plan*/\n"
           f"    bad := bad || 'a plan row or an organization override names {KEY}: remove it first'::text;\n  END IF;\n")
RB_PRE = ("DO $pre4297p2rb$\nDECLARE bad text[] := '{}'; v text; r record; v_off bigint; v_ack text;\nBEGIN\n"
          "  FOR r IN SELECT * FROM (VALUES\n" + ',\n'.join(f"      ({lit(SIGS[fn])}, {lit(NEW_MD5[fn])})" for fn in SIGS) + ") x(fn, want) LOOP\n"
          "    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));\n"
          "    IF v IS DISTINCT FROM r.want THEN\n"
          "      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);\n"
          "    END IF;\n  END LOOP;\n"
          f"  IF EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version > '{V}') THEN\n"
          "    bad := bad || 'a later version is in the ledger: roll it back first'::text;\n  END IF;\n"
          + RB_PLAN +
          f"  v_off := (SELECT count(*) FROM {T_SET} s WHERE s.connections_enabled IS FALSE);\n"
          f"  v_ack := nullif(pg_catalog.current_setting('{ACK}', true), '');\n"
          + RB_ACK_MISSING +
          f"    bad := bad || format('%s brokerage(s) off, none acknowledged: AI app connections would work for them again; {ACK} not set', v_off);\n"
          + RB_ACK_COMPARE +
          "    bad := bad || format('acknowledged %s brokerage(s) off, found %s', v_ack, v_off);\n  END IF;\n"
          f"  IF cardinality(bad) > 0 THEN\n    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;\n  END IF;\nEND\n$pre4297p2rb$;\n")
RB_TERMS = ([(f'{fn} back', body_ok(r[0], OLD_MD5[fn])) for fn, r in REPLACED.items()]
            + [(f'{NEWFN} gone', f"pg_catalog.to_regprocedure('{NEWSIG}') IS NULL"),
               (f'feature {KEY} gone', f"NOT EXISTS (SELECT 1 FROM public.feature_definitions f WHERE f.key = '{KEY}')"),
               ('no ledger row', f"NOT EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{V}')")])
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: the six replaced functions back byte for byte with their grants, {NEWFN} dropped, the plan key and the\n"
            "-- ledger row deleted. The switch rows and their history are not touched (they belong to 20270101100000).\n"
            "-- From then on a brokerage that is off is off in the table only: AI app connections work for its people again.\n"
            "-- Refuses (nothing changed) while a function is not the one the migration wrote; a later version is in the ledger; a plan row or\n"
            "-- an override names the plan key; a brokerage is off and their exact number is not acknowledged. To acknowledge (the owner's\n"
            f"-- decision), send this line before the file, in the same call:  SET LOCAL {ACK} = '<n>';\n"
            "-- Lock: SHARE on org_ai_connection_settings until commit, so the number cannot change after it was read.\n"
            "SET LOCAL lock_timeout = '3s';\n" + LOCK + RB_PRE + '\n' + '\n'.join(OLD[fn] for fn in REPLACED) + '\n'
            + f"DROP FUNCTION {NEWSIG};\nDELETE FROM public.feature_definitions WHERE key = '{KEY}';\nDELETE FROM {LEDGER} WHERE version = '{V}';\n\n"
            + check_block('post4297p2rb', RB_TERMS, f'POST-CHECK ROLLBACK {V} FAILED'))


# ------------------------------------------------------------------------------------------------ read-only checks (raise when red)
def raising_read(name, what, terms, extra):
    label = name.upper()
    return (f"-- {name}-{V}.sql (generated by {REL}/gen.py; do not hand-edit). {what}\n"
            "-- One SELECT, writes nothing. All terms hold: one row, answer 'ok'. Otherwise it RAISES 22P02 with the terms in the text:\n"
            f"--   invalid input syntax for type integer: \"{label} {V} REFUSED: <term> | ... || VALUES: {{...}}\"\n"
            f"WITH term(k, ok) AS (VALUES\n{values(terms)}),\n"
            "bad AS (SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n"
            f"rep(v) AS (SELECT jsonb_build_object({extra}))\n"
            "SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n"
            f"            ELSE ('{label} {V} REFUSED: ' || (SELECT string_agg(b.k, ' | ' ORDER BY b.k COLLATE \"C\") FROM bad b) || ' || VALUES: ' || (SELECT r.v::text FROM rep r))::integer::text END AS answer,\n"
            "       (SELECT count(*) FROM term) AS terms_read, (SELECT r.v FROM rep r) AS reported;\n")


_REP = (f"'ledger_max', (SELECT max(m.version) FROM {LEDGER} m), 'brokerages_off', (SELECT count(*) FROM {T_SET} s WHERE s.connections_enabled IS FALSE),"
        " 'waiting_locks', (SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted)")
PRECHECK = raising_read('precheck', 'Run before the apply: the terms of the migration\'s own pre-check.', PRE_TERMS, _REP)
POSTCHECK = raising_read('postcheck', 'Run after the apply commits. Pins no plan row and no switch: both may change later.',
                         POST_TERMS + [(f'ledger {V} present', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{V}')")],
                         _REP + f", 'plan_rows', (SELECT count(*) FROM public.plan_features pf JOIN public.feature_definitions f ON f.id = pf.feature_id WHERE f.key = '{KEY}')")
FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK,
         f'{REL}/precheck-{V}.sql': PRECHECK, f'{REL}/postcheck-{V}.sql': POSTCHECK}
