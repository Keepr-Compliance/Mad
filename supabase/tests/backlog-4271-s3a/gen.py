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
`python3 gen.py report <answer> controls-<mutant> <controls-fix answer>`   a mutant is read only against a passing
                               controls-fix answer of the same generation (build); only units green there count
`python3 gen.py pair <order> <s1 answer> <s2 answer>`   the two-session verdict (order: off-first | setter-first)
`python3 gen.py cpair <name> <s1 answer> <s2 answer>`   a committing pair's verdict (names: CPAIR_ORDER)
`python3 gen.py queue`         the owed-purge queue walked through CPAIR_ORDER
`python3 gen.py selftest`      the reporter on transcribed real answers, then mutations of the generated texts
`python3 gen.py selftest --control-green-ok`   the selftest's own control: it must exit 1

The turn-off's two thresholds are THRESHOLD_BYTES and THRESHOLD_ROWS below (set from PR-0's volume measurement).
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

# ------------------------------------------------------------------------------------------------ the thresholds
# A turn-off leaves the owner's messages to the erase job's purge (while the job runs live) when EITHER the owner's stored
# message body bytes (sum of pg_column_size(body_text)) exceed THRESHOLD_BYTES OR the owner's message rows plus message
# file rows exceed THRESHOLD_ROWS. THRESHOLD_BYTES is also the most one purge call deletes past its first row (decision 8).
# Values from PR-0's volume measurement on the dry-run database, 2026-12-09 03:43-03:46 UTC (tracker d3990137):
#   bytes: largest passing tier t2 (409,728,000 stored bytes, 2,941 ms in one call) halved;
#   rows:  owner G, 100,000 message rows (one link each) in 3,081 ms; rows that fit the 3,000 ms budget, linear,
#          100,000 * 3,000 / 3,081 = 97,371, halved = 48,685.
THRESHOLD_BYTES = 204864000
THRESHOLD_ROWS = 48685
assert THRESHOLD_BYTES == 409728000 // 2 and THRESHOLD_ROWS == (100000 * 3000 // 3081) // 2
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
FUNCS = (rd(f'{REL}/lib/functions.sql').replace('@@THRESHOLD_BYTES@@', f'{int(THRESHOLD_BYTES)}::bigint')
         .replace('@@THRESHOLD_ROWS@@', f'{int(THRESHOLD_ROWS)}::bigint'))
assert '@@' not in FUNCS
# name -> (regprocedure text, security definer, the one API role holding EXECUTE or None)
FN = {
    '_cloud_off_inline_max_bytes': ('public._cloud_off_inline_max_bytes()', False, None),
    '_cloud_off_inline_max_rows': ('public._cloud_off_inline_max_rows()', False, None),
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
    '_cloud_off_inline_max_rows': ['set_my_cloud_autosave'],
}
for _w, _names in NAMERS.items():
    _got = sorted(n for n in STMT if _w in body(STMT[n]))
    assert _got == sorted(_names), ('namers differ from the bodies', _w, _got)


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
  IF cardinality(bad) > 0 THEN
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
-- Lock order: the settings row first. The setter then expires requests, writes the row and its notice. The turn-off
--   then takes the purge row, the feed head, deals, messages, and AI-app connections and requests last. The purge
--   takes its purge row, then messages.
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
  -- 20261209110000 builds on this migration (its writer, tombstone, list and erase functions): refused while it is applied
  IF pg_catalog.to_regprocedure('public.cloud_upsert_scope_messages(uuid,uuid,jsonb)') IS NOT NULL
     OR EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261209110000') THEN
    bad := bad || '20261209110000 is applied: roll it back first'::text;
  END IF;
  -- bodies first: a database without {V} (its tables absent) is refused here, before any statement names a new table
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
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
-- Pre-check: every body is the one {V} wrote (checked first, so a database without it is refused before a new table is
-- named); no stored level other than 'deal'; no owed purge; no due notice. Else nothing changes. Post-check: the three old bodies; the new objects gone; no ledger row.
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
  SELECT (SELECT r.expires_at > now() FROM public.mcp_authorization_requests r WHERE r.id = pg_temp.tx('RQ'))
$h$;
-- a fresh pending request claimed by A (DIRECT: a copy of RQ with a new 22-character id); its liveness by key
-- (plpgsql: the parameter and local are not named k or v, the columns of t_txt its ON CONFLICT names)
CREATE FUNCTION pg_temp.req_copy(p_key text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE v_id text := public._mcp_b64url(uuid_send(gen_random_uuid()));
BEGIN
  INSERT INTO public.mcp_authorization_requests
  SELECT (jsonb_populate_record(r, jsonb_build_object('id', v_id, 'expires_at', now() + interval '10 minutes'))).*
    FROM public.mcp_authorization_requests r WHERE r.id = pg_temp.tx('RQ');
  INSERT INTO pg_temp.t_txt VALUES (p_key, v_id) ON CONFLICT (k) DO UPDATE SET v = excluded.v;
  RETURN v_id;
END $h$;
CREATE FUNCTION pg_temp.live_req(k text) RETURNS boolean LANGUAGE sql VOLATILE AS $h$
  SELECT (SELECT r.expires_at > now() FROM public.mcp_authorization_requests r WHERE r.id = pg_temp.tx(k))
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
-- one SELECT as database role dbr while the request claims say role cr (to reach a body's own caller check past the
-- EXECUTE grant); same shape and answer as pg_temp.call_as
CREATE FUNCTION pg_temp.call_claim(dbr text, cr text, q text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE j jsonb;
BEGIN
  BEGIN
    PERFORM set_config('request.jwt.claims', json_build_object('role', cr)::text, true);
    PERFORM set_config('request.jwt.claim.sub', '', true);
    PERFORM set_config('request.jwt.claim.role', cr, true);
    EXECUTE format('SET LOCAL ROLE %I', dbr);
    EXECUTE q INTO j;
    EXECUTE 'RESET ROLE';
    PERFORM pg_temp.clear_claims();
    RETURN coalesce(j::text, 'null');
  EXCEPTION WHEN OTHERS THEN
    EXECUTE 'RESET ROLE';
    PERFORM pg_temp.clear_claims();
    RETURN 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
END $h$;
CREATE FUNCTION pg_temp.deals_of(k text) RETURNS bigint LANGUAGE sql VOLATILE AS $h$
  SELECT count(*) FROM public.cloud_deals d WHERE d.owner_user_id = pg_temp.f(k)
$h$;
-- the turn-off's path for user k at the given thresholds (fx.thr_bytes / fx.thr_rows, read by the fixture threshold
-- functions), in its own subtransaction, undone: 'batched' (owner's purge row written, every message kept), 'inline' (no
-- purge row, no message left), 'failed' (not success), 'other'
CREATE FUNCTION pg_temp.off_path(k text, inst text, tb bigint, tr bigint) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE o jsonb; m0 bigint := pg_temp.msgs_of(k); r text;
BEGIN
  BEGIN
    PERFORM set_config('fx.thr_bytes', tb::text, true);
    PERFORM set_config('fx.thr_rows', tr::text, true);
    o := pg_temp.off(k, inst);
    r := CASE WHEN o ->> 'success' IS DISTINCT FROM 'true' THEN 'failed'
              WHEN EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = pg_temp.f(k)) AND pg_temp.msgs_of(k) = m0 THEN 'batched'
              WHEN NOT EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = pg_temp.f(k)) AND pg_temp.msgs_of(k) = 0 THEN 'inline'
              ELSE 'other' END;
    RAISE EXCEPTION 'undo-cell';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-cell' THEN r := 'ERROR ' || SQLSTATE; END IF;
  END;
  RETURN r;
END $h$;
-- the stored body bytes and the message + message-file rows of user k, as the turn-off counts them
CREATE FUNCTION pg_temp.off_bytes(k text) RETURNS bigint LANGUAGE sql VOLATILE AS $h$
  SELECT coalesce(sum(pg_column_size(m.body_text)), 0) FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f(k)
$h$;
CREATE FUNCTION pg_temp.off_rows(k text) RETURNS bigint LANGUAGE sql VOLATILE AS $h$
  SELECT (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f(k))
       + (SELECT count(*) FROM public.cloud_message_files f WHERE f.owner_user_id = pg_temp.f(k))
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
  INSERT INTO pg_temp.t_txt VALUES ('RQ', r ->> 'request_id');   -- a 22-character text id (20261112170000:76)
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
    unit('SET_GATES_refused', 'a jsonb; b jsonb; c jsonb; d jsonb; e jsonb;',
         "      PERFORM pg_temp.ready();\n"
         "      a := pg_temp.sc('B', 'IA', 'all', 46, 46, 1);\n      b := pg_temp.sc('B', 'IA', 'deal', NULL, NULL, NULL);\n"
         "      c := pg_temp.sc('A', 'IA', 'all', 46, 46, 2);\n"
         "      UPDATE public.cloud_release_switches SET messages_upload = false WHERE id;\n      d := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      UPDATE public.cloud_release_switches SET messages_upload = true WHERE id;\n"
         "      -- DIRECT: A's Keepr Cloud add-on revoked (as the billing flows write it)\n"
         "      UPDATE public.member_addons SET revoked_at = now() WHERE user_id = pg_temp.f('A') AND addon_key = 'cloud_autosave';\n"
         "      e := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n",
         f"a {ERR('not_enabled')} AND b {OK} AND b ->> 'changed' = 'false' AND c {ERR('notice_outdated')} AND d {ERR('feature_off')}"
         f" AND e {ERR('not_licensed')} AND (pg_temp.srow('A') ->> 'gen')::int = 0 AND pg_temp.notices('A') = '[]' AND pg_temp.req_live()",
         "jsonb_build_object('a', a, 'b', b, 'c', c, 'd', d, 'e', e)"),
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
    # decision 5 on every kind of call: widen, narrow and lower expire a fresh pending request; a repeat does not
    unit('REQ_expired_each_kind', 'a jsonb; w boolean; nr boolean; rp boolean; lo boolean; lr boolean;',
         "      PERFORM pg_temp.ready();\n      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      PERFORM pg_temp.req_copy('R2');\n      a := pg_temp.sc('A', 'IA', 'all', 90, 46, 1);\n      w := pg_temp.live_req('R2');\n"
         "      PERFORM pg_temp.req_copy('R3');\n      a := pg_temp.sc('A', 'IA', 'all', 60, 46, 1);\n      nr := pg_temp.live_req('R3');\n"
         "      PERFORM pg_temp.req_copy('R4');\n      a := pg_temp.sc('A', 'IA', 'all', 60, 46, 1);\n      rp := pg_temp.live_req('R4');\n"
         "      PERFORM pg_temp.req_copy('R5');\n      a := pg_temp.sc('A', 'IA', 'deal', NULL, NULL, NULL);\n      lo := pg_temp.live_req('R5');\n"
         "      PERFORM pg_temp.req_copy('R6');\n      a := pg_temp.sc('A', 'IA', 'deal', NULL, NULL, NULL);\n      lr := pg_temp.live_req('R6');\n",
         "w IS FALSE AND nr IS FALSE AND rp IS TRUE AND lo IS FALSE AND lr IS TRUE",
         "jsonb_build_object('widen', w, 'narrow', nr, 'repeat', rp, 'lower', lo, 'lower_repeat', lr)"),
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
    unit('ACID_units_undone_together', 'a jsonb; s0 jsonb; o jsonb; s1 jsonb; m0 bigint; d0 bigint; rq boolean; fx bigint;',
         "      PERFORM pg_temp.loose('A', 'IA', 'L5', 8);\n      PERFORM pg_temp.ready();\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n      PERFORM pg_temp.req_copy('RA');   -- a pending request after the setter\n"
         "      fx := (SELECT count(*) FROM public.cloud_off_purges);\n"
         "      s0 := pg_temp.srow('A');\n      m0 := pg_temp.msgs_of('A');\n      d0 := pg_temp.deals_of('A');\n"
         "      -- DECLARED FIXTURE (this unit only, undone with it): a failure inside the turn-off's unit, at its delete of the\n"
         "      -- owner's removed-install rows (after the purge row, the deals and the level reset; before the AI-app disconnect)\n"
         "      CREATE FUNCTION public.fx4271s3a_fail() RETURNS trigger LANGUAGE plpgsql AS $t$ BEGIN RAISE EXCEPTION 'fx4271s3a injected failure'; END $t$;\n"
         "      CREATE TRIGGER fx4271s3a_fail BEFORE DELETE ON public.cloud_removed_installs FOR EACH STATEMENT EXECUTE FUNCTION public.fx4271s3a_fail();\n"
         "      o := pg_temp.off('A', 'IA');\n      s1 := pg_temp.srow('A');\n      rq := pg_temp.live_req('RA');\n",
         "fx = 0 AND a ->> 'ok' = 'true' AND o ->> 'success' = 'false' AND o ->> 'error' = 'turn_off_failed'"
         " AND NOT EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = pg_temp.f('A'))"
         " AND s1 = s0 AND (s1 ->> 'enabled')::boolean AND s1 ->> 'scope' = 'all' AND (s1 ->> 'gen')::int = 1"
         " AND pg_temp.msgs_of('A') = m0 AND m0 = 2 AND pg_temp.deals_of('A') = d0 AND d0 = 1 AND rq IS TRUE"
         " AND pg_temp.notices('A') = '[\"level_raised\"]'",
         "jsonb_build_object('fx', fx, 'a_ok', a -> 'ok', 'o', o, 'owed', EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = pg_temp.f('A')),"
         " 's0', s0, 's1', s1, 'm0', m0, 'm1', pg_temp.msgs_of('A'), 'd0', d0, 'd1', pg_temp.deals_of('A'), 'rq', rq)"),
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
         "      nd := pg_temp.call_as(NULL, format('SELECT to_jsonb(public.cloud_account_notice_done(%L::uuid, %s, %L, NULL))', nid, att, 'sent'), 'service_role');\n",
         "fx = 0 AND nc IS NOT NULL AND jsonb_array_length(pg_temp.j(nc)) = 1 AND att = 1 AND nd = 'true'"
         " AND (SELECT n.status FROM public.cloud_account_notices n WHERE n.id = nid) = 'sent'",
         "jsonb_build_object('fx', fx, 'claimed', jsonb_array_length(pg_temp.j(nc)), 'att', att, 'done', nd = 'true', 'done_answer', left(nd, 120))"),
    # a second done with the same attempts answers false and changes nothing (the status guard)
    unit('NOTICE2_done_twice', 'a jsonb; fx bigint; nid uuid; att int; d1 text; d2 text; st text; le text;',
         "      PERFORM pg_temp.ready();\n"
         "      fx := (SELECT count(*) FROM public.cloud_account_notices n WHERE n.status = 'due');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      IF fx = 0 THEN PERFORM pg_temp.call_as(NULL, 'SELECT public.cloud_account_notice_claim(10)', 'service_role'); END IF;\n"
         "      SELECT n.id, n.attempts INTO nid, att FROM public.cloud_account_notices n WHERE n.user_id = pg_temp.f('A');\n"
         "      d1 := pg_temp.call_as(NULL, format('SELECT to_jsonb(public.cloud_account_notice_done(%L::uuid, %s, %L, NULL))', nid, att, 'sent'), 'service_role');\n"
         "      d2 := pg_temp.call_as(NULL, format('SELECT to_jsonb(public.cloud_account_notice_done(%L::uuid, %s, %L, %L))', nid, att, 'failed', 'second'), 'service_role');\n"
         "      SELECT n.status, n.last_error INTO st, le FROM public.cloud_account_notices n WHERE n.id = nid;\n",
         "fx = 0 AND att = 1 AND d1 = 'true' AND d2 = 'false' AND st = 'sent' AND le IS NULL",
         "jsonb_build_object('fx', fx, 'att', att, 'd1', left(d1, 80), 'd2', left(d2, 80), 'status', st, 'last_error', le)"),
    # a second claim inside the lease returns nothing (the lease condition)
    unit('NOTICE3_claim_in_lease', 'a jsonb; fx bigint; cl1 text; cl2 text; att int;',
         "      PERFORM pg_temp.ready();\n"
         "      fx := (SELECT count(*) FROM public.cloud_account_notices n WHERE n.status = 'due');\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      IF fx = 0 THEN\n"
         "        cl1 := pg_temp.call_as(NULL, 'SELECT public.cloud_account_notice_claim(10)', 'service_role');\n"
         "        cl2 := pg_temp.call_as(NULL, 'SELECT public.cloud_account_notice_claim(10)', 'service_role');\n"
         "      END IF;\n"
         "      SELECT n.attempts INTO att FROM public.cloud_account_notices n WHERE n.user_id = pg_temp.f('A');\n",
         "fx = 0 AND jsonb_array_length(pg_temp.j(cl1)) = 1 AND jsonb_array_length(pg_temp.j(cl2)) = 0 AND att = 1",
         "jsonb_build_object('fx', fx, 'claimed_first', jsonb_array_length(pg_temp.j(cl1)), 'claimed_second', jsonb_array_length(pg_temp.j(cl2)), 'att', att)"),
    # the bodies' own caller check: a database role that holds EXECUTE, with request claims of another API role, is refused
    # 42501 'Unauthorized' by both (the EXECUTE grants alone are GRANT1's)
    unit('NOTICE4_job_role_only', 'a jsonb; nid uuid; cl4 text; dn4 text; st text;',
         "      PERFORM pg_temp.ready();\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);\n"
         "      SELECT n.id INTO nid FROM public.cloud_account_notices n WHERE n.user_id = pg_temp.f('A');\n"
         "      cl4 := pg_temp.call_claim('service_role', 'authenticated', 'SELECT public.cloud_account_notice_claim(10)');\n"
         "      dn4 := pg_temp.call_claim('service_role', 'authenticated', format('SELECT to_jsonb(public.cloud_account_notice_done(%L::uuid, 0, %L, NULL))', nid, 'sent'));\n"
         "      SELECT n.status INTO st FROM public.cloud_account_notices n WHERE n.id = nid;\n",
         "nid IS NOT NULL AND cl4 LIKE 'ERR 42501 Unauthorized%' AND dn4 LIKE 'ERR 42501 Unauthorized%' AND st = 'due'",
         "jsonb_build_object('claim_refused', cl4 LIKE 'ERR 42501 Unauthorized%', 'done_refused', dn4 LIKE 'ERR 42501 Unauthorized%', 'done_answer', left(dn4, 80), 'status', st)"),
    # the turn-off's choice of path (row term, BACKLOG-4271 S3-A round 5): A holds the linked message and three loose ones;
    # a live run with the scope step; each cell sets its thresholds and reads the path (pg_temp.off_path). Boundaries swept:
    # one below, at, one above.
    unit('TERM1_rows_boundary', 'n bigint; b bigint; p1 text; p2 text; p3 text;',
         "      PERFORM pg_temp.loose('A', 'IA', 'T1a', 1); PERFORM pg_temp.loose('A', 'IA', 'T1b', 1); PERFORM pg_temp.loose('A', 'IA', 'T1c', 1);\n"
         "      PERFORM pg_temp.run('RT', 'live', 'ok', interval '30 minutes', true);\n"
         "      n := pg_temp.off_rows('A'); b := pg_temp.off_bytes('A');\n"
         "      p1 := pg_temp.off_path('A', 'IA', b + 1000000, n - 1);\n      p2 := pg_temp.off_path('A', 'IA', b + 1000000, n);\n"
         "      p3 := pg_temp.off_path('A', 'IA', b + 1000000, n + 1);\n",
         "n = 4 AND p1 = 'batched' AND p2 = 'inline' AND p3 = 'inline'",
         "jsonb_build_object('n', n, 'below', p1, 'at', p2, 'above', p3)"),
    unit('TERM2_bytes_boundary', 'n bigint; b bigint; p1 text; p2 text; p3 text;',
         "      PERFORM pg_temp.loose('A', 'IA', 'T2a', 1); PERFORM pg_temp.loose('A', 'IA', 'T2b', 1); PERFORM pg_temp.loose('A', 'IA', 'T2c', 1);\n"
         "      PERFORM pg_temp.run('RT', 'live', 'ok', interval '30 minutes', true);\n"
         "      n := pg_temp.off_rows('A'); b := pg_temp.off_bytes('A');\n"
         "      p1 := pg_temp.off_path('A', 'IA', b - 1, n + 1000);\n      p2 := pg_temp.off_path('A', 'IA', b, n + 1000);\n"
         "      p3 := pg_temp.off_path('A', 'IA', b + 1, n + 1000);\n",
         "b > 0 AND p1 = 'batched' AND p2 = 'inline' AND p3 = 'inline'",
         "jsonb_build_object('b', b, 'below', p1, 'at', p2, 'above', p3)"),
    unit('TERM3_either_term', 'n bigint; b bigint; p1 text; p2 text; p3 text;',
         "      PERFORM pg_temp.loose('A', 'IA', 'T3a', 1); PERFORM pg_temp.loose('A', 'IA', 'T3b', 1); PERFORM pg_temp.loose('A', 'IA', 'T3c', 1);\n"
         "      PERFORM pg_temp.run('RT', 'live', 'ok', interval '30 minutes', true);\n"
         "      n := pg_temp.off_rows('A'); b := pg_temp.off_bytes('A');\n"
         "      p1 := pg_temp.off_path('A', 'IA', b, n - 1);   -- rows over, bytes at (not over)\n"
         "      p2 := pg_temp.off_path('A', 'IA', b - 1, n);   -- bytes over, rows at\n"
         "      p3 := pg_temp.off_path('A', 'IA', b, n);       -- both at: neither over\n",
         "p1 = 'batched' AND p2 = 'batched' AND p3 = 'inline'",
         "jsonb_build_object('rows_over', p1, 'bytes_over', p2, 'neither', p3)"),
    unit('TERM4_no_live_job', 'n bigint; b bigint; p1 text; p2 text;',
         "      PERFORM pg_temp.loose('A', 'IA', 'T4a', 1); PERFORM pg_temp.loose('A', 'IA', 'T4b', 1); PERFORM pg_temp.loose('A', 'IA', 'T4c', 1);\n"
         "      n := pg_temp.off_rows('A'); b := pg_temp.off_bytes('A');\n"
         "      p1 := pg_temp.off_path('A', 'IA', b + 1000000, n - 1);   -- rows over, no live erase job\n"
         "      p2 := pg_temp.off_path('A', 'IA', b - 1, n + 1000);      -- bytes over, no live erase job\n",
         "NOT public._cloud_erase_job_live() AND p1 = 'inline' AND p2 = 'inline'",
         "jsonb_build_object('rows_over', p1, 'bytes_over', p2)"),
    # a message file row counts as a row (it goes with its message); DIRECT: one file row of A's linked message
    unit('TERM5_files_count', 'nm bigint; nf bigint; b bigint; p1 text; p2 text;',
         "      PERFORM pg_temp.loose('A', 'IA', 'T5a', 1); PERFORM pg_temp.loose('A', 'IA', 'T5b', 1); PERFORM pg_temp.loose('A', 'IA', 'T5c', 1);\n"
         "      PERFORM pg_temp.run('RT', 'live', 'ok', interval '30 minutes', true);\n"
         "      INSERT INTO public.cloud_message_files (owner_user_id, cloud_message_id, local_attachment_id, filename, content_hash)\n"
         "      SELECT m.owner_user_id, m.id, 'fx4271s3a-att', 'fixture.pdf', repeat('a', 64) FROM public.cloud_messages m\n"
         "       WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id = 'fx4271s3a-T5a';\n"
         "      nm := pg_temp.msgs_of('A'); nf := pg_temp.off_rows('A'); b := pg_temp.off_bytes('A');\n"
         "      p1 := pg_temp.off_path('A', 'IA', b + 1000000, nm);       -- messages alone at the threshold; the file puts it over\n"
         "      p2 := pg_temp.off_path('A', 'IA', b + 1000000, nm + 1);   -- messages + file at the threshold\n",
         "nf = nm + 1 AND p1 = 'batched' AND p2 = 'inline'",
         "jsonb_build_object('nm', nm, 'nf', nf, 'file_over', p1, 'at', p2)"),
    # rows are counted for the owner only: B's messages (more than A's) do not count toward A's threshold
    unit('TERM6_owner_rows_only', 'n bigint; b bigint; p1 text;',
         "      PERFORM pg_temp.loose('A', 'IA', 'T6a', 1); PERFORM pg_temp.loose('A', 'IA', 'T6b', 1); PERFORM pg_temp.loose('A', 'IA', 'T6c', 1);\n"
         "      PERFORM pg_temp.loose('B', 'IB', 'T6d', 1); PERFORM pg_temp.loose('B', 'IB', 'T6e', 1); PERFORM pg_temp.loose('B', 'IB', 'T6f', 1);\n"
         "      PERFORM pg_temp.loose('B', 'IB', 'T6g', 1); PERFORM pg_temp.loose('B', 'IB', 'T6h', 1);\n"
         "      PERFORM pg_temp.run('RT', 'live', 'ok', interval '30 minutes', true);\n"
         "      n := pg_temp.off_rows('A'); b := pg_temp.off_bytes('A');\n"
         "      p1 := pg_temp.off_path('A', 'IA', b + 1000000, n);\n",
         "n = 4 AND pg_temp.msgs_of('B') = 5 AND p1 = 'inline'",
         "jsonb_build_object('n', n, 'b_msgs', pg_temp.msgs_of('B'), 'path', p1)"),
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
                    "IF NEW.message_scope = 'all' THEN", 'the gate allows level all without the setter flag', ['G0_gate_flag', 'G0b_flag_off_after_setter']),
    'flag_left_on': ('set_my_cloud_message_scope', "  PERFORM set_config('keepr.scope_setter', 'off', true);                                                 /*SCOPE:flag_off*/\n",
                     '', 'the setter leaves the flag on', ['G0b_flag_off_after_setter']),
    'ready_noswitch': ('_cloud_scope_ready', "coalesce((SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id), false)\n         AND ",
                       '', 'the gate without the release switch', ['G1_switch_off', 'G5_switch_row_missing']),
    'live_nostep': ('_cloud_erase_job_live', "\n                    AND r.scope_step_at IS NOT NULL", '',
                    'a live run taken as evidence without the scope step', ['G2_step_required']),
    'live_24h': ('_cloud_erase_job_live', "interval '2 hours'", "interval '24 hours'", 'stale evidence (24 h)', ['G3_age_mode_outcome']),
    'live_nomode': ('_cloud_erase_job_live', "r.mode = 'live' AND ", '', 'dry-run evidence accepted', ['G3_age_mode_outcome', 'PURGE2_no_live_job_in_call']),
    'ready_nocoalesce': ('_cloud_scope_ready', "coalesce((SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id), false)",
                         "(SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id)", 'a missing switch row reads NULL',
                         ['G5_switch_row_missing']),
    'active_copy': ('set_my_cloud_message_scope', "AND (s.active_install_id IS NULL OR p_source_install_id IS DISTINCT FROM s.active_install_id) THEN",
                    "AND s.active_install_id IS NOT NULL AND p_source_install_id IS DISTINCT FROM s.active_install_id THEN",
                    'the turn-off rule copied: no active computer lets any computer raise', ['G4_active_computer']),
    'lower_gated': ('set_my_cloud_message_scope', "  IF v_raise OR v_widen THEN                                                                             /*SCOPE:gated*/",
                    "  IF v_raise OR v_widen OR v_lower OR v_narrow THEN", 'lower and narrow gated like a raise', ['G4_active_computer', 'NOT1_GEN_sequence', 'REQ_expired_each_kind']),
    'imp_late': ('set_my_cloud_message_scope',
                 [("  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                                  /*SCOPE:impersonating*/\n"
                   "    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');\n  END IF;\n", ''),
                  ("   WHERE r.claimed_by = v_uid AND r.status = 'pending' AND r.expires_at > now();\n",
                   "   WHERE r.claimed_by = v_uid AND r.status = 'pending' AND r.expires_at > now();\n"
                   "  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN\n    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');\n  END IF;\n")],
                 None, 'the support-session check moved below the request expiry (a write before the refusal)', ['SET_IMP_refused_before_write']),
    'expire_raise_only': ('set_my_cloud_message_scope', "   WHERE r.claimed_by = v_uid AND r.status = 'pending' AND r.expires_at > now();",
                          "   WHERE v_raise AND r.claimed_by = v_uid AND r.status = 'pending' AND r.expires_at > now();",
                          'only a raise expires pending requests', ['REQ_expired_each_kind']),
    'notice_on_repeat': ('set_my_cloud_message_scope', "  IF NOT (v_raise OR v_lower OR v_widen OR v_narrow) THEN                                                /*SCOPE:unchanged*/\n",
                         "  IF NOT (v_raise OR v_lower OR v_widen OR v_narrow) THEN\n    INSERT INTO public.cloud_account_notices (user_id, kind) VALUES (v_uid, 'level_raised');\n",
                         'a notice written for a repeated call', ['NOT1_GEN_sequence']),
    'gen_not_raised': ('set_my_cloud_message_scope', 'scope_generation = x.scope_generation + 1, updated_at = now()',
                       'scope_generation = x.scope_generation, updated_at = now()', 'the setter does not raise the generation',
                       ['ACID_units_undone_together', 'NOT1_GEN_sequence', 'OFF2_reset_on_turn_off', 'SET_IMP_refused_before_write', 'ST1_state_keys']),
    'off_gen_kept': ('set_my_cloud_autosave', "           scope_generation = x.scope_generation + 1\n", "           scope_generation = x.scope_generation\n",
                     'a turn-off keeps the generation', ['OFF2_reset_on_turn_off', 'NOT1_GEN_sequence']),
    'off_no_reset': ('set_my_cloud_autosave', "       SET message_scope = 'deal', scope_text_days = NULL, scope_email_days = NULL,\n",
                     "       SET scope_text_days = x.scope_text_days, scope_email_days = x.scope_email_days,\n",
                     'a turn-off keeps the level and windows', ['OFF2_reset_on_turn_off']),
    'off_no_delete': ('set_my_cloud_autosave', '    IF NOT v_batched THEN\n      DELETE FROM public.cloud_messages', '    IF false THEN\n      DELETE FROM public.cloud_messages',
                      'a turn-off leaves the messages', ['R1_turn_off_deletes_in_call', 'PURGE2_no_live_job_in_call', 'TERM1_rows_boundary',
                                                        'TERM2_bytes_boundary', 'TERM3_either_term', 'TERM4_no_live_job', 'TERM5_files_count',
                                                        'TERM6_owner_rows_only']),
    'on_no_purge_check': ('set_my_cloud_autosave', "    IF FOUND THEN\n      RETURN jsonb_build_object('success', false, 'error', 'purge_pending');\n    END IF;\n", '',
                          'turning on while a purge is owed', ['PURGE1_batched_turn_off']),
    'batched_no_job': ('set_my_cloud_autosave', ' AND public._cloud_erase_job_live();', ';',
                       'the batched path without a live erase job', ['OFF2_reset_on_turn_off', 'PURGE2_no_live_job_in_call', 'R1_turn_off_deletes_in_call',
                                                                     'TERM4_no_live_job']),
    'done_no_status_guard': ('cloud_account_notice_done', "     AND n.attempts = p_attempts\n     AND n.status = 'due';", '     AND n.attempts = p_attempts;',
                             'done without its status guard (a second done rewrites a finished notice)', ['NOTICE2_done_twice']),
    'claim_no_lease': ('cloud_account_notice_claim', '       AND x.attempts < 5\n       AND (x.lease_until IS NULL OR x.lease_until <= now())\n', '       AND x.attempts < 5\n',
                       'the claim without its lease condition (a leased notice is claimed again)', ['NOTICE3_claim_in_lease']),
    'claim_no_caller_check': ('cloud_account_notice_claim', "  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:account_notice_claim*/\n    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';\n  END IF;\n", '',
                              'the claim without its own caller check', ['NOTICE4_job_role_only']),
    'done_no_caller_check': ('cloud_account_notice_done', "  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:account_notice_done*/\n    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';\n  END IF;\n", '',
                             'done without its own caller check', ['NOTICE4_job_role_only']),
    'purge_row_outside_unit': ('set_my_cloud_autosave', [('    IF v_batched THEN\n      INSERT INTO public.cloud_off_purges (owner_user_id, bytes) VALUES (v_uid, v_bytes)\n      ON CONFLICT (owner_user_id) DO UPDATE SET bytes = excluded.bytes;                          /*SET:purge_owed*/\n    ELSE\n      DELETE FROM public.cloud_off_purges WHERE owner_user_id = v_uid;                           /*SET:purge_clear*/\n    END IF;\n', ''), ('  -- Off: one unit. Any error undoes all of it and the call is refused.\n  BEGIN\n', '  IF v_batched THEN\n    INSERT INTO public.cloud_off_purges (owner_user_id, bytes) VALUES (v_uid, v_bytes)\n    ON CONFLICT (owner_user_id) DO UPDATE SET bytes = excluded.bytes;                          /*SET:purge_owed*/\n  ELSE\n    DELETE FROM public.cloud_off_purges WHERE owner_user_id = v_uid;                           /*SET:purge_clear*/\n  END IF;\n  -- Off: one unit. Any error undoes all of it and the call is refused.\n  BEGIN\n')],
                               None, 'the purge-row write moved above the turn-off unit (a failed turn-off leaves a purge owed)',
                               ['ACID_units_undone_together']),
    'rows_term_removed': ('set_my_cloud_autosave', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())\n               AND public._cloud_erase_job_live();', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes())\n               AND public._cloud_erase_job_live();',
            'the row term removed', ['TERM1_rows_boundary', 'TERM3_either_term', 'TERM5_files_count']),
    'bytes_ge': ('set_my_cloud_autosave', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())\n               AND public._cloud_erase_job_live();', '  v_batched := (v_bytes >= public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())\n               AND public._cloud_erase_job_live();',
            'the byte term as >=', ['TERM2_bytes_boundary', 'TERM3_either_term']),
    'rows_ge': ('set_my_cloud_autosave', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())\n               AND public._cloud_erase_job_live();', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows >= public._cloud_off_inline_max_rows())\n               AND public._cloud_erase_job_live();',
            'the row term as >=', ['TERM1_rows_boundary', 'TERM3_either_term', 'TERM5_files_count', 'TERM6_owner_rows_only']),
    'and_not_or': ('set_my_cloud_autosave', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())\n               AND public._cloud_erase_job_live();', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() AND v_rows > public._cloud_off_inline_max_rows())\n               AND public._cloud_erase_job_live();',
            'AND in place of OR between the terms', ['PURGE1_batched_turn_off', 'TERM1_rows_boundary', 'TERM2_bytes_boundary', 'TERM3_either_term', 'TERM5_files_count']),
    'bytes_without_job': ('set_my_cloud_autosave', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())\n               AND public._cloud_erase_job_live();', '  v_batched := v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows()\n               AND public._cloud_erase_job_live();',
            'the parentheses dropped: bytes over sends to the purge without a live job', ['OFF2_reset_on_turn_off', 'PURGE2_no_live_job_in_call', 'R1_turn_off_deletes_in_call', 'TERM4_no_live_job']),
    'rows_without_job': ('set_my_cloud_autosave', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())\n               AND public._cloud_erase_job_live();', '  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() AND public._cloud_erase_job_live())\n               OR v_rows > public._cloud_off_inline_max_rows();',
            'rows over sends to the purge without a live job', ['TERM4_no_live_job']),
    'rows_across_owners': ('set_my_cloud_autosave', '  v_rows := v_rows + (SELECT count(*) FROM public.cloud_message_files f WHERE f.owner_user_id = v_uid);   /*SET:rows*/\n', "  v_rows := v_rows + (SELECT count(*) FROM public.cloud_message_files f WHERE f.owner_user_id = v_uid);   /*SET:rows*/\n  v_rows := (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id IN (SELECT u.id FROM auth.users u WHERE u.email LIKE 'fx4271s3a-%'));\n",
            "the row count taken across owners (bounded to this stage's fixture owners, so the volume fixture is never read)", ['TERM5_files_count', 'TERM6_owner_rows_only']),
    'purge_all_owners': ('cloud_off_purge',
                         [("        FROM public.cloud_messages m\n       WHERE m.owner_user_id = v_owner\n",
                           "        FROM public.cloud_messages m\n       WHERE m.owner_user_id IN (SELECT u.id FROM auth.users u WHERE u.email LIKE 'fx4271s3a-%')\n"),
                          ("     WHERE m.id = c.id AND m.owner_user_id = v_owner AND (c.n = 1 OR c.run <= v_cap);",
                           "     WHERE m.id = c.id AND (c.n = 1 OR c.run <= v_cap);")],
                         None, 'the purge batch not keyed by the owner (keyed by every fixture owner of this stage, so the volume fixture is never read; another owner\'s row, first in key order, is deleted)',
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


# The units that take the batched turn-off path need a threshold they exceed. So that they mean the same at any
# production value, every controls stage replaces both threshold functions right after the migration text (a declared
# fixture, md5-checked) with STABLE readers of two transaction settings: bytes default 0 (any fixture message exceeds
# it), rows default 1,000,000,000 (no fixture reaches it), so the existing units are decided by bytes as before. A unit
# that sweeps a boundary sets fx.thr_bytes / fx.thr_rows (pg_temp.thr) instead of replacing a function mid-transaction.
FIXTURE_THR_DEFAULT = {'bytes': 0, 'rows': 1000000000}
FIXTURE_THR_STMT = {
    k: STMT[f'_cloud_off_inline_max_{k}']
       .replace('LANGUAGE sql IMMUTABLE', 'LANGUAGE sql STABLE')
       .replace(f'SELECT {int(THRESHOLD_BYTES if k == "bytes" else THRESHOLD_ROWS)}::bigint',
                f"SELECT coalesce(nullif(current_setting('fx.thr_{k}', true), '')::bigint, {FIXTURE_THR_DEFAULT[k]}::bigint)")
    for k in ('bytes', 'rows')}
for _k, _t in FIXTURE_THR_STMT.items():
    assert f"current_setting('fx.thr_{_k}'" in _t and 'STABLE' in _t, _k
FIXTURE_THR_MD5 = {k: md5(body(t)) for k, t in FIXTURE_THR_STMT.items()}
FIXTURE_THRESHOLD = (f"-- FIXTURE THRESHOLD: both threshold functions read fx.thr_bytes / fx.thr_rows in this call (defaults "
                     f"{FIXTURE_THR_DEFAULT['bytes']} bytes, {FIXTURE_THR_DEFAULT['rows']} rows), whatever the migration's values are.\n"
                     + FIXTURE_THR_STMT['bytes'] + '\n' + FIXTURE_THR_STMT['rows'] + f"""
DO $thr$
BEGIN
  IF (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('public._cloud_off_inline_max_bytes()')) IS DISTINCT FROM '{FIXTURE_THR_MD5['bytes']}'
     OR (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('public._cloud_off_inline_max_rows()')) IS DISTINCT FROM '{FIXTURE_THR_MD5['rows']}'
     OR public._cloud_off_inline_max_bytes() <> {FIXTURE_THR_DEFAULT['bytes']} OR public._cloud_off_inline_max_rows() <> {FIXTURE_THR_DEFAULT['rows']} THEN
    RAISE EXCEPTION 'FIXTURE THRESHOLD NOT APPLIED';
  END IF;
END
$thr$;
""")


# The generation of the controls stages: every byte they share (helpers, migration, fixture threshold, fixture, units).
# Each answer carries it; a mutant answer is read only against a controls-fix answer of the same generation.
BUILD = md5(rd(HELPERS) + MIGRATION + FIXTURE_THRESHOLD + FIXTURE + ''.join(UNITS))


def controls(mode):
    mut = mutant_block(mode) if mode in MUTANTS else ''
    what = 'the migration text, then units' if mode == 'fix' else f'the migration text, mutant {mode}, then units'
    return (head(f'controls-{mode}', what) + rd(HELPERS) + MIGRATION + '\n' + FIXTURE_THRESHOLD + FIXTURE + mut
            + "DO $units$\nDECLARE res jsonb := '{}'::jsonb;\nBEGIN\n" + ''.join(UNITS)
            + f"  RAISE EXCEPTION 'S3A_CONTROLS %', jsonb_build_object('mode', '{mode}', 'build', '{BUILD}', 'units', res)::text;\nEND\n$units$;\n")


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
RACE_OWNERS = ['', '1', '2', '3', '4', '5', '6']   # '' = the owner of the two rolled-back pairs; 1..6 one per committing pair
race_email = lambda k: f'fx4271s3a-race{k}@example.test'
RACE_CLIENT = 'kpr_c_fx4271s3a-race-client0'
RACE_REQ = {'1': 'fx4271s3a-race-req-r01', '2': 'fx4271s3a-race-req-r02'}
assert len(RACE_CLIENT) == 28 and all(len(v) == 22 for v in RACE_REQ.values())
TS_SETUP = (head('ts-setup', 'two-session setup: COMMITS the race owners, their rows, one OAuth client, two pending requests and one finished live run')
            .replace('ONE call that ends in RAISE: the transaction rolls back and nothing persists.',
                     'ONE call that COMMITS the two-session fixture (ts-teardown removes all of it).')
            + rd(HELPERS) + FIXTURE.split('DO $fx$')[0] + """DO $tsfx$
DECLARE r jsonb; k text; u uuid; o uuid := gen_random_uuid(); cur integer := public._cloud_autosave_current_notice_version();
BEGIN
  IF EXISTS (SELECT 1 FROM public.cloud_off_purges) OR EXISTS (SELECT 1 FROM auth.users WHERE email LIKE 'fx4271s3a-race%') THEN
    RAISE EXCEPTION 'S3A_TS_REFUSED an owed purge or a race owner already exists';
  END IF;
  -- DIRECT (as the kit's BASE): users, organization, memberships, plan
  SET LOCAL session_replication_role = replica;
  INSERT INTO public.organizations (id, name, slug) VALUES (o, 'Fixture S3A race', 'fx4271s3a-race');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (o, (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{"cloud_autosave_assignable":{"enabled":true}}');
  FOREACH k IN ARRAY ARRAY[""" + ', '.join(f"'{k}'" for k in RACE_OWNERS) + """] LOOP
    u := pg_temp.put('R' || k, gen_random_uuid());
    INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
    VALUES (u, 'fx4271s3a-race' || k || '@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000',
            '{"provider":"email"}', '{}', now(), now());
    INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
    VALUES (u, 'fx4271s3a-race' || k || '@example.test', 'email', u::text, 'Fixture S3A race ' || k) ON CONFLICT (id) DO NOTHING;
    INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (gen_random_uuid(), o, u, 'agent', 'active');
  END LOOP;
  SET LOCAL session_replication_role = origin;
  PERFORM set_config('fx.O', o::text, true);
  FOREACH k IN ARRAY ARRAY[""" + ', '.join(f"'{k}'" for k in RACE_OWNERS) + """] LOOP
    PERFORM set_config('fx.u', pg_temp.s('R' || k), true);
    r := pg_temp.j(pg_temp.call_as(NULL, '""" + lit(ASSIGN) + """', 'service_role'));
    PERFORM pg_temp.fx_check('assign ' || k, r ->> 'state' = 'assigned', r);
    -- DIRECT: the settings row; Cloud on for the owners of the rolled-back pairs and of pairs 1 and 2, off for 3..6
    INSERT INTO public.cloud_autosave_settings (user_id, enabled, notice_version, accepted_at, enabled_at)
    VALUES (pg_temp.f('R' || k), k IN ('', '1', '2'), cur, now(), now());
  END LOOP;
  -- DIRECT (through the setter's flag): owners 1 and 2 at level 'all'
  PERFORM set_config('keepr.scope_setter', 'on', true);
  UPDATE public.cloud_autosave_settings SET message_scope = 'all', scope_text_days = 46, scope_email_days = 46, scope_raised_at = now()
   WHERE user_id IN (pg_temp.f('R1'), pg_temp.f('R2'));
  PERFORM set_config('keepr.scope_setter', 'off', true);
  -- DIRECT: one OAuth client and one pending request viewed (claimed) by each of owners 1 and 2
  INSERT INTO public.mcp_oauth_clients (client_id, client_name, redirect_uris, ip_sha256)
  VALUES ('""" + RACE_CLIENT + """', 'Fixture S3A race', ARRAY['""" + REDIR + """'], sha256(convert_to('fx4271s3a-race-ip', 'UTF8')));
  INSERT INTO public.mcp_authorization_requests (id, client_id, redirect_uri, code_challenge, resource, scope, browser_binding_sha256, status, claimed_by, expires_at)
  SELECT x.id, '""" + RACE_CLIENT + """', '""" + REDIR + """', repeat('a', 43), 'https://p4263t-fixture.example.test/api/mcp', 'mcp:read',
         sha256(convert_to('fx4271s3a-race-bind', 'UTF8')), 'pending', pg_temp.f(x.k), now() + interval '6 hours'
    FROM (VALUES ('""" + RACE_REQ['1'] + """', 'R1'), ('""" + RACE_REQ['2'] + """', 'R2')) x(id, k);
  -- DIRECT: owners 3..6 owe a purge (oldest first: 3, 5, 4, 6) and keep messages with no deal
  INSERT INTO public.cloud_off_purges (owner_user_id, requested_at, bytes)
  SELECT pg_temp.f(x.k), now() - x.age, 1 FROM (VALUES ('R3', interval '3 hours'), ('R5', interval '2 hours'), ('R4', interval '1 hour'),
                                                      ('R6', interval '30 minutes')) x(k, age);
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, subject, body_text, sent_at, scope_reason)
  SELECT pg_temp.f(x.k), gen_random_uuid(), 'email', 'fx4271s3a-race-' || x.k || '-' || g, 'email', 'Fixture race', repeat(md5(x.k || g), 32),
         now() - interval '1 day', 'all'
    FROM (VALUES ('R3', 2), ('R4', 2), ('R5', 3), ('R6', 2)) x(k, n), generate_series(1, x.n) g;
  -- DIRECT: one finished live erase run (no scope step), the run the purge calls name
  INSERT INTO public.cloud_blob_erase_runs (mode, outcome, started_at, ended_at, counts)
  VALUES ('live', 'ok', now() - interval '10 minutes', now() - interval '9 minutes', '{"fx4271s3a_race": 1}');
  PERFORM pg_temp.fx_check('fixture', (SELECT count(*) FROM auth.users WHERE email LIKE 'fx4271s3a-race%') = """ + str(len(RACE_OWNERS)) + """
    AND (SELECT count(*) FROM public.cloud_off_purges) = 4 AND (SELECT count(*) FROM public.mcp_authorization_requests WHERE client_id = '""" + RACE_CLIENT + """') = 2, NULL);
END
$tsfx$;
SELECT 'S3A_TS_SETUP done' AS result;
""")
TS_TEARDOWN = (head('ts-teardown', 'two-session teardown: COMMITS the removal of the whole two-session fixture')
               .replace('ONE call that ends in RAISE: the transaction rolls back and nothing persists.',
                        'ONE call that COMMITS the removal of the two-session fixture.')
               + """-- the order of backlog-4271-m1/races/race-teardown.sql: the organization first (its members, plans and add-ons go by
-- its cascades), then the accounts (their settings, messages, owed purges, notices and requests by their cascades) and
-- their public.users rows, then the organization's billing log rows; then the client and the run row
CREATE TEMP TABLE t_org ON COMMIT DROP AS SELECT o.id FROM public.organizations o WHERE o.slug = 'fx4271s3a-race';
DELETE FROM public.organizations WHERE id IN (SELECT id FROM t_org);
DELETE FROM auth.users WHERE email LIKE 'fx4271s3a-race%@example.test';
DELETE FROM public.users WHERE email LIKE 'fx4271s3a-race%@example.test';
DELETE FROM public.billing_change_log WHERE organization_id IN (SELECT id FROM t_org);
DELETE FROM public.mcp_oauth_clients WHERE client_id = '""" + RACE_CLIENT + """';
DELETE FROM public.cloud_blob_erase_runs WHERE counts ? 'fx4271s3a_race';
SELECT 'S3A_TS_TEARDOWN ' || jsonb_build_object(
  'users', (SELECT count(*) FROM auth.users WHERE email LIKE 'fx4271s3a-race%@example.test'),
  'clients', (SELECT count(*) FROM public.mcp_oauth_clients WHERE client_id = '""" + RACE_CLIENT + """'),
  'runs', (SELECT count(*) FROM public.cloud_blob_erase_runs WHERE counts ? 'fx4271s3a_race'),
  'purges', (SELECT count(*) FROM public.cloud_off_purges))::text AS result;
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

# ---- committing pairs: session 1 COMMITS (declared by name), session 2 is rolled back and reads the state after.
# hold 'blocked': session 1 waits (<= 15 s) until a backend is blocked by it, records the relations of that backend's
#   granted tuple locks (the row it waits on), holds 1 s more, then commits. Not seen: RAISE, nothing commits.
# hold 'fixed': session 2 must NOT block (SKIP LOCKED); session 1 waits (<= 15 s) for session 2's advisory lock, holds
#   3 s, then commits. Not seen: RAISE, nothing commits.
RUN_SQL = "(SELECT r.id FROM public.cloud_blob_erase_runs r WHERE r.counts ? 'fx4271s3a_race' ORDER BY r.started_at DESC LIMIT 1)"
CCALL = {
    'setter_lower': ("format('SELECT to_jsonb(public.set_my_cloud_message_scope(%L::uuid, NULL::uuid, %L, NULL::integer, NULL::integer, NULL::integer))', v_uid, 'deal')", 'authenticated'),
    'off': ("format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, NULL::uuid))', v_uid)", 'authenticated'),
    'on': ("format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid))', v_uid, public._cloud_autosave_current_notice_version())", 'authenticated'),
    'purge_all': (f"format('SELECT public.cloud_off_purge(%L::uuid, false, 5000)', {RUN_SQL})", 'service_role'),
    'purge_one': (f"format('SELECT public.cloud_off_purge(%L::uuid, false, 1)', {RUN_SQL})", 'service_role'),
}
# name: (owner key, session 1 call, session 2 call, hold, precondition SQL (true to go on), advisory keys)
CPAIRS = {
    'lower-vs-off': ('1', 'setter_lower', 'off', 'blocked', 'true', (427111, 427112)),
    'off-vs-lower': ('2', 'off', 'setter_lower', 'blocked', 'true', (427113, 427114)),
    'purge-vs-on': ('3', 'purge_all', 'on', 'blocked',
                    "(SELECT p.owner_user_id FROM public.cloud_off_purges p ORDER BY p.requested_at, p.owner_user_id LIMIT 1) = v_uid", (427115, 427116)),
    'purge-vs-off': ('5', 'purge_one', 'off', 'blocked',
                     "(SELECT p.owner_user_id FROM public.cloud_off_purges p ORDER BY p.requested_at, p.owner_user_id LIMIT 1) = v_uid", (427117, 427118)),
    # SKIP LOCKED pairs: the owner must be the OLDEST owed owner (so a purge without SKIP LOCKED would take its row) and a
    # younger owed owner must exist (so the correct purge falls through to it); see QUEUE_WALK
    'on-vs-purge': ('5', 'on', 'purge_all', 'fixed',
                    "(SELECT p.owner_user_id FROM public.cloud_off_purges p ORDER BY p.requested_at, p.owner_user_id LIMIT 1) = v_uid AND EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id <> v_uid)", (427119, 427120)),
    'off-vs-purge': ('5', 'off', 'purge_all', 'fixed',
                     "(SELECT p.owner_user_id FROM public.cloud_off_purges p ORDER BY p.requested_at, p.owner_user_id LIMIT 1) = v_uid AND EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id <> v_uid)", (427121, 427122)),
}
CPAIR_ORDER = ['lower-vs-off', 'off-vs-lower', 'purge-vs-on', 'purge-vs-off', 'on-vs-purge', 'off-vs-purge']
assert sorted(CPAIR_ORDER) == sorted(CPAIRS)
# the owner's state after (owner-scoped reads only)
AFTER = """jsonb_build_object(
      'scope', (SELECT s.message_scope FROM public.cloud_autosave_settings s WHERE s.user_id = v_uid),
      'gen', (SELECT s.scope_generation FROM public.cloud_autosave_settings s WHERE s.user_id = v_uid),
      'enabled', (SELECT s.enabled FROM public.cloud_autosave_settings s WHERE s.user_id = v_uid),
      'msgs', (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = v_uid),
      'owed', EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = v_uid),
      'requests', (SELECT count(*) FROM public.mcp_authorization_requests r WHERE r.claimed_by = v_uid),
      'requests_live', (SELECT count(*) FROM public.mcp_authorization_requests r WHERE r.claimed_by = v_uid AND r.expires_at > now()),
      'notices', (SELECT coalesce(jsonb_agg(n.kind ORDER BY n.kind COLLATE "C"), '[]') FROM public.cloud_account_notices n WHERE n.user_id = v_uid))"""
# a call's answer, as booleans, numbers and state words only
ANS = """jsonb_build_object('ok', (a ->> 'ok') = 'true' OR (a ->> 'success') = 'true', 'changed', (a ->> 'changed') = 'true',
      'purge_pending', (a ->> 'error') = 'purge_pending', 'state', a ->> 'state', 'rows', (a ->> 'rows')::int)"""


def ts_commit(name, which):
    k, c1, c2, hold, pre, (k1, k2) = CPAIRS[name]
    call, role = CCALL[c1 if which == 1 else c2]
    uid = f"(SELECT u.id FROM auth.users u WHERE u.email = '{race_email(k)}')"
    if which == 1:
        wait = (f"""  -- hold: until a backend is blocked by this one (at most 15 s)
  t0 := clock_timestamp();
  LOOP
    SELECT x.pid INTO other FROM pg_catalog.pg_stat_activity x WHERE pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(x.pid)) LIMIT 1;
    started := started OR EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k2} AND l.granted AND l.pid <> pg_backend_pid());
    EXIT WHEN other IS NOT NULL OR clock_timestamp() - t0 > interval '15 seconds';
    PERFORM pg_sleep(0.05);
  END LOOP;
  IF other IS NULL AND started THEN
    RAISE EXCEPTION 'S3A_TS_C1_NOT_SEEN {name}: session 2 started but never blocked; nothing committed';
  END IF;
  IF other IS NULL THEN RAISE EXCEPTION 'S3A_TS_C1_NOT_SEEN {name}: session 2 never started; nothing committed'; END IF;
  -- the tables of the tuple locks session 2 holds while it waits (schema-qualified, as backlog-4271-w/two-session/wbp.py)
  rel := (SELECT string_agg(DISTINCT n.nspname || '.' || c.relname, ',' ORDER BY n.nspname || '.' || c.relname)
            FROM pg_catalog.pg_locks l JOIN pg_catalog.pg_class c ON c.oid = l.relation JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           WHERE l.pid = other AND l.locktype = 'tuple' AND l.granted);
  PERFORM pg_sleep(1.0);""" if hold == 'blocked' else f"""  -- hold: until session 2 holds its advisory lock (at most 15 s), then 3 s while it runs
  t0 := clock_timestamp();
  LOOP
    EXIT WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k2} AND l.granted AND l.pid <> pg_backend_pid())
           OR clock_timestamp() - t0 > interval '15 seconds';
    PERFORM pg_sleep(0.05);
  END LOOP;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k2} AND l.granted AND l.pid <> pg_backend_pid()) THEN
    RAISE EXCEPTION 'S3A_TS_C1_NOT_SEEN {name}: session 2 never started; nothing committed';
  END IF;
  PERFORM pg_sleep(3.0);""")
        body_sql = f"""DO $ts$
DECLARE v_uid uuid := {uid}; a jsonb; t0 timestamptz; other int; rel text; started boolean := false;
BEGIN
  IF v_uid IS NULL OR current_setting('transaction_isolation') <> 'read committed' OR ({pre}) IS NOT TRUE THEN
    RAISE EXCEPTION 'S3A_TS_REFUSED {name}: fixture owner missing, its precondition false, or not READ COMMITTED; nothing committed';
  END IF;
  a := pg_temp.j(pg_temp.call_as(v_uid, {call}, '{role}'));
  PERFORM pg_advisory_xact_lock({k1});
{wait}
  PERFORM set_config('fx.c1', jsonb_build_object('pair', '{name}', 'answer', {ANS}, 'blocked_on', rel,
                                                 'held_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int)::text, true);
END
$ts$;
SELECT 'S3A_TS_C1 ' || current_setting('fx.c1') AS result;
"""
        return (head(f'ts-{name}-s1', f'committing pair {name}, session 1: {c1}, then COMMITS')
                .replace('ONE call that ends in RAISE: the transaction rolls back and nothing persists.',
                         'ONE call that COMMITS its call on the two-session fixture (declared committing session 1).')
                + rd(HELPERS) + body_sql)
    body_sql = f"""DO $ts$
DECLARE v_uid uuid := {uid}; a jsonb; t0 timestamptz; seen boolean; before bigint; waited int;
BEGIN
  IF v_uid IS NULL OR current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'S3A_TS_REFUSED {name}: fixture owner missing or not READ COMMITTED';
  END IF;
  PERFORM pg_advisory_xact_lock({k2});
  t0 := clock_timestamp();
  LOOP
    EXIT WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k1} AND l.granted AND l.pid <> pg_backend_pid())
           OR clock_timestamp() - t0 > interval '15 seconds';
    PERFORM pg_sleep(0.05);
  END LOOP;
  seen := EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k1} AND l.granted AND l.pid <> pg_backend_pid());
  before := (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = v_uid);
  t0 := clock_timestamp();
  SET LOCAL lock_timeout = '20s';
  a := pg_temp.j(pg_temp.call_as(v_uid, {call}, '{role}'));
  waited := (extract(epoch FROM clock_timestamp() - t0) * 1000)::int;
  PERFORM pg_sleep(0.5);   -- keeps the advisory lock so session 1 sees that this session ran
  RAISE EXCEPTION 'S3A_TS_S2 %', jsonb_build_object('pair', '{name}', 'saw_session1', seen,
    'waited_ms', waited, 'answer', {ANS},
    'owner_rows_deleted', before - (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = v_uid),
    'after', {AFTER})::text;
END
$ts$;
"""
    return head(f'ts-{name}-s2', f'committing pair {name}, session 2: {c2} (rolled back)') + rd(HELPERS) + body_sql


for _n in CPAIRS:
    for _w in (1, 2):
        TS_FILES[f'two-session/ts-{_n}-s{_w}.sql'] = ts_commit(_n, _w)
TS_COMMITTING = ['two-session/ts-setup.sql', 'two-session/ts-teardown.sql'] + [f'two-session/ts-{n}-s1.sql' for n in CPAIRS]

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


def red_units(units):
    return {k for k, v in units.items() if v != 'PASS'}


def mutant_verdict(mode, mut_units, fix_units, want=None):
    """-> (ok, catching units, line). A unit red on the fix build proves nothing about a mutant: only units GREEN on
    controls-fix count. At least one must remain, and every predicted unit must be among them."""
    catching = sorted(red_units(mut_units) - red_units(fix_units))
    missed = sorted(set(MUTANTS[mode][4] if want is None else want) - set(catching))
    ok = bool(catching) and not missed
    also = sorted(red_units(mut_units) & red_units(fix_units))
    tail = f' (also red, but red on controls-fix too, not counted: {also})' if also else ''
    if ok:
        return True, catching, f'mutant caught by {catching} (green on controls-fix){tail}'
    if not catching:
        return False, catching, f'mutant NOT PROVEN caught: no unit green on controls-fix went red{tail}'
    return False, catching, f'mutant not caught by {missed} (caught by {catching}){tail}'


def controls_payload(raw, stage):
    """-> (payload, None) or (None, NOT OK line)"""
    st, text = message_of(raw)
    if st is None:
        return None, f'NOT OK {stage}: {text}'
    mode = stage[len('controls-'):]
    if st != 'P0001' or not text.startswith('S3A_CONTROLS '):
        return None, f'NOT OK {stage}: {st} {text[:200]}'
    try:
        res = json.loads(text[len('S3A_CONTROLS '):])
    except ValueError:
        return None, f'NOT OK {stage}: the answer is not complete JSON'
    units = res.get('units', {})
    if res.get('mode') != mode or sorted(units) != sorted(UNIT_NAMES):
        return None, f'NOT OK {stage}: mode {res.get("mode")} units {sorted(set(UNIT_NAMES) ^ set(units))}'
    if res.get('build') != BUILD:
        return None, f'NOT OK {stage}: answer of another generation (build {res.get("build")}, this generator {BUILD})'
    return res, None


def report(raw, stage, fix_raw=None):
    """-> (ok, line). A mutant stage needs fix_raw: the controls-fix answer of the same generation, all units PASS."""
    st, text = message_of(raw)
    if st is None:
        return False, f'NOT OK {stage}: {text}'
    if stage.startswith('controls-'):
        res, bad = controls_payload(raw, stage)
        if bad:
            return False, bad
        units = res['units']
        red = sorted(red_units(units))
        if stage == 'controls-fix':
            return (not red), (f'OK {stage}: {len(units)} units PASS' if not red else f'NOT OK {stage}: red {red}')
        if fix_raw is None:
            return False, f'NOT OK {stage}: a mutant answer is read only with the controls-fix answer of the same generation (report <answer> {stage} <controls-fix answer>)'
        # the controls-fix answer: readable, this generation, every unit PASS (each refusal named; no exception escapes)
        fres, fbad = controls_payload(fix_raw, 'controls-fix')
        if fbad:
            return False, f'NOT OK {stage}: the controls-fix answer given is not readable as this generation ({fbad[:200]})'
        if red_units(fres['units']):
            return False, f'NOT OK {stage}: the controls-fix answer given does not pass (red {sorted(red_units(fres["units"]))})'
        # mutant_verdict subtracts units red on the fix answer; after the two refusals above that set is empty here. Kept:
        # the same function reads the real a13/a16 pair in the self-test, where the subtraction is what decides.
        ok, _c, line = mutant_verdict(res['mode'], units, fres['units'])
        return ok, f'{"OK" if ok else "NOT OK"} {stage}: {line}'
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
        # each refused for its own reason: alone -> the new functions are missing; owed -> the owed purge (real a35)
        why = '"cloud_off_purge missing"' if stage == 'rollback-alone' else '"a purge is owed"'
        ok = st == 'P0001' and 'ROLLBACK ' + V + ' REFUSED' in text and why in text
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


def success_last_line(raw):
    """the dry-run sender's success answer: first line a JSON array of {"line": ...}; -> the last line or None"""
    line = raw.splitlines()[0] if raw.strip() else ''
    try:
        rows = json.loads(line)
    except ValueError:
        return None
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and isinstance(r.get('line'), str) for r in rows):
        return None
    return rows[-1]['line']


ST = lambda b: b['answer']
# per committing pair: what both answers must show (a wrong order or a missing lock shows as the named difference)
# What session 2's wait looks like in pg_locks (WAITS, hand-over "wait-kind table"): a set of correct readings of
# blocked_on (schema.table of the tuple locks session 2 holds while it waits; None = no tuple lock, a wait on the
# transaction id only) and the one reading a wrong build gives. Where the correct reading cannot be known without a
# run, the set holds every correct possibility: "first send tells which".
SETTINGS, PURGES, REQS, MSGS = 'public.cloud_autosave_settings', 'public.cloud_off_purges', 'public.mcp_authorization_requests', 'public.cloud_messages'
WAITS = {
    'lower-vs-off': ({None, SETTINGS}, REQS),
    'off-vs-lower': ({SETTINGS, None}, REQS),
    'purge-vs-on': ({PURGES, None}, None),
    'purge-vs-off': ({PURGES, None}, MSGS),
}
FIRST_SEND_TELLS = sorted(WAITS)   # each accepts two readings until a real answer shows which one Postgres gives


def blocked_ok(name, a):
    ok_set, wrong = WAITS[name]
    return a.get('blocked_on') in ok_set and (wrong is None or a.get('blocked_on') != wrong)


CPAIR_EXPECT = {
    'lower-vs-off': lambda a, b: [
        ('s1 lowered (a changed call)', ST(a)['ok'] and ST(a)['changed']),
        ('s2 waited on the settings row or its transaction, not on a request row', blocked_ok('lower-vs-off', a)),
        ('s2 waited >= 900 ms', b['waited_ms'] >= 900), ('s2 turned off', ST(b)['ok']),
        ('after: deal, generation 2, the request gone, one level_lowered notice',
         b['after'] == dict(b['after'], scope='deal', gen=2, requests=0, notices=['level_lowered']))],
    'off-vs-lower': lambda a, b: [
        ('s1 turned off', ST(a)['ok']),
        ('s2 waited on the settings row, not on a request row', blocked_ok('off-vs-lower', a)),
        ('s2 waited >= 900 ms', b['waited_ms'] >= 900), ('s2 answered unchanged', ST(b)['ok'] and not ST(b)['changed']),
        ('after: deal, generation 1, the request gone, no notice', b['after'] == dict(b['after'], scope='deal', gen=1, requests=0, notices=[]))],
    'purge-vs-on': lambda a, b: [
        ('s1 purged the owner (2 rows)', ST(a)['state'] == 'purged' and ST(a)['rows'] == 2),
        ('s2 waited on the purge row', blocked_ok('purge-vs-on', a)),
        ('s2 waited >= 900 ms', b['waited_ms'] >= 900), ('s2 turned on (not purge_pending)', ST(b)['ok'] and not ST(b)['purge_pending']),
        ('after: on, nothing owed, no message', b['after'] == dict(b['after'], enabled=True, owed=False, msgs=0))],
    'purge-vs-off': lambda a, b: [
        ('s1 purged one row (more left)', ST(a)['state'] == 'more' and ST(a)['rows'] == 1),
        ('s2 waited on the purge row, not on a message row', blocked_ok('purge-vs-off', a)),
        ('s2 waited >= 900 ms', b['waited_ms'] >= 900), ('s2 turned off', ST(b)['ok']),
        ('after: nothing owed, no message', b['after'] == dict(b['after'], owed=False, msgs=0))],
    # SKIP LOCKED: the purge must not wait and must fall through to the younger owed owner (state purged or more)
    'on-vs-purge': lambda a, b: [
        ('s1 refused purge_pending', ST(a)['purge_pending']), ('s2 did not wait (< 500 ms)', b['waited_ms'] < 500),
        ('s2 purged the younger owed owner', ST(b)['state'] in ('purged', 'more')),
        ("s2 deleted none of the owner's rows", b['owner_rows_deleted'] == 0), ('after (in s2): still owed', b['after'].get('owed') is True)],
    'off-vs-purge': lambda a, b: [
        ('s1 turned off', ST(a)['ok']), ('s2 did not wait (< 500 ms)', b['waited_ms'] < 500),
        ('s2 purged the younger owed owner', ST(b)['state'] in ('purged', 'more')),
        ("s2 deleted none of the owner's rows", b['owner_rows_deleted'] == 0)],
}

# The owed-purge queue walked through CPAIR_ORDER, from the setup's rows and each pair's COMMITTED writes (session 2
# always rolls back). Entries: owner key -> [owed since (hours ago, larger = older), message rows].
QUEUE_SETUP = {'3': [3.0, 2], '5': [2.0, 3], '4': [1.0, 2], '6': [0.5, 2]}
S1_EFFECT = {'purge_all': 'oldest purged', 'purge_one': 'oldest -1 row', 'on': 'none (refused purge_pending)',
             'off': 'the owner, if owed, purged in the call', 'setter_lower': 'none'}


def queue_walk(order=None):
    """-> (rows of the table, problems). Fails when a pair's precondition cannot hold in the order (CPAIR_ORDER)."""
    q = {k: list(v) for k, v in QUEUE_SETUP.items()}
    oldest = lambda: max(q, key=lambda k: (q[k][0], k)) if q else None
    rows, bad = [], []
    for n in (order or CPAIR_ORDER):
        k, c1, c2, hold, pre, _keys = CPAIRS[n]
        before = {o: tuple(v) for o, v in q.items()}
        if c1 in ('purge_all', 'purge_one') or c2 in ('purge_all', 'purge_one'):
            if oldest() != k:
                bad.append(f'{n}: owner {k} is not the oldest owed owner ({oldest()})')
            if hold == 'fixed' and len(q) < 2:
                bad.append(f'{n}: no younger owed owner to fall through to')
        if c1 == 'purge_all':
            q.pop(oldest())
        elif c1 == 'purge_one':
            o = oldest()
            q[o][1] -= 1
            if q[o][1] == 0:
                q.pop(o)
        elif c1 == 'off' and k in q:
            q.pop(k)
        rows.append((n, k, sorted(((o, v[0], v[1]) for o, v in before.items()), key=lambda x: -x[1]),
                     S1_EFFECT[c1], sorted(((o, v[0], v[1]) for o, v in q.items()), key=lambda x: -x[1])))
    return rows, bad


QUEUE_ROWS, _qbad = queue_walk()
assert not _qbad, _qbad
assert sorted(CPAIR_EXPECT) == sorted(CPAIRS)


def cpair(name, s1_raw, s2_raw):
    """committing pair verdict -> (ok, line). Session 1 must have COMMITTED (success answer with its S3A_TS_C1 row);
    an error answer from session 1 is NO RESULT (nothing committed; re-send after a fresh precondition)."""
    last = success_last_line(s1_raw)
    if last is None:
        st, text = message_of(s1_raw)
        if text and 'started but never blocked' in str(text):
            return False, f'NOT OK {name}: session 2 ran without waiting on session 1 (a missing lock); nothing committed'
        tail = ' A second NO RESULT on this pair counts as red.' if name in WAITS else ''
        return False, f'NO RESULT {name}: session 1 did not commit ({st} {str(text)[:140]}); re-send once.{tail}'
    if not last.startswith('S3A_TS_C1 {'):
        return False, f'NOT OK {name}: session 1 committed without its row ({last[:100]}): stop and report'
    a = json.loads(last[len('S3A_TS_C1 '):])
    st, text = message_of(s2_raw)
    if st is None:
        return False, f'NOT OK {name}: session 2 committed or was lost ({text[:100]}): stop and report'
    if st != 'P0001' or not text.startswith('S3A_TS_S2 {'):
        return False, f'NOT OK {name}: session 2 answered {st} {text[:140]}'
    b = json.loads(text[len('S3A_TS_S2 '):])
    if a.get('pair') != name or b.get('pair') != name:
        return False, f'NOT OK {name}: answers of another pair'
    if not b.get('saw_session1'):
        return False, f'NO RESULT {name}: session 2 never saw session 1 (session 1 committed: the fixture is consumed)'
    red = [w for w, ok in CPAIR_EXPECT[name](a, b) if not ok]
    return (not red), (f'OK {name}' if not red else f'NOT OK {name}: {red}')


# ------------------------------------------------------------------------------------------------ outputs
def readme():
    return f"""# BACKLOG-4271 step 3, S3-A part 1: migration {V} (message level setting)

Generated by `gen.py` from `lib/ddl.sql`, `lib/functions.sql` and the migrations that last wrote the replaced functions.
Do not hand-edit any file here or the migration. `python3 gen.py check` regenerates in memory and fails on any
difference.

**Not run on any database yet.** Every stage below is written; the run list is in the S3-A PR-1 hand-over on the tracker.

**Thresholds:** {THRESHOLD_BYTES} stored body bytes or {THRESHOLD_ROWS} message and message-file rows (either one exceeded, while the erase job runs live, sends a turn-off to the purge); the purge's per-call byte cap is the byte threshold.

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
V3B_FILE = re.compile(r'/(harness-s3b-[^/]*|apply-20261209110000|rollback-20261209110000|two-session/tsb-[^/]*|cap-erase/[^/]*)\.sql$')
# gen4a.py's files (S3-B V_4a; its version is a placeholder until claimed)
V4A_FILE = re.compile(r'/(harness-v4a-[^/]*|apply-20261210110000|rollback-20261210110000|two-session/tv4a-[^/]*)\.sql$')


# ------------------------------------------------------------------------------------------------ static rules and selftest
# Lock order (decision 2): in each body, the first occurrence of the lead text comes before the first of every follower.
ORDER_RULES = [
    ('set_my_cloud_message_scope', 'FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR UPDATE',
     ['UPDATE public.mcp_authorization_requests', 'UPDATE public.cloud_autosave_settings', 'INSERT INTO public.cloud_account_notices']),
    ('set_my_cloud_autosave', 'PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR UPDATE',
     ['public.cloud_off_purges', 'DELETE FROM public.cloud_todo_history', 'DELETE FROM public.cloud_deals', 'DELETE FROM public.cloud_messages',
      'public._mcp_disconnect_all_for(v_uid']),
    ('set_my_cloud_autosave', 'INSERT INTO public.cloud_off_purges',
     ['PERFORM 1 FROM public.cloud_todo_feed_head', 'DELETE FROM public.cloud_deals', 'DELETE FROM public.cloud_messages']),
    ('set_my_cloud_autosave', 'DELETE FROM public.cloud_off_purges',
     ['PERFORM 1 FROM public.cloud_todo_feed_head', 'DELETE FROM public.cloud_deals', 'DELETE FROM public.cloud_messages']),
    ('cloud_off_purge', 'FOR UPDATE SKIP LOCKED', ['DELETE FROM public.cloud_messages']),
]


def order_problems(mig):
    bad = []
    for fn, lead, followers in ORDER_RULES:
        a = mig.find(f'CREATE OR REPLACE FUNCTION public.{fn}(')
        if a < 0:
            bad.append(f'order: {fn} missing')
            continue
        o = mig.index('AS $f$', a)
        b = mig[o:mig.index('$f$;', o + 6)]
        i = b.find(lead)
        for f in followers:
            j = b.find(f)
            if i < 0 or j < 0 or j < i:
                bad.append(f'order: in {fn}, {lead[:40]} before {f[:40]} ({i}, {j})')
    return bad


assert not order_problems(MIGRATION), order_problems(MIGRATION)


def static_problems(outs):
    bad = order_problems(outs[MIG])
    for p, t in outs.items():
        # the AI-app request id is text (20261112170000:76): never compared with or cast to a uuid
        if re.search(r"mcp_authorization_requests r WHERE r\.id = pg_temp\.f\(|'request_id'\)::uuid", t):
            bad.append(f'{p}: a request id typed as uuid')
        # every controls stage pins its own threshold after the migration text and before the fixture
        if os.path.basename(p).startswith('harness-s3a-controls-'):
            i, j, k = t.find(MIGRATION), t.find(FIXTURE_THRESHOLD), t.find(FIXTURE)
            if not (0 <= i < j < k):
                bad.append(f'{p}: the fixture threshold is not between the migration text and the fixture')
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
        commits = any(p.endswith(c) for c in TS_COMMITTING)
        if not commits and ("RAISE EXCEPTION 'S3A_" not in last_do or not t.rstrip().endswith('$;')):
            bad.append(f'{p}: does not end in its RAISE')
        if commits and "RAISE EXCEPTION 'S3A_" in t[-300:]:
            bad.append(f'{p}: a committing file ends in a RAISE')
    rb = outs[f'{REL}/rollback-{V}.sql']
    first_raise = rb.find("RAISE EXCEPTION 'ROLLBACK")
    if first_raise < 0 or any(0 <= rb.find(f'public.{t}') < first_raise for t in NEW_TABLES):
        bad.append('rollback: the pre-check names a new table before it refuses on the bodies (a database without the migration answers 42P01)')
    m = outs[MIG]
    if NAS_MARKER in m or HOSTED_SPLIT in m:
        bad.append('migration: a database-specific marker in the migration text')
    for k, v in (('bytes', THRESHOLD_BYTES), ('rows', THRESHOLD_ROWS)):
        if m.count(f'SELECT {int(v)}::bigint') != 1 or f'_cloud_off_inline_max_{k}()' not in m:
            bad.append(f'migration: the {k} threshold is not {v}')
    if re.search(r'(?i)\bCONCURRENTLY\b|\bVACUUM\b|ALTER TYPE \S+ ADD VALUE', m):
        bad.append('migration: a statement that cannot run in a transaction')
    return bad


# transcribed from real dry-run database answers of backlog-4273-req stages (scratchpad/4271/handtest-fixes/pr2/,
# first line of each *.answer.txt; random fixture ids replaced by zero ids where they occur)
REAL = {
    'controls-fix-v2': '{"message": "Failed to run sql query: ERROR:  P0001: CONTROLS-ANSWER {\\"meta\\": {\\"mode\\": \\"fix\\", \\"apply_op_md5\\": \\"578937ce684aca20cc9c7d6d6c4bd71c\\"}, \\"units\\": {\\"R1_ai_add_required\\": \\"PASS\\", \\"R6_pull_row_required\\": \\"PASS\\", \\"R8_locked_deal_no_row\\": \\"PASS\\", \\"R3_replay_same_request\\": \\"PASS\\", \\"R7_chatgpt_add_required\\": \\"PASS\\", \\"R2_open_required_counters\\": \\"PASS\\", \\"R4_desktop_adds_unchanged\\": \\"PASS\\", \\"ACID_A_add_history_seq_together\\": \\"PASS\\", \\"ACID_B_desktop_edit_after_ai_add\\": \\"PASS\\", \\"R5_remove_restore_keeps_required\\": \\"PASS\\", \\"R9_cloud_user_direct_not_required\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 161 at RAISE\\n"}\n',
    'c6-clean': '{"message": "Failed to run sql query: ERROR:  P0001: C6-ANSWER clean: post-check passed, body 578937ce684aca20cc9c7d6d6c4bd71c\\nCONTEXT:  PL/pgSQL function inline_code_block line 1 at RAISE\\n"}\nkt-sql: HTTP 400\n',
    # backlog-4271-w two-session setup, a committed answer (scratchpad/4271/k5/nas/w2-setup.out, first line)
    'wbp-setup': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "DO"}, {"line": "WBP_SETUP item b2da9a2db14be5a4b51729343c7c9e2c hist 2 log 0"}]\n',
    # backlog-4271-w two-session pair, session 1 (scratchpad/4271/k5/nas/w4-pristine-a.out, first line)
    'wbp-s1': '{"message": "Failed to run sql query: ERROR:  P0001: WBP_S1 {\\"seen\\": true, \\"s2_pid\\": 21563, \\"held_ms\\": 1998, \\"released\\": true, \\"seen_after_ms\\": 24, \\"tuple_lock_on\\": \\"public.cloud_autosave_settings\\"}\\nCONTEXT:  PL/pgSQL function inline_code_block line 51 at RAISE\\n"}\n',
    'c6-grant_added': '{"message": "Failed to run sql query: ERROR:  P0001: POST-CHECK 20261207100000 FAILED: {no_execute,proacl} (now {\\"proacl\\": [\\"postgres=X/postgres\\", \\"authenticated=X/postgres\\"], \\"proowner\\": \\"postgres\\", \\"proconfig\\": [\\"search_path=\\\\\\"\\\\\\"\\"]}, before {\\"proacl\\": [\\"postgres=X/postgres\\"], \\"proowner\\": \\"postgres\\", \\"proconfig\\": [\\"search_path=\\\\\\"\\\\\\"\\"]})\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}\nkt-sql: HTTP 400\n',
}


# THIS folder's first real answers: the part A rehearsal on the dry-run database at 73da670a3 (2026-12-09 02:34-02:35 UTC),
# scratchpad/4271/window-nas-parta0/run/<key>.out, first line each, transcribed byte for byte (no ids in any of them).
REAL_S3A = {
    'a01-r0': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_R0 {\\"bodies\\": {\\"cloud_off_purge\\": null, \\"_cloud_scope_ready\\": null, \\"_cloud_erase_job_live\\": null, \\"set_my_cloud_autosave\\": \\"4af58ae42a0b2bb90deec5793599f704\\", \\"_cloud_message_scope_gate\\": \\"168a10b46aa5a23fcd7e27d4d81b430a\\", \\"cloud_account_notice_done\\": null, \\"cloud_account_notice_claim\\": null, \\"set_my_cloud_message_scope\\": null, \\"_cloud_off_inline_max_bytes\\": null, \\"_cloud_scope_notice_current\\": null, \\"get_my_cloud_autosave_state\\": \\"b6218470f03cbd8e63cd26d82106e8f9\\"}, \\"ledger\\": [\\"20261203100000\\", \\"20261203110000\\", \\"20261207100000\\"], \\"tables\\": [\\"cloud_messages\\"], \\"switches\\": {\\"id\\": true, \\"one_computer\\": false, \\"messages_upload\\": false}, \\"live_runs_2h\\": 0, \\"fixture_users\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 14 at RAISE\\n"}\n',
    'a02-c6-clean': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_C6 clean: post-check passed\\nCONTEXT:  PL/pgSQL function inline_code_block line 1 at RAISE\\n"}\n',
    'a05-c6-grant_setter_anon': '{"message": "Failed to run sql query: ERROR:  P0001: POST-CHECK 20261209100000 FAILED: {\\"set_my_cloud_message_scope execute anon\\"}\\nCONTEXT:  PL/pgSQL function inline_code_block line 128 at RAISE\\n"}\n',
    'a10-c6-run_twice': '{"message": "Failed to run sql query: ERROR:  P0001: BACKLOG-4271 S3-A 20261209100000: the database is not at the state this migration needs: {\\"public._cloud_message_scope_gate() eea355fb5d73741b5db219db812dcc06\\",\\"public.get_my_cloud_autosave_state() 00f3f758ac7a8827141f117bc431775e\\",\\"public.set_my_cloud_autosave(uuid,boolean,integer,uuid) d3205065d4bfd7f51f1be983b51c2d42\\",\\"objects of 20261209100000 already present\\"}\\nCONTEXT:  PL/pgSQL function inline_code_block line 37 at RAISE\\n"}\n',
    'a13-controls-fix': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"fix\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"FAIL: {\\\\\\"fx\\\\\\": 0, \\\\\\"att\\\\\\": 1, \\\\\\"done\\\\\\": false, \\\\\\"claimed\\\\\\": 1}\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"G4_active_computer\\": \\"PASS\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"ERROR 42702 column reference \\\\\\"k\\\\\\" is ambiguous\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"PASS\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"FAIL: {\\\\\\"gone\\\\\\": true, \\\\\\"inner_ok\\\\\\": null}\\", \\"PURGE2_no_live_job_in_call\\": \\"PASS\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"PASS\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 491 at RAISE\\n"}\n',
    'a14-controls-active_copy': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"active_copy\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"FAIL: {\\\\\\"fx\\\\\\": 0, \\\\\\"att\\\\\\": 1, \\\\\\"done\\\\\\": false, \\\\\\"claimed\\\\\\": 1}\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"G4_active_computer\\": \\"FAIL: {\\\\\\"a\\\\\\": {\\\\\\"ok\\\\\\": false, \\\\\\"error\\\\\\": \\\\\\"computer_not_active\\\\\\"}, \\\\\\"b\\\\\\": {\\\\\\"ok\\\\\\": false, \\\\\\"error\\\\\\": \\\\\\"computer_not_active\\\\\\"}, \\\\\\"c\\\\\\": {\\\\\\"ok\\\\\\": true, \\\\\\"changed\\\\\\": true, \\\\\\"message_scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"scope_text_days\\\\\\": 46, \\\\\\"scope_email_days\\\\\\": 46, \\\\\\"scope_generation\\\\\\": 1}, \\\\\\"d\\\\\\": {\\\\\\"ok\\\\\\": false, \\\\\\"error\\\\\\": \\\\\\"computer_not_active\\\\\\"}, \\\\\\"e\\\\\\": {\\\\\\"ok\\\\\\": false, \\\\\\"error\\\\\\": \\\\\\"computer_not_active\\\\\\"}, \\\\\\"f\\\\\\": {\\\\\\"ok\\\\\\": true, \\\\\\"changed\\\\\\": true, \\\\\\"message_scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"scope_text_days\\\\\\": 30, \\\\\\"scope_email_days\\\\\\": 46, \\\\\\"scope_generation\\\\\\": 2}, \\\\\\"g\\\\\\": {\\\\\\"ok\\\\\\": true, \\\\\\"changed\\\\\\": true, \\\\\\"message_scope\\\\\\": \\\\\\"deal\\\\\\", \\\\\\"scope_text_days\\\\\\": null, \\\\\\"scope_email_days\\\\\\": null, \\\\\\"scope_generation\\\\\\": 3}, \\\\\\"h\\\\\\": {\\\\\\"ok\\\\\\": true, \\\\\\"changed\\\\\\": true, \\\\\\"message_scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"scope_text_days\\\\\\": 46, \\\\\\"scope_email_days\\\\\\": 46, \\\\\\"scope_generation\\\\\\": 4}, \\\\\\"i\\\\\\": {\\\\\\"ok\\\\\\": true, \\\\\\"changed\\\\\\": true, \\\\\\"message_scope\\\\\\": \\\\\\"deal\\\\\\", \\\\\\"scope_text_days\\\\\\": null, \\\\\\"scope_email_days\\\\\\": null, \\\\\\"scope_generation\\\\\\": 5}, \\\\\\"j\\\\\\": {\\\\\\"ok\\\\\\": true, \\\\\\"changed\\\\\\": tr\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"ERROR 42702 column reference \\\\\\"k\\\\\\" is ambiguous\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"PASS\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"FAIL: {\\\\\\"gone\\\\\\": true, \\\\\\"inner_ok\\\\\\": null}\\", \\"PURGE2_no_live_job_in_call\\": \\"PASS\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"PASS\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 491 at RAISE\\n"}\n',
    'a15-controls-batched_no_job': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"batched_no_job\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"FAIL: {\\\\\\"fx\\\\\\": 0, \\\\\\"att\\\\\\": 1, \\\\\\"done\\\\\\": false, \\\\\\"claimed\\\\\\": 1}\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"G4_active_computer\\": \\"PASS\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"ERROR 42702 column reference \\\\\\"k\\\\\\" is ambiguous\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"FAIL: {\\\\\\"a\\\\\\": {\\\\\\"ok\\\\\\": true, \\\\\\"changed\\\\\\": true, \\\\\\"message_scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"scope_text_days\\\\\\": 46, \\\\\\"scope_email_days\\\\\\": 46, \\\\\\"scope_generation\\\\\\": 1}, \\\\\\"n\\\\\\": {\\\\\\"error\\\\\\": \\\\\\"purge_pending\\\\\\", \\\\\\"success\\\\\\": false}, \\\\\\"o\\\\\\": {\\\\\\"deleted\\\\\\": {\\\\\\"deals\\\\\\": 1, \\\\\\"files\\\\\\": 0, \\\\\\"parties\\\\\\": 0, \\\\\\"messages\\\\\\": 1, \\\\\\"checklists\\\\\\": 0, \\\\\\"todo_history\\\\\\": 0, \\\\\\"checklist_items\\\\\\": 0}, \\\\\\"enabled\\\\\\": false, \\\\\\"success\\\\\\": true, \\\\\\"blobs_fenced\\\\\\": 0, \\\\\\"ai_apps_disconnected\\\\\\": 0}, \\\\\\"r0\\\\\\": {\\\\\\"ed\\\\\\": null, \\\\\\"td\\\\\\": null, \\\\\\"gen\\\\\\": 2, \\\\\\"scope\\\\\\": \\\\\\"deal\\\\\\", \\\\\\"raised\\\\\\": true, \\\\\\"enabled\\\\\\": false, \\\\\\"lowered\\\\\\": false, \\\\\\"accepted\\\\\\": 1}, \\\\\\"r1\\\\\\": {\\\\\\"ed\\\\\\": null, \\\\\\"td\\\\\\": null, \\\\\\"gen\\\\\\": 2, \\\\\\"scope\\\\\\": \\\\\\"deal\\\\\\", \\\\\\"raised\\\\\\": true, \\\\\\"enabled\\\\\\": false, \\\\\\"lowered\\\\\\": false, \\\\\\"accepted\\\\\\": 1}}\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"FAIL: {\\\\\\"gone\\\\\\": true, \\\\\\"inner_ok\\\\\\": null}\\", \\"PURGE2_no_live_job_in_call\\": \\"FAIL: {\\\\\\"left\\\\\\": 2, \\\\\\"o_success\\\\\\": true}\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"FAIL: {\\\\\\"left\\\\\\": 2, \\\\\\"o_success\\\\\\": true}\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 491 at RAISE\\n"}\n',
    'a16-controls-expire_raise_only': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"expire_raise_only\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"FAIL: {\\\\\\"fx\\\\\\": 0, \\\\\\"att\\\\\\": 1, \\\\\\"done\\\\\\": false, \\\\\\"claimed\\\\\\": 1}\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"G4_active_computer\\": \\"PASS\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"ERROR 42702 column reference \\\\\\"k\\\\\\" is ambiguous\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"PASS\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"FAIL: {\\\\\\"gone\\\\\\": true, \\\\\\"inner_ok\\\\\\": null}\\", \\"PURGE2_no_live_job_in_call\\": \\"PASS\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"PASS\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 491 at RAISE\\n"}\n',
    'a33-rollback': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_ROLLBACK {\\"bodies\\": {\\"public._cloud_message_scope_gate()\\": \\"168a10b46aa5a23fcd7e27d4d81b430a\\", \\"public.get_my_cloud_autosave_state()\\": \\"b6218470f03cbd8e63cd26d82106e8f9\\", \\"public.set_my_cloud_autosave(uuid,boolean,integer,uuid)\\": \\"4af58ae42a0b2bb90deec5793599f704\\"}, \\"ledger\\": false, \\"tables\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\\n"}\n',
    'a34-rollback-alone': '{"message": "Failed to run sql query: ERROR:  42P01: relation \\"public.cloud_off_purges\\" does not exist\\nLINE 1: EXISTS (SELECT 1 FROM public.cloud_off_purges)\\n                              ^\\nQUERY:  EXISTS (SELECT 1 FROM public.cloud_off_purges)\\nCONTEXT:  PL/pgSQL function inline_code_block line 29 at IF\\n"}\n',
    # this round's sends at 80f8cecc8 (scratchpad/4271/window-nas-parta1/run/<key>.out, first line each)
    'b01-controls-fix': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"fix\\", \\"build\\": \\"dffeb1ddc4c11d0083f2b800f5fc7153\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"PASS\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"G4_active_computer\\": \\"PASS\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"PASS\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"PASS\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"PASS\\", \\"PURGE2_no_live_job_in_call\\": \\"PASS\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"PASS\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 493 at RAISE\\n"}\n',
    'b02-controls-expire_raise_only': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"expire_raise_only\\", \\"build\\": \\"dffeb1ddc4c11d0083f2b800f5fc7153\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"PASS\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"G4_active_computer\\": \\"PASS\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"FAIL: {\\\\\\"lower\\\\\\": true, \\\\\\"widen\\\\\\": true, \\\\\\"narrow\\\\\\": true, \\\\\\"repeat\\\\\\": true, \\\\\\"lower_repeat\\\\\\": true}\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"PASS\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"PASS\\", \\"PURGE2_no_live_job_in_call\\": \\"PASS\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"PASS\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 493 at RAISE\\n"}\n',
    'b03-rollback-alone': '{"message": "Failed to run sql query: ERROR:  P0001: ROLLBACK 20261209100000 REFUSED, nothing changed: {\\"_cloud_off_inline_max_bytes missing\\",\\"_cloud_scope_notice_current missing\\",\\"_cloud_erase_job_live missing\\",\\"_cloud_scope_ready missing\\",\\"_cloud_message_scope_gate 168a10b46aa5a23fcd7e27d4d81b430a\\",\\"set_my_cloud_message_scope missing\\",\\"get_my_cloud_autosave_state b6218470f03cbd8e63cd26d82106e8f9\\",\\"set_my_cloud_autosave 4af58ae42a0b2bb90deec5793599f704\\",\\"cloud_off_purge missing\\",\\"cloud_account_notice_claim missing\\",\\"cloud_account_notice_done missing\\"}\\nCONTEXT:  PL/pgSQL function inline_code_block line 28 at RAISE\\n"}\n',
    # round 4 sends at 1b18096e7 (scratchpad/4271/window-nas-parta2/run/<key>.out, first line each)
    'd01-controls-fix': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"fix\\", \\"build\\": \\"7e1b11a6ac8fb98db21195c17ec2ba51\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"PASS\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"G4_active_computer\\": \\"PASS\\", \\"NOTICE2_done_twice\\": \\"PASS\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"NOTICE4_job_role_only\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"PASS\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"NOTICE3_claim_in_lease\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"PASS\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"PASS\\", \\"PURGE2_no_live_job_in_call\\": \\"PASS\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"PASS\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 541 at RAISE\\n"}\n',
    'd06-controls-purge_row_outside_unit': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"purge_row_outside_unit\\", \\"build\\": \\"7e1b11a6ac8fb98db21195c17ec2ba51\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"PASS\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"G4_active_computer\\": \\"PASS\\", \\"NOTICE2_done_twice\\": \\"PASS\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"NOTICE4_job_role_only\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"PASS\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"NOTICE3_claim_in_lease\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"PASS\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"FAIL: {\\\\\\"o\\\\\\": {\\\\\\"error\\\\\\": \\\\\\"turn_off_failed\\\\\\", \\\\\\"success\\\\\\": false}, \\\\\\"d0\\\\\\": 1, \\\\\\"d1\\\\\\": 1, \\\\\\"fx\\\\\\": 0, \\\\\\"m0\\\\\\": 2, \\\\\\"m1\\\\\\": 2, \\\\\\"rq\\\\\\": true, \\\\\\"s0\\\\\\": {\\\\\\"ed\\\\\\": 46, \\\\\\"td\\\\\\": 46, \\\\\\"gen\\\\\\": 1, \\\\\\"scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"raised\\\\\\": true, \\\\\\"enabled\\\\\\": true, \\\\\\"lowered\\\\\\": false, \\\\\\"accepted\\\\\\": 1}, \\\\\\"s1\\\\\\": {\\\\\\"ed\\\\\\": 46, \\\\\\"td\\\\\\": 46, \\\\\\"gen\\\\\\": 1, \\\\\\"scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"raised\\\\\\": true, \\\\\\"enabled\\\\\\": true, \\\\\\"lowered\\\\\\": false, \\\\\\"accepted\\\\\\": 1}, \\\\\\"a_ok\\\\\\": true, \\\\\\"owed\\\\\\": true}\\", \\"PURGE2_no_live_job_in_call\\": \\"PASS\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"PASS\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 541 at RAISE\\n"}\n',
    # round 5 sends at 46d9c7b22 (scratchpad/4271/window-nas-parta3/run/<key>.out, first line each)
    'f01-controls-fix': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"fix\\", \\"build\\": \\"ef0422dcae4ab9c03aa3c448e654983f\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"PASS\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"TERM3_either_term\\": \\"PASS\\", \\"TERM4_no_live_job\\": \\"PASS\\", \\"TERM5_files_count\\": \\"PASS\\", \\"G4_active_computer\\": \\"PASS\\", \\"NOTICE2_done_twice\\": \\"PASS\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"TERM1_rows_boundary\\": \\"PASS\\", \\"TERM2_bytes_boundary\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"NOTICE4_job_role_only\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"PASS\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"TERM6_owner_rows_only\\": \\"PASS\\", \\"NOTICE3_claim_in_lease\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"PASS\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"PASS\\", \\"PURGE2_no_live_job_in_call\\": \\"PASS\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"PASS\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 635 at RAISE\\n"}\n',
    'f04-controls-rows_ge': '{"message": "Failed to run sql query: ERROR:  P0001: S3A_CONTROLS {\\"mode\\": \\"rows_ge\\", \\"build\\": \\"ef0422dcae4ab9c03aa3c448e654983f\\", \\"units\\": {\\"G0_gate_flag\\": \\"PASS\\", \\"G1_switch_off\\": \\"PASS\\", \\"ST1_state_keys\\": \\"PASS\\", \\"G2_step_required\\": \\"PASS\\", \\"GRANT1_privileges\\": \\"PASS\\", \\"NOT1_GEN_sequence\\": \\"PASS\\", \\"NOTICE_claim_done\\": \\"PASS\\", \\"SET_GATES_refused\\": \\"PASS\\", \\"SET_INPUT_refused\\": \\"PASS\\", \\"TERM3_either_term\\": \\"FAIL: {\\\\\\"neither\\\\\\": \\\\\\"batched\\\\\\", \\\\\\"rows_over\\\\\\": \\\\\\"batched\\\\\\", \\\\\\"bytes_over\\\\\\": \\\\\\"batched\\\\\\"}\\", \\"TERM4_no_live_job\\": \\"PASS\\", \\"TERM5_files_count\\": \\"FAIL: {\\\\\\"at\\\\\\": \\\\\\"batched\\\\\\", \\\\\\"nf\\\\\\": 5, \\\\\\"nm\\\\\\": 4, \\\\\\"file_over\\\\\\": \\\\\\"batched\\\\\\"}\\", \\"G4_active_computer\\": \\"PASS\\", \\"NOTICE2_done_twice\\": \\"PASS\\", \\"G3_age_mode_outcome\\": \\"PASS\\", \\"R4_account_deletion\\": \\"PASS\\", \\"TERM1_rows_boundary\\": \\"FAIL: {\\\\\\"n\\\\\\": 4, \\\\\\"at\\\\\\": \\\\\\"batched\\\\\\", \\\\\\"above\\\\\\": \\\\\\"inline\\\\\\", \\\\\\"below\\\\\\": \\\\\\"batched\\\\\\"}\\", \\"TERM2_bytes_boundary\\": \\"PASS\\", \\"G5_switch_row_missing\\": \\"PASS\\", \\"NOTICE4_job_role_only\\": \\"PASS\\", \\"REQ_expired_each_kind\\": \\"PASS\\", \\"REQ_expired_on_change\\": \\"PASS\\", \\"ST2_reader_role_state\\": \\"PASS\\", \\"TERM6_owner_rows_only\\": \\"FAIL: {\\\\\\"n\\\\\\": 4, \\\\\\"path\\\\\\": \\\\\\"batched\\\\\\", \\\\\\"b_msgs\\\\\\": 5}\\", \\"NOTICE3_claim_in_lease\\": \\"PASS\\", \\"OFF2_reset_on_turn_off\\": \\"PASS\\", \\"PURGE1_batched_turn_off\\": \\"PASS\\", \\"G0b_flag_off_after_setter\\": \\"PASS\\", \\"ACID_units_undone_together\\": \\"PASS\\", \\"PURGE2_no_live_job_in_call\\": \\"PASS\\", \\"PURGE3_refusals_and_dry_run\\": \\"PASS\\", \\"R1_turn_off_deletes_in_call\\": \\"PASS\\", \\"SET_IMP_refused_before_write\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 635 at RAISE\\n"}\n',
    'a35-rollback-owed': '{"message": "Failed to run sql query: ERROR:  P0001: ROLLBACK 20261209100000 REFUSED, nothing changed: {\\"a purge is owed\\"}\\nCONTEXT:  PL/pgSQL function inline_code_block line 36 at RAISE\\n"}\n',
}


def envelope_s3a(real_key, old_marker_payload, new_text):
    """one of THIS folder's real answers with its payload text replaced"""
    line = REAL_S3A[real_key].splitlines()[0]
    msg = json.loads(line)['message']
    assert old_marker_payload in msg, real_key
    return json.dumps({'message': msg.replace(old_marker_payload, new_text)}) + '\n'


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
    for k, (want_st, want_head) in {'a01-r0': ('P0001', 'S3A_R0 {'), 'a13-controls-fix': ('P0001', 'S3A_CONTROLS {'),
                                     'a34-rollback-alone': ('42P01', 'relation "public.cloud_off_purges" does not exist'),
                                     'a35-rollback-owed': ('P0001', f'ROLLBACK {V} REFUSED')}.items():
        st, text = message_of(REAL_S3A[k])
        if (st, text[:len(want_head)]) != (want_st, want_head):
            bad.append(f'real {k}: {st} {text[:80]}')
    st, text = message_of('[{"result": "x"}]\n')
    if st is not None:
        bad.append('a success answer read as an error')
    # 2. the reporter on this folder's REAL answers (REAL_S3A, part A rehearsal at 73da670a3) and payloads derived from them
    def s3a_payload(key):
        return json.loads(message_of(REAL_S3A[key])[1][len('S3A_CONTROLS '):])

    def s3a_env(key, payload):
        """a real controls answer of this folder with its payload replaced (same transport, same marker)"""
        return envelope_s3a(key, message_of(REAL_S3A[key])[1], 'S3A_CONTROLS ' + json.dumps(payload))

    allpass = {u: 'PASS' for u in UNIT_NAMES}
    fixp = lambda units, build=BUILD: s3a_env('a13-controls-fix', {'mode': 'fix', 'build': build, 'units': units})
    mutp = lambda k, units, build=BUILD: s3a_env('a13-controls-fix', {'mode': k, 'build': build, 'units': units})
    fix = fixp(allpass)
    cases = [('fix all PASS', fix, 'controls-fix', None, True)]
    cases.append(('fix one red', fixp(dict(allpass, G1_switch_off='FAIL: {}')), 'controls-fix', None, False))
    cases.append(('fix one unit missing', fixp({u: 'PASS' for u in UNIT_NAMES[1:]}), 'controls-fix', None, False))
    cases.append(('fix one unit errored', fixp(dict(allpass, R4_account_deletion='ERROR 23503 x')), 'controls-fix', None, False))
    cases.append(('fix all PASS of another generation', fixp(allpass, build='0' * 32), 'controls-fix', None, False))
    cases.append(('fix all PASS without a generation', fixp(allpass, build=None), 'controls-fix', None, False))
    # the real a13 answer: three units red on the unmutated build (REQ errored, NOTICE and ACID failed)
    cases.append(('REAL a13 controls-fix as sent', REAL_S3A['a13-controls-fix'], 'controls-fix', None, False))
    a13 = s3a_payload('a13-controls-fix')
    cases.append(('REAL a13 units, this generation', fixp(dict(allpass, **a13['units'])), 'controls-fix', None, False))
    for k in MUTANTS:
        caught = dict(allpass, **{u: 'FAIL: {}' for u in MUTANTS[k][4]})
        cases.append((f'mutant {k} caught', mutp(k, caught), f'controls-{k}', fix, True))
        cases.append((f'mutant {k} not caught', mutp(k, allpass), f'controls-{k}', fix, False))
        cases.append((f'mutant {k} caught, no controls-fix answer', mutp(k, caught), f'controls-{k}', None, False))
        cases.append((f'mutant {k} caught, controls-fix of another generation', mutp(k, caught), f'controls-{k}', fixp(allpass, build='0' * 32), False))
        cases.append((f'mutant {k} caught only by units red on controls-fix', mutp(k, caught), f'controls-{k}',
                      fixp(dict(allpass, **{u: 'FAIL: {}' for u in MUTANTS[k][4]})), False))
        cases.append((f'mutant {k} answer of another generation', mutp(k, caught, build='0' * 32), f'controls-{k}', fix, False))
    # the REAL a16 (expire_raise_only) and a14 (active_copy) answers against the REAL a13: a16 is red only on the three
    # units red on a13, so it is NOT proven caught; read whole, both refuse (a13 does not pass)
    cases.append(('REAL a16 read with REAL a13', REAL_S3A['a16-controls-expire_raise_only'], 'controls-expire_raise_only', REAL_S3A['a13-controls-fix'], False))
    cases.append(('REAL a14 read with REAL a13', REAL_S3A['a14-controls-active_copy'], 'controls-active_copy', REAL_S3A['a13-controls-fix'], False))
    a16 = s3a_payload('a16-controls-expire_raise_only')
    cases.append(('REAL a16 units, this generation, with REAL a13 units', mutp('expire_raise_only', dict(allpass, **a16['units'])), 'controls-expire_raise_only', fixp(dict(allpass, **a13['units'])), False))
    cases.append(('mode mismatch', fix, 'controls-gate_noflag', fix, False))
    for k, mode, want_ok, want_catch in (('a16-controls-expire_raise_only', 'expire_raise_only', False, []),
                                         ('a14-controls-active_copy', 'active_copy', True, ['G4_active_computer']),
                                         ('a15-controls-batched_no_job', 'batched_no_job', True,
                                          ['OFF2_reset_on_turn_off', 'PURGE2_no_live_job_in_call', 'R1_turn_off_deletes_in_call'])):
        # those answers predate the TERM units: read against the prediction of their own generation (round 3)
        got_ok, got_catch, line = mutant_verdict(mode, s3a_payload(k)['units'], a13['units'], want=[u for u in MUTANTS[mode][4] if not u.startswith('TERM')])
        if green_ok:
            got_ok, got_catch = not want_ok, None
        if (got_ok, got_catch) != (want_ok, want_catch):
            bad.append(f'mutant_verdict REAL {k} vs REAL a13: got {got_ok} {got_catch} ({line[:120]})')
    # c6, rollback, r0: the real answers as sent, and wrong readings of them
    cases.append(('REAL a02 c6 clean', REAL_S3A['a02-c6-clean'], 'c6-clean', None, True))
    cases.append(('REAL a05 c6 variant refused, naming its row', REAL_S3A['a05-c6-grant_setter_anon'], 'c6-grant_setter_anon', None, True))
    cases.append(('REAL a10 c6 run twice refused', REAL_S3A['a10-c6-run_twice'], 'c6-run_twice', None, True))
    cases.append(('REAL a05 read as another variant', REAL_S3A['a05-c6-grant_setter_anon'], 'c6-helper_public', None, False))
    cases.append(('c6 variant refused for another row only (derived from REAL a05)',
                  envelope_s3a('a05-c6-grant_setter_anon', message_of(REAL_S3A['a05-c6-grant_setter_anon'])[1],
                               f'POST-CHECK {V} FAILED: {{"set_my_cloud_message_scope body"}}'), 'c6-grant_setter_anon', None, False))
    cases.append(('REAL a02 (clean passed) read as a variant: not refused', REAL_S3A['a02-c6-clean'], 'c6-grant_setter_anon', None, False))
    cases.append(('REAL a33 rollback', REAL_S3A['a33-rollback'], 'rollback', None, True))
    cases.append(('REAL a34 rollback-alone, the old pre-check (42P01)', REAL_S3A['a34-rollback-alone'], 'rollback-alone', None, False))
    cases.append(('REAL a35 rollback-owed', REAL_S3A['a35-rollback-owed'], 'rollback-owed', None, True))
    cases.append(('REAL a35 read as rollback-alone: refused for the wrong reason', REAL_S3A['a35-rollback-owed'], 'rollback-alone', None, False))
    cases.append(('REAL b03 rollback-alone, the new pre-check: refused by the bodies', REAL_S3A['b03-rollback-alone'], 'rollback-alone', None, True))
    cases.append(('REAL b03 read as rollback-owed: refused for the wrong reason', REAL_S3A['b03-rollback-alone'], 'rollback-owed', None, False))
    # the REAL passing controls-fix (b01, this generation) and the REAL expire_raise_only answer of the same generation
    # b01/b02 are of the third-round generation (24 units): read whole they are refused by this generator; their units still
    # decide the verdict function the same way
    cases.append(('REAL b01 controls-fix, older generation', REAL_S3A['b01-controls-fix'], 'controls-fix', None, False))
    cases.append(('REAL b02 expire_raise_only with REAL b01, older generation', REAL_S3A['b02-controls-expire_raise_only'], 'controls-expire_raise_only', REAL_S3A['b01-controls-fix'], False))
    cases.append(('REAL b02 units with REAL b01 units, this generation', mutp('expire_raise_only', dict(allpass, **s3a_payload('b02-controls-expire_raise_only')['units'])),
                  'controls-expire_raise_only', fixp(dict(allpass, **s3a_payload('b01-controls-fix')['units'])), True))
    # this generation's real answers: the passing fix (d01) and the failed-turn-off mutant (d06) read against it
    # d01/d06 are of the round-4 generation (27 units): read whole they are refused by this generator
    cases.append(('REAL d01 controls-fix, older generation', REAL_S3A['d01-controls-fix'], 'controls-fix', None, False))
    cases.append(('REAL d06 purge_row_outside_unit with REAL d01, older generation', REAL_S3A['d06-controls-purge_row_outside_unit'], 'controls-purge_row_outside_unit', REAL_S3A['d01-controls-fix'], False))
    cases.append(('REAL d06 units with REAL d01 units, this generation', mutp('purge_row_outside_unit', dict(allpass, **s3a_payload('d06-controls-purge_row_outside_unit')['units'])),
                  'controls-purge_row_outside_unit', fixp(dict(allpass, **s3a_payload('d01-controls-fix')['units'])), True))
    cases.append(('REAL d06 with REAL b01 (older generation)', REAL_S3A['d06-controls-purge_row_outside_unit'], 'controls-purge_row_outside_unit', REAL_S3A['b01-controls-fix'], False))
    cases.append(('REAL d06 with REAL a13 (red, older generation)', REAL_S3A['d06-controls-purge_row_outside_unit'], 'controls-purge_row_outside_unit', REAL_S3A['a13-controls-fix'], False))
    cases.append(('REAL d06 read as another mutant', REAL_S3A['d06-controls-purge_row_outside_unit'], 'controls-claim_no_lease', REAL_S3A['d01-controls-fix'], False))
    d01u = s3a_payload('d01-controls-fix')['units']
    cases.append(('REAL d01 units with ACID red (a fix build whose turn-off unit leaks)', fixp(dict(d01u, ACID_units_undone_together='FAIL: {}')), 'controls-fix', None, False))
    # this generation's real answers (round 5): the passing fix and the row term at >= read against it
    cases.append(('REAL f01 controls-fix', REAL_S3A['f01-controls-fix'], 'controls-fix', None, True))
    cases.append(('REAL f04 rows_ge with REAL f01', REAL_S3A['f04-controls-rows_ge'], 'controls-rows_ge', REAL_S3A['f01-controls-fix'], True))
    cases.append(('REAL f04 read as bytes_ge', REAL_S3A['f04-controls-rows_ge'], 'controls-bytes_ge', REAL_S3A['f01-controls-fix'], False))
    cases.append(('REAL f04 with REAL d01 (older generation)', REAL_S3A['f04-controls-rows_ge'], 'controls-rows_ge', REAL_S3A['d01-controls-fix'], False))
    # a mutant caught correctly, but the controls-fix answer has another unit red: refused (the fix must pass), not read
    for k in MUTANTS:
        other = next(u for u in UNIT_NAMES if u not in MUTANTS[k][4])
        caught = dict(allpass, **{u: 'FAIL: {}' for u in MUTANTS[k][4]})
        cases.append((f'mutant {k} caught, controls-fix red on another unit ({other})', mutp(k, caught), f'controls-{k}',
                      fixp(dict(allpass, **{other: 'FAIL: {}'})), False))
    cases.append(('mutant read against an unreadable controls-fix answer', mutp('active_copy', dict(allpass, G4_active_computer='FAIL: {}')),
                  'controls-active_copy', '[{"result": "x"}]\n', False))
    cases.append(('REAL b02 expire_raise_only without a controls-fix answer', REAL_S3A['b02-controls-expire_raise_only'], 'controls-expire_raise_only', None, False))
    cases.append(('REAL b02 expire_raise_only with REAL a13 (red, older generation)', REAL_S3A['b02-controls-expire_raise_only'], 'controls-expire_raise_only', REAL_S3A['a13-controls-fix'], False))
    cases.append(('REAL a16 expire_raise_only (older generation) with REAL b01', REAL_S3A['a16-controls-expire_raise_only'], 'controls-expire_raise_only', REAL_S3A['b01-controls-fix'], False))
    cases.append(('REAL a01 r0', REAL_S3A['a01-r0'], 'r0', None, True))
    cases.append(('a success answer', '[{"result": "S3A_C6 clean"}]\n', 'c6-clean', None, False))
    wold = message_of(REAL['wbp-s1'])[1]
    s1 = lambda d: envelope('wbp-s1', wold, 'S3A_TS_S1 ' + json.dumps(d))
    s2 = lambda d: envelope('wbp-s1', wold, 'S3A_TS_S2 ' + json.dumps(d))
    A1 = {'order': 'off-first', 'answer_ok': True, 'seen_blocked': True, 'held_ms': 1050}
    B1 = {'order': 'off-first', 'saw_session1': True, 'waited_ms': 1010, 'answer_ok': True, 'error': None}
    pcases = [('pair pass', s1(A1), s2(B1), True), ('pair s2 did not wait', s1(A1), s2(dict(B1, waited_ms=40)), False),
              ('pair s1 never saw s2', s1(dict(A1, seen_blocked=False)), s2(B1), False),
              ('pair s2 refused', s1(A1), s2(dict(B1, answer_ok=False, error='turn_off_failed')), False),
              ('pair s2 committed', s1(A1), '[{"result": "x"}]\n', False), ('pair other order', s1(dict(A1, order='setter-first')), s2(B1), False)]
    # committing pairs: the real committed envelope (wbp-setup) with this folder's row; session 2 in the real error envelope.
    # blocked_on readings: 'public.cloud_autosave_settings' is the format a real answer showed for a session waiting on a
    # settings row it had tuple-locked (k5/nas/w4-pristine-a.out, "tuple_lock_on"); every other reading below (None, the
    # purge, request and message tables) is SHAPE ASSUMED, unproven until the first send.
    rows = json.loads(REAL['wbp-setup'].splitlines()[0])
    c1 = lambda d: json.dumps(rows[:-1] + [{'line': 'S3A_TS_C1 ' + json.dumps(d)}]) + '\n'
    ans = lambda **k: dict({'ok': True, 'changed': False, 'purge_pending': False, 'state': None, 'rows': None}, **k)
    proven_settings = json.loads(message_of(REAL['wbp-s1'])[1][len('WBP_S1 '):])['tuple_lock_on']
    assert proven_settings == SETTINGS
    good = {
        'lower-vs-off': ({'answer': ans(changed=True)},
                         {'waited_ms': 1010, 'answer': ans(), 'owner_rows_deleted': 0,
                          'after': {'scope': 'deal', 'gen': 2, 'requests': 0, 'notices': ['level_lowered'], 'enabled': False}}),
        'off-vs-lower': ({'answer': ans()},
                         {'waited_ms': 1010, 'answer': ans(), 'owner_rows_deleted': 0, 'after': {'scope': 'deal', 'gen': 1, 'requests': 0, 'notices': []}}),
        'purge-vs-on': ({'answer': ans(state='purged', rows=2)},
                        {'waited_ms': 1010, 'answer': ans(), 'owner_rows_deleted': 0, 'after': {'enabled': True, 'owed': False, 'msgs': 0}}),
        'purge-vs-off': ({'answer': ans(state='more', rows=1)},
                         {'waited_ms': 1010, 'answer': ans(), 'owner_rows_deleted': 2, 'after': {'owed': False, 'msgs': 0}}),
        'on-vs-purge': ({'answer': ans(ok=False, purge_pending=True), 'blocked_on': None},
                        {'waited_ms': 30, 'answer': ans(state='purged', rows=2), 'owner_rows_deleted': 0, 'after': {'owed': True}}),
        'off-vs-purge': ({'answer': ans(), 'blocked_on': None},
                         {'waited_ms': 30, 'answer': ans(state='purged', rows=2), 'owner_rows_deleted': 0, 'after': {'owed': True}}),
    }
    # what a purge WITHOUT SKIP LOCKED shows (the stated control of D2): it waits on the owner's row ~3 s, then takes it
    # (on-vs-purge: the row is still there, so it purges the owner's rows) or skips the row deleted meanwhile (off-vs-purge)
    noskip = {
        'on-vs-purge': lambda b: dict(b, waited_ms=3100, owner_rows_deleted=2),
        'off-vs-purge': lambda b: dict(b, waited_ms=3100),
    }
    ccases = []
    for n in CPAIR_ORDER:
        a0, b0 = good[n]
        b0 = dict(b0, pair=n, saw_session1=True)
        if n in WAITS:
            ok_set, wrong_rel = WAITS[n]
            for r in sorted(ok_set, key=lambda x: str(x)):
                tag = 'proven format' if r == proven_settings else 'shape assumed'
                ccases.append((f'cpair {n} pass, blocked_on {r} ({tag})', n, c1(dict(a0, pair=n, held_ms=1050, blocked_on=r)), s2(b0), True))
            base_a = dict(a0, pair=n, held_ms=1050, blocked_on=sorted(ok_set, key=lambda x: str(x))[0])
            if wrong_rel is not None:
                ccases.append((f'cpair {n} wrong lock order: blocked on {wrong_rel} (shape assumed)', n, c1(dict(base_a, blocked_on=wrong_rel)), s2(b0), False))
            ccases.append((f'cpair {n} blocked on an unexpected table', n, c1(dict(base_a, blocked_on='public.cloud_deals')), s2(b0), False))
            ccases.append((f'cpair {n} s2 did not wait', n, c1(base_a), s2(dict(b0, waited_ms=40)), False))
            ccases.append((f'cpair {n} missing lock: s2 ran, never blocked', n,
                           envelope('wbp-s1', wold, f'S3A_TS_C1_NOT_SEEN {n}: session 2 started but never blocked; nothing committed'), s2(b0), False))
        else:
            base_a = dict(a0, pair=n, held_ms=3050)
            ccases.append((f'cpair {n} pass (shape assumed)', n, c1(base_a), s2(b0), True))
            ccases.append((f'cpair {n} purge without SKIP LOCKED', n, c1(base_a), s2(noskip[n](b0)), False))
            ccases.append((f'cpair {n} purge found nothing to fall through to', n, c1(base_a), s2(dict(b0, answer=ans(state='none', rows=0))), False))
        ccases.append((f'cpair {n} session 2 never saw session 1', n, c1(base_a), s2(dict(b0, saw_session1=False)), False))
        ccases.append((f'cpair {n} session 1 not committed (never started)', n,
                       envelope('wbp-s1', wold, f'S3A_TS_C1_NOT_SEEN {n}: session 2 never started; nothing committed'), s2(b0), False))
        ccases.append((f'cpair {n} session 2 committed', n, c1(base_a), '[{"line": "x"}]\n', False))
        ccases.append((f'cpair {n} another pair', n, c1(dict(base_a, pair='x')), s2(b0), False))
    for name, n, r1, r2, want in ccases:
        got, line = cpair(n, r1, r2)
        if green_ok:
            got = True
        if got != want:
            bad.append(f'{name}: got {got} ({line[:100]})')
    # the wrong-order readings, written out here (not derived from WAITS): each must read NOT OK
    for n, wrong_rel in (('lower-vs-off', 'public.mcp_authorization_requests'), ('off-vs-lower', 'public.mcp_authorization_requests'),
                         ('purge-vs-off', 'public.cloud_messages')):
        a0, b0 = good[n]
        got, line = cpair(n, c1(dict(a0, pair=n, held_ms=1050, blocked_on=wrong_rel)), s2(dict(b0, pair=n, saw_session1=True)))
        if (got if not green_ok else False):
            bad.append(f'cpair {n}: the wrong-order reading {wrong_rel} read OK')
        elif green_ok:
            bad.append('control')
    # the missing-lock answer reads NOT OK (not NO RESULT); the never-started answer reads NO RESULT
    if not green_ok:
        if not cpair('lower-vs-off', envelope('wbp-s1', wold, 'S3A_TS_C1_NOT_SEEN lower-vs-off: session 2 started but never blocked; nothing committed'), s2({}), )[1].startswith('NOT OK'):
            bad.append('missing lock not NOT OK')
        if not cpair('lower-vs-off', envelope('wbp-s1', wold, 'S3A_TS_C1_NOT_SEEN lower-vs-off: session 2 never started; nothing committed'), s2({}))[1].startswith('NO RESULT'):
            bad.append('never started not NO RESULT')
    # the queue walk must fail on an order where a pair's precondition cannot hold
    for what, order in (('off-vs-purge before on-vs-purge (R5 no longer owed)', ['purge-vs-on', 'purge-vs-off', 'off-vs-purge', 'on-vs-purge']),
                        ('purge-vs-off before purge-vs-on', ['purge-vs-off', 'purge-vs-on', 'on-vs-purge', 'off-vs-purge'])):
        if not queue_walk(order)[1] and not green_ok:
            bad.append(f'queue walk did not fail: {what}')
    for name, r1, r2, want in pcases:
        got, line = pair(r1, r2, 'off-first')
        if green_ok:
            got = True
        if got != want:
            bad.append(f'{name}: got {got} ({line[:100]})')
    for name, raw, stage, fx, want in cases:
        try:   # a reader that throws on a case is a named failure of that case, not an exit of the self-test
            got, line = report(raw, stage, fx)
        except Exception as exc:
            got, line = None, f'CRASH {type(exc).__name__}: {exc}'
        if green_ok:
            got = True
        if got != want:
            bad.append(f'reporter {name}: got {got} ({line[:100]})')
    # 3. static rules: each mutation of the generated texts must turn a rule red
    muts = [('guard removed', f'{REL}/harness-s3a-controls-fix.sql', '/*REFUSE:hosted*/', ''),
            ('a COMMIT added', f'{REL}/harness-s3a-c6-clean.sql', "DO $c6$ BEGIN", "COMMIT;\nDO $c6$ BEGIN"),
            ('a cancel handler', f'{REL}/harness-s3a-r0.sql', 'DECLARE v jsonb;\nBEGIN', 'DECLARE v jsonb;\nBEGIN\n  BEGIN NULL; EXCEPTION WHEN query_canceled THEN NULL; END;'),
            ('the row threshold changed in the migration', MIG, f'SELECT {THRESHOLD_ROWS}::bigint', f'SELECT {THRESHOLD_ROWS + 1}::bigint'),
            ('the byte threshold changed in the migration', MIG, f'SELECT {THRESHOLD_BYTES}::bigint', f'SELECT {THRESHOLD_BYTES - 1}::bigint'),
            ('requests expired before the settings lock (the review B3 mutation)', MIG,
             "  SELECT x.enabled, x.message_scope, x.scope_text_days, x.scope_email_days, x.active_install_id, x.scope_generation\n",
             "  UPDATE public.mcp_authorization_requests r SET expires_at = '-infinity'\n   WHERE r.claimed_by = v_uid AND r.status = 'pending' AND r.expires_at > now();\n"
             "  SELECT x.enabled, x.message_scope, x.scope_text_days, x.scope_email_days, x.active_install_id, x.scope_generation\n"),
            ('turn-off disconnects before the settings lock', MIG,
             "  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR UPDATE;\n",
             "  v_ai := public._mcp_disconnect_all_for(v_uid, 'cloud_off');\n  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR UPDATE;\n"),
            ('the request id cast to uuid again (review B1)', f'{REL}/harness-s3a-controls-fix.sql',
             "WHERE r.id = pg_temp.tx('RQ'))", "WHERE r.id = pg_temp.f('RQ'))"),
            ('the fixture threshold left out (review B2)', f'{REL}/harness-s3a-controls-fix.sql',
             "-- FIXTURE THRESHOLD:", "-- FIXTURE THRESHOLD WAS HERE:"),
            ('rollback pre-check reads a new table before its body refusal (the a34 answer)', f'{REL}/rollback-{V}.sql',
             "  IF cardinality(bad) > 0 THEN\n    RAISE EXCEPTION 'ROLLBACK " + V + " REFUSED, nothing changed: %', bad;\n  END IF;\n  IF EXISTS (SELECT 1 FROM public.cloud_autosave_settings",
             "  IF EXISTS (SELECT 1 FROM public.cloud_autosave_settings"),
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
        # the files of 20261209110000 are gen3b.py's (its own check)
        extra = sorted(p for p in on_disk - set(OUTS) if not V3B_FILE.search(p) and not V4A_FILE.search(p))
        sp = static_problems(OUTS)
        ok = not diff and not extra and not sp
        print('check: OK' if ok else f'check: differ {diff} extra {extra} static {sp}')
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['report'] and len(cmd) in (3, 4):
        ok, line = report(open(cmd[1], encoding='utf-8').read(), cmd[2],
                          open(cmd[3], encoding='utf-8').read() if len(cmd) == 4 else None)
        print(line)
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['queue']:
        for n, k, before, eff, after in QUEUE_ROWS:
            print(n, 'owner', k, '| before', before, '| s1 commits:', eff, '| after', after)
        sys.exit(0)
    if cmd[:1] == ['cpair'] and len(cmd) == 4:
        ok, line = cpair(cmd[1], open(cmd[2], encoding='utf-8').read(), open(cmd[3], encoding='utf-8').read())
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
