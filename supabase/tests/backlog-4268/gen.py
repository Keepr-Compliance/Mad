#!/usr/bin/env python3
"""BACKLOG-4268 PR-1: migration 20261210100000 (security notice retry policy) and its staged controls.

Writes:
  supabase/migrations/20261210100000_backlog_4268_notice_retry.sql   the migration
  apply-20261210100000.sql       the migration text unchanged, then its ledger row (one call)
  rollback-20261210100000.sql    the three claim statements back byte for byte; new objects dropped
  harness-4268-*.sql             staged controls (each ends in RAISE: nothing persists). Each runs the apply texts of
                                 20261209100000 and 20261209110000 first (the dry-run database holds them only during a
                                 committing sitting)
  two-session/ts-*.sql           the two-session lease control (dry-run database only; setup, reset and teardown COMMIT)
  README.md

The kit pieces (guard, helpers, fixture, answer parsers, static rules) are imported from ../backlog-4271-s3a/gen.py and
gen3b.py, whose outputs this file never changes.

`python3 gen.py`                         writes the files
`python3 gen.py check`                   regenerates in memory; fails if a written file differs or a static rule is red
`python3 gen.py bodies`                  every body md5 and every mutant md5
`python3 gen.py predictions`             the predicted red units of every mutant (written before any send)
`python3 gen.py report <answer> <stage> [<controls-fix answer>]`   reads one saved answer (OK / NOT OK, exit 0 / 1)
`python3 gen.py cpair <name> <s1 answer> <s2 answer>`             a two-session pair's verdict
`python3 gen.py selftest [--control-green-ok]`
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'backlog-4271-s3a'))
import gen as A  # noqa: E402  (20261209100000's generator: module-level texts only)
import gen3b as B  # noqa: E402  (20261209110000's generator: module-level texts only)

md5, rd, lit, once = A.md5, A.rd, A.lit, A.once
REPO = A.REPO
REL = 'supabase/tests/backlog-4268'

# ------------------------------------------------------------------------------------------------ version and owner switches
V = '20261210100000'            # claimed for BACKLOG-4268 PR-1 by the release coordinator (tracker row 2ed5f6a3)
NAME = 'backlog_4268_notice_retry'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
# The next migration on this lane (S3-B PR-B1, "V_4a"), claimed in the same tracker row. It replaces ai_app_notice_claim
# again; this migration's rollback refuses while its ledger row exists.
V4A = '20261210110000'
# OWNER QUESTION Q1 (awaits owner): give up on a notice only when BOTH hold: GIVEUP_AFTER since the row's first claim AND
# at least GIVEUP_MIN_CLAIMS claims. Changing it after this migration merges needs a new migration and a new kit final.
GIVEUP_AFTER = '24 hours'
GIVEUP_MIN_CLAIMS = 8
# OWNER QUESTION Q6 (awaits owner): the account-notice copy (no writer caller and no sender yet) gets the same policy now.
# False: its claim, its columns, and its rows in the give-up list and acknowledgement are left out of this migration.
INCLUDE_ACCOUNT_COPY = True
# Engineering constants (rev 3 §B, §C)
BACKOFF_MINUTES = [5, 5, 10, 15, 30, 60]    # after claim n (1-based); every later claim: the last value
SLACK = "interval '1 minute'"               # due and lease filters: a step lands on the next 5-minute cron tick
LEASE = "interval '5 minutes'"
KEEP_DAYS, KEEP_FAILED_DAYS = 30, 90
LIST_LIMIT = ACK_LIMIT = 500
REALERT_SOON, REALERT_LATER, REALERT_SWITCH = '1 hour', '24 hours', '24 hours'

S1 = 'supabase/migrations/20261123100000_backlog_4263_one_computer.sql'
M2 = 'supabase/migrations/20261203110000_backlog_4271_message_readers.sql'
VA_MIG = A.MIG          # 20261209100000
VB = B.V                # 20261209110000


def statement(src, head, tail_lines):
    """the CREATE statement at head through its closing '$fn$;' / '$f$;', plus the given following lines"""
    a = once(src, head, head)
    m = re.compile(r'AS (\$fn?\$)').search(src, a)
    tag = m.group(1)
    b = src.index(tag + ';', m.end()) + len(tag) + 1
    rest = src[b:]
    for line in tail_lines:
        assert rest.startswith('\n' + line), (head, line, rest[:200])
        rest = rest[len(line) + 1:]
        b += len(line) + 1
    return src[a:b]


def body(stmt):
    m = re.search(r'AS (\$fn?\$)', stmt)
    return stmt[m.end():stmt.rindex(m.group(1))]


# ------------------------------------------------------------------------------------------------ the three copies
KIND = {
    'connect': dict(tbl='ai_app_connect_notices', ev='connected_at', claim='ai_app_notice_claim', done='ai_app_notice_done',
                    src=M2, tag='', ret='n.id, n.user_id, n.provider, n.replaced, n.connected_at, n.attempts, n.can_change_todos',
                    keys="jsonb_build_object('id', u.id, 'user_id', u.user_id, 'provider', u.provider, 'replaced', u.replaced,\n"
                         "                                               'connected_at', u.connected_at, 'attempts', u.attempts,\n"
                         "                                               'can_change_todos', u.can_change_todos)",
                    done_src='supabase/migrations/20261118180000_backlog_4263_ai_app_connect_notice.sql'),
    'move': dict(tbl='cloud_computer_move_notices', ev='moved_at', claim='cloud_computer_move_notice_claim',
                 done='cloud_computer_move_notice_done', src=S1, tag='move_',
                 ret='n.id, n.user_id, n.moved_at, n.attempts',
                 keys="jsonb_build_object('id', u.id, 'user_id', u.user_id, 'moved_at', u.moved_at, 'attempts', u.attempts)",
                 done_src=S1),
    'account': dict(tbl='cloud_account_notices', ev='created_at', claim='cloud_account_notice_claim',
                    done='cloud_account_notice_done', src=VA_MIG, tag='account_notice_',
                    ret='n.id, n.user_id, n.kind, n.created_at, n.attempts',
                    keys="jsonb_build_object('id', u.id, 'user_id', u.user_id, 'kind', u.kind, 'created_at', u.created_at,\n"
                         "                                               'attempts', u.attempts)",
                    done_src=VA_MIG),
}
ALL_KINDS = ['connect', 'move', 'account']
KINDS = ALL_KINDS if INCLUDE_ACCOUNT_COPY else ['connect', 'move']
CLAIM_SIG = {k: f'public.{KIND[k]["claim"]}(integer)' for k in ALL_KINDS}
DONE_SIG = {k: f'public.{KIND[k]["done"]}(uuid,integer,text,text)' for k in ALL_KINDS}
_tail = lambda fn, sig, role: [f'REVOKE ALL ON FUNCTION public.{fn}({sig}) FROM PUBLIC, anon, authenticated, service_role;',
                               f'GRANT EXECUTE ON FUNCTION public.{fn}({sig}) TO {role};']
OLD_CLAIM = {}
for _k in ALL_KINDS:
    _src = rd(KIND[_k]['src'])
    OLD_CLAIM[_k] = statement(_src, f'CREATE OR REPLACE FUNCTION public.{KIND[_k]["claim"]}(p_limit integer)',
                              _tail(KIND[_k]['claim'], 'integer', 'service_role'))
OLD_CLAIM_MD5 = {_k: md5(body(OLD_CLAIM[_k])) for _k in ALL_KINDS}
# the same values the production kit pins independently (postcheck-final-m2 / -s3a1): a moved merged statement stops here
assert OLD_CLAIM_MD5 == {'connect': '3afa9732c3215251ec292b1cf67b70a2', 'move': '7e53fdbc192927ebfffc815cb37c1bc4',
                         'account': '33a50469afc6e47d787b85e172db87aa'}, OLD_CLAIM_MD5
OLD_DONE_MD5 = {}
for _k in ALL_KINDS:
    _st = statement(rd(KIND[_k]['done_src']), f'CREATE OR REPLACE FUNCTION public.{KIND[_k]["done"]}(p_id uuid',
                    _tail(KIND[_k]['done'], 'uuid, integer, text, text', 'service_role'))
    OLD_DONE_MD5[_k] = md5(body(_st))
OLD_DONE = {}
for _k in ALL_KINDS:
    OLD_DONE[_k] = statement(rd(KIND[_k]['done_src']), f'CREATE OR REPLACE FUNCTION public.{KIND[_k]["done"]}(p_id uuid',
                             _tail(KIND[_k]['done'], 'uuid, integer, text, text', 'service_role'))
assert OLD_DONE_MD5 == {'connect': '6d07ede92141851e588006d19bfc20c5', 'move': 'b4b115cf7f04d19977baf0b5a622032a',
                        'account': '926c4e6f0307e4d8e2f9f1dfee5b489e'}, OLD_DONE_MD5


def claim_stmt(k):
    d = KIND[k]
    t, ev = d['tbl'], d['ev']
    delay = (f"public._security_notice_backoff(n.attempts + 1)")
    return f"""CREATE OR REPLACE FUNCTION public.{d['claim']}(p_limit integer)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_rows jsonb;
  v_after interval;
  v_min integer;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:{d['tag']}claim*/
    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';
  END IF;
  SELECT g.give_up_after, g.give_up_min_claims INTO v_after, v_min FROM public._security_notice_giveup() g;
  -- give up: due, lease free, first claimed at least v_after ago AND claimed at least v_min times
  UPDATE public.{t} n
     SET status = 'failed', last_error = coalesce(n.last_error, 'attempts'), lease_until = NULL
   WHERE n.id IN (SELECT x.id FROM public.{t} x
                   WHERE x.status = 'due'
                     AND (x.lease_until IS NULL OR x.lease_until <= now() + {SLACK})   /*LEASE:giveup*/
                     AND x.first_attempt_at <= now() - v_after   /*GIVEUP:time*/
                     AND x.attempts >= v_min   /*GIVEUP:count*/
                   LIMIT 500 FOR UPDATE SKIP LOCKED);
  -- retention: finished rows after {KEEP_DAYS} days; a given-up row only once its alert is acknowledged, after {KEEP_FAILED_DAYS} days
  DELETE FROM public.{t} n
   WHERE n.id IN (SELECT x.id FROM public.{t} x
                   WHERE (x.status IN ('sent', 'queued', 'skipped') AND x.{ev} < now() - interval '{KEEP_DAYS} days')   /*KEEP:finished*/
                      OR (x.status = 'failed' AND x.alerted_at IS NOT NULL AND x.{ev} < now() - interval '{KEEP_FAILED_DAYS} days')   /*KEEP:failed*/
                   LIMIT 500 FOR UPDATE SKIP LOCKED);
  WITH c AS (
    SELECT x.id FROM public.{t} x
     WHERE x.status = 'due'
       AND (x.lease_until IS NULL OR x.lease_until <= now() + {SLACK})   /*LEASE:free*/
       AND (x.next_attempt_at IS NULL OR x.next_attempt_at <= now() + {SLACK})   /*DUE:next*/
     ORDER BY x.{ev}, x.id
     LIMIT least(greatest(coalesce(p_limit, 0), 0), 50)   /*CAP:limit*/
     FOR UPDATE SKIP LOCKED),
  u AS (
    UPDATE public.{t} n
       SET attempts = n.attempts + 1, lease_until = now() + {LEASE},
           first_attempt_at = coalesce(n.first_attempt_at, now()),   /*FIRST:keep*/
           next_attempt_at = now() + {delay}   /*NEXT:claim*/
      FROM c
     WHERE n.id = c.id
    RETURNING {d['ret']})
  SELECT coalesce(jsonb_agg({d['keys']} ORDER BY u.{ev}, u.id), '[]'::jsonb)   /*KEYS:claim*/
    INTO v_rows
    FROM u;
  RETURN v_rows;
END
$fn$;
REVOKE ALL ON FUNCTION public.{d['claim']}(integer) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.{d['claim']}(integer) TO service_role;
"""


def _offer(a):
    return (f"{a}.status = 'failed' AND {a}.alerted_at IS NULL\n"
            f"                       AND ({a}.alert_tried_at IS NULL OR {a}.alert_tried_at <= now() - CASE WHEN now() - {a}.gave_up_at < interval '{REALERT_SWITCH}'\n"
            f"                                                                          THEN interval '{REALERT_SOON}' ELSE interval '{REALERT_LATER}' END)")


def list_part(k):
    t = KIND[k]['tbl']
    return f"""  WITH u AS (
    UPDATE public.{t} n
       SET gave_up_at = coalesce(n.gave_up_at, now()),   /*GAVEUP:write*/
           alert_tried_at = now()   /*TRIED:write*/
     WHERE n.id IN (SELECT x.id FROM public.{t} x
                     WHERE {_offer('x')}   /*OFFER:inner*/
                     ORDER BY x.id LIMIT {LIST_LIMIT} FOR UPDATE SKIP LOCKED)   /*OFFER:skip*/
       AND {_offer('n')}   /*OFFER:outer*/
    RETURNING n.id, coalesce(n.last_error, 'attempts') AS code)
  SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id, 'code', u.code) ORDER BY u.id), '[]'::jsonb) INTO v_{k} FROM u;
"""


def list_stmt():
    return f"""CREATE OR REPLACE FUNCTION public.security_notice_gave_up_list()
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
{''.join(f'  v_{k} jsonb;{chr(10)}' for k in KINDS)}BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:gave_up_list*/
    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';
  END IF;
  -- one lease per offered row: gave_up_at is written once (the first offer), alert_tried_at on every offer; a row is
  -- offered again only when its lease is {REALERT_SOON} old ({REALERT_LATER} once it gave up more than {REALERT_SWITCH} ago)
{''.join(list_part(k) for k in KINDS)}  RETURN jsonb_build_object({', '.join(f"'{k}', v_{k}" for k in KINDS)});
END
$fn$;
REVOKE ALL ON FUNCTION public.security_notice_gave_up_list() FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.security_notice_gave_up_list() TO service_role;
"""


def ack_stmt():
    parts = ''.join(f"""  UPDATE public.{KIND[k]['tbl']} n SET alerted_at = now()
   WHERE n.id = ANY (p_ids) AND n.status = 'failed' AND n.alerted_at IS NULL;   /*ACK:scope*/
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_total := v_total + v_n;
""" for k in KINDS)
    return f"""CREATE OR REPLACE FUNCTION public.security_notice_gave_up_ack(p_ids uuid[])
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_n integer;
  v_total integer := 0;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:gave_up_ack*/
    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';
  END IF;
  IF p_ids IS NULL OR cardinality(p_ids) > {ACK_LIMIT} THEN   /*ACK:cap*/
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'security_notice_gave_up_ack: between 0 and {ACK_LIMIT} ids';
  END IF;
{parts}  RETURN v_total;
END
$fn$;
REVOKE ALL ON FUNCTION public.security_notice_gave_up_ack(uuid[]) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.security_notice_gave_up_ack(uuid[]) TO service_role;
"""


_bo = BACKOFF_MINUTES
BACKOFF_STMT = f"""CREATE OR REPLACE FUNCTION public._security_notice_backoff(p_claims integer)
RETURNS interval LANGUAGE sql IMMUTABLE SET search_path = '' AS $fn$
  SELECT CASE {' '.join(f"WHEN p_claims = {i + 1} THEN interval '{m} minutes'" for i, m in enumerate(_bo[:-1]))}
              ELSE interval '{_bo[-1]} minutes' END
$fn$;
REVOKE ALL ON FUNCTION public._security_notice_backoff(integer) FROM PUBLIC, anon, authenticated, service_role;
"""
GIVEUP_STMT = f"""CREATE OR REPLACE FUNCTION public._security_notice_giveup()
RETURNS TABLE (give_up_after interval, give_up_min_claims integer) LANGUAGE sql IMMUTABLE SET search_path = '' AS $fn$
  SELECT interval '{GIVEUP_AFTER}', {GIVEUP_MIN_CLAIMS}
$fn$;
REVOKE ALL ON FUNCTION public._security_notice_giveup() FROM PUBLIC, anon, authenticated, service_role;
"""
NEW_COLS = [('next_attempt_at', 'timestamp with time zone', 'now()'), ('first_attempt_at', 'timestamp with time zone', None),
            ('gave_up_at', 'timestamp with time zone', None), ('alerted_at', 'timestamp with time zone', None),
            ('alert_tried_at', 'timestamp with time zone', None)]
DDL = '\n'.join(f"ALTER TABLE public.{KIND[k]['tbl']}\n" + ',\n'.join(
    f"  ADD COLUMN {c} timestamptz NULL" + (f' DEFAULT {dflt}' if dflt else '') for c, _, dflt in NEW_COLS) + ';'
    for k in KINDS) + '\n'

FN = {}   # name -> (signature for to_regprocedure, statement, grantee or None)
FN['_security_notice_backoff'] = ('public._security_notice_backoff(integer)', BACKOFF_STMT, None)
FN['_security_notice_giveup'] = ('public._security_notice_giveup()', GIVEUP_STMT, None)
for _k in KINDS:
    FN[KIND[_k]['claim']] = (CLAIM_SIG[_k], claim_stmt(_k), 'service_role')
FN['security_notice_gave_up_list'] = ('public.security_notice_gave_up_list()', list_stmt(), 'service_role')
FN['security_notice_gave_up_ack'] = ('public.security_notice_gave_up_ack(uuid[])', ack_stmt(), 'service_role')
NEW_FN = ['_security_notice_backoff', '_security_notice_giveup', 'security_notice_gave_up_list', 'security_notice_gave_up_ack']
DEFINER = [n for n in FN if not n.startswith('_')]
BODY_MD5 = {n: md5(body(FN[n][1])) for n in FN}
FUNCS = '\n'.join(FN[n][1] for n in ['_security_notice_backoff', '_security_notice_giveup'] + [KIND[k]['claim'] for k in KINDS]
                  + ['security_notice_gave_up_list', 'security_notice_gave_up_ack'])

# ------------------------------------------------------------------------------------------------ pre / post checks
PRE = f"""DO $pre4268$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
  FOR v IN SELECT x.k FROM (VALUES
{(','+chr(10)).join(f"      ('{CLAIM_SIG[k]}', '{OLD_CLAIM_MD5[k]}')" for k in KINDS)},
{(','+chr(10)).join(f"      ('{DONE_SIG[k]}', '{OLD_DONE_MD5[k]}')" for k in KINDS)}
    ) x(k, want)
    WHERE (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.k)) IS DISTINCT FROM x.want LOOP
    bad := bad || (v || ' body');
  END LOOP;
  IF (SELECT count(*) FROM supabase_migrations.schema_migrations m WHERE m.version IN ('{A.V}', '{VB}')) <> 2 THEN
    bad := bad || 'ledger {A.V} and {VB}'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN
    bad := bad || 'ledger {V} already present'::text;
  END IF;
{chr(10).join(f"  IF pg_catalog.to_regprocedure('{FN[n][0]}') IS NOT NULL THEN bad := bad || '{n} already present'::text; END IF;" for n in NEW_FN)}
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid IN ({', '.join(f"pg_catalog.to_regclass('public.{KIND[k]['tbl']}')" for k in KINDS)})
               AND a.attname IN ({', '.join(f"'{c}'" for c, _, _ in NEW_COLS)}) AND NOT a.attisdropped) THEN
    bad := bad || 'columns of {V} already present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4268$;
"""


def post_rows():
    rows = []
    for n in FN:
        sig = FN[n][0]
        rows.append(f"('{n} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}')) IS NOT DISTINCT FROM '{BODY_MD5[n]}')")
        rows.append(f"('{n} definer owner config', (SELECT p.prosecdef = {('true' if n in DEFINER else 'false')} AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres'"
                    f" AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}')) IS TRUE)")
        for role in ('public', 'anon', 'authenticated', 'service_role'):
            want = 'true' if FN[n][2] == role else 'false'
            rows.append(f"('{n} execute {role}', has_function_privilege('{role}', pg_catalog.to_regprocedure('{sig}'), 'EXECUTE') = {want})")
    for k in KINDS:
        t = KIND[k]['tbl']
        names = ', '.join("'" + c + "'" for c, _, _ in NEW_COLS)
        want = ','.join(c + ' ' + ty + ' ' + (dflt or '-') for c, ty, dflt in sorted(NEW_COLS))
        rows.append(f"('{t} columns', (SELECT string_agg(a.attname || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod) || ' ' || coalesce(pg_catalog.pg_get_expr(d.adbin, d.adrelid), '-'), ',' ORDER BY a.attname)"
                    f" FROM pg_catalog.pg_attribute a LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum"
                    f" WHERE a.attrelid = 'public.{t}'::regclass AND a.attname IN ({names}) AND NOT a.attisdropped) = '{want}')")
        for c, _, _ in NEW_COLS:
            rows.append(f"('{t}.{c} no column privilege', " + ' AND '.join(
                f"NOT has_column_privilege('{r}', 'public.{t}', '{c}', 'SELECT, INSERT, UPDATE, REFERENCES')" for r in ('anon', 'authenticated', 'service_role')) + ')')
        rows.append(f"('{t} rls and truncate', (SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = 'public.{t}'::regclass)"
                    f" AND NOT has_table_privilege('anon', 'public.{t}', 'TRUNCATE') AND NOT has_table_privilege('authenticated', 'public.{t}', 'TRUNCATE')"
                    f" AND NOT has_table_privilege('anon', 'public.{t}', 'SELECT') AND NOT has_table_privilege('authenticated', 'public.{t}', 'SELECT'))")
    for k in ALL_KINDS:
        rows.append(f"('{KIND[k]['done']} unchanged', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{DONE_SIG[k]}')) IS NOT DISTINCT FROM '{OLD_DONE_MD5[k]}')")
    if not INCLUDE_ACCOUNT_COPY:
        rows.append(f"('{KIND['account']['claim']} unchanged', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{CLAIM_SIG['account']}')) IS NOT DISTINCT FROM '{OLD_CLAIM_MD5['account']}')")
    return rows


POST = f"""DO $post4268$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    {(','+chr(10)+'    ').join(post_rows())}) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4268$;
"""

HEADER = f"""-- ============================================================================
-- Migration {V}: security notice retry policy (BACKLOG-4268 PR-1)
-- Generated by {REL}/gen.py; do not hand-edit.
--
-- Copies: {', '.join(KIND[k]['tbl'] for k in KINDS)}.
-- New columns on each: next_attempt_at (DEFAULT now(): existing rows are due at once), first_attempt_at, gave_up_at,
--   alerted_at, alert_tried_at.
-- Replaced: {', '.join(KIND[k]['claim'] for k in KINDS)}. Each: no age cut-off; no cap on claims; the next try is set
--   at claim time ({', '.join(str(m) for m in BACKOFF_MINUTES)} minutes, then every {BACKOFF_MINUTES[-1]}); due and lease filters with one minute of
--   slack; a row is given up ('failed') only when {GIVEUP_AFTER} have passed since its first claim AND it was claimed at
--   least {GIVEUP_MIN_CLAIMS} times; a given-up row is kept until its alert is acknowledged, then {KEEP_FAILED_DAYS} days.
--   The answer keys and the done functions are unchanged.
-- New: _security_notice_backoff, _security_notice_giveup (no API role); security_notice_gave_up_list,
--   security_notice_gave_up_ack (service_role).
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

# ------------------------------------------------------------------------------------------------ rollback
RB_PRE = f"""DO $pre4268rb$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
{chr(10).join(f"  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{FN[n][0]}'));{chr(10)}  IF v IS DISTINCT FROM '{BODY_MD5[n]}' THEN bad := bad || ('{n} ' || coalesce(v, 'missing')); END IF;" for n in FN)}
  -- bodies first: a database without {V} (its columns absent) is refused here, before any statement names a new column
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  -- the next migration ({V4A}) replaces ai_app_notice_claim again: roll it back first
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V4A}') THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: {V4A} is applied: roll it back first';
  END IF;
  -- a given-up notice whose alert was never delivered: the old claim would delete it after 30 days, unseen
  IF {' OR '.join(f"EXISTS (SELECT 1 FROM public.{KIND[k]['tbl']} n WHERE n.status = 'failed' AND n.alerted_at IS NULL)" for k in KINDS)} THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: a given-up notice is stored whose alert was not acknowledged';
  END IF;
END
$pre4268rb$;
"""
RB_DROP = '\n'.join([f"DROP FUNCTION public.{n}({FN[n][0].split('(', 1)[1]};" for n in reversed(NEW_FN)]
                    + [f"ALTER TABLE public.{KIND[k]['tbl']} " + ', '.join(f'DROP COLUMN {c}' for c, _, _ in reversed(NEW_COLS)) + ';'
                       for k in KINDS])
RB_POST = f"""DO $post4268rb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(','+chr(10)).join(f"    ('{KIND[k]['claim']} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{CLAIM_SIG[k]}')) IS NOT DISTINCT FROM '{OLD_CLAIM_MD5[k]}')" for k in KINDS)},
{(','+chr(10)).join(f"    ('{n} gone', pg_catalog.to_regprocedure('{FN[n][0]}') IS NULL)" for n in NEW_FN)},
    ('columns gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid IN ({', '.join(f"'public.{KIND[k]['tbl']}'::regclass" for k in KINDS)})
                   AND a.attname IN ({', '.join(f"'{c}'" for c, _, _ in NEW_COLS)}) AND NOT a.attisdropped)),
    ('ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V}'))) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4268rb$;
"""
ROLLBACK = f"""-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Undoes {MIG}: puts back the claim statements ({', '.join(KIND[k]['claim'] for k in KINDS)}) byte for byte with
-- their grants, drops the four new functions and the five columns of each table, and removes the ledger row.
-- Pre-check (else nothing changes): every body is the one {V} wrote (checked first, so a database without it is refused
-- before a new column is named); {V4A} is not applied; no given-up notice is stored whose alert was not acknowledged.
-- Post-check: the old claim bodies; the new objects gone; no ledger row.
-- After this rollback the old claims run again: a due notice older than 2 days is skipped, a notice is given up after
-- 5 claims, given-up rows are deleted after 30 days.
-- One transaction. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';
{RB_PRE}
{chr(10).join(OLD_CLAIM[k] for k in KINDS)}

{RB_DROP}

DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';

{RB_POST}"""

# The re-arm statement the operator runs as the database owner after fixing a cause (README; unit REARM runs this text)
REARM = {k: (f"UPDATE public.{KIND[k]['tbl']} SET status = 'due', first_attempt_at = NULL, next_attempt_at = NULL, gave_up_at = NULL,\n"
             f"       alert_tried_at = NULL, alerted_at = NULL, lease_until = NULL WHERE id = '<id>' AND status = 'failed';")
         for k in ALL_KINDS}

# ================================================================================================ staged controls
# The dry-run database holds 20261209100000 and 20261209110000 only during a committing sitting, so every rolled-back stage
# runs both apply texts (with their ledger rows) first.
APPLY_A, APPLY_B = A.APPLY, B.APPLY
PRE_APPLIES = APPLY_A + '\n' + APPLY_B + '\n'
E = 'fx4268-'
GUARD = A.GUARD.replace('harness-s3a refuses', 'harness-4268 refuses').replace('$guard4271s3a$', '$guard4268$')


def head(stage, what, commits=False):
    return (f"-- harness-4268-{stage}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            + ("-- DRY-RUN DATABASE ONLY. ONE call that COMMITS (see the line below).\n" if commits else
               "-- DRY-RUN DATABASE ONLY. ONE call that ends in RAISE: the transaction rolls back and nothing persists.\n"
               "-- An answer that is not an error COMMITTED: stop and report.\n")
            + f"-- Read with: gen.py report <answer> {stage}\n-- {what}\n" + GUARD)


# r0: catalogue only (runs with or without any of the three migrations)
_R0_FN = {**{n: FN[n][0] for n in FN}, **{KIND[k]['done']: DONE_SIG[k] for k in ALL_KINDS}, KIND['account']['claim']: CLAIM_SIG['account']}
R0 = head('r0', 'read only: bodies, ledger, new columns, fixture users (catalogue only: runs on a database with or without the migrations)') + f"""DO $r0$
DECLARE v jsonb;
BEGIN
  SELECT jsonb_build_object(
    'bodies', (SELECT jsonb_object_agg(x.n, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.s)))
                 FROM (VALUES {', '.join(f"('{n}', '{s}')" for n, s in sorted(_R0_FN.items()))}) x(n, s)),
    'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version >= '{A.V}'),
    'columns', (SELECT coalesce(jsonb_agg(c.relname || '.' || a.attname ORDER BY c.relname, a.attname), '[]') FROM pg_catalog.pg_attribute a
                  JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                 WHERE c.relnamespace = 'public'::regnamespace AND c.relname IN ({', '.join(f"'{KIND[k]['tbl']}'" for k in ALL_KINDS)})
                   AND a.attname IN ({', '.join(f"'{c}'" for c, _, _ in NEW_COLS)}) AND NOT a.attisdropped),
    'fixture_users', (SELECT count(*) FROM auth.users WHERE email LIKE '{E}%@example.test')
  ) INTO v;
  RAISE EXCEPTION 'S68_R0 %', v::text;
END
$r0$;
"""

# ------------------------------------------------------------------------------------------------ fixture helpers
Q_BEGIN = "'" + lit(A.BEGIN_REQ) + "'"
REARM_LIT = {k: "'" + lit(REARM[k]) + "'" for k in ALL_KINDS}
FX68 = f"""-- ---------------------------------------------------------------- {V} fixture helpers
CREATE FUNCTION pg_temp.ntbl(kind text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE kind {' '.join(f"WHEN '{k}' THEN '{KIND[k]['tbl']}'" for k in ALL_KINDS)} END
$h$;
CREATE FUNCTION pg_temp.nev(kind text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE kind {' '.join(f"WHEN '{k}' THEN '{KIND[k]['ev']}'" for k in ALL_KINDS)} END
$h$;
CREATE FUNCTION pg_temp.nclaimfn(kind text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE kind {' '.join(f"WHEN '{k}' THEN '{KIND[k]['claim']}'" for k in ALL_KINDS)} END
$h$;
CREATE FUNCTION pg_temp.ndonefn(kind text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE kind {' '.join(f"WHEN '{k}' THEN '{KIND[k]['done']}'" for k in ALL_KINDS)} END
$h$;
-- DIRECT: a notice row of user A as its writer inserts it, its event time ev_ago back; recorded under key k
CREATE FUNCTION pg_temp.nrow(kind text, k text, ev_ago interval) RETURNS uuid LANGUAGE plpgsql AS $h$
DECLARE v_id uuid; v_mv uuid;
BEGIN
  IF kind = 'connect' THEN
    INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, connected_at)
    VALUES (pg_temp.f('A'), 'anthropic', false, now() - ev_ago) RETURNING id INTO v_id;
  ELSIF kind = 'move' THEN
    INSERT INTO public.cloud_computer_moves (owner_user_id, from_install_id, to_install_id) VALUES (pg_temp.f('A'), pg_temp.f('IA'), pg_temp.f('IB'))
    RETURNING id INTO v_mv;
    INSERT INTO public.cloud_computer_move_notices (user_id, move_id, moved_at) VALUES (pg_temp.f('A'), v_mv, now() - ev_ago) RETURNING id INTO v_id;
  ELSE
    INSERT INTO public.cloud_account_notices (user_id, kind, created_at) VALUES (pg_temp.f('A'), 'level_raised', now() - ev_ago) RETURNING id INTO v_id;
  END IF;
  PERFORM pg_temp.put(k, v_id);
  RETURN v_id;
END $h$;
-- DIRECT: one UPDATE of row k (setlist is SQL text written by this generator)
CREATE FUNCTION pg_temp.nx(kind text, k text, setlist text) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  EXECUTE format('UPDATE public.%I SET %s WHERE id = %L', pg_temp.ntbl(kind), setlist, pg_temp.f(k));
END $h$;
-- the state of row k (VOLATILE: sees the writes of the statement before); minutes relative to now(), 2 decimals
CREATE FUNCTION pg_temp.ns(kind text, k text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  EXECUTE format('SELECT to_jsonb(n) FROM public.%I n WHERE n.id = %L', pg_temp.ntbl(kind), pg_temp.f(k)) INTO r;
  IF r IS NULL THEN
    RETURN jsonb_build_object('exists', false);
  END IF;
  RETURN jsonb_build_object('exists', true, 'status', r ->> 'status', 'attempts', (r ->> 'attempts')::int, 'err', r ->> 'last_error',
    'leased', r ->> 'lease_until' IS NOT NULL,
    'next_min', round((extract(epoch FROM (r ->> 'next_attempt_at')::timestamptz - now()) / 60.0)::numeric, 2),
    'first_min_ago', round((extract(epoch FROM now() - (r ->> 'first_attempt_at')::timestamptz) / 60.0)::numeric, 2),
    'gave_up_min_ago', round((extract(epoch FROM now() - (r ->> 'gave_up_at')::timestamptz) / 60.0)::numeric, 2),
    'tried', r ->> 'alert_tried_at' IS NOT NULL, 'alerted', r ->> 'alerted_at' IS NOT NULL);
END $h$;
-- DIRECT: time passing for row k (one transaction has one now()): every time column moves iv earlier
CREATE FUNCTION pg_temp.nago(kind text, k text, iv interval) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  EXECUTE format('UPDATE public.%I SET %I = %I - $1, lease_until = lease_until - $1, first_attempt_at = first_attempt_at - $1, '
                 'next_attempt_at = next_attempt_at - $1, gave_up_at = gave_up_at - $1, alert_tried_at = alert_tried_at - $1, '
                 'alerted_at = alerted_at - $1 WHERE id = $2', pg_temp.ntbl(kind), pg_temp.nev(kind), pg_temp.nev(kind))
    USING iv, pg_temp.f(k);
END $h$;
-- the claim and done as the portal calls them (service_role); the answer text or 'ERR <sqlstate> <message>'
CREATE FUNCTION pg_temp.nclaim(kind text) RETURNS text LANGUAGE sql AS $h$
  SELECT pg_temp.call_as(NULL, format('SELECT public.%I(50)', pg_temp.nclaimfn(kind)), 'service_role')
$h$;
CREATE FUNCTION pg_temp.ndone(kind text, k text, att int, st text, code text) RETURNS text LANGUAGE sql AS $h$
  SELECT pg_temp.call_as(NULL, format('SELECT to_jsonb(public.%I(%L::uuid, %L::integer, %L, %L))', pg_temp.ndonefn(kind), pg_temp.s(k), att, st, code),
                         'service_role')
$h$;
CREATE FUNCTION pg_temp.glist() RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.security_notice_gave_up_list()', 'service_role'))
$h$;
CREATE FUNCTION pg_temp.listed(x jsonb, kind text, k text) RETURNS boolean LANGUAGE sql STABLE AS $h$
  SELECT EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(x -> kind) = 'array' THEN x -> kind ELSE '[]'::jsonb END) e
                  WHERE e ->> 'id' = pg_temp.s(k))
$h$;
-- boolean-only reductions of a database-wide answer (result-detail rule: SAFE_EXTRA for this folder)
CREATE FUNCTION pg_temp.listed_some(x jsonb, ks text[]) RETURNS boolean LANGUAGE sql STABLE AS $h$
  SELECT EXISTS (SELECT 1 FROM jsonb_each(CASE WHEN jsonb_typeof(x) = 'object' THEN x ELSE '{{}}'::jsonb END) p,
                       jsonb_array_elements(CASE WHEN jsonb_typeof(p.value) = 'array' THEN p.value ELSE '[]'::jsonb END) e
                  WHERE e ->> 'id' IN (SELECT pg_temp.s(k) FROM unnest(ks) k))
$h$;
-- the claim answer text: one element, whose key set is want
CREATE FUNCTION pg_temp.ckeys(a text, want jsonb) RETURNS boolean LANGUAGE plpgsql IMMUTABLE AS $h$
DECLARE x jsonb;
BEGIN
  BEGIN x := a::jsonb; EXCEPTION WHEN OTHERS THEN RETURN false; END;
  RETURN jsonb_typeof(x) = 'array' AND jsonb_array_length(x) = 1
     AND (SELECT jsonb_agg(k ORDER BY k) FROM jsonb_object_keys(x -> 0) k) = want;
END $h$;
-- the list answer: exactly the copies' arrays; the element of fixture row k holds id and code only, code 'attempts'
CREATE FUNCTION pg_temp.lshape(x jsonb, kinds jsonb, kind text, k text) RETURNS boolean LANGUAGE sql STABLE AS $h$
  SELECT jsonb_typeof(x) = 'object' AND (SELECT jsonb_agg(t ORDER BY t) FROM jsonb_object_keys(x) t) = kinds
     AND EXISTS (SELECT 1 FROM jsonb_array_elements(x -> kind) e WHERE e ->> 'id' = pg_temp.s(k) AND e ->> 'code' = 'attempts'
                   AND (SELECT jsonb_agg(t ORDER BY t) FROM jsonb_object_keys(e) t) = '["code", "id"]'::jsonb)
$h$;
CREATE FUNCTION pg_temp.gack(ids uuid[]) RETURNS text LANGUAGE sql AS $h$
  SELECT pg_temp.call_as(NULL, format('SELECT to_jsonb(public.security_notice_gave_up_ack(%L::uuid[]))', ids), 'service_role')
$h$;
-- DIRECT, this call only: every notice row that is not the fixture's is neither due nor offered (so a claim or a list
-- answers about fixture rows only). with_alert: the database has the give-up columns.
CREATE FUNCTION pg_temp.park(with_alert boolean) RETURNS void LANGUAGE plpgsql AS $h$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[{', '.join(f"'{KIND[k]['tbl']}'" for k in ALL_KINDS)}] LOOP
    IF pg_catalog.to_regclass('public.' || t) IS NULL THEN CONTINUE; END IF;
    EXECUTE format('UPDATE public.%I SET lease_until = now() + interval ''1 day'' WHERE status = ''due'' AND user_id IS DISTINCT FROM $1 AND user_id IS DISTINCT FROM $2', t)
      USING pg_temp.f('A'), pg_temp.f('B');
    IF with_alert THEN
      EXECUTE format('UPDATE public.%I SET alert_tried_at = now() + interval ''1 day'' WHERE status = ''failed'' AND alerted_at IS NULL AND user_id IS DISTINCT FROM $1 AND user_id IS DISTINCT FROM $2', t)
        USING pg_temp.f('A'), pg_temp.f('B');
    END IF;
  END LOOP;
END $h$;
-- the newest notice row of user A in a table (a real writer's row), recorded under key k
CREATE FUNCTION pg_temp.newest(kind text, k text) RETURNS uuid LANGUAGE plpgsql AS $h$
DECLARE v_id uuid;
BEGIN
  EXECUTE format('SELECT n.id FROM public.%I n WHERE n.user_id = $1 ORDER BY n.%I DESC, n.id LIMIT 1', pg_temp.ntbl(kind), pg_temp.nev(kind))
    INTO v_id USING pg_temp.f('A');
  IF v_id IS NOT NULL THEN PERFORM pg_temp.put(k, v_id); END IF;
  RETURN v_id;
END $h$;
-- the AI-app connection through its real producers: begin (anon), view and approve (user A), exchange (anon); the
-- exchange writes the connect notice. Returns the step that failed, or 'ok'
CREATE FUNCTION pg_temp.wconnect() RETURNS text LANGUAGE plpgsql AS $h$
DECLARE b jsonb; v jsonb; a jsonb; x jsonb; rid text; cd text := '\\x' || encode(sha256(convert_to('{E}code-' || pg_temp.s('RUN'), 'UTF8')), 'hex');
BEGIN
  b := pg_temp.j(pg_temp.call_as(NULL, {Q_BEGIN}, 'anon'));
  rid := b ->> 'request_id';
  IF rid IS NULL THEN RETURN 'begin ' || left(b::text, 200); END IF;
  v := pg_temp.as_user('A', 'mcp_authorize_view', '%L, %L::bytea', rid, '\\x' || current_setting('fx.bind'));
  IF v ->> 'nonce' IS NULL THEN RETURN 'view ' || left(v::text, 200); END IF;
  a := pg_temp.as_user('A', 'mcp_authorize_approve', '%L, %L::bytea, %L, %L::bytea', rid, '\\x' || current_setting('fx.bind'), v ->> 'nonce', cd);
  IF a ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN 'approve ' || left(a::text, 200); END IF;
  x := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.mcp_exchange_code(%L, %L::bytea, %L, %L, %L, %L, %L::bytea, %L::bytea)',
         current_setting('fx.secret'), cd, current_setting('fx.verifier'), current_setting('fx.client'), '{A.REDIR}', current_setting('fx.res'),
         '\\x' || encode(sha256(convert_to('{E}at-' || pg_temp.s('RUN'), 'UTF8')), 'hex'),
         '\\x' || encode(sha256(convert_to('{E}rt-' || pg_temp.s('RUN'), 'UTF8')), 'hex')), 'anon'));
  IF x ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN 'exchange ' || left(x::text, 200); END IF;
  RETURN 'ok';
END $h$;
-- the computer move through its real producer (cloud_claim_install as user A; the one-computer switch on for this call)
CREATE FUNCTION pg_temp.wmove() RETURNS text LANGUAGE plpgsql AS $h$
DECLARE a jsonb; b jsonb;
BEGIN
  UPDATE public.cloud_release_switches SET one_computer = true WHERE id;   -- DIRECT, this call only
  a := pg_temp.claim('A', 'IA', false);
  IF a ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN 'claim IA ' || left(a::text, 200); END IF;
  b := pg_temp.claim('A', 'IB', true);
  IF b ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN 'claim IB ' || left(b::text, 200); END IF;
  RETURN 'ok';
END $h$;
-- the level raise through its real producer (set_my_cloud_message_scope as user A)
CREATE FUNCTION pg_temp.waccount() RETURNS text LANGUAGE plpgsql AS $h$
DECLARE a jsonb;
BEGIN
  PERFORM pg_temp.ready();
  a := pg_temp.sc('A', 'IA', 'all', 46, 46, 1);
  IF a ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN 'setter ' || left(a::text, 200); END IF;
  RETURN 'ok';
END $h$;
"""
WRITER_FN = {'connect': 'wconnect', 'move': 'wmove', 'account': 'waccount'}
FX_PREFIX = rd(A.HELPERS) + A.FIXTURE_THRESHOLD + A.FIXTURE.split('DO $fx$')[0] + FX68
FX_RUN = 'DO $fx$' + A.FIXTURE.split('DO $fx$', 1)[1]

unit, OK = A.unit, A.OK
st = lambda k, key: f"pg_temp.ns('{k}', '{key}')"


def units_for(k, today=False):
    """the units of copy k. today=True: the subset that also runs on today's functions (P1: before this migration)"""
    u = []
    # C-WRITER: a row written by the REAL writer is claimed by the next claim
    u.append(unit(f'WRITER_{k}', 'w text; a text; s jsonb;',
                  f"      w := pg_temp.{WRITER_FN[k]}();\n      PERFORM pg_temp.newest('{k}', 'W');\n      PERFORM pg_temp.nclaim('{k}');\n"
                  f"      s := {st(k, 'W')};\n",
                  "w = 'ok' AND s ->> 'status' = 'due' AND (s ->> 'attempts')::int = 1 AND (s ->> 'leased')::boolean",
                  "jsonb_build_object('w', w, 's', s)"))
    # C-GUARD: a done with a stale attempt count changes nothing (done is not replaced: this is its final control)
    u.append(unit(f'GUARD_{k}', 'a text; d0 text; d1 text; s0 jsonb; s1 jsonb;',
                  f"      PERFORM pg_temp.nrow('{k}', 'G', interval '1 minute');\n      PERFORM pg_temp.nclaim('{k}');\n"
                  f"      d0 := pg_temp.ndone('{k}', 'G', 0, 'sent', NULL);\n      s0 := {st(k, 'G')};\n"
                  f"      d1 := pg_temp.ndone('{k}', 'G', 1, 'sent', NULL);\n      s1 := {st(k, 'G')};\n",
                  "d0 = 'false' AND s0 ->> 'status' = 'due' AND (s0 ->> 'attempts')::int = 1 AND d1 = 'true' AND s1 ->> 'status' = 'sent'",
                  "jsonb_build_object('d0', d0, 'd1', d1, 's0', s0, 's1', s1)"))
    if today:
        return u
    # C-NOSTALE: a due row 3 days old is claimed
    u.append(unit(f'NOSTALE_{k}', 'a text; s jsonb;',
                  f"      PERFORM pg_temp.nrow('{k}', 'R', interval '3 days');\n      PERFORM pg_temp.nclaim('{k}');\n      s := {st(k, 'R')};\n",
                  "s ->> 'status' = 'due' AND (s ->> 'attempts')::int = 1 AND (s ->> 'leased')::boolean",
                  "jsonb_build_object('s', s)"))
    # C-CAP: rows claimed 5, 6 and 7 times, first claimed an hour ago, are claimed again
    u.append(unit(f'CAP_{k}', 'a text; s5 jsonb; s6 jsonb; s7 jsonb;',
                  ''.join(f"      PERFORM pg_temp.nrow('{k}', 'C{n}', interval '2 hours');\n"
                          f"      PERFORM pg_temp.nx('{k}', 'C{n}', 'attempts = {n}, first_attempt_at = now() - interval ''1 hour'', next_attempt_at = now() - interval ''1 second''');\n"
                          for n in (5, 6, 7))
                  + f"      PERFORM pg_temp.nclaim('{k}');\n      s5 := {st(k, 'C5')};\n      s6 := {st(k, 'C6')};\n      s7 := {st(k, 'C7')};\n",
                  "(s5 ->> 'attempts')::int = 6 AND (s6 ->> 'attempts')::int = 7 AND (s7 ->> 'attempts')::int = 8"
                  " AND s5 ->> 'status' = 'due' AND s6 ->> 'status' = 'due' AND s7 ->> 'status' = 'due'",
                  "jsonb_build_object('s5', s5, 's6', s6, 's7', s7)"))
    # C-SCHED: seven real claims; the next try after each, in minutes
    u.append(unit(f'SCHED_{k}', 'a text; d text; s jsonb; got jsonb := \'[]\'::jsonb; i int; m int;',
                  f"      PERFORM pg_temp.nrow('{k}', 'S', interval '1 minute');\n"
                  "      FOR i IN 1..7 LOOP\n"
                  f"        PERFORM pg_temp.nclaim('{k}');\n        s := {st(k, 'S')};\n"
                  "        m := round((s ->> 'next_min')::numeric)::int;\n        got := got || to_jsonb(m);\n"
                  f"        d := pg_temp.ndone('{k}', 'S', (s ->> 'attempts')::int, 'due', 'send_failed');\n"
                  f"        PERFORM pg_temp.nago('{k}', 'S', make_interval(mins => m));\n"
                  "      END LOOP;\n",
                  f"got = '{json.dumps(BACKOFF_MINUTES + [BACKOFF_MINUTES[-1]] * (7 - len(BACKOFF_MINUTES)))}'::jsonb",
                  "jsonb_build_object('got', got, 's', s)"))
    # C-JITTER: a step written just after a tick is due on the next tick; a killed run's lease likewise
    u.append(unit(f'JITTER_{k}', 'a text; s1 jsonb; s2 jsonb; s3 jsonb;',
                  f"      PERFORM pg_temp.nrow('{k}', 'J1', interval '10 minutes');\n"
                  f"      PERFORM pg_temp.nx('{k}', 'J1', 'attempts = 1, first_attempt_at = now() - interval ''5 minutes'', next_attempt_at = now() + interval ''30 seconds''');\n"
                  f"      PERFORM pg_temp.nrow('{k}', 'J2', interval '10 minutes');\n"
                  f"      PERFORM pg_temp.nx('{k}', 'J2', 'attempts = 1, first_attempt_at = now() - interval ''5 minutes'', next_attempt_at = now() + interval ''90 seconds''');\n"
                  f"      PERFORM pg_temp.nrow('{k}', 'J3', interval '10 minutes');\n"
                  f"      PERFORM pg_temp.nx('{k}', 'J3', 'attempts = 1, first_attempt_at = now() - interval ''5 minutes'', next_attempt_at = now() - interval ''1 second'', lease_until = now() + interval ''30 seconds''');\n"
                  f"      PERFORM pg_temp.nclaim('{k}');\n      s1 := {st(k, 'J1')};\n      s2 := {st(k, 'J2')};\n      s3 := {st(k, 'J3')};\n",
                  "(s1 ->> 'attempts')::int = 2 AND (s2 ->> 'attempts')::int = 1 AND (s3 ->> 'attempts')::int = 2",
                  "jsonb_build_object('s1', s1, 's2', s2, 's3', s3)"))
    # C-HORIZON / C-OUTAGE: give up only on BOTH terms
    hz = [('H1', 8, "24 hours 1 second"), ('H2', 8, "23 hours 59 minutes"), ('H3', 1, "25 hours"), ('H4', 7, "25 hours")]
    u.append(unit(f'HORIZON_{k}', 'a text; h1 jsonb; h2 jsonb; h3 jsonb; h4 jsonb;',
                  ''.join(f"      PERFORM pg_temp.nrow('{k}', '{key}', interval '2 days');\n"
                          f"      PERFORM pg_temp.nx('{k}', '{key}', 'attempts = {n}, first_attempt_at = now() - interval ''{ago}'', next_attempt_at = now() - interval ''1 second''');\n"
                          for key, n, ago in hz)
                  + f"      PERFORM pg_temp.nclaim('{k}');\n      h1 := {st(k, 'H1')};\n      h2 := {st(k, 'H2')};\n      h3 := {st(k, 'H3')};\n      h4 := {st(k, 'H4')};\n",
                  "h1 ->> 'status' = 'failed' AND h1 ->> 'err' = 'attempts' AND (h1 ->> 'attempts')::int = 8"
                  " AND h2 ->> 'status' = 'due' AND (h2 ->> 'attempts')::int = 9"
                  " AND h3 ->> 'status' = 'due' AND (h3 ->> 'attempts')::int = 2 AND h4 ->> 'status' = 'due' AND (h4 ->> 'attempts')::int = 8",
                  "jsonb_build_object('h1', h1, 'h2', h2, 'h3', h3, 'h4', h4)"))
    # C-NORESET: the first-claim time survives later claims
    u.append(unit(f'NORESET_{k}', 'a text; s jsonb;',
                  f"      PERFORM pg_temp.nrow('{k}', 'N', interval '3 hours');\n"
                  f"      PERFORM pg_temp.nx('{k}', 'N', 'attempts = 2, first_attempt_at = now() - interval ''2 hours'', next_attempt_at = now() - interval ''1 second''');\n"
                  f"      PERFORM pg_temp.nclaim('{k}');\n      s := {st(k, 'N')};\n",
                  "(s ->> 'attempts')::int = 3 AND (s ->> 'first_min_ago')::numeric = 120",
                  "jsonb_build_object('s', s)"))
    # C-KEEP: retention
    keep = [('K1', "status = 'failed', alerted_at = NULL", '100 days'), ('K2', "status = 'failed', alerted_at = now()", '89 days'),
            ('K3', "status = 'failed', alerted_at = now()", '91 days'), ('K4', "status = 'sent'", '31 days'),
            ('K5', "status = 'skipped'", '29 days'), ('K6', "status = 'queued'", '31 days')]
    u.append(unit(f'KEEP_{k}', 'a text; x jsonb;',
                  ''.join(f"      PERFORM pg_temp.nrow('{k}', '{key}', interval '{ago}');\n"
                          f"      PERFORM pg_temp.nx('{k}', '{key}', '{lit(sets)}');\n" for key, sets, ago in keep)
                  + f"      PERFORM pg_temp.nclaim('{k}');\n"
                  + "      x := jsonb_build_object(" + ', '.join(f"'{key}', {st(k, key)} -> 'exists'" for key, _, _ in keep) + ");\n",
                  "x = '{\"K1\": true, \"K2\": true, \"K3\": false, \"K4\": false, \"K5\": true, \"K6\": false}'::jsonb",
                  "x"))
    # C-REALERT (D1): offered once per lease; again after 1 h while the give-up is under 24 h old, then after 24 h
    u.append(unit(f'REALERT_{k}', 'l jsonb; s1 jsonb; i1 boolean; i2 boolean; i3 boolean; i4 boolean; i5 boolean;',
                  f"      PERFORM pg_temp.nrow('{k}', 'F', interval '2 days');\n"
                  f"      PERFORM pg_temp.nx('{k}', 'F', 'status = ''failed'', last_error = ''no_address''');\n"
                  f"      i1 := pg_temp.listed(pg_temp.glist(), '{k}', 'F');\n      s1 := {st(k, 'F')};\n"
                  f"      i2 := pg_temp.listed(pg_temp.glist(), '{k}', 'F');\n"
                  f"      PERFORM pg_temp.nago('{k}', 'F', interval '61 minutes');\n"
                  f"      i3 := pg_temp.listed(pg_temp.glist(), '{k}', 'F');\n"
                  f"      PERFORM pg_temp.nx('{k}', 'F', 'gave_up_at = now() - interval ''25 hours'', alert_tried_at = now() - interval ''61 minutes''');\n"
                  f"      i4 := pg_temp.listed(pg_temp.glist(), '{k}', 'F');\n"
                  f"      PERFORM pg_temp.nx('{k}', 'F', 'alert_tried_at = now() - interval ''24 hours 1 minute''');\n"
                  f"      i5 := pg_temp.listed(pg_temp.glist(), '{k}', 'F');\n",
                  "i1 AND NOT i2 AND i3 AND NOT i4 AND i5 AND (s1 ->> 'tried')::boolean AND (s1 ->> 'gave_up_min_ago')::numeric = 0",
                  "jsonb_build_object('i', jsonb_build_array(i1, i2, i3, i4, i5), 's1', s1)"))
    # C-REALERT re-arm (B2): the operator's re-arm, then a second give-up, is offered hourly again
    u.append(unit(f'REARM_{k}', 'a text; l jsonb; s jsonb; i1 boolean; i2 boolean;',
                  f"      PERFORM pg_temp.nrow('{k}', 'Q', interval '3 days');\n"
                  f"      PERFORM pg_temp.nx('{k}', 'Q', 'status = ''failed'', attempts = 9, first_attempt_at = now() - interval ''31 hours'', gave_up_at = now() - interval ''30 hours'', alert_tried_at = now() - interval ''30 hours''');\n"
                  f"      EXECUTE replace({REARM_LIT[k]}, '<id>', pg_temp.s('Q'));\n"
                  f"      PERFORM pg_temp.nx('{k}', 'Q', 'attempts = 8, first_attempt_at = now() - interval ''24 hours 1 second''');\n"
                  f"      PERFORM pg_temp.nclaim('{k}');\n"
                  f"      i1 := pg_temp.listed(pg_temp.glist(), '{k}', 'Q');\n      s := {st(k, 'Q')};\n"
                  f"      PERFORM pg_temp.nx('{k}', 'Q', 'alert_tried_at = now() - interval ''61 minutes''');\n"
                  f"      i2 := pg_temp.listed(pg_temp.glist(), '{k}', 'Q');\n",
                  "i1 AND i2 AND s ->> 'status' = 'failed' AND (s ->> 'gave_up_min_ago')::numeric = 0",
                  "jsonb_build_object('i1', i1, 'i2', i2, 's', s)"))
    # the claim answer keeps its key set (the portal's parser rejects any other)
    keys = sorted(re.findall(r"'(\w+)', u\.", KIND[k]['keys']))
    u.append(unit(f'KEYS_{k}', 'kok boolean;',
                  f"      PERFORM pg_temp.nrow('{k}', 'Y', interval '1 minute');\n"
                  f"      kok := pg_temp.ckeys(pg_temp.nclaim('{k}'), '{json.dumps(keys)}'::jsonb);\n",
                  "kok",
                  "jsonb_build_object('keys_ok', kok)"))
    return u


CALLER_CALLS = [(KIND[k]['claim'], f"SELECT public.{KIND[k]['claim']}(1)") for k in KINDS] + [
    ('security_notice_gave_up_list', 'SELECT public.security_notice_gave_up_list()'),
    ('security_notice_gave_up_ack', "SELECT to_jsonb(public.security_notice_gave_up_ack('{}'::uuid[]))")]
COMMON_UNITS = [
    # the policy constants
    unit('POLICY', 'b jsonb; g text;',
         "      SELECT jsonb_agg((extract(epoch FROM public._security_notice_backoff(i)) / 60)::int ORDER BY i) INTO b FROM generate_series(1, 8) i;\n"
         "      SELECT x.give_up_after::text || ' ' || x.give_up_min_claims INTO g FROM public._security_notice_giveup() x;\n",
         f"b = '{json.dumps(BACKOFF_MINUTES + [BACKOFF_MINUTES[-1]] * (8 - len(BACKOFF_MINUTES)))}'::jsonb AND g = '{GIVEUP_AFTER.replace(' hours', ':00:00')} {GIVEUP_MIN_CLAIMS}'",
         "jsonb_build_object('b', b, 'g', g)"),
    # the list answer: one array per copy; each element id and code only
    unit('LIST_SHAPE', 'ok_ boolean;',
         f"      PERFORM pg_temp.nrow('{KINDS[0]}', 'L', interval '1 day');\n      PERFORM pg_temp.nx('{KINDS[0]}', 'L', 'status = ''failed''');\n"
         f"      ok_ := pg_temp.lshape(pg_temp.glist(), '{json.dumps(sorted(KINDS))}'::jsonb, '{KINDS[0]}', 'L');\n",
         "ok_",
         "jsonb_build_object('shape_ok', ok_)"),
    # C-ACKSCOPE: only failed rows not yet acknowledged; at most 500 ids; NULL refused
    unit('ACKSCOPE', 'n text; big text; nul text; fl boolean; x jsonb;',
         ''.join(f"      PERFORM pg_temp.nrow('{k}', 'AF{k}', interval '1 day');\n      PERFORM pg_temp.nx('{k}', 'AF{k}', 'status = ''failed''');\n"
                 f"      PERFORM pg_temp.nrow('{k}', 'AS{k}', interval '1 day');\n      PERFORM pg_temp.nx('{k}', 'AS{k}', 'status = ''sent''');\n"
                 f"      PERFORM pg_temp.nrow('{k}', 'AA{k}', interval '1 day');\n      PERFORM pg_temp.nx('{k}', 'AA{k}', 'status = ''failed'', alerted_at = now() - interval ''1 hour''');\n"
                 for k in KINDS)
         + "      n := pg_temp.gack(ARRAY[" + ', '.join(f"pg_temp.f('A{x}{k}')" for k in KINDS for x in 'FSA') + "]);\n"
         + "      big := pg_temp.gack(ARRAY(SELECT gen_random_uuid() FROM generate_series(1, 501)));\n"
         + "      nul := pg_temp.gack(NULL);\n"
         + "      fl := pg_temp.listed_some(pg_temp.glist(), ARRAY[" + ', '.join(f"'AF{k}'" for k in KINDS) + "]);\n"
         + "      x := jsonb_build_object(" + ', '.join(f"'S{k}', {st(k, 'AS' + k)} -> 'alerted', 'A{k}', {st(k, 'AA' + k)} -> 'alerted'" for k in KINDS) + ", 'F', fl);\n",
         f"n = '{len(KINDS)}' AND big = 'ERR 22023 security_notice_gave_up_ack: between 0 and {ACK_LIMIT} ids'"
         f" AND nul = 'ERR 22023 security_notice_gave_up_ack: between 0 and {ACK_LIMIT} ids'"
         f" AND x = '{json.dumps({**{f'{p}{k}': v for k in KINDS for p, v in (('S', False), ('A', True))}, 'F': False}, sort_keys=True)}'::jsonb",
         "jsonb_build_object('n', n, 'big', big, 'nul', nul, 'x', x)"),
    # caller checks: each body's own check refuses a wrong caller that holds EXECUTE (service_role, claims of
    # authenticated); the grant refuses anon
    unit('CALLER', 'r jsonb := \'{}\'::jsonb;',
         ''.join(f"      r := r || jsonb_build_object('{n} body', pg_temp.call_claim('service_role', 'authenticated', {chr(39) + lit(q) + chr(39)}) = 'ERR 42501 Unauthorized',\n"
                 f"                                   '{n} grant', pg_temp.call_as(NULL, {chr(39) + lit(q) + chr(39)}, 'anon') LIKE 'ERR 42501 permission denied for function %');\n"
                 for n, q in CALLER_CALLS),
         ' AND '.join(f"(r -> '{n} body')::boolean AND (r -> '{n} grant')::boolean" for n, _ in CALLER_CALLS),
         "r"),
]


def controls_units():
    return [x for k in KINDS for x in units_for(k)] + COMMON_UNITS


UNITS = controls_units()
UNIT_NAMES = [re.search(r"res \|\| jsonb_build_object\('(\w+)'", x).group(1) for x in UNITS]
assert len(UNIT_NAMES) == len(set(UNIT_NAMES)), UNIT_NAMES
TODAY_UNITS = [x for k in KINDS for x in units_for(k, today=True)]
TODAY_NAMES = [re.search(r"res \|\| jsonb_build_object\('(\w+)'", x).group(1) for x in TODAY_UNITS]

# ------------------------------------------------------------------------------------------------ mutants
# name -> (function, [(old, new, count)], what it models, predicted red units). Each edit must match exactly `count` times.
STMT = {n: FN[n][1] for n in FN}
for _k in ALL_KINDS:
    STMT[KIND[_k]['done']] = OLD_DONE[_k]
_SL = f' + {SLACK}'
_DUE = f"(x.next_attempt_at IS NULL OR x.next_attempt_at <= now(){_SL})   /*DUE:next*/"
_LEASE_FREE = f"(x.lease_until IS NULL OR x.lease_until <= now(){_SL})   /*LEASE:free*/"
MUTANTS = {}
for _k in KINDS:
    _d, _c = KIND[_k], KIND[_k]['claim']
    MUTANTS[f'stale_{_k}'] = (_c, [(_DUE, _DUE + f"\n       AND x.{_d['ev']} >= now() - interval '2 days'", 1)],
                              'the old age cut-off kept in the claim filter', [f'NOSTALE_{_k}'])
    MUTANTS[f'cap_{_k}'] = (_c, [(_DUE, _DUE + '\n       AND x.attempts < 5', 1)], 'the old claim cap left in the filter', [f'CAP_{_k}'])
    MUTANTS[f'nosched_{_k}'] = (_c, [("first_attempt_at = coalesce(n.first_attempt_at, now()),   /*FIRST:keep*/\n"
                                      "           next_attempt_at = now() + public._security_notice_backoff(n.attempts + 1)   /*NEXT:claim*/",
                                      "first_attempt_at = coalesce(n.first_attempt_at, now())   /*FIRST:keep*/", 1)],
                                    'the next try not set at claim (a killed run retried every lease)', [f'SCHED_{_k}'])
    MUTANTS[f'duejit_{_k}'] = (_c, [(_DUE, _DUE.replace(_SL, ''), 1)], 'no slack in the due filter', [f'JITTER_{_k}'])
    MUTANTS[f'leasejit_{_k}'] = (_c, [(_LEASE_FREE, _LEASE_FREE.replace(_SL, ''), 1)], 'no slack in the lease filter', [f'JITTER_{_k}'])
    MUTANTS[f'nocount_{_k}'] = (_c, [("\n                     AND x.attempts >= v_min   /*GIVEUP:count*/", '', 1)],
                                'give up on time alone (an outage gives up rows tried once)', [f'HORIZON_{_k}'])
    MUTANTS[f'notime_{_k}'] = (_c, [("\n                     AND x.first_attempt_at <= now() - v_after   /*GIVEUP:time*/", '', 1)],
                               'give up on the claim count alone', [f'HORIZON_{_k}'])
    MUTANTS[f'reset_{_k}'] = (_c, [('first_attempt_at = coalesce(n.first_attempt_at, now()),', 'first_attempt_at = now(),', 1)],
                              'the first-claim time reset on every claim (never gives up)', [f'NORESET_{_k}'])
    MUTANTS[f'keep_{_k}'] = (_c, [(f"(x.status = 'failed' AND x.alerted_at IS NOT NULL AND x.{_d['ev']} < now() - interval '{KEEP_FAILED_DAYS} days')",
                                   f"(x.status = 'failed' AND x.{_d['ev']} < now() - interval '{KEEP_DAYS} days')", 1)],
                              'a given-up row deleted after 30 days, alerted or not', [f'KEEP_{_k}'])
    MUTANTS[f'guard_{_k}'] = (_d['done'], [('\n     AND n.attempts = p_attempts', '', 1)], 'done without its attempts guard', [f'GUARD_{_k}'])
_NK = len(KINDS)
_OFFER_X, _OFFER_N = _offer('x'), _offer('n')
MUTANTS['tried_write'] = ('security_notice_gave_up_list', [('now()),   /*GAVEUP:write*/\n           alert_tried_at = now()   /*TRIED:write*/',
                                                            'now())   /*GAVEUP:write*/', _NK)],
                          'the lease never written: every run re-alerts (storm)', [f'REALERT_{k}' for k in KINDS])
MUTANTS['tried_null_only'] = ('security_notice_gave_up_list',
                              [(_OFFER_X, "x.status = 'failed' AND x.alerted_at IS NULL AND x.alert_tried_at IS NULL", _NK),
                               (_OFFER_N, "n.status = 'failed' AND n.alerted_at IS NULL AND n.alert_tried_at IS NULL", _NK)],
                              'a row offered once only: one failed alert is lost for good', [f'REALERT_{k}' for k in KINDS])
MUTANTS['gaveup_write'] = ('security_notice_gave_up_list', [('gave_up_at = coalesce(n.gave_up_at, now()),   /*GAVEUP:write*/\n           ', '', _NK)],
                           'the give-up time never written: hourly re-alerts become daily', [f'REALERT_{k}' for k in KINDS])
MUTANTS['ack_scope'] = ('security_notice_gave_up_ack', [(" AND n.status = 'failed' AND n.alerted_at IS NULL;   /*ACK:scope*/", ';   /*ACK:scope*/', _NK)],
                        'the acknowledgement marks any row', ['ACKSCOPE'])
MUTANTS['ack_cap'] = ('security_notice_gave_up_ack', [(f' OR cardinality(p_ids) > {ACK_LIMIT}', '', 1)], 'no cap on the ids', ['ACKSCOPE'])
_CALLER = lambda tag: (f"  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:{tag}*/\n"
                       "    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';\n  END IF;\n")
MUTANTS['list_no_caller'] = ('security_notice_gave_up_list', [(_CALLER('gave_up_list'), '', 1)], 'the grant as the only check', ['CALLER'])
MUTANTS['ack_no_caller'] = ('security_notice_gave_up_ack', [(_CALLER('gave_up_ack'), '', 1)], 'the grant as the only check', ['CALLER'])
MUTANTS['claim_no_caller'] = (KIND[KINDS[0]]['claim'], [(_CALLER('claim'), '', 1)], 'the grant as the only check', ['CALLER'])
# H2 (review pr3719 §4): a list that drops alerted_at IS NULL from both filters re-offers acknowledged rows
MUTANTS['list_alerted'] = ('security_notice_gave_up_list',
                           [("x.status = 'failed' AND x.alerted_at IS NULL", "x.status = 'failed'", _NK),
                            ("n.status = 'failed' AND n.alerted_at IS NULL", "n.status = 'failed'", _NK)],
                           'acknowledged rows offered again', ['ACKSCOPE'])
# H1 (review pr3719 §4): a statement-only mutant: the list granted to the public API role (anon) reaches the body's own
# check, so the CALLER unit's grant half must fail (it requires the grant's refusal text, not any 42501)
BLOCK_MUTANTS = {'list_grant_anon': ('GRANT EXECUTE ON FUNCTION public.security_notice_gave_up_list() TO anon;\n',
                                     'the list granted to anon', ['CALLER'])}
# A unit-side mutant: the re-arm statement without clearing the give-up columns (B2)
UNIT_MUTANTS = {'rearm_keeps': ('gave_up_at = NULL,\n       alert_tried_at = NULL, ', '', 'the re-arm leaves the old give-up and lease',
                                [f'REARM_{k}' for k in KINDS])}
# the most likely wrong build of C-WRITER: no default on the new column and no NULL arm in the due filter
NONULL_BLOCK = ''.join(f"ALTER TABLE public.{KIND[k]['tbl']} ALTER COLUMN next_attempt_at DROP DEFAULT;\n" for k in KINDS)


def mutant_stmt(k):
    fn, edits, _w, _u = MUTANTS[k]
    s = STMT[fn]
    for a, b_, n in edits:
        assert s.count(a) == n, ('mutant', k, s.count(a), n)
        s = s.replace(a, b_)
    return s


def shape_problems(name, stmt, edits):
    """B.mutant_shape_problems' rule (gen3b.py:897), on this kit's statements: balanced parentheses after the edit, and no
    two operands joined at an edit point. Reimplemented only because B's function reads B's own MUTANTS and `$f$` bodies;
    the tokeniser and the keyword set are B's (B._bare, B._CONT)."""
    out, s = [], stmt
    for a, b_, n in edits:
        for _ in range(n):
            i = s.index(a)
            s = s[:i] + b_ + s[i + len(a):]
            bare = B._bare(s)
            for j in sorted({i, i + len(b_)}):
                left = re.findall(r"[A-Za-z_0-9.]+|'[^']*'|[^\sA-Za-z_0-9.']", bare[:j])
                right = re.findall(r"[A-Za-z_0-9.]+|'[^']*'|[^\sA-Za-z_0-9.']", bare[j:])
                if not left or not right:
                    continue
                l_, r_ = left[-1], right[0]
                lw = re.fullmatch(r"[A-Za-z_0-9.]+|'[^']*'|\)", l_) and l_.upper() not in B._CONT
                rw = (re.fullmatch(r"[A-Za-z_0-9.]+|'[^']*'", r_) and r_.upper() not in B._CONT) or (r_ == '(' and (l_ == ')' or l_.startswith("'")))
                if lw and rw:
                    out.append(f'mutant {name}: {l_!r} then {r_!r} with no separator at an edit point')
    bare = B._bare(body(s))
    if bare.count('(') != bare.count(')'):
        out.append(f'mutant {name}: unbalanced parentheses')
    return out


MUTANT_SHAPE = [p for k in MUTANTS for p in shape_problems(k, STMT[MUTANTS[k][0]], MUTANTS[k][1])]
assert not MUTANT_SHAPE, MUTANT_SHAPE
MUT_MD5 = {k: md5(body(mutant_stmt(k))) for k in MUTANTS}
for _k in MUTANTS:
    _base = BODY_MD5.get(MUTANTS[_k][0]) or OLD_DONE_MD5[[x for x in ALL_KINDS if KIND[x]['done'] == MUTANTS[_k][0]][0]]
    assert MUT_MD5[_k] != _base, _k
    assert set(MUTANTS[_k][3]) <= set(UNIT_NAMES), _k
for _k, (_a, _b, _w, _u) in UNIT_MUTANTS.items():
    assert all(_a in REARM[k] for k in KINDS) and set(_u) <= set(UNIT_NAMES), _k
ALL_MUTANTS = list(MUTANTS) + list(UNIT_MUTANTS) + ['nonull'] + list(BLOCK_MUTANTS)
PRED = {**{k: MUTANTS[k][3] for k in MUTANTS}, **{k: v[3] for k, v in UNIT_MUTANTS.items()}, 'nonull': [f'WRITER_{k}' for k in KINDS],
        **{k: v[2] for k, v in BLOCK_MUTANTS.items()}}


def fn_sig(fn):
    if fn in FN:
        return FN[fn][0]
    return [DONE_SIG[x] for x in ALL_KINDS if KIND[x]['done'] == fn][0]


def mutant_block(k):
    if k in BLOCK_MUTANTS:
        return f"-- MUTANT {k}: {BLOCK_MUTANTS[k][1]}\n" + BLOCK_MUTANTS[k][0]
    if k == 'nonull':
        stmts = [NONULL_BLOCK] + [STMT[KIND[x]['claim']].replace(_DUE, f"x.next_attempt_at <= now(){_SL}   /*DUE:next*/") for x in KINDS]
        return f"-- MUTANT nonull: no default on next_attempt_at and no NULL arm in the due filter\n" + '\n'.join(stmts) + '\n'
    if k in UNIT_MUTANTS:
        return f"-- MUTANT {k}: {UNIT_MUTANTS[k][2]} (the units' re-arm text is edited)\n"
    fn = MUTANTS[k][0]
    return (f"-- MUTANT {k}: {MUTANTS[k][2]}. Created directly after the migration text (its post-check would refuse it).\n"
            + mutant_stmt(k) + f"""
DO $mut$
BEGIN
  IF (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('{fn_sig(fn)}')) IS DISTINCT FROM '{MUT_MD5[k]}' THEN
    RAISE EXCEPTION 'MUTANT {k} NOT APPLIED';
  END IF;
END
$mut$;
""")


def units_text(units, mode):
    t = ''.join(units)
    if mode in UNIT_MUTANTS:
        a, b_ = UNIT_MUTANTS[mode][0], UNIT_MUTANTS[mode][1]
        la = lit(a)
        n = t.count(la)
        assert n == len(KINDS), ('unit mutant', mode, n)
        t = t.replace(la, lit(b_))
    return t


BUILD = md5(FX_PREFIX + FX_RUN + PRE_APPLIES + MIGRATION + ''.join(UNITS))
TODAY_BUILD = md5(FX_PREFIX + FX_RUN + PRE_APPLIES + ''.join(TODAY_UNITS))


def run_units(tag, mode, build, units):
    return ("DO $units$\nDECLARE res jsonb := '{}'::jsonb;\nBEGIN\n" + units
            + f"  RAISE EXCEPTION '{tag} %', jsonb_build_object('mode', '{mode}', 'build', '{build}', 'units', res)::text;\nEND\n$units$;\n")


def controls(mode):
    mut = '' if mode == 'fix' else mutant_block(mode)
    what = f'the apply texts of {A.V} and {VB}, this migration, fixture, units' + ('' if mode == 'fix' else f', mutant {mode}')
    return (head(f'controls-{mode}', what) + PRE_APPLIES + MIGRATION + '\n' + FX_PREFIX + FX_RUN + mut
            + 'DO $park$ BEGIN PERFORM pg_temp.park(true); END $park$;\n'
            + run_units('S68_CONTROLS', mode, BUILD, units_text(UNITS, mode)))


# P1, the pre-build stage: C-WRITER and C-GUARD against TODAY's functions (20261209100000 and 20261209110000 applied in
# the call, this migration NOT). 'prebuild-guard' replaces each done with its no-guard mutant: GUARD_* must go red.
def prebuild(mode):
    mut = ''
    if mode == 'guard':
        mut = ''.join(mutant_block(f'guard_{k}') for k in KINDS)
    return (head(f'prebuild-{mode}', f'P1 against today: the apply texts of {A.V} and {VB} (NOT {V}), fixture, C-WRITER and C-GUARD'
                 + (' with each done replaced by its no-guard mutant' if mode == 'guard' else ''))
            + PRE_APPLIES + FX_PREFIX + FX_RUN + mut + 'DO $park$ BEGIN PERFORM pg_temp.park(false); END $park$;\n'
            + run_units('S68_PREBUILD', mode, TODAY_BUILD, ''.join(TODAY_UNITS)))


# Legacy rows: rows written BEFORE this migration (one minimal user, DIRECT), then the migration: due rows of any age
# are claimed at once, a legacy given-up row is offered once, a queued row is left alone.
LEGACY_EMAIL = f'{E}legacy@example.test'
LEGACY = (head('legacy', f'the apply texts of {A.V} and {VB}, legacy rows (DIRECT), then {V} and one claim per copy and one list')
          + rd(A.HELPERS) + PRE_APPLIES + f"""DO $lg$
DECLARE u uuid := gen_random_uuid(); mv uuid;
BEGIN
  PERFORM pg_temp.put('U', u);
  SET LOCAL session_replication_role = replica;   -- DIRECT: one user (GoTrue writes it)
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (u, '{LEGACY_EMAIL}', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
  SET LOCAL session_replication_role = origin;
  -- DIRECT, this call only: every other due row is leased, so the claims answer about the legacy rows only
  UPDATE public.ai_app_connect_notices SET lease_until = now() + interval '1 day' WHERE status = 'due';
  UPDATE public.cloud_computer_move_notices SET lease_until = now() + interval '1 day' WHERE status = 'due';
  UPDATE public.cloud_account_notices SET lease_until = now() + interval '1 day' WHERE status = 'due';
  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, connected_at, attempts, status)
  VALUES (u, 'anthropic', false, now() - interval '10 days', 3, 'due') RETURNING pg_temp.put('LD', id) INTO mv;
  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, connected_at, attempts, status, last_error)
  VALUES (u, 'openai', false, now() - interval '3 days', 5, 'failed', 'attempts') RETURNING pg_temp.put('LF', id) INTO mv;
  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, connected_at, attempts, status)
  VALUES (u, 'anthropic', true, now() - interval '1 day', 1, 'queued') RETURNING pg_temp.put('LQ', id) INTO mv;
  INSERT INTO public.cloud_computer_moves (owner_user_id, from_install_id, to_install_id) VALUES (u, NULL, gen_random_uuid()) RETURNING id INTO mv;
  INSERT INTO public.cloud_computer_move_notices (user_id, move_id, moved_at, attempts, status)
  VALUES (u, mv, now() - interval '10 days', 2, 'due') RETURNING pg_temp.put('MD', id) INTO mv;
  INSERT INTO public.cloud_account_notices (user_id, kind, created_at, attempts, status)
  VALUES (u, 'level_raised', now() - interval '10 days', 0, 'due') RETURNING pg_temp.put('AD', id) INTO mv;
END
$lg$;
""" + MIGRATION + f"""
DO $lg2$
DECLARE c1 text; c2 text; c3 text; l jsonb; r jsonb;
BEGIN
  -- DIRECT, this call only: every other given-up row counts as offered now, so the list answers about the legacy row only
  UPDATE public.ai_app_connect_notices SET alert_tried_at = now() WHERE status = 'failed' AND alerted_at IS NULL AND user_id <> pg_temp.f('U');
  UPDATE public.cloud_computer_move_notices SET alert_tried_at = now() WHERE status = 'failed' AND alerted_at IS NULL AND user_id <> pg_temp.f('U');
  UPDATE public.cloud_account_notices SET alert_tried_at = now() WHERE status = 'failed' AND alerted_at IS NULL AND user_id <> pg_temp.f('U');
  c1 := pg_temp.call_as(NULL, 'SELECT public.ai_app_notice_claim(50)', 'service_role');
  c2 := pg_temp.call_as(NULL, 'SELECT public.cloud_computer_move_notice_claim(50)', 'service_role');
  c3 := pg_temp.call_as(NULL, 'SELECT public.cloud_account_notice_claim(50)', 'service_role');
  l := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.security_notice_gave_up_list()', 'service_role'));
  SELECT jsonb_build_object(
    'LD', (SELECT jsonb_build_array(n.status, n.attempts, n.first_attempt_at IS NOT NULL) FROM public.ai_app_connect_notices n WHERE n.id = pg_temp.f('LD')),
    'LQ', (SELECT jsonb_build_array(n.status, n.attempts, n.next_attempt_at IS NOT NULL) FROM public.ai_app_connect_notices n WHERE n.id = pg_temp.f('LQ')),
    'MD', (SELECT jsonb_build_array(n.status, n.attempts) FROM public.cloud_computer_move_notices n WHERE n.id = pg_temp.f('MD')),
    'AD', (SELECT jsonb_build_array(n.status, n.attempts) FROM public.cloud_account_notices n WHERE n.id = pg_temp.f('AD')),
    'LF_listed', EXISTS (SELECT 1 FROM jsonb_array_elements(l -> 'connect') e WHERE e ->> 'id' = pg_temp.s('LF')),
    'LF_gave_up', (SELECT n.gave_up_at IS NOT NULL FROM public.ai_app_connect_notices n WHERE n.id = pg_temp.f('LF')),
    'claims_ok', c1 LIKE '[%' AND c2 LIKE '[%' AND c3 LIKE '[%') INTO r;
  RAISE EXCEPTION 'S68_LEGACY %', r::text;
END
$lg2$;
""")
LEGACY_WANT = {'LD': ['due', 4, True], 'LQ': ['queued', 1, True], 'MD': ['due', 3], 'AD': ['due', 1],
               'LF_listed': True, 'LF_gave_up': True, 'claims_ok': True}

# C6: the migration's own checks broken one at a time (each must be refused naming its row); 'clean' must pass.
C6 = {
    'grant_list_authenticated': ('GRANT EXECUTE ON FUNCTION public.security_notice_gave_up_list() TO service_role;\n',
                                 'GRANT EXECUTE ON FUNCTION public.security_notice_gave_up_list() TO service_role, authenticated;\n',
                                 'security_notice_gave_up_list execute authenticated'),
    'backoff_public': ('REVOKE ALL ON FUNCTION public._security_notice_backoff(integer) FROM PUBLIC, anon, authenticated, service_role;\n', '',
                       '_security_notice_backoff execute public'),
    'list_not_definer': ("CREATE OR REPLACE FUNCTION public.security_notice_gave_up_list()\nRETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER",
                         "CREATE OR REPLACE FUNCTION public.security_notice_gave_up_list()\nRETURNS jsonb LANGUAGE plpgsql VOLATILE",
                         'security_notice_gave_up_list definer owner config'),
    'ack_no_search_path': ("RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$",
                           'RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER AS $fn$',
                           'security_notice_gave_up_ack definer owner config'),
    'no_default': ('ALTER TABLE public.ai_app_connect_notices\n  ADD COLUMN next_attempt_at timestamptz NULL DEFAULT now(),\n',
                   'ALTER TABLE public.ai_app_connect_notices\n  ADD COLUMN next_attempt_at timestamptz NULL,\n',
                   'ai_app_connect_notices columns'),
    'truncate_authenticated': ('GRANT EXECUTE ON FUNCTION public.security_notice_gave_up_ack(uuid[]) TO service_role;\n',
                               'GRANT EXECUTE ON FUNCTION public.security_notice_gave_up_ack(uuid[]) TO service_role;\n'
                               'GRANT TRUNCATE ON TABLE public.ai_app_connect_notices TO authenticated;\n',
                               'ai_app_connect_notices rls and truncate'),
    'run_twice': (None, None, 'already present'),
    'no_s3b': (None, None, f'ledger {A.V} and {VB}'),
}


def c6(variant):
    if variant == 'clean':
        text = PRE_APPLIES + MIGRATION
    elif variant == 'run_twice':
        text = PRE_APPLIES + MIGRATION + '\n' + MIGRATION
    elif variant == 'no_s3b':
        text = APPLY_A + '\n' + MIGRATION
    else:
        a, b_, _ = C6[variant]
        once(MIGRATION, a, f'c6 {variant}')
        text = PRE_APPLIES + MIGRATION.replace(a, b_)
    return (head(f'c6-{variant}', 'the migration text ' + ('as written: its post-check must pass' if variant == 'clean'
                                                          else f'changed ({variant}): it must be refused naming {C6[variant][2]}'))
            + text + "\nDO $c6$ BEGIN RAISE EXCEPTION 'S68_C6 clean applied'; END $c6$;\n")


C6_VARIANTS = ['clean'] + list(C6)

# the production kit's post-check of this migration on the real catalogue (rolled back): it must pass
PROD_PC = f'supabase/tests/backlog-4263-prod/postcheck-{V}.sql'


# Two red variants (review pr3719 "P1 + PART A READ" §2): after the apply, _security_notice_giveup is dropped and created
# again with the same REVOKE; the production post-check must then fail with EXACTLY the named entries.
_GIVEUP_OLD = once(MIGRATION, GIVEUP_STMT, 'giveup statement') and GIVEUP_STMT
_GIVEUP_HEAD = "RETURNS TABLE (give_up_after interval, give_up_min_claims integer)"
assert GIVEUP_STMT.count(_GIVEUP_HEAD) == 1
_GIVEUP_BODY = f"  SELECT interval '{GIVEUP_AFTER}', {GIVEUP_MIN_CLAIMS}\n"
assert GIVEUP_STMT.count(_GIVEUP_BODY) == 1
PC_VARIANT = {
    'pc-giveup_cols': GIVEUP_STMT.replace(_GIVEUP_HEAD, "RETURNS TABLE (give_up_after interval, give_up_claims integer)"),
    'pc-giveup_type': GIVEUP_STMT.replace(_GIVEUP_HEAD, "RETURNS TABLE (give_up_after interval, give_up_min_claims bigint)")
                                 .replace(_GIVEUP_BODY, f"  SELECT interval '{GIVEUP_AFTER}', {GIVEUP_MIN_CLAIMS}::bigint\n"),
}
_RES_WANT = 'TABLE(give_up_after interval, give_up_min_claims integer)'
PC_EXPECT = {   # the exact must entries of the production post-check (PREDICTIONS: pg_get_function_result's text is not measured)
    'pc-giveup_cols': [f'function _security_notice_giveup() result: want {_RES_WANT}, got TABLE(give_up_after interval, give_up_claims integer)'],
    'pc-giveup_type': [f"function _security_notice_giveup() md5: want {BODY_MD5['_security_notice_giveup']}, got {md5(body(PC_VARIANT['pc-giveup_type']))}",
                       f'function _security_notice_giveup() result: want {_RES_WANT}, got TABLE(give_up_after interval, give_up_min_claims bigint)'],
}
assert md5(body(PC_VARIANT['pc-giveup_cols'])) == BODY_MD5['_security_notice_giveup']


def pc_stage(v='pc-clean'):
    if v == 'pc-clean':
        what, mid = f'the apply texts of {A.V}, {VB} and {V}, then the production post-check of {V} (it must pass)', ''
    else:
        what = f'the apply texts, then _security_notice_giveup re-created ({v[3:]}), then the production post-check of {V} (it must refuse it)'
        mid = 'DROP FUNCTION public._security_notice_giveup();\n' + PC_VARIANT[v]
    return (head(v, what) + PRE_APPLIES + APPLY + '\n' + mid + rd(PROD_PC).rstrip().rstrip(';') + ';\n'
            + f"DO $pc$ BEGIN RAISE EXCEPTION 'S68_PC {v} passed'; END $pc$;\n")


# ------------------------------------------------------------------------------------------------ rollback stages
RB_READ = f"""DO $rbr$
BEGIN
  RAISE EXCEPTION 'S68_ROLLBACK %', jsonb_build_object(
    'claims_old_cm', {' AND '.join(f"(SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('{CLAIM_SIG[k]}')) IS NOT DISTINCT FROM '{OLD_CLAIM_MD5[k]}'" for k in ('connect', 'move'))},
    'account_claim', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('{CLAIM_SIG['account']}')),
    'list', pg_catalog.to_regprocedure('public.security_notice_gave_up_list()') IS NOT NULL,
    'v3a', pg_catalog.to_regprocedure('public._cloud_scope_ready()') IS NOT NULL,
    'v3b', pg_catalog.to_regprocedure('public.cloud_upsert_scope_messages(uuid,uuid,jsonb)') IS NOT NULL,
    'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version >= '{A.V}'))::text;
END
$rbr$;
"""
NOT_REFUSED = "DO $nr$ BEGIN RAISE EXCEPTION 'S68_ROLLBACK_NOT_REFUSED the rollback above was not refused (rolled back here)'; END $nr$;\n"
PLANT_FAILED = f"""DO $plant$
DECLARE u uuid := gen_random_uuid();
BEGIN
  SET LOCAL session_replication_role = replica;   -- DIRECT: one user and one given-up notice whose alert was never acknowledged
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (u, '{E}rb@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
  SET LOCAL session_replication_role = origin;
  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, status, attempts) VALUES (u, 'anthropic', false, 'failed', 8);
END
$plant$;
"""
PLANT_V4A = f"INSERT INTO supabase_migrations.schema_migrations (version, name, statements) VALUES ('{V4A}', 'fx4268_v4a_placeholder', ARRAY[]::text[]);   -- DIRECT\n"
RB_STAGES = {
    'rollback': ('apply all three, roll this one back, read', PRE_APPLIES + APPLY + '\n' + ROLLBACK + '\n' + RB_READ),
    'rollback-order': (f'apply all three, roll back this one, then {VB}, then {A.V}, read',
                       PRE_APPLIES + APPLY + '\n' + ROLLBACK + '\n' + B.ROLLBACK + '\n' + A.ROLLBACK + '\n' + RB_READ),
    'rollback-alone': ('this rollback on a database without this migration: refused before a new column is named', PRE_APPLIES + ROLLBACK),
    'rollback-unalerted': ('apply all three, a given-up notice not acknowledged, this rollback: refused', PRE_APPLIES + APPLY + '\n' + PLANT_FAILED + ROLLBACK),
    'rollback-v4a': (f'apply all three, the ledger row of {V4A}, this rollback: refused', PRE_APPLIES + APPLY + '\n' + PLANT_V4A + ROLLBACK),
}
if INCLUDE_ACCOUNT_COPY:
    RB_STAGES['rollback-a-while-applied'] = (f'apply all three, roll back {VB}, then the rollback of {A.V}: refused while this one is applied',
                                             PRE_APPLIES + APPLY + '\n' + B.ROLLBACK + '\n' + A.ROLLBACK)
RB_REFUSED = {'rollback-alone': f'ROLLBACK {V} REFUSED, nothing changed: ' + '{"_security_notice_backoff missing"',
              'rollback-unalerted': f'ROLLBACK {V} REFUSED, nothing changed: a given-up notice is stored whose alert was not acknowledged',
              'rollback-v4a': f'ROLLBACK {V} REFUSED, nothing changed: {V4A} is applied: roll it back first',
              'rollback-a-while-applied': 'cloud_account_notice_claim'}
for _k in RB_REFUSED:
    if _k in RB_STAGES:
        RB_STAGES[_k] = (RB_STAGES[_k][0], RB_STAGES[_k][1] + '\n' + NOT_REFUSED)
RB_WANT = {'rollback': {'claims_old_cm': True, 'account_claim': OLD_CLAIM_MD5['account'], 'list': False, 'v3a': True, 'v3b': True, 'ledger': [A.V, VB]},
           'rollback-order': {'claims_old_cm': True, 'account_claim': None, 'list': False, 'v3a': False, 'v3b': False, 'ledger': None}}

# ------------------------------------------------------------------------------------------------ two-session (B1)
# Session 1 lists (leasing the fixture's given-up row), holds its transaction, then COMMITS; session 2 lists while it
# holds. 'real': session 2 skips the locked row (0 rows, no wait). 'outer': session 2 runs the list WITHOUT the SKIP LOCKED
# subquery lock (its outer filter kept): it waits for session 1, then re-checks the committed lease and lists 0 rows.
# 'neither': without both protections: session 2 waits, then hands out the same row again (1 row) -- the control that
# shows the pair can fail. Between pairs ts-reset clears the lease (COMMITS).
TS_EMAIL = f'{E}race@example.test'
_TS_UID = f"(SELECT u.id FROM auth.users u WHERE u.email = '{TS_EMAIL}')"
TS_PAIRS = ['real', 'outer', 'neither']
_SKIP = 'FOR UPDATE SKIP LOCKED)   /*OFFER:skip*/'
_OUTER = f"\n       AND {_OFFER_N}   /*OFFER:outer*/"
_list_core = FN['security_notice_gave_up_list'][1].split('REVOKE ALL ON FUNCTION')[0].rstrip('\n')
assert _list_core.count(_SKIP) == _NK and _list_core.count(_OUTER) == _NK
TS_LIST_VARIANT = {'real': None, 'outer': _list_core.replace(_SKIP, ')   /*OFFER:skip*/'),
                   'neither': _list_core.replace(_SKIP, ')   /*OFFER:skip*/').replace(_OUTER, '')}
WAIT_S1, WAIT_S2 = "interval '3 seconds'", "interval '15 seconds'"
_LISTED = (f"(SELECT count(*) FROM jsonb_array_elements(CASE WHEN jsonb_typeof(l -> 'connect') = 'array' THEN l -> 'connect' ELSE '[]'::jsonb END) e"
           f" JOIN public.ai_app_connect_notices n ON n.id::text = e ->> 'id' WHERE n.user_id = v_uid)")
_REFUSE = ("  IF v_uid IS NULL OR current_setting('transaction_isolation') <> 'read committed' THEN\n"
           "    RAISE EXCEPTION 'S68_TS_REFUSED fixture owner missing or not READ COMMITTED';\n  END IF;\n")


def ts_block(pair, which):
    key = 4268100 + TS_PAIRS.index(pair)
    if which == 1:
        return f"""DECLARE v_uid uuid := {_TS_UID}; l jsonb; t0 timestamptz; other int;
BEGIN
{_REFUSE}  l := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.security_notice_gave_up_list()', 'service_role'));
  PERFORM pg_advisory_xact_lock({key});
  t0 := clock_timestamp();
  LOOP
    SELECT x.pid INTO other FROM pg_catalog.pg_stat_activity x WHERE pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(x.pid)) LIMIT 1;
    EXIT WHEN other IS NOT NULL OR clock_timestamp() - t0 > {WAIT_S1};
    PERFORM pg_sleep(0.05);
  END LOOP;
  IF other IS NOT NULL THEN PERFORM pg_sleep(1.0); END IF;
  PERFORM set_config('fx.c1', jsonb_build_object('pair', '{pair}', 'listed', {_LISTED}, 'seen_blocked', other IS NOT NULL,
                                                 'held_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int)::text, true);
END"""
    variant = TS_LIST_VARIANT[pair]
    mut = '' if variant is None else f"  EXECUTE {chr(39) + lit(variant) + chr(39)};   -- this session only (rolled back): the list without its protections\n"
    return f"""DECLARE v_uid uuid := {_TS_UID}; l jsonb; t0 timestamptz; seen boolean;
BEGIN
{_REFUSE}{mut}  t0 := clock_timestamp();
  LOOP
    EXIT WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_locks k WHERE k.locktype = 'advisory' AND k.objid = {key} AND k.granted AND k.pid <> pg_backend_pid())
           OR clock_timestamp() - t0 > {WAIT_S2};
    PERFORM pg_sleep(0.05);
  END LOOP;
  seen := EXISTS (SELECT 1 FROM pg_catalog.pg_locks k WHERE k.locktype = 'advisory' AND k.objid = {key} AND k.granted AND k.pid <> pg_backend_pid());
  t0 := clock_timestamp();
  SET LOCAL lock_timeout = '20s';
  l := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.security_notice_gave_up_list()', 'service_role'));
  RAISE EXCEPTION 'S68_TS_S2 %', jsonb_build_object('pair', '{pair}', 'saw_session1', seen, 'waited_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int,
      'listed', {_LISTED}, 'answer_ok', jsonb_typeof(l -> 'connect') = 'array')::text;
END"""


TS_SETUP_BODY = f"""DO $tsfx$
DECLARE u uuid := gen_random_uuid(); n bigint;
BEGIN
  IF pg_catalog.to_regprocedure('public.security_notice_gave_up_list()') IS NULL OR EXISTS (SELECT 1 FROM auth.users WHERE email = '{TS_EMAIL}') THEN
    RAISE EXCEPTION 'S68_TS_REFUSED {V} not applied, or the race fixture already exists';
  END IF;
  -- the pairs' sessions list every offered row: refuse while any other given-up row would be offered (none expected)
  -- (review pr3719 note b) in all three copies: session 1 commits the lease of every row the list offers
  SELECT (SELECT count(*) FROM public.ai_app_connect_notices x WHERE {_OFFER_X})
       + (SELECT count(*) FROM public.cloud_computer_move_notices x WHERE {_OFFER_X})
       + (SELECT count(*) FROM public.cloud_account_notices x WHERE {_OFFER_X}) INTO n;
  IF n > 0 THEN
    RAISE EXCEPTION 'S68_TS_REFUSED % other given-up row(s) would be offered', n;
  END IF;
  SET LOCAL session_replication_role = replica;   -- DIRECT: the race owner (GoTrue writes it)
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (u, '{TS_EMAIL}', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
  SET LOCAL session_replication_role = origin;
  -- DIRECT: one given-up connect notice whose alert was never sent
  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, status, attempts, last_error, first_attempt_at)
  VALUES (u, 'anthropic', false, 'failed', 8, 'attempts', now() - interval '25 hours');
END
$tsfx$;
"""
TS_RESET_BODY = f"""UPDATE public.ai_app_connect_notices SET alert_tried_at = NULL, gave_up_at = NULL WHERE user_id = {_TS_UID};
"""
# (review pr3719 note a) the race owner's id is captured before the delete, so the notice count is not vacuous
TS_TEARDOWN_BODY = f"""CREATE TEMP TABLE t_race ON COMMIT DROP AS SELECT u.id FROM auth.users u WHERE u.email = '{TS_EMAIL}';
DELETE FROM auth.users WHERE email = '{TS_EMAIL}';
"""
TS_TD_SELECT = (f"SELECT 'S68_TS_TEARDOWN ' || jsonb_build_object('users', (SELECT count(*) FROM auth.users WHERE email = '{TS_EMAIL}'),\n"
                f"  'captured', (SELECT count(*) FROM t_race),\n"
                f"  'notices', (SELECT count(*) FROM public.ai_app_connect_notices n WHERE n.user_id IN (SELECT id FROM t_race)))::text AS result;\n")
TS_FILES = {
    'two-session/ts-setup.sql': head('ts-setup', f'two-session setup (needs {V} COMMITTED): COMMITS one race owner and one given-up notice', commits=True)
                                + TS_SETUP_BODY + "SELECT 'S68_TS_SETUP done' AS result;\n",
    'two-session/ts-reset.sql': head('ts-reset', 'between pairs: COMMITS the clearing of the race notice lease', commits=True)
                                + TS_RESET_BODY + f"SELECT 'S68_TS_RESET ' || (SELECT count(*) FROM public.ai_app_connect_notices n WHERE n.user_id = {_TS_UID} AND n.alert_tried_at IS NULL) AS result;\n",
    'two-session/ts-teardown.sql': head('ts-teardown', 'two-session teardown: COMMITS the removal of the race owner and its notice', commits=True)
                                   + TS_TEARDOWN_BODY + TS_TD_SELECT,
}
for _p in TS_PAIRS:
    TS_FILES[f'two-session/ts-{_p}-s1.sql'] = (head(f'ts-{_p}-s1', f'two-session pair {_p}, session 1 (COMMITS: the lease it takes)', commits=True)
                                               + rd(A.HELPERS) + 'DO $ts$\n' + ts_block(_p, 1) + '\n$ts$;\n'
                                               + "SELECT 'S68_TS_C1 ' || current_setting('fx.c1') AS result;\n")
    TS_FILES[f'two-session/ts-{_p}-s2.sql'] = (head(f'ts-{_p}-s2', f'two-session pair {_p}, session 2 (rolled back)')
                                               + rd(A.HELPERS) + 'DO $ts$\n' + ts_block(_p, 2) + '\n$ts$;\n')
TS_ORDER = (['ts-setup'] + [x for p in TS_PAIRS for x in (f'ts-{p}-s1', f'ts-{p}-s2')
                            + (('ts-reset',) if p != TS_PAIRS[-1] else ())] + ['ts-teardown'])

# The dry pass of the committing part (rolled back): the three apply texts, setup, every session half in solo mode (its
# wait bounded to 0 seconds), the resets and the teardown, cut from the real files' bytes.
DRY_HALVES = []
_dry = [head('dry-partb', 'part B dry pass (rolled back): the three apply texts, the race setup, every session half in solo mode, the resets, the teardown')
        + PRE_APPLIES + APPLY + '\n' + rd(A.HELPERS)]
_seq = 0
for _name in TS_ORDER:
    _real = TS_FILES[f'two-session/{_name}.sql']
    if _name == 'ts-setup':
        once(_real, TS_SETUP_BODY, 'setup body')
        _dry.append(TS_SETUP_BODY)
    elif _name == 'ts-reset':
        _dry.append(TS_RESET_BODY)
    elif _name == 'ts-teardown':
        once(_real, TS_TEARDOWN_BODY + TS_TD_SELECT, 'teardown body')
        _dry.append(TS_TEARDOWN_BODY + TS_TD_SELECT.replace("SELECT 'S68_TS_TEARDOWN ' ||", "CREATE TEMP TABLE t_drytd ON COMMIT DROP AS SELECT 'S68_TS_TEARDOWN ' ||", 1))
    else:
        _pair, _w = _name[3:-3], int(_name[-1])
        _blk = ts_block(_pair, _w)
        once(_real, 'DO $ts$\n' + _blk + '\n$ts$;\n', f'{_name} block')
        _wait = WAIT_S1 if _w == 1 else WAIT_S2
        assert _blk.count(_wait) == 1
        _blk_dry = _blk.replace(_wait, "interval '0 seconds'")
        assert _blk_dry.replace("interval '0 seconds'", _wait) == _blk, f'{_name}: the dry half does not reverse to the real one'
        _seq += 1
        DRY_HALVES.append(_name)
        _dry.append(f"CREATE FUNCTION pg_temp.dry_{_seq}() RETURNS void LANGUAGE plpgsql AS $ts$\n{_blk_dry}\n$ts$;\n"
                    f"DO $dw$\nBEGIN\n  BEGIN\n    PERFORM pg_temp.dry_{_seq}();\n"
                    f"    PERFORM pg_temp.rec('{_name}', to_jsonb('returned ' || coalesce(current_setting('fx.c1', true), '')));\n"
                    f"  EXCEPTION WHEN OTHERS THEN\n    PERFORM pg_temp.rec('{_name}', to_jsonb(SQLSTATE || ' ' || SQLERRM));\n  END;\nEND\n$dw$;\n")
_dry.append("DO $dry$\nBEGIN\n  RAISE EXCEPTION 'S68_DRY %', jsonb_build_object('halves', (SELECT jsonb_object_agg(k, v) FROM pg_temp.t_out),\n"
            "    'teardown', (SELECT result FROM pg_temp.t_drytd))::text;\nEND\n$dry$;\n")
DRY = ''.join(_dry)

# ------------------------------------------------------------------------------------------------ outputs
OUTS = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/harness-4268-r0.sql': R0,
        f'{REL}/harness-4268-legacy.sql': LEGACY, f'{REL}/harness-4268-pc-clean.sql': None, f'{REL}/harness-4268-dry-partb.sql': DRY}
for _m in ('fix', 'guard'):
    OUTS[f'{REL}/harness-4268-prebuild-{_m}.sql'] = prebuild(_m)
OUTS[f'{REL}/harness-4268-controls-fix.sql'] = controls('fix')
for _m in ALL_MUTANTS:
    OUTS[f'{REL}/harness-4268-controls-{_m}.sql'] = controls(_m)
for _v in C6_VARIANTS:
    OUTS[f'{REL}/harness-4268-c6-{_v}.sql'] = c6(_v)
for _k, (_w, _t) in RB_STAGES.items():
    OUTS[f'{REL}/harness-4268-{_k}.sql'] = head(_k, _w) + _t
for _p, _t in TS_FILES.items():
    OUTS[f'{REL}/{_p}'] = _t
COMMITTING = ['two-session/ts-setup.sql', 'two-session/ts-reset.sql', 'two-session/ts-teardown.sql'] + [f'two-session/ts-{p}-s1.sql' for p in TS_PAIRS]
# files sent while this migration is NOT applied (lesson: they name nothing it creates, outside string literals)
BEFORE_FILES = ['harness-4268-r0.sql', 'harness-4268-prebuild-fix.sql', 'harness-4268-prebuild-guard.sql']
NEW_NAMES = [c for c, _, _ in NEW_COLS] + NEW_FN
for _v in ('pc-clean', 'pc-giveup_cols', 'pc-giveup_type'):
    OUTS[f'{REL}/harness-4268-{_v}.sql'] = pc_stage(_v) if os.path.exists(os.path.join(REPO, PROD_PC)) else None

# ------------------------------------------------------------------------------------------------ readers
message_of, success_last_line = A.message_of, A.success_last_line


def _payload(raw, tag):
    st_, text = message_of(raw)
    if st_ is None:
        return None, text
    if st_ != 'P0001' or not text.startswith(tag + ' {'):
        return None, f'{st_} {text[:240]}'
    try:
        return json.loads(text[len(tag) + 1:]), None
    except ValueError:
        return None, 'answer is not complete JSON'


def red(units):
    return sorted(k for k, v in units.items() if v != 'PASS')


def _units_verdict(stage, tag, build, names, raw, mode):
    p, why = _payload(raw, tag)
    if p is None:
        return None, f'NOT OK {stage}: {why}'
    if p.get('mode') != mode or p.get('build') != build:
        return None, f'NOT OK {stage}: an answer of another stage or generation ({p.get("mode")}, {p.get("build")})'
    units = p.get('units') or {}
    if sorted(units) != sorted(names):
        return None, f'NOT OK {stage}: units missing {sorted(set(names) - set(units))} extra {sorted(set(units) - set(names))}'
    return units, None


def report(raw, stage, fix_raw=None):
    """-> (ok, line). Fails closed: any answer that is not exactly the expected shape is NOT OK."""
    if stage.startswith('prebuild-'):
        mode = stage[len('prebuild-'):]
        units, why = _units_verdict(stage, 'S68_PREBUILD', TODAY_BUILD, TODAY_NAMES, raw, mode)
        if units is None:
            return False, why
        if mode == 'fix':
            r = red(units)
            return (not r), (f'OK {stage}: {len(units)} units PASS (today)' if not r else f'NOT OK {stage}: red {r}')
        if fix_raw is None:
            return False, f'NOT OK {stage}: read only against a passing prebuild-fix answer'
        fu, why = _units_verdict('prebuild-fix', 'S68_PREBUILD', TODAY_BUILD, TODAY_NAMES, fix_raw, 'fix')
        if fu is None or red(fu):
            return False, f'NOT OK {stage}: the prebuild-fix answer given does not pass ({why or red(fu)})'
        want = [f'GUARD_{k}' for k in KINDS]
        ok = set(want) <= set(red(units))
        return ok, (f'OK {stage}: caught by {red(units)}' if ok else f'NOT OK {stage}: predicted {want}, red {red(units)}')
    if stage.startswith('controls-'):
        mode = stage[len('controls-'):]
        units, why = _units_verdict(stage, 'S68_CONTROLS', BUILD, UNIT_NAMES, raw, mode)
        if units is None:
            return False, why
        if mode == 'fix':
            r = red(units)
            return (not r), (f'OK {stage}: {len(units)} units PASS' if not r else f'NOT OK {stage}: red {r}')
        if fix_raw is None:
            return False, f'NOT OK {stage}: a mutant is read only against a passing controls-fix answer'
        fu, why = _units_verdict('controls-fix', 'S68_CONTROLS', BUILD, UNIT_NAMES, fix_raw, 'fix')
        if fu is None or red(fu):
            return False, f'NOT OK {stage}: the controls-fix answer given does not pass ({why or red(fu)})'
        catching, want = red(units), PRED[mode]
        if not catching:
            return False, f'NOT OK {stage}: NOT PROVEN caught (no unit red)'
        if not set(want) <= set(catching):
            return False, f'NOT OK {stage}: predicted {want}, red {catching}'
        return True, f'OK {stage}: mutant caught by {catching}'
    if stage in ('ts-setup', 'ts-reset', 'ts-teardown'):
        last = success_last_line(raw)
        if last is None:
            st_, text = message_of(raw)
            return False, f'NOT OK {stage}: not a committed answer ({st_} {str(text)[:200]})'
        if stage == 'ts-setup':
            return last == 'S68_TS_SETUP done', (f'OK {stage}' if last == 'S68_TS_SETUP done' else f'NOT OK {stage}: last row {last[:200]}')
        if stage == 'ts-reset':
            return last == 'S68_TS_RESET 1', (f'OK {stage}' if last == 'S68_TS_RESET 1' else f'NOT OK {stage}: last row {last[:200]}')
        try:
            d = json.loads(last[len('S68_TS_TEARDOWN '):]) if last.startswith('S68_TS_TEARDOWN {') else None
        except ValueError:
            d = None
        ok = d == {'users': 0, 'captured': 1, 'notices': 0}
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: last row {last[:200]}')
    if stage == 'dry-partb':
        p, why = _payload(raw, 'S68_DRY')
        if p is None:
            return False, f'NOT OK {stage}: {why}'
        h = p.get('halves') or {}
        if sorted(h) != sorted(DRY_HALVES):
            return False, f'NOT OK {stage}: halves {sorted(h)}'
        bad = []
        for n_, v in h.items():
            if n_.endswith('-s1'):
                try:
                    c = json.loads(v[len('returned '):]) if isinstance(v, str) and v.startswith('returned {') else None
                except ValueError:
                    c = None
                if not c or c.get('pair') != n_[3:-3] or c.get('listed') != 1:
                    bad.append(f'{n_}: {str(v)[:160]}')
            else:
                if not (isinstance(v, str) and v.startswith('P0001 S68_TS_S2 {')):
                    bad.append(f'{n_}: {str(v)[:160]}')
                    continue
                c = json.loads(v[len('P0001 S68_TS_S2 '):])
                # solo mode: session 1's committed lease is fresh, so every variant lists 0
                if c.get('pair') != n_[3:-3] or c.get('listed') != 0 or not c.get('answer_ok'):
                    bad.append(f'{n_}: {c}')
        td = p.get('teardown')
        # parsed, not compared as text: jsonb orders keys by length, then bytes (a62's real answer)
        try:
            tdj = json.loads(td[len('S68_TS_TEARDOWN '):]) if isinstance(td, str) and td.startswith('S68_TS_TEARDOWN {') else None
        except ValueError:
            tdj = None
        if tdj != {'users': 0, 'captured': 1, 'notices': 0}:
            bad.append(f'teardown {td}')
        return (not bad), (f'OK {stage}: {len(h)} halves' if not bad else f'NOT OK {stage}: {bad}')
    st_, text = message_of(raw)
    if st_ is None:
        return False, f'NOT OK {stage}: {text}'
    if stage == 'r0':
        p, why = _payload(raw, 'S68_R0')
        if p is None:
            return False, f'NOT OK {stage}: {why}'
        b_ = p.get('bodies') or {}
        new_ = {n: BODY_MD5[n] for n in FN}
        # before this migration; the account copy's functions exist only once 20261209100000 is applied (NAS baseline: absent)
        acct = (b_.get(KIND['account']['claim']), b_.get(KIND['account']['done']))
        acct_ok = acct in ((OLD_CLAIM_MD5['account'], OLD_DONE_MD5['account']), (None, None))
        before = (all(b_.get(KIND[k]['claim']) == OLD_CLAIM_MD5[k] for k in ('connect', 'move')) and acct_ok
                  and all(b_.get(n) is None for n in NEW_FN))
        after = all(b_.get(n) == m for n, m in new_.items())
        dones = all(b_.get(KIND[k]['done']) == OLD_DONE_MD5[k] for k in ('connect', 'move')) and (
            b_.get(KIND['account']['done']) in (OLD_DONE_MD5['account'], None) if before else b_.get(KIND['account']['done']) == OLD_DONE_MD5['account'])
        state = 'before' if before else 'after' if after else None
        ok = state is not None and dones and p.get('fixture_users') == 0
        return ok, (f'OK {stage}: state {state}, ledger {p.get("ledger")}, columns {len(p.get("columns") or [])}'
                    if ok else f'NOT OK {stage}: mixed state or fixture users left ({p})')
    if stage == 'legacy':
        p, why = _payload(raw, 'S68_LEGACY')
        ok = p == LEGACY_WANT
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {why or p}')
    if stage.startswith('c6-'):
        v = stage[3:]
        if v == 'clean':
            ok = st_ == 'P0001' and text == 'S68_C6 clean applied'
            return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st_} {text[:240]}')
        want = C6[v][2]
        ok = st_ == 'P0001' and ('POST-CHECK' in text or 'REFUSED' in text) and want in text
        return ok, (f'OK {stage}: refused naming {want}' if ok else f'NOT OK {stage}: {st_} {text[:240]}')
    if stage in PC_EXPECT:
        m = re.fullmatch(rf'invalid input syntax for type integer: "POSTCHECK {V} FAILED: (.*) \|\| REPORT ONLY: (.*)"', text, re.S)
        if st_ != '22P02' or not m:
            return False, f'NOT OK {stage}: not a post-check refusal ({st_} {text[:240]})'
        got = m.group(1).split(' | ')
        ok = got == PC_EXPECT[stage] and m.group(2) == 'none'
        return ok, (f'OK {stage}: refused with exactly {len(got)} entr' + ('y' if len(got) == 1 else 'ies') if ok
                    else f'NOT OK {stage}: entries {got} report-only {m.group(2)}; want {PC_EXPECT[stage]}')
    if stage == 'pc-clean':
        ok = st_ == 'P0001' and text == 'S68_PC pc-clean passed'
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st_} {text[:300]}')
    if stage in RB_WANT:
        p, why = _payload(raw, 'S68_ROLLBACK')
        ok = p == RB_WANT[stage]
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {why or p}')
    if stage in RB_REFUSED:
        ok = st_ == 'P0001' and RB_REFUSED[stage] in text and 'NOT_REFUSED' not in text
        return ok, (f'OK {stage}: refused' if ok else f'NOT OK {stage}: {st_} {text[:300]}')
    return False, f'NOT OK {stage}: unknown stage'


def cpair(name, s1_raw, s2_raw):
    last = success_last_line(s1_raw)
    if last is None or not last.startswith('S68_TS_C1 {'):
        st_, text = message_of(s1_raw)
        return False, f'NO RESULT pair {name}: session 1 did not commit ({st_} {str(text)[:160]})'
    try:
        a = json.loads(last[len('S68_TS_C1 '):])
    except ValueError:
        return False, f'NOT OK pair {name}: session 1 answer is not complete JSON'
    b_, why = _payload(s2_raw, 'S68_TS_S2')
    if b_ is None:
        return False, f'NO RESULT pair {name}: session 2 {why}'
    if a.get('pair') != name or b_.get('pair') != name:
        return False, f'NOT OK pair {name}: answers of another pair'
    if a.get('listed') != 1:
        return False, f'NOT OK pair {name}: session 1 did not lease the race row ({a})'
    if not b_.get('saw_session1') or not b_.get('answer_ok'):
        return False, f'NO RESULT pair {name}: session 2 never saw session 1 or failed ({b_})'
    w = b_.get('waited_ms')
    if name == 'real':
        ok = not a.get('seen_blocked') and isinstance(w, int) and w < 500 and b_.get('listed') == 0
        why = 'session 2 waited or handed the leased row out again'
    elif name == 'outer':
        ok = a.get('seen_blocked') and isinstance(w, int) and w >= 900 and b_.get('listed') == 0
        why = 'without SKIP LOCKED the outer filter did not stop a second hand-out after the wait'
    else:
        ok = a.get('seen_blocked') and isinstance(w, int) and w >= 900 and b_.get('listed') == 1
        why = 'NOT PROVEN: without both protections the row was not handed out twice, so the pair cannot fail'
    return ok, (f'OK pair {name}: waited {w} ms, session 2 listed {b_.get("listed")}' if ok else f'NOT OK pair {name}: {why} ({a}, {b_})')


# ------------------------------------------------------------------------------------------------ static rules
def braces_in_literals(t):
    """the reviewer's second rule: an identifier-shaped {name} token inside a quoted string is template residue too"""
    t = re.sub(r'--[^\n]*', '', t)
    return [m.group(0) for lit_ in re.findall(r"'(?:[^']|'')*'", t) for m in re.finditer(r'\{[A-Za-z_][A-Za-z_0-9]*(?:\([^)]*\))?\}', lit_)]


def before_names(t):
    """names this migration creates, outside comments and string literals (blanked to the same length)"""
    bare = B._bare(t)
    return sorted({n for n in NEW_NAMES if re.search(r'\b' + n + r'\b', bare)})


def static_problems(outs):
    bad = list(B.jsonb_assign_problems(UNITS + TODAY_UNITS))
    for p, t in outs.items():
        if t is None:
            bad.append(f'{p}: not generated (the production post-check of {V} is missing: run the kit generator)')
            continue
        if not p.endswith('.sql'):
            continue
        rel = p[len(REL) + 1:] if p.startswith(REL) else p
        if B.undefined_helpers(t):
            bad.append(f'{rel}: pg_temp functions called but not created: {B.undefined_helpers(t)}')
        if B.stray_braces(t):
            bad.append(f'{rel}: a brace outside a string literal (unsubstituted template?) at {B.stray_braces(t)[:2]}')
        if braces_in_literals(t):
            bad.append(f'{rel}: an identifier-shaped brace token inside a string literal: {braces_in_literals(t)[:3]}')
    mig = outs[MIG]
    for w in ('CONCURRENTLY', 'VACUUM', 'ADD VALUE', 'COMMIT;', 'statement_timeout', 'CREATE INDEX'):
        if w in mig:
            bad.append(f'migration contains {w}')
    pre = mig[:mig.index('$pre4268$;')]
    if before_names(pre[pre.index('DO $pre4268$'):]):
        bad.append(f'pre-check names {before_names(pre)} outside a literal')
    rb = outs[f'{REL}/rollback-{V}.sql']
    first_refusal = rb.index("RAISE EXCEPTION 'ROLLBACK")
    if before_names(rb[rb.index('DO $pre4268rb$'):first_refusal]):
        bad.append('rollback names a new object before it refuses on bodies')
    for f in BEFORE_FILES:
        if before_names(outs[f'{REL}/{f}']):
            bad.append(f'{f}: sent before {V} is applied but names {before_names(outs[REL + "/" + f])}')
    leg = outs[f'{REL}/harness-4268-legacy.sql']
    if before_names(leg[:leg.index(MIGRATION)]):
        bad.append('legacy: names a new object before the migration text')
    for p, t in outs.items():
        if t is None or not p.endswith('.sql') or not p.startswith(REL) or p.endswith(f'apply-{V}.sql') or p.endswith(f'rollback-{V}.sql'):
            continue
        rel = p[len(REL) + 1:]
        if 'TEST DATABASE ONLY' not in t or 'DRY-RUN DATABASE ONLY' not in t:
            bad.append(f'{rel}: guard missing')
        commits = rel in COMMITTING
        if commits != ('ONE call that COMMITS' in t):
            bad.append(f'{rel}: commit declaration wrong')
        raises = re.findall(r"RAISE EXCEPTION '(\w+)", t)
        if not commits and (not raises or not raises[-1].startswith('S68_')):
            bad.append(f'{rel}: its last RAISE is not a S68_ answer ({raises[-1:]})')
        if re.search(r'@(?!example\.test)[a-z0-9-]+\.[a-z]', t):
            bad.append(f'{rel}: an address that is not @example.test')
    for f in COMMITTING:
        if f not in [x[len(REL) + 1:] for x in outs]:
            bad.append(f'committing file {f} not generated')
    return bad


# ------------------------------------------------------------------------------------------------ README
def readme():
    lines = [f'# BACKLOG-4268 PR-1 — migration {V} harness', '',
             f'Generated by `{REL}/gen.py` (do not hand-edit). Plan: `scratchpad/4268/plan-rev3.md`.', '',
             '## Files and how to read them', '',
             '- `apply-*.sql` / `rollback-*.sql`: one call each. The rollback refuses (nothing changed) when a body is not the one this',
             f'  migration wrote, when {V4A} is applied, or when a given-up notice is stored whose alert was not acknowledged.',
             '- `harness-4268-*.sql`: rolled back (each ends in RAISE). `gen.py report <answer> <stage> [<fix answer>]`.',
             '- `two-session/*`: setup, reset, teardown and each session 1 COMMIT. `gen.py cpair <name> <s1> <s2>`.', '',
             '## Owner switches (gen.py)', '',
             f'- `GIVEUP_AFTER = {GIVEUP_AFTER!r}`, `GIVEUP_MIN_CLAIMS = {GIVEUP_MIN_CLAIMS}` (Q1).',
             f'- `INCLUDE_ACCOUNT_COPY = {INCLUDE_ACCOUNT_COPY}` (Q6).', '',
             '## Re-arm (operator, as the database owner, after fixing the cause)', '']
    for k in ALL_KINDS:
        lines += ['```sql', REARM[k], '```', '']
    lines += ['A re-armed row is claimed on the next run and sent late, with the late sentence.', '']
    lines += ['## Rollback notes', '',
              f'- With the real {V4A} (V_4a) applied, this rollback is refused by its bodies check (`ai_app_notice_claim` no longer',
              f'  has this migration\'s body), before the {V4A} ledger check. Stage `rollback-v4a` plants only the ledger row, so it',
              '  proves the second path; both refuse. V_4a\'s own rollback must put back THIS body',
              f"  (`ai_app_notice_claim` md5 `{BODY_MD5['ai_app_notice_claim']}`), not the merged older one.",
              '- After this rollback the old claims run again: a `due` notice older than 2 days is skipped and one with 5 or more',
              '  claims is given up, silently. Read this count first, as the database owner, and decide before rolling back:', '',
              '```sql']
    lines += [f"SELECT '{KIND[k]['tbl']}' AS t, count(*) FROM public.{KIND[k]['tbl']} WHERE status = 'due' AND ({KIND[k]['ev']} < now() - interval '2 days' OR attempts >= 5)"
              + (' UNION ALL' if i < len(KINDS) - 1 else ';') for i, k in enumerate(KINDS)]
    lines += ['```', '',
              '## Which stages use which migration text', '',
              '- The apply text (migration + its ledger row): `rollback*`, `pc-clean`, `dry-partb` (they read the ledger).',
              '- The bare migration text (no ledger row of this migration): `controls-*`, `legacy`, `c6-*`. None of them reads this',
              f'  migration\'s ledger row. `prebuild-*` contain no text of this migration at all (they run against today).', '',
              '## Part B step 6: the dry-run database\'s known differences for `postcheck-final-4268`', '',
              'Written from `postcheck-final-s3a2`\'s dry-run read (scratchpad/4271/window-nas-pr2b, rows c08 and d07, "AS EXPECTED"):',
              'the final must report exactly these and nothing else:', '',
              '- cron job `cloud-blob-erase`: want active, got inactive (`23 * * * *`)',
              '- cron job `cloud-todo-purge`: want active, got inactive (`37 4 * * *`)',
              '- cron job `mcp-message-reads-prune`: want active, got inactive (`41 3 * * *`)',
              '- cron job `mcp-unused-client-prune`: want active, got inactive (`53 3 * * *`)',
              '- REPORT ONLY: table `submission_checklist_items` grants of the server role: want none, got',
              '  `DELETE,INSERT,MAINTAIN,REFERENCES,SELECT,TRIGGER,TRUNCATE,UPDATE`', '']
    return '\n'.join(lines)


OUTS[f'{REL}/README.md'] = readme()


def predictions():
    out = [f'# BACKLOG-4268 PR-1 predictions (written by gen.py before any send). BUILD {BUILD} TODAY_BUILD {TODAY_BUILD}',
           f'controls-fix: every unit PASS ({len(UNIT_NAMES)} units)',
           f'prebuild-fix: every unit PASS on today\'s functions ({len(TODAY_NAMES)} units: {TODAY_NAMES})',
           f'prebuild-guard: red {[f"GUARD_{k}" for k in KINDS]}']
    out += [f'controls-{k}: red includes {PRED[k]}' for k in ALL_MUTANTS]
    out += [f'c6-{v}: ' + ('S68_C6 clean applied' if v == 'clean' else f'refused naming {C6[v][2]}') for v in C6_VARIANTS]
    out += ['pc-clean: S68_PC pc-clean passed (the production post-check answers ok, incl. returns = record and the result row)']
    out += [f'{k}: the production post-check refuses with EXACTLY {v} (REPORT ONLY: none)' for k, v in PC_EXPECT.items()]
    out += [f'legacy: {json.dumps(LEGACY_WANT, sort_keys=True)}']
    out += [f'{k}: {json.dumps(v)}' for k, v in RB_WANT.items()] + [f'{k}: refused, text contains {v!r}' for k, v in RB_REFUSED.items() if k in RB_STAGES]
    out += ['dry-partb: every half answered; each s1 listed 1; each s2 listed 0 (solo); teardown users 0 captured 1 notices 0',
            'pair real: session 2 listed 0 and waited < 500 ms; session 1 not blocked',
            'pair outer: session 1 saw session 2 blocked; session 2 waited >= 900 ms and listed 0',
            'pair neither: session 2 waited >= 900 ms and listed 1 (the pair can fail)']
    return '\n'.join(out) + '\n'


OUTS[f'{REL}/PREDICTIONS.txt'] = predictions()


# ------------------------------------------------------------------------------------------------ selftest
# The dry-run database's REAL answers (P1 and part A, 2026-12-10; first line verbatim; no id, no address): each must read OK
# under its own stage and NOT OK under another stage.
REAL_68 = {
    'p01-r0': '{"message": "Failed to run sql query: ERROR:  P0001: S68_R0 {\\"bodies\\": {\\"ai_app_notice_done\\": \\"6d07ede92141851e588006d19bfc20c5\\", \\"ai_app_notice_claim\\": \\"3afa9732c3215251ec292b1cf67b70a2\\", \\"_security_notice_giveup\\": null, \\"_security_notice_backoff\\": null, \\"cloud_account_notice_done\\": null, \\"cloud_account_notice_claim\\": null, \\"security_notice_gave_up_ack\\": null, \\"security_notice_gave_up_list\\": null, \\"cloud_computer_move_notice_done\\": \\"b4b115cf7f04d19977baf0b5a622032a\\", \\"cloud_computer_move_notice_claim\\": \\"7e53fdbc192927ebfffc815cb37c1bc4\\"}, \\"ledger\\": null, \\"columns\\": [], \\"fixture_users\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 14 at RAISE\\n"}',
    'p02-prebuild-fix': '{"message": "Failed to run sql query: ERROR:  P0001: S68_PREBUILD {\\"mode\\": \\"fix\\", \\"build\\": \\"3cee8637fe9c92254733ef30b3b5a3bf\\", \\"units\\": {\\"GUARD_move\\": \\"PASS\\", \\"WRITER_move\\": \\"PASS\\", \\"GUARD_account\\": \\"PASS\\", \\"GUARD_connect\\": \\"PASS\\", \\"WRITER_account\\": \\"PASS\\", \\"WRITER_connect\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 88 at RAISE\\n"}',
    'p03-prebuild-guard': '{"message": "Failed to run sql query: ERROR:  P0001: S68_PREBUILD {\\"mode\\": \\"guard\\", \\"build\\": \\"3cee8637fe9c92254733ef30b3b5a3bf\\", \\"units\\": {\\"GUARD_move\\": \\"FAIL: {\\\\\\"d0\\\\\\": \\\\\\"true\\\\\\", \\\\\\"d1\\\\\\": \\\\\\"false\\\\\\", \\\\\\"s0\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"sent\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 1, \\\\\\"next_min\\\\\\": null, \\\\\\"first_min_ago\\\\\\": null, \\\\\\"gave_up_min_ago\\\\\\": null}, \\\\\\"s1\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"sent\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 1, \\\\\\"next_min\\\\\\": null, \\\\\\"first_min_ago\\\\\\": null, \\\\\\"gave_up_min_ago\\\\\\": null}}\\", \\"WRITER_move\\": \\"PASS\\", \\"GUARD_account\\": \\"FAIL: {\\\\\\"d0\\\\\\": \\\\\\"true\\\\\\", \\\\\\"d1\\\\\\": \\\\\\"false\\\\\\", \\\\\\"s0\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"sent\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 1, \\\\\\"next_min\\\\\\": null, \\\\\\"first_min_ago\\\\\\": null, \\\\\\"gave_up_min_ago\\\\\\": null}, \\\\\\"s1\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"sent\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 1, \\\\\\"next_min\\\\\\": null, \\\\\\"first_min_ago\\\\\\": null, \\\\\\"gave_up_min_ago\\\\\\": null}}\\", \\"GUARD_connect\\": \\"FAIL: {\\\\\\"d0\\\\\\": \\\\\\"true\\\\\\", \\\\\\"d1\\\\\\": \\\\\\"false\\\\\\", \\\\\\"s0\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"sent\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 1, \\\\\\"next_min\\\\\\": null, \\\\\\"first_min_ago\\\\\\": null, \\\\\\"gave_up_min_ago\\\\\\": null}, \\\\\\"s1\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"sent\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 1, \\\\\\"next_min\\\\\\": null, \\\\\\"first_min_ago\\\\\\": null, \\\\\\"gave_up_min_ago\\\\\\": null}}\\", \\"WRITER_account\\": \\"PASS\\", \\"WRITER_connect\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 88 at RAISE\\n"}',
    'a02-c6-clean': '{"message": "Failed to run sql query: ERROR:  P0001: S68_C6 clean applied\\nCONTEXT:  PL/pgSQL function inline_code_block line 1 at RAISE\\n"}',
    'a04-c6-backoff_public': '{"message": "Failed to run sql query: ERROR:  P0001: POST-CHECK 20261210100000 FAILED: {\\"_security_notice_backoff execute anon\\",\\"_security_notice_backoff execute authenticated\\",\\"_security_notice_backoff execute public\\",\\"_security_notice_backoff execute service_role\\"}\\nCONTEXT:  PL/pgSQL function inline_code_block line 73 at RAISE\\n"}',
    'a11-controls-fix': '{"message": "Failed to run sql query: ERROR:  P0001: S68_CONTROLS {\\"mode\\": \\"fix\\", \\"build\\": \\"832ee3cd837bcae306b0b55028e06142\\", \\"units\\": {\\"CALLER\\": \\"PASS\\", \\"POLICY\\": \\"PASS\\", \\"ACKSCOPE\\": \\"PASS\\", \\"CAP_move\\": \\"PASS\\", \\"KEEP_move\\": \\"PASS\\", \\"KEYS_move\\": \\"PASS\\", \\"GUARD_move\\": \\"PASS\\", \\"LIST_SHAPE\\": \\"PASS\\", \\"REARM_move\\": \\"PASS\\", \\"SCHED_move\\": \\"PASS\\", \\"CAP_account\\": \\"PASS\\", \\"CAP_connect\\": \\"PASS\\", \\"JITTER_move\\": \\"PASS\\", \\"WRITER_move\\": \\"PASS\\", \\"HORIZON_move\\": \\"PASS\\", \\"KEEP_account\\": \\"PASS\\", \\"KEEP_connect\\": \\"PASS\\", \\"KEYS_account\\": \\"PASS\\", \\"KEYS_connect\\": \\"PASS\\", \\"NORESET_move\\": \\"PASS\\", \\"NOSTALE_move\\": \\"PASS\\", \\"REALERT_move\\": \\"PASS\\", \\"GUARD_account\\": \\"PASS\\", \\"GUARD_connect\\": \\"PASS\\", \\"REARM_account\\": \\"PASS\\", \\"REARM_connect\\": \\"PASS\\", \\"SCHED_account\\": \\"PASS\\", \\"SCHED_connect\\": \\"PASS\\", \\"JITTER_account\\": \\"PASS\\", \\"JITTER_connect\\": \\"PASS\\", \\"WRITER_account\\": \\"PASS\\", \\"WRITER_connect\\": \\"PASS\\", \\"HORIZON_account\\": \\"PASS\\", \\"HORIZON_connect\\": \\"PASS\\", \\"NORESET_account\\": \\"PASS\\", \\"NORESET_connect\\": \\"PASS\\", \\"NOSTALE_account\\": \\"PASS\\", \\"NOSTALE_connect\\": \\"PASS\\", \\"REALERT_account\\": \\"PASS\\", \\"REALERT_connect\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 690 at RAISE\\n"}',
    'a13-controls-cap_connect': '{"message": "Failed to run sql query: ERROR:  P0001: S68_CONTROLS {\\"mode\\": \\"cap_connect\\", \\"build\\": \\"832ee3cd837bcae306b0b55028e06142\\", \\"units\\": {\\"CALLER\\": \\"PASS\\", \\"POLICY\\": \\"PASS\\", \\"ACKSCOPE\\": \\"PASS\\", \\"CAP_move\\": \\"PASS\\", \\"KEEP_move\\": \\"PASS\\", \\"KEYS_move\\": \\"PASS\\", \\"GUARD_move\\": \\"PASS\\", \\"LIST_SHAPE\\": \\"PASS\\", \\"REARM_move\\": \\"PASS\\", \\"SCHED_move\\": \\"PASS\\", \\"CAP_account\\": \\"PASS\\", \\"CAP_connect\\": \\"FAIL: {\\\\\\"s5\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"due\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 5, \\\\\\"next_min\\\\\\": -0.02, \\\\\\"first_min_ago\\\\\\": 60.00, \\\\\\"gave_up_min_ago\\\\\\": null}, \\\\\\"s6\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"due\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 6, \\\\\\"next_min\\\\\\": -0.02, \\\\\\"first_min_ago\\\\\\": 60.00, \\\\\\"gave_up_min_ago\\\\\\": null}, \\\\\\"s7\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"due\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 7, \\\\\\"next_min\\\\\\": -0.02, \\\\\\"first_min_ago\\\\\\": 60.00, \\\\\\"gave_up_min_ago\\\\\\": null}}\\", \\"JITTER_move\\": \\"PASS\\", \\"WRITER_move\\": \\"PASS\\", \\"HORIZON_move\\": \\"PASS\\", \\"KEEP_account\\": \\"PASS\\", \\"KEEP_connect\\": \\"PASS\\", \\"KEYS_account\\": \\"PASS\\", \\"KEYS_connect\\": \\"PASS\\", \\"NORESET_move\\": \\"PASS\\", \\"NOSTALE_move\\": \\"PASS\\", \\"REALERT_move\\": \\"PASS\\", \\"GUARD_account\\": \\"PASS\\", \\"GUARD_connect\\": \\"PASS\\", \\"REARM_account\\": \\"PASS\\", \\"REARM_connect\\": \\"PASS\\", \\"SCHED_account\\": \\"PASS\\", \\"SCHED_connect\\": \\"FAIL: {\\\\\\"s\\\\\\": {\\\\\\"err\\\\\\": \\\\\\"send_failed\\\\\\", \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"due\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 5, \\\\\\"next_min\\\\\\": 0.00, \\\\\\"first_min_ago\\\\\\": 65.00, \\\\\\"gave_up_min_ago\\\\\\": null}, \\\\\\"got\\\\\\": [5, 5, 10, 15, 30, 0, 0]}\\", \\"JITTER_account\\": \\"PASS\\", \\"JITTER_connect\\": \\"PASS\\", \\"WRITER_account\\": \\"PASS\\", \\"WRITER_connect\\": \\"PASS\\", \\"HORIZON_account\\": \\"PASS\\", \\"HORIZON_connect\\": \\"FAIL: {\\\\\\"h1\\\\\\": {\\\\\\"err\\\\\\": \\\\\\"attempts\\\\\\", \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"failed\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 8, \\\\\\"next_min\\\\\\": -0.02, \\\\\\"first_min_ago\\\\\\": 1440.02, \\\\\\"gave_up_min_ago\\\\\\": null}, \\\\\\"h2\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"due\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 8, \\\\\\"next_min\\\\\\": -0.02, \\\\\\"first_min_ago\\\\\\": 1439.00, \\\\\\"gave_up_min_ago\\\\\\": null}, \\\\\\"h3\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": true, \\\\\\"status\\\\\\": \\\\\\"due\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 2, \\\\\\"next_min\\\\\\": 5.00, \\\\\\"first_min_ago\\\\\\": 1500.00, \\\\\\"gave_up_min_ago\\\\\\": null}, \\\\\\"h4\\\\\\": {\\\\\\"err\\\\\\": null, \\\\\\"tried\\\\\\": false, \\\\\\"exists\\\\\\": true, \\\\\\"leased\\\\\\": false, \\\\\\"status\\\\\\": \\\\\\"due\\\\\\", \\\\\\"alerted\\\\\\": false, \\\\\\"attempts\\\\\\": 7, \\\\\\"next_min\\\\\\": -0.02, \\\\\\"first_min_ago\\\\\\": 1500.00, \\\\\\"gave_up_min_ago\\\\\\": null}}\\", \\"NORESET_account\\": \\"PASS\\", \\"NORESET_connect\\": \\"PASS\\", \\"NOSTALE_account\\": \\"PASS\\", \\"NOSTALE_connect\\": \\"PASS\\", \\"REALERT_account\\": \\"PASS\\", \\"REALERT_connect\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 690 at RAISE\\n"}',
    'a50-controls-list_alerted': '{"message": "Failed to run sql query: ERROR:  P0001: S68_CONTROLS {\\"mode\\": \\"list_alerted\\", \\"build\\": \\"832ee3cd837bcae306b0b55028e06142\\", \\"units\\": {\\"CALLER\\": \\"PASS\\", \\"POLICY\\": \\"PASS\\", \\"ACKSCOPE\\": \\"FAIL: {\\\\\\"n\\\\\\": \\\\\\"3\\\\\\", \\\\\\"x\\\\\\": {\\\\\\"F\\\\\\": true, \\\\\\"Amove\\\\\\": true, \\\\\\"Smove\\\\\\": false, \\\\\\"Aaccount\\\\\\": true, \\\\\\"Aconnect\\\\\\": true, \\\\\\"Saccount\\\\\\": false, \\\\\\"Sconnect\\\\\\": false}, \\\\\\"big\\\\\\": \\\\\\"ERR 22023 security_notice_gave_up_ack: between 0 and 500 ids\\\\\\", \\\\\\"nul\\\\\\": \\\\\\"ERR 22023 security_notice_gave_up_ack: between 0 and 500 ids\\\\\\"}\\", \\"CAP_move\\": \\"PASS\\", \\"KEEP_move\\": \\"PASS\\", \\"KEYS_move\\": \\"PASS\\", \\"GUARD_move\\": \\"PASS\\", \\"LIST_SHAPE\\": \\"PASS\\", \\"REARM_move\\": \\"PASS\\", \\"SCHED_move\\": \\"PASS\\", \\"CAP_account\\": \\"PASS\\", \\"CAP_connect\\": \\"PASS\\", \\"JITTER_move\\": \\"PASS\\", \\"WRITER_move\\": \\"PASS\\", \\"HORIZON_move\\": \\"PASS\\", \\"KEEP_account\\": \\"PASS\\", \\"KEEP_connect\\": \\"PASS\\", \\"KEYS_account\\": \\"PASS\\", \\"KEYS_connect\\": \\"PASS\\", \\"NORESET_move\\": \\"PASS\\", \\"NOSTALE_move\\": \\"PASS\\", \\"REALERT_move\\": \\"PASS\\", \\"GUARD_account\\": \\"PASS\\", \\"GUARD_connect\\": \\"PASS\\", \\"REARM_account\\": \\"PASS\\", \\"REARM_connect\\": \\"PASS\\", \\"SCHED_account\\": \\"PASS\\", \\"SCHED_connect\\": \\"PASS\\", \\"JITTER_account\\": \\"PASS\\", \\"JITTER_connect\\": \\"PASS\\", \\"WRITER_account\\": \\"PASS\\", \\"WRITER_connect\\": \\"PASS\\", \\"HORIZON_account\\": \\"PASS\\", \\"HORIZON_connect\\": \\"PASS\\", \\"NORESET_account\\": \\"PASS\\", \\"NORESET_connect\\": \\"PASS\\", \\"NOSTALE_account\\": \\"PASS\\", \\"NOSTALE_connect\\": \\"PASS\\", \\"REALERT_account\\": \\"PASS\\", \\"REALERT_connect\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 690 at RAISE\\n"}',
    'a53-controls-list_grant_anon': '{"message": "Failed to run sql query: ERROR:  P0001: S68_CONTROLS {\\"mode\\": \\"list_grant_anon\\", \\"build\\": \\"832ee3cd837bcae306b0b55028e06142\\", \\"units\\": {\\"CALLER\\": \\"FAIL: {\\\\\\"ai_app_notice_claim body\\\\\\": true, \\\\\\"ai_app_notice_claim grant\\\\\\": true, \\\\\\"cloud_account_notice_claim body\\\\\\": true, \\\\\\"cloud_account_notice_claim grant\\\\\\": true, \\\\\\"security_notice_gave_up_ack body\\\\\\": true, \\\\\\"security_notice_gave_up_ack grant\\\\\\": true, \\\\\\"security_notice_gave_up_list body\\\\\\": true, \\\\\\"security_notice_gave_up_list grant\\\\\\": false, \\\\\\"cloud_computer_move_notice_claim body\\\\\\": true, \\\\\\"cloud_computer_move_notice_claim grant\\\\\\": true}\\", \\"POLICY\\": \\"PASS\\", \\"ACKSCOPE\\": \\"PASS\\", \\"CAP_move\\": \\"PASS\\", \\"KEEP_move\\": \\"PASS\\", \\"KEYS_move\\": \\"PASS\\", \\"GUARD_move\\": \\"PASS\\", \\"LIST_SHAPE\\": \\"PASS\\", \\"REARM_move\\": \\"PASS\\", \\"SCHED_move\\": \\"PASS\\", \\"CAP_account\\": \\"PASS\\", \\"CAP_connect\\": \\"PASS\\", \\"JITTER_move\\": \\"PASS\\", \\"WRITER_move\\": \\"PASS\\", \\"HORIZON_move\\": \\"PASS\\", \\"KEEP_account\\": \\"PASS\\", \\"KEEP_connect\\": \\"PASS\\", \\"KEYS_account\\": \\"PASS\\", \\"KEYS_connect\\": \\"PASS\\", \\"NORESET_move\\": \\"PASS\\", \\"NOSTALE_move\\": \\"PASS\\", \\"REALERT_move\\": \\"PASS\\", \\"GUARD_account\\": \\"PASS\\", \\"GUARD_connect\\": \\"PASS\\", \\"REARM_account\\": \\"PASS\\", \\"REARM_connect\\": \\"PASS\\", \\"SCHED_account\\": \\"PASS\\", \\"SCHED_connect\\": \\"PASS\\", \\"JITTER_account\\": \\"PASS\\", \\"JITTER_connect\\": \\"PASS\\", \\"WRITER_account\\": \\"PASS\\", \\"WRITER_connect\\": \\"PASS\\", \\"HORIZON_account\\": \\"PASS\\", \\"HORIZON_connect\\": \\"PASS\\", \\"NORESET_account\\": \\"PASS\\", \\"NORESET_connect\\": \\"PASS\\", \\"NOSTALE_account\\": \\"PASS\\", \\"NOSTALE_connect\\": \\"PASS\\", \\"REALERT_account\\": \\"PASS\\", \\"REALERT_connect\\": \\"PASS\\"}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 690 at RAISE\\n"}',
    'a54-legacy': '{"message": "Failed to run sql query: ERROR:  P0001: S68_LEGACY {\\"AD\\": [\\"due\\", 1], \\"LD\\": [\\"due\\", 4, true], \\"LQ\\": [\\"queued\\", 1, true], \\"MD\\": [\\"due\\", 3], \\"LF_listed\\": true, \\"claims_ok\\": true, \\"LF_gave_up\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 20 at RAISE\\n"}',
    'a56-rollback': '{"message": "Failed to run sql query: ERROR:  P0001: S68_ROLLBACK {\\"v3a\\": true, \\"v3b\\": true, \\"list\\": false, \\"ledger\\": [\\"20261209100000\\", \\"20261209110000\\"], \\"claims_old\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\\n"}',
    'a60-rollback-v4a': '{"message": "Failed to run sql query: ERROR:  P0001: ROLLBACK 20261210100000 REFUSED, nothing changed: 20261210110000 is applied: roll it back first\\nCONTEXT:  PL/pgSQL function inline_code_block line 24 at RAISE\\n"}',
    'a62-dry-partb': '{"message": "Failed to run sql query: ERROR:  P0001: S68_DRY {\\"halves\\": {\\"ts-real-s1\\": \\"returned {\\\\\\"pair\\\\\\": \\\\\\"real\\\\\\", \\\\\\"listed\\\\\\": 1, \\\\\\"held_ms\\\\\\": 2, \\\\\\"seen_blocked\\\\\\": false}\\", \\"ts-real-s2\\": \\"P0001 S68_TS_S2 {\\\\\\"pair\\\\\\": \\\\\\"real\\\\\\", \\\\\\"listed\\\\\\": 0, \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 1, \\\\\\"saw_session1\\\\\\": false}\\", \\"ts-outer-s1\\": \\"returned {\\\\\\"pair\\\\\\": \\\\\\"outer\\\\\\", \\\\\\"listed\\\\\\": 1, \\\\\\"held_ms\\\\\\": 1, \\\\\\"seen_blocked\\\\\\": false}\\", \\"ts-outer-s2\\": \\"P0001 S68_TS_S2 {\\\\\\"pair\\\\\\": \\\\\\"outer\\\\\\", \\\\\\"listed\\\\\\": 0, \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 2, \\\\\\"saw_session1\\\\\\": false}\\", \\"ts-neither-s1\\": \\"returned {\\\\\\"pair\\\\\\": \\\\\\"neither\\\\\\", \\\\\\"listed\\\\\\": 1, \\\\\\"held_ms\\\\\\": 1, \\\\\\"seen_blocked\\\\\\": false}\\", \\"ts-neither-s2\\": \\"P0001 S68_TS_S2 {\\\\\\"pair\\\\\\": \\\\\\"neither\\\\\\", \\\\\\"listed\\\\\\": 0, \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 2, \\\\\\"saw_session1\\\\\\": false}\\"}, \\"teardown\\": \\"S68_TS_TEARDOWN {\\\\\\"users\\\\\\": 0, \\\\\\"notices\\\\\\": 0, \\\\\\"captured\\\\\\": 1}\\"}\\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\\n"}',
    'a55-pc-clean': '{"message": "Failed to run sql query: ERROR:  22P02: invalid input syntax for type integer: \\"POSTCHECK 20261210100000 FAILED: function _security_notice_giveup() returns: want table (give_up_after interval, give_up_min_claims integer), got record || REPORT ONLY: none\\"\\n"}',
    'a57-rollback-order': '{"message": "Failed to run sql query: ERROR:  P0001: S68_ROLLBACK {\\"v3a\\": false, \\"v3b\\": false, \\"list\\": false, \\"ledger\\": null, \\"claims_old\\": false}\\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\\n"}',
    'o02-pc-clean': '{"message": "Failed to run sql query: ERROR:  P0001: S68_PC pc-clean passed\\nCONTEXT:  PL/pgSQL function inline_code_block line 1 at RAISE\\n"}',
    'o03-pc-giveup_cols': '{"message": "Failed to run sql query: ERROR:  22P02: invalid input syntax for type integer: \\"POSTCHECK 20261210100000 FAILED: function _security_notice_giveup() result: want TABLE(give_up_after interval, give_up_min_claims integer), got TABLE(give_up_after interval, give_up_claims integer) || REPORT ONLY: none\\"\\n"}',
    'o04-pc-giveup_type': '{"message": "Failed to run sql query: ERROR:  22P02: invalid input syntax for type integer: \\"POSTCHECK 20261210100000 FAILED: function _security_notice_giveup() md5: want a3e4486e55c4dadf3fba2ef37c41a259, got 532b22ca0799de1e3e4ca49280a5480b | function _security_notice_giveup() result: want TABLE(give_up_after interval, give_up_min_claims integer), got TABLE(give_up_after interval, give_up_min_claims bigint) || REPORT ONLY: none\\"\\n"}',
    'o05-rollback': '{"message": "Failed to run sql query: ERROR:  P0001: S68_ROLLBACK {\\"v3a\\": true, \\"v3b\\": true, \\"list\\": false, \\"ledger\\": [\\"20261209100000\\", \\"20261209110000\\"], \\"account_claim\\": \\"33a50469afc6e47d787b85e172db87aa\\", \\"claims_old_cm\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\\n"}',
    'o06-rollback-order': '{"message": "Failed to run sql query: ERROR:  P0001: S68_ROLLBACK {\\"v3a\\": false, \\"v3b\\": false, \\"list\\": false, \\"ledger\\": null, \\"account_claim\\": null, \\"claims_old_cm\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\\n"}',
    'b05-r0': '{"message": "Failed to run sql query: ERROR:  P0001: S68_R0 {\\"bodies\\": {\\"ai_app_notice_done\\": \\"6d07ede92141851e588006d19bfc20c5\\", \\"ai_app_notice_claim\\": \\"4fbeead18575fcfe0f9cf116f469ed85\\", \\"_security_notice_giveup\\": \\"a3e4486e55c4dadf3fba2ef37c41a259\\", \\"_security_notice_backoff\\": \\"58e1777e6bb811f60172633679fc96e7\\", \\"cloud_account_notice_done\\": \\"926c4e6f0307e4d8e2f9f1dfee5b489e\\", \\"cloud_account_notice_claim\\": \\"84f066c4b50182107da2be45fa052c02\\", \\"security_notice_gave_up_ack\\": \\"bdcb071e93c0619e08056fa769a03311\\", \\"security_notice_gave_up_list\\": \\"e0649ee1b6ffdef1e9bbe4d13926928f\\", \\"cloud_computer_move_notice_done\\": \\"b4b115cf7f04d19977baf0b5a622032a\\", \\"cloud_computer_move_notice_claim\\": \\"e6761eca722ef24bf58a0b8e2ae0c479\\"}, \\"ledger\\": [\\"20261209100000\\", \\"20261209110000\\", \\"20261210100000\\"], \\"columns\\": [\\"ai_app_connect_notices.alert_tried_at\\", \\"ai_app_connect_notices.alerted_at\\", \\"ai_app_connect_notices.first_attempt_at\\", \\"ai_app_connect_notices.gave_up_at\\", \\"ai_app_connect_notices.next_attempt_at\\", \\"cloud_account_notices.alert_tried_at\\", \\"cloud_account_notices.alerted_at\\", \\"cloud_account_notices.first_attempt_at\\", \\"cloud_account_notices.gave_up_at\\", \\"cloud_account_notices.next_attempt_at\\", \\"cloud_computer_move_notices.alert_tried_at\\", \\"cloud_computer_move_notices.alerted_at\\", \\"cloud_computer_move_notices.first_attempt_at\\", \\"cloud_computer_move_notices.gave_up_at\\", \\"cloud_computer_move_notices.next_attempt_at\\"], \\"fixture_users\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 14 at RAISE\\n"}',
    'b08-ts-setup': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "DO"}, {"line": "S68_TS_SETUP done"}]',
    'b10-ts-reset': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "UPDATE 1"}, {"line": "S68_TS_RESET 1"}]',
    'b14-ts-teardown': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "SELECT 1"}, {"line": "DELETE 1"}, {"line": "S68_TS_TEARDOWN {\\"users\\": 0, \\"notices\\": 0, \\"captured\\": 1}"}]',
    'b09-real-s1': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "S68_TS_C1 {\\"pair\\": \\"real\\", \\"listed\\": 1, \\"held_ms\\": 3018, \\"seen_blocked\\": false}"}]',
    'b09-real-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S68_TS_S2 {\\"pair\\": \\"real\\", \\"listed\\": 0, \\"answer_ok\\": true, \\"waited_ms\\": 3, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}',
    'b11-outer-s1': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "S68_TS_C1 {\\"pair\\": \\"outer\\", \\"listed\\": 1, \\"held_ms\\": 1054, \\"seen_blocked\\": true}"}]',
    'b11-outer-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S68_TS_S2 {\\"pair\\": \\"outer\\", \\"listed\\": 0, \\"answer_ok\\": true, \\"waited_ms\\": 1025, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 74 at RAISE\\n"}',
    'b13-neither-s1': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "S68_TS_C1 {\\"pair\\": \\"neither\\", \\"listed\\": 1, \\"held_ms\\": 1053, \\"seen_blocked\\": true}"}]',
    'b13-neither-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S68_TS_S2 {\\"pair\\": \\"neither\\", \\"listed\\": 1, \\"answer_ok\\": true, \\"waited_ms\\": 1019, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 65 at RAISE\\n"}',
}
REAL_68_READS = [('p01-r0', 'r0', None), ('p02-prebuild-fix', 'prebuild-fix', None), ('p03-prebuild-guard', 'prebuild-guard', 'p02-prebuild-fix'), ('a02-c6-clean', 'c6-clean', None), ('a04-c6-backoff_public', 'c6-backoff_public', None), ('a11-controls-fix', 'controls-fix', None), ('a13-controls-cap_connect', 'controls-cap_connect', 'a11-controls-fix'), ('a50-controls-list_alerted', 'controls-list_alerted', 'a11-controls-fix'), ('a53-controls-list_grant_anon', 'controls-list_grant_anon', 'a11-controls-fix'), ('a54-legacy', 'legacy', None), ('a60-rollback-v4a', 'rollback-v4a', None), ('a62-dry-partb', 'dry-partb', None), ('o02-pc-clean', 'pc-clean', None), ('o03-pc-giveup_cols', 'pc-giveup_cols', None), ('o04-pc-giveup_type', 'pc-giveup_type', None), ('o05-rollback', 'rollback', None), ('o06-rollback-order', 'rollback-order', None), ('b05-r0', 'r0', None), ('b08-ts-setup', 'ts-setup', None), ('b10-ts-reset', 'ts-reset', None), ('b14-ts-teardown', 'ts-teardown', None)]
REAL_68_PAIRS = [('real', 'b09-real'), ('outer', 'b11-outer'), ('neither', 'b13-neither')]
# answers made VOID by the kit fix and the split rollback read (review pr3719): each must now read NOT OK
REAL_68_OLD = [('a55-pc-clean', 'pc-clean'), ('a55-pc-clean', 'pc-giveup_cols'), ('a55-pc-clean', 'pc-giveup_type'),
               ('a56-rollback', 'rollback'), ('a57-rollback-order', 'rollback-order'), ('a57-rollback-order', 'rollback')]
def selftest(green_ok=False):
    tmpl = A.REAL_S3A['f01-controls-fix'].splitlines()[0]
    msg = json.loads(tmpl)['message']
    pre_, rest = msg.split('P0001: ', 1)
    ctx = rest[rest.index('\nCONTEXT:'):] if '\nCONTEXT:' in rest else ''
    env = lambda text, st_='P0001': json.dumps({'message': pre_ + st_ + ': ' + text + ctx}) + '\n'
    succ = lambda last: json.dumps([{'line': 'SET'}, {'line': last}]) + '\n'
    ctl = lambda tag, mode, build, units: env(f'{tag} ' + json.dumps({'mode': mode, 'build': build, 'units': units}))
    allp = {u: 'PASS' for u in UNIT_NAMES}
    todayp = {u: 'PASS' for u in TODAY_NAMES}
    fix = ctl('S68_CONTROLS', 'fix', BUILD, allp)
    pfix = ctl('S68_PREBUILD', 'fix', TODAY_BUILD, todayp)
    cases = [
        ('fix all PASS', report(fix, 'controls-fix')[0], True),
        ('fix one red', report(ctl('S68_CONTROLS', 'fix', BUILD, {**allp, UNIT_NAMES[0]: 'FAIL: x'}), 'controls-fix')[0], False),
        ('fix other generation', report(ctl('S68_CONTROLS', 'fix', 'x', allp), 'controls-fix')[0], False),
        ('fix unit missing', report(ctl('S68_CONTROLS', 'fix', BUILD, {u: 'PASS' for u in UNIT_NAMES[1:]}), 'controls-fix')[0], False),
        ('a committed answer', report(succ('ok'), 'controls-fix')[0], False),
        ('prebuild fix', report(pfix, 'prebuild-fix')[0], True),
        ('prebuild guard caught', report(ctl('S68_PREBUILD', 'guard', TODAY_BUILD, {**todayp, **{f'GUARD_{k}': 'FAIL: x' for k in KINDS}}), 'prebuild-guard', pfix)[0], True),
        ('prebuild guard not caught', report(ctl('S68_PREBUILD', 'guard', TODAY_BUILD, todayp), 'prebuild-guard', pfix)[0], False),
        ('setup ok', report(succ('S68_TS_SETUP done'), 'ts-setup')[0], True),
        ('setup refused', report(env('S68_TS_REFUSED x'), 'ts-setup')[0], False),
        ('reset ok', report(succ('S68_TS_RESET 1'), 'ts-reset')[0], True),
        ('teardown ok', report(succ('S68_TS_TEARDOWN {"users": 0, "captured": 1, "notices": 0}'), 'ts-teardown')[0], True),
        ('teardown left a user', report(succ('S68_TS_TEARDOWN {"users": 1, "captured": 1, "notices": 0}'), 'ts-teardown')[0], False),
        ('teardown found no owner', report(succ('S68_TS_TEARDOWN {"users": 0, "captured": 0, "notices": 0}'), 'ts-teardown')[0], False),
        ('legacy ok', report(env('S68_LEGACY ' + json.dumps(LEGACY_WANT)), 'legacy')[0], True),
        ('legacy stale skip kept', report(env('S68_LEGACY ' + json.dumps({**LEGACY_WANT, 'LD': ['skipped', 3, False]})), 'legacy')[0], False),
        ('c6 clean', report(env('S68_C6 clean applied'), 'c6-clean')[0], True),
        ('c6 clean but refused', report(env(f'POST-CHECK {V} FAILED: x'), 'c6-clean')[0], False),
        ('c6 variant refused right', report(env(f'POST-CHECK {V} FAILED: {{"{C6["backoff_public"][2]}"}}'), 'c6-backoff_public')[0], True),
        ('c6 variant applied', report(env('S68_C6 clean applied'), 'c6-backoff_public')[0], False),
        ('c6 refused for another reason', report(env(f'POST-CHECK {V} FAILED: {{"x"}}'), 'c6-backoff_public')[0], False),
        ('rollback ok', report(env('S68_ROLLBACK ' + json.dumps(RB_WANT['rollback'])), 'rollback')[0], True),
        ('rollback left list', report(env('S68_ROLLBACK ' + json.dumps({**RB_WANT['rollback'], 'list': True})), 'rollback')[0], False),
        ('rollback-v4a refused', report(env(RB_REFUSED['rollback-v4a']), 'rollback-v4a')[0], True),
        ('rollback-v4a not refused', report(env('S68_ROLLBACK_NOT_REFUSED the rollback above was not refused (rolled back here)'), 'rollback-v4a')[0], False),
        ('rollback-alone refused', report(env(RB_REFUSED['rollback-alone'] + ',"x"}'), 'rollback-alone')[0], True),
        ('rollback-alone 42703', report(env('column "alerted_at" does not exist', '42703'), 'rollback-alone')[0], False),
        ('r0 before', report(env('S68_R0 ' + json.dumps({'bodies': {**{KIND[k]['claim']: OLD_CLAIM_MD5[k] for k in ALL_KINDS},
                                                                     **{KIND[k]['done']: OLD_DONE_MD5[k] for k in ALL_KINDS}},
                                                          'ledger': None, 'columns': [], 'fixture_users': 0})), 'r0')[0], True),
        ('r0 mixed', report(env('S68_R0 ' + json.dumps({'bodies': {KIND['connect']['claim']: BODY_MD5[KIND['connect']['claim']]},
                                                         'ledger': None, 'columns': [], 'fixture_users': 0})), 'r0')[0], False),
        ('pc-clean', report(env('S68_PC pc-clean passed'), 'pc-clean')[0], True),
        ('pc-clean refused', report(env(f'invalid input syntax for type integer: "POSTCHECK {V} FAILED: x"', '22P02'), 'pc-clean')[0], False),
    ]
    for k in ALL_MUTANTS:
        caught = {**allp, **{u: 'FAIL: x' for u in PRED[k]}}
        cases.append((f'mutant {k} caught', report(ctl('S68_CONTROLS', k, BUILD, caught), f'controls-{k}', fix)[0], True))
        cases.append((f'mutant {k} not caught', report(ctl('S68_CONTROLS', k, BUILD, allp), f'controls-{k}', fix)[0], False))
    cases.append(('mutant read without fix', report(ctl('S68_CONTROLS', 'tried_write', BUILD, allp), 'controls-tried_write')[0], False))
    s1 = lambda p, listed=1, blocked=False: succ('S68_TS_C1 ' + json.dumps({'pair': p, 'listed': listed, 'seen_blocked': blocked, 'held_ms': 3000}))
    s2 = lambda p, w, listed: env('S68_TS_S2 ' + json.dumps({'pair': p, 'saw_session1': True, 'waited_ms': w, 'listed': listed, 'answer_ok': True}))
    cases += [('pair real ok', cpair('real', s1('real'), s2('real', 5, 0))[0], True),
              ('pair real double', cpair('real', s1('real'), s2('real', 5, 1))[0], False),
              ('pair real waited', cpair('real', s1('real'), s2('real', 1000, 0))[0], False),
              ('pair outer ok', cpair('outer', s1('outer', blocked=True), s2('outer', 1050, 0))[0], True),
              ('pair outer double', cpair('outer', s1('outer', blocked=True), s2('outer', 1050, 1))[0], False),
              ('pair neither proven', cpair('neither', s1('neither', blocked=True), s2('neither', 1050, 1))[0], True),
              ('pair neither vacuous', cpair('neither', s1('neither', blocked=True), s2('neither', 1050, 0))[0], False),
              ('pair answers swapped', cpair('real', s1('outer'), s2('real', 5, 0))[0], False),
              ('pair s1 not committed', cpair('real', env('S68_TS_REFUSED x'), s2('real', 5, 0))[0], False)]
    halves = {}
    for n_ in DRY_HALVES:
        p = n_[3:-3]
        halves[n_] = ('returned ' + json.dumps({'pair': p, 'listed': 1, 'seen_blocked': False, 'held_ms': 0}) if n_.endswith('-s1')
                      else 'P0001 S68_TS_S2 ' + json.dumps({'pair': p, 'saw_session1': False, 'waited_ms': 3, 'listed': 0, 'answer_ok': True}))
    td = 'S68_TS_TEARDOWN {"users": 0, "captured": 1, "notices": 0}'
    cases += [('dry ok', report(env('S68_DRY ' + json.dumps({'halves': halves, 'teardown': td})), 'dry-partb')[0], True),
              ('dry half missing', report(env('S68_DRY ' + json.dumps({'halves': dict(list(halves.items())[1:]), 'teardown': td})), 'dry-partb')[0], False),
              ('dry teardown left', report(env('S68_DRY ' + json.dumps({'halves': halves, 'teardown': td.replace('"users": 0', '"users": 1')})), 'dry-partb')[0], False)]
    # static rules: each planted negative must be found
    plant = dict(OUTS)
    k0 = f'{REL}/harness-4268-controls-fix.sql'
    static_cases = [
        ('brace token', {k0: plant[k0].replace("'S68_CONTROLS %'", "'S68_CONTROLS %' {OK}", 1)}),
        ('brace token in a literal', {k0: plant[k0].replace("'S68_CONTROLS %'", "'S68_CONTROLS {E} %'", 1)}),
        ('undefined helper', {k0: plant[k0] + 'SELECT pg_temp.nothere();\n'}),
        ('address', {k0: plant[k0] + '-- x\nSELECT \'a@example.com\';\n'}),
        ('r0 names a new column', {f'{REL}/harness-4268-r0.sql': plant[f'{REL}/harness-4268-r0.sql'] + 'SELECT gave_up_at FROM x;\n'}),
        ('missing RAISE', {f'{REL}/harness-4268-legacy.sql': plant[f'{REL}/harness-4268-legacy.sql'].replace('S68_LEGACY', 'Z68_LEGACY')}),
        ('CONCURRENTLY in the migration', {MIG: plant[MIG].replace('SET LOCAL lock_timeout', 'CREATE INDEX CONCURRENTLY x ON y (z);\nSET LOCAL lock_timeout', 1)}),
        ('rollback names a column before it refuses', {f'{REL}/rollback-{V}.sql': plant[f'{REL}/rollback-{V}.sql'].replace(
            '  -- bodies first:', '  PERFORM 1 FROM public.ai_app_connect_notices n WHERE n.alerted_at IS NULL;\n  -- bodies first:', 1)}),
        ('guard missing', {k0: plant[k0].replace('TEST DATABASE ONLY', 'TEST DB')}),
        ('commit not declared', {f'{REL}/two-session/ts-setup.sql': plant[f'{REL}/two-session/ts-setup.sql'].replace('ONE call that COMMITS', 'ONE call')}),
        ('prebuild names a new function', {f'{REL}/harness-4268-prebuild-fix.sql': plant[f'{REL}/harness-4268-prebuild-fix.sql'] + 'SELECT public.security_notice_gave_up_list();\n'}),
    ]
    for name, over in static_cases:
        cases.append((f'static: {name}', bool(static_problems({**plant, **over})), True))
    cases.append(('static: clean tree', bool(static_problems(OUTS)), False))
    bad_shape = shape_problems('plant', STMT[KIND[KINDS[0]]['claim']], [("AND x.attempts >= v_min   /*GIVEUP:count*/", 'x.attempts', 1)])
    cases.append(('mutant shape plant', bool(bad_shape), True))
    cases.append(('jsonb assign plant', bool(B.jsonb_assign_problems([A.unit('PLANT', 'a jsonb;', "      a := pg_temp.call_as(NULL, 'x', 'anon');\n", 'true', 'a')])), True))
    for k, stage, fixk in REAL_68_READS:
        raw, fx = REAL_68[k] + '\n', (REAL_68[fixk] + '\n' if fixk else None)
        cases.append((f'REAL {k} as {stage}', report(raw, stage, fx)[0], True))
        other = 'legacy' if stage != 'legacy' else 'r0'
        cases.append((f'REAL {k} as {other}', report(raw, other, fx)[0], False))
    for name, lab in REAL_68_PAIRS:
        s1r, s2r = REAL_68[f'{lab}-s1'] + '\n', REAL_68[f'{lab}-s2'] + '\n'
        cases.append((f'REAL pair {name}', cpair(name, s1r, s2r)[0], True))
        other = 'real' if name != 'real' else 'outer'
        cases.append((f'REAL pair {name} read as {other}', cpair(other, s1r, s2r)[0], False))
    for k, stage in REAL_68_OLD:
        cases.append((f'REAL (void) {k} as {stage}', report(REAL_68[k] + '\n', stage)[0], False))
    pce = lambda entries, rep='none': env(f'invalid input syntax for type integer: "POSTCHECK {V} FAILED: ' + ' | '.join(entries)
                                          + f' || REPORT ONLY: {rep}"', '22P02')
    for v, want in PC_EXPECT.items():
        cases.append((f'{v} exact', report(pce(want), v)[0], True))
        cases.append((f'{v} with one more entry', report(pce(want + ['function x() md5: want a, got b']), v)[0], False))
        cases.append((f'{v} with a report-only line', report(pce(want, 'table t grants x: want , got y'), v)[0], False))
        cases.append((f'{v} passed (post-check blind)', report(env(f'S68_PC {v} passed'), v)[0], False))
    cases.append(('pc-giveup_cols read with the type entries', report(pce(PC_EXPECT['pc-giveup_type']), 'pc-giveup_cols')[0], False))
    for k, w in RB_WANT.items():
        cases.append((f'{k} new read', report(env('S68_ROLLBACK ' + json.dumps(w)), k)[0], True))
    cases.append(('rollback read with the order want', report(env('S68_ROLLBACK ' + json.dumps(RB_WANT['rollback-order'])), 'rollback')[0], False))
    fails = [(n, got, want) for n, got, want in cases if got != want]
    if green_ok:
        fails.append(('control: --control-green-ok', None, None))
    for n, got, want in fails:
        print(f'SELFTEST FAIL {n}: got {got} want {want}')
    print(f'selftest: {len(cases)} cases, {len(fails)} failed')
    return 1 if fails else 0


# ------------------------------------------------------------------------------------------------ main
if __name__ == '__main__':
    cmd = sys.argv[1:]
    if cmd[:1] == ['bodies']:
        for n in FN:
            print(n, BODY_MD5[n])
        for k in MUTANTS:
            print('mutant', k, MUT_MD5[k])
        sys.exit(0)
    if cmd[:1] == ['predictions']:
        print(predictions(), end='')
        sys.exit(0)
    if cmd[:1] == ['check']:
        diff = [p for p, t in OUTS.items() if t is None or not os.path.exists(os.path.join(REPO, p)) or rd(p) != t]
        on_disk = set()
        for d in ('', 'two-session'):
            dd = os.path.join(HERE, d)
            if os.path.isdir(dd):
                on_disk |= {os.path.join(REL, d, f) if d else os.path.join(REL, f) for f in os.listdir(dd) if f.endswith('.sql')}
        extra = sorted(on_disk - set(OUTS))
        sp = static_problems(OUTS)
        ok = not diff and not extra and not sp
        print('check: OK' if ok else f'check: differ {diff} extra {extra} static {sp}')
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
    n = 0
    for p, t in OUTS.items():
        if t is None:
            print(f'not written (generate the production kit first): {p}')
            continue
        with open(os.path.join(REPO, p), 'w', encoding='utf-8') as fh:
            fh.write(t)
        n += 1
    print(f'wrote {n} files')
