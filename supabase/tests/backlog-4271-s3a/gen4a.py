#!/usr/bin/env python3
"""BACKLOG-4271 step 3, S3-B PR-B1: migration V_4a "message consent" and its staged controls.

VERSION 20261220100000 (claimed; it replaces the retired placeholder 20261210110000). ai_app_notice_claim is taken from
BACKLOG-4268's 20261210100000 (see RESTAMP below).

Writes, from lib/v4a-ddl.sql, lib/v4a-functions.sql and the five statements it replaces:

  supabase/migrations/<V>_backlog_4271_message_consent.sql   the migration
  apply-<V>.sql                 the migration text unchanged, then its ledger row (one call)
  rollback-<V>.sql              the five replaced statements back byte for byte; new objects dropped
  harness-v4a-*.sql             the staged controls (each ends in RAISE: nothing persists). Each runs the apply texts of
                                20261209100000, 20261209110000 and 20261210100000 (BACKLOG-4268) first
  two-session/tv4a-*.sql        the two-session pairs (dry-run database only; setup and teardown COMMIT)
  README-v4a.md

The kit pieces (guard, helpers, fixture, unit shape, reporter) are imported from gen.py and gen3b.py, whose outputs this
file never changes (gen3b.py's rollback refusal of this version is written there).

`python3 gen4a.py`                 writes the files
`python3 gen4a.py check [--release]`  regenerates in memory and fails if any written file differs or a static rule is red;
                                   --release also fails while the version or the claim pin is still a placeholder
`python3 gen4a.py bodies`          every body md5 and every mutant md5
`python3 gen4a.py report <answer> <stage> [<controls-fix answer>]`
`python3 gen4a.py cpair <name> <s1 answer> <s2 answer>`
`python3 gen4a.py predictions`     the predicted red units of every mutant (written before any send)
`python3 gen4a.py selftest [--control-green-ok]`
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen as A  # noqa: E402  (20261209100000)
import gen3b as B  # noqa: E402  (20261209110000)

md5, rd, lit, once = A.md5, A.rd, A.lit, A.once
REL, REPO, HERE = A.REL, A.REPO, A.HERE

# ------------------------------------------------------------------------------------------------ placeholders (RESTAMP)
# The version is claimed (20261220100000; the placeholder 20261210110000 is retired: no file carries it). It applies after
# BACKLOG-4284's 20261217100000 and 20261217110000. gen3b.py's V4A_DEPENDENT must equal V.
V = '20261220100000'
V_PLACEHOLDER = '20261210110000'
V_B = '20261210120000'           # V_4b's proposed version: V_4a's rollback refuses while it is applied (also by object)
NAME = 'backlog_4271_message_consent'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
# ai_app_notice_claim: the body V_4a replaces is BACKLOG-4268's (20261210100000 replaced M2's 3afa9732 with the retry
# policy). NOTICE_CLAIM_PIN is that body's md5(prosrc), the value 4268's own post-check pins; CLAIM_EDITS are applied to
# that body (an anchor miss raises), so 4268's retry policy is carried through, never dropped.
NOTICE_CLAIM_SRC = 'supabase/migrations/20261210100000_backlog_4268_notice_retry.sql'
NOTICE_CLAIM_PIN = '4fbeead18575fcfe0f9cf116f469ed85'
NOTICE_CLAIM_PIN_TODAY = '3afa9732c3215251ec292b1cf67b70a2'   # the placeholder: --release fails while the pin equals it
assert B.V4A_DEPENDENT == V, ('gen3b.py refuses the rollback of 20261209110000 while another version is applied', B.V4A_DEPENDENT, V)


def release_problems():
    bad = []
    if V == V_PLACEHOLDER:
        bad.append(f'the version {V} is the unclaimed placeholder')
    if APPLY_4268 == '' or ROLLBACK_4268 == '':
        bad.append("BACKLOG-4268 PR-1's apply and rollback are not embedded in the stages")
    if NOTICE_CLAIM_PIN == NOTICE_CLAIM_PIN_TODAY:
        bad.append(f'ai_app_notice_claim is pinned at today\'s M2 body {NOTICE_CLAIM_PIN}, not at 4268 PR-1\'s merged body')
    return bad


# ------------------------------------------------------------------------------------------------ the five replaced statements
def stmt_fn(src, head, tails, tag='$fn$'):
    """the CREATE statement at head through '<tag>;', plus the given following lines"""
    a = once(src, head, head)
    o = src.index('AS ' + tag, a)
    b = src.index(tag + ';', o + len(tag) + 3) + len(tag) + 1
    rest = src[b:]
    for line in tails:
        assert rest.startswith('\n' + line), (head, line, rest[:200])
        rest = rest[len(line) + 1:]
        b += len(line) + 1
    return src[a:b]


def body_of(stmt):
    m = re.search(r'AS (\$\w*\$)', stmt)
    tag = m.group(1)
    a = m.end()
    return stmt[a:stmt.rindex(tag)]


def grants(sig_text, role):
    return [f'REVOKE ALL ON FUNCTION public.{sig_text} FROM PUBLIC, anon, authenticated, service_role;',
            f'GRANT EXECUTE ON FUNCTION public.{sig_text} TO {role};']


VIEW_SIG = 'public.mcp_authorize_view(text,bytea)'
APPROVE_SIG = 'public.mcp_authorize_approve(text,bytea,text,bytea)'
EXCH_SIG = 'public.mcp_exchange_code(text,bytea,text,text,text,text,bytea,bytea)'
CLAIM_SIG = 'public.ai_app_notice_claim(integer)'
ACCESS_SIG = 'public.mcp_list_my_connection_access()'
SRC = {
    VIEW_SIG: ('supabase/migrations/20261118170000_backlog_4263_mcp_authorize_view_age.sql', 'CREATE OR REPLACE FUNCTION public.mcp_authorize_view(',
               grants('mcp_authorize_view(text, bytea)', 'authenticated')),
    APPROVE_SIG: ('supabase/migrations/20261118130000_backlog_4263_mcp_todo_write_tools.sql', 'CREATE OR REPLACE FUNCTION public.mcp_authorize_approve(',
                  grants('mcp_authorize_approve(text, bytea, text, bytea)', 'authenticated')),
    EXCH_SIG: (NOTICE_CLAIM_SRC if False else 'supabase/migrations/20261203110000_backlog_4271_message_readers.sql',
               'CREATE OR REPLACE FUNCTION public.mcp_exchange_code(', grants('mcp_exchange_code(text, bytea, text, text, text, text, bytea, bytea)', 'anon')),
    CLAIM_SIG: (NOTICE_CLAIM_SRC, 'CREATE OR REPLACE FUNCTION public.ai_app_notice_claim(', grants('ai_app_notice_claim(integer)', 'service_role')),
    ACCESS_SIG: ('supabase/migrations/20261123150000_backlog_4263_ai_approval_notice_2.sql', 'CREATE OR REPLACE FUNCTION public.mcp_list_my_connection_access(',
                 grants('mcp_list_my_connection_access()', 'authenticated')),
}
OLD = {sig: stmt_fn(rd(p), h, t) for sig, (p, h, t) in SRC.items()}
OLD_MD5 = {sig: md5(body_of(s)) for sig, s in OLD.items()}
# positive control of the extraction: the claim body is the one the production kit pins (and the pin above)
assert OLD_MD5[CLAIM_SIG] == NOTICE_CLAIM_PIN, ('ai_app_notice_claim extracted body differs from the pin', OLD_MD5[CLAIM_SIG])
assert 'public.mcp_exchange_code(text, bytea, text, text, text, text, bytea, bytea) TO anon' in OLD[EXCH_SIG]
# no later migration in the tree replaces any of the five (the latest definition is the one extracted)
for _sig, (_p, _h, _t) in SRC.items():
    _n = _h.split('public.')[1].rstrip('(')
    _later = [f for f in sorted(os.listdir(os.path.join(REPO, 'supabase/migrations')))
              if f > os.path.basename(_p) and f[:14] < V and f != os.path.basename(MIG) and f'FUNCTION public.{_n}(' in rd('supabase/migrations/' + f)]
    # CN-4: every migration this one applies after (4284's 20261217100000 and 20261217110000 included) leaves the five alone
    assert _later == [], ('a later migration replaces', _n, _later)

LOCK_BLOCK = """  -- BACKLOG-4271 S3-B: the person's settings row FOR SHARE before the request row (the level setter and the turn-off
  -- take it FOR UPDATE first: settings first everywhere, so no cycle). The wait is bounded (1 s) and answers 'busy'. The
  -- level, windows and generation are read from this statement's own row (the latest version after a wait). The 1 s
  -- limit covers this lock only: the caller's lock_timeout is put back right after it (and in the handler), so the
  -- request row and everything after wait as they did before this migration.
  v_lt := current_setting('lock_timeout');                                                       /*LOCK:save*/
  SET LOCAL lock_timeout = '1000ms';                                                             /*LOCK:timeout*/
  BEGIN
    SELECT x.message_scope, x.scope_text_days, x.scope_email_days, x.scope_generation
      INTO v_lvl, v_td, v_ed, v_gen
      FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR SHARE;                   /*LOCK:settings*/
    PERFORM set_config('lock_timeout', v_lt, true);                                              /*LOCK:restore*/
  EXCEPTION WHEN lock_not_available THEN
    PERFORM set_config('lock_timeout', v_lt, true);                                              /*LOCK:restore_busy*/
    RETURN public._mcp_refuse('busy');                                                           /*LOCK:busy*/
  END;
  -- no settings row: level 'deal', generation 0
  v_shown := CASE WHEN v_lvl = 'all' THEN 'all' ELSE 'deal' END;                                 /*CONSENT:shown*/
  v_gen := coalesce(v_gen, 0);
  IF v_shown <> 'all' THEN v_td := NULL; v_ed := NULL; END IF;
"""
VIEW_EDITS = [
    ("  v_r     jsonb;\nBEGIN\n  /*BODY:4263-5*/\n",
     "  v_r     jsonb;\n  v_lvl   text;\n  v_shown text;\n  v_td    integer;\n  v_ed    integer;\n  v_gen   bigint;\n  v_lt    text;\nBEGIN\n  /*BODY:4271-s3b*/\n"),
    ("  v_nonce := public._mcp_b64url(", LOCK_BLOCK + "  v_nonce := public._mcp_b64url("),
    ("         scope = public._mcp_granted_scope(r.scope)                                              /*SCOPE:view_store*/\n",
     "         scope = public._mcp_granted_scope(r.scope),                                             /*SCOPE:view_store*/\n"
     "         message_scope_shown = v_shown, message_text_days_shown = v_td,                           /*CONSENT:stamp*/\n"
     "         message_email_days_shown = v_ed, message_scope_generation_shown = v_gen\n"),
    ("           'scope', v_req.scope,                                                                  /*SCOPE:view*/\n",
     "           'scope', v_req.scope,                                                                  /*SCOPE:view*/\n"
     "           'message_scope', v_req.message_scope_shown,                                            /*CONSENT:view*/\n"
     "           'message_text_days', v_req.message_text_days_shown,\n"
     "           'message_email_days', v_req.message_email_days_shown,\n"),
]
APPROVE_EDITS = [
    ("  v_conn uuid;\nBEGIN\n  /*BODY:4263-5*/\n",
     "  v_conn uuid;\n  v_lvl  text;\n  v_shown text;\n  v_td   integer;\n  v_ed   integer;\n  v_gen  bigint;\n  v_lt   text;\nBEGIN\n  /*BODY:4271-s3b*/\n"),
    ("\n  UPDATE public.mcp_authorization_requests r\n     SET status = 'approved', consent_nonce_sha256 = NULL\n",
     "\n" + LOCK_BLOCK + "  UPDATE public.mcp_authorization_requests r\n     SET status = 'approved', consent_nonce_sha256 = NULL\n"),
    ("     AND r.consent_nonce_sha256 = sha256(convert_to(p_nonce, 'UTF8'))\n  RETURNING r.* INTO v_req;",
     "     AND r.consent_nonce_sha256 = sha256(convert_to(p_nonce, 'UTF8'))\n"
     "     -- what the page showed must still be the account's: stamped, same generation, level and both windows\n"
     "     AND r.message_scope_generation_shown IS NOT NULL                                            /*CONSENT:stamped*/\n"
     "     AND r.message_scope_generation_shown = v_gen                                                /*CONSENT:generation*/\n"
     "     AND r.message_scope_shown = v_shown                                                         /*CONSENT:level*/\n"
     "     AND r.message_text_days_shown IS NOT DISTINCT FROM v_td                                     /*CONSENT:text*/\n"
     "     AND r.message_email_days_shown IS NOT DISTINCT FROM v_ed                                    /*CONSENT:email*/\n"
     "  RETURNING r.* INTO v_req;"),
    ("resource, scope, notice_version, status)\n  SELECT v_uid, c.client_id, a.provider, c.client_name, v_req.redirect_uri, v_req.resource,\n"
     "         public._mcp_granted_scope(v_req.scope) /*SCOPE:approve*/, s.notice_version, 'pending'\n",
     "resource, scope, notice_version, status,\n"
     "                                     message_scope_max, message_text_days_max, message_email_days_max)\n"
     "  SELECT v_uid, c.client_id, a.provider, c.client_name, v_req.redirect_uri, v_req.resource,\n"
     "         public._mcp_granted_scope(v_req.scope) /*SCOPE:approve*/, s.notice_version, 'pending',\n"
     "         v_req.message_scope_shown, v_req.message_text_days_shown, v_req.message_email_days_shown   /*CONSENT:ceiling*/\n"),
]
EXCH_EDITS = [
    ('  /*BODY:4266*/\n', '  /*BODY:4271-s3b*/\n'),
    ("  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, can_change_todos)\n"
     "  SELECT c.user_id, c.provider, v_n > 0, c.scope = 'mcp:todos' FROM public.mcp_connections c WHERE c.id = v_code.connection_id;   /*NOTICE:exchange*/\n",
     "  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, can_change_todos, message_scope_max, message_text_days, message_email_days)\n"
     "  SELECT c.user_id, c.provider, v_n > 0, c.scope = 'mcp:todos',\n"
     "         c.message_scope_max, c.message_text_days_max, c.message_email_days_max                  /*NOTICE:ceiling*/\n"
     "    FROM public.mcp_connections c WHERE c.id = v_code.connection_id;   /*NOTICE:exchange*/\n"),
]
CLAIM_EDITS = [
    ("    RETURNING n.id, n.user_id, n.provider, n.replaced, n.connected_at, n.attempts, n.can_change_todos)",
     "    RETURNING n.id, n.user_id, n.provider, n.replaced, n.connected_at, n.attempts, n.can_change_todos,\n"
     "              n.message_scope_max, n.message_text_days, n.message_email_days)"),
    ("                                               'can_change_todos', u.can_change_todos) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/",
     "                                               'can_change_todos', u.can_change_todos,\n"
     "                                               'message_scope_max', u.message_scope_max, 'message_text_days', u.message_text_days,\n"
     "                                               'message_email_days', u.message_email_days) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/"),
]
ACCESS_EDITS = [
    ("             'messages', public._mcp_conn_reads_messages(c.id) IS TRUE)                        /*ACCESSLIST:permission*/\n",
     "             'messages', public._mcp_conn_reads_messages(c.id) IS TRUE,                        /*ACCESSLIST:permission*/\n"
     "             'message_scope_max', c.message_scope_max, 'text_days', c.message_text_days_max,     /*ACCESSLIST:ceiling*/\n"
     "             'email_days', c.message_email_days_max)\n"),
]
EDITS = {VIEW_SIG: VIEW_EDITS, APPROVE_SIG: APPROVE_EDITS, EXCH_SIG: EXCH_EDITS, CLAIM_SIG: CLAIM_EDITS, ACCESS_SIG: ACCESS_EDITS}


def edited(stmt, edits, what):
    for a, b in edits:
        once(stmt, a, f'{what}: {a[:60]}')
        stmt = stmt.replace(a, b)
    return stmt


NEW_STMT = {sig: edited(OLD[sig], EDITS[sig], sig) for sig in OLD}
# CLAUDE.md rule 3 / check-migration-grants.mjs: the anon-callable exchange carries its marker directly above it
ANON_MARK = {EXCH_SIG: '-- Intentionally callable by anon: OAuth token exchange for a registered client (portal secret checked inside)\n'}
REPLACED = '\n\n'.join(ANON_MARK.get(s, '') + NEW_STMT[s] for s in OLD) + '\n'
DDL = rd(f'{REL}/lib/v4a-ddl.sql')
_fsrc = rd(f'{REL}/lib/v4a-functions.sql')
once(_fsrc, '@@REPLACED@@\n', 'replaced marker')
FUNCS = _fsrc.replace('@@REPLACED@@\n', '-- ============================================================================ replaced: '
                      'mcp_authorize_view, mcp_authorize_approve (consent), mcp_exchange_code, ai_app_notice_claim (connect '
                      'notice), mcp_list_my_connection_access (ceiling and windows)\n' + REPLACED)
assert '@@' not in FUNCS
# name -> (regprocedure text, security definer, the one role holding EXECUTE or None, provolatile)
FN = {
    '_mcp_scope_rank': ('public._mcp_scope_rank(text)', False, 'mcp_reader', 'i'),
    '_mcp_scope_account_of': ('public._mcp_scope_account_of(uuid)', False, None, 's'),
    '_mcp_scope_account': ('public._mcp_scope_account()', True, 'mcp_reader', 's'),
    '_mcp_conn_message_scope': ('public._mcp_conn_message_scope(uuid)', False, None, 's'),
    '_mcp_conn_message_days': ('public._mcp_conn_message_days(uuid)', False, None, 's'),
    'mcp_authorize_view': (VIEW_SIG, True, 'authenticated', 'v'),
    'mcp_authorize_approve': (APPROVE_SIG, True, 'authenticated', 'v'),
    'mcp_exchange_code': (EXCH_SIG, True, 'anon', 'v'),
    'ai_app_notice_claim': (CLAIM_SIG, True, 'service_role', 'v'),
    'mcp_list_my_connection_access': (ACCESS_SIG, True, 'authenticated', 's'),
}
NEW_FN = [k for k in FN if FN[k][0] not in OLD]
TRIG_FN = '_mcp_connection_days_fixed'
TRIG_SIG = 'public._mcp_connection_days_fixed()'
TRIG = 'mcp_connections_message_days_fixed'
STMT = {}
for _m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.(\w+)\(', FUNCS, re.M):
    _tag = re.search(r'AS (\$\w*\$)', FUNCS[_m.start():]).group(1)
    _o = FUNCS.index('AS ' + _tag, _m.start())
    _b = FUNCS.index(_tag + ';', _o + len(_tag) + 3) + len(_tag) + 1
    STMT[_m.group(1)] = FUNCS[_m.start():_b]
assert sorted(STMT) == sorted(FN), (sorted(STMT), sorted(FN))
_tstart = DDL.index('CREATE OR REPLACE FUNCTION public._mcp_connection_days_fixed()')
STMT[TRIG_FN] = DDL[_tstart:DDL.index('$f$;', DDL.index('AS $f$', _tstart) + 6) + 4]
BODY_MD5 = {n: md5(body_of(s)) for n, s in STMT.items()}
for _n, (_sig, _def, _role, _vol) in FN.items():
    _s = STMT[_n]
    _hdr = _s.split('AS $')[0]
    assert ('SECURITY DEFINER' in _hdr) == _def, _n
    assert "SET search_path = ''" in _hdr, _n
    assert {'i': 'IMMUTABLE', 's': 'STABLE', 'v': 'VOLATILE'}[_vol] in _hdr, _n
    _args = _sig.split('(', 1)[1]
    assert re.search(r'^REVOKE ALL ON FUNCTION public\.' + re.escape(_n) + r'\([^)]*\) FROM PUBLIC, anon, authenticated, service_role;$', FUNCS, re.M), _n
    _g = re.findall(r'^GRANT EXECUTE ON FUNCTION public\.' + re.escape(_n) + r'\([^)]*\) TO (\w+);$', FUNCS, re.M)
    assert _g == ([_role] if _role else []), (_n, _g)
    if _def:   # every SECURITY DEFINER function checks its caller inside
        _b = body_of(_s)
        assert ('auth.uid()' in _b) or ("auth.role() IS DISTINCT FROM 'service_role'" in _b) or ('_mcp_secret_ok(p_secret)' in _b), ('no caller check', _n)
# levels are compared only as ranks: no least()/greatest() on a level text in any body this migration writes
LEAST_ON_LEVEL = [r"(least|greatest)\s*\(\s*[a-z_]+\.(message_scope|message_scope_max|message_scope_shown)\b",
                  r"(least|greatest)\s*\([^()]*->>\s*'level'"]
for _n, _s in STMT.items():
    for _p in LEAST_ON_LEVEL:
        assert not re.search(_p, body_of(_s), re.I), ('least() on a level', _n)
# exactly one body inserts into mcp_connections (SF-8)
assert [n for n, s in STMT.items() if re.search(r'INSERT\s+INTO\s+public\.mcp_connections\b', body_of(s))] == ['mcp_authorize_approve']
# _mcp_scope_account is the one reader-callable body that reaches the release switch row (SF-6)
assert [n for n, s in STMT.items() if FN.get(n, (0, 0, None))[2] == 'mcp_reader' and ('cloud_release_switches' in body_of(s) or '_mcp_scope_account_of' in body_of(s))] == ['_mcp_scope_account']


def regp(n):
    return FN[n][0] if n in FN else TRIG_SIG


NEW_COLS = [('mcp_authorization_requests', 'message_scope_shown', 'text'), ('mcp_authorization_requests', 'message_text_days_shown', 'integer'),
            ('mcp_authorization_requests', 'message_email_days_shown', 'integer'), ('mcp_authorization_requests', 'message_scope_generation_shown', 'bigint'),
            ('mcp_connections', 'message_text_days_max', 'integer'), ('mcp_connections', 'message_email_days_max', 'integer'),
            ('ai_app_connect_notices', 'message_scope_max', 'text'), ('ai_app_connect_notices', 'message_text_days', 'integer'),
            ('ai_app_connect_notices', 'message_email_days', 'integer')]
NEW_CONS = [(t, k) for t, k in re.findall(r'ALTER TABLE public\.(\w+) ADD (?:COLUMN \w+ \w+ (?:NOT )?NULL(?: DEFAULT \S+)?\s+)?CONSTRAINT (\w+)', DDL)]
assert len(NEW_CONS) == 12, NEW_CONS
TABLES = ['mcp_authorization_requests', 'mcp_connections', 'ai_app_connect_notices']

# ------------------------------------------------------------------------------------------------ pre-check and post-check
# Catalogue only before the first refusal: a database without 20261209110000, or with this migration, is refused before
# any statement names a column this migration adds.
_col_exists = lambda: ' OR '.join(
    f"EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.{t}') AND a.attname IN "
    f"({', '.join(repr(c) for tt, c, _ in NEW_COLS if tt == t)}) AND NOT a.attisdropped)" for t in TABLES)
PRE = f"""DO $pre4271v4a$
DECLARE r record; bad text[] := '{{}}'; v text;
BEGIN
  FOR r IN SELECT * FROM (VALUES
{(','+chr(10)).join(f"      ('{s}', '{OLD_MD5[s]}')" for s in OLD)}
    ) x(sig, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.sig));
    IF v IS DISTINCT FROM r.want THEN bad := bad || (r.sig || ' ' || coalesce(v, 'missing')); END IF;
  END LOOP;
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{B.V}')
     OR pg_catalog.to_regprocedure('public._cloud_scope_arm(text,integer,integer,timestamp with time zone,text,timestamp with time zone,timestamp with time zone)') IS NULL
     OR pg_catalog.to_regprocedure('public._cloud_scope_ready()') IS NULL THEN
    bad := bad || 'ledger and objects of {B.V}'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'mcp_reader') THEN
    bad := bad || 'role mcp_reader missing'::text;
  END IF;
  IF {_col_exists()}
     OR pg_catalog.to_regprocedure('{TRIG_SIG}') IS NOT NULL
     OR {' OR '.join(f"pg_catalog.to_regprocedure('{regp(n)}') IS NOT NULL" for n in NEW_FN)} THEN
    bad := bad || 'objects of {V} already present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'BACKLOG-4271 S3-B {V}: the database is not at the state this migration needs: %', bad;
  END IF;
  -- tables of earlier migrations only from here: a ceiling 'all' written outside approve would fail the new CHECK
  IF EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.message_scope_max = 'all') THEN
    RAISE EXCEPTION 'BACKLOG-4271 S3-B {V}: the database is not at the state this migration needs: %', ARRAY['a connection with ceiling all exists'];
  END IF;
END
$pre4271v4a$;
"""


def fn_rows():
    rows = []
    for n in list(FN) + [TRIG_FN]:
        sig, sd, role, vol = FN[n] if n in FN else (TRIG_SIG, False, None, 'v')
        o = f"pg_catalog.to_regprocedure('{sig}')"
        rows.append(f"('{n} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {o}) IS NOT DISTINCT FROM '{BODY_MD5[n]}')")
        rows.append(f"('{n} definer owner config', (SELECT p.prosecdef = {str(sd).lower()} AND p.proowner::regrole::text = 'postgres' "
                    f"AND p.proconfig = ARRAY['search_path=\"\"'] AND p.provolatile = '{vol}' FROM pg_catalog.pg_proc p WHERE p.oid = {o}) IS TRUE)")
        for r in ('public', 'anon', 'authenticated', 'service_role', 'mcp_reader'):
            # mcp_reader is a member of authenticated (INHERIT, 20261112170000): it holds what authenticated holds
            want = 'true' if r == role or (r == 'mcp_reader' and role == 'authenticated') else 'false'
            rows.append(f"('{n} execute {r}', has_function_privilege('{r}', {o}, 'EXECUTE') = {want})")
    return rows


def post_rows():
    rows = fn_rows()
    for t, c, ty in NEW_COLS:
        rows.append(f"('{t}.{c} type', (SELECT pg_catalog.format_type(a.atttypid, a.atttypmod) FROM pg_catalog.pg_attribute a "
                    f"WHERE a.attrelid = 'public.{t}'::regclass AND a.attname = '{c}' AND NOT a.attisdropped) IS NOT DISTINCT FROM '{ty}')")
        for r in ('anon', 'authenticated', 'service_role'):
            rows.append(f"('{t}.{c} no write {r}', NOT has_column_privilege('{r}', 'public.{t}', '{c}', 'INSERT') "
                        f"AND NOT has_column_privilege('{r}', 'public.{t}', '{c}', 'UPDATE'))")
    for t, k in NEW_CONS:
        rows.append(f"('{k}', EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = 'public.{t}'::regclass AND k.conname = '{k}' "
                    f"AND k.contype = 'c' AND k.convalidated))")
    for t in TABLES:
        for r in ('anon', 'authenticated'):
            rows.append(f"('{t} no truncate {r}', NOT has_table_privilege('{r}', 'public.{t}', 'TRUNCATE'))")
    rows.append(f"('{TRIG} enabled', EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.mcp_connections'::regclass "
                f"AND t.tgname = '{TRIG}' AND NOT t.tgisinternal AND t.tgenabled = 'O' AND t.tgfoid = '{TRIG_SIG}'::regprocedure))")
    rows.append("('fixed triggers enabled', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.mcp_connections'::regclass "
                "AND NOT t.tgisinternal AND t.tgname LIKE '%\\_fixed' AND t.tgenabled <> 'O') AND (SELECT count(*) FROM pg_catalog.pg_trigger t "
                "WHERE t.tgrelid = 'public.mcp_connections'::regclass AND NOT t.tgisinternal AND t.tgname IN "
                f"('mcp_connections_scope_fixed', 'mcp_connections_scope_max_fixed', '{TRIG}')) = 3)")
    # SF-8: one live body (schema public) inserts into mcp_connections
    rows.append("('one inserter into mcp_connections', (SELECT coalesce(array_agg(p.proname::text ORDER BY p.proname::text), '{}') FROM pg_catalog.pg_proc p "
                "WHERE p.pronamespace = 'public'::regnamespace AND p.prosrc ~* 'INSERT\\s+INTO\\s+public\\.mcp_connections\\M') = ARRAY['mcp_authorize_approve']::text[])")
    # SF-6: of the functions granted to mcp_reader by name, only _mcp_scope_account reaches the release switch row
    rows.append("('reader-granted bodies reaching the switch', (SELECT coalesce(array_agg(p.proname::text ORDER BY p.proname::text), '{}') FROM pg_catalog.pg_proc p "
                "WHERE p.pronamespace = 'public'::regnamespace AND EXISTS (SELECT 1 FROM aclexplode(p.proacl) x WHERE x.grantee = 'mcp_reader'::regrole) "
                "AND (p.prosrc LIKE '%cloud\\_release\\_switches%' OR p.prosrc LIKE '%\\_mcp\\_scope\\_account\\_of%')) = ARRAY['_mcp_scope_account']::text[])")
    # levels compared only as ranks (database-wide, schema public)
    # PostgreSQL regular expressions: \b is a backspace there; the word end is \y
    for i, p in enumerate(LEAST_ON_LEVEL):
        rows.append(f"('no least on a level {i + 1}', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace "
                    f"AND p.prosrc ~* {lit_sql(p.replace(chr(92) + 'b', chr(92) + 'y'))}))")
    return rows


def lit_sql(s):
    return "'" + s.replace("'", "''") + "'"


POST = f"""DO $post4271v4a$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    {(','+chr(10)+'    ').join(post_rows())}) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4271v4a$;
"""

HEADER = f"""-- ============================================================================
-- Migration {V}: message consent (BACKLOG-4271 step 3, S3-B part 1, "V_4a")
-- Generated by {REL}/gen4a.py from {REL}/lib/v4a-*.sql and the five statements it replaces; do not hand-edit.
--
-- mcp_authorization_requests: what the approval page showed (message level, both windows, the settings generation),
--   stamped by mcp_authorize_view. mcp_connections: both windows of a ceiling-'all' connection (CHECK: both set exactly
--   when the ceiling is 'all'; immutable by trigger mcp_connections_message_days_fixed). ai_app_connect_notices: the
--   ceiling and both windows.
-- New functions: _mcp_scope_rank ('all' 2, 'deal' 1, else 0; mcp_reader); _mcp_scope_account_of (a person's level,
--   windows, raise time, generation and the messages_all switch; no role); _mcp_scope_account (the caller's own;
--   mcp_reader); _mcp_conn_message_scope, _mcp_conn_message_days (a connection's effective level and windows; no role).
-- Replaced (pre-check: each at its current body): mcp_authorize_view (stamps; new answer keys message_scope,
--   message_text_days, message_email_days), mcp_authorize_approve (accepts only a stamped request whose generation, level
--   and windows equal the account's; copies them to the connection), mcp_exchange_code and ai_app_notice_claim (the
--   connect notice carries message_scope_max, message_text_days, message_email_days), mcp_list_my_connection_access
--   (each row adds message_scope_max, text_days, email_days).
-- Lock order: view and approve take the person's cloud_autosave_settings row FOR SHARE (lock_timeout 1000ms; 'busy' on
--   timeout) before the request row, as the level setter and the turn-off take it FOR UPDATE first.
-- No approval-page version bump.
-- Every statement runs inside the one transaction; lock_timeout 3s first.
-- Rollback: {REL}/rollback-{V}.sql
-- ============================================================================

SET LOCAL lock_timeout = '3s';

"""
MIGRATION = HEADER + PRE + '\n' + DDL + '\n' + FUNCS + '\n' + POST

APPLY = f"""-- apply-{V}.sql (generated by {REL}/gen4a.py; do not hand-edit) marker: pre4271v4a
-- Migration: {MIG}  file md5 {md5(MIGRATION)}
-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.
-- Re-run: the pre-check refuses (the replaced bodies are no longer the old ones) and the whole call rolls back.

{MIGRATION}
INSERT INTO supabase_migrations.schema_migrations (version, name, statements)
VALUES ('{V}', '{NAME}', ARRAY[]::text[]);
"""

# Rollback: bodies first (catalogue only, so a database without this migration is refused before a new column is named);
# V_4b applied (by ledger row or by its tool function) refuses; then a ceiling-'all' connection refuses.
V4B_OBJECT = "EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname = 'mcp_list_messages')"
RB_PRE = f"""DO $pre4271v4arb$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
{chr(10).join(f"  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{regp(n)}'));{chr(10)}  IF v IS DISTINCT FROM '{BODY_MD5[n]}' THEN bad := bad || ('{n} ' || coalesce(v, 'missing')); END IF;" for n in list(FN) + [TRIG_FN])}
  -- {V_B} (V_4b, version not yet claimed) builds on this migration: refused while it is applied
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V_B}') OR {V4B_OBJECT} THEN
    bad := bad || '{V_B} is applied: roll it back first'::text;
  END IF;
  -- bodies first: a database without {V} (its columns absent) is refused here, before any statement names a new column
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  IF EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.message_scope_max = 'all') THEN
    bad := bad || 'a connection with ceiling all exists'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4271v4arb$;
"""
RB_DROP = '\n'.join(
    [f"DROP FUNCTION public.{n}({FN[n][0].split('(', 1)[1]};" for n in reversed(NEW_FN)]
    + [f'DROP TRIGGER {TRIG} ON public.mcp_connections;', f'DROP FUNCTION {TRIG_SIG};']
    + [f'ALTER TABLE public.{t} DROP CONSTRAINT {k};' for t, k in reversed(NEW_CONS)]
    + [f'ALTER TABLE public.{t} DROP COLUMN {c};' for t, c, _ in reversed(NEW_COLS)])
RB_POST = f"""DO $post4271v4arb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(','+chr(10)).join(f"    ('{s} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{s}')) IS NOT DISTINCT FROM '{OLD_MD5[s]}')" for s in OLD)},
{(','+chr(10)).join(f"    ('{n} gone', pg_catalog.to_regprocedure('{regp(n)}') IS NULL)" for n in NEW_FN + [TRIG_FN])},
    ('columns gone', NOT ({_col_exists()})),
    ('ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V}'))) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4271v4arb$;
"""
ROLLBACK = f"""-- rollback-{V}.sql (generated by {REL}/gen4a.py; do not hand-edit)
-- Undoes {MIG}: puts back mcp_authorize_view, mcp_authorize_approve, mcp_exchange_code, ai_app_notice_claim and
-- mcp_list_my_connection_access byte for byte with their grants, drops the new functions, the trigger, the constraints and
-- the nine columns, and removes the ledger row.
-- Pre-check: every body is the one {V} wrote (checked first, so a database without it is refused before a new column is
-- named); {V_B} not applied; no connection with ceiling 'all'. Else nothing changes. Post-check: the five old bodies; the
-- new objects gone; no ledger row. Roll this back before {B.V} (whose rollback refuses while this one is applied).
-- After a connection with ceiling 'all' exists, this migration is rolled forward, not back.
-- One transaction. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';
{RB_PRE}
{chr(10).join(OLD[s] + chr(10) for s in OLD)}
{RB_DROP}

DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';

{RB_POST}"""


# ------------------------------------------------------------------------------------------------ staged controls
APPLY_A, APPLY_B = A.APPLY, B.APPLY
# BACKLOG-4268 PR-1's apply and rollback texts: every stage applies 4268 between 20261209110000 and this migration (its
# pre-check needs 4268's claim body), and the rollback stages roll it back between this migration and 20261209110000.
APPLY_4268 = rd('supabase/tests/backlog-4268/apply-20261210100000.sql')
ROLLBACK_4268 = rd('supabase/tests/backlog-4268/rollback-20261210100000.sql')
APPLY_AB = APPLY_A + '\n' + APPLY_B + '\n' + APPLY_4268
E = 'fx4271v4a-'


def head(stage, what, commits=False):
    return (f"-- harness-v4a-{stage}.sql (generated by {REL}/gen4a.py; do not hand-edit)\n"
            + ("-- DRY-RUN DATABASE ONLY. ONE call that COMMITS (see the line below).\n" if commits else
               "-- DRY-RUN DATABASE ONLY. ONE call that ends in RAISE: the transaction rolls back and nothing persists.\n"
               "-- An answer that is not an error COMMITTED: stop and report.\n")
            + f"-- Read with: gen4a.py report <answer> {stage}\n-- {what}\n"
            + A.GUARD.replace('harness-s3a refuses', 'harness-v4a refuses').replace('$guard4271s3a$', '$guard4271v4a$'))


R0_BODIES = {**{n: regp(n) for n in FN}, TRIG_FN: TRIG_SIG}
R0 = head('r0', 'read only, catalogue first: bodies, ledger, new columns, switch row, fixture users, list_messages log rows, ceiling-all connections (runs with or without any of 20261209100000, 20261209110000, this migration)') + f"""DO $r0$
DECLARE v jsonb;
BEGIN
  SELECT jsonb_build_object(
    'bodies', (SELECT jsonb_object_agg(x.n, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.s)))
                 FROM (VALUES {', '.join(f"('{n}', '{s}')" for n, s in R0_BODIES.items())}) x(n, s)),
    'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version >= '20261203110000'),
    'columns', (SELECT coalesce(jsonb_agg(c.relname || '.' || a.attname ORDER BY c.relname, a.attname), '[]') FROM pg_catalog.pg_attribute a
                 JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                 WHERE c.relnamespace = 'public'::regnamespace AND c.relname IN ({', '.join(repr(t) for t in TABLES)})
                   AND a.attname IN ({', '.join(repr(c) for _, c, _ in NEW_COLS)}) AND NOT a.attisdropped),
    'fixture_users', (SELECT count(*) FROM auth.users WHERE email LIKE 'fx4271v4a%@example.test' OR email LIKE 'fx4271s3a%@example.test'),
    -- the whole row: messages_all exists only once 20261209100000 is applied
    'switches', (SELECT to_jsonb(w) - 'id' FROM public.cloud_release_switches w WHERE w.id),
    -- D-1: list_messages log rows (tables and columns of 20261123140000; the tool value exists only after V_4b)
    'list_messages_rows', (SELECT count(*) FROM public.mcp_call_log l WHERE l.tool = 'list_messages')
                          + (SELECT count(*) FROM public.mcp_message_reads r WHERE r.tool = 'list_messages'),
    -- a connection with ceiling 'all' (column of 20261203110000): V_4a's rollback refuses while one exists
    'ceiling_all', (SELECT count(*) FROM public.mcp_connections c WHERE c.message_scope_max = 'all')
  ) INTO v;
  RAISE EXCEPTION 'S4A_R0 %', v::text;
END
$r0$;
"""

REDIR = A.REDIR
BEGIN_REQ = A.BEGIN_REQ
# Before the migration text (old view, approve and exchange): helpers that name no column of this migration.
FX_PRE = f"""-- ---------------------------------------------------------------- V_4a fixture, before the migration text (the old approval path)
-- a new pending request (anon begin) stored under key p_key
CREATE FUNCTION pg_temp.begin_req(p_key text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE r jsonb;
BEGIN
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(BEGIN_REQ)}', 'anon'));
  PERFORM pg_temp.fx_check('begin ' || p_key, r ->> 'ok' = 'true', r);
  INSERT INTO pg_temp.t_txt VALUES (p_key, r ->> 'request_id') ON CONFLICT (k) DO UPDATE SET v = excluded.v;
  RETURN r ->> 'request_id';
END $h$;
-- the request p_key viewed (claimed) by user p_user; its nonce kept under p_key || '.n'
CREATE FUNCTION pg_temp.view_as(p_user text, p_key text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE w jsonb := pg_temp.as_user(p_user, 'mcp_authorize_view', '%L, %L::bytea', pg_temp.tx(p_key), '\\x' || current_setting('fx.bind'));
BEGIN
  IF w ->> 'nonce' IS NOT NULL THEN
    INSERT INTO pg_temp.t_txt VALUES (p_key || '.n', w ->> 'nonce') ON CONFLICT (k) DO UPDATE SET v = excluded.v;
  END IF;
  RETURN w;
END $h$;
CREATE FUNCTION pg_temp.code(p_key text) RETURNS bytea LANGUAGE sql STABLE AS $h$
  SELECT sha256(convert_to('{E}code-' || p_key || pg_temp.s('RUN'), 'UTF8'))
$h$;
CREATE FUNCTION pg_temp.approve_as(p_user text, p_key text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.as_user(p_user, 'mcp_authorize_approve', '%L, %L::bytea, %L, %L::bytea', pg_temp.tx(p_key), '\\x' || current_setting('fx.bind'),
                         pg_temp.tx(p_key || '.n'), '\\x' || encode(pg_temp.code(p_key), 'hex'))
$h$;
-- the error code of an answer ('ok' for success)
CREATE FUNCTION pg_temp.ec(a jsonb) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT coalesce(a ->> 'error', CASE WHEN a ->> 'ok' = 'true' THEN 'ok' END, left(a::text, 80))
$h$;
-- the connection the code of request p_key names (VOLATILE: sees the approve of the statement before)
CREATE FUNCTION pg_temp.conn_of(p_key text) RETURNS uuid LANGUAGE sql VOLATILE AS $h$
  SELECT k.connection_id FROM public.mcp_authorization_codes k WHERE k.code_sha256 = sha256(pg_temp.code(p_key))
$h$;
-- the token exchange for request p_key as the portal sends it (anon, portal secret)
CREATE FUNCTION pg_temp.exchange(p_key text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.mcp_exchange_code(%L, %L::bytea, %L, %L, %L, %L, %L::bytea, %L::bytea)',
           current_setting('fx.secret'), '\\x' || encode(pg_temp.code(p_key), 'hex'), current_setting('fx.verifier'), current_setting('fx.client'),
           '{REDIR}', current_setting('fx.res'),
           '\\x' || encode(sha256(convert_to('{E}at-' || p_key || pg_temp.s('RUN'), 'UTF8')), 'hex'),
           '\\x' || encode(sha256(convert_to('{E}rt-' || p_key || pg_temp.s('RUN'), 'UTF8')), 'hex')), 'anon'))
$h$;
DO $fxpre$
DECLARE r jsonb;
BEGIN
  -- DIRECT (this call only): approval page version 2 (message reads), connect without Keepr Cloud allowed (user B)
  UPDATE public.mcp_settings SET notice_version = 2, connect_requires_cloud = false WHERE id;
  -- A: an app approved and connected through the old path (C_OLD); a request viewed by the old view, not approved (R_OLD)
  PERFORM pg_temp.begin_req('R_OLDC');
  r := pg_temp.view_as('A', 'R_OLDC');
  PERFORM pg_temp.fx_check('old view', r ->> 'ok' = 'true', r);
  r := pg_temp.approve_as('A', 'R_OLDC');
  PERFORM pg_temp.fx_check('old approve', r ->> 'ok' = 'true', r);
  r := pg_temp.exchange('R_OLDC');
  PERFORM pg_temp.fx_check('old exchange', r ->> 'ok' = 'true', r);
  PERFORM pg_temp.put('C_OLD', pg_temp.conn_of('R_OLDC'));
  PERFORM pg_temp.begin_req('R_OLD');
  r := pg_temp.view_as('A', 'R_OLD');
  PERFORM pg_temp.fx_check('old view 2', r ->> 'ok' = 'true', r);
  -- B: Keepr Cloud on (level deal); a request viewed by B through the old view (RB_OLD)
  r := pg_temp.turn_on('B');
  PERFORM pg_temp.fx_check('enable B', r ->> 'success' = 'true', r);
  PERFORM pg_temp.begin_req('RB_OLD');
  r := pg_temp.view_as('B', 'RB_OLD');
  PERFORM pg_temp.fx_check('old view B', r ->> 'ok' = 'true', r);
  PERFORM pg_temp.fx_check('C_OLD active', (SELECT c.status = 'active' FROM public.mcp_connections c WHERE c.id = pg_temp.f('C_OLD')), NULL);
END
$fxpre$;
"""

# After the migration text: helpers that read its columns.
FX4A = f"""-- ---------------------------------------------------------------- V_4a fixture, after the migration text
-- user k at level 'all' with windows td/ed (the release switch and a live run with the scope step, then the real setter)
CREATE FUNCTION pg_temp.go(k text, td int, ed int) RETURNS void LANGUAGE plpgsql AS $h$
DECLARE a jsonb;
BEGIN
  IF pg_temp.f('RUNOK') IS NULL THEN PERFORM pg_temp.ready(); END IF;
  a := pg_temp.sc(k, 'IA', 'all', td, ed, 1);
  PERFORM pg_temp.fx_check('all ' || k, a ->> 'ok' = 'true', a);
END $h$;
-- the real setter, checked: level p_scope with windows td/ed (NULL at 'deal')
CREATE FUNCTION pg_temp.set_ok(k text, p_scope text, td int, ed int) RETURNS void LANGUAGE plpgsql AS $h$
DECLARE a jsonb := pg_temp.sc(k, 'IA', p_scope, td, ed, 1);
BEGIN
  PERFORM pg_temp.fx_check('set ' || k || ' ' || p_scope, a ->> 'ok' = 'true' AND a ->> 'changed' = 'true', a);
END $h$;
-- the stamp of request p_key (VOLATILE)
CREATE FUNCTION pg_temp.stamp(p_key text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object('scope', r.message_scope_shown, 'td', r.message_text_days_shown, 'ed', r.message_email_days_shown,
                            'gen', r.message_scope_generation_shown)
    FROM public.mcp_authorization_requests r WHERE r.id = pg_temp.tx(p_key)
$h$;
-- DIRECT (MF-3): the level setter expires every pending request the person claimed; put request p_key back in time so
-- that only the consent checks can refuse it
CREATE FUNCTION pg_temp.rearm(p_key text) RETURNS void LANGUAGE sql AS $h$
  UPDATE public.mcp_authorization_requests SET expires_at = now() + interval '10 minutes' WHERE id = pg_temp.tx(p_key)
$h$;
-- the ceiling of connection id c (VOLATILE)
CREATE FUNCTION pg_temp.cx(c uuid) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object('max', x.message_scope_max, 'td', x.message_text_days_max, 'ed', x.message_email_days_max, 'status', x.status)
    FROM public.mcp_connections x WHERE x.id = c
$h$;
-- DIRECT: an active connection of user p_user (approval page version 2) with ceiling p_max and windows td/ed, as approve
-- and the exchange write it
CREATE FUNCTION pg_temp.conn4(p_key text, p_user text, p_max text, td int, ed int) RETURNS uuid LANGUAGE plpgsql AS $h$
DECLARE c uuid := pg_temp.put(p_key, gen_random_uuid());
BEGIN
  INSERT INTO public.mcp_connections (id, user_id, client_id, provider, client_name, redirect_uri, resource, scope, notice_version, status,
                                      activated_at, message_scope_max, message_text_days_max, message_email_days_max)
  VALUES (c, pg_temp.f(p_user), pg_temp.client(), 'anthropic', 'Fixture app ' || p_key, '{REDIR}', pg_temp.res(), 'mcp:read', 2, 'active',
          now(), p_max, td, ed);
  RETURN c;
END $h$;
CREATE FUNCTION pg_temp.cs(p_key text) RETURNS text LANGUAGE sql VOLATILE AS $h$
  SELECT public._mcp_conn_message_scope(pg_temp.f(p_key))
$h$;
CREATE FUNCTION pg_temp.cd(p_key text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object('td', d -> 'text_days', 'ed', d -> 'email_days') FROM public._mcp_conn_message_days(pg_temp.f(p_key)) d
$h$;
-- the caller's own account side as the readers' owner sees it (mcp_reader, request claims of user k)
CREATE FUNCTION pg_temp.acct(k text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(pg_temp.f(k), 'SELECT public._mcp_scope_account()', 'mcp_reader'))
$h$;
-- one consent case (C-CEIL-4), in its own subtransaction, undone: A views request R4 at the start state, the case changes
-- the account, the request is re-armed (or not), A approves. Returns the approve's error code ('ok' for success).
CREATE FUNCTION pg_temp.c4(p_case text, p_rearm boolean) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE a jsonb; r text;
BEGIN
  BEGIN
    IF p_case NOT IN ('a', 'none_deal') THEN PERFORM pg_temp.go('A', 30, 20); END IF;
    PERFORM pg_temp.begin_req('R4');
    a := pg_temp.view_as('A', 'R4');
    PERFORM pg_temp.fx_check('view R4', a ->> 'ok' = 'true', a);
    IF p_case = 'a' THEN PERFORM pg_temp.go('A', 30, 20);                                         -- level raised
    ELSIF p_case = 'b' THEN PERFORM pg_temp.set_ok('A', 'all', 25, 20);                           -- text window narrowed
    ELSIF p_case = 'c' THEN PERFORM pg_temp.set_ok('A', 'all', 30, 15);                           -- e-mail window narrowed
    ELSIF p_case = 'd' THEN PERFORM pg_temp.set_ok('A', 'deal', NULL, NULL); PERFORM pg_temp.set_ok('A', 'all', 30, 20);   -- lowered, raised again
    ELSIF p_case = 'h' THEN
      -- DIRECT (undone with the cell): the request CHECK dropped so the stamp can say 'deal' with the account's 'all'
      -- windows; generation and both windows equal, so the level equality is the only refuser (SF-2)
      ALTER TABLE public.mcp_authorization_requests DROP CONSTRAINT IF EXISTS mcp_authorization_requests_message_shown_ck;
      UPDATE public.mcp_authorization_requests SET message_scope_shown = 'deal' WHERE id = pg_temp.tx('R4');
    ELSIF p_case IN ('f', 'g') THEN
      -- DIRECT: a writer that forgets the generation (through the setter's flag): one window changed, generation kept
      PERFORM set_config('keepr.scope_setter', 'on', true);
      IF p_case = 'f' THEN UPDATE public.cloud_autosave_settings SET scope_text_days = 25 WHERE user_id = pg_temp.f('A');
      ELSE UPDATE public.cloud_autosave_settings SET scope_email_days = 15 WHERE user_id = pg_temp.f('A'); END IF;
      PERFORM set_config('keepr.scope_setter', 'off', true);
    END IF;
    IF p_rearm THEN PERFORM pg_temp.rearm('R4'); END IF;
    r := pg_temp.ec(pg_temp.approve_as('A', 'R4'));
    RAISE EXCEPTION 'undo-cell';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-cell' THEN r := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 120); END IF;
  END;
  RETURN r;
END $h$;
DO $fx4a$
BEGIN
  PERFORM pg_temp.fx_check('V_4a fixture', pg_temp.stamp('R_OLD') = '{{"scope": null, "td": null, "ed": null, "gen": null}}'::jsonb
    AND pg_temp.cx(pg_temp.f('C_OLD')) = '{{"max": "deal", "td": null, "ed": null, "status": "active"}}'::jsonb
    AND pg_temp.srow('A') ->> 'scope' = 'deal' AND pg_temp.srow('B') ->> 'scope' = 'deal', NULL);
END
$fx4a$;
"""

OK, ERR = A.OK, A.ERR
unit, err_of = A.unit, A.err_of
UNITS = [
    # C-RANK-4: the rank of each level text; NULL, 'none', 'people', 'ALL' are 0
    unit('RANK4_values', 'x jsonb;',
         "      x := (SELECT jsonb_agg(public._mcp_scope_rank(v) ORDER BY n) FROM unnest(ARRAY[NULL, 'none', 'people', 'ALL', 'deal', 'all']) WITH ORDINALITY u(v, n));\n",
         "x = '[0, 0, 0, 0, 1, 2]'", "jsonb_build_object('x', x)"),
    # C-RANK-1: account deal/all x ceiling deal/all (switch on): 'all' only in (all, all)
    unit('RANK1_grid', 'a1 text; a2 text; b1 text; b2 text;',
         "      PERFORM pg_temp.conn4('CD', 'A', 'deal', NULL, NULL);\n      PERFORM pg_temp.conn4('CA', 'A', 'all', 30, 30);\n"
         "      PERFORM pg_temp.ready();\n      a1 := pg_temp.cs('CD'); a2 := pg_temp.cs('CA');\n"
         "      PERFORM pg_temp.go('A', 46, 46);\n      b1 := pg_temp.cs('CD'); b2 := pg_temp.cs('CA');\n",
         "a1 = 'deal' AND a2 = 'deal' AND b1 = 'deal' AND b2 = 'all'", "jsonb_build_object('a1', a1, 'a2', a2, 'b1', b1, 'b2', b2)"),
    # C-RANK-2: a ceiling 'people' (written outside approve) ranks 0: no messages at all
    unit('RANK2_people', 'x text;',
         "      PERFORM pg_temp.conn4('CP', 'A', 'people', NULL, NULL);\n      PERFORM pg_temp.go('A', 46, 46);\n      x := pg_temp.cs('CP');\n",
         "x = 'none'", "jsonb_build_object('x', x)"),
    # C-RANK-3: the account side for a person with no settings row: level NULL, rank 0
    unit('RANK3_no_settings', 'x0 text; x text; a jsonb; u text;',
         "      PERFORM pg_temp.conn4('CB', 'B', 'all', 30, 30);\n      PERFORM pg_temp.ready();\n      x0 := pg_temp.cs('CB');\n"
         "      DELETE FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('B');   -- DIRECT: a person with no settings row\n"
         "      x := pg_temp.cs('CB');\n      a := public._mcp_scope_account_of(pg_temp.f('B'));\n"
         "      u := public._mcp_conn_message_scope(gen_random_uuid());   -- an unknown connection\n",
         "x0 = 'deal' AND x = 'none' AND a ->> 'level' IS NULL AND a ? 'level' AND u = 'none'", "jsonb_build_object('x0', x0, 'x', x, 'a', a, 'unknown', u)"),
    # C-SWITCH-1 (connection half): account and ceiling 'all'; messages_all off -> 'deal'
    unit('SWITCH1_scope', 'a1 text; a2 text; s jsonb;',
         "      PERFORM pg_temp.conn4('CA', 'A', 'all', 30, 30);\n      PERFORM pg_temp.go('A', 46, 46);\n      a1 := pg_temp.cs('CA');\n"
         "      UPDATE public.cloud_release_switches SET messages_all = false WHERE id;   -- DIRECT: the operator turns the switch off\n"
         "      a2 := pg_temp.cs('CA');\n      s := pg_temp.acct('A');\n",
         "a1 = 'all' AND a2 = 'deal' AND s ->> 'messages_all' = 'false'", "jsonb_build_object('a1', a1, 'a2', a2, 'switch', s -> 'messages_all')"),
    # C-OLD-1: an app approved and connected before this migration keeps ceiling 'deal' when the account is raised
    unit('OLD1_before_v4a', 'x text; c jsonb; d jsonb;',
         "      PERFORM pg_temp.go('A', 46, 46);\n      x := pg_temp.cs('C_OLD');\n      c := pg_temp.cx(pg_temp.f('C_OLD'));\n      d := pg_temp.cd('C_OLD');\n",
         "x = 'deal' AND c ->> 'max' = 'deal' AND c ->> 'td' IS NULL AND d = '{\"td\": null, \"ed\": null}'",
         "jsonb_build_object('x', x, 'c', c, 'd', d)"),
    # C-HELPER-OWN: the readers' helper reads the caller's own row only; NULL without claims
    unit('HELPER_OWN', 'a jsonb; b jsonb; n text;',
         "      PERFORM pg_temp.go('A', 30, 20);\n      a := pg_temp.acct('A');\n      b := pg_temp.acct('B');\n"
         "      n := pg_temp.call_as(NULL, 'SELECT public._mcp_scope_account()', 'mcp_reader');\n",
         "a ->> 'level' = 'all' AND (a ->> 'text_days')::int = 30 AND (a ->> 'email_days')::int = 20 AND b ->> 'level' = 'deal' AND b ->> 'text_days' IS NULL AND n = 'null'",
         "jsonb_build_object('a_level', a ->> 'level', 'a_td', a ->> 'text_days', 'b_level', b ->> 'level', 'n', n)"),
    # C-HELPER-PARITY: for the same person, the readers' helper and the keyed helper answer the same, switch off and on
    unit('HELPER_PARITY', 'p1 boolean; p2 boolean; p3 boolean; p4 boolean;',
         "      PERFORM pg_temp.go('A', 30, 20);\n"
         "      p1 := pg_temp.acct('A') = public._mcp_scope_account_of(pg_temp.f('A'));\n      p2 := pg_temp.acct('B') = public._mcp_scope_account_of(pg_temp.f('B'));\n"
         "      UPDATE public.cloud_release_switches SET messages_all = false WHERE id;   -- DIRECT\n"
         "      p3 := pg_temp.acct('A') = public._mcp_scope_account_of(pg_temp.f('A'));\n      p4 := pg_temp.acct('B') = public._mcp_scope_account_of(pg_temp.f('B'));\n",
         "p1 AND p2 AND p3 AND p4", "jsonb_build_object('p1', p1, 'p2', p2, 'p3', p3, 'p4', p4)"),
    # C-CEIL-3: view stamps what the page shows; approve copies it to the connection; the exchange makes it active
    unit('CEIL3_stamp', 'w jsonb; s jsonb; a jsonb; x jsonb; c jsonb; wb jsonb; ab jsonb; cb jsonb; e text;',
         "      PERFORM pg_temp.go('A', 30, 20);\n      PERFORM pg_temp.begin_req('R3');\n      w := pg_temp.view_as('A', 'R3');\n      s := pg_temp.stamp('R3');\n"
         "      a := pg_temp.approve_as('A', 'R3');\n      c := pg_temp.cx(pg_temp.conn_of('R3'));\n      x := pg_temp.exchange('R3');\n"
         "      PERFORM pg_temp.put('C3', pg_temp.conn_of('R3'));\n      e := pg_temp.cs('C3');\n"
         "      PERFORM pg_temp.begin_req('RB3');\n      wb := pg_temp.view_as('B', 'RB3');\n      ab := pg_temp.approve_as('B', 'RB3');\n      cb := pg_temp.cx(pg_temp.conn_of('RB3'));\n",
         "w ->> 'message_scope' = 'all' AND (w ->> 'message_text_days')::int = 30 AND (w ->> 'message_email_days')::int = 20"
         " AND s ->> 'scope' = 'all' AND (s ->> 'td')::int = 30 AND (s ->> 'ed')::int = 20 AND (s ->> 'gen')::bigint = (pg_temp.srow('A') ->> 'gen')::bigint"
         f" AND a {OK} AND c = '{{\"max\": \"all\", \"td\": 30, \"ed\": 20, \"status\": \"pending\"}}' AND x {OK} AND e = 'all'"
         " AND wb ->> 'message_scope' = 'deal' AND wb ? 'message_text_days' AND wb ->> 'message_text_days' IS NULL"
         f" AND ab {OK} AND cb = '{{\"max\": \"deal\", \"td\": null, \"ed\": null, \"status\": \"pending\"}}'",
         "jsonb_build_object('w', w - 'nonce' - 'request_id', 's', s, 'a', pg_temp.ec(a), 'c', c, 'x', pg_temp.ec(x), 'e', e, 'wb', wb - 'nonce' - 'request_id', 'ab', pg_temp.ec(ab), 'cb', cb)"),
]
# C-CEIL-4 (MF-3): each change between view and approve refuses with the request re-armed; the same case with the
# unchanged account approves (the case is not refused for another reason)
_C4 = {'a': ('CEIL4a_level', 'none_deal', 'level raised'), 'b': ('CEIL4b_text', 'none', 'text window narrowed'),
       'c': ('CEIL4c_email', 'none', 'e-mail window narrowed'), 'd': ('CEIL4d_lower_raise', 'none', 'lowered then raised, same windows'),
       'f': ('CEIL4f_text_no_gen', 'none', 'text window changed, generation kept'), 'g': ('CEIL4g_email_no_gen', 'none', 'e-mail window changed, generation kept'),
       'h': ('CEIL4h_level_only', 'none', 'stamp level deal, windows and generation equal (request CHECK dropped in the cell)')}
for _c, (_name, _pos, _what) in _C4.items():
    UNITS.append(unit(_name, 'x text; p text;', f"      x := pg_temp.c4('{_c}', true);\n      p := pg_temp.c4('{_pos}', true);\n",
                      "x = 'request_invalid' AND p = 'ok'" + (" AND EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conname = 'mcp_authorization_requests_message_shown_ck')" if _c == 'h' else ''),
                      "jsonb_build_object('x', x, 'positive', p)"))
UNITS += [
    # MF-3's record: without the re-arm the setter's expiry refuses every setter case whatever approve checks
    unit('CEIL4_norearm', 'x jsonb;',
         "      x := jsonb_build_array(pg_temp.c4('a', false), pg_temp.c4('b', false), pg_temp.c4('c', false), pg_temp.c4('d', false));\n",
         "x = '[\"request_invalid\", \"request_invalid\", \"request_invalid\", \"request_invalid\"]'", "jsonb_build_object('x', x)"),
    # C-CEIL-4e: a request viewed before this migration (no stamp) is refused; viewed again (stamped) it approves. Also for
    # a person with no settings row.
    unit('CEIL4e_unstamped', 'a1 text; a2 text; b1 text; b2 text; w jsonb;',
         "      a1 := pg_temp.ec(pg_temp.approve_as('A', 'R_OLD'));\n      w := pg_temp.view_as('A', 'R_OLD');\n      a2 := pg_temp.ec(pg_temp.approve_as('A', 'R_OLD'));\n"
         "      DELETE FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('B');   -- DIRECT: a person with no settings row\n"
         "      b1 := pg_temp.ec(pg_temp.approve_as('B', 'RB_OLD'));\n      w := pg_temp.view_as('B', 'RB_OLD');\n      b2 := pg_temp.ec(pg_temp.approve_as('B', 'RB_OLD'));\n",
         "a1 = 'request_invalid' AND a2 = 'ok' AND b1 = 'request_invalid' AND b2 = 'ok'",
         "jsonb_build_object('a1', a1, 'a2', a2, 'b1', b1, 'b2', b2)"),
    # C-CEIL-5: the windows of a connection cannot change (widen or narrow); the ceiling cannot change (M2 trigger)
    unit('CEIL5_immutable', 'e text; e1 text; e2 text; e3 text; e4 text; e5 text;',
         "      PERFORM pg_temp.conn4('CA', 'A', 'all', 30, 30);\n"
         + err_of("UPDATE public.mcp_connections SET message_text_days_max = 60 WHERE id = pg_temp.f('CA');") + "      e1 := e;\n"
         + err_of("UPDATE public.mcp_connections SET message_text_days_max = 10 WHERE id = pg_temp.f('CA');") + "      e2 := e;\n"
         + err_of("UPDATE public.mcp_connections SET message_email_days_max = 60 WHERE id = pg_temp.f('CA');") + "      e3 := e;\n"
         + err_of("UPDATE public.mcp_connections SET message_scope_max = 'deal', message_text_days_max = NULL, message_email_days_max = NULL WHERE id = pg_temp.f('CA');") + "      e4 := e;\n"
         + err_of("UPDATE public.mcp_connections SET last_used_at = now() WHERE id = pg_temp.f('CA');") + "      e5 := e;\n",
         "e1 = 'P0001' AND e2 = 'P0001' AND e3 = 'P0001' AND e4 = 'P0001' AND e5 = 'ok'",
         "jsonb_build_object('e1', e1, 'e2', e2, 'e3', e3, 'e4', e4, 'e5', e5)"),
    # C-CEIL-5b: half-stamped consent refused by the CHECKs (connection, request, notice)
    unit('CEIL5b_checks', 'e text; e1 text; e2 text; e3 text; e4 text; e5 text;',
         err_of("PERFORM pg_temp.conn4('X1', 'A', 'all', 30, NULL);") + "      e1 := e;\n"
         + err_of("PERFORM pg_temp.conn4('X2', 'A', 'deal', 30, NULL);") + "      e2 := e;\n"
         + err_of("PERFORM pg_temp.conn4('X3', 'A', 'deal', NULL, NULL);") + "      e3 := e;\n"
         + err_of("UPDATE public.mcp_authorization_requests SET message_scope_shown = 'all', message_scope_generation_shown = 0 WHERE id = pg_temp.tx('R_OLD');") + "      e4 := e;\n"
         + err_of("INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, message_scope_max, message_text_days) VALUES (pg_temp.f('A'), 'anthropic', false, 'all', 30);") + "      e5 := e;\n",
         "e1 = '23514' AND e2 = '23514' AND e3 = 'ok' AND e4 = '23514' AND e5 = '23514'",
         "jsonb_build_object('e1', e1, 'e2', e2, 'e3', e3, 'e4', e4, 'e5', e5)"),
    # C-CEIL-6/6b (connection half): the window per channel is the smaller of the account's and the connection's
    unit('CEIL6_days_min', 'd1 jsonb; d2 jsonb; d3 jsonb;',
         "      PERFORM pg_temp.conn4('CA', 'A', 'all', 30, 30);\n      PERFORM pg_temp.go('A', 46, 46);\n      d1 := pg_temp.cd('CA');\n"
         "      PERFORM pg_temp.set_ok('A', 'all', 46, 365);\n      d2 := pg_temp.cd('CA');\n"
         "      PERFORM pg_temp.set_ok('A', 'all', 20, 365);\n      d3 := pg_temp.cd('CA');\n",
         "d1 = '{\"td\": 30, \"ed\": 30}' AND d2 = '{\"td\": 30, \"ed\": 30}' AND d3 = '{\"td\": 20, \"ed\": 30}'",
         "jsonb_build_object('d1', d1, 'd2', d2, 'd3', d3)"),
    # C-CEIL-7 (connection half, MF-8): a NULL window on one side gives NULL, never the other side's value
    unit('CEIL7_null_window', 'd jsonb;',
         "      ALTER TABLE public.mcp_connections DROP CONSTRAINT IF EXISTS mcp_connections_message_days_ck;   -- DIRECT (undone): a NULL window can exist\n"
         "      PERFORM pg_temp.conn4('CN', 'A', 'all', NULL, 30);\n      PERFORM pg_temp.go('A', 46, 46);\n      d := pg_temp.cd('CN');\n",
         "d = '{\"td\": null, \"ed\": 30}'", "jsonb_build_object('d', d)"),
    # ACCLIST1: the AI-apps access list carries each connection's ceiling and windows (not the account's)
    unit('ACCLIST1', 'a jsonb; r1 jsonb; r2 jsonb;',
         "      PERFORM pg_temp.conn4('CA', 'A', 'all', 30, 20);\n      PERFORM pg_temp.go('A', 46, 46);\n"
         "      a := pg_temp.j(pg_temp.call_as(pg_temp.f('A'), 'SELECT public.mcp_list_my_connection_access()', 'authenticated'));\n"
         "      r1 := (SELECT e FROM jsonb_array_elements(a -> 'connections') e WHERE e ->> 'id' = pg_temp.s('CA'));\n"
         "      r2 := (SELECT e FROM jsonb_array_elements(a -> 'connections') e WHERE e ->> 'id' = pg_temp.s('C_OLD'));\n",
         f"a {OK} AND r1 - 'id' = '{{\"messages\": true, \"message_scope_max\": \"all\", \"text_days\": 30, \"email_days\": 20}}'"
         " AND r2 - 'id' = '{\"messages\": true, \"message_scope_max\": \"deal\", \"text_days\": null, \"email_days\": null}'",
         "jsonb_build_object('ok', a ->> 'ok', 'r1', r1 - 'id', 'r2', r2 - 'id')"),
    # CLAIM1: the connect notice written by the exchange carries the ceiling and windows; the claim answers them
    unit('CLAIM1', 'x jsonb; n jsonb; ks jsonb;',
         "      PERFORM pg_temp.go('A', 30, 20);\n      PERFORM pg_temp.begin_req('RC');\n      PERFORM pg_temp.view_as('A', 'RC');\n"
         "      PERFORM pg_temp.fx_check('approve RC', pg_temp.ec(pg_temp.approve_as('A', 'RC')) = 'ok', NULL);\n      x := pg_temp.exchange('RC');\n"
         "      n := (SELECT e FROM jsonb_array_elements(pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.ai_app_notice_claim(50)', 'service_role'))) e\n"
         "             WHERE e ->> 'user_id' = pg_temp.s('A') AND e ->> 'message_scope_max' = 'all' LIMIT 1);\n"
         "      ks := (SELECT jsonb_agg(k ORDER BY k) FROM jsonb_object_keys(n) k);\n",
         f"x {OK} AND (n ->> 'message_text_days')::int = 30 AND (n ->> 'message_email_days')::int = 20"
         " AND ks = '[\"attempts\", \"can_change_todos\", \"connected_at\", \"id\", \"message_email_days\", \"message_scope_max\", \"message_text_days\", \"provider\", \"replaced\", \"user_id\"]'",
         "jsonb_build_object('x', pg_temp.ec(x), 'found', n IS NOT NULL, 'keys', ks, 'td', n ->> 'message_text_days', 'ed', n ->> 'message_email_days')"),
    # CALLER1: caller checks and grants of the new and replaced functions
    unit('CALLER1', 'c1 text; c2 text; c3 text; c4 text; c5 jsonb;',
         "      c1 := pg_temp.call_claim('service_role', 'authenticated', 'SELECT public.ai_app_notice_claim(1)');\n"
         "      c2 := pg_temp.call_as(pg_temp.f('A'), 'SELECT public._mcp_scope_account()', 'authenticated');\n"
         "      c3 := pg_temp.call_as(pg_temp.f('A'), format('SELECT public._mcp_scope_account_of(%L::uuid)', pg_temp.s('A')), 'mcp_reader');\n"
         "      c4 := pg_temp.call_as(pg_temp.f('A'), format('SELECT public._mcp_conn_message_scope(%L::uuid)', pg_temp.s('C_OLD')), 'mcp_reader');\n"
         "      c5 := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.mcp_authorize_view(%L, %L::bytea)', pg_temp.tx('R_OLD'), '\\x00'), 'authenticated'));\n",
         "c1 LIKE 'ERR 42501 Unauthorized%' AND c2 LIKE 'ERR 42501%' AND c3 LIKE 'ERR 42501%' AND c4 LIKE 'ERR 42501%' AND c5 ->> 'error' = 'not_signed_in'",
         "jsonb_build_object('c1', left(c1, 40), 'c2', left(c2, 20), 'c3', left(c3, 20), 'c4', left(c4, 20), 'c5', c5)"),
]
UNIT_NAMES = [re.search(r"res \|\| jsonb_build_object\('(\w+)'", u).group(1) for u in UNITS]
assert len(set(UNIT_NAMES)) == len(UNIT_NAMES)

# ------------------------------------------------------------------------------------------------ mutants
# name -> (function or None, [(anchor, replacement)] or SQL text, the most likely wrong build it stands for, the units it
# must turn red, the proof that it applied (None: md5 of the replaced body))
_APP = STMT['mcp_authorize_approve']
MUTANTS = {
    'rank_lower': ('_mcp_scope_rank', [('CASE p WHEN', 'CASE lower(p) WHEN')], 'a level compared without its case', ['RANK4_values']),
    'rank_else1': ('_mcp_scope_rank', [('ELSE 0 END', 'ELSE 1 END')], 'an unknown level treated as deal', ['RANK4_values', 'RANK2_people']),
    'rank_text_least': ('_mcp_conn_message_scope', [("CASE least(public._mcp_scope_rank(x.a ->> 'level'), public._mcp_scope_rank(c.message_scope_max))",
                                                     "CASE public._mcp_scope_rank(least(x.a ->> 'level', c.message_scope_max))")],
                        "least() on the level texts (least('all', 'deal') = 'all')", ['RANK1_grid']),
    'scope_account_only': ('_mcp_conn_message_scope', [("CASE least(public._mcp_scope_rank(x.a ->> 'level'), public._mcp_scope_rank(c.message_scope_max))",
                                                        "CASE public._mcp_scope_rank(x.a ->> 'level')")],
                           'the account chose all, so every app sees all', ['RANK1_grid', 'OLD1_before_v4a']),
    'scope_no_switch': ('_mcp_conn_message_scope', [("CASE WHEN (x.a ->> 'messages_all')::boolean IS TRUE THEN 'all' ELSE 'deal' END", "'all'")],
                        'the release switch gates uploads only, not reads', ['SWITCH1_scope']),
    'account_level_default_all': ('_mcp_scope_account_of', [("'level', s.message_scope,", "'level', coalesce(s.message_scope, 'all'),")],
                                  'a missing level defaulting open', ['RANK3_no_settings']),
    'account_not_own': ('_mcp_scope_account', [('public._mcp_scope_account_of(auth.uid())',
                                                'public._mcp_scope_account_of((SELECT s.user_id FROM public.cloud_autosave_settings s ORDER BY s.user_id = auth.uid(), s.updated_at DESC LIMIT 1))')],
                        "the readers' helper reading a row other than the caller's", ['HELPER_OWN']),
    'helper_drift_no_switch': ('_mcp_scope_account', [('SELECT public._mcp_scope_account_of(auth.uid())',
                                                       "SELECT jsonb_build_object('level', s.message_scope, 'text_days', s.scope_text_days, 'email_days', s.scope_email_days,\n"
                                                       "           'raised_at', s.scope_raised_at, 'generation', s.scope_generation, 'messages_all', true)\n"
                                                       "    FROM public.cloud_autosave_settings s WHERE s.user_id = auth.uid()")],
                               'a second helper written separately that forgets the switch', ['HELPER_PARITY']),
    'days_plain_least': ('_mcp_conn_message_days', [("CASE WHEN (x.a ->> 'text_days') IS NULL OR c.message_text_days_max IS NULL THEN NULL\n              ELSE least((x.a ->> 'text_days')::integer, c.message_text_days_max) END",
                                                     "least((x.a ->> 'text_days')::integer, c.message_text_days_max)")],
                         'least() alone (it ignores the NULL and answers the other window)', ['CEIL7_null_window']),
    'days_account_email': ('_mcp_conn_message_days', [("ELSE least((x.a ->> 'email_days')::integer, c.message_email_days_max) END", "ELSE (x.a ->> 'email_days')::integer END")],
                           "the account's e-mail window used for every app", ['CEIL6_days_min']),
    'days_trigger_widen_ok': ('_mcp_connection_days_fixed', [('  IF NEW.message_text_days_max IS DISTINCT FROM OLD.message_text_days_max\n     OR NEW.message_email_days_max IS DISTINCT FROM OLD.message_email_days_max THEN',
                                                               '  IF NEW.message_text_days_max < OLD.message_text_days_max\n     OR NEW.message_email_days_max < OLD.message_email_days_max THEN')],
                              'the immutability trigger allowing a widening UPDATE', ['CEIL5_immutable']),
    'days_trigger_off': (None, f'ALTER TABLE public.mcp_connections DISABLE TRIGGER {TRIG};\n',
                         'the window trigger disabled', ['CEIL5_immutable'],
                         f"(SELECT t.tgenabled FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.mcp_connections'::regclass AND t.tgname = '{TRIG}') = 'D'"),
    'days_check_dropped': (None, 'ALTER TABLE public.mcp_connections DROP CONSTRAINT mcp_connections_message_days_ck;\n',
                           'half-stamped consent allowed (the CHECK missing)', ['CEIL5b_checks'],
                           "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conname = 'mcp_connections_message_days_ck')"),
    'approve_no_gen': ('mcp_authorize_approve', [("     AND r.message_scope_generation_shown = v_gen                                                /*CONSENT:generation*/\n", '')],
                       'approve not checking the stamped generation (lower then raise passes)', ['CEIL4d_lower_raise']),
    'approve_no_text_eq': ('mcp_authorize_approve', [("     AND r.message_text_days_shown IS NOT DISTINCT FROM v_td                                     /*CONSENT:text*/\n", '')],
                           'one-window equality (text window not compared)', ['CEIL4f_text_no_gen']),
    'approve_no_email_eq': ('mcp_authorize_approve', [("     AND r.message_email_days_shown IS NOT DISTINCT FROM v_ed                                    /*CONSENT:email*/\n", '')],
                            'one-window equality (e-mail window not compared)', ['CEIL4g_email_no_gen']),
    'approve_no_level_eq': ('mcp_authorize_approve', [("     AND r.message_scope_shown = v_shown                                                         /*CONSENT:level*/\n", '')],
                            'the level not compared (only the windows and generation)', ['CEIL4h_level_only']),
    'scope_unknown_null': ('_mcp_conn_message_scope', [("  SELECT coalesce((                                                                                /*SCOPE:unknown*/\n  SELECT CASE", '  SELECT CASE'),
                                                       ("   WHERE c.id = p_connection_id), 'none')", '   WHERE c.id = p_connection_id')],
                           'an unknown connection answering NULL (a caller that forgets to coalesce reads it as open)', ['RANK3_no_settings']),
    'approve_unstamped_ok': ('mcp_authorize_approve', [
        ("     AND r.message_scope_generation_shown IS NOT NULL                                            /*CONSENT:stamped*/\n", ''),
        ("     AND r.message_scope_generation_shown = v_gen ", "     AND coalesce(r.message_scope_generation_shown, v_gen) = v_gen "),
        ("     AND r.message_scope_shown = v_shown ", "     AND coalesce(r.message_scope_shown, v_shown) = v_shown "),
        ("         v_req.message_scope_shown, v_req.message_text_days_shown, v_req.message_email_days_shown   /*CONSENT:ceiling*/",
         "         coalesce(v_req.message_scope_shown, 'deal'), v_req.message_text_days_shown, v_req.message_email_days_shown   /*CONSENT:ceiling*/")],
                             'a request viewed before V_4a approved without a stamp', ['CEIL4e_unstamped']),
    'approve_no_checks': ('mcp_authorize_approve', [(_APP[_APP.index('     -- what the page showed must still be'):_APP.index('  RETURNING r.* INTO v_req;')], '')],
                          'approve trusting the page (relying on the setter expiry alone)',
                          ['CEIL4a_level', 'CEIL4b_text', 'CEIL4c_email', 'CEIL4d_lower_raise', 'CEIL4e_unstamped', 'CEIL4f_text_no_gen', 'CEIL4g_email_no_gen', 'CEIL4h_level_only']),
    'ceiling_not_stamped': ('mcp_authorize_approve', [(",\n                                     message_scope_max, message_text_days_max, message_email_days_max)", ')'),
                                                      (", 'pending',\n         v_req.message_scope_shown, v_req.message_text_days_shown, v_req.message_email_days_shown   /*CONSENT:ceiling*/\n", ", 'pending'\n")],
                            'approve not copying the stamp (every new app at the default deal)', ['CEIL3_stamp']),
    'view_days_swapped': ('mcp_authorize_view', [('message_scope_shown = v_shown, message_text_days_shown = v_td,', 'message_scope_shown = v_shown, message_text_days_shown = v_ed,'),
                                                 ('message_email_days_shown = v_ed, message_scope_generation_shown', 'message_email_days_shown = v_td, message_scope_generation_shown')],
                          'the two windows stamped crosswise', ['CEIL3_stamp']),
    'acclist_days_from_account': ('mcp_list_my_connection_access', [("'text_days', c.message_text_days_max,",
                                                                     "'text_days', (SELECT s.scope_text_days FROM public.cloud_autosave_settings s WHERE s.user_id = v_uid),")],
                                  "the access list showing the account's window, not the app's", ['ACCLIST1']),
    'notice_no_ceiling': ('mcp_exchange_code', [('         c.message_scope_max, c.message_text_days_max, c.message_email_days_max                  /*NOTICE:ceiling*/',
                                                 "         'deal', NULL, NULL                  /*NOTICE:ceiling*/")],
                          'the connect notice written without the ceiling', ['CLAIM1']),
    'claim_old_keys': ('ai_app_notice_claim', [(",\n                                               'message_scope_max', u.message_scope_max, 'message_text_days', u.message_text_days,\n"
                                                "                                               'message_email_days', u.message_email_days)", ')')],
                       'the claim answering the old key set', ['CLAIM1']),
    'claim_no_caller_check': ('ai_app_notice_claim', [("  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:claim*/", '  IF false THEN')],
                              'the grant as the only caller check', ['CALLER1']),
}
for _k, _m in MUTANTS.items():
    assert set(_m[3]) <= set(UNIT_NAMES), _k


def mutant_stmt(k):
    fn, edits = MUTANTS[k][0], MUTANTS[k][1]
    s = STMT[fn]
    for a, b in edits:
        once(s, a, f'mutant {k}')
        s = s.replace(a, b)
    return s


MUT_MD5 = {k: md5(body_of(mutant_stmt(k))) for k in MUTANTS if MUTANTS[k][0]}
for _k, _h in MUT_MD5.items():
    assert _h != BODY_MD5[MUTANTS[_k][0]], _k


def mutant_block(k):
    fn = MUTANTS[k][0]
    if fn is None:
        return (f"-- MUTANT {k}: {MUTANTS[k][2]}. Applied directly after the migration text.\n{MUTANTS[k][1]}"
                f"DO $mut$\nBEGIN\n  IF ({MUTANTS[k][4]}) IS NOT TRUE THEN\n    RAISE EXCEPTION 'MUTANT {k} NOT APPLIED';\n  END IF;\nEND\n$mut$;\n")
    return (f"-- MUTANT {k}: {MUTANTS[k][2]}. Created directly after the migration text (its post-check would refuse it).\n"
            + mutant_stmt(k) + f"""
DO $mut$
BEGIN
  IF (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('{regp(fn)}')) IS DISTINCT FROM '{MUT_MD5[k]}' THEN
    RAISE EXCEPTION 'MUTANT {k} NOT APPLIED';
  END IF;
END
$mut$;
""")


BASE = rd(A.HELPERS) + APPLY_AB + '\n' + A.FIXTURE + FX_PRE + MIGRATION + '\n' + FX4A
BUILD = md5(BASE + ''.join(UNITS))


def controls(mode):
    mut = mutant_block(mode) if mode in MUTANTS else ''
    what = ('the apply texts of 20261209100000, 20261209110000 and 20261210100000, the fixture (old approval path), this migration, its '
            'fixture, units' + ('' if mode == 'fix' else f', mutant {mode}'))
    return (head(f'controls-{mode}', what) + BASE + mut
            + "DO $units$\nDECLARE res jsonb := '{}'::jsonb;\nBEGIN\n" + ''.join(UNITS)
            + f"  RAISE EXCEPTION 'S4A_CONTROLS %', jsonb_build_object('mode', '{mode}', 'build', '{BUILD}', 'units', res)::text;\nEND\n$units$;\n")


# C6: the migration's own checks, broken one at a time (each refused naming its row); 'clean' must pass.
_POST_AT = '\nDO $post4271v4a$'
C6 = {
    'account_of_mcp_reader': (_POST_AT, '\nGRANT EXECUTE ON FUNCTION public._mcp_scope_account_of(uuid) TO mcp_reader;' + _POST_AT,
                              '_mcp_scope_account_of execute mcp_reader'),
    'account_authenticated': (_POST_AT, '\nGRANT EXECUTE ON FUNCTION public._mcp_scope_account() TO authenticated;' + _POST_AT,
                              '_mcp_scope_account execute authenticated'),
    'second_inserter': (_POST_AT, "\nCREATE FUNCTION public.fx4271v4a_inserter() RETURNS void LANGUAGE sql SET search_path = '' AS $x$\n"
                                  "  INSERT INTO public.mcp_connections (user_id) SELECT NULL::uuid WHERE false\n$x$;" + _POST_AT,
                        'one inserter into mcp_connections'),
    'trigger_disabled': (_POST_AT, '\nALTER TABLE public.mcp_connections DISABLE TRIGGER mcp_connections_scope_max_fixed;' + _POST_AT,
                         'fixed triggers enabled'),
    'helper_volatile': ('RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path', 'RETURNS jsonb LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path',
                        '_mcp_scope_account definer owner config'),
    'view_not_definer': ("RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$\nDECLARE\n  v_uid   uuid := auth.uid();\n  v_nonce text;",
                         "RETURNS jsonb LANGUAGE plpgsql VOLATILE SET search_path = '' AS $fn$\nDECLARE\n  v_uid   uuid := auth.uid();\n  v_nonce text;",
                         'mcp_authorize_view definer owner config'),
    'least_on_level': (_POST_AT, "\nCREATE FUNCTION public.fx4271v4a_least(p text) RETURNS text LANGUAGE sql SET search_path = '' AS $x$\n"
                                 "  SELECT least(c.message_scope_max, p) FROM public.mcp_connections c LIMIT 1\n$x$;" + _POST_AT,
                       'no least on a level 1'),
    'run_twice': (None, None, f'objects of {V} already present'),
    'no_v3b': (None, None, f'ledger and objects of {B.V}'),
}
C6_EXPECT = {k: v[2] for k, v in C6.items()}


def c6(variant):
    if variant == 'clean':
        text = APPLY_AB + '\n' + MIGRATION
    elif variant == 'run_twice':
        text = APPLY_AB + '\n' + MIGRATION + '\n' + MIGRATION
    elif variant == 'no_v3b':
        text = APPLY_A + '\n' + MIGRATION
    else:
        a, b, _ = C6[variant]
        once(MIGRATION, a, f'c6 {variant}')
        text = APPLY_AB + '\n' + MIGRATION.replace(a, b)
    return (head(f'c6-{variant}', 'the migration text ' + ('as written: its post-check must pass' if variant == 'clean'
                                                          else f'changed ({variant}): it must be refused naming {C6_EXPECT[variant]}'))
            + text + "\nDO $c6$ BEGIN RAISE EXCEPTION 'S4A_C6 clean applied'; END $c6$;\n")


C6_VARIANTS = ['clean'] + list(C6)

# Rollback stages (all rolled back)
RB_READ = ("DO $rbr$\nBEGIN\n  RAISE EXCEPTION 'S4A_ROLLBACK %', jsonb_build_object(\n"
           + ''.join(f"    '{n}', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('{FN[n][0]}')),\n" for n in FN if FN[n][0] in OLD)
           + "    'new', (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ("
           + ', '.join(repr(n) for n in NEW_FN + [TRIG_FN]) + ")),\n"
           + f"    'columns', ({_col_exists()}),\n"
           + "    'v3b', pg_catalog.to_regprocedure('public.cloud_upsert_scope_messages(uuid,uuid,jsonb)') IS NOT NULL,\n"
           + "    'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version >= '20261209100000'))::text;\nEND\n$rbr$;\n")
PLANT_ALL = f"""DO $plant$
BEGIN
  -- DIRECT: a connection with ceiling 'all' (as approve writes it)
  INSERT INTO public.mcp_connections (user_id, client_id, provider, client_name, redirect_uri, resource, scope, notice_version, status,
                                      activated_at, message_scope_max, message_text_days_max, message_email_days_max)
  VALUES (pg_temp.f('A'), pg_temp.client(), 'anthropic', 'Fixture rb', '{REDIR}', pg_temp.res(), 'mcp:read', 2, 'active', now(), 'all', 30, 30);
END
$plant$;
"""
PLANT_V4B = f"""-- DIRECT: the ledger row of {V_B} (V_4b, not built yet), as its apply would write it
INSERT INTO supabase_migrations.schema_migrations (version, name, statements) VALUES ('{V_B}', 'backlog_4271_message_readers_v4b', ARRAY[]::text[]);
"""
NOT_REFUSED = "DO $nr$ BEGIN RAISE EXCEPTION 'S4A_ROLLBACK_NOT_REFUSED the rollback above was not refused (rolled back here)'; END $nr$;\n"
RB_STAGES = {
    'rollback': ('apply 20261209100000, 20261209110000, 20261210100000 and this migration, roll this one back, read', APPLY_AB + '\n' + APPLY + '\n' + ROLLBACK + '\n' + RB_READ),
    'rollback-order': ('apply all four, roll back this one, then 20261210100000, then 20261209110000, then 20261209100000, read',
                       APPLY_AB + '\n' + APPLY + '\n' + ROLLBACK + '\n' + ROLLBACK_4268 + '\n' + B.ROLLBACK + '\n' + A.ROLLBACK + '\n' + RB_READ),
    'rollback-alone': ('this rollback on a database without this migration: refused before a new column is named', APPLY_AB + '\n' + ROLLBACK + '\n' + NOT_REFUSED),
    'rollback-all-conn': ('apply all four, a ceiling-all connection, this rollback: refused',
                          rd(A.HELPERS) + APPLY_AB + '\n' + A.FIXTURE + APPLY + '\n' + PLANT_ALL + ROLLBACK + '\n' + NOT_REFUSED),
    'rollback-v4b-applied': (f'apply all four, the ledger row of {V_B}, this rollback: refused', APPLY_AB + '\n' + APPLY + '\n' + PLANT_V4B + ROLLBACK + '\n' + NOT_REFUSED),
    'rollback-3b-first': ('apply all four, then the rollback of 20261209110000: refused while this one is applied (the LOUD byte change)',
                          APPLY_AB + '\n' + APPLY + '\n' + B.ROLLBACK + '\n' + NOT_REFUSED),
}
RB_EXPECT = {'rollback-alone': '_mcp_scope_rank missing', 'rollback-all-conn': 'a connection with ceiling all exists',
             'rollback-v4b-applied': f'{V_B} is applied: roll it back first', 'rollback-3b-first': f'{V} is applied: roll it back first'}
RB_EXPECT_V = {'rollback-3b-first': B.V}

# ------------------------------------------------------------------------------------------------ prebuild (today's code)
# The reviewer's "run before the build" mutations against TODAY's code (20261209100000 + 20261209110000, no V_4a): what is
# red before V_4a exists. NOT RUN (no database offline). Predictions in PREBUILD_PRED.
PREBUILD = head('prebuild', "today's code (no V_4a): the C-CEIL-4 setter expiry without and with the re-arm; the C-OLD-1 / C-RANK-1 question asked of today's _mcp_conn_reads_messages") + (
    rd(A.HELPERS) + APPLY_AB + '\n' + A.FIXTURE + FX_PRE.split('DO $fxpre$')[0] + """CREATE FUNCTION pg_temp.go(k text, td int, ed int) RETURNS void LANGUAGE plpgsql AS $h$
DECLARE a jsonb;
BEGIN
  IF pg_temp.f('RUNOK') IS NULL THEN PERFORM pg_temp.ready(); END IF;
  a := pg_temp.sc(k, 'IA', 'all', td, ed, 1);
  PERFORM pg_temp.fx_check('all ' || k, a ->> 'ok' = 'true', a);
END $h$;
CREATE FUNCTION pg_temp.c4old(p_rearm boolean) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE r text;
BEGIN
  BEGIN
    PERFORM pg_temp.begin_req('R4');
    PERFORM pg_temp.fx_check('view R4', pg_temp.view_as('A', 'R4') ->> 'ok' = 'true', NULL);
    PERFORM pg_temp.go('A', 30, 20);                -- level raised between view and approve
    IF p_rearm THEN UPDATE public.mcp_authorization_requests SET expires_at = now() + interval '10 minutes' WHERE id = pg_temp.tx('R4'); END IF;
    r := pg_temp.ec(pg_temp.approve_as('A', 'R4'));
    RAISE EXCEPTION 'undo-cell';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-cell' THEN r := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 120); END IF;
  END;
  RETURN r;
END $h$;
DO $pb$
DECLARE o jsonb := '{}'::jsonb; c uuid; r jsonb;
BEGIN
  UPDATE public.mcp_settings SET notice_version = 2, connect_requires_cloud = false WHERE id;   -- DIRECT (this call only)
  o := o || jsonb_build_object('ceil4_norearm', pg_temp.c4old(false), 'ceil4_rearm', pg_temp.c4old(true));
  -- C-OLD-1 / C-RANK-1 asked of today's code: a deal-ceiling connection on an account raised to all reads messages, and
  -- nothing answers its level
  PERFORM pg_temp.begin_req('RO');
  PERFORM pg_temp.view_as('A', 'RO');
  PERFORM pg_temp.fx_check('approve RO', pg_temp.ec(pg_temp.approve_as('A', 'RO')) = 'ok', NULL);
  PERFORM pg_temp.fx_check('exchange RO', pg_temp.ec(pg_temp.exchange('RO')) = 'ok', NULL);
  c := pg_temp.conn_of('RO');
  PERFORM pg_temp.go('A', 46, 46);
  o := o || jsonb_build_object('old_reads_messages', public._mcp_conn_reads_messages(c),
                               'old_ceiling', (SELECT x.message_scope_max FROM public.mcp_connections x WHERE x.id = c),
                               'level_function', pg_catalog.to_regprocedure('public._mcp_conn_message_scope(uuid)') IS NOT NULL);
  RAISE EXCEPTION 'S4A_PREBUILD %', o::text;
END
$pb$;
""")
# predicted answer (written before any send): today's approve has no consent check, so with the re-arm the raised account
# is approved ('ok' = C-CEIL-4 RED on today's code) and without it the setter's expiry refuses ('request_invalid' =
# green without the re-arm, MF-3); today's connection reads messages with ceiling 'deal' and no level function exists.
PREBUILD_GATE = ['ceil4_norearm', 'ceil4_rearm']
PREBUILD_PRED = {'ceil4_norearm': 'request_invalid', 'ceil4_rearm': 'ok', 'old_reads_messages': True, 'old_ceiling': 'deal', 'level_function': False}

# ------------------------------------------------------------------------------------------------ two-session pairs
# A committed fixture (tv4a-setup, run in the committing sitting with all four migrations applied): one race owner R
# with Keepr Cloud on at level 'all' 46/46, one OAuth client, request QA viewed and stamped (known nonce), requests QV,
# QV2 pending and unclaimed. mcp_settings.enabled / connect_requires_cloud on for the sitting (prior values kept on the
# race user, restored by tv4a-teardown). Each rolled-back pair: session 1 calls and holds its transaction until it sees a
# backend blocked by it, then holds 3 s more and RAISEs; session 2 waits for session 1's advisory lock, then calls.
RACE = 'fx4271v4a-race'
RACE_EMAIL = f'{RACE}@example.test'
RACE_CLIENT = 'kpr_c_fx4271v4a-race-client0'
RACE_REQ = {'QA': 'fx4271v4a-race-req-qa1', 'QV': 'fx4271v4a-race-req-qv1', 'QV2': 'fx4271v4a-race-req-qv2'}
RACE_RES = 'https://p4263t-fixture.example.test/api/mcp'
# the client id is 28 characters and request ids 22 (20261112170000:76), as gen.py's race fixture
assert len(RACE_CLIENT) == 28 and all(len(v) == 22 for v in RACE_REQ.values()) and len(set(RACE_REQ.values())) == 3
RACE_NONCE = 'fx4271v4a-race-nonce'
RACE_BIND = "sha256(convert_to('fx4271v4a-race-bind', 'UTF8'))"
_RUID = f"(SELECT u.id FROM auth.users u WHERE u.email = '{RACE_EMAIL}')"
TS_SETUP = (head('tv4a-setup', 'two-session setup (needs 20261209100000, 20261209110000, 20261210100000 and this migration COMMITTED): COMMITS the race owner, its '
                 'settings at level all, one OAuth client, three requests; mcp_settings enabled and connect_requires_cloud off for the sitting '
                 '(prior values kept on the race user)', commits=True)
            + rd(A.HELPERS) + A.FIXTURE.split('DO $fx$')[0] + f"""DO $tsfx$
DECLARE r jsonb; u uuid := gen_random_uuid(); o uuid := gen_random_uuid(); cur integer := public._cloud_autosave_current_notice_version();
BEGIN
  IF pg_catalog.to_regprocedure('{regp('_mcp_scope_account')}') IS NULL OR EXISTS (SELECT 1 FROM auth.users WHERE email LIKE '{RACE}%') THEN
    RAISE EXCEPTION 'S4A_TS_REFUSED {V} not applied, or a race owner already exists';
  END IF;
  -- DIRECT (as the kit's BASE): user, organization, membership, plan; the prior MCP settings kept on the user
  SET LOCAL session_replication_role = replica;
  INSERT INTO public.organizations (id, name, slug) VALUES (o, 'Fixture V4a race', '{RACE}');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (o, (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT u, '{RACE_EMAIL}', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}',
         jsonb_build_object('prior_enabled', s.enabled, 'prior_requires_cloud', s.connect_requires_cloud), now(), now()
    FROM public.mcp_settings s WHERE s.id;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (u, '{RACE_EMAIL}', 'email', u::text, 'Fixture V4a race') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (gen_random_uuid(), o, u, 'agent', 'active');
  SET LOCAL session_replication_role = origin;
  PERFORM set_config('fx.O', o::text, true);
  PERFORM set_config('fx.u', u::text, true);
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(A.ASSIGN)}', 'service_role'));
  PERFORM pg_temp.fx_check('assign', r ->> 'state' = 'assigned', r);
  -- DIRECT: Keepr Cloud on; level 'all' 46/46 through the setter's flag (generation stays 0)
  INSERT INTO public.cloud_autosave_settings (user_id, enabled, notice_version, accepted_at, enabled_at) VALUES (u, true, cur, now(), now());
  PERFORM set_config('keepr.scope_setter', 'on', true);
  UPDATE public.cloud_autosave_settings SET message_scope = 'all', scope_text_days = 46, scope_email_days = 46, scope_raised_at = now() WHERE user_id = u;
  PERFORM set_config('keepr.scope_setter', 'off', true);
  -- DIRECT: MCP on for the sitting (restored by the teardown)
  UPDATE public.mcp_settings SET enabled = true, connect_requires_cloud = false WHERE id;
  -- DIRECT: one client; QA viewed by R and stamped (level all 46/46, generation 0, known nonce); QV and QV2 unclaimed
  INSERT INTO public.mcp_oauth_clients (client_id, client_name, redirect_uris, ip_sha256)
  VALUES ('{RACE_CLIENT}', 'Fixture V4a race', ARRAY['{REDIR}'], sha256(convert_to('{RACE}-ip', 'UTF8')));
  INSERT INTO public.mcp_authorization_requests (id, client_id, redirect_uri, code_challenge, resource, scope, browser_binding_sha256, status, claimed_by,
                                                 consent_nonce_sha256, expires_at, message_scope_shown, message_text_days_shown,
                                                 message_email_days_shown, message_scope_generation_shown)
  VALUES ('{RACE_REQ['QA']}', '{RACE_CLIENT}', '{REDIR}', repeat('a', 43), '{RACE_RES}', 'mcp:read', {RACE_BIND}, 'pending', u,
          sha256(convert_to('{RACE_NONCE}', 'UTF8')), now() + interval '6 hours', 'all', 46, 46, 0);
  INSERT INTO public.mcp_authorization_requests (id, client_id, redirect_uri, code_challenge, resource, scope, browser_binding_sha256, status, expires_at)
  SELECT x.id, '{RACE_CLIENT}', '{REDIR}', repeat('a', 43), '{RACE_RES}', 'mcp:read', {RACE_BIND}, 'pending', now() + interval '6 hours'
    FROM (VALUES ('{RACE_REQ['QV']}'), ('{RACE_REQ['QV2']}')) x(id);
  PERFORM pg_temp.fx_check('fixture', (SELECT count(*) FROM public.mcp_authorization_requests WHERE client_id = '{RACE_CLIENT}') = 3, NULL);
END
$tsfx$;
SELECT 'S4A_TS_SETUP done' AS result;
""")
TS_TEARDOWN = (head('tv4a-teardown', 'two-session teardown: COMMITS the removal of the race fixture and restores mcp_settings.enabled and '
                    'connect_requires_cloud to their values before tv4a-setup', commits=True)
               + f"""CREATE TEMP TABLE t_org ON COMMIT DROP AS SELECT o.id FROM public.organizations o WHERE o.slug = '{RACE}';
CREATE TEMP TABLE t_prior ON COMMIT DROP AS SELECT u.raw_user_meta_data AS m FROM auth.users u WHERE u.email = '{RACE_EMAIL}';
UPDATE public.mcp_settings s SET enabled = (SELECT (m ->> 'prior_enabled')::boolean FROM t_prior),
                                 connect_requires_cloud = (SELECT (m ->> 'prior_requires_cloud')::boolean FROM t_prior)
 WHERE s.id AND EXISTS (SELECT 1 FROM t_prior);
DELETE FROM public.mcp_authorization_requests WHERE client_id = '{RACE_CLIENT}';
DELETE FROM public.mcp_connections WHERE client_id = '{RACE_CLIENT}';
DELETE FROM public.organizations WHERE id IN (SELECT id FROM t_org);
DELETE FROM auth.users WHERE email = '{RACE_EMAIL}';
DELETE FROM public.users WHERE email = '{RACE_EMAIL}';
DELETE FROM public.billing_change_log WHERE organization_id IN (SELECT id FROM t_org);
DELETE FROM public.mcp_oauth_clients WHERE client_id = '{RACE_CLIENT}';
SELECT 'S4A_TS_TEARDOWN ' || jsonb_build_object(
  'users', (SELECT count(*) FROM auth.users WHERE email = '{RACE_EMAIL}'),
  'clients', (SELECT count(*) FROM public.mcp_oauth_clients WHERE client_id = '{RACE_CLIENT}'),
  'requests', (SELECT count(*) FROM public.mcp_authorization_requests WHERE client_id = '{RACE_CLIENT}'),
  'prior_enabled', (SELECT (m ->> 'prior_enabled')::boolean FROM t_prior), 'enabled', (SELECT s.enabled FROM public.mcp_settings s WHERE s.id),
  'prior_requires_cloud', (SELECT (m ->> 'prior_requires_cloud')::boolean FROM t_prior),
  'requires_cloud', (SELECT s.connect_requires_cloud FROM public.mcp_settings s WHERE s.id))::text AS result;
""")
_CODE = "'\\x' || encode(sha256(convert_to('fx4271v4a-race-code-' || clock_timestamp()::text, 'UTF8')), 'hex')"
TS_CALL = {
    'approve': f"format('SELECT public.mcp_authorize_approve(%L, %L::bytea, %L, %L::bytea)', '{RACE_REQ['QA']}', '\\x' || encode({RACE_BIND}, 'hex'), '{RACE_NONCE}', {_CODE})",
    'view': f"format('SELECT public.mcp_authorize_view(%L, %L::bytea)', '{RACE_REQ['QV']}', '\\x' || encode({RACE_BIND}, 'hex'))",
    'view2': f"format('SELECT public.mcp_authorize_view(%L, %L::bytea)', '{RACE_REQ['QV2']}', '\\x' || encode({RACE_BIND}, 'hex'))",
    'lower': "format('SELECT to_jsonb(public.set_my_cloud_message_scope(%L::uuid, NULL::uuid, %L, NULL::integer, NULL::integer, NULL::integer))', v_uid, 'deal')",
    'off': "format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, NULL::uuid))', v_uid)",
}
# name -> (session 1 call, session 2 call, expectation, session 1 commits)
# 'wait': session 2 (setter / turn-off, no lock_timeout of its own) waits >= 900 ms on the settings row, then succeeds, never 40P01
# 'busy': session 2 (view / approve) waits on the settings row for its own 1000 ms and answers 'busy', never 40P01
# 'stamp': session 1 commits a lower while session 2's view waits; the view stamps the generation and level after the lower
TS_PAIRS = {
    'app-vs-set': ('approve', 'lower', 'wait', False),
    'set-vs-app': ('lower', 'approve', 'busy', False),
    'view-vs-set': ('view', 'lower', 'wait', False),
    'set-vs-view': ('lower', 'view', 'busy', False),
    'app-vs-off': ('approve', 'off', 'wait', False),
    'off-vs-app': ('off', 'approve', 'busy', False),
    # CR-1: session 1 holds the REQUEST row by hand (not the settings row); approve's 1 s limit must not reach it
    'req-held-vs-app': ('hold_qa', 'approve', 'wait', False),
    'req-held-vs-app-restore_removed': ('hold_qa', 'approve', 'raw55P03', False),
    'set-view-commit': ('lower', 'view2', 'stamp', True),
}
# a pair whose session 2 first replaces a function by a mutant (in its own transaction, rolled back with it)
PAIR_MUTANT = {'req-held-vs-app-restore_removed': ('mcp_authorize_approve',
               [("    PERFORM set_config('lock_timeout', v_lt, true);                                              /*LOCK:restore*/\n", '')],
               'the restore removed: the 1 s limit reaches the request row')}
# 'raw55P03': the mutant is caught when session 2 fails with 55P03 after about 1 s (outside the busy handler)


def pair_mutant_block(name):
    fn, edits, what = PAIR_MUTANT[name]
    st = STMT[fn]
    for a, b in edits:
        once(st, a, f'pair mutant {name}')
        st = st.replace(a, b)
    return (f"-- PAIR MUTANT: {what}. Replaced in this session's transaction only (rolled back with it).\n" + st + f"""
DO $mut$
BEGIN
  IF (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('{regp(fn)}')) IS DISTINCT FROM '{md5(body_of(st))}' THEN
    RAISE EXCEPTION 'MUTANT {name} NOT APPLIED';
  END IF;
END
$mut$;
""")


def ts_session(name, which):
    c1, c2, expect, commits = TS_PAIRS[name]
    call = TS_CALL.get(c1 if which == 1 else c2)
    k1 = 4271400 + 2 * list(TS_PAIRS).index(name)
    if which == 1:
        hold = '0.3' if commits else '3.0'
        end = (f"""  PERFORM set_config('fx.c1', jsonb_build_object('pair', '{name}', 'answer_ok', a ->> 'ok' = 'true' OR a ->> 'success' = 'true',
                                                 'seen_blocked', other IS NOT NULL, 'gen', (SELECT s.scope_generation FROM public.cloud_autosave_settings s WHERE s.user_id = v_uid))::text, true);""" if commits else
               f"""  RAISE EXCEPTION 'S4A_TS_S1 %', jsonb_build_object('pair', '{name}', 'answer_ok', a ->> 'ok' = 'true' OR a ->> 'success' = 'true',
                                                    'seen_blocked', other IS NOT NULL, 'held_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int)::text;""")
        first = (f"  PERFORM 1 FROM public.mcp_authorization_requests r WHERE r.id = '{RACE_REQ['QA']}' FOR UPDATE;   -- the request row held by hand\n"
                 "  a := '{\"ok\": true}'::jsonb;" if c1 == 'hold_qa' else f"  a := pg_temp.j(pg_temp.call_as(v_uid, {call}, 'authenticated'));")
        body_ = f"""{first}
  PERFORM pg_advisory_xact_lock({k1});
  t0 := clock_timestamp();
  LOOP
    SELECT x.pid INTO other FROM pg_catalog.pg_stat_activity x WHERE pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(x.pid)) LIMIT 1;
    EXIT WHEN other IS NOT NULL OR clock_timestamp() - t0 > interval '15 seconds';
    PERFORM pg_sleep(0.05);
  END LOOP;
  IF other IS NOT NULL THEN PERFORM pg_sleep({hold}); END IF;
{end}"""
    else:
        body_ = f"""  t0 := clock_timestamp();
  LOOP
    EXIT WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k1} AND l.granted AND l.pid <> pg_backend_pid())
           OR clock_timestamp() - t0 > interval '15 seconds';
    PERFORM pg_sleep(0.05);
  END LOOP;
  seen := EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k1} AND l.granted AND l.pid <> pg_backend_pid());
  t0 := clock_timestamp();
  SET LOCAL lock_timeout = '20s';
  a := pg_temp.j(pg_temp.call_as(v_uid, {call}, 'authenticated'));
  RAISE EXCEPTION 'S4A_TS_S2 %', jsonb_build_object('pair', '{name}', 'saw_session1', seen, 'waited_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int,
      'answer_ok', a ->> 'ok' = 'true' OR a ->> 'success' = 'true', 'error', coalesce(a ->> 'error', CASE WHEN a::text LIKE '"ERR %' THEN left(a #>> '{{}}', 9) END),
      'stamp_gen', (SELECT r.message_scope_generation_shown FROM public.mcp_authorization_requests r WHERE r.id = '{RACE_REQ['QV2']}'),
      'stamp_scope', (SELECT r.message_scope_shown FROM public.mcp_authorization_requests r WHERE r.id = '{RACE_REQ['QV2']}'))::text;"""
    txt = (head(f'tv4a-{name}-s{which}', f'two-session pair {name}, session {which} ' + ('(COMMITS)' if commits and which == 1 else '(rolled back)'),
                commits=commits and which == 1)
           + rd(A.HELPERS) + (pair_mutant_block(name) if which == 2 and name in PAIR_MUTANT else '') + f"""DO $ts$
DECLARE v_uid uuid := {_RUID}; a jsonb; t0 timestamptz; other int; seen boolean;
BEGIN
  IF v_uid IS NULL OR current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'S4A_TS_REFUSED fixture owner missing or not READ COMMITTED';
  END IF;
{body_}
END
$ts$;
""")
    if commits and which == 1:
        txt += "SELECT 'S4A_TS_C1 ' || current_setting('fx.c1') AS result;\n"
    return txt


TS_FILES = {'two-session/tv4a-setup.sql': TS_SETUP, 'two-session/tv4a-teardown.sql': TS_TEARDOWN}
for _p in TS_PAIRS:
    for _w in (1, 2):
        TS_FILES[f'two-session/tv4a-{_p}-s{_w}.sql'] = ts_session(_p, _w)


def cpair(name, s1_raw, s2_raw):
    c1, c2, expect, commits = TS_PAIRS[name]
    if commits:
        last = A.success_last_line(s1_raw)
        if last is None or not last.startswith('S4A_TS_C1 {'):
            st, text = A.message_of(s1_raw)
            return False, (f'NO RESULT pair {name}: session 1 did not commit ({st} {str(text)[:160]})' if st else f'NOT OK pair {name}: session 1 answer unreadable')
        try:
            a = json.loads(last[len('S4A_TS_C1 '):])
        except ValueError:
            return False, f'NOT OK pair {name}: session 1 answer is not complete JSON'
        rest = [(s2_raw, 'S4A_TS_S2 ')]
    else:
        rest = [(s1_raw, 'S4A_TS_S1 '), (s2_raw, 'S4A_TS_S2 ')]
    out = []
    for raw, mk in rest:
        st, text = A.message_of(raw)
        if st is None:
            return False, f'NOT OK pair {name}: {mk.strip()} {text}'
        if st != 'P0001' or not text.startswith(mk + '{'):
            return False, f'NO RESULT pair {name}: {mk.strip()} answered {st} {text[:160]}'
        try:
            out.append(json.loads(text[len(mk):]))
        except ValueError:
            return False, f'NO RESULT pair {name}: {mk.strip()} answer is not complete JSON'
    if commits:
        b = out[0]
    else:
        a, b = out
    if a.get('pair') != name or b.get('pair') != name:
        return False, f'NOT OK pair {name}: answers of another pair'
    if not a.get('answer_ok'):
        return False, f'NOT OK pair {name}: session 1 call refused ({a})'
    if not b.get('saw_session1'):
        return False, f'NO RESULT pair {name}: session 2 never saw session 1 ({b})'
    w = b.get('waited_ms')
    if not isinstance(w, int) or b.get('error') == '40P01' or 'ERR 40P01' in str(b.get('error')) or (expect != 'raw55P03' and 'ERR 55P03' in str(b.get('error'))):
        return False, f'NOT OK pair {name}: deadlock or no timing ({b})'
    if expect == 'wait' and not (a.get('seen_blocked') and w >= 900 and b.get('answer_ok')):
        return False, f'NOT OK pair {name}: session 2 did not wait on session 1, or failed ({a}, {b})'
    if expect == 'busy' and not (a.get('seen_blocked') and 900 <= w < 2500 and b.get('error') == 'busy' and not b.get('answer_ok')):
        return False, f'NOT OK pair {name}: session 2 did not answer busy after its own 1 s wait ({a}, {b})'
    if expect == 'raw55P03' and not (a.get('seen_blocked') and 900 <= w < 2500 and not b.get('answer_ok') and str(b.get('error')).startswith('ERR 55P03')):
        return False, f'NOT OK pair {name}: NOT PROVEN caught (the mutant did not fail with 55P03 after about 1 s) ({a}, {b})'
    if expect == 'stamp' and not (a.get('seen_blocked') and b.get('answer_ok') and isinstance(a.get('gen'), int)
                                  and b.get('stamp_gen') == a.get('gen') and b.get('stamp_scope') == 'deal' and w >= 200):
        return False, f'NOT OK pair {name}: the view did not stamp the generation committed by session 1 ({a}, {b})'
    return True, f'OK pair {name}: waited {w} ms'


# ------------------------------------------------------------------------------------------------ reporter
def controls_payload(raw):
    st, text = A.message_of(raw)
    if st is None:
        return None, text
    if st != 'P0001' or not text.startswith('S4A_CONTROLS {'):
        return None, f'{st} {text[:200]}'
    try:
        return json.loads(text[len('S4A_CONTROLS '):]), None
    except ValueError:
        return None, 'answer is not complete JSON'


def red(units):
    return sorted(k for k, v in units.items() if v != 'PASS')


R0_KEYS = ['bodies', 'ceiling_all', 'columns', 'fixture_users', 'ledger', 'list_messages_rows', 'switches']


def report(raw, stage, fix_raw=None):
    """-> (ok, line)"""
    if stage.startswith('controls-'):
        mode = stage[len('controls-'):]
        p, why = controls_payload(raw)
        if p is None:
            return False, f'NOT OK {stage}: {why}'
        if p.get('mode') != mode or p.get('build') != BUILD:
            return False, f'NOT OK {stage}: an answer of another stage or generation ({p.get("mode")}, {p.get("build")})'
        units = p.get('units') or {}
        if sorted(units) != sorted(UNIT_NAMES):
            return False, f'NOT OK {stage}: units missing {sorted(set(UNIT_NAMES) - set(units))}'
        if mode == 'fix':
            r = red(units)
            return (not r), (f'OK {stage}: {len(units)} units PASS' if not r else f'NOT OK {stage}: red {r}')
        if fix_raw is None:
            return False, f'NOT OK {stage}: a mutant is read only against a passing controls-fix answer'
        fp, why = controls_payload(fix_raw)
        if fp is None or fp.get('mode') != 'fix' or fp.get('build') != BUILD:
            return False, f'NOT OK {stage}: the controls-fix answer given is not readable as this generation ({why})'
        if red(fp.get('units') or {}):
            return False, f'NOT OK {stage}: the controls-fix answer given does not pass (red {red(fp["units"])})'
        catching = red(units)
        want = MUTANTS[mode][3]
        if not catching:
            return False, f'NOT OK {stage}: NOT PROVEN caught (no unit red)'
        if not set(want) <= set(catching):
            return False, f'NOT OK {stage}: predicted {want}, red {catching}'
        return True, f'OK {stage}: mutant caught by {catching}'
    if stage in ('tv4a-setup', 'tv4a-teardown'):
        last = A.success_last_line(raw)
        if last is None:
            st, text = A.message_of(raw)
            return False, f'NOT OK {stage}: not a committed answer ({st} {str(text)[:200]})'
        if stage == 'tv4a-setup':
            ok = last == 'S4A_TS_SETUP done'
            return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: last row {last[:200]}')
        if not last.startswith('S4A_TS_TEARDOWN {'):
            return False, f'NOT OK {stage}: last row {last[:200]}'
        try:
            d = json.loads(last[len('S4A_TS_TEARDOWN '):])
        except ValueError:
            return False, f'NOT OK {stage}: last row is not complete JSON'
        ok = (d.get('users') == 0 and d.get('clients') == 0 and d.get('requests') == 0 and isinstance(d.get('prior_enabled'), bool)
              and isinstance(d.get('prior_requires_cloud'), bool) and d.get('enabled') == d.get('prior_enabled')
              and d.get('requires_cloud') == d.get('prior_requires_cloud'))
        return ok, (f'OK {stage}: {d}' if ok else f'NOT OK {stage}: {d}')
    st, text = A.message_of(raw)
    if st is None:
        return False, f'NOT OK {stage}: {text}'
    if stage == 'r0':
        if st != 'P0001' or not text.startswith('S4A_R0 {'):
            return False, f'NOT OK r0: {st} {text[:200]}'
        try:
            d = json.loads(text[len('S4A_R0 '):])
        except ValueError:
            return False, 'NOT OK r0: answer is not complete JSON'
        ok = sorted(d) == R0_KEYS and isinstance(d['switches'], dict) and isinstance(d['list_messages_rows'], int) and isinstance(d['ceiling_all'], int)
        return ok, (f'OK r0: {text[7:300]}' if ok else f'NOT OK r0: keys {sorted(d)}')
    if stage == 'prebuild':
        if st != 'P0001' or not text.startswith('S4A_PREBUILD {'):
            return False, f'NOT OK prebuild: {st} {text[:200]}'
        try:
            d = json.loads(text[len('S4A_PREBUILD '):])
        except ValueError:
            return False, 'NOT OK prebuild: answer is not complete JSON'
        # CR-2: the two C-CEIL-4 rows GATE part A (they are the only proof that the re-arm lets the CEIL4 units fail);
        # the C-OLD-1 rows are a record of today's code
        gate = {k: d.get(k) for k in PREBUILD_GATE}
        if gate != {k: PREBUILD_PRED[k] for k in PREBUILD_GATE}:
            return False, f'NOT OK prebuild: STOP PART A (CEIL4 gate): predicted {[PREBUILD_PRED[k] for k in PREBUILD_GATE]}, answered {gate}'
        rec = {k: v for k, v in d.items() if k not in PREBUILD_GATE}
        want = {k: v for k, v in PREBUILD_PRED.items() if k not in PREBUILD_GATE}
        return True, (f'OK prebuild: gate passed; record as predicted {rec}' if rec == want else
                      f'OK prebuild: gate passed; RECORD differs from the prediction (not a stop): predicted {want}, answered {rec}')
    if stage.startswith('c6-'):
        v = stage[3:]
        if v == 'clean':
            ok = st == 'P0001' and text.startswith('S4A_C6 clean applied')
        else:
            ok = st == 'P0001' and C6_EXPECT[v] in text and not text.startswith('S4A_C6')
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st} {text[:240]}')
    if stage in ('rollback', 'rollback-order'):
        if st != 'P0001' or not text.startswith('S4A_ROLLBACK {'):
            return False, f'NOT OK {stage}: {st} {text[:240]}'
        r = json.loads(text[len('S4A_ROLLBACK '):])
        # 'rollback' undoes this migration only (4268 stays applied); 'rollback-order' then undoes 4268, 20261209110000 and
        # 20261209100000, so the claim is back at the body 4268 replaced
        ledger = ['20261209100000', '20261209110000', '20261210100000'] if stage == 'rollback' else None
        want = {n: OLD_MD5[FN[n][0]] for n in FN if FN[n][0] in OLD}
        if stage == 'rollback-order':
            want['ai_app_notice_claim'] = CLAIM_BEFORE_4268
        ok = (all(r.get(n) == w for n, w in want.items()) and r.get('new') == 0 and r.get('columns') is False
              and r.get('v3b') is (stage == 'rollback') and r.get('ledger') == ledger)
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {r}')
    if stage in RB_EXPECT:
        v = RB_EXPECT_V.get(stage, V)
        ok = st == 'P0001' and f'ROLLBACK {v} REFUSED, nothing changed' in text and RB_EXPECT[stage] in text
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st} {text[:240]}')
    return False, f'NOT OK {stage}: unknown stage'


# ------------------------------------------------------------------------------------------------ outputs
def readme():
    return f"""# V_4a "message consent" — harness (generated by gen4a.py; do not hand-edit)

Version {V} (claimed; the placeholder {V_PLACEHOLDER} is retired). It replaces `ai_app_notice_claim` as BACKLOG-4268's
20261210100000 left it (body md5 {NOTICE_CLAIM_PIN}), keeping 4268's retry policy; its rollback puts that body back.
Every stage applies 20261209100000, 20261209110000, 20261210100000 (4268) and this migration in that order; the rollback
stages undo them in reverse. `gen4a.py check --release` is green.

Read every answer with `python3 gen4a.py report <answer> <stage> [<controls-fix answer>]` and every pair with
`python3 gen4a.py cpair <name> <s1 answer> <s2 answer>`.

| Stage | Commits | What |
|---|---|---|
| `harness-v4a-r0` | no | catalogue first: bodies, ledger, new columns, switch row, fixture users, `list_messages` log rows, ceiling-all connections |
| `harness-v4a-prebuild` | no | today's code: the C-CEIL-4 and C-OLD-1 questions before V_4a exists |
| `harness-v4a-c6-*` | no | the migration's own checks, each broken once ({len(C6_VARIANTS)} stages) |
| `harness-v4a-controls-fix` | no | {len(UNIT_NAMES)} units |
| `harness-v4a-controls-<mutant>` | no | {len(MUTANTS)} mutants, each read against the fix answer |
| `harness-v4a-rollback*` | no | {len(RB_STAGES)} rollback stages |
| `two-session/tv4a-setup`, `tv4a-teardown` | YES | the race fixture |
| `two-session/tv4a-<pair>-s1/s2` | `set-view-commit-s1` only | {len(TS_PAIRS)} pairs |

After a connection with ceiling 'all' exists, V_4a is rolled forward, not back (its rollback refuses).
"""


OUTS = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/harness-v4a-r0.sql': R0,
        f'{REL}/harness-v4a-prebuild.sql': PREBUILD}
for _m in ['fix'] + list(MUTANTS):
    OUTS[f'{REL}/harness-v4a-controls-{_m}.sql'] = controls(_m)
for _v in C6_VARIANTS:
    OUTS[f'{REL}/harness-v4a-c6-{_v}.sql'] = c6(_v)
for _k, (_w, _t) in RB_STAGES.items():
    OUTS[f'{REL}/harness-v4a-{_k}.sql'] = head(_k, _w) + _t
for _p, _t in TS_FILES.items():
    OUTS[f'{REL}/{_p}'] = _t
OUTS[f'{REL}/README-v4a.md'] = readme()
COMMITTING = ['two-session/tv4a-setup.sql', 'two-session/tv4a-teardown.sql'] + [f'two-session/tv4a-{n}-s1.sql' for n, v in TS_PAIRS.items() if v[3]]
V4A_FILE = re.compile(r'/(harness-v4a-[^/]*|apply-' + V + r'|rollback-' + V + r'|two-session/tv4a-[^/]*)\.sql$')
assert A.V4A_FILE.pattern == V4A_FILE.pattern, 'gen.py excludes the files of another version: re-stamp gen.py V4A_FILE'

# Lock order (settled): in view and approve, the bounded lock_timeout, then the settings row FOR SHARE, then the request
# row. The setter and the turn-off (gen.py's ORDER_RULES) take the settings row first too.
ORDER_RULES = [
    (fn, lead, followers) for fn in ('mcp_authorize_view', 'mcp_authorize_approve') for lead, followers in (
        ("SET LOCAL lock_timeout = '1000ms';", ['FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR SHARE;']),
        ('FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR SHARE;', ['UPDATE public.mcp_authorization_requests r']))
] + [('mcp_authorize_approve', 'UPDATE public.mcp_authorization_requests r', ['DELETE FROM public.mcp_connections c', 'INSERT INTO public.mcp_connections'])]


SAVE_LINE = "v_lt := current_setting('lock_timeout');"
RESTORE_LINE = "PERFORM set_config('lock_timeout', v_lt, true);"


def order_problems(mig):
    bad = []
    for fn in ('mcp_authorize_view', 'mcp_authorize_approve'):
        a = mig.find(f'CREATE OR REPLACE FUNCTION public.{fn}(')
        if a < 0:
            continue
        o = mig.index('AS $fn$', a)
        b = mig[o:mig.index('$fn$;', o + 7)]
        lock = b.find('FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR SHARE;')
        handler = b.find('EXCEPTION WHEN lock_not_available THEN')
        req = b.find('UPDATE public.mcp_authorization_requests r')
        # CR-1: the caller's lock_timeout saved before the 1 s limit and put back after the lock and in the handler,
        # both before the request row is touched
        sv, lt = b.find(SAVE_LINE), b.find("SET LOCAL lock_timeout = '1000ms';")
        r1 = b.find(RESTORE_LINE, lock)
        r2 = b.find(RESTORE_LINE, handler)
        if not (0 <= sv < lt < lock < r1 < handler < r2 < req) or b.count(RESTORE_LINE) != 2:
            bad.append(f'order: in {fn}, lock_timeout not saved before the 1 s limit and restored after the settings lock and in the handler')
        # SF-1: nothing names the request table before the settings lock except the %ROWTYPE declaration
        before = b[:lock].replace('public.mcp_authorization_requests%ROWTYPE', '') if lock >= 0 else b
        if 'mcp_authorization_requests' in before:
            bad.append(f'order: in {fn}, the request table is named before the settings lock')
    for fn, lead, followers in ORDER_RULES:
        a = mig.find(f'CREATE OR REPLACE FUNCTION public.{fn}(')
        if a < 0:
            bad.append(f'order: {fn} missing')
            continue
        o = mig.index('AS $fn$', a)
        b = mig[o:mig.index('$fn$;', o + 7)]
        i = b.find(lead)
        for f in followers:
            j = b.find(f)
            if i < 0 or j < 0 or j < i:
                bad.append(f'order: in {fn}, {lead[:40]} before {f[:40]} ({i}, {j})')
    return bad


# CN-1 / CN-2: 4268's claim body (its retry policy) as its own post-check pins it
_4268 = rd(NOTICE_CLAIM_SRC)
# the claim body 4268 replaced (its pre-check pin): what 'rollback-order' reads after 4268's rollback
CLAIM_BEFORE_4268 = re.search(r"\('public\.ai_app_notice_claim\(integer\)', '([0-9a-f]{32})'\)", _4268[:_4268.index('$pre4268$;')]).group(1)
CLAIM_4268_POST_MD5 = re.search(r"\('ai_app_notice_claim body', .*? IS NOT DISTINCT FROM '([0-9a-f]{32})'\)", _4268).group(1)
CLAIM_EDIT_ANCHORS = [a for a, _b in CLAIM_EDITS]
# every line of 4268's claim body that no CLAIM_EDITS anchor rewrites (the retry policy among them)
CLAIM_KEEP_LINES = [ln for ln in body_of(OLD[CLAIM_SIG]).split('\n') if ln.strip() and not any(ln in a for a in CLAIM_EDIT_ANCHORS)]
assert sum('next_attempt_at' in ln for ln in CLAIM_KEEP_LINES) == 2, 'positive control: 4268 retry lines found in the source'


def stmt_in(text, sig_head):
    a = text.index(sig_head)
    o = text.index('AS $fn$', a)
    return text[a:text.index('$fn$;', o + 7) + 5]



# ERRCODE rule (BACKLOG-4271 review: CALLER1 expected `ERR P0001 Unauthorized%` while ai_app_notice_claim raised
# 'Unauthorized' USING ERRCODE '42501'). For each unit expectation `<var> LIKE 'ERR <SQLSTATE> <text>%'` in a generated
# call, the RAISEs of the generated migration whose message starts with <text> are read; when exactly one exists and it
# sits in a public function this migration defines that <var>'s assignment calls, its SQLSTATE (USING ERRCODE, else
# P0001) must be <SQLSTATE>. An expectation with no message text (`LIKE 'ERR 42501%'`: a grant refusal, no RAISE), or
# whose text matches no RAISE or more than one, or whose assignment calls none of the migration's functions, is not
# covered: errcode_coverage() lists it. It reads text: a message assembled at run time (format, ||) is not seen.
_ERRNAMES = {'insufficient_privilege': '42501', 'raise_exception': 'P0001', 'invalid_parameter_value': '22023',
             'check_violation': '23514', 'unique_violation': '23505', 'not_null_violation': '23502'}
_EXPECT_ERR = re.compile(r"\b(\w+) LIKE 'ERR ([0-9A-Z]{5})(?: ([^%']+))?%'")
_RAISE = re.compile(r"(?is)RAISE\s+EXCEPTION\s+(?:'((?:[^']|'')*)'[^;]*?|USING\s+[^;]*?)(?:;)")


def migration_raises(mig):
    """[(function or None, message, sqlstate)] of every RAISE EXCEPTION in the migration text"""
    t = re.sub(r'--[^\n]*', ' ', mig)
    fns = [(m.start(), m.group(1)) for m in re.finditer(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', t)]
    ends = [m.start() for m in re.finditer(r'\$fn\$;', t)]
    out = []
    for m in _RAISE.finditer(t):
        st = m.group(0)
        msg = m.group(1)
        if msg is None:
            mm = re.search(r"(?i)MESSAGE\s*=\s*'((?:[^']|'')*)'", st)
            msg = mm.group(1) if mm else None
        ec = re.search(r"(?i)ERRCODE\s*=\s*'([^']+)'", st)
        code = (_ERRNAMES.get(ec.group(1).lower(), ec.group(1)) if ec else 'P0001').upper()
        fn = None
        for a, name in fns:
            e = next((x for x in ends if x > a), len(t))
            if a < m.start() < e:
                fn = name
        out.append((fn, msg, code))
    return out


def errcode_check(outs):
    """(problems, covered, not_covered) of the ERRCODE rule over every generated call"""
    raises = migration_raises(outs[MIG])
    defined = {f for f, _, _ in raises if f} | set(re.findall(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', outs[MIG]))
    bad, cov, notcov = [], set(), set()
    for p, t in sorted(outs.items()):
        if '/harness-v4a-' not in p:
            continue
        for m in _EXPECT_ERR.finditer(t):
            var, code, text = m.groups()
            a = list(re.finditer(r'\b' + var + r' := ([^;]*);', t[:m.start()]))
            called = set(re.findall(r'public\.(\w+)\(', a[-1].group(1))) & defined if a else set()
            key = f"{var} LIKE 'ERR {code}{' ' + text if text else ''}%' ({', '.join(sorted(called)) or 'no migration function'})"
            if not text:
                notcov.add(key + ': no message text')
                continue
            hits = [r for r in raises if r[1] is not None and r[1].startswith(text)]
            if len(hits) != 1:
                notcov.add(key + f': message matches {len(hits)} RAISEs')
                continue
            fn, msg, rcode = hits[0]
            if fn not in called:
                notcov.add(key + f': the RAISE is in {fn}, not a function the assignment calls')
                continue
            cov.add(key)
            if rcode != code:
                bad.append(f"ERRCODE: {p[len(REL) + 1:]}: {var} expects ERR {code} {text}% but {fn} raises '{msg}' with {rcode}")
    return sorted(set(bad)), sorted(cov), sorted(notcov)


def static_problems(outs):
    bad = order_problems(outs[MIG])
    mig = outs[MIG]
    bad += errcode_check(outs)[0]
    _ch = 'CREATE OR REPLACE FUNCTION public.ai_app_notice_claim('
    # CN-1: the migration's claim body keeps every line of 4268's body that the CLAIM_EDITS do not rewrite
    _mc = body_of(stmt_in(mig, _ch))
    _lost = [ln.strip()[:60] for ln in CLAIM_KEEP_LINES if ln not in _mc]
    if _lost:
        bad.append(f"CN-1: the migration's ai_app_notice_claim drops 4268's lines {_lost[:3]}")
    # CN-1: the pre-check pins the claim at 4268's post-check value
    if CLAIM_4268_POST_MD5 not in mig[:mig.index("RAISE EXCEPTION 'BACKLOG-4271 S3-B")]:
        bad.append(f'CN-1: the pre-check does not pin ai_app_notice_claim at {CLAIM_4268_POST_MD5}')
    # CN-2: the rollback puts back 4268's claim body (md5 as 4268's post-check pins it) and its post-check pins that
    _rb = outs[f'{REL}/rollback-{V}.sql']
    if md5(body_of(stmt_in(_rb, _ch))) != CLAIM_4268_POST_MD5:
        bad.append(f'CN-2: the rollback restores an ai_app_notice_claim body that is not {CLAIM_4268_POST_MD5}')
    if f"to_regprocedure('{CLAIM_SIG}')) IS NOT DISTINCT FROM '{CLAIM_4268_POST_MD5}'" not in _rb:
        bad.append(f'CN-2: the rollback post-check does not pin ai_app_notice_claim at {CLAIM_4268_POST_MD5}')
    # CN-3: no generated file carries the retired version in its name
    for p in outs:
        if V_PLACEHOLDER in os.path.basename(p):
            bad.append(f'CN-3: {p} carries the retired version {V_PLACEHOLDER}')
    # CN-4: the migration never writes the approval-page version (4284's template gate reads it: a v2 connection stays
    # refused); approve copies mcp_settings.notice_version exactly as before
    if re.search(r'(?i)\bnotice_version\s*=[^=]', re.sub(r'--[^\n]*', '', mig)):
        bad.append('CN-4: the migration assigns notice_version')
    _ap = stmt_in(mig, 'CREATE OR REPLACE FUNCTION public.mcp_authorize_approve(')
    if _ap.count('s.notice_version') != OLD[APPROVE_SIG].count('s.notice_version') or 's.notice_version' not in _ap:
        bad.append('CN-4: approve no longer copies mcp_settings.notice_version unchanged')
    for w in ('CONCURRENTLY', 'VACUUM', 'ADD VALUE', 'COMMIT;', 'statement_timeout'):
        if w in mig:
            bad.append(f'migration contains {w}')
    # nothing names a column of this migration before the pre-check's catalogue refusal
    pre = mig[:mig.index("RAISE EXCEPTION 'BACKLOG-4271 S3-B")]
    for _t, c, _ty in NEW_COLS:
        if re.search(r'\b[a-z]\.' + c + r'\b', pre):
            bad.append(f'pre-check names {c} as a column')
    rb = outs[f'{REL}/rollback-{V}.sql']
    first = rb.index("RAISE EXCEPTION 'ROLLBACK")
    for _t, c, _ty in NEW_COLS:
        if re.search(r'\b[a-z]\.' + c + r'\b', rb[:first]):
            bad.append(f'rollback names {c} before it refuses on bodies')
    if not all(OLD[s] in rb for s in OLD):
        bad.append('rollback does not restore every replaced statement byte for byte')
    for p, t in outs.items():
        if not p.endswith('.sql') or p == MIG or p.endswith(f'apply-{V}.sql') or p.endswith(f'rollback-{V}.sql'):
            continue
        rel = p[len(REL) + 1:]
        if 'TEST DATABASE ONLY' not in t or 'DRY-RUN DATABASE ONLY' not in t or t.count('/*REFUSE:hosted*/') != 1:
            bad.append(f'{rel}: guard missing')
        commits = rel in COMMITTING
        if commits != ('ONE call that COMMITS' in t):
            bad.append(f'{rel}: commit declaration wrong')
        last_do = t[t.rindex('\nDO $'):] if '\nDO $' in t else ''
        if not commits and ("RAISE EXCEPTION 'S4A_" not in last_do or not t.rstrip().endswith('$;')):
            bad.append(f'{rel}: does not end in its RAISE')
        if commits and "RAISE EXCEPTION 'S4A_" in t[-300:]:
            bad.append(f'{rel}: a committing file ends in a RAISE')
        if re.search(r'(?im)^\s*(COMMIT|ROLLBACK|BEGIN\s*;|SAVEPOINT)\b', t):
            bad.append(f'{rel}: transaction control')
        if re.search(r'@(?!example\.test)[a-z0-9-]+\.[a-z]', t):
            bad.append(f'{rel}: an address that is not @example.test')
        # a bytea literal written '\\x...' (two backslashes) is the escape format, not hex: a wrong binding or code
        if "'" + chr(92) * 2 + "x" in t:
            bad.append(f'{rel}: a doubled backslash before x in a bytea literal')
        if re.search(r"mcp_authorization_requests r WHERE r\.id = pg_temp\.f\(|'request_id'\)::uuid", t):
            bad.append(f'{rel}: a request id typed as uuid')
        # a stage that applies this migration after the fixture must create the post-migration helpers after it
        if 'harness-v4a-controls-' in rel and not (0 <= t.find(FX_PRE) < t.find(MIGRATION) < t.find(FX4A)):
            bad.append(f'{rel}: the old-path fixture, the migration and its fixture are not in that order')
    return bad


# REAL answer envelope: PR-1's saved controls-fix answer (gen.py's REAL_S3A), first line only: the sender's error shape
def selftest(green_ok=False):
    bad = []
    tmpl = A.REAL_S3A['f01-controls-fix'].splitlines()[0]
    msg = json.loads(tmpl)['message']
    pre, rest = msg.split('P0001: ', 1)
    ctx = rest[rest.index('\nCONTEXT:'):] if '\nCONTEXT:' in rest else ''
    env = lambda text, st='P0001': json.dumps({'message': pre + st + ': ' + text + ctx}) + '\n'
    ctl = lambda mode, units: env('S4A_CONTROLS ' + json.dumps({'mode': mode, 'build': BUILD, 'units': units}))
    allpass = {u: 'PASS' for u in UNIT_NAMES}
    cases = []
    fix = ctl('fix', allpass)
    cases.append(('fix all PASS', report(fix, 'controls-fix')[0], True))
    cases.append(('fix one red', report(ctl('fix', {**allpass, 'CEIL3_stamp': 'FAIL: x'}), 'controls-fix')[0], False))
    cases.append(('fix one ERROR', report(ctl('fix', {**allpass, 'CLAIM1': 'ERROR 42703 x'}), 'controls-fix')[0], False))
    cases.append(('fix of another generation', report(env('S4A_CONTROLS ' + json.dumps({'mode': 'fix', 'build': 'x', 'units': allpass})), 'controls-fix')[0], False))
    cases.append(('fix with a unit missing', report(ctl('fix', {u: 'PASS' for u in UNIT_NAMES[1:]}), 'controls-fix')[0], False))
    cases.append(('fix: a success answer (committed)', report('[{"line": "ok|"}]\nkt-sql: HTTP 200\n', 'controls-fix')[0], False))
    cases.append(('fix: an S3B answer', report(env('S3B_CONTROLS ' + json.dumps({'mode': 'fix', 'build': BUILD, 'units': allpass})), 'controls-fix')[0], False))
    for k, m in MUTANTS.items():
        units = m[3]
        caught = {**allpass, **{u: 'FAIL: x' for u in units}}
        cases.append((f'{k} caught', report(ctl(k, caught), f'controls-{k}', fix)[0], True))
        cases.append((f'{k} not caught', report(ctl(k, allpass), f'controls-{k}', fix)[0], False))
        cases.append((f'{k} without a fix answer', report(ctl(k, caught), f'controls-{k}')[0], False))
        cases.append((f'{k} against a red fix', report(ctl(k, caught), f'controls-{k}', ctl('fix', {**allpass, UNIT_NAMES[-1]: 'FAIL'}))[0], False))
        other = [u for u in UNIT_NAMES if u not in units][0]
        cases.append((f'{k} caught by another unit only', report(ctl(k, {**allpass, other: 'FAIL: x'}), f'controls-{k}', fix)[0], False))
    r0 = lambda **k: env('S4A_R0 ' + json.dumps({'bodies': {}, 'ledger': None, 'columns': [], 'fixture_users': 0, 'switches': {'one_computer': False},
                                                 'list_messages_rows': 0, 'ceiling_all': 0, **k}))
    cases += [('r0', report(r0(), 'r0')[0], True),
              ('r0 without the switch row', report(r0(switches=None), 'r0')[0], False),
              ('r0 without the log-row count', report(env('S4A_R0 ' + json.dumps({'bodies': {}, 'ledger': None, 'columns': [], 'fixture_users': 0,
                                                                                    'switches': {}, 'ceiling_all': 0})), 'r0')[0], False),
              ('r0: a 42703 (a column named before it exists)', report(env('column w.messages_all does not exist', '42703'), 'r0')[0], False),
              ('r0: an S3B answer', report(env('S3B_R0 {}'), 'r0')[0], False),
              ('prebuild as predicted', report(env('S4A_PREBUILD ' + json.dumps(PREBUILD_PRED)), 'prebuild')[0], True),
              ('prebuild: today approves after the re-arm (unexpected refusal) -> STOP', report(env('S4A_PREBUILD ' + json.dumps({**PREBUILD_PRED, 'ceil4_rearm': 'request_invalid'})), 'prebuild')[0], False),
              ('prebuild: no re-arm approved -> STOP', report(env('S4A_PREBUILD ' + json.dumps({**PREBUILD_PRED, 'ceil4_norearm': 'ok'})), 'prebuild')[0], False),
              ('prebuild: a gate row missing -> STOP', report(env('S4A_PREBUILD ' + json.dumps({k: v for k, v in PREBUILD_PRED.items() if k != 'ceil4_rearm'})), 'prebuild')[0], False),
              ('prebuild: record row differs, gate passed -> not a stop', report(env('S4A_PREBUILD ' + json.dumps({**PREBUILD_PRED, 'old_reads_messages': False})), 'prebuild')[0], True),
              ('c6 clean', report(env('S4A_C6 clean applied'), 'c6-clean')[0], True)]
    for v, w in C6_EXPECT.items():
        cases.append((f'c6 {v} refused', report(env(f'POST-CHECK {V} FAILED: {{"{w}"}}'), f'c6-{v}')[0], True))
        cases.append((f'c6 {v} applied', report(env('S4A_C6 clean applied'), f'c6-{v}')[0], False))
    for k, w in RB_EXPECT.items():
        v = RB_EXPECT_V.get(k, V)
        cases.append((f'{k} refused', report(env(f'ROLLBACK {v} REFUSED, nothing changed: {{"{w}"}}'), k)[0], True))
        cases.append((f'{k} 42703', report(env('column c.message_text_days_max does not exist', '42703'), k)[0], False))
        cases.append((f'{k} not refused', report(env('S4A_ROLLBACK_NOT_REFUSED the rollback above was not refused (rolled back here)'), k)[0], False))
    rbo = {n: OLD_MD5[FN[n][0]] for n in FN if FN[n][0] in OLD}
    rbe = lambda **k: env('S4A_ROLLBACK ' + json.dumps({**rbo, 'new': 0, 'columns': False, 'v3b': True, 'ledger': ['20261209100000', '20261209110000', '20261210100000'], **k}))
    cases += [('rollback', report(rbe(), 'rollback')[0], True),
              ('rollback with a new function left', report(rbe(new=1), 'rollback')[0], False),
              ('rollback with the new body left', report(rbe(mcp_authorize_view=BODY_MD5['mcp_authorize_view']), 'rollback')[0], False),
              ('rollback with 4268 rolled back too', report(rbe(ledger=['20261209100000', '20261209110000']), 'rollback')[0], False),
              ('rollback-order', report(rbe(v3b=False, ledger=None, ai_app_notice_claim=CLAIM_BEFORE_4268), 'rollback-order')[0], True),
              ("rollback-order with 4268's claim left", report(rbe(v3b=False, ledger=None), 'rollback-order')[0], False),
              ('rollback-order with 20261209110000 left', report(rbe(ledger=['20261209100000', '20261209110000']), 'rollback-order')[0], False)]
    okenv = lambda *lines: json.dumps([{'line': 'SET'}, {'line': 'DO'}] + [{'line': x} for x in lines]) + '\nkt-sql: HTTP 200\n'
    td = lambda **k: okenv('DELETE 1', 'S4A_TS_TEARDOWN ' + json.dumps({'users': 0, 'clients': 0, 'requests': 0, 'prior_enabled': False, 'enabled': False,
                                                                        'prior_requires_cloud': True, 'requires_cloud': True, **k}))
    cases += [('tv4a-setup done', report(okenv('S4A_TS_SETUP done'), 'tv4a-setup')[0], True),
              ('tv4a-setup refused', report(env('S4A_TS_REFUSED x'), 'tv4a-setup')[0], False),
              ('tv4a-setup other last row', report(okenv('S4A_TS_SETUP done', 'SELECT 1'), 'tv4a-setup')[0], False),
              ('tv4a-teardown clean', report(td(), 'tv4a-teardown')[0], True),
              ('tv4a-teardown MCP left on', report(td(enabled=True), 'tv4a-teardown')[0], False),
              ('tv4a-teardown requires_cloud left off', report(td(requires_cloud=False), 'tv4a-teardown')[0], False),
              ('tv4a-teardown a request left', report(td(requests=1), 'tv4a-teardown')[0], False),
              ('tv4a-teardown prior unknown', report(td(prior_enabled=None), 'tv4a-teardown')[0], False)]
    s1 = lambda n, ok=True, seen=True: env('S4A_TS_S1 ' + json.dumps({'pair': n, 'answer_ok': ok, 'seen_blocked': seen, 'held_ms': 3050}))
    s2 = lambda n, w, ok=True, err=None, sg=None, ss=None: env('S4A_TS_S2 ' + json.dumps({'pair': n, 'saw_session1': True, 'waited_ms': w, 'answer_ok': ok,
                                                                                          'error': err, 'stamp_gen': sg, 'stamp_scope': ss}))
    c1 = lambda n, gen=1: okenv('S4A_TS_C1 ' + json.dumps({'pair': n, 'answer_ok': True, 'seen_blocked': True, 'gen': gen}))
    for n, (_a, _b, expect, commits) in TS_PAIRS.items():
        if expect == 'wait':
            cases += [(f'pair {n} waited', cpair(n, s1(n), s2(n, 3100))[0], True),
                      (f'pair {n} did not wait', cpair(n, s1(n), s2(n, 20))[0], False),
                      (f'pair {n} deadlock', cpair(n, s1(n), s2(n, 3100, False, 'ERR 40P01'))[0], False),
                      (f'pair {n} raw 55P03', cpair(n, s1(n), s2(n, 1010, False, 'ERR 55P03'))[0], False)]
        elif expect == 'raw55P03':
            cases += [(f'pair {n} caught (55P03 after 1 s)', cpair(n, s1(n), s2(n, 1010, False, 'ERR 55P03'))[0], True),
                      (f'pair {n} not caught (waited and succeeded)', cpair(n, s1(n), s2(n, 3100, True))[0], False)]
        elif expect == 'busy':
            cases += [(f'pair {n} busy', cpair(n, s1(n), s2(n, 1010, False, 'busy'))[0], True),
                      (f'pair {n} succeeded without waiting', cpair(n, s1(n), s2(n, 5, True))[0], False),
                      (f'pair {n} waited past its own limit', cpair(n, s1(n), s2(n, 3100, False, 'busy'))[0], False),
                      (f'pair {n} deadlock', cpair(n, s1(n), s2(n, 1010, False, '40P01'))[0], False)]
        else:
            cases += [(f'pair {n} stamped the committed generation', cpair(n, c1(n, 1), s2(n, 320, True, None, 1, 'deal'))[0], True),
                      (f'pair {n} stamped the earlier generation', cpair(n, c1(n, 1), s2(n, 320, True, None, 0, 'all'))[0], False),
                      (f'pair {n} session 1 did not commit', cpair(n, s1(n), s2(n, 320, True, None, 1, 'deal'))[0], False)]
        cases.append((f'pair {n} answers of another pair', cpair(n, c1('x') if commits else s1('x'), s2('x', 1010, False, 'busy'))[0], False))
    for name, got, want in cases:
        if bool(got) != want and not green_ok:
            bad.append(f'case {name}: got {got}')
    if green_ok:
        bad.append('control: --control-green-ok')
    # static rules must turn red on a mutated text
    lock_v = "  SET LOCAL lock_timeout = '1000ms';                                                             /*LOCK:timeout*/\n"
    muts = [('a statement that cannot run in a transaction', MIG, 'CREATE OR REPLACE TRIGGER mcp_connections_message_days_fixed', 'CREATE INDEX CONCURRENTLY x ON y (z);\nCREATE OR REPLACE TRIGGER mcp_connections_message_days_fixed'),
            ('request row before the settings row (approve)', MIG, '\n' + LOCK_BLOCK + "  UPDATE public.mcp_authorization_requests r\n     SET status = 'approved'",
             "\n  UPDATE public.mcp_authorization_requests r SET status = status WHERE false;\n" + LOCK_BLOCK + "  UPDATE public.mcp_authorization_requests r\n     SET status = 'approved'"),
            ('no bounded wait before the settings lock', MIG, lock_v, ''),
            ('the restore after the settings lock removed (CR-1)', MIG,
             "    PERFORM set_config('lock_timeout', v_lt, true);                                              /*LOCK:restore*/\n", ''),
            ('a request row locked before the settings lock (SF-1)', MIG, '\n' + LOCK_BLOCK + "  UPDATE public.mcp_authorization_requests r\n     SET status = 'approved'",
             "\n  PERFORM 1 FROM public.mcp_authorization_requests x WHERE x.id = p_request_id FOR UPDATE;\n" + LOCK_BLOCK + "  UPDATE public.mcp_authorization_requests r\n     SET status = 'approved'"),
            ('the rollback reads a table before it refuses', f'{REL}/rollback-{V}.sql',
             '  -- bodies first: a database without', "  PERFORM 1 FROM public.mcp_connections c WHERE c.message_text_days_max > 0;\n  -- bodies first: a database without"),
            ('a stage without its guard', f'{REL}/harness-v4a-controls-fix.sql', 'TEST DATABASE ONLY', 'TEST DB'),
            ('a committing file not declared', f'{REL}/two-session/tv4a-setup.sql', 'ONE call that COMMITS', 'ONE call'),
            ('a doubled backslash in a bytea literal', f'{REL}/two-session/tv4a-app-vs-set-s1.sql', "'" + chr(92) + "x' || encode", "'" + chr(92) * 2 + "x' || encode"),
            ('ERRCODE: CALLER1 expects the old P0001 for the Unauthorized RAISE', f'{REL}/harness-v4a-controls-fix.sql', "c1 LIKE 'ERR 42501 Unauthorized%'", "c1 LIKE 'ERR P0001 Unauthorized%'"),
            ('ERRCODE: the Unauthorized RAISE loses its ERRCODE (raises P0001)', MIG, "RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';", "RAISE EXCEPTION 'Unauthorized';")]
    # CN-1..CN-4: the likely wrong re-stamps. The pin-only bump: the claim body edited from M2's (pre-4268) text
    _m2 = stmt_fn(rd('supabase/migrations/20261203110000_backlog_4271_message_readers.sql'), 'CREATE OR REPLACE FUNCTION public.ai_app_notice_claim(', [])
    _m2_new = edited(_m2, CLAIM_EDITS, 'M2 claim')
    _new_claim = stmt_in(OUTS[MIG], 'CREATE OR REPLACE FUNCTION public.ai_app_notice_claim(')
    _old_claim_rb = stmt_in(OUTS[f'{REL}/rollback-{V}.sql'], 'CREATE OR REPLACE FUNCTION public.ai_app_notice_claim(')
    muts += [('CN-1 pin-only bump: the claim body from M2, retry policy dropped', MIG, _new_claim, _m2_new),
             ("CN-2 the old rollback: M2's claim body put back", f'{REL}/rollback-{V}.sql', _old_claim_rb, _m2),
             ('CN-3 a generated file named with the retired version', f'{REL}/apply-{V}.sql', 'x', 'x'),
             ('CN-4 the migration writes notice_version', MIG, "         public._mcp_granted_scope(v_req.scope) /*SCOPE:approve*/, s.notice_version, 'pending',\n",
              "         public._mcp_granted_scope(v_req.scope) /*SCOPE:approve*/, 3, 'pending',\n")]
    for name, p, a, b in muts:
        t = dict(OUTS)
        if name.startswith('CN-3'):
            t[p.replace(V, V_PLACEHOLDER)] = t.pop(p)
            if not static_problems(t):
                bad.append(f'static mutation {name}: no rule red')
            continue
        if a not in t[p]:
            bad.append(f'static mutation {name}: anchor absent')
            continue
        t[p] = t[p].replace(a, b, 1)
        if not static_problems(t):
            bad.append(f'static mutation {name}: no rule red')
    if static_problems(OUTS):
        bad.append(f'static rules red on the generated texts: {static_problems(OUTS)}')
    # --release: green now (re-stamped); red when any one re-stamp is undone
    if release_problems():
        bad.append(f'release check: red on the re-stamped texts {release_problems()}')
    g = globals()
    for what, k, val in (('the old version', 'V', V_PLACEHOLDER), ("the claim pinned at M2's body", 'NOTICE_CLAIM_PIN', NOTICE_CLAIM_PIN_TODAY),
                         ("4268's apply not embedded", 'APPLY_4268', ''), ("4268's rollback not embedded", 'ROLLBACK_4268', '')):
        saved = g[k]
        g[k] = val
        if not release_problems():
            bad.append(f'release check: green with {what}')
        g[k] = saved
    # CLAIM_EDITS (and every anchored edit) raise when an anchor is missing, e.g. after 4268 rewrote the claim
    try:
        edited(OLD[CLAIM_SIG], [('an anchor 4268 removed', 'x')], 'claim')
        bad.append('an anchored edit with a missing anchor did not raise')
    except AssertionError:
        pass
    print(f'selftest: OK ({len(cases)} reader cases, {len(muts)} static mutations, release check green and red on each undone re-stamp)' if not bad
          else f'selftest: {len(bad)} FAILED: {bad[:8]}')
    return 1 if bad else 0


if __name__ == '__main__':
    cmd = sys.argv[1:]
    if cmd[:1] == ['bodies']:
        for n in list(FN) + [TRIG_FN]:
            print(n, BODY_MD5[n], ('replaces ' + OLD_MD5[FN[n][0]]) if n in FN and FN[n][0] in OLD else 'new')
        for k in MUT_MD5:
            print('mutant', k, MUT_MD5[k])
        sys.exit(0)
    if cmd[:1] == ['predictions']:
        for k in MUTANTS:
            print(f'controls-{k}: expected red {MUTANTS[k][3]} (and every unit green on controls-fix)')
        print(f'prebuild: expected {json.dumps(PREBUILD_PRED)}')
        sys.exit(0)
    if cmd[:1] == ['errcodes']:
        b_, c_, n_ = errcode_check(OUTS)
        for x in c_:
            print('covered', x)
        for x in n_:
            print('not covered', x)
        for x in b_:
            print(x)
        sys.exit(1 if b_ else 0)
    if cmd[:1] == ['check']:
        diff = [p for p, t in OUTS.items() if not os.path.exists(os.path.join(REPO, p)) or rd(p) != t]
        on_disk = set()
        for d in ('', 'two-session'):
            dd = os.path.join(HERE, d)
            on_disk |= {os.path.join(REL, d, f) if d else os.path.join(REL, f) for f in os.listdir(dd) if f.endswith('.sql')}
        extra = sorted(p for p in on_disk - set(OUTS) if V4A_FILE.search(p))
        sp = static_problems(OUTS)
        rp = release_problems() if '--release' in cmd[1:] else []
        ok = not diff and not extra and not sp and not rp
        print('check: OK' if ok else f'check: differ {diff} extra {extra} static {sp} release {rp}')
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['report'] and len(cmd) in (3, 4):
        ok, line = report(open(cmd[1], encoding='utf-8').read(), cmd[2], open(cmd[3], encoding='utf-8').read() if len(cmd) == 4 else None)
        print(line)
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['cpair'] and len(cmd) == 4:
        ok, line = cpair(cmd[1], open(cmd[2], encoding='utf-8').read(), open(cmd[3], encoding='utf-8').read())
        print(line)
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['selftest']:
        sys.exit(selftest(green_ok='--control-green-ok' in cmd[1:]))
    if cmd:
        print(__doc__)
        sys.exit(2)
    os.makedirs(os.path.join(HERE, 'two-session'), exist_ok=True)
    for p, t in OUTS.items():
        with open(os.path.join(REPO, p), 'w', encoding='utf-8') as fh:
            fh.write(t)
    print(f'wrote {len(OUTS)} files')
