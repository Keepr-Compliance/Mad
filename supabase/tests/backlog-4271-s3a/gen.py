#!/usr/bin/env python3
"""BACKLOG-4271 step 3, S3-A part 1: migration 20261209100000 (the message level setting) and its staged controls.

Writes, from lib/ddl.sql, lib/functions.sql and the migrations that last wrote the three replaced functions:

  supabase/migrations/20261209100000_backlog_4271_message_scope_setting.sql   the migration
  apply-20261209100000.sql      the migration text unchanged, then its ledger row (one call)
  rollback-20261209100000.sql   the three replaced statements back byte for byte; new objects dropped; ledger row removed
  harness-s3a-*.sql             the staged controls (each ends in RAISE: nothing persists)
  two-session/*.sql             the two-session pairs (written; sent only on the dry-run database)
  README.md

`python3 gen.py`               writes the files
`python3 gen.py check`         regenerates in memory and fails if any written file differs, or a static rule is red
`python3 gen.py bodies`        prints every body md5 and every mutant md5
`python3 gen.py report <answer> <stage>`   reads one saved answer (the dry-run sender's first line, {"message": ...})
                               and prints OK <stage> | NOT OK <stage> ... (exit 0 / 1)
`python3 gen.py pair <order> <s1 answer> <s2 answer>`   the two-session verdict (order: off-first | setter-first)
`python3 gen.py selftest`      the reporter on transcribed real answers, then mutations of the generated texts
`python3 gen.py selftest --control-green-ok`   the selftest's own control: it must exit 1

The byte threshold for the turn-off purge is THRESHOLD below. While it is None the migration carries the marker
S3A_THRESHOLD_PLACEHOLDER and its pre-check refuses every database but the dry-run database.
"""
import difflib
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4271-s3a'
V = '20261209100000'
NAME = 'backlog_4271_message_scope_setting'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
M1 = 'supabase/migrations/20261203100000_backlog_4271_message_layout.sql'
S1 = 'supabase/migrations/20261123100000_backlog_4263_one_computer.sql'
HELPERS = 'supabase/tests/backlog-4263-sync2-t/lib/helpers.sql'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: s.replace("'", "''")

# ------------------------------------------------------------------------------------------------ the threshold
# Bytes of stored message bodies (sum of pg_column_size(body_text)) above which a turn-off leaves the messages to the
# erase job's purge, and the most one purge call deletes past its first row. PR-0 (BACKLOG-4271 S3-A) measures it.
THRESHOLD = None
PLACEHOLDER_MARK = 'S3A_THRESHOLD_PLACEHOLDER'
THRESHOLD_SQL = (f'0::bigint  /*{PLACEHOLDER_MARK}: set by the S3-A volume measurement before merge*/' if THRESHOLD is None
                 else f'{int(THRESHOLD)}::bigint')
HOSTED_SPLIT = "('53a38518' || '7695375e2e8695625a20a77a')"   # the hosted test database's marker row, written split
NAS_MARKER = "md5(u.id::text) = 'bbde4ef0aae0710f8ce0c22454224882'"   # the dry-run database's marker row


def once(hay, needle, what):
    n = hay.count(needle)
    assert n == 1, (what, n)
    return hay.index(needle)


def statement(src, head, tail_lines):
    """the CREATE statement starting at head through 'END $f$;' (or '$f$;'), plus the given following lines"""
    a = once(src, head, head)
    b = src.index('$f$;', src.index('AS $f$', a) + 6) + len('$f$;')
    rest = src[b:]
    for line in tail_lines:
        assert rest.startswith('\n' + line), (head, line, rest[:200])
        rest = rest[len(line) + 1:]
        b += len(line) + 1
    return src[a:b]


def body(stmt):
    a = once(stmt, 'AS $f$', 'body open') + len('AS $f$')
    return stmt[a:stmt.rindex('$f$')]


# ------------------------------------------------------------------------------------------------ old statements (rollback)
GATE_SIG = 'public._cloud_message_scope_gate()'
STATE_SIG = 'public.get_my_cloud_autosave_state()'
SET_SIG = 'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)'
_m1, _s1 = rd(M1), rd(S1)
OLD = {
    GATE_SIG: statement(_m1, 'CREATE OR REPLACE FUNCTION public._cloud_message_scope_gate() RETURNS trigger',
                        ['REVOKE ALL ON FUNCTION public._cloud_message_scope_gate() FROM PUBLIC, anon, authenticated, service_role;']),
    STATE_SIG: statement(_s1, 'CREATE OR REPLACE FUNCTION public.get_my_cloud_autosave_state() RETURNS jsonb',
                         ['REVOKE ALL ON FUNCTION public.get_my_cloud_autosave_state() FROM PUBLIC, anon, authenticated, service_role;',
                          'GRANT EXECUTE ON FUNCTION public.get_my_cloud_autosave_state() TO authenticated;']),
    SET_SIG: statement(_m1, 'CREATE OR REPLACE FUNCTION public.set_my_cloud_autosave(p_expected_user_id uuid',
                       ['REVOKE ALL ON FUNCTION public.set_my_cloud_autosave(uuid, boolean, integer, uuid) FROM PUBLIC, anon, authenticated, service_role;',
                        'GRANT EXECUTE ON FUNCTION public.set_my_cloud_autosave(uuid, boolean, integer, uuid) TO authenticated;']),
}
OLD_MD5 = {GATE_SIG: '168a10b46aa5a23fcd7e27d4d81b430a', STATE_SIG: 'b6218470f03cbd8e63cd26d82106e8f9',
           SET_SIG: '4af58ae42a0b2bb90deec5793599f704'}
for _k, _s in OLD.items():
    assert md5(body(_s)) == OLD_MD5[_k], ('the replaced body moved', _k, md5(body(_s)))

# ------------------------------------------------------------------------------------------------ new statements
DDL = rd(f'{REL}/lib/ddl.sql')
FUNCS = rd(f'{REL}/lib/functions.sql').replace('@@THRESHOLD@@', THRESHOLD_SQL)
assert '@@' not in FUNCS
# name -> (regprocedure text, security definer, the one API role holding EXECUTE or None)
FN = {
    '_cloud_off_inline_max_bytes': ('public._cloud_off_inline_max_bytes()', False, None),
    '_cloud_scope_notice_current': ('public._cloud_scope_notice_current()', False, None),
    '_cloud_erase_job_live': ('public._cloud_erase_job_live()', False, None),
    '_cloud_scope_ready': ('public._cloud_scope_ready()', False, None),
    '_cloud_message_scope_gate': (GATE_SIG, False, None),
    'set_my_cloud_message_scope': ('public.set_my_cloud_message_scope(uuid,uuid,text,integer,integer,integer)', True, 'authenticated'),
    'get_my_cloud_autosave_state': (STATE_SIG, True, 'authenticated'),
    'set_my_cloud_autosave': (SET_SIG, True, 'authenticated'),
    'cloud_off_purge': ('public.cloud_off_purge(uuid,boolean,integer)', True, 'service_role'),
    'cloud_account_notice_claim': ('public.cloud_account_notice_claim(integer)', True, 'service_role'),
    'cloud_account_notice_done': ('public.cloud_account_notice_done(uuid,integer,text,text)', True, 'service_role'),
}
NEW_FN = [k for k in FN if FN[k][0] not in OLD]
STMT = {}
for _m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.(\w+)\(', FUNCS, re.M):
    _n = _m.group(1)
    _b = FUNCS.index('$f$;', FUNCS.index('AS $f$', _m.start()) + 6) + 4
    STMT[_n] = FUNCS[_m.start():_b]
assert list(STMT) == list(FN), (list(STMT), list(FN))
BODY_MD5 = {n: md5(body(s)) for n, s in STMT.items()}
for _n, (_sig, _def, _role) in FN.items():
    _s = STMT[_n]
    assert ('SECURITY DEFINER' in _s.split('AS $f$')[0]) == _def, _n
    assert "SET search_path = ''" in _s.split('AS $f$')[0], _n
    _sp = _sig.replace(',', ', ').replace('public.', 'public.')
    assert re.search(r'^REVOKE ALL ON FUNCTION public\.' + re.escape(_n) + r'\([^)]*\) FROM PUBLIC, anon, authenticated, service_role;$', FUNCS, re.M), _n
    _g = re.findall(r'^GRANT EXECUTE ON FUNCTION public\.' + re.escape(_n) + r'\([^)]*\) TO (\w+);$', FUNCS, re.M)
    assert _g == ([_role] if _role else []), (_n, _g)
# the 19 relations of service-role-revoke-4265.test.ts (BLOCK_A, BLOCK_B, BLOCK_C, the sequence): no service_role body names one
REL19 = ['cloud_deal_messages', 'cloud_deal_files', 'cloud_blobs', 'mcp_settings', 'mcp_redirect_allowlist', 'mcp_oauth_clients',
         'mcp_authorization_requests', 'mcp_connections', 'mcp_authorization_codes', 'mcp_tokens', 'mcp_rate_counters', 'mcp_call_log',
         'cloud_deals', 'cloud_deal_parties', 'cloud_deal_checklists', 'cloud_deal_checklist_items', 'cloud_autosave_settings',
         'member_addons', 'mcp_call_log_id_seq']
for _n, (_sig, _def, _role) in FN.items():
    if _role == 'service_role':
        _hit = [r for r in REL19 if re.search(r'\b' + r + r'\b', body(STMT[_n]))]
        assert not _hit, ('a service_role body names one of the 19 relations', _n, _hit)
# scope_generation only ever moves up: every assignment adds 1
for _m in re.finditer(r'scope_generation\s*=\s*([^,\n]*)', FUNCS):
    assert re.fullmatch(r'x\.scope_generation \+ 1', _m.group(1).strip()), ('scope_generation written other than +1', _m.group(0))

# ------------------------------------------------------------------------------------------------ pre-check and post-check
NEW_COLS = [('cloud_autosave_settings', 'scope_text_days', 'integer'), ('cloud_autosave_settings', 'scope_email_days', 'integer'),
            ('cloud_autosave_settings', 'scope_raised_at', 'timestamp with time zone'),
            ('cloud_autosave_settings', 'scope_lowered_at', 'timestamp with time zone'),
            ('cloud_autosave_settings', 'scope_accepted_notice', 'integer'), ('cloud_autosave_settings', 'scope_generation', 'bigint'),
            ('cloud_release_switches', 'messages_all', 'boolean'), ('cloud_blob_erase_runs', 'scope_step_at', 'timestamp with time zone')]
NEW_TABLES = ['cloud_account_notices', 'cloud_off_purges']
NEW_CONS = [('cloud_autosave_settings', 'cloud_autosave_settings_scope_text_days_ck'),
            ('cloud_autosave_settings', 'cloud_autosave_settings_scope_email_days_ck'),
            ('cloud_autosave_settings', 'cloud_autosave_settings_scope_generation_ck'),
            ('cloud_autosave_settings', 'cloud_autosave_settings_scope_all_ck')]
# which public function bodies may name each of these words (database-wide scan of prosrc)
NAMERS = {
    'scope_step_at': ['_cloud_erase_job_live'],
    'keepr.scope_setter': ['_cloud_message_scope_gate', 'set_my_cloud_message_scope'],
    'cloud_off_purges': ['cloud_off_purge', 'get_my_cloud_autosave_state', 'set_my_cloud_autosave'],
    'scope_generation': ['get_my_cloud_autosave_state', 'set_my_cloud_autosave', 'set_my_cloud_message_scope'],
    'cloud_account_notices': ['cloud_account_notice_claim', 'cloud_account_notice_done', 'set_my_cloud_message_scope'],
    '_cloud_off_inline_max_bytes': ['cloud_off_purge', 'set_my_cloud_autosave'],
}
for _w, _names in NAMERS.items():
    _got = sorted(n for n in STMT if _w in body(STMT[n]))
    assert _got == sorted(_names), ('namers differ from the bodies', _w, _got)
PLACEHOLDER_REFUSAL = (f"""  -- {PLACEHOLDER_MARK}: the turn-off byte threshold is not set yet; this text applies on the dry-run database only.
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {NAS_MARKER}) THEN
    bad := bad || 'threshold not set'::text;
  END IF;
""" if THRESHOLD is None else '')


def regp(n):
    return FN[n][0]


PRE = f"""DO $pre4271s3a$
DECLARE r record; bad text[] := '{{}}'; v text;
BEGIN
  FOR r IN SELECT * FROM (VALUES
{(','+chr(10)).join(f"      ('{s}', '{OLD_MD5[s]}')" for s in OLD)}
    ) x(sig, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.sig));
    IF v IS DISTINCT FROM r.want THEN bad := bad || (r.sig || ' ' || coalesce(v, 'missing')); END IF;
  END LOOP;
  IF (SELECT count(*) FROM supabase_migrations.schema_migrations m WHERE m.version IN ('20261203100000', '20261203110000')) <> 2 THEN
    bad := bad || 'ledger 20261203100000 and 20261203110000'::text;
  END IF;
  IF pg_catalog.to_regclass('public.cloud_account_notices') IS NOT NULL OR pg_catalog.to_regclass('public.cloud_off_purges') IS NOT NULL
     OR EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                 WHERE a.attrelid IN (pg_catalog.to_regclass('public.cloud_autosave_settings'), pg_catalog.to_regclass('public.cloud_release_switches'),
                                      pg_catalog.to_regclass('public.cloud_blob_erase_runs'))
                   AND a.attname IN ({', '.join(f"'{c}'" for _, c, _ in NEW_COLS)}) AND NOT a.attisdropped)
     OR {' OR '.join(f"pg_catalog.to_regprocedure('{regp(n)}') IS NOT NULL" for n in NEW_FN)} THEN
    bad := bad || 'objects of {V} already present'::text;
  END IF;
{PLACEHOLDER_REFUSAL}  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'BACKLOG-4271 S3-A {V}: the database is not at the state this migration needs: %', bad;
  END IF;
END
$pre4271s3a$;
"""


def fn_rows():
    rows = []
    for n, (sig, sd, role) in FN.items():
        o = f"pg_catalog.to_regprocedure('{sig}')"
        rows.append(f"('{n} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {o}) IS NOT DISTINCT FROM '{BODY_MD5[n]}')")
        rows.append(f"('{n} definer owner config', (SELECT p.prosecdef = {str(sd).lower()} AND p.proowner::regrole::text = 'postgres' "
                    f"AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = {o}) IS TRUE)")
        for r in ('public', 'anon', 'authenticated', 'service_role'):
            want = 'true' if r == role else 'false'
            rows.append(f"('{n} execute {r}', has_function_privilege('{r}', {o}, 'EXECUTE') = {want})")
    return rows


def post_rows():
    rows = fn_rows()
    for t in NEW_TABLES:
        rows.append(f"('{t} rls', (SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = 'public.{t}'::regclass) IS TRUE)")
        for r in ('anon', 'authenticated', 'service_role'):
            rows.append(f"('{t} no privilege {r}', NOT has_table_privilege('{r}', 'public.{t}', 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER') "
                        f"AND NOT has_any_column_privilege('{r}', 'public.{t}', 'SELECT, INSERT, UPDATE, REFERENCES'))")
    for t, c, ty in NEW_COLS:
        rows.append(f"('{t}.{c} type', (SELECT pg_catalog.format_type(a.atttypid, a.atttypmod) FROM pg_catalog.pg_attribute a "
                    f"WHERE a.attrelid = 'public.{t}'::regclass AND a.attname = '{c}' AND NOT a.attisdropped) IS NOT DISTINCT FROM '{ty}')")
        for r in ('anon', 'authenticated', 'service_role'):
            rows.append(f"('{t}.{c} no write {r}', NOT has_column_privilege('{r}', 'public.{t}', '{c}', 'INSERT') "
                        f"AND NOT has_column_privilege('{r}', 'public.{t}', '{c}', 'UPDATE'))")
    for t, k in NEW_CONS:
        rows.append(f"('{k}', EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = 'public.{t}'::regclass AND k.conname = '{k}' "
                    f"AND k.contype = 'c' AND k.convalidated))")
    rows.append("('scope gate trigger', EXISTS (SELECT 1 FROM pg_catalog.pg_trigger g WHERE g.tgrelid = 'public.cloud_autosave_settings'::regclass "
                f"AND g.tgname = 'cloud_autosave_settings_scope_gate' AND g.tgenabled = 'O' AND g.tgfoid = pg_catalog.to_regprocedure('{GATE_SIG}')))")
    for w, names in NAMERS.items():
        got = ("(SELECT coalesce(array_agg(p.proname::text ORDER BY p.proname::text), '{}') FROM pg_catalog.pg_proc p "
               f"WHERE p.pronamespace = 'public'::regnamespace AND p.prosrc LIKE '%{w.replace('_', chr(92) + '_')}%')")
        rows.append(f"('bodies naming {w}', {got} = ARRAY[{', '.join(repr(n) for n in sorted(names))}]::text[])")
    rel19 = '|'.join(REL19)
    for n, (sig, sd, role) in FN.items():
        if role == 'service_role':
            rows.append(f"('{n} names none of the 19', (SELECT p.prosrc !~ '\\m({rel19})\\M' FROM pg_catalog.pg_proc p "
                        f"WHERE p.oid = pg_catalog.to_regprocedure('{sig}')) IS TRUE)")
    rows.append("('switch messages_all off', (SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id) IS FALSE)")
    return rows


POST = f"""DO $post4271s3a$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    {(','+chr(10)+'    ').join(post_rows())}) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4271s3a$;
"""

HEADER = f"""-- ============================================================================
-- Migration {V}: message level setting (BACKLOG-4271 step 3, S3-A part 1)
-- Generated by {REL}/gen.py from {REL}/lib/; do not hand-edit.
--
-- cloud_autosave_settings: scope_text_days, scope_email_days (1..366), scope_raised_at, scope_lowered_at,
--   scope_accepted_notice, scope_generation (0 and up); CHECK: level 'all' has both windows and a raise time.
-- cloud_release_switches.messages_all (default false); cloud_blob_erase_runs.scope_step_at.
-- New tables (no API role holds any privilege): cloud_account_notices (one row per level raised, lowered or window
--   widened), cloud_off_purges (owners whose messages are left to the erase job after a turn-off).
-- New functions: set_my_cloud_message_scope (authenticated); cloud_off_purge, cloud_account_notice_claim,
--   cloud_account_notice_done (service_role); _cloud_off_inline_max_bytes, _cloud_scope_notice_current,
--   _cloud_erase_job_live, _cloud_scope_ready (no API role).
-- Replaced functions (pre-check: each at its previous body): _cloud_message_scope_gate (level 'all' only from the level
--   setter), get_my_cloud_autosave_state (new keys under settings; schema_version 1), set_my_cloud_autosave (a turn-off
--   resets the level and raises scope_generation; above the byte threshold, while the erase job runs live, the messages
--   are left to cloud_off_purge and turning on again answers purge_pending until they are gone).
-- Level 'all' is chosen only through set_my_cloud_message_scope, and only while _cloud_scope_ready() is true. Nothing in
--   this migration writes scope_step_at, so _cloud_scope_ready() stays false and every turn-off deletes in the call.
-- Lock order: the settings row, then the purge row, then requests, deals, messages (as 20261203100000).
-- Every statement runs inside the one transaction; lock_timeout 3s first.
-- Rollback: {REL}/rollback-{V}.sql
-- ============================================================================

SET LOCAL lock_timeout = '3s';

"""
MIGRATION = HEADER + PRE + '\n' + DDL + '\n' + FUNCS + '\n' + POST

APPLY = f"""-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Migration: {MIG}  file md5 {md5(MIGRATION)}
-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.
-- Re-run: the pre-check refuses (the replaced bodies are no longer the old ones) and the whole call rolls back.

{MIGRATION}
INSERT INTO supabase_migrations.schema_migrations (version, name, statements)
VALUES ('{V}', '{NAME}', ARRAY[]::text[]);
"""

RB_PRE = f"""DO $pre4271s3arb$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
{chr(10).join(f"  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{FN[n][0]}'));{chr(10)}  IF v IS DISTINCT FROM '{BODY_MD5[n]}' THEN bad := bad || ('{n} ' || coalesce(v, 'missing')); END IF;" for n in FN)}
  IF EXISTS (SELECT 1 FROM public.cloud_autosave_settings s WHERE s.message_scope <> 'deal') THEN
    bad := bad || 'a level other than deal is stored'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM public.cloud_off_purges) THEN
    bad := bad || 'a purge is owed'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM public.cloud_account_notices n WHERE n.status = 'due') THEN
    bad := bad || 'a notice is due'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4271s3arb$;
"""
RB_DROP = '\n'.join(
    [f"DROP FUNCTION public.{n}({FN[n][0].split('(', 1)[1]};" for n in reversed(NEW_FN)]
    + ['DROP TABLE public.cloud_off_purges;', 'DROP TABLE public.cloud_account_notices;',
       'ALTER TABLE public.cloud_blob_erase_runs DROP COLUMN scope_step_at;',
       'ALTER TABLE public.cloud_release_switches DROP COLUMN messages_all;',
       'ALTER TABLE public.cloud_autosave_settings DROP CONSTRAINT cloud_autosave_settings_scope_all_ck;']
    + [f'ALTER TABLE public.cloud_autosave_settings DROP COLUMN {c};' for t, c, _ in reversed(NEW_COLS) if t == 'cloud_autosave_settings'])
RB_POST = f"""DO $post4271s3arb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(','+chr(10)).join(f"    ('{s} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{s}')) IS NOT DISTINCT FROM '{OLD_MD5[s]}')" for s in OLD)},
{(','+chr(10)).join(f"    ('{n} gone', pg_catalog.to_regprocedure('{regp(n)}') IS NULL)" for n in NEW_FN)},
    ('tables gone', pg_catalog.to_regclass('public.cloud_account_notices') IS NULL AND pg_catalog.to_regclass('public.cloud_off_purges') IS NULL),
    ('columns gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                 WHERE a.attrelid IN ('public.cloud_autosave_settings'::regclass, 'public.cloud_release_switches'::regclass,
                                      'public.cloud_blob_erase_runs'::regclass)
                   AND a.attname IN ({', '.join(f"'{c}'" for _, c, _ in NEW_COLS)}) AND NOT a.attisdropped)),
    ('ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V}'))) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4271s3arb$;
"""
ROLLBACK = f"""-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Undoes {MIG}: puts back the statements of _cloud_message_scope_gate (20261203100000), get_my_cloud_autosave_state
-- (20261123100000) and set_my_cloud_autosave (20261203100000) byte for byte with their grants, drops the new functions,
-- tables, columns and constraint, and removes the ledger row.
-- Pre-check: every body is the one {V} wrote; no stored level other than 'deal'; no owed purge; no due notice. Else
-- nothing changes. Post-check: the three old bodies; the new objects gone; no ledger row.
-- One transaction. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';
{RB_PRE}
{OLD[GATE_SIG]}
{OLD[STATE_SIG]}
{OLD[SET_SIG]}
{RB_DROP}

DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';

{RB_POST}"""

# ------------------------------------------------------------------------------------------------ stages
GUARD = f"""SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '3s';
DO $guard4271s3a$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'harness-s3a refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = {HOSTED_SPLIT}) THEN   /*REFUSE:hosted*/
    RAISE EXCEPTION 'harness-s3a refuses to run: the hosted test database (its marker is present); this stage is for the dry-run database only';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {NAS_MARKER}) THEN
    RAISE EXCEPTION 'harness-s3a refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)';
  END IF;
END
$guard4271s3a$;
SET LOCAL statement_timeout = '25s';
"""


def head(stage, what):
    return (f"-- harness-s3a-{stage}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- DRY-RUN DATABASE ONLY. ONE call that ends in RAISE: the transaction rolls back and nothing persists.\n"
            f"-- An answer that is not an error COMMITTED: stop and report. Read with: gen.py report <answer> {stage}\n"
            f"-- {what}\n" + GUARD)


R0 = head('r0', 'read only: bodies, ledger, switches, run rows, fixture counts (before and after a sitting)') + f"""DO $r0$
DECLARE v jsonb;
BEGIN
  SELECT jsonb_build_object(
    'bodies', (SELECT jsonb_object_agg(x.n, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.s)))
                 FROM (VALUES {', '.join(f"('{n}', '{FN[n][0]}')" for n in FN)}) x(n, s)),
    'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version >= '20261203100000'),
    'switches', (SELECT to_jsonb(w) - 'updated_at' FROM public.cloud_release_switches w WHERE w.id),
    'live_runs_2h', (SELECT count(*) FROM public.cloud_blob_erase_runs r WHERE r.mode = 'live' AND r.ended_at > now() - interval '2 hours'),
    'tables', (SELECT jsonb_agg(c ORDER BY c) FROM unnest(ARRAY['cloud_account_notices', 'cloud_off_purges', 'cloud_messages']) c
                WHERE pg_catalog.to_regclass('public.' || c) IS NOT NULL),
    'fixture_users', (SELECT count(*) FROM auth.users WHERE email LIKE 'fx4271s3a%@example.test')
  ) INTO v;
  RAISE EXCEPTION 'S3A_R0 %', v::text;
END
$r0$;
"""

ASSIGN = "SELECT public.assign_member_addon(current_setting('fx.O')::uuid, current_setting('fx.u')::uuid, 'cloud_autosave', true, NULL::timestamptz)"
REDIR = 'https://claude.ai/api/mcp/auth_callback'
REGISTER = ("SELECT public.mcp_register_client(current_setting('fx.secret'), current_setting('fx.client'), 'Fixture app', "
            f"ARRAY['{REDIR}'], decode(current_setting('fx.ip'), 'hex'))")
BEGIN_REQ = (f"SELECT public.mcp_authorize_begin(current_setting('fx.secret'), current_setting('fx.client'), '{REDIR}', "
             "current_setting('fx.chal'), 'S256', current_setting('fx.res'), 'mcp:read', NULL, decode(current_setting('fx.bind'), 'hex'), "
             "decode(current_setting('fx.ip'), 'hex'))")

FIXTURE = f"""CREATE FUNCTION pg_temp.fx_check(what text, ok boolean, detail jsonb) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  IF ok IS NOT TRUE THEN RAISE EXCEPTION 'FIXTURE % failed: %', what, left(coalesce(detail::text, '-'), 400); END IF;
END $h$;
-- the level setter as user k from install key inst (an unknown key passes NULL)
CREATE FUNCTION pg_temp.sc(k text, inst text, scope text, td int, ed int, nv int) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.as_user(k, 'set_my_cloud_message_scope', '%L::uuid, %L::uuid, %L, %L::integer, %L::integer, %L::integer',
                         pg_temp.s(k), pg_temp.s(inst), scope, td::text, ed::text, nv::text)
$h$;
CREATE FUNCTION pg_temp.st(k text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(pg_temp.f(k), 'SELECT public.get_my_cloud_autosave_state()', 'authenticated'))
$h$;
CREATE FUNCTION pg_temp.off(k text, inst text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.as_user(k, 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s(k), 'false', NULL, pg_temp.s(inst))
$h$;
CREATE FUNCTION pg_temp.turn_on(k text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.as_user(k, 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s(k), 'true',
                         (SELECT public._cloud_autosave_current_notice_version())::text, NULL)
$h$;
-- the settings row's level columns (VOLATILE: sees the writes of the statement before)
CREATE FUNCTION pg_temp.srow(k text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object('enabled', s.enabled, 'scope', s.message_scope, 'td', s.scope_text_days, 'ed', s.scope_email_days,
                            'gen', s.scope_generation, 'raised', s.scope_raised_at IS NOT NULL, 'lowered', s.scope_lowered_at IS NOT NULL,
                            'accepted', s.scope_accepted_notice)
    FROM public.cloud_autosave_settings s WHERE s.user_id = pg_temp.f(k)
$h$;
CREATE FUNCTION pg_temp.notices(k text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT coalesce(jsonb_agg(n.kind ORDER BY n.kind COLLATE "C"), '[]') FROM public.cloud_account_notices n WHERE n.user_id = pg_temp.f(k)
$h$;
CREATE FUNCTION pg_temp.req_live() RETURNS boolean LANGUAGE sql VOLATILE AS $h$
  SELECT (SELECT r.expires_at > now() FROM public.mcp_authorization_requests r WHERE r.id = pg_temp.f('RQ'))
$h$;
CREATE FUNCTION pg_temp.msgs_of(k text) RETURNS bigint LANGUAGE sql VOLATILE AS $h$
  SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f(k)
$h$;
-- an erase run row (DIRECT, as the erase job's claim and finish write it); step: scope_step_at set
CREATE FUNCTION pg_temp.run(k text, mode text, outcome text, ended interval, step boolean) RETURNS uuid LANGUAGE sql AS $h$
  INSERT INTO public.cloud_blob_erase_runs (mode, outcome, started_at, ended_at, scope_step_at)
  VALUES (mode, outcome, now() - ended - interval '1 minute', now() - ended, CASE WHEN step THEN now() - ended END)
  RETURNING pg_temp.put(k, id)
$h$;
CREATE FUNCTION pg_temp.ready() RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  UPDATE public.cloud_release_switches SET messages_all = true WHERE id;
  PERFORM pg_temp.run('RUNOK', 'live', 'ok', interval '30 minutes', true);
END $h$;
-- a message of user k with no deal link, at level 'all' (DIRECT: the deal-less writer is 20261209110000's)
CREATE FUNCTION pg_temp.loose(k text, inst text, lid text, kb int) RETURNS uuid LANGUAGE sql AS $h$
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, subject, body_text,
                                     sent_at, scope_reason)
  VALUES (pg_temp.f(k), pg_temp.f(inst), 'email', 'fx4271s3a-' || lid, 'email', 'Fixture ' || lid, repeat(md5(lid), kb * 32),
          now() - interval '1 day', 'all')
  RETURNING pg_temp.put(lid, id)
$h$;
-- service_role call of the purge
CREATE FUNCTION pg_temp.purge(run text, dry boolean, lim int) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.cloud_off_purge(%L::uuid, %L::boolean, %L::integer)', pg_temp.s(run), dry, lim), 'service_role'))
$h$;
DO $fx$
DECLARE r jsonb; w jsonb;
BEGIN
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['A', 'B', 'O', 'IA', 'IB']) x;
  -- DIRECT (as the kit's BASE): users, organization, membership, plan (GoTrue and the billing flows write them)
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(x), 'fx4271s3a-' || left(pg_temp.s('RUN'), 8) || '-' || lower(x) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now()
    FROM unnest(ARRAY['A', 'B']) x;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(x), 'fx4271s3a-' || left(pg_temp.s('RUN'), 8) || '-' || lower(x) || '@example.test', 'email', pg_temp.s(x), 'Fixture S3A ' || x
    FROM unnest(ARRAY['A', 'B']) x ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('O'), 'Fixture S3A', 'fx4271s3a-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
  SELECT gen_random_uuid(), pg_temp.f('O'), pg_temp.f(x), 'agent', 'active' FROM unnest(ARRAY['A', 'B']) x;
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('O'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
  SET LOCAL session_replication_role = origin;
  -- DIRECT: the release switches (this call only), the MCP settings (portal secret for this call only)
  UPDATE public.cloud_release_switches SET one_computer = false, messages_upload = true, messages_all = false WHERE id;
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true WHERE id;
  PERFORM set_config('fx.secret', pg_temp.secret(), true);
  PERFORM set_config('fx.client', pg_temp.client(), true);
  PERFORM set_config('fx.res', pg_temp.res(), true);
  PERFORM set_config('fx.verifier', 'fx4271s3a-verifier-' || replace(pg_temp.s('RUN'), '-', ''), true);
  PERFORM set_config('fx.chal', public._mcp_b64url(sha256(convert_to(current_setting('fx.verifier'), 'UTF8'))), true);
  PERFORM set_config('fx.bind', encode(sha256(convert_to('fx4271s3a-bind-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
  PERFORM set_config('fx.ip', encode(sha256(convert_to('fx4271s3a-client-ip', 'UTF8')), 'hex'), true);
  -- entitlement for A and B (assign_member_addon as service_role); Keepr Cloud on for A only (set_my_cloud_autosave)
  PERFORM set_config('fx.O', pg_temp.s('O'), true);
  PERFORM set_config('fx.u', pg_temp.s('A'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(ASSIGN)}', 'service_role'));
  PERFORM pg_temp.fx_check('assign A', r ->> 'state' = 'assigned', r);
  PERFORM set_config('fx.u', pg_temp.s('B'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(ASSIGN)}', 'service_role'));
  PERFORM pg_temp.fx_check('assign B', r ->> 'state' = 'assigned', r);
  r := pg_temp.turn_on('A');
  PERFORM pg_temp.fx_check('enable A', r ->> 'success' = 'true', r);
  -- a deal of A with one linked message (cloud_upsert_deal, cloud_upsert_messages as the desktop sends them)
  PERFORM pg_temp.deal('A', 'IA', 'dD', 'active');
  PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('mL', 'email', 'Linked', 'Linked body', '{{"from": "a@example.test", "to": [], "cc": []}}'::jsonb,
                                                                       '2026-12-01T10:00:00Z', NULL, 'contact', false, NULL)));
  -- a pending AI-app request viewed (claimed) by A through the real path: begin (anon), view (A)
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(REGISTER)}', 'anon'));
  PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true', r);
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(BEGIN_REQ)}', 'anon'));
  PERFORM pg_temp.fx_check('begin', r ->> 'ok' = 'true', r);
  w := pg_temp.as_user('A', 'mcp_authorize_view', '%L, %L::bytea', r ->> 'request_id', '\\x' || current_setting('fx.bind'));
  PERFORM pg_temp.fx_check('view', w ->> 'ok' = 'true', w);
  PERFORM pg_temp.put('RQ', (r ->> 'request_id')::uuid);
  PERFORM pg_temp.fx_check('fixture rows',
    pg_temp.req_live() AND pg_temp.srow('A') ->> 'scope' = 'deal' AND (pg_temp.srow('A') ->> 'gen')::int = 0
    AND (pg_temp.srow('A') ->> 'enabled')::boolean AND pg_temp.msgs_of('A') = 1 AND pg_temp.notices('A') = '[]', NULL);
END
$fx$;
"""


def unit(name, decl, stmts, cond, detail):
    return f"""  BEGIN
    DECLARE {decl}
    BEGIN
{stmts}      res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));
      RAISE EXCEPTION 'undo-unit';
    END;
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-unit' THEN res := res || jsonb_build_object('{name}', 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;
  END;
"""


def err_of(stmt):
    """an expression's SQLSTATE in its own subtransaction: 'ok' when it raised nothing"""
    return f"""      BEGIN
        {stmt}
        e := 'ok';
      EXCEPTION WHEN OTHERS THEN e := SQLSTATE;
      END;
"""


OK = "->> 'ok' = 'true'"
ERR = lambda e: f"->> 'error' = '{e}'"
UNITS = [
    # C-GATE-0: the level 'all' is written only with the setter's flag; 'people' never
    unit('G0_gate_flag', 'e text; e1 text; e2 text; e3 text;',
         err_of("UPDATE public.cloud_autosave_settings SET message_scope = 'all', scope_text_days = 46, scope_email_days = 46, scope_raised_at = now() WHERE user_id = pg_temp.f('A');")
         + "      e1 := e;\n"
         + "      PERFORM set_config('keepr.scope_setter', 'on', true);\n"
         + err_of("UPDATE public.cloud_autosave_settings SET message_scope = 'all', scope_text_days = 46, scope_email_days = 46, scope_raised_at = now() WHERE user_id = pg_temp.f('A');")
         + "      e2 := e;\n"
         + err_of("UPDATE public.cloud_autosave_settings SET message_scope = 'people' WHERE user_id = pg_temp.f('A');")
         + "      e3 := e;\n      PERFORM set_config('keepr.scope_setter', 'off', true);\n",
         "e1 = '22023' AND e2 = 'ok' AND e3 = '22023'", "jsonb_build_object('e1', e1, 'e2', e2, 'e3', e3)"),
    # C-GATE-0b: after a setter call the flag is off again: a direct write in the same transaction is refused
    unit('G0b_flag_off_after_setter', 'e text; a jsonb; f text;',
         "      PERFORM pg_temp.ready();\n      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n      f := current_setting('keepr.scope_setter', true);\n"
         + err_of("UPDATE public.cloud_autosave_settings SET message_scope = 'all', scope_text_days = 30 WHERE user_id = pg_temp.f('A');"),
         f"a {OK} AND f = 'off' AND e = '22023'", "jsonb_build_object('a', a, 'f', f, 'e', e)"),
    # C-GATE-1: the switch off refuses the raise; nothing written (level, generation, notice, request)
    unit('G1_switch_off', 'a jsonb;',
         "      PERFORM pg_temp.run('R', 'live', 'ok', interval '30 minutes', true);\n      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n",
         f"a {ERR('level_not_available')} AND pg_temp.srow('A') ->> 'scope' = 'deal' AND (pg_temp.srow('A') ->> 'gen')::int = 0"
         " AND pg_temp.notices('A') = '[]' AND pg_temp.req_live()",
         "jsonb_build_object('a', a, 'row', pg_temp.srow('A'))"),
    # C-GATE-2: a live run without the scope step refuses; the same run with it allows
    unit('G2_step_required', 'a jsonb; b jsonb;',
         "      UPDATE public.cloud_release_switches SET messages_all = true WHERE id;\n"
         "      PERFORM pg_temp.run('R', 'live', 'ok', interval '30 minutes', false);\n      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      UPDATE public.cloud_blob_erase_runs SET scope_step_at = now() WHERE id = pg_temp.f('R');\n      b := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n",
         f"a {ERR('level_not_available')} AND b {OK} AND b ->> 'changed' = 'true' AND pg_temp.srow('A') ->> 'scope' = 'all'",
         "jsonb_build_object('a', a, 'b', b)"),
    # C-GATE-3: run age (2 h 1 s refused, 1 h 59 min allowed), mode (dry_run refused), outcome (failed refused)
    unit('G3_age_mode_outcome', 'a jsonb; b jsonb; c jsonb; d jsonb;',
         "      UPDATE public.cloud_release_switches SET messages_all = true WHERE id;\n"
         "      PERFORM pg_temp.run('R1', 'live', 'ok', interval '2 hours 1 second', true);\n"
         "      PERFORM pg_temp.run('R2', 'dry_run', 'ok', interval '10 minutes', true);\n"
         "      PERFORM pg_temp.run('R3', 'live', 'failed', interval '10 minutes', true);\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      UPDATE public.cloud_blob_erase_runs SET mode = 'live' WHERE id = pg_temp.f('R2');\n"
         "      UPDATE public.cloud_blob_erase_runs SET outcome = 'failed' WHERE id = pg_temp.f('R2');\n"
         "      b := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      UPDATE public.cloud_blob_erase_runs SET ended_at = now() - interval '1 hour 59 minutes' WHERE id = pg_temp.f('R1');\n"
         "      c := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n",
         f"a {ERR('level_not_available')} AND b {ERR('level_not_available')} AND c {OK} AND c ->> 'changed' = 'true'",
         "jsonb_build_object('a', a, 'b', b, 'c', c)"),
    # C-GATE-4 (MF-9): one computer on: raise and widen only from the active computer, a NULL active computer refuses;
    # lower and narrow from any computer, install id ignored (NULL allowed)
    unit('G4_active_computer', 'a jsonb; b jsonb; c jsonb; d jsonb; e jsonb; f jsonb; g jsonb; h jsonb; i jsonb; j jsonb;',
         "      PERFORM pg_temp.ready();\n      UPDATE public.cloud_release_switches SET one_computer = true WHERE id;\n"
         "      PERFORM pg_temp.fx_check('claim IA', pg_temp.claim('A', 'IA', false) ->> 'ok' = 'true', NULL);\n"
         "      a := pg_temp.sc('A', 'IB', 'all', 46, 46, 1);\n      b := pg_temp.sc('A', 'NONE', 'all', 46, 46, 1);\n"
         "      c := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n      d := pg_temp.sc('A', 'IB', 'all', 60, 46, 1);\n"
         "      e := pg_temp.sc('A', 'NONE', 'all', 60, 46, 1);\n      f := pg_temp.sc('A', 'IB', 'all', 30, 46, 1);\n"
         "      g := pg_temp.sc('A', 'NONE', 'deal', NULL, NULL, NULL);\n      h := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      i := pg_temp.sc('A', 'IB', 'deal', NULL, NULL, NULL);\n"
         "      UPDATE public.cloud_autosave_settings SET active_install_id = NULL WHERE user_id = pg_temp.f('A');\n"
         "      j := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n",
         f"a {ERR('computer_not_active')} AND b {ERR('computer_not_active')} AND c {OK} AND d {ERR('computer_not_active')}"
         f" AND e {ERR('computer_not_active')} AND f {OK} AND f ->> 'changed' = 'true' AND g {OK} AND g ->> 'changed' = 'true'"
         f" AND h {OK} AND i {OK} AND i ->> 'changed' = 'true' AND j {ERR('computer_not_active')}",
         "jsonb_build_object('a', a, 'b', b, 'c', c, 'd', d, 'e', e, 'f', f, 'g', g, 'h', h, 'i', i, 'j', j)"),
    # C-GATE-5: a missing switch row reads false (not NULL) in the gate and in the state answer
    unit('G5_switch_row_missing', 'v boolean; s jsonb;',
         "      PERFORM pg_temp.run('R', 'live', 'ok', interval '30 minutes', true);\n      DELETE FROM public.cloud_release_switches;\n"
         "      v := public._cloud_scope_ready();\n      s := pg_temp.st('A');\n",
         "v IS FALSE AND s -> 'settings' -> 'message_scope_available' = 'false'::jsonb",
         "jsonb_build_object('v', v, 'avail', s -> 'settings' -> 'message_scope_available')"),
    # C-SET-IMP: an active support session refuses before any write (no request expiry, no notice, no level, no generation)
    unit('SET_IMP_refused_before_write', 'a jsonb; b jsonb; c jsonb; r1 boolean; n1 jsonb; g1 int;',
         "      PERFORM pg_temp.ready();\n"
         "      INSERT INTO public.impersonation_sessions (admin_user_id, target_user_id, status, expires_at, session_expires_at)\n"
         "      VALUES (pg_temp.f('A'), pg_temp.f('B'), 'active', now() + interval '1 hour', now() + interval '1 hour');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n      b := pg_temp.sc('A', 'IA', 'deal', NULL, NULL, NULL);\n"
         "      r1 := pg_temp.req_live();\n      n1 := pg_temp.notices('A');\n      g1 := (pg_temp.srow('A') ->> 'gen')::int;\n"
         "      UPDATE public.impersonation_sessions SET session_expires_at = now() - interval '1 second' WHERE admin_user_id = pg_temp.f('A');\n"
         "      c := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n",
         f"a {ERR('impersonating')} AND b {ERR('impersonating')} AND r1 AND n1 = '[]' AND g1 = 0 AND pg_temp.srow('A') IS NOT NULL"
         f" AND c {OK} AND c ->> 'changed' = 'true' AND pg_temp.notices('A') = '[\"level_raised\"]' AND (pg_temp.srow('A') ->> 'gen')::int = 1",
         "jsonb_build_object('a', a, 'b', b, 'r1', r1, 'n1', n1, 'g1', g1, 'c', c)"),
    # input: 'people', windows outside 1..366 or NULL at 'all', windows at 'deal', NULL level; none writes
    unit('SET_INPUT_refused', 'a jsonb; b jsonb; c jsonb; d jsonb; e jsonb; f jsonb;',
         "      PERFORM pg_temp.ready();\n"
         "      a := pg_temp.sc('A', 'IA', 'people', 46, 46, 1);\n      b := pg_temp.sc('A', 'IA', 'all', 0, 46, 1);\n"
         "      c := pg_temp.sc('A', 'IA', 'all', 46, 367, 1);\n      d := pg_temp.sc('A', 'IA', 'all', 46, NULL, 1);\n"
         "      e := pg_temp.sc('A', 'IA', 'deal', 46, NULL, NULL);\n      f := pg_temp.sc('A', 'IA', NULL, NULL, NULL, NULL);\n",
         f"a {ERR('invalid_input')} AND b {ERR('invalid_input')} AND c {ERR('invalid_input')} AND d {ERR('invalid_input')}"
         f" AND e {ERR('invalid_input')} AND f {ERR('invalid_input')} AND (pg_temp.srow('A') ->> 'gen')::int = 0 AND pg_temp.notices('A') = '[]'",
         "jsonb_build_object('a', a, 'b', b, 'c', c, 'd', d, 'e', e, 'f', f)"),
    # gates of a raise: not enabled (B, no settings row; lowering B answers unchanged), upload switch off, notice version
    unit('SET_GATES_refused', 'a jsonb; b jsonb; c jsonb; d jsonb;',
         "      PERFORM pg_temp.ready();\n"
         "      a := pg_temp.sc('B', 'IA', 'all', 46, 46, 1);\n      b := pg_temp.sc('B', 'IA', 'deal', NULL, NULL, NULL);\n"
         "      c := pg_temp.sc('A', 'IA', 'all', 46, 46, 2);\n"
         "      UPDATE public.cloud_release_switches SET messages_upload = false WHERE id;\n      d := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n",
         f"a {ERR('not_enabled')} AND b {OK} AND b ->> 'changed' = 'false' AND c {ERR('notice_outdated')} AND d {ERR('feature_off')}"
         " AND (pg_temp.srow('A') ->> 'gen')::int = 0 AND pg_temp.notices('A') = '[]' AND pg_temp.req_live()",
         "jsonb_build_object('a', a, 'b', b, 'c', c, 'd', d)"),
    # C-NOT-1 and MF-5: one notice per raise / lower / widen; none for narrow, repeat, refusal or turn-off; the
    # generation rises by one on every changed call and on turn-off, never on a repeat
    unit('NOT1_GEN_sequence', 'g jsonb := \'[]\'; a jsonb;',
         "      PERFORM pg_temp.ready();\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);   g := g || jsonb_build_array(a -> 'scope_generation', a -> 'changed');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);   g := g || jsonb_build_array(a -> 'scope_generation', a -> 'changed');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 90, 46, 1);   g := g || jsonb_build_array(a -> 'scope_generation', a -> 'changed');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 90, 30, 1);   g := g || jsonb_build_array(a -> 'scope_generation', a -> 'changed');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 30, 60, 1);   g := g || jsonb_build_array(a -> 'scope_generation', a -> 'changed');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 0, 60, 1);    g := g || jsonb_build_array(a ->> 'error');\n"
         "      a := pg_temp.sc('A', 'IA', 'deal', NULL, NULL, NULL);   g := g || jsonb_build_array(a -> 'scope_generation', a -> 'changed');\n"
         "      a := pg_temp.sc('A', 'IA', 'deal', NULL, NULL, NULL);   g := g || jsonb_build_array(a -> 'scope_generation', a -> 'changed');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);   g := g || jsonb_build_array(a -> 'scope_generation', a -> 'changed');\n"
         "      a := pg_temp.off('A', 'IA');   g := g || jsonb_build_array(a -> 'success', (pg_temp.srow('A') -> 'gen'));\n",
         "g = '[1, true, 1, false, 2, true, 3, true, 4, true, \"invalid_input\", 5, true, 5, false, 6, true, true, 7]'::jsonb"
         " AND pg_temp.notices('A') = '[\"level_lowered\", \"level_raised\", \"level_raised\", \"window_widened\", \"window_widened\"]'",
         "jsonb_build_object('g', g, 'notices', pg_temp.notices('A'))"),
    # a raise and every other changed call expire the caller's pending AI-app requests in the same transaction
    unit('REQ_expired_on_change', 'a jsonb; l0 boolean;',
         "      PERFORM pg_temp.ready();\n      l0 := pg_temp.req_live();\n      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n",
         f"l0 AND a {OK} AND NOT pg_temp.req_live()", "jsonb_build_object('l0', l0, 'a', a)"),
    # C-ST1: the state answer keeps schema_version 1 and its keys, and adds the level keys under settings
    unit('ST1_state_keys', 's0 jsonb; a jsonb; s1 jsonb;',
         "      s0 := pg_temp.st('A');\n      PERFORM pg_temp.ready();\n      a := pg_temp.sc('A', 'IA', 'all', 90, 46, 1);\n      s1 := pg_temp.st('A');\n",
         "s1 ->> 'schema_version' = '1' AND (SELECT array_agg(k ORDER BY k COLLATE \"C\") FROM jsonb_object_keys(s1) k) = ARRAY['active_install_id', 'current_notice_version', "
         "'entitled', 'licensed', 'organization_id', 'path', 'reason', 'schema_version', 'settings', 'storage', 'switches', 'user_id']"
         " AND (SELECT array_agg(k ORDER BY k COLLATE \"C\") FROM jsonb_object_keys(s1 -> 'settings') k) = ARRAY['accepted_at', 'enabled', 'message_scope', "
         "'message_scope_available', 'notice_version', 'purge_pending', 'scope_email_days', 'scope_generation', 'scope_notice_version', 'scope_text_days']"
         " AND s0 -> 'settings' ->> 'message_scope' = 'deal' AND s0 -> 'settings' -> 'message_scope_available' = 'false'::jsonb"
         " AND s0 -> 'settings' -> 'scope_generation' = '0'::jsonb AND s1 -> 'settings' ->> 'message_scope' = 'all'"
         " AND s1 -> 'settings' -> 'scope_text_days' = '90'::jsonb AND s1 -> 'settings' -> 'scope_email_days' = '46'::jsonb"
         " AND s1 -> 'settings' -> 'scope_generation' = '1'::jsonb AND s1 -> 'settings' -> 'message_scope_available' = 'true'::jsonb"
         " AND s1 -> 'settings' -> 'scope_notice_version' = '1'::jsonb AND s1 -> 'settings' -> 'purge_pending' = 'false'::jsonb",
         "jsonb_build_object('s0', s0 -> 'settings', 's1', s1 -> 'settings', 'a', a)"),
    # C-ST2: the reader role still reaches the state function (through its authenticated membership)
    unit('ST2_reader_role_state', 'x boolean; r text;',
         f"      x := has_function_privilege('mcp_reader', pg_catalog.to_regprocedure('{STATE_SIG}'), 'EXECUTE');\n"
         "      r := pg_temp.call_as(pg_temp.f('A'), 'SELECT public.get_my_cloud_autosave_state()', 'mcp_reader');\n",
         "x AND pg_temp.j(r) -> 'settings' ->> 'enabled' = 'true' AND pg_temp.j(r) -> 'settings' ->> 'message_scope' = 'deal'",
         "jsonb_build_object('x', x, 'r_ok', pg_temp.j(r) ? 'settings')"),
    # C-OFF-2: a turn-off at 'all' resets the level and windows and raises the generation; turned on again: 'deal'
    unit('OFF2_reset_on_turn_off', 'a jsonb; o jsonb; r0 jsonb; n jsonb; r1 jsonb;',
         "      PERFORM pg_temp.ready();\n      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      DELETE FROM public.cloud_blob_erase_runs WHERE id = pg_temp.f('RUNOK');   -- no live job: the turn-off deletes in the call\n"
         "      o := pg_temp.off('A', 'IA');\n      r0 := pg_temp.srow('A');\n      n := pg_temp.turn_on('A');\n      r1 := pg_temp.srow('A');\n",
         f"a {OK} AND o ->> 'success' = 'true' AND r0 ->> 'scope' = 'deal' AND r0 -> 'td' = 'null'::jsonb AND r0 -> 'ed' = 'null'::jsonb"
         " AND (r0 ->> 'gen')::int = 2 AND NOT (r0 ->> 'enabled')::boolean AND n ->> 'success' = 'true' AND r1 ->> 'scope' = 'deal' AND (r1 ->> 'gen')::int = 2",
         "jsonb_build_object('a', a, 'o', o, 'r0', r0, 'n', n, 'r1', r1)"),
    # C-R1 (in the call, no live erase job): a turn-off deletes the deal-less 'all' message and the linked one
    unit('R1_turn_off_deletes_in_call', 'm0 uuid; o jsonb;',
         "      m0 := pg_temp.loose('A', 'IA', 'L0', 4);\n      o := pg_temp.off('A', 'IA');\n",
         "o ->> 'success' = 'true' AND pg_temp.msgs_of('A') = 0 AND NOT EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = pg_temp.f('A'))",
         "jsonb_build_object('o_success', o -> 'success', 'left', pg_temp.msgs_of('A'))"),
    # fallback, batched (bytes above the threshold and a live run with the scope step): readers hidden at once (enabled
    # false), messages left to the purge, turning on refused purge_pending; the purge deletes them in batches, then on
    unit('PURGE1_batched_turn_off', 'o jsonb; s jsonb; n1 jsonb; pp jsonb; k int := 0; n2 jsonb; fx bigint; b0 bigint;',
         "      PERFORM pg_temp.loose('A', 'IA', 'L1', 8);\n      PERFORM pg_temp.loose('A', 'IA', 'L2', 8);\n      PERFORM pg_temp.put('IZ', '00000000-0000-0000-0000-000000000000');   -- sorts first in key order\n      PERFORM pg_temp.loose('B', 'IZ', 'LB', 1);\n"
         "      PERFORM pg_temp.run('RL', 'live', 'ok', interval '30 minutes', true);\n"
         "      fx := (SELECT count(*) FROM public.cloud_off_purges);\n      b0 := pg_temp.msgs_of('B');\n"
         "      o := pg_temp.off('A', 'IA');\n      s := pg_temp.st('A');\n      n1 := pg_temp.turn_on('A');\n"
         "      IF fx = 0 THEN\n"
         "        LOOP\n          pp := pg_temp.purge('RL', false, 500);\n          k := k + 1;\n"
         "          EXIT WHEN pp ->> 'state' IS DISTINCT FROM 'more' OR k >= 10;\n        END LOOP;\n      END IF;\n"
         "      n2 := pg_temp.turn_on('A');\n",
         "fx = 0 AND o ->> 'success' = 'true' AND s -> 'settings' ->> 'enabled' = 'false' AND s -> 'settings' -> 'purge_pending' = 'true'::jsonb"
         " AND n1 ->> 'error' = 'purge_pending' AND pp ->> 'state' = 'purged' AND k >= 2 AND pg_temp.msgs_of('A') = 0"
         " AND pg_temp.msgs_of('B') = b0 AND n2 ->> 'success' = 'true'",
         "jsonb_build_object('fx', fx, 'o_success', o -> 'success', 'pending', s -> 'settings' -> 'purge_pending', 'n1', n1, 'p_state', pp ->> 'state', 'k', k, 'n2', n2)"),
    # fallback needs the live job: above the threshold with no live run, the turn-off still deletes in the call
    unit('PURGE2_no_live_job_in_call', 'o jsonb;',
         "      PERFORM pg_temp.loose('A', 'IA', 'L3', 8);\n      PERFORM pg_temp.run('RD', 'dry_run', 'ok', interval '30 minutes', true);\n"
         "      o := pg_temp.off('A', 'IA');\n",
         "o ->> 'success' = 'true' AND pg_temp.msgs_of('A') = 0 AND NOT EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = pg_temp.f('A'))",
         "jsonb_build_object('o_success', o -> 'success', 'left', pg_temp.msgs_of('A'))"),
    # the purge refuses: an API role other than service_role (no EXECUTE), a missing run, a run of the other mode, an
    # unfinished run; the dry run counts and deletes nothing
    unit('PURGE3_refusals_and_dry_run', 'pa1 text; pa2 text; pa3 text; pa4 text; pa5 text; pf jsonb; fx bigint;',
         "      PERFORM pg_temp.loose('A', 'IA', 'L4', 1);\n      PERFORM pg_temp.run('RL', 'live', 'ok', interval '30 minutes', true);\n"
         "      PERFORM pg_temp.run('RD', 'dry_run', 'ok', interval '30 minutes', false);\n"
         "      PERFORM pg_temp.run('RU', 'live', 'ok', interval '30 minutes', false);\n"
         "      UPDATE public.cloud_blob_erase_runs SET ended_at = NULL WHERE id = pg_temp.f('RU');\n"
         "      fx := (SELECT count(*) FROM public.cloud_off_purges);\n"
         "      INSERT INTO public.cloud_off_purges (owner_user_id, bytes) VALUES (pg_temp.f('A'), 1);\n"
         "      pa1 := pg_temp.call_as(pg_temp.f('A'), format('SELECT public.cloud_off_purge(%L::uuid, false, 10)', pg_temp.s('RL')), 'authenticated');\n"
         "      pa2 := pg_temp.call_as(NULL, format('SELECT public.cloud_off_purge(%L::uuid, false, 10)', gen_random_uuid()), 'service_role');\n"
         "      pa3 := pg_temp.call_as(NULL, format('SELECT public.cloud_off_purge(%L::uuid, true, 10)', pg_temp.s('RL')), 'service_role');\n"
         "      pa4 := pg_temp.call_as(NULL, format('SELECT public.cloud_off_purge(%L::uuid, false, 10)', pg_temp.s('RU')), 'service_role');\n"
         "      pa5 := pg_temp.call_as(NULL, format('SELECT public.cloud_off_purge(%L::uuid, false, 10)', pg_temp.s('RL')), 'anon');\n"
         "      IF fx = 0 THEN pf := pg_temp.purge('RD', true, 10); END IF;\n",
         "fx = 0 AND pa1 LIKE 'ERR 42501 %' AND pa2 LIKE 'ERR 22023 %' AND pa3 LIKE 'ERR 22023 %' AND pa4 LIKE 'ERR 22023 %' AND pa5 LIKE 'ERR 42501 %'"
         " AND pf ->> 'state' = 'dry_run' AND (pf ->> 'rows')::int = 2 AND pg_temp.msgs_of('A') = 2",
         "jsonb_build_object('fx', fx, 'a', pa1 LIKE 'ERR 42501 %', 'b', pa2 LIKE 'ERR 22023 %', 'c', pa3 LIKE 'ERR 22023 %', 'd', pa4 LIKE 'ERR 22023 %', 'e', pa5 LIKE 'ERR 42501 %', 'f_state', pf ->> 'state', 'f_rows', (pf ->> 'rows')::int)"),
    # ACID: the batched turn-off is one unit (settings, purge row, deals) and the setter is one unit (level, notice,
    # request): undone together
    unit('ACID_units_undone_together', 'o jsonb; a jsonb; inner_ok boolean; gone boolean;',
         "      PERFORM pg_temp.loose('A', 'IA', 'L5', 8);\n      PERFORM pg_temp.ready();\n"
         "      BEGIN\n        a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n        o := pg_temp.off('A', 'IA');\n"
         "        inner_ok := a ->> 'ok' = 'true' AND o ->> 'success' = 'true'\n"
         "                    AND EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = pg_temp.f('A'))\n"
         "                    AND pg_temp.notices('A') = '[\"level_raised\"]' AND NOT pg_temp.req_live();\n"
         "        RAISE EXCEPTION 'undo-inner';\n"
         "      EXCEPTION WHEN OTHERS THEN IF SQLERRM <> 'undo-inner' THEN RAISE; END IF;\n      END;\n"
         "      gone := (pg_temp.srow('A') ->> 'enabled')::boolean AND pg_temp.srow('A') ->> 'scope' = 'deal' AND (pg_temp.srow('A') ->> 'gen')::int = 0\n"
         "              AND NOT EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = pg_temp.f('A'))\n"
         "              AND pg_temp.notices('A') = '[]' AND pg_temp.req_live() AND pg_temp.msgs_of('A') = 2;\n",
         "inner_ok AND gone", "jsonb_build_object('inner_ok', inner_ok, 'gone', gone)"),
    # C-R4: account deletion removes the owner's messages, notices, owed purge and settings by their own keys
    unit('R4_account_deletion', 'a jsonb;',
         "      PERFORM pg_temp.ready();\n      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n      PERFORM pg_temp.loose('A', 'IA', 'L6', 1);\n"
         "      INSERT INTO public.cloud_off_purges (owner_user_id, bytes) VALUES (pg_temp.f('A'), 1);\n"
         "      DELETE FROM public.organization_members WHERE user_id = pg_temp.f('A');\n      DELETE FROM auth.users WHERE id = pg_temp.f('A');\n",
         f"a {OK} AND pg_temp.msgs_of('A') = 0 AND pg_temp.notices('A') = '[]'"
         " AND NOT EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = pg_temp.f('A'))",
         "jsonb_build_object('a', a, 'left', pg_temp.msgs_of('A'))"),
    # notice drain (service_role): the claim leases the due row, done marks it sent (other owners' due rows counted first)
    unit('NOTICE_claim_done', 'a jsonb; fx bigint; nc text; nid uuid; att int; nd text;',
         "      PERFORM pg_temp.ready();\n"
         "      fx := (SELECT count(*) FROM public.cloud_account_notices n WHERE n.status = 'due');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      IF fx = 0 THEN nc := pg_temp.call_as(NULL, 'SELECT public.cloud_account_notice_claim(10)', 'service_role'); END IF;\n"
         "      SELECT n.id, n.attempts INTO nid, att FROM public.cloud_account_notices n WHERE n.user_id = pg_temp.f('A');\n"
         "      nd := pg_temp.call_as(NULL, format('SELECT public.cloud_account_notice_done(%L::uuid, %s, %L, NULL)', nid, att, 'sent'), 'service_role');\n",
         "fx = 0 AND nc IS NOT NULL AND jsonb_array_length(pg_temp.j(nc)) = 1 AND att = 1 AND nd = 'true'"
         " AND (SELECT n.status FROM public.cloud_account_notices n WHERE n.id = nid) = 'sent'",
         "jsonb_build_object('fx', fx, 'claimed', jsonb_array_length(pg_temp.j(nc)), 'att', att, 'done', nd = 'true')"),
    # C-GRANT-1 (in the database): EXECUTE of every new or replaced function; no API privilege on the new tables; no
    # column write on the new columns (SF-1)
    unit('GRANT1_privileges', 'bad text[];',
         "      SELECT array_agg(x.k) INTO bad FROM (VALUES\n"
         + ',\n'.join(f"        ('{n} {r}', has_function_privilege('{r}', pg_catalog.to_regprocedure('{FN[n][0]}'), 'EXECUTE') = {'true' if r == FN[n][2] else 'false'})"
                      for n in FN for r in ('public', 'anon', 'authenticated', 'service_role'))
         + ",\n"
         + ',\n'.join(f"        ('{t} {r}', NOT has_table_privilege('{r}', 'public.{t}', 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'))"
                      for t in NEW_TABLES for r in ('anon', 'authenticated', 'service_role'))
         + ",\n"
         + ',\n'.join(f"        ('{t}.{c} {r}', NOT has_column_privilege('{r}', 'public.{t}', '{c}', 'INSERT') AND NOT has_column_privilege('{r}', 'public.{t}', '{c}', 'UPDATE'))"
                      for t, c, _ in NEW_COLS for r in ('anon', 'authenticated', 'service_role'))
         + ") x(k, ok) WHERE x.ok IS NOT TRUE;\n",
         "bad IS NULL", "to_jsonb(bad)"),
]
UNIT_NAMES = [re.search(r"res \|\| jsonb_build_object\('(\w+)'", u).group(1) for u in UNITS]

# ------------------------------------------------------------------------------------------------ mutants
# Each is created directly after the migration text (the migration's post-check would refuse it). (function, anchor,
# replacement, what it models, the units that must turn red)
MUTANTS = {
    'gate_noflag': ('_cloud_message_scope_gate', "IF NEW.message_scope = 'all' AND current_setting('keepr.scope_setter', true) = 'on' THEN",
                    "IF NEW.message_scope = 'all' THEN", 'the gate allows level all without the setter flag', ['G0_gate_flag']),
    'flag_left_on': ('set_my_cloud_message_scope', "  PERFORM set_config('keepr.scope_setter', 'off', true);                                                 /*SCOPE:flag_off*/\n",
                     '', 'the setter leaves the flag on', ['G0b_flag_off_after_setter']),
    'ready_noswitch': ('_cloud_scope_ready', "coalesce((SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id), false)\n         AND ",
                       '', 'the gate without the release switch', ['G1_switch_off']),
    'live_nostep': ('_cloud_erase_job_live', "\n                    AND r.scope_step_at IS NOT NULL", '',
                    'a live run taken as evidence without the scope step', ['G2_step_required']),
    'live_24h': ('_cloud_erase_job_live', "interval '2 hours'", "interval '24 hours'", 'stale evidence (24 h)', ['G3_age_mode_outcome']),
    'live_nomode': ('_cloud_erase_job_live', "r.mode = 'live' AND ", '', 'dry-run evidence accepted', ['G3_age_mode_outcome']),
    'ready_nocoalesce': ('_cloud_scope_ready', "coalesce((SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id), false)",
                         "(SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id)", 'a missing switch row reads NULL',
                         ['G5_switch_row_missing']),
    'active_copy': ('set_my_cloud_message_scope', "AND (s.active_install_id IS NULL OR p_source_install_id IS DISTINCT FROM s.active_install_id) THEN",
                    "AND s.active_install_id IS NOT NULL AND p_source_install_id IS DISTINCT FROM s.active_install_id THEN",
                    'the turn-off rule copied: no active computer lets any computer raise', ['G4_active_computer']),
    'lower_gated': ('set_my_cloud_message_scope', "  IF v_raise OR v_widen THEN                                                                             /*SCOPE:gated*/",
                    "  IF v_raise OR v_widen OR v_lower OR v_narrow THEN", 'lower and narrow gated like a raise', ['G4_active_computer']),
    'imp_late': ('set_my_cloud_message_scope',
                 [("  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                                  /*SCOPE:impersonating*/\n"
                   "    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');\n  END IF;\n", ''),
                  ("   WHERE r.claimed_by = v_uid AND r.status = 'pending' AND r.expires_at > now();\n",
                   "   WHERE r.claimed_by = v_uid AND r.status = 'pending' AND r.expires_at > now();\n"
                   "  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN\n    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');\n  END IF;\n")],
                 None, 'the support-session check moved below the request expiry (a write before the refusal)', ['SET_IMP_refused_before_write']),
    'notice_on_repeat': ('set_my_cloud_message_scope', "  IF NOT (v_raise OR v_lower OR v_widen OR v_narrow) THEN                                                /*SCOPE:unchanged*/\n",
                         "  IF NOT (v_raise OR v_lower OR v_widen OR v_narrow) THEN\n    INSERT INTO public.cloud_account_notices (user_id, kind) VALUES (v_uid, 'level_raised');\n",
                         'a notice written for a repeated call', ['NOT1_GEN_sequence']),
    'gen_not_raised': ('set_my_cloud_message_scope', 'scope_generation = x.scope_generation + 1, updated_at = now()',
                       'scope_generation = x.scope_generation, updated_at = now()', 'the setter does not raise the generation',
                       ['NOT1_GEN_sequence', 'SET_IMP_refused_before_write', 'ST1_state_keys']),
    'off_gen_kept': ('set_my_cloud_autosave', "           scope_generation = x.scope_generation + 1\n", "           scope_generation = x.scope_generation\n",
                     'a turn-off keeps the generation', ['OFF2_reset_on_turn_off', 'NOT1_GEN_sequence']),
    'off_no_reset': ('set_my_cloud_autosave', "       SET message_scope = 'deal', scope_text_days = NULL, scope_email_days = NULL,\n",
                     "       SET scope_text_days = x.scope_text_days, scope_email_days = x.scope_email_days,\n",
                     'a turn-off keeps the level and windows', ['OFF2_reset_on_turn_off']),
    'off_no_delete': ('set_my_cloud_autosave', '    IF NOT v_batched THEN\n      DELETE FROM public.cloud_messages', '    IF false THEN\n      DELETE FROM public.cloud_messages',
                      'a turn-off leaves the messages', ['R1_turn_off_deletes_in_call', 'PURGE2_no_live_job_in_call']),
    'on_no_purge_check': ('set_my_cloud_autosave', "    IF FOUND THEN\n      RETURN jsonb_build_object('success', false, 'error', 'purge_pending');\n    END IF;\n", '',
                          'turning on while a purge is owed', ['PURGE1_batched_turn_off']),
    'batched_no_job': ('set_my_cloud_autosave', ' AND public._cloud_erase_job_live();', ';',
                       'the batched path without a live erase job', ['PURGE2_no_live_job_in_call', 'R1_turn_off_deletes_in_call']),
    'purge_all_owners': ('cloud_off_purge',
                         [("        FROM public.cloud_messages m\n       WHERE m.owner_user_id = v_owner\n", "        FROM public.cloud_messages m\n"),
                          ("     WHERE m.id = c.id AND m.owner_user_id = v_owner AND (c.n = 1 OR c.run <= v_cap);",
                           "     WHERE m.id = c.id AND (c.n = 1 OR c.run <= v_cap);")],
                         None, 'the purge batch not keyed by the owner (another owner\'s row, first in key order, is deleted)',
                         ['PURGE1_batched_turn_off']),
}


def mutant_stmt(k):
    fn, anchor, repl, _w, _u = MUTANTS[k]
    s = STMT[fn]
    for a, b in (anchor if isinstance(anchor, list) else [(anchor, repl)]):
        once(s, a, f'mutant {k}')
        s = s.replace(a, b)
    return s


MUT_MD5 = {k: md5(body(mutant_stmt(k))) for k in MUTANTS}
for _k, _m in MUT_MD5.items():
    assert _m != BODY_MD5[MUTANTS[_k][0]], _k
    assert set(MUTANTS[_k][4]) <= set(UNIT_NAMES), _k


def mutant_block(k):
    fn = MUTANTS[k][0]
    return (f"-- MUTANT {k}: {MUTANTS[k][3]}. Created directly after the migration text (its post-check would refuse it).\n"
            + mutant_stmt(k) + f"""
DO $mut$
BEGIN
  IF (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('{FN[fn][0]}')) IS DISTINCT FROM '{MUT_MD5[k]}' THEN
    RAISE EXCEPTION 'MUTANT {k} NOT APPLIED';
  END IF;
END
$mut$;
""")


def controls(mode):
    mut = mutant_block(mode) if mode in MUTANTS else ''
    what = 'the migration text, then units' if mode == 'fix' else f'the migration text, mutant {mode}, then units'
    return (head(f'controls-{mode}', what) + rd(HELPERS) + MIGRATION + '\n' + FIXTURE + mut
            + "DO $units$\nDECLARE res jsonb := '{}'::jsonb;\nBEGIN\n" + ''.join(UNITS)
            + f"  RAISE EXCEPTION 'S3A_CONTROLS %', jsonb_build_object('mode', '{mode}', 'units', res)::text;\nEND\n$units$;\n")


# C6: the migration's own checks, broken one at a time. Each must be refused; 'clean' must pass its post-check.
C6 = {
    'grant_setter_anon': ('GRANT EXECUTE ON FUNCTION public.set_my_cloud_message_scope(uuid, uuid, text, integer, integer, integer) TO authenticated;\n',
                          'GRANT EXECUTE ON FUNCTION public.set_my_cloud_message_scope(uuid, uuid, text, integer, integer, integer) TO authenticated;\n'
                          'GRANT EXECUTE ON FUNCTION public.set_my_cloud_message_scope(uuid, uuid, text, integer, integer, integer) TO anon;\n'),
    'grant_purge_authenticated': ('GRANT EXECUTE ON FUNCTION public.cloud_off_purge(uuid, boolean, integer) TO service_role;\n',
                                  'GRANT EXECUTE ON FUNCTION public.cloud_off_purge(uuid, boolean, integer) TO service_role, authenticated;\n'),
    'helper_public': ('REVOKE ALL ON FUNCTION public._cloud_scope_ready() FROM PUBLIC, anon, authenticated, service_role;\n', ''),
    'notices_rls_off': ('ALTER TABLE public.cloud_account_notices ENABLE ROW LEVEL SECURITY;\n', ''),
    'purges_select_authenticated': ('REVOKE TRUNCATE ON TABLE public.cloud_off_purges FROM anon, authenticated;\n',
                                    'REVOKE TRUNCATE ON TABLE public.cloud_off_purges FROM anon, authenticated;\nGRANT SELECT ON TABLE public.cloud_off_purges TO authenticated;\n'),
    'column_write_authenticated': ('REVOKE TRUNCATE ON TABLE public.cloud_off_purges FROM anon, authenticated;\n',
                                   'REVOKE TRUNCATE ON TABLE public.cloud_off_purges FROM anon, authenticated;\nGRANT UPDATE (scope_generation) ON public.cloud_autosave_settings TO authenticated;\n'),
    'purge_names_settings': ("    v_state := 'dry_run';\n", "    v_state := 'dry_run';\n    PERFORM 1 FROM public.cloud_autosave_settings x WHERE x.user_id = v_owner;\n"),
    'setter_not_definer': ('RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = \'\' AS $f$\nDECLARE v_uid uuid := auth.uid(); s record;',
                           'RETURNS jsonb LANGUAGE plpgsql VOLATILE SET search_path = \'\' AS $f$\nDECLARE v_uid uuid := auth.uid(); s record;'),
    'step_written_elsewhere': ("  PERFORM set_config('keepr.scope_setter', 'off', true);                                                 /*SCOPE:flag_off*/\n",
                               "  PERFORM set_config('keepr.scope_setter', 'off', true);                                                 /*SCOPE:flag_off*/\n"
                               "  UPDATE public.cloud_blob_erase_runs SET scope_step_at = now() WHERE false;\n"),
    'run_twice': None,
}


def c6_text(variant):
    if variant == 'clean':
        return MIGRATION
    if variant == 'run_twice':
        return MIGRATION + '\n' + MIGRATION
    a, b = C6[variant]
    once(MIGRATION, a, f'c6 {variant}')
    return MIGRATION.replace(a, b)


def c6(variant):
    t = c6_text(variant)
    if variant == 'clean':
        return (head('c6-clean', 'the migration text unchanged: its post-check must pass') + t
                + "DO $c6$ BEGIN RAISE EXCEPTION 'S3A_C6 clean: post-check passed'; END $c6$;\n")
    assert t != MIGRATION
    return (head(f'c6-{variant}', f"the migration text with one change ({variant}): the migration must refuse it") + t
            + f"DO $c6$ BEGIN RAISE EXCEPTION 'S3A_C6 {variant}: NOT REFUSED (the migration accepted the change)'; END $c6$;\n")


C6_VARIANTS = ['clean'] + list(C6)
# the post-check key (or pre-check text) each variant must name, besides any other row it turns red
C6_EXPECT = {
    'grant_setter_anon': 'set_my_cloud_message_scope execute anon',
    'grant_purge_authenticated': 'cloud_off_purge execute authenticated',
    'helper_public': '_cloud_scope_ready execute public',
    'notices_rls_off': 'cloud_account_notices rls',
    'purges_select_authenticated': 'cloud_off_purges no privilege authenticated',
    'column_write_authenticated': 'cloud_autosave_settings.scope_generation no write authenticated',
    'purge_names_settings': 'cloud_off_purge names none of the 19',
    'setter_not_definer': 'set_my_cloud_message_scope definer owner config',
    'step_written_elsewhere': 'bodies naming scope_step_at',
    'run_twice': f'BACKLOG-4271 S3-A {V}: the database is not at the state this migration needs',
}
assert set(C6_EXPECT) == set(C6)

ROLLBACK_STAGE = (head('rollback', 'the apply file, then the rollback file, then a read') + APPLY + '\n' + ROLLBACK + f"""
DO $rb$
BEGIN
  RAISE EXCEPTION 'S3A_ROLLBACK %', jsonb_build_object(
    'bodies', (SELECT jsonb_object_agg(x.s, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.s)))
                 FROM (VALUES {', '.join(f"('{s}')" for s in OLD)}) x(s)),
    'ledger', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V}'),
    'tables', (SELECT count(*) FROM unnest(ARRAY['cloud_account_notices', 'cloud_off_purges']) c WHERE pg_catalog.to_regclass('public.' || c) IS NOT NULL))::text;
END
$rb$;
""")
ROLLBACK_ALONE = (head('rollback-alone', 'the rollback file alone, on the database as it is: its pre-check must refuse') + ROLLBACK
                  + "DO $rb$ BEGIN RAISE EXCEPTION 'S3A_ROLLBACK_ALONE NOT REFUSED'; END $rb$;\n")
# the rollback after a turn-off left a purge owed: its pre-check must refuse (data the rollback would strand)
ROLLBACK_OWED = (head('rollback-owed', 'apply, an owed purge row, then the rollback file: its pre-check must refuse') + APPLY + '\n'
                 + rd(HELPERS) + FIXTURE
                 + "INSERT INTO public.cloud_off_purges (owner_user_id, bytes) VALUES (pg_temp.f('A'), 1);\n" + ROLLBACK
                 + "DO $rb$ BEGIN RAISE EXCEPTION 'S3A_ROLLBACK_OWED NOT REFUSED'; END $rb$;\n")

# ------------------------------------------------------------------------------------------------ two sessions
# Setter vs turn-off on one owner (C-RACE-5'), both orders. Session 1 holds the settings row (its call made, then a
# bounded wait until session 2 is seen blocked on it), then ends in RAISE: nothing commits. Session 2 makes the other
# call, waits on the row, and answers after session 1 rolls back. The pair proves the two calls serialise on the
# settings row with no deadlock; the commit-order outcome is not part of this pair. Setup and teardown commit the
# fixture owner (marker email, dry-run database only).
TS_SETUP = (head('ts-setup', 'two-session setup: COMMITS one fixture owner with Keepr Cloud on, the release switch row as it was')
            .replace('ONE call that ends in RAISE: the transaction rolls back and nothing persists.',
                     'ONE call that COMMITS the two-session fixture owner (teardown removes it).')
            + rd(HELPERS).replace('ON COMMIT DROP', 'ON COMMIT DROP') + FIXTURE.split('DO $fx$')[0] + """DO $tsfx$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['A', 'O', 'IA']) x;
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (pg_temp.f('A'), 'fx4271s3a-race@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000',
          '{"provider":"email"}', '{}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (pg_temp.f('A'), 'fx4271s3a-race@example.test', 'email', pg_temp.s('A'), 'Fixture S3A race') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('O'), 'Fixture S3A race', 'fx4271s3a-race');
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
  VALUES (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('A'), 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('O'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{"cloud_autosave_assignable":{"enabled":true}}');
  SET LOCAL session_replication_role = origin;
  PERFORM set_config('fx.O', pg_temp.s('O'), true);
  PERFORM set_config('fx.u', pg_temp.s('A'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, '""" + lit(ASSIGN) + """', 'service_role'));
  PERFORM pg_temp.fx_check('assign', r ->> 'state' = 'assigned', r);
  INSERT INTO public.cloud_autosave_settings (user_id, enabled, notice_version, accepted_at, enabled_at)
  VALUES (pg_temp.f('A'), true, public._cloud_autosave_current_notice_version(), now(), now());
  PERFORM pg_temp.fx_check('fixture', (SELECT enabled FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('A')), NULL);
END
$tsfx$;
SELECT 'S3A_TS_SETUP done' AS result;
""")
TS_TEARDOWN = (head('ts-teardown', 'two-session teardown: COMMITS the removal of the fixture owner')
               .replace('ONE call that ends in RAISE: the transaction rolls back and nothing persists.',
                        'ONE call that COMMITS the removal of the two-session fixture owner.')
               + """-- the order of backlog-4271-m1/races/race-teardown.sql: the organization first (its members, plans and add-ons go by
-- its cascades), then the account and its public.users row, then the organization's billing log rows
CREATE TEMP TABLE t_org ON COMMIT DROP AS SELECT o.id FROM public.organizations o WHERE o.slug = 'fx4271s3a-race';
DELETE FROM public.organizations WHERE id IN (SELECT id FROM t_org);
DELETE FROM auth.users WHERE email = 'fx4271s3a-race@example.test';
DELETE FROM public.users WHERE email = 'fx4271s3a-race@example.test';
DELETE FROM public.billing_change_log WHERE organization_id IN (SELECT id FROM t_org);
SELECT 'S3A_TS_TEARDOWN ' || (SELECT count(*) FROM auth.users WHERE email = 'fx4271s3a-race@example.test')::text AS result;
""")
_TS_UID = "(SELECT u.id FROM auth.users u WHERE u.email = 'fx4271s3a-race@example.test')"
TS_CALL = {
    'setter': ("format('SELECT to_jsonb(public.set_my_cloud_message_scope(%L::uuid, NULL::uuid, %L, NULL::integer, NULL::integer, NULL::integer))', v_uid, 'deal')"),
    'off': ("format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, NULL::uuid))', v_uid)"),
}


def ts_session(order, which):
    """order: 'off-first' (session 1 turns off, session 2 sets the level) or 'setter-first'; which: 1 or 2"""
    first, second = ('off', 'setter') if order == 'off-first' else ('setter', 'off')
    call = TS_CALL[first if which == 1 else second]
    k1, k2 = (427101, 427102) if order == 'off-first' else (427103, 427104)
    hold = f"""  -- hold: wait (at most 15 s) until a backend is blocked by this one
  t0 := clock_timestamp();
  LOOP
    SELECT x.pid INTO other FROM pg_catalog.pg_stat_activity x WHERE pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(x.pid)) LIMIT 1;
    EXIT WHEN other IS NOT NULL OR clock_timestamp() - t0 > interval '15 seconds';
    PERFORM pg_sleep(0.05);
  END LOOP;
  IF other IS NOT NULL THEN PERFORM pg_sleep(1.0); END IF;   -- session 2 waits at least this long on the settings row
  RAISE EXCEPTION 'S3A_TS_S1 %', jsonb_build_object('order', '{order}', 'answer_ok', a IS NOT NULL AND (a ->> 'ok' = 'true' OR a ->> 'success' = 'true'),
                                                    'seen_blocked', other IS NOT NULL, 'held_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int)::text;""" if which == 1 else f"""  -- wait (at most 15 s) for session 1's advisory lock, then call; the call waits on the settings row
  t0 := clock_timestamp();
  LOOP
    EXIT WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k1} AND l.granted AND l.pid <> pg_backend_pid())
           OR clock_timestamp() - t0 > interval '15 seconds';
    PERFORM pg_sleep(0.05);
  END LOOP;
  seen := EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k1} AND l.granted AND l.pid <> pg_backend_pid());
  t0 := clock_timestamp();
  SET LOCAL lock_timeout = '20s';
  a := pg_temp.j(pg_temp.call_as(v_uid, {call}, 'authenticated'));
  RAISE EXCEPTION 'S3A_TS_S2 %', jsonb_build_object('order', '{order}', 'saw_session1', seen, 'waited_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int,
                                                    'answer_ok', a ->> 'ok' = 'true' OR a ->> 'success' = 'true', 'error', a ->> 'error')::text;"""
    pre = "  a := pg_temp.j(pg_temp.call_as(v_uid, " + call + ", 'authenticated'));\n" if which == 1 else ''
    return (head(f'ts-{order}-s{which}', f"two-session pair {order}, session {which} (rolled back)") + rd(HELPERS)
            + f"""DO $ts$
DECLARE v_uid uuid := {_TS_UID}; a jsonb; t0 timestamptz; other int; seen boolean;
BEGIN
  IF v_uid IS NULL OR current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'S3A_TS_REFUSED fixture owner missing or not READ COMMITTED';
  END IF;
{pre}  PERFORM pg_advisory_xact_lock({k1 if which == 1 else k2});
{hold}
END
$ts$;
""")


TS_FILES = {'two-session/ts-setup.sql': TS_SETUP, 'two-session/ts-teardown.sql': TS_TEARDOWN}
for _o in ('off-first', 'setter-first'):
    for _w in (1, 2):
        TS_FILES[f'two-session/ts-{_o}-s{_w}.sql'] = ts_session(_o, _w)

# ------------------------------------------------------------------------------------------------ the reporter
MARKERS = {'r0': 'S3A_R0', 'controls': 'S3A_CONTROLS', 'c6': 'S3A_C6', 'rollback': 'S3A_ROLLBACK', 'rollback-alone': None,
           'rollback-owed': None}


def message_of(raw):
    """the dry-run sender's answer: first line {"message": "Failed to run sql query: ERROR:  <state>: <text>\\nCONTEXT..."}
    -> (sqlstate, text) or (None, why)"""
    line = raw.splitlines()[0] if raw.strip() else ''
    try:
        msg = json.loads(line)['message']
    except (ValueError, KeyError, TypeError):
        return None, 'not an error answer (a success answer COMMITTED, or a lost answer): ' + line[:160]
    m = re.match(r'Failed to run sql query: ERROR:  ([0-9A-Z]{5}): (.*?)(?:\nCONTEXT:|\n|$)', msg, re.S)
    if not m:
        return None, 'unrecognised error answer: ' + msg[:160]
    return m.group(1), m.group(2)


def report(raw, stage):
    """-> (ok, line)"""
    st, text = message_of(raw)
    if st is None:
        return False, f'NOT OK {stage}: {text}'
    if stage.startswith('controls-'):
        mode = stage[len('controls-'):]
        if st != 'P0001' or not text.startswith('S3A_CONTROLS '):
            return False, f'NOT OK {stage}: {st} {text[:200]}'
        try:
            res = json.loads(text[len('S3A_CONTROLS '):])
        except ValueError:
            return False, f'NOT OK {stage}: the answer is not complete JSON'
        units = res.get('units', {})
        if res.get('mode') != mode or sorted(units) != sorted(UNIT_NAMES):
            return False, f'NOT OK {stage}: mode {res.get("mode")} units {sorted(set(UNIT_NAMES) ^ set(units))}'
        red = sorted(k for k, v in units.items() if v != 'PASS')
        if mode == 'fix':
            return (not red), (f'OK {stage}: {len(units)} units PASS' if not red else f'NOT OK {stage}: red {red}')
        want = MUTANTS[mode][4]
        missed = sorted(set(want) - set(red))
        return (not missed), (f'OK {stage}: mutant caught by {red}' if not missed else f'NOT OK {stage}: mutant not caught by {missed} (red {red})')
    if stage.startswith('c6-'):
        v = stage[len('c6-'):]
        if v == 'clean':
            ok = st == 'P0001' and text.startswith('S3A_C6 clean: post-check passed')
        else:
            ok = st == 'P0001' and v in C6_EXPECT and C6_EXPECT[v] in text and ('POST-CHECK ' + V + ' FAILED' in text or 'BACKLOG-4271 S3-A ' + V in text)
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st} {text[:200]}')
    if stage == 'rollback':
        if st != 'P0001' or not text.startswith('S3A_ROLLBACK {'):
            return False, f'NOT OK {stage}: {st} {text[:200]}'
        r = json.loads(text[len('S3A_ROLLBACK '):])
        ok = r.get('bodies') == OLD_MD5 and r.get('ledger') is False and r.get('tables') == 0
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {r}')
    if stage in ('rollback-alone', 'rollback-owed'):
        ok = st == 'P0001' and 'ROLLBACK ' + V + ' REFUSED' in text
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st} {text[:200]}')
    if stage == 'r0':
        ok = st == 'P0001' and text.startswith('S3A_R0 {')
        return ok, (f'OK {stage}: {text[7:300]}' if ok else f'NOT OK {stage}: {st} {text[:200]}')
    return False, f'NOT OK {stage}: unknown stage'


def pair(s1_raw, s2_raw, order):
    """two-session verdict -> (ok, line). Any non-error answer is an incident (a session committed)."""
    out = []
    for raw, mk in ((s1_raw, 'S3A_TS_S1 '), (s2_raw, 'S3A_TS_S2 ')):
        st, text = message_of(raw)
        if st is None:
            return False, f'NOT OK pair {order}: {mk.strip()} {text}'
        if st != 'P0001' or not text.startswith(mk + '{'):
            return False, f'NO RESULT pair {order}: {mk.strip()} answered {st} {text[:160]}'
        try:
            out.append(json.loads(text[len(mk):]))
        except ValueError:
            return False, f'NO RESULT pair {order}: {mk.strip()} answer is not complete JSON'
    a, b = out
    if a.get('order') != order or b.get('order') != order:
        return False, f'NOT OK pair {order}: answers of another pair'
    if not (a.get('answer_ok') and a.get('seen_blocked')):
        return False, f'NO RESULT pair {order}: session 1 did not see session 2 blocked ({a})'
    if not b.get('saw_session1'):
        return False, f'NO RESULT pair {order}: session 2 never saw session 1 ({b})'
    if not (b.get('answer_ok') and isinstance(b.get('waited_ms'), int) and b['waited_ms'] >= 900):
        return False, f'NOT OK pair {order}: session 2 {b}'
    return True, f'OK pair {order}: session 2 waited {b["waited_ms"]} ms on the settings row and answered after session 1 let go'


# ------------------------------------------------------------------------------------------------ outputs
def readme():
    return f"""# BACKLOG-4271 step 3, S3-A part 1: migration {V} (message level setting)

Generated by `gen.py` from `lib/ddl.sql`, `lib/functions.sql` and the migrations that last wrote the replaced functions.
Do not hand-edit any file here or the migration. `python3 gen.py check` regenerates in memory and fails on any
difference.

**Not run on any database yet.** Every stage below is written; the run list is in the S3-A PR-1 hand-over on the tracker.

**Threshold:** {'PLACEHOLDER. `THRESHOLD = None` in gen.py; the migration carries `' + PLACEHOLDER_MARK + '` and its pre-check refuses every database but the dry-run database. The S3-A volume measurement sets it before merge.' if THRESHOLD is None else f'{THRESHOLD} bytes.'}

| File | What |
|---|---|
| `../../migrations/{V}_{NAME}.sql` | the migration: pre-check, columns, two tables, eleven functions, post-check |
| `apply-{V}.sql` | the migration text unchanged, then its ledger row (one call) |
| `rollback-{V}.sql` | the three replaced statements back byte for byte, the new objects dropped, the ledger row removed |
| `harness-s3a-r0.sql` | read only: bodies, ledger, switches, live runs, fixture count |
| `harness-s3a-controls-<mode>.sql` | fixture, the migration text, a mutant (every mode but `fix`), the units |
| `harness-s3a-c6-<variant>.sql` | the migration text with one change: the migration must refuse it (`clean` must pass) |
| `harness-s3a-rollback.sql` | apply, rollback, read |
| `harness-s3a-rollback-alone.sql`, `harness-s3a-rollback-owed.sql` | the rollback must refuse (not applied; a purge owed) |
| `two-session/ts-setup.sql`, `ts-teardown.sql` | COMMIT the two-session fixture owner and remove it |
| `two-session/ts-<order>-s<n>.sql` | setter and turn-off on one owner, both orders; rolled back |

Every `harness-s3a-*` stage and every session file is one call that ends in RAISE: nothing persists. A call that
answers success committed: stop and report. Every file refuses the hosted test database and needs the dry-run
database's marker.

Bodies (md5 of the text between the dollar quotes):

{chr(10).join(f'- `{n}`: `{BODY_MD5[n]}`' + (f' (replaces `{OLD_MD5[FN[n][0]]}`)' if FN[n][0] in OLD else '') for n in FN)}

Units: {', '.join(f'`{u}`' for u in UNIT_NAMES)}.

Mutants (`MUTANTS` in gen.py; the units each must turn red):

{chr(10).join(f'- `{k}` ({MUTANTS[k][0]}, md5 `{MUT_MD5[k]}`): {MUTANTS[k][3]} -> {", ".join(MUTANTS[k][4])}' for k in MUTANTS)}

C6 variants: {', '.join(f'`{v}`' for v in C6_VARIANTS)}.

Declaration: the stage files of `backlog-4271-m1`, `backlog-4271-m2`, `backlog-4271-w`, `backlog-4263-pr11` and
`backlog-4263-sync2-s1` that pin a body this migration replaces (`git grep -l` of the three old md5s above) describe the
database before {V}; they are not sent to a database that holds it.
"""


OUTS = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK,
        f'{REL}/harness-s3a-r0.sql': R0, f'{REL}/harness-s3a-rollback.sql': ROLLBACK_STAGE,
        f'{REL}/harness-s3a-rollback-alone.sql': ROLLBACK_ALONE, f'{REL}/harness-s3a-rollback-owed.sql': ROLLBACK_OWED}
for _m in ['fix'] + list(MUTANTS):
    OUTS[f'{REL}/harness-s3a-controls-{_m}.sql'] = controls(_m)
for _v in C6_VARIANTS:
    OUTS[f'{REL}/harness-s3a-c6-{_v}.sql'] = c6(_v)
for _p, _t in TS_FILES.items():
    OUTS[f'{REL}/{_p}'] = _t
OUTS[f'{REL}/README.md'] = readme()


# ------------------------------------------------------------------------------------------------ static rules and selftest
def static_problems(outs):
    bad = []
    for p, t in outs.items():
        if not p.endswith('.sql') or not p.startswith(REL + '/') or os.path.basename(p).startswith(('apply-', 'rollback-')):
            continue
        if t.count('/*REFUSE:hosted*/') != 1 or t.count(NAS_MARKER) < 1 or '53a385187695375e2e8695625a20a77a' in t:
            bad.append(f'{p}: guard')
        if re.search(r'(?im)^\s*(COMMIT|ROLLBACK|BEGIN\s*;|SAVEPOINT)\b', t):
            bad.append(f'{p}: transaction control')
        if re.search(r'(?i)\b(transaction_timeout|idle_in_transaction_session_timeout|idle_session_timeout|pg_terminate_backend)\b', t):
            bad.append(f'{p}: session-ending setting')
        if re.search(r"(?i)\bWHEN\s+(query_canceled|operator_intervention)\b|SQLSTATE\s*'57(000|014)'", t):
            bad.append(f'{p}: a handler catches the cancel')
        last_do = t[t.rindex('\nDO $'):] if '\nDO $' in t else ''
        commits = 'two-session/ts-setup' in p or 'two-session/ts-teardown' in p
        if not commits and ("RAISE EXCEPTION 'S3A_" not in last_do or not t.rstrip().endswith('$;')):
            bad.append(f'{p}: does not end in its RAISE')
        if commits and "RAISE EXCEPTION 'S3A_" in t[-300:]:
            bad.append(f'{p}: a committing file ends in a RAISE')
    m = outs[MIG]
    if THRESHOLD is None and (m.count(PLACEHOLDER_MARK) != 2 or NAS_MARKER not in m):
        bad.append('migration: placeholder without its refusal')
    if THRESHOLD is not None and (PLACEHOLDER_MARK in m or NAS_MARKER in m):
        bad.append('migration: threshold set but the placeholder refusal remains')
    if re.search(r'(?i)\bCONCURRENTLY\b|\bVACUUM\b|ALTER TYPE \S+ ADD VALUE', m):
        bad.append('migration: a statement that cannot run in a transaction')
    return bad


# transcribed from real dry-run database answers of backlog-4273-req stages (scratchpad/4271/handtest-fixes/pr2/,
# first line of each *.answer.txt; random fixture ids replaced by zero ids where they occur)
REAL = {
    'controls-fix-v2': '{"message": "Failed to run sql query: ERROR:  P0001: CONTROLS-ANSWER {\\"meta\\": {\\"mode\\": \\"fix\\", \\"apply_op_md5\\": \\"578937ce684aca20cc9c7d6d6c4bd71c\\"}, \\"units\\": {\\"R1_ai_add_required\\": \\"PASS\\", \\"R6_pull_row_required\\": \\"PASS\\", \\"R8_locked_deal_no_row\\": \\"PASS\\", \\"R3_replay_same_request\\": \\"PASS\\", \\"R7_chatgpt_add_required\\": \\"PASS\\", \\"R2_open_required_counters\\": \\"PASS\\", \\"R4_desktop_adds_unchanged\\": \\"PASS\\", \\"ACID_A_add_history_seq_together\\": \\"PASS\\", \\"ACID_B_desktop_edit_after_ai_add\\": \\"PASS\\", \\"R5_remove_restore_keeps_required\\": \\"PASS\\", \\"R9_cloud_user_direct_not_required\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 161 at RAISE\\n"}\n',
    'c6-clean': '{"message": "Failed to run sql query: ERROR:  P0001: C6-ANSWER clean: post-check passed, body 578937ce684aca20cc9c7d6d6c4bd71c\\nCONTEXT:  PL/pgSQL function inline_code_block line 1 at RAISE\\n"}\nkt-sql: HTTP 400\n',
    # backlog-4271-w two-session pair, session 1 (scratchpad/4271/k5/nas/w4-pristine-a.out, first line)
    'wbp-s1': '{"message": "Failed to run sql query: ERROR:  P0001: WBP_S1 {\\"seen\\": true, \\"s2_pid\\": 21563, \\"held_ms\\": 1998, \\"released\\": true, \\"seen_after_ms\\": 24, \\"tuple_lock_on\\": \\"public.cloud_autosave_settings\\"}\\nCONTEXT:  PL/pgSQL function inline_code_block line 51 at RAISE\\n"}\n',
    'c6-grant_added': '{"message": "Failed to run sql query: ERROR:  P0001: POST-CHECK 20261207100000 FAILED: {no_execute,proacl} (now {\\"proacl\\": [\\"postgres=X/postgres\\", \\"authenticated=X/postgres\\"], \\"proowner\\": \\"postgres\\", \\"proconfig\\": [\\"search_path=\\\\\\"\\\\\\"\\"]}, before {\\"proacl\\": [\\"postgres=X/postgres\\"], \\"proowner\\": \\"postgres\\", \\"proconfig\\": [\\"search_path=\\\\\\"\\\\\\"\\"]})\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}\nkt-sql: HTTP 400\n',
}


def envelope(real_key, old_marker_payload, new_text):
    """a real answer with its payload text replaced: same transport shape, this folder's marker and payload"""
    line = REAL[real_key].splitlines()[0]
    msg = json.loads(line)['message']
    assert old_marker_payload in msg, real_key
    return json.dumps({'message': msg.replace(old_marker_payload, new_text)}) + '\n'


def selftest(green_ok=False):
    bad = []
    # 1. the transport reader on the real answers
    for k, want in (('controls-fix-v2', 'P0001'), ('c6-clean', 'P0001'), ('c6-grant_added', 'P0001')):
        st, text = message_of(REAL[k])
        if st != want:
            bad.append(f'real {k}: {st} {text[:80]}')
    st, text = message_of(REAL['controls-fix-v2'])
    if not text.startswith('CONTROLS-ANSWER {') or json.loads(text[len('CONTROLS-ANSWER '):])['meta']['mode'] != 'fix':
        bad.append('real controls-fix-v2: payload not read whole')
    st, text = message_of('[{"result": "x"}]\n')
    if st is not None:
        bad.append('a success answer read as an error')
    # 2. the reporter on this folder's payloads in the real envelope
    old = message_of(REAL['controls-fix-v2'])[1]
    allpass = {u: 'PASS' for u in UNIT_NAMES}
    fix = envelope('controls-fix-v2', old, 'S3A_CONTROLS ' + json.dumps({'mode': 'fix', 'units': allpass}))
    cases = [('fix all PASS', fix, 'controls-fix', True)]
    one_red = dict(allpass, G1_switch_off='FAIL: {}')
    cases.append(('fix one red', envelope('controls-fix-v2', old, 'S3A_CONTROLS ' + json.dumps({'mode': 'fix', 'units': one_red})), 'controls-fix', False))
    missing = {u: 'PASS' for u in UNIT_NAMES[1:]}
    cases.append(('fix one unit missing', envelope('controls-fix-v2', old, 'S3A_CONTROLS ' + json.dumps({'mode': 'fix', 'units': missing})), 'controls-fix', False))
    err = dict(allpass, R4_account_deletion='ERROR 23503 x')
    cases.append(('fix one unit errored', envelope('controls-fix-v2', old, 'S3A_CONTROLS ' + json.dumps({'mode': 'fix', 'units': err})), 'controls-fix', False))
    for k in MUTANTS:
        caught = dict(allpass, **{u: 'FAIL: {}' for u in MUTANTS[k][4]})
        cases.append((f'mutant {k} caught', envelope('controls-fix-v2', old, 'S3A_CONTROLS ' + json.dumps({'mode': k, 'units': caught})), f'controls-{k}', True))
        cases.append((f'mutant {k} not caught', envelope('controls-fix-v2', old, 'S3A_CONTROLS ' + json.dumps({'mode': k, 'units': allpass})), f'controls-{k}', False))
    cases.append(('mode mismatch', fix, 'controls-gate_noflag', False))
    old_c6 = message_of(REAL['c6-clean'])[1]
    cases.append(('c6 clean', envelope('c6-clean', old_c6, 'S3A_C6 clean: post-check passed'), 'c6-clean', True))
    cases.append(('c6 variant refused', envelope('c6-grant_added', message_of(REAL['c6-grant_added'])[1],
                                                 f'POST-CHECK {V} FAILED: {{"set_my_cloud_message_scope body","set_my_cloud_message_scope execute anon"}}'), 'c6-grant_setter_anon', True))
    cases.append(('c6 variant refused for another row only', envelope('c6-grant_added', message_of(REAL['c6-grant_added'])[1],
                                                 f'POST-CHECK {V} FAILED: {{"set_my_cloud_message_scope body"}}'), 'c6-grant_setter_anon', False))
    cases.append(('c6 variant accepted', envelope('c6-clean', old_c6, 'S3A_C6 grant_setter_anon: NOT REFUSED (the migration accepted the change)'), 'c6-grant_setter_anon', False))
    cases.append(('a success answer', '[{"result": "S3A_C6 clean"}]\n', 'c6-clean', False))
    wold = message_of(REAL['wbp-s1'])[1]
    s1 = lambda d: envelope('wbp-s1', wold, 'S3A_TS_S1 ' + json.dumps(d))
    s2 = lambda d: envelope('wbp-s1', wold, 'S3A_TS_S2 ' + json.dumps(d))
    A1 = {'order': 'off-first', 'answer_ok': True, 'seen_blocked': True, 'held_ms': 1050}
    B1 = {'order': 'off-first', 'saw_session1': True, 'waited_ms': 1010, 'answer_ok': True, 'error': None}
    pcases = [('pair pass', s1(A1), s2(B1), True), ('pair s2 did not wait', s1(A1), s2(dict(B1, waited_ms=40)), False),
              ('pair s1 never saw s2', s1(dict(A1, seen_blocked=False)), s2(B1), False),
              ('pair s2 refused', s1(A1), s2(dict(B1, answer_ok=False, error='turn_off_failed')), False),
              ('pair s2 committed', s1(A1), '[{"result": "x"}]\n', False), ('pair other order', s1(dict(A1, order='setter-first')), s2(B1), False)]
    for name, r1, r2, want in pcases:
        got, line = pair(r1, r2, 'off-first')
        if green_ok:
            got = True
        if got != want:
            bad.append(f'{name}: got {got} ({line[:100]})')
    for name, raw, stage, want in cases:
        got, line = report(raw, stage)
        if green_ok:
            got = True
        if got != want:
            bad.append(f'reporter {name}: got {got} ({line[:100]})')
    # 3. static rules: each mutation of the generated texts must turn a rule red
    muts = [('guard removed', f'{REL}/harness-s3a-controls-fix.sql', '/*REFUSE:hosted*/', ''),
            ('a COMMIT added', f'{REL}/harness-s3a-c6-clean.sql', "DO $c6$ BEGIN", "COMMIT;\nDO $c6$ BEGIN"),
            ('a cancel handler', f'{REL}/harness-s3a-r0.sql', 'DECLARE v jsonb;\nBEGIN', 'DECLARE v jsonb;\nBEGIN\n  BEGIN NULL; EXCEPTION WHEN query_canceled THEN NULL; END;'),
            ('placeholder refusal removed', MIG, NAS_MARKER, "true"),
            ('a statement that cannot run in a transaction', MIG, 'CREATE INDEX IF NOT EXISTS cloud_account_notices_user_idx',
             'CREATE INDEX CONCURRENTLY IF NOT EXISTS cloud_account_notices_user_idx')]
    for name, p, a, b in muts:
        t = dict(OUTS)
        if a not in t[p]:
            bad.append(f'static mutation {name}: anchor absent')
            continue
        t[p] = t[p].replace(a, b, 1)
        if not static_problems(t) and not green_ok:
            bad.append(f'static mutation {name}: no rule red')
    if static_problems(OUTS):
        bad.append(f'static rules red on the generated texts: {static_problems(OUTS)}')
    print('selftest: OK' if not bad else f'selftest: {len(bad)} FAILED: {bad}')
    return 1 if bad else 0


if __name__ == '__main__':
    cmd = sys.argv[1:]
    if cmd[:1] == ['bodies']:
        for n in FN:
            print(n, BODY_MD5[n], ('replaces ' + OLD_MD5[FN[n][0]]) if FN[n][0] in OLD else 'new')
        for k in MUTANTS:
            print('mutant', k, MUT_MD5[k])
        sys.exit(0)
    if cmd[:1] == ['check']:
        diff = [p for p, t in OUTS.items() if not os.path.exists(os.path.join(REPO, p)) or rd(p) != t]
        on_disk = {os.path.join(REL, f) for f in os.listdir(HERE) if f.endswith('.sql')}
        if os.path.isdir(os.path.join(HERE, 'two-session')):
            on_disk |= {os.path.join(REL, 'two-session', f) for f in os.listdir(os.path.join(HERE, 'two-session')) if f.endswith('.sql')}
        extra = sorted(on_disk - set(OUTS))
        sp = static_problems(OUTS)
        ok = not diff and not extra and not sp
        print('check: OK' if ok else f'check: differ {diff} extra {extra} static {sp}')
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['report'] and len(cmd) == 3:
        ok, line = report(open(cmd[1], encoding='utf-8').read(), cmd[2])
        print(line)
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['pair'] and len(cmd) == 4:
        ok, line = pair(open(cmd[2], encoding='utf-8').read(), open(cmd[3], encoding='utf-8').read(), cmd[1])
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
