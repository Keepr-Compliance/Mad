#!/usr/bin/env python3
"""BACKLOG-4276 team connect, PR 1: migration 20261220200000 "one connection, personal and team access" and its kit.

Writes (python3 -I gen.py):
  supabase/migrations/20261220200000_backlog_4276_team_connect.sql   the migration
  supabase/tests/backlog-4276-tc/apply-20261220200000.sql            the migration text unchanged, then its ledger row
  supabase/tests/backlog-4276-tc/rollback-20261220200000.sql         the eight replaced statements back byte for byte
  supabase/tests/backlog-4276-tc/postcheck-20261220200000.sql        read-only, one row: all_ok, checks, failed
  supabase/tests/backlog-4276-tc/harness-4276tc-*.sql                staged rolled-back calls (harness.py; WRITTEN, NOT SENT)

The eight replaced statements are taken from the migration that last wrote each one and changed only by the anchored
edits in EDITS; each source body's md5 must equal the pin that migration's own post-check holds.

  python3 -I gen.py                          write the files
  python3 -I gen.py check                    regenerate in memory; fail if a written file differs or a static rule is red
  python3 -I gen.py bodies                   every body md5
  python3 -I gen.py footprint                what the harness calls write and lock, for the send note
  python3 -I gen.py judge <answers> [call]   verdict on the saved answers (every call, or one call alone)
  python3 -I gen.py selftest [--control-green-ok]
  python3 -I gen.py later-pins <git ref>     rewrite later-pins.json from the later migrations on that ref (needs git)
"""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4276-tc'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"

V = '20261220200000'
PREV = '20261220190000'
NAME = 'backlog_4276_team_connect'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
# the versions that may already stand above this one (the hosted test database holds them; coordinator ruling: this one
# version is applied out of order there). None of them writes one of the eight functions or an object of this file.
KNOWN_LATER = ['20261221100000', '20261221110000', '20261221115000', '20261222100000', '20261222110000', '20261222120000',
               '20261222130000', '20261229100000', '20261229110000', '20261230100000', '20261230110000', '20261231100000',
               '20270101100000', '20270102100000']
LAST_FINAL_V = '20270101100000'   # what postcheck-final-4297p1.sql covers (20270102100000 has no named final)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def once(hay, needle, what):
    n = hay.count(needle)
    if n != 1:
        raise SystemExit(f'{what}: the anchor matches {n} times, not once: STOP')
    return hay.index(needle)


def edit(text, old, new, what):
    once(text, old, what)
    return text.replace(old, new)


def statement(path, fn):
    """the last CREATE OR REPLACE FUNCTION public.<fn>( statement of a migration through its closing '$fn$;' line, plus the
    REVOKE / GRANT lines right after it that name the function"""
    t = rd(path)
    i = t.rindex(f'CREATE OR REPLACE FUNCTION public.{fn}(')
    end = '\n$fn$;\n'
    j = t.index(end, i) + len(end)
    out = t[i:j]
    for line in t[j:].split('\n'):
        if (line.startswith('REVOKE ') or line.startswith('GRANT ')) and f'public.{fn}(' in line:
            out += line + '\n'
        else:
            break
    return out


def prosrc(stmt, dollar='$fn$'):
    return stmt[stmt.index(dollar) + len(dollar):stmt.rindex(dollar)]


# ------------------------------------------------------------------------------------------------ replaced statements
M_CONSENT = 'supabase/migrations/20261220100000_backlog_4271_message_consent.sql'
M_T1 = 'supabase/migrations/20261220150000_backlog_4276_team_settings.sql'
M_T2 = 'supabase/migrations/20261220160000_backlog_4276_team_readers.sql'
M_T3 = 'supabase/migrations/20261220170000_backlog_4276_team_wording.sql'
SIG = {
    '_mcp_enter': 'public._mcp_enter(bytea,text,text)',
    '_mcp_conn_team': 'public._mcp_conn_team(uuid)',
    'mcp_team_access': 'public.mcp_team_access(text,bytea,text)',
    'mcp_authorize_view': 'public.mcp_authorize_view(text,bytea)',
    'mcp_authorize_approve': 'public.mcp_authorize_approve(text,bytea,text,bytea)',
    'mcp_exchange_code': 'public.mcp_exchange_code(text,bytea,text,text,text,text,bytea,bytea)',
    'ai_app_notice_claim': 'public.ai_app_notice_claim(integer)',
    'mcp_list_my_connection_access': 'public.mcp_list_my_connection_access()',
}
SRC = {'_mcp_enter': M_T2, '_mcp_conn_team': M_T2, 'mcp_team_access': M_T2, 'mcp_authorize_view': M_T1, 'mcp_authorize_approve': M_T1,
       'mcp_exchange_code': M_T3, 'ai_app_notice_claim': M_T3, 'mcp_list_my_connection_access': M_CONSENT}
# the pins the source migrations' own post-checks hold
PRE_PINS = {'_mcp_enter': 'b5642ed5a3013cdab86fc092ad98954d', '_mcp_conn_team': '7ed1cd8f6448ad60aab4d2b419c87768',
            'mcp_team_access': 'a3cc7765e486724561ae1fca5d91e2d6', 'mcp_authorize_view': 'a177bc0b4602a32912d5db11d979f07c',
            'mcp_authorize_approve': '9a3c5583584902b3115fcbd3f64ae64d', 'mcp_exchange_code': 'c68ef3eec0c16c298d46db3508ba2686',
            'ai_app_notice_claim': '912bf44d97f62792edd08b5344b6e2fe', 'mcp_list_my_connection_access': '2abce2b1842a3fe93294e8f5f0e53d95'}
OLD = {fn: statement(SRC[fn], fn) for fn in SIG}
for _fn, _pin in PRE_PINS.items():
    assert md5(prosrc(OLD[_fn])) == _pin and _pin in rd(SRC[_fn]), (_fn, md5(prosrc(OLD[_fn])), 'the source body is not the pinned one')
# no migration between the source and this one writes the function (a later writer would be silently undone)
for _f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
    if _f.endswith('.sql') and _f[:14] < V:
        _t = None
        for _fn in SIG:
            if _f[:14] > os.path.basename(SRC[_fn])[:14]:
                _t = rd('supabase/migrations/' + _f) if _t is None else _t
                assert f'FUNCTION public.{_fn}(' not in re.sub(r'--[^\n]*', '', _t).replace('REVOKE', ''), (_f, _fn, 'a later migration writes it')

# called, not changed: pinned in the pre-check at the body their own migration's post-check holds
DEP_PINS = {'public._mcp_team_org(uuid,uuid)': '4a7faca83902de141ef609634c368ac8',
            'public._mcp_team_min_notice()': '461c5d2da0eff2e7b0b03529eba14b5d',
            'public._mcp_granted_scope(text)': 'c82560997ffd376ccef7b39c722d48d2',
            'public._mcp_entitlement_now()': '0e15de585e7f0deeeb299b8d9f30ac5c',
            'public._mcp_impersonating(uuid)': '4acea2daf391be7e3d2e5d7cca11c069',
            'public._mcp_refuse(text)': '7405e2d7da7678ee28bf5fc298ec407d',
            'public._mcp_connection_scope_fixed()': '798722e209532bfdf6c0d4e09272cdea',
            'public._mcp_templates_org(uuid)': 'e7b47a56e66dfc593b69a71b28350d46',
            'public._mcp_templates_min_notice()': '60f91f4ae99b4d0fd5f6aab4fd3eba67',
            'public._mcp_conn_can_write(uuid)': 'b5ca801bf23e9cc20046c36b82efe416'}
for _sig, _pin in DEP_PINS.items():
    assert any(_pin in rd(p) for p in (M_T1, M_T2, 'supabase/migrations/20261203110000_backlog_4271_message_readers.sql',
                                       'supabase/tests/backlog-4263-prod/postcheck-final-4276t5.sql')), _sig

VIEW_BLOCK_OLD = (
    "  -- BACKLOG-4276 T1: a request for 'mcp:team' is shown only to a caller who may have team tools now; any other\n"
    "  -- caller is refused, never shown another scope instead. Approve checks again.\n"
    "  IF (SELECT r.scope FROM public.mcp_authorization_requests r WHERE r.id = p_request_id) = 'mcp:team'   /*TEAM:view_read*/\n"
    "     AND public._mcp_team_connect_ok() IS NOT TRUE THEN                                          /*TEAM:view_check*/\n"
    "    RETURN public._mcp_refuse('not_entitled');\n"
    "  END IF;\n")
VIEW_BLOCK_NEW = (
    "  -- BACKLOG-4276: what this person may have now (_mcp_connect_offer) decides what the page shows; it is stamped on the\n"
    "  -- request and approve grants exactly that. NULL: a request for 'mcp:team' by a person without team tools.\n"
    "  v_access := public._mcp_connect_offer((SELECT r.scope FROM public.mcp_authorization_requests r WHERE r.id = p_request_id)) ->> 'access';   /*OFFER:view*/\n"
    "  IF v_access IS NULL THEN\n"
    "    RETURN public._mcp_refuse('not_entitled');\n"
    "  END IF;\n")
APPROVE_BLOCK_OLD = (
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
    "  END IF;\n")
APPROVE_READ = "  v_access := (SELECT r.access_shown FROM public.mcp_authorization_requests r WHERE r.id = p_request_id AND r.claimed_by = v_uid);   /*OFFER:read*/\n"
APPROVE_UNSTAMPED = ("  IF v_access IS NULL THEN                                                                      /*OFFER:stamped*/\n"
                     "    RETURN public._mcp_refuse('request_invalid');\n"
                     "  END IF;\n")
APPROVE_CHECK = (
    "  v_offer := public._mcp_connect_offer(CASE WHEN v_access = 'team' THEN 'mcp:team' ELSE 'mcp:read' END);   /*OFFER:recheck*/\n"
    "  v_lost_personal := v_access IN ('personal', 'both') AND (v_offer -> 'personal') IS DISTINCT FROM to_jsonb(true);   /*OFFER:personal*/\n"
    "  v_lost_team := v_access IN ('both', 'team') AND (v_offer -> 'team') IS DISTINCT FROM to_jsonb(true);   /*OFFER:team*/\n"
    "  IF v_access = 'both' AND v_lost_personal <> v_lost_team THEN                                  /*OFFER:half*/\n"
    "    RETURN public._mcp_refuse('request_invalid');\n"
    "  END IF;\n"
    "  IF v_lost_personal OR v_lost_team THEN                                                        /*OFFER:lost*/\n"
    "    RETURN public._mcp_refuse('not_entitled');\n"
    "  END IF;\n")
APPROVE_BLOCK_NEW = (
    "  -- BACKLOG-4276: what the page showed this person (stamped by view) must still be theirs; all of it is granted. A\n"
    "  -- request no one was shown is refused. Shown both and one part lost: request_invalid, so the next page shows what\n"
    "  -- is left; nothing left: not_entitled. Read without a lock; the UPDATE below requires the same stamp.\n"
    + APPROVE_READ + APPROVE_UNSTAMPED + APPROVE_CHECK)
INSERT_SCOPE = "         CASE WHEN v_access = 'team' THEN 'mcp:team' ELSE public._mcp_granted_scope(v_req.scope) END /*SCOPE:approve*/, s.notice_version, 'pending',\n"
INSERT_TEAM = "         v_req.message_scope_shown, v_req.message_text_days_shown, v_req.message_email_days_shown,   /*CONSENT:ceiling*/\n         v_access IN ('both', 'team')                                                            /*OFFER:grant*/\n"
UPDATE_SAME = "     AND r.access_shown = v_access                                                               /*OFFER:same*/\n"
VIEW_SCOPE = "           'scope', CASE WHEN v_req.access_shown = 'team' THEN 'mcp:team' ELSE v_req.scope END,   /*SCOPE:view*/\n"
VIEW_TEAM = "           'team', v_req.access_shown IN ('both', 'team'),                                        /*OFFER:shown*/\n"
NOTICE_VALUES = ("         c.team_access,                                                                           /*NOTICE:team*/\n"
                 "         c.scope IN ('mcp:read', 'mcp:todos')                                                     /*NOTICE:personal*/\n")
ENTER_TEAM = "              THEN c.team_access                                                              /*TEAM:team_tools*/\n"
CONN_TEAM = "                    AND c.team_access                                                              /*TEAMCONN:access*/\n"
ACCESS_ROW = ("  RETURN jsonb_build_object('ok', true, 'team', public._mcp_conn_team(v_conn) IS TRUE,           /*ACCESS:team*/\n"
              "    'personal', (SELECT c.scope IN ('mcp:read', 'mcp:todos') FROM public.mcp_connections c WHERE c.id = v_conn) IS TRUE);   /*ACCESS:personal*/\n")
LIST_TEAM = ("             'email_days', c.message_email_days_max,\n"
             "             'team', public._mcp_conn_team(c.id) IS TRUE,                                      /*ACCESSLIST:team*/\n"
             "             'templates_reconnect', c.id = ANY (v_templates), 'team_reconnect', c.id = ANY (v_team))   /*ACCESSLIST:reconnect*/\n")
# the two "connecting this app again would add something" keys: read before the list, each in its own block, so an error
# leaves that key false and the list still answers
LIST_TPL_FEATURE = "    IF public._mcp_templates_org(v_uid) IS NOT NULL THEN                                        /*RECONNECT:feature*/\n"
LIST_TPL_VERSION = "                     AND c.notice_version < public._mcp_templates_min_notice()                  /*RECONNECT:version*/\n"
LIST_TPL_WRITE = "                     AND public._mcp_conn_can_write(c.id) IS TRUE);                             /*RECONNECT:todos*/\n"
LIST_TEAM_OFFER = "    IF (public._mcp_connect_offer('mcp:read') ->> 'access') IN ('both', 'team') THEN             /*RECONNECT:offer*/\n"
LIST_TEAM_GRANT = "                     AND NOT c.team_access);                                                    /*RECONNECT:granted*/\n"
LIST_HANDLER = lambda v: f"  EXCEPTION WHEN OTHERS THEN\n    {v} := '{{}}';                                                                       /*RECONNECT:closed*/\n"
LIST_KEYS_BLOCK = (
    "  -- the caller's own connections that would get checklist templates, or team tools, if the app were connected again\n"
    "  BEGIN\n" + LIST_TPL_FEATURE
    + "      v_templates := ARRAY(SELECT c.id FROM public.mcp_connections c\n"
    "                   WHERE c.user_id = v_uid AND c.status = 'active'\n" + LIST_TPL_VERSION + LIST_TPL_WRITE
    + "    END IF;\n" + LIST_HANDLER('v_templates') + "  END;\n"
    "  BEGIN\n" + LIST_TEAM_OFFER
    + "      v_team := ARRAY(SELECT c.id FROM public.mcp_connections c\n"
    "                   WHERE c.user_id = v_uid AND c.status = 'active'\n" + LIST_TEAM_GRANT
    + "    END IF;\n" + LIST_HANDLER('v_team') + "  END;\n")

# name -> [(old, new)]: each anchor must match exactly once in that statement
EDITS = {
    '_mcp_enter': [
        ("     -- BACKLOG-4276 T2: a team tool needs a connection granted 'mcp:team'; every other tool keeps the T1 rule\n",
         "     -- BACKLOG-4276: a team tool needs a connection with team access; every other tool keeps the T1 rule\n"),
        ("              THEN c.scope = 'mcp:team'                                                       /*TEAM:team_tools*/\n", ENTER_TEAM)],
    '_mcp_conn_team': [
        ("                    AND c.scope = 'mcp:team'                                                       /*TEAMCONN:scope*/\n", CONN_TEAM)],
    'mcp_team_access': [
        ("  RETURN jsonb_build_object('ok', true, 'team', public._mcp_conn_team(v_conn) IS TRUE);           /*ACCESS:team*/\n", ACCESS_ROW)],
    'mcp_authorize_view': [
        ("  v_lt    text;\n", "  v_lt    text;\n  v_access text;\n"),
        (VIEW_BLOCK_OLD, VIEW_BLOCK_NEW),
        ("         scope = public._mcp_granted_scope(r.scope),                                             /*SCOPE:view_store*/\n",
         "         scope = public._mcp_granted_scope(r.scope),                                             /*SCOPE:view_store*/\n"
         "         access_shown = v_access,                                                                /*OFFER:stamp*/\n"),
        ("           'scope', v_req.scope,                                                                  /*SCOPE:view*/\n", VIEW_SCOPE + VIEW_TEAM)],
    'mcp_authorize_approve': [
        ("  v_team boolean;\n", "  v_access text;\n  v_offer jsonb;\n  v_lost_personal boolean;\n  v_lost_team boolean;\n"),
        (APPROVE_BLOCK_OLD, APPROVE_BLOCK_NEW),
        ("     AND (r.scope IS NOT DISTINCT FROM 'mcp:team') = v_team                                      /*TEAM:same*/\n", UPDATE_SAME),
        ("                                     message_scope_max, message_text_days_max, message_email_days_max)\n",
         "                                     message_scope_max, message_text_days_max, message_email_days_max, team_access)\n"),
        ("         public._mcp_granted_scope(v_req.scope) /*SCOPE:approve*/, s.notice_version, 'pending',\n", INSERT_SCOPE),
        ("         v_req.message_scope_shown, v_req.message_text_days_shown, v_req.message_email_days_shown   /*CONSENT:ceiling*/\n", INSERT_TEAM)],
    'mcp_exchange_code': [
        ("message_scope_max, message_text_days, message_email_days, team)\n", "message_scope_max, message_text_days, message_email_days, team, personal)\n"),
        ("         c.scope = 'mcp:team'                                                                     /*NOTICE:team*/\n", NOTICE_VALUES)],
    'ai_app_notice_claim': [
        ("              n.message_scope_max, n.message_text_days, n.message_email_days, n.team)\n",
         "              n.message_scope_max, n.message_text_days, n.message_email_days, n.team, n.personal)\n"),
        ("                                               'team', u.team) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/\n",
         "                                               'team', u.team, 'personal', u.personal) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/\n")],
    'mcp_list_my_connection_access': [
        ("  v_uid uuid := auth.uid();\nBEGIN\n", "  v_uid uuid := auth.uid();\n  v_templates uuid[] := '{}';\n  v_team uuid[] := '{}';\nBEGIN\n"),
        ("  RETURN jsonb_build_object('ok', true, 'connections', coalesce((\n", LIST_KEYS_BLOCK + "  RETURN jsonb_build_object('ok', true, 'connections', coalesce((\n"),
        ("             'email_days', c.message_email_days_max)\n", LIST_TEAM)],
}


def apply_edits(fn):
    s = OLD[fn]
    for n, (old, new) in enumerate(EDITS[fn]):
        s = edit(s, old, new, f'{fn} edit {n}')
    return s


NEW = {fn: apply_edits(fn) for fn in SIG}
POST_PINS = {fn: md5(prosrc(NEW[fn])) for fn in SIG}
assert all(POST_PINS[f] != PRE_PINS[f] for f in SIG)
# (SECURITY DEFINER, volatility, the roles beside the owner that hold EXECUTE)
MODES = {'_mcp_enter': (False, 'v', ()), '_mcp_conn_team': (False, 's', ()), 'mcp_team_access': (True, 's', ('anon',)),
         'mcp_authorize_view': (True, 'v', ('authenticated',)), 'mcp_authorize_approve': (True, 'v', ('authenticated',)),
         'mcp_exchange_code': (True, 'v', ('anon',)), 'ai_app_notice_claim': (True, 'v', ('service_role',)),
         'mcp_list_my_connection_access': (True, 's', ('authenticated',))}

# ------------------------------------------------------------------------------------------------ new functions
# reasons for which Keepr Cloud is certainly off for the person: no licence, or not switched on. Any other reason (the state
# could not be read, the Keepr Cloud notice is outdated, a reason added later) is not one: team-only is not offered then
OFF_REASONS = ['no_license', 'assignment_lapsed', 'member_inactive', 'billing_off', 'plan_disallows', 'not_enabled']
OFFER_RULE = "  v_team := coalesce(jsonb_array_length(public._mcp_team_org(v_uid, NULL::uuid) -> 'brokerages') > 0, false);   /*OFFER:team_rule*/\n"
OFFER_OFF = ("  v_off := NOT v_personal AND coalesce(v_ent ->> 'reason', '') IN ("
             + ', '.join(lit(r) for r in OFF_REASONS[:4]) + ",\n"
             "                                                                  " + ', '.join(lit(r) for r in OFF_REASONS[4:]) + ");   /*OFFER:cloud_off*/\n")
OFFER = (
    "CREATE OR REPLACE FUNCTION public._mcp_connect_offer(p_scope text)\n"
    "RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$\n"
    "DECLARE\n"
    "  v_uid      uuid := auth.uid();\n"
    "  v_ent      jsonb;\n"
    "  v_personal boolean := false;\n"
    "  v_off      boolean := false;\n"
    "  v_team     boolean := false;\n"
    "BEGIN\n"
    "  -- personal access: the Keepr Cloud rule approve has had since 20261112170000. Not read for a team-only request\n"
    "  IF p_scope IS DISTINCT FROM 'mcp:team' THEN\n"
    "    IF (SELECT s.connect_requires_cloud FROM public.mcp_settings s WHERE s.id) IS NOT FALSE THEN   /*OFFER:cloud*/\n"
    "      v_ent := public._mcp_entitlement_now();\n"
    "      v_personal := (v_ent -> 'entitled') IS NOT DISTINCT FROM to_jsonb(true);\n"
    "    ELSE\n"
    "      v_personal := true;\n"
    "    END IF;\n"
    "  END IF;\n"
    "  -- team access: the rule the team tools apply on every call (_mcp_team_org), with one brokerage or several. An error\n"
    "  -- while reading it is no team access, so it cannot stop a personal connection\n"
    "  BEGIN\n"
    + OFFER_RULE.replace('  v_team', '    v_team', 1)
    + "  EXCEPTION WHEN OTHERS THEN\n"
    "    v_team := false;\n"
    "  END;\n"
    "  -- team only is offered in place of personal access only when Keepr Cloud is certainly off for the person: otherwise the\n"
    "  -- page is the personal one and approve refuses (not_entitled), so no working personal connection is replaced\n"
    + OFFER_OFF
    + "  RETURN jsonb_build_object('personal', v_personal, 'team', v_team, 'access',\n"
    "    CASE WHEN p_scope = 'mcp:team' THEN CASE WHEN v_team THEN 'team' END\n"
    "         WHEN v_personal AND v_team THEN 'both'\n"
    "         WHEN v_team AND v_off THEN 'team'\n"
    "         ELSE 'personal' END);                                                                   /*OFFER:access*/\n"
    "END\n"
    "$fn$;\n"
    "REVOKE ALL ON FUNCTION public._mcp_connect_offer(text) FROM PUBLIC, anon, authenticated, service_role;\n")
OFFER_RULE = OFFER_RULE.replace('  v_team', '    v_team', 1)
FIXED = (
    "CREATE OR REPLACE FUNCTION public._mcp_connection_team_access_fixed()\n"
    "RETURNS trigger LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$\n"
    "BEGIN\n"
    "  IF (TG_OP = 'UPDATE' AND TG_WHEN = 'BEFORE' AND TG_LEVEL = 'ROW' AND TG_TABLE_SCHEMA = 'public'\n"
    "      AND TG_TABLE_NAME = 'mcp_connections') IS NOT TRUE THEN\n"
    "    RAISE EXCEPTION '_mcp_connection_team_access_fixed runs only as the mcp_connections trigger';\n"
    "  END IF;\n"
    "  IF NEW.team_access IS DISTINCT FROM OLD.team_access THEN\n"
    "    RAISE EXCEPTION 'mcp_connections.team_access cannot be changed (connection %)', OLD.id;    /*FIXED:team_access*/\n"
    "  END IF;\n"
    "  RETURN NEW;\n"
    "END\n"
    "$fn$;\n"
    "REVOKE ALL ON FUNCTION public._mcp_connection_team_access_fixed() FROM PUBLIC, anon, authenticated, service_role;\n")
TRIGGER = ("CREATE OR REPLACE TRIGGER mcp_connections_team_access_fixed\n"
           "  BEFORE UPDATE ON public.mcp_connections\n"
           "  FOR EACH ROW WHEN (OLD.team_access IS DISTINCT FROM NEW.team_access)\n"
           "  EXECUTE FUNCTION public._mcp_connection_team_access_fixed();\n")
ADDED = {'_mcp_connect_offer': OFFER, '_mcp_connection_team_access_fixed': FIXED}
ADDED_SIG = {'_mcp_connect_offer': 'public._mcp_connect_offer(text)', '_mcp_connection_team_access_fixed': 'public._mcp_connection_team_access_fixed()'}
ALL_SIG = {**SIG, **ADDED_SIG}
ALL_PINS = {**POST_PINS, **{fn: md5(prosrc(s)) for fn, s in ADDED.items()}}
ALL_MODES = {**MODES, '_mcp_connect_offer': (False, 'v', ()), '_mcp_connection_team_access_fixed': (False, 'v', ())}

# ------------------------------------------------------------------------------------------------ the migration
LOCKS = ("LOCK TABLE public.mcp_authorization_requests IN ACCESS EXCLUSIVE MODE;\n"
         "LOCK TABLE public.mcp_connections IN ACCESS EXCLUSIVE MODE;\n"
         "LOCK TABLE public.ai_app_connect_notices IN ACCESS EXCLUSIVE MODE;\n")
DDL = (
    "ALTER TABLE public.mcp_authorization_requests ADD COLUMN access_shown text NULL\n"
    "  CONSTRAINT mcp_authorization_requests_access_shown_ck CHECK (access_shown IN ('personal', 'both', 'team'));\n"
    "ALTER TABLE public.mcp_connections ADD COLUMN team_access boolean NOT NULL DEFAULT false;\n"
    "ALTER TABLE public.ai_app_connect_notices ADD COLUMN personal boolean NOT NULL DEFAULT true;\n"
    "DO $backfill4276tc$\n"
    "BEGIN\n"
    "  UPDATE public.mcp_connections SET team_access = true WHERE scope = 'mcp:team';                 /*BACKFILL:connections*/\n"
    "  UPDATE public.ai_app_connect_notices SET personal = false WHERE team;                          /*BACKFILL:notices*/\n"
    "END\n"
    "$backfill4276tc$;\n"
    "ALTER TABLE public.mcp_connections ADD CONSTRAINT mcp_connections_team_access_ck CHECK (scope <> 'mcp:team' OR team_access);\n"
    "ALTER TABLE public.ai_app_connect_notices ADD CONSTRAINT ai_app_connect_notices_access_ck CHECK (personal OR team);\n")

BACKFILL_CONN = next(l + '\n' for l in DDL.split('\n') if 'BACKFILL:connections' in l)
BACKFILL_NOTE = next(l + '\n' for l in DDL.split('\n') if 'BACKFILL:notices' in l)
CONN_CHECK = next(l + '\n' for l in DDL.split('\n') if 'mcp_connections_team_access_ck' in l)
HEADER = f"""-- ============================================================================
-- Migration {V}: one AI app connection can carry personal access, team access, or both (BACKLOG-4276)
--
-- Columns: mcp_connections.team_access boolean NOT NULL DEFAULT false (CHECK: scope 'mcp:team' has it true; trigger
--   mcp_connections_team_access_fixed: never changed on a row, as the scope); mcp_authorization_requests.access_shown
--   text NULL ('personal', 'both', 'team': what the approval page showed; NULL: not shown since this migration);
--   ai_app_connect_notices.personal boolean NOT NULL DEFAULT true (CHECK: personal or team). Existing 'mcp:team'
--   connections get team_access true, existing team notices personal false; every other row keeps the default.
-- A connection: personal = scope 'mcp:read' or 'mcp:todos', team_access false; both = the same scopes, team_access true;
--   team only = scope 'mcp:team', team_access true.
-- New functions (no API role): _mcp_connect_offer(text), what the signed-in person may have now, read by view and
--   approve; _mcp_connection_team_access_fixed(), the trigger's.
-- Replaced (pre-check pins each at its current body, post-check at the new one; signatures, owners, modes, grants unchanged):
--   mcp_authorize_view             stamps access_shown; the answer also carries team
--   mcp_authorize_approve          grants exactly what was stamped, when the person may still have all of it
--   mcp_exchange_code              the connect notice's team and personal flags; nothing else
--   _mcp_enter, _mcp_conn_team     team tools need team_access; _mcp_enter answers the same fields as before
--   mcp_team_access                also answers personal
--   ai_app_notice_claim            each notice also carries personal
--   mcp_list_my_connection_access  each connection also carries team, templates_reconnect and team_reconnect
-- mcp_settings.notice_version is not changed.
-- Order: pre-check; the three tables locked in the order the consent functions use; columns, checks, trigger; functions;
--   post-check. Locks until commit: ACCESS EXCLUSIVE on mcp_authorization_requests, mcp_connections and
--   ai_app_connect_notices. lock_timeout 3s first: a lock not obtained in 3 seconds fails the migration, nothing applied.
--   No table is rewritten: each added column has a constant default or none.
-- Deploy order: the portal that accepts the new answers first, then this migration. Undo: this first, then the portal.
-- Rollback: {REL}/rollback-{V}.sql
-- Generated by {REL}/gen.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""


def pins_values(d):
    return ',\n'.join(f"      ({lit(sig)}, '{v}')" for sig, v in d.items())


PRE = f"""DO $pre4276tc$
DECLARE bad text[] := '{{}}'; v text; r record;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN
    bad := bad || 'ledger {V} already present'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}') THEN
    bad := bad || 'ledger {PREV} missing'::text;
  END IF;
  FOR r IN SELECT * FROM (VALUES
{pins_values({**{SIG[f]: PRE_PINS[f] for f in SIG}, **DEP_PINS})}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  FOR r IN SELECT * FROM (VALUES ('public.mcp_connections', 'team_access'), ('public.mcp_authorization_requests', 'access_shown'),
                                 ('public.ai_app_connect_notices', 'personal')) x(tab, col) LOOP
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass(r.tab) AND a.attname = r.col AND NOT a.attisdropped) THEN
      bad := bad || (r.tab || '.' || r.col || ' already present');
    END IF;
  END LOOP;
  IF pg_catalog.to_regprocedure('public._mcp_connect_offer(text)') IS NOT NULL
     OR pg_catalog.to_regprocedure('public._mcp_connection_team_access_fixed()') IS NOT NULL THEN
    bad := bad || 'a function of {V} already exists'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = 'mcp_connections_scope_fixed' AND NOT t.tgisinternal AND t.tgenabled = 'O'
                  AND t.tgrelid = pg_catalog.to_regclass('public.mcp_connections')) THEN
    bad := bad || 'trigger mcp_connections_scope_fixed missing or disabled'::text;
  END IF;
  IF ((SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) >= public._mcp_team_min_notice()) IS NOT TRUE THEN
    bad := bad || 'mcp_settings.notice_version is below the version team access needs'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276tc$;
"""

fnproc = lambda sig: f'pg_catalog.to_regprocedure({lit(sig)})'
cls = lambda t: f'pg_catalog.to_regclass({lit("public." + t)})'
ROLES = ('public', 'anon', 'authenticated', 'service_role')


def fn_rows(pins, modes=None, sigs=None):
    modes, sigs = modes or ALL_MODES, sigs or ALL_SIG
    out = []
    for fn, pin in pins.items():
        definer, vol, who = modes[fn]
        p = f'FROM pg_catalog.pg_proc p WHERE p.oid = {fnproc(sigs[fn])}'
        out.append(f"    ('{fn} body', (SELECT md5(p.prosrc) {p}) IS NOT DISTINCT FROM '{pin}')")
        out.append(f"    ('{fn} owner mode config', (SELECT pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.prosecdef = {str(definer).lower()}"
                   f" AND p.provolatile = '{vol}' AND p.proconfig = ARRAY['search_path=\"\"'] {p}) IS TRUE)")
        for r in ROLES:
            out.append(f"    ('{fn} execute {r}', has_function_privilege('{r}', {fnproc(sigs[fn])}, 'EXECUTE') = {str(r in who).lower()})")
    return out


def column_row(t, c, typ, notnull, default):
    want = f"'{typ}' AND a.attnotnull = {str(notnull).lower()} AND pg_catalog.pg_get_expr(d.adbin, d.adrelid) IS NOT DISTINCT FROM {lit(default) if default else 'NULL'}"
    return (f"    ('{t}.{c}', (SELECT pg_catalog.format_type(a.atttypid, a.atttypmod) = {want} FROM pg_catalog.pg_attribute a"
            f" LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum WHERE a.attrelid = {cls(t)}"
            f" AND a.attname = '{c}' AND NOT a.attisdropped) IS TRUE)")


def check_row(t, name, parts):
    likes = ' AND '.join(f"pg_catalog.pg_get_constraintdef(k.oid) LIKE '%{p.replace(chr(39), chr(39) * 2)}%'" for p in parts)
    return (f"    ('{name}', (SELECT k.convalidated AND {likes} FROM pg_catalog.pg_constraint k WHERE k.conrelid = {cls(t)}"
            f" AND k.contype = 'c' AND k.conname = '{name}') IS TRUE)")


OBJECT_ROWS = [
    column_row('mcp_connections', 'team_access', 'boolean', True, 'false'),
    column_row('mcp_authorization_requests', 'access_shown', 'text', False, None),
    column_row('ai_app_connect_notices', 'personal', 'boolean', True, 'true'),
    check_row('mcp_connections', 'mcp_connections_team_access_ck', ['mcp:team', 'team_access']),
    check_row('mcp_authorization_requests', 'mcp_authorization_requests_access_shown_ck', ["'personal'", "'both'", "'team'"]),
    check_row('ai_app_connect_notices', 'ai_app_connect_notices_access_ck', ['personal', 'team']),
    "    ('trigger mcp_connections_team_access_fixed', (SELECT t.tgenabled = 'O' AND t.tgqual IS NOT NULL AND t.tgfoid = pg_catalog.to_regprocedure('public._mcp_connection_team_access_fixed()')"
    " AND t.tgtype = 19 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('public.mcp_connections') AND t.tgname = 'mcp_connections_team_access_fixed') IS TRUE)",
    "    ('trigger mcp_connections_scope_fixed', EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('public.mcp_connections')"
    " AND t.tgname = 'mcp_connections_scope_fixed' AND t.tgenabled = 'O'))",
    "    ('three tables no API privilege', NOT EXISTS (SELECT 1 FROM unnest(ARRAY['mcp_connections', 'mcp_authorization_requests', 'ai_app_connect_notices']) t(n), unnest(ARRAY['anon', 'authenticated']) r(n)"
    " WHERE has_table_privilege(r.n::name, pg_catalog.to_regclass('public.' || t.n)::oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')))",
    "    ('approval page version covers team access', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) >= public._mcp_team_min_notice())",
]
DEP_ROWS = [f"    ('unchanged {sig[7:]}', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {fnproc(sig)}) IS NOT DISTINCT FROM '{pin}')"
            for sig, pin in DEP_PINS.items()]
# rows that hold only right after the migration (a later connect may change them)
MIG_ONLY_ROWS = ["    ('no connection got team access by the default', NOT EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.team_access AND c.scope <> 'mcp:team'))"]


def check_block(tag, rows, msg):
    return (f"DO ${tag}$\nDECLARE bad text[];\nBEGIN\n"
            "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(rows) + "\n  ) c(k, ok)\n"
            "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
            f"    RAISE EXCEPTION '{msg}: %', bad;\n  END IF;\nEND\n${tag}$;\n")


POST = check_block('post4276tc', fn_rows(ALL_PINS) + OBJECT_ROWS + DEP_ROWS + MIG_ONLY_ROWS, f'POST-CHECK {V} FAILED')
ORDER = ['_mcp_conn_team', '_mcp_enter', 'mcp_team_access', 'mcp_authorize_view', 'mcp_authorize_approve', 'mcp_exchange_code',
         'ai_app_notice_claim', 'mcp_list_my_connection_access']
assert sorted(ORDER) == sorted(SIG)
_anon = {'mcp_team_access': "-- Intentionally callable by anon: the broker portal server asks what a connection may use for its tool list (portal secret and token checked inside)\n",
         'mcp_exchange_code': "-- Intentionally callable by anon: OAuth token exchange for a registered client (portal secret checked inside)\n"}
_bar = lambda s: '-- ============================================================================ ' + s + '\n'
MIGRATION = (HEADER + '\n' + PRE + '\n' + _bar('columns and checks') + LOCKS + DDL + '\n'
             + _bar('team access is never changed on a connection') + FIXED + TRIGGER + '\n'
             + _bar('what the signed-in person may have now') + OFFER + '\n'
             + _bar('replaced') + '\n'.join(_anon.get(fn, '') + NEW[fn] for fn in ORDER) + '\n'
             + _bar('post-check') + POST)
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4276tc\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- PRE-APPLY CHECK: apply only after the portal that accepts the new answers is live on this database's portal.\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_TEAM = ("  SELECT count(*) INTO n FROM public.mcp_connections c WHERE c.team_access;\n"
           "  IF n > 0 THEN                                                                                  /*RB:team_rows*/\n"
           "    bad := bad || (n || ' connection(s) with team access; see the README, then run this file again');\n"
           "  END IF;\n")
RB_NOTICE = ("  SELECT count(*) INTO n FROM public.ai_app_connect_notices x WHERE x.status = 'due' AND x.team;\n"
             "  IF n > 0 THEN                                                                                  /*RB:due_notice*/\n"
             "    bad := bad || (n || ' due connect notice(s) with team access; let the notice job send them, then run this file again');\n"
             "  END IF;\n")
# A later version may stay only when BOTH hold: it is in KNOWN_LATER, and its ledger row is OLDER than this migration's own
# (age(xmin): the transaction that wrote the row). That is true only where this migration was applied below versions that
# were there first, the hosted test database. Where versions are applied in order (production) every later row is newer than
# this one's, so any later version refuses, known or not. Rows written by one transaction are equally old: refused as well.
RB_ORDER = ("\n                  AND pg_catalog.age(m.xmin) > (SELECT pg_catalog.age(f.xmin) FROM supabase_migrations.schema_migrations f"
            f" WHERE f.version = '{V}')   /*RB:order*/")
RB_LATER = ("  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '" + V + "') THEN   /*RB:own_row*/\n"
            f"    bad := bad || 'ledger {V} missing'::text;\n"
            "  END IF;\n"
            "  SELECT string_agg(m.version, ', ' ORDER BY m.version) INTO v FROM supabase_migrations.schema_migrations m\n"
            f"   WHERE m.version > '{V}'\n"
            "     AND NOT (m.version = ANY (ARRAY[" + ', '.join(lit(x) for x in KNOWN_LATER) + "])" + RB_ORDER + "\n"
            "             );\n"
            "  IF v IS NOT NULL THEN                                                                          /*RB:later*/\n"
            "    bad := bad || ('later version(s) in the ledger, applied after this migration or not known to this file: ' || v);\n"
            "  END IF;\n")
RB_PRE = f"""DO $pre4276tcrb$
DECLARE bad text[] := '{{}}'; v text; r record; n bigint;
BEGIN
  FOR r IN SELECT * FROM (VALUES
{pins_values({ALL_SIG[f]: ALL_PINS[f] for f in ALL_SIG})}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN                                                            /*RB:bodies*/
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
{RB_LATER}  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
{RB_TEAM}{RB_NOTICE}  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276tcrb$;
"""
RB_EXPIRE = "UPDATE public.mcp_authorization_requests SET expires_at = '-infinity' WHERE status = 'pending' AND access_shown IS NOT NULL;   /*RB:expire*/\n"
RB_DROP = ("DROP TRIGGER mcp_connections_team_access_fixed ON public.mcp_connections;\n"
           "DROP FUNCTION public._mcp_connection_team_access_fixed();\n"
           "DROP FUNCTION public._mcp_connect_offer(text);\n"
           "ALTER TABLE public.mcp_connections DROP CONSTRAINT mcp_connections_team_access_ck;\n"
           "ALTER TABLE public.mcp_connections DROP COLUMN team_access;\n"
           "ALTER TABLE public.mcp_authorization_requests DROP CONSTRAINT mcp_authorization_requests_access_shown_ck;\n"
           "ALTER TABLE public.mcp_authorization_requests DROP COLUMN access_shown;\n"
           "ALTER TABLE public.ai_app_connect_notices DROP CONSTRAINT ai_app_connect_notices_access_ck;\n"
           "ALTER TABLE public.ai_app_connect_notices DROP COLUMN personal;\n")
RB_POST = check_block('post4276tcrb', fn_rows(PRE_PINS) + [
    "    ('new functions gone', pg_catalog.to_regprocedure('public._mcp_connect_offer(text)') IS NULL AND pg_catalog.to_regprocedure('public._mcp_connection_team_access_fixed()') IS NULL)",
    "    ('columns gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE NOT a.attisdropped AND ((a.attrelid = 'public.mcp_connections'::regclass AND a.attname = 'team_access')"
    " OR (a.attrelid = 'public.mcp_authorization_requests'::regclass AND a.attname = 'access_shown') OR (a.attrelid = 'public.ai_app_connect_notices'::regclass AND a.attname = 'personal'))))",
    f"    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))"],
    f'POST-CHECK ROLLBACK {V} FAILED')


def rollback():
    return (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: the eight replaced functions back byte for byte, the two new\n"
            "-- functions, the trigger, the three columns and their checks dropped, the ledger row deleted. Requests shown since\n"
            "-- the migration are expired (a person connects again).\n"
            "-- REFUSES, changing nothing: a body that is not this migration's; no ledger row of its own; any later version applied\n"
            "-- AFTER this migration, or one this file does not know; any connection with team access; a due connect notice with\n"
            "-- team access. What to do then: README.md, section Rollback.\n"
            "-- Later versions that were in the ledger BEFORE this migration (the hosted test database, where it was applied below\n"
            "-- them) may stay. Told apart by the age of the ledger rows; where versions are applied in order there are none.\n"
            f"-- ORDER: before any rollback of 20261220150000 to {PREV}, and before the portal is rolled back.\n"
            "-- Locks until commit: ACCESS EXCLUSIVE on mcp_authorization_requests, mcp_connections, ai_app_connect_notices.\n"
            "SET LOCAL lock_timeout = '3s';\n" + LOCKS + RB_PRE + '\n' + RB_EXPIRE
            + "-- restore: each statement as the migration that last wrote it holds it\n" + '\n'.join(OLD[fn] for fn in ORDER) + '\n' + RB_DROP
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)


ROLLBACK = rollback()

# ------------------------------------------------------------------------------------------------ the read-only post-check
PC_P = f'{REL}/postcheck-{V}.sql'


def exact_grants(fn, want):
    oid = fnproc(ALL_SIG[fn])
    return (f"    ('{fn} exact grants', {oid} IS NOT NULL AND (SELECT coalesce(array_agg(g.x ORDER BY g.x COLLATE \"C\"), ARRAY[]::text[]) FROM (SELECT (CASE WHEN a.grantee = 0 THEN 'PUBLIC'"
            " ELSE pg_catalog.pg_get_userbyid(a.grantee)::text END) || ':' || a.privilege_type AS x FROM pg_catalog.pg_proc o"
            " CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(o.proacl, pg_catalog.acldefault('f', o.proowner))) a"
            f" WHERE o.oid = {oid} AND a.grantee <> o.proowner) g) = ARRAY[{', '.join(lit(w + ':EXECUTE') for w in sorted(want))}]::text[])")


LEDGER_ROW = f"    ('ledger {V} present', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))"
PC_ROWS = fn_rows(ALL_PINS) + [exact_grants(fn, ALL_MODES[fn][2]) for fn in ALL_SIG] + OBJECT_ROWS + DEP_ROWS + [LEDGER_ROW]
POSTCHECK = (f"-- postcheck-{V}.sql (generated by {REL}/gen.py; do not hand-edit). Read-only; run after apply-{V}.sql commits.\n"
             "-- One row. Pass: all_ok = true and failed = {}. An error instead of a row (a function or column is missing) is a failure too.\n"
             "SELECT bool_and(c.ok IS TRUE) AS all_ok,\n  count(*) AS checks,\n"
             "  coalesce(array_agg(c.k ORDER BY c.k) FILTER (WHERE c.ok IS NOT TRUE), ARRAY[]::text[]) AS failed\n"
             "FROM (VALUES\n" + ',\n'.join(PC_ROWS) + "\n) c(k, ok);\n")
PC_CALLS = {'md5', 'count', 'bool_and', 'array_agg', 'coalesce', 'unnest', 'has_function_privilege', 'has_table_privilege', 'aclexplode', 'acldefault',
            'to_regclass', 'to_regprocedure', 'pg_get_userbyid', 'pg_get_expr', 'pg_get_constraintdef', 'format_type', '_mcp_team_min_notice'}
_SQL_WORDS = {'values', 'select', 'exists', 'in', 'any', 'from', 'and', 'or', 'filter', 'as', 'c', 'where', 'then', 'not', 't', 'r'}


def postcheck_problems(pc):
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
    bad += [f'postcheck: lacks the check {w.strip()[:90]}' for w in PC_ROWS if w not in lines]
    if len(lines) != len(PC_ROWS) or len({re.match(r"    \('([^']+)'", l).group(1) for l in lines}) != len(lines):
        bad.append(f'postcheck: {len(lines)} checks, expected {len(PC_ROWS)}, each with its own name')
    return bad


# ------------------------------------------------------------------------------------------------ pins of the later migrations
LATER_P = f'{REL}/later-pins.json'
_HEX = re.compile(r"'([0-9a-f]{32})'")
_SIGRE = re.compile(r"'(public\.[a-z_0-9]+\([^')]*\))'")


_TYPES = {'int': 'integer', 'int4': 'integer', 'int8': 'bigint', 'bool': 'boolean', 'timestamp with time zone': 'timestamptz', 'varchar': 'character varying'}


def _type(t):
    t = re.sub(r'\s+', ' ', t.strip()).lower()
    arr = '[]' if t.endswith('[]') else ''
    t = t[:-2].strip() if arr else t
    return _TYPES.get(t, t) + arr


def _split(text):
    out, depth, cur = [], 0, ''
    for ch in text:
        depth += (ch in '([') - (ch in ')]')
        if ch == ',' and depth == 0:
            out.append(cur)
            cur = ''
        else:
            cur += ch
    return [x for x in out + [cur] if x.strip()]


def norm_sig(s):
    m = re.fullmatch(r'(public\.\w+)\((.*)\)', s.strip(), re.S)
    return f"{m.group(1)}({','.join(_type(x) for x in _split(m.group(2)))})"


def definitions(text):
    """(signature, line, body md5 or None for a DROP) of every top-level function statement of a migration, in order"""
    out, i = [], 0
    pat = re.compile(r'^(CREATE (?:OR REPLACE )?FUNCTION|DROP FUNCTION(?: IF EXISTS)?)\s+(?:public\.)?"?(\w+)"?\s*\(', re.M | re.I)
    while True:
        m = pat.search(text, i)
        if not m:
            return out
        depth, k = 1, m.end()
        while depth:
            depth += (text[k] == '(') - (text[k] == ')')
            k += 1
        args = re.sub(r'--[^\n]*', '', text[m.end():k - 1])
        line = text[:m.start()].count('\n') + 1
        if m.group(1).upper().startswith('DROP'):
            out.append((norm_sig(f'public.{m.group(2)}({args})'), line, None))
            i = k
            continue
        types = []
        for a in _split(args):
            w = re.split(r'\s+DEFAULT\s+|\s*:?=\s*', a.strip(), maxsplit=1, flags=re.I)[0].split()
            if w[0].upper() in ('OUT', 'TABLE'):
                continue
            if w[0].upper() in ('IN', 'INOUT', 'VARIADIC'):
                w = w[1:]
            types.append(_type(' '.join(w[1:])))   # every parameter of these migrations is named
        d = re.compile(r'\bAS\s+(\$\w*\$)', re.I).search(text, k)
        end = text.index(d.group(1), d.end())
        out.append((f"public.{m.group(2)}({','.join(types)})", line, md5(text[d.end():end])))
        i = end + len(d.group(1))


def pin_holds(pin, writer_version):
    """a pre-check pin: nobody from its own migration on writes the function; any other pin: nobody after it does"""
    return pin['version'] > writer_version if pin['phase'] == 'pre' else pin['version'] >= writer_version


def later_pins(ref):
    """The body every function the later versions pin must have once ALL of them are applied. By rule:
      - the last writer of a signature is the last migration in version order (of every migration on `ref`) that creates,
        replaces or drops it; the body is read from that migration's text;
      - a pin in a migration's PRE-check describes the body BEFORE that migration: it holds only when neither that
        migration nor a later one writes the function. Any other pin (a post-check) holds only when no later migration
        writes it;
      - a pin that does not hold is never a source, even when its md5 happens to be the right one;
      - a signature left without a pin that holds takes the md5 of its last writer's text, marked computed;
      - every pin that holds must equal the md5 of the last writer's text, or this stops."""
    git = lambda *a: subprocess.run(['git', '-C', REPO, *a], capture_output=True, text=True, check=True).stdout
    sha = git('rev-parse', ref).strip()
    names = git('ls-tree', '-r', '--name-only', sha, 'supabase/migrations', 'supabase/tests').split('\n')
    migs = sorted(n for n in names if re.fullmatch(r'supabase/migrations/\d+_.*\.sql', n) and os.path.basename(n)[:14] != V)
    writer = {}
    for n in migs:
        for sig, line, h in definitions(git('show', f'{sha}:{n}')):
            writer[sig] = {'version': re.match(r'\d+', os.path.basename(n)).group(0), 'src': f'{n}:{line}', 'md5': h}
    files = []
    for v in KNOWN_LATER:
        files += [n for n in names if n.startswith(f'supabase/migrations/{v}_')]
        files += [n for n in names if re.fullmatch(r'supabase/tests/backlog-[\w-]+/postcheck-' + v + r'\.sql', n)]
    files.append('supabase/tests/backlog-4263-prod/postcheck-final-4297p1.sql')
    by, odd = {}, []
    for n in files:
        lines = git('show', f'{sha}:{n}').split('\n')
        post_from = next((i for i, l in enumerate(lines) if re.match(r'DO \$post', l)), 0 if 'postcheck-' in n else len(lines))
        version = LAST_FINAL_V if 'final-' in n else re.search(r'\d{14}', n).group(0)
        for i, l in enumerate(lines):
            if l.startswith('--'):
                continue
            for h in _HEX.finditer(l):
                sigs, back = _SIGRE.findall(l), i
                while not sigs and back > 0 and i - back < 12:
                    back -= 1
                    sigs = _SIGRE.findall(lines[back])
                pin = {'src': f'{n}:{i + 1}', 'phase': 'post' if i >= post_from else 'pre', 'version': version, 'md5': h.group(1)}
                if sigs:
                    by.setdefault(norm_sig(sigs[-1]), []).append(pin)
                else:
                    odd.append(pin)
    assert not odd, ('a pin with no function named near it', odd)
    ours = {norm_sig(s) for s in ALL_SIG.values()}
    checked, unchecked, wrong = [], [], []
    for sig, pins in sorted(by.items()):
        w = writer.get(sig)
        if sig in ours:
            unchecked.append({'sig': sig, 'pins': pins, 'why': 'one of the ten this migration writes: checked against its new body instead (R_eight_bodies)'})
        elif w is None:
            unchecked.append({'sig': sig, 'pins': pins, 'why': 'no migration on the ref writes it at top level, so its last writer is not known'})
        elif w['md5'] is None:
            unchecked.append({'sig': sig, 'pins': pins, 'why': f"dropped by {w['src']}"})
        else:
            holds = [p for p in pins if pin_holds(p, w['version'])]
            wrong += [(sig, p, w) for p in holds if p['md5'] != w['md5']]
            checked.append({'sig': sig, 'md5': w['md5'], 'writer': {'src': w['src'], 'version': w['version']}, 'computed': not holds, 'pins': holds})
            gone = [p for p in pins if p not in holds]
            if gone:
                unchecked.append({'sig': sig, 'pins': gone, 'why': f"describe an earlier body: last written by {w['src']}"})
    assert not wrong, ('a pin that should hold is not the md5 of its last writer', wrong)
    return {'source_commit': sha, 'files': files, 'checked': checked, 'unchecked': unchecked}


def later_pin_problems(d):
    """the committed list against the rule (the later files are not on every branch, so this reads the list alone)"""
    bad = []
    for e in d['checked']:
        w = e['writer']
        for p in e['pins']:
            if not pin_holds(p, w['version']):
                bad.append(f"later-pins.json: {e['sig']} cites {p['src']} ({p['phase']}-check of {p['version']}), but {w['src']} writes the function after that point")
            if p['md5'] != e['md5']:
                bad.append(f"later-pins.json: {e['sig']}: {p['src']} holds another md5 than the entry")
        if e['computed'] != (not e['pins']):
            bad.append(f"later-pins.json: {e['sig']} is {'marked' if e['computed'] else 'not marked'} computed, with {len(e['pins'])} pin(s)")
        if re.match(r'\d+', os.path.basename(w['src'])).group(0) != w['version']:
            bad.append(f"later-pins.json: {e['sig']}: the writer's version is not its file's")
    sigs = [e['sig'] for e in d['checked']]
    if len(set(sigs)) != len(sigs):
        bad.append('later-pins.json: a signature twice')
    return bad



def tree_pins(d, migdir=None):
    """(the line `check` prints, problems): how far this tree can verify later-pins.json. A tree that holds every later
    migration re-reads every last writer and that nothing later writes the function. A tree without some of them re-reads the
    writers it holds; the other entries are data taken from source_commit, and the line says how many and why."""
    migdir = migdir or os.path.join(REPO, 'supabase', 'migrations')
    disk = sorted(f for f in os.listdir(migdir) if re.fullmatch(r'\d+_.*\.sql', f) and f[:14] != V
                  and f[:14] <= KNOWN_LATER[-1])   # the list is the state at that version; a newer migration may change a body
    absent = [v for v in KNOWN_LATER if not any(f.startswith(v + '_') for f in disk)]
    writer = {}
    for f in disk:
        for sig, line, h in definitions(open(os.path.join(migdir, f), encoding='utf-8').read().replace('\r\n', '\n')):
            writer[sig] = {'version': re.match(r'\d+', f).group(0), 'src': f'supabase/migrations/{f}:{line}', 'md5': h}
    bad, read, carried = [], 0, 0
    for e in d['checked']:
        w, here = e['writer'], writer.get(e['sig'])
        if w['version'] in absent:
            carried += 1
            continue
        read += 1
        if here is None or (here['src'], here['md5']) != (w['src'], e['md5']):
            bad.append(f"later-pins.json: {e['sig']}: this tree's last writer is {here and here['src']} ({here and here['md5']}), the list says {w['src']} ({e['md5']})")
    if not absent:
        return f'LATER PINS, MODE FULL: this tree holds all {len(KNOWN_LATER)} later migrations; {read} of {len(d["checked"])} pins re-read from their last writer', bad
    return (f"LATER PINS, MODE PARTIAL: {len(absent)} of {len(KNOWN_LATER)} later migrations are not in this tree ({', '.join(absent)}). {read} of {len(d['checked'])} pins re-read here"
            f" from their last writer; {carried} NOT VERIFIED HERE, carried as data from commit {d['source_commit']}: their last writer is one of the absent files."
            " That no absent file writes one of the others is not verified here either", bad)


LATER = json.loads(rd(LATER_P)) if os.path.exists(os.path.join(REPO, LATER_P)) else {'source_commit': '-', 'files': [], 'checked': [], 'unchecked': []}

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, PC_P: POSTCHECK}
sys.path.insert(0, HERE)
H = _load('harness_4276tc', os.path.join(HERE, 'harness.py'))
H.bind(sys.modules[__name__])


def all_files():
    return {**FILES, **H.files()}


def version_problems(files, on_disk=None):
    """one version everywhere: file names, the ledger INSERT, the rollback's DELETE, the post-check's row, this constant"""
    bad = []
    by = {k: [p for p in files if re.search(pat, p)] for k, pat in
          (('migration', r'^supabase/migrations/'), ('apply', r'/apply-\d+\.sql$'), ('rollback', r'/rollback-\d+\.sql$'), ('post-check', r'/postcheck-\d+\.sql$'))}
    if any(len(ps) != 1 for ps in by.values()):
        return [f'version: not one migration, apply, rollback and post-check file: {by}']
    text = {k: files[ps[0]] for k, ps in by.items()}
    led = 'supabase_migrations.schema_migrations'
    seen = {**{f'{k} file name': [re.search(r'\d{14}', ps[0]).group(0)] for k, ps in by.items()},
            'migration pre-check': re.findall(r'IF EXISTS \(SELECT 1 FROM ' + led + r" m WHERE m\.version = '(\d+)'", text['migration']),
            'apply ledger INSERT': re.findall(r'INSERT INTO ' + led + r" \(version, name, statements\)\s+VALUES \('(\d+)'", text['apply']),
            'post-check ledger row': re.findall(led + r" m WHERE m\.version = '(\d+)'", text['post-check']),
            'rollback own ledger row': re.findall(r'IF NOT EXISTS \(SELECT 1 FROM ' + led + r" m WHERE m\.version = '(\d+)'\) THEN   /\*RB:own_row", text['rollback']),
            'rollback ledger DELETE': re.findall(r'DELETE FROM ' + led + r" WHERE version = '(\d+)';", text['rollback'])}
    bad += [f'version: {what} says {got}, the kit says {V}' for what, got in seen.items() if got != [V]]
    if re.findall(r'NOT EXISTS \(SELECT 1 FROM ' + led + r" m WHERE m\.version = '(\d+)'", text['migration']) != [PREV]:
        bad.append(f'version: the pre-check does not require exactly {PREV}')
    if re.search(r'm\.version\s*(>|<)', text['migration']):
        bad.append('version: the migration compares ledger versions; it must apply below later ones on the test database')
    disk = os.listdir(os.path.join(REPO, 'supabase', 'migrations')) if on_disk is None else on_disk
    mine = sorted(f for f in disk if f.endswith(f'_{NAME}.sql'))
    if mine not in ([], [f'{V}_{NAME}.sql']):
        bad.append(f'version: the migrations folder holds {mine}')
    return bad


def static_problems(files):
    bad = version_problems(files) + postcheck_problems(files[PC_P])
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    code = re.sub(r'--[^\n]*', '', mig)
    for fn in SIG:
        if mig.count(NEW[fn]) != 1:
            bad.append(f'migration: {fn} is not the edited statement, once')
        if rb.count(OLD[fn]) != 1:
            bad.append(f'rollback: {fn} is not restored byte for byte')
    made = re.findall(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', mig)
    if sorted(made) != sorted(ALL_SIG):
        bad.append(f'migration: writes {sorted(set(made) ^ set(ALL_SIG))} beside or short of the ten functions')
    if re.search(r'UPDATE public\.mcp_settings|SET notice_version', code):
        bad.append('migration: changes the approval page version')
    altered = set(re.findall(r'ALTER TABLE public\.(\w+)', code))
    if altered != {'mcp_connections', 'mcp_authorization_requests', 'ai_app_connect_notices'}:
        bad.append(f'migration: alters {sorted(altered)}')
    order = ['SET LOCAL lock_timeout', '$pre4276tc$;', 'LOCK TABLE public.mcp_authorization_requests', 'LOCK TABLE public.mcp_connections',
             'LOCK TABLE public.ai_app_connect_notices', 'ALTER TABLE public.mcp_authorization_requests', 'CREATE OR REPLACE TRIGGER', 'DO $post4276tc$']
    at = [mig.find(x) for x in order]
    if -1 in at or at != sorted(at):
        bad.append('migration: order is not lock_timeout, pre-check, the three locks, columns, trigger, post-check')
    if mig.find('/*BACKFILL:connections*/') > mig.find('CREATE OR REPLACE TRIGGER'):
        bad.append('migration: the backfill comes after the trigger that refuses it')
    for fn in ALL_SIG:
        i = mig.index(f'CREATE OR REPLACE FUNCTION public.{fn}(')
        tail = mig[mig.index('\n$fn$;\n', i) + 7:].split('\n')
        if not tail[0].startswith(f'REVOKE ALL ON FUNCTION public.{fn}(') or not tail[0].endswith('FROM PUBLIC, anon, authenticated, service_role;'):
            bad.append(f'migration: {fn} is not followed by its REVOKE')
        got = {g for l in tail[1:2] if l.startswith('GRANT EXECUTE') for g in re.search(r' TO (.*);', l).group(1).split(', ')}
        if got != set(ALL_MODES[fn][2]):
            bad.append(f'migration: {fn} is granted to {sorted(got)}')
    rb_order = ['SET LOCAL lock_timeout', 'LOCK TABLE public.mcp_authorization_requests', '$pre4276tcrb$;', '/*RB:expire*/', 'CREATE OR REPLACE FUNCTION', 'DROP TRIGGER',
                'DELETE FROM supabase_migrations', 'DO $post4276tcrb$']
    at = [rb.find(x) for x in rb_order]
    if -1 in at or at != sorted(at):
        bad.append('rollback: order is not lock, pre-check, expire, restore, drop, ledger, post-check')
    if not all(m in rb.split('$pre4276tcrb$;')[0] for m in ('/*RB:team_rows*/', '/*RB:due_notice*/', '/*RB:later*/', '/*RB:order*/', '/*RB:own_row*/', '/*RB:bodies*/')):
        bad.append('rollback: a refusal is missing')
    for sig, pin in {**{SIG[f]: PRE_PINS[f] for f in SIG}, **DEP_PINS}.items():
        if f"({lit(sig)}, '{pin}')" not in mig.split('$pre4276tc$;')[0]:
            bad.append(f'migration: the pre-check does not pin {sig}')
    if LATER['files'] and [v for v in KNOWN_LATER if not any(f'/{v}_' in f for f in LATER['files'])]:
        bad.append('later-pins.json does not cover every later version')
    if not LATER['checked']:
        bad.append('later-pins.json is missing or empty')
    bad += later_pin_problems(LATER)
    return bad + H.static_problems(files)


def main(argv):
    if not H.reuse_ok():
        return 1
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'later-pins' and len(argv) == 3:
        d = later_pins(argv[2])
        with open(os.path.join(REPO, LATER_P), 'w', encoding='utf-8') as f:
            f.write(json.dumps(d, indent=1) + '\n')
        pins = [p for e in d['checked'] + d['unchecked'] for p in e['pins']]
        print(f"pins read: {len(pins)}, of them in a pre-check: {sum(p['phase'] == 'pre' for p in pins)}; computed from text: {[e['sig'] for e in d['checked'] if e['computed']]}")
        print(f"later-pins.json: {len(d['checked'])} checked, {len(d['unchecked'])} not checked, from {len(d['files'])} files at {d['source_commit']}")
        return 0
    if cmd in ('write', 'check'):
        files, bad = all_files(), []
        for p, t in files.items():
            fp = os.path.join(REPO, p)
            if cmd == 'write':
                with open(fp, 'w', encoding='utf-8') as f:
                    f.write(t)
                print(f'wrote {p} ({md5(t)})')
            elif not os.path.exists(fp) or open(fp, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen.py writes')
        bad += static_problems(files)
        line, more = tree_pins(LATER)
        bad += more
        print(line)
        print('\n'.join(bad) if bad else f'static rules OK ({len(files)} files)' + ('; all generated files match' if cmd == 'check' else ''))
        return 1 if bad else 0
    if cmd == 'bodies':
        for fn in ALL_SIG:
            print(f"{fn:36} before {PRE_PINS.get(fn, '-'):32}  after {ALL_PINS[fn]}")
        print(f'migration {MIG_MD5}\napply     {md5(APPLY)}\nrollback  {md5(ROLLBACK)}\npostcheck {md5(POSTCHECK)}')
        return 0
    if cmd == 'footprint':
        print(H.footprint())
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        only = argv[3] if len(argv) == 4 else None
        if only is not None and only not in H.CALLS:
            print(f'unknown call {only}')
            return 2
        code, lines = H.report(open(argv[2], encoding='utf-8').read(), only)
        print('\n'.join(lines))
        return code
    if cmd == 'selftest':
        return H.selftest('--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
