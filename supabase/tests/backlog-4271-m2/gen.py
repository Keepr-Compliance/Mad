#!/usr/bin/env python3
"""BACKLOG-4272 (K2): the harness of migration 20261203110000 (message readers, M2). SCAFFOLD: every stage file has
its real guard, its bounds, its cut checks, its rolled-back call shape and its final RAISE; each unit of work is a
placeholder until its stage is built. The migration, its apply and rollback files, the post-check and the frame-v3
fixture are not written yet. The stage machinery is ../backlog-4271-common/stagekit.py (shared with the other step-1
folders); this file holds the folder's configuration, texts and entry points. Writes:

  harness-m2-<stage>.sql   one call per stage (fixtures, structure, controls-1..5, mutants-1..5, cap)
  catalog-facts.json       the planned ids, the stage of each, the estimates, md5s of every generated file
  README.md                the stage table (class, budget, locks), the derived C2 list and the call classes

  python3 gen.py              write the files
  python3 gen.py check        regenerate in memory; exit 1 if a written file differs, a stage rule or the partition is
                              red, or a call class differs from the README's
  python3 gen.py selftest     this folder's C2 cases (a declared tool call accepted, the same call undeclared red, a
                              'timeout' outcome read NOT OK), then the kit's selftest on this folder
  python3 gen.py selftest --control-green-ok   the selftest's own control: it must exit 1
  python3 gen.py report <out> <mode>          one call's output: last line OK / CUT / NOT OK (exit 0 / 2 / 1)
  python3 gen.py verdict <out>...             several outputs: every stage of each family given is present once
"""
import importlib.util as _ilu
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4271-m2'
VERSION = '20261203110000'


def _load(name, path):
    spec = _ilu.spec_from_file_location(name, path)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load('model4271m2', os.path.join(HERE, 'model.py'))
K = _load('stagekit4271m2', os.path.join(HERE, '..', 'backlog-4271-common', 'stagekit.py'))
call_shape = K.call_shape
UNIT_BODY = open(os.path.join(HERE, 'lib', 'unit-placeholder.sql'), encoding='utf-8').read()
FILE_PREFIX = 'harness-m2-'

# ================================================================================================ the migration (M2)
# gen.py is the only writer of the migration, its apply file and its rollback file.
import hashlib
import re

NAME = 'backlog_4271_message_readers'
# M2-8: False until the reviewer's read of the migration text is done; True removes the INCOMPLETE line from the
# migration and the apply file. `gen.py check --pr` fails while it is False or while the fixture is pending.
READY_FOR_PR = True
INCOMPLETE_LINE = '-- INCOMPLETE - NOT TO BE APPLIED anywhere until it has been reviewed.\n'
MIG_PATH = f'supabase/migrations/{VERSION}_{NAME}.sql'
APPLY_PATH, ROLLBACK_PATH = f'{REL}/apply-{VERSION}.sql', f'{REL}/rollback-{VERSION}.sql'
M1_VERSION = '20261203100000'
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
ELLIPSIS = chr(0x2026)


def one(text, old, new, what):
    """an exact-string edit; generation stops unless the OLD fragment matches exactly once"""
    n = text.count(old)
    if n != 1:
        raise SystemExit(f'EDIT NOT APPLIED {what}: fragment matched {n} times: {old[:120]!r}')
    return text.replace(old, new)


def body(stmt):
    m = re.findall(r'AS \$fn\$(.*?)\$fn\$;', stmt, re.S)
    assert len(m) == 1, len(m)
    return m[0]


def statement(text, name):
    """the CREATE OR REPLACE FUNCTION public.<name>(...) statement of text, with the REVOKE / GRANT lines right after it"""
    m = list(re.finditer(r'CREATE OR REPLACE FUNCTION public\.' + re.escape(name) + r'\(.*?\$fn\$;\n(?:(?:REVOKE|GRANT)[^\n]*\n)*', text, re.S))
    assert len(m) == 1, (name, len(m))
    return m[0].group(0)


# (signature, source file of its last definition at the base, body md5 there (plan b.2, replayed), owner, SECURITY
#  DEFINER, volatility, EXECUTE grantees after (owner included))
SEVEN = {
    '_mcp_r_list_deal_messages': ('public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)',
                                  'supabase/migrations/20261123180000_backlog_4263_mcp_message_whitespace.sql',
                                  '6425dc966b1c478e3f0fb6e2631cf9d9', 'mcp_reader', 'true', 's', ['mcp_reader', 'postgres']),
    '_mcp_r_get_message': ('public._mcp_r_get_message(uuid,integer)',
                           'supabase/migrations/20261123180000_backlog_4263_mcp_message_whitespace.sql',
                           '9ca086720cde47ec1c00397aabf4b78a', 'mcp_reader', 'true', 's', ['mcp_reader', 'postgres']),
    'mcp_get_message': ('public.mcp_get_message(text,bytea,text,text,integer)',
                        'supabase/migrations/20261123140000_backlog_4263_mcp_message_tools.sql',
                        '8452eddc439a1d26a9eed94f820a3124', 'postgres', 'true', 'v', ['anon', 'postgres']),
    'mcp_list_my_message_reads': ('public.mcp_list_my_message_reads(text,integer)',
                                  'supabase/migrations/20261123140000_backlog_4263_mcp_message_tools.sql',
                                  '98591cf030d80fe8742b00c231d65f76', 'postgres', 'true', 's', ['authenticated', 'postgres']),
    'mcp_exchange_code': ('public.mcp_exchange_code(text,bytea,text,text,text,text,bytea,bytea)',
                          'supabase/migrations/20261123170000_backlog_4266_connect_notice_with_exchange.sql',
                          'cc2810ee59467829f60d2a9e61455b6c', 'postgres', 'true', 'v', ['anon', 'postgres']),
    'ai_app_notice_claim': ('public.ai_app_notice_claim(integer)',
                            'supabase/migrations/20261118180000_backlog_4263_ai_app_connect_notice.sql',
                            '94ad071aff8106057ce68d6cccf40024', 'postgres', 'true', 'v', ['postgres', 'service_role']),
    '_mcp_todo_call': ('public._mcp_todo_call(text,bytea,text,text,jsonb)',
                       'supabase/migrations/20261118130000_backlog_4263_mcp_todo_write_tools.sql',
                       '4523f7f6e3520281c2826128fb1a79b7', 'postgres', 'false', 'v', ['postgres']),
}
OLD = {n: statement(rd(v[1]), n) for n, v in SEVEN.items()}
for _n, _v in SEVEN.items():
    assert md5(body(OLD[_n])) == _v[2], (_n, md5(body(OLD[_n])))

# the 20261123180000 reader block (both readers created as mcp_reader), restored byte for byte by the rollback
GRANT_LINE, REVOKE_LINE = 'GRANT CREATE ON SCHEMA public TO mcp_reader;\n', 'REVOKE CREATE ON SCHEMA public FROM mcp_reader;\n'
_W = rd(SEVEN['_mcp_r_get_message'][1])
OLD_READER_BLOCK = _W[_W.index(GRANT_LINE):_W.index(REVOKE_LINE) + len(REVOKE_LINE)]
assert OLD_READER_BLOCK == (GRANT_LINE + 'SET ROLE mcp_reader;\n\n' + _W[_W.index('-- list_deal_messages:'):_W.index('-- get_message:')]
                            + _W[_W.index('-- get_message:'):_W.index('\nRESET ROLE;\n')] + '\nRESET ROLE;\n' + REVOKE_LINE)
assert OLD_READER_BLOCK.count(OLD['_mcp_r_list_deal_messages']) == 1 and OLD_READER_BLOCK.count(OLD['_mcp_r_get_message']) == 1

# ---------------------------------------------------------------- the two readers: WHOLE new bodies (reviewer M-2)
NEW_LIST_STMT = rd(f'{REL}/lib/reader-list.sql')
NEW_GET_STMT = rd(f'{REL}/lib/reader-get.sql')
NEW_READER_BLOCK = GRANT_LINE + 'SET ROLE mcp_reader;\n\n' + NEW_LIST_STMT + '\n' + NEW_GET_STMT + '\nRESET ROLE;\n' + REVOKE_LINE

# ---------------------------------------------------------------- the other five: ANCHOR EDITS
INACTIVE_REFUSAL = """  -- one_computer: a change to a deal saved from a computer that is not the person's active one is refused and writes
  -- nothing (no history row, no day count). The deal is looked up among the caller's own rows only (the item through
  -- its checklist, removed items included); an unknown item or deal, or another account's, skips this check and gets
  -- the answer it gets today.
  SELECT d.source_install_id INTO v_inst
    FROM public.cloud_deals d
   WHERE d.owner_user_id = g.user_id /*OWN:inactive_deal*/
     AND d.id = CASE WHEN p_tool = 'add_todo' THEN v_deal
                     ELSE (SELECT c.cloud_deal_id
                             FROM public.cloud_deal_checklist_items t
                             JOIN public.cloud_deal_checklists c ON c.id = t.cloud_checklist_id
                                                                AND c.owner_user_id = g.user_id /*OWN:inactive_checklist*/
                            WHERE t.id = v_item AND t.owner_user_id = g.user_id /*OWN:inactive_item*/) END;
  IF FOUND AND public._cloud_install_inactive(g.user_id, v_inst) THEN                              /*WRITE:inactive_computer*/
    PERFORM public._mcp_finish(g.call_id, 'refused', 0, v_t0);
    RETURN public._mcp_refuse('computer_not_active');
  END IF;
"""
DAY_LINE = '  -- 500 changes a day per user: each part of an update counts, one for every other tool\n'
EDITS = {
    'mcp_get_message': [
        ('R1 read log: one row per call, through the first entry of deals',
         "(v_res -> 'message' ->> 'deal_id')::uuid", "(v_res -> 'message' -> 'deals' -> 0 ->> 'deal_id')::uuid"),
    ],
    'mcp_list_my_message_reads': [
        ('R2 reads list: the message row of cloud_messages',
         'LEFT JOIN public.cloud_deal_messages mm ON mm.id = r.cloud_message_id AND mm.owner_user_id = v_uid /*OWN:log_msg*/',
         'LEFT JOIN public.cloud_messages mm ON mm.id = r.cloud_message_id AND mm.owner_user_id = v_uid /*OWN:log_msg*/'),
    ],
    'mcp_exchange_code': [
        ('X1 notice: can_change_todos from the connection\'s scope',
         "  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced)\n"
         "  SELECT c.user_id, c.provider, v_n > 0 FROM public.mcp_connections c WHERE c.id = v_code.connection_id;   /*NOTICE:exchange*/\n",
         "  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, can_change_todos)\n"
         "  SELECT c.user_id, c.provider, v_n > 0, c.scope = 'mcp:todos' FROM public.mcp_connections c WHERE c.id = v_code.connection_id;   /*NOTICE:exchange*/\n"),
    ],
    'ai_app_notice_claim': [
        ('C1 claim: the returned row carries can_change_todos',
         '    RETURNING n.id, n.user_id, n.provider, n.replaced, n.connected_at, n.attempts)\n',
         '    RETURNING n.id, n.user_id, n.provider, n.replaced, n.connected_at, n.attempts, n.can_change_todos)\n'),
        ('C2 claim: each object carries can_change_todos',
         "'connected_at', u.connected_at, 'attempts', u.attempts) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/",
         "'connected_at', u.connected_at, 'attempts', u.attempts,\n"
         "                                               'can_change_todos', u.can_change_todos) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/"),
    ],
    '_mcp_todo_call': [
        ('W1 one variable', '  v_n     integer;\nBEGIN\n', '  v_n     integer;\n  v_inst  uuid;\nBEGIN\n'),
        ('W2 inactive-computer refusal before the day count', DAY_LINE, INACTIVE_REFUSAL + DAY_LINE),
    ],
}


def apply_edits(stmt, edits, what):
    for name, o_, n_ in edits:
        stmt = one(stmt, o_, n_, f'{what} {name}')
    return stmt


NEW = {n: apply_edits(OLD[n], e, n) for n, e in EDITS.items()}
NEW['_mcp_r_list_deal_messages'], NEW['_mcp_r_get_message'] = NEW_LIST_STMT, NEW_GET_STMT
NEW_MD5 = {n: md5(body(NEW[n])) for n in SEVEN}
assert all(NEW_MD5[n] != SEVEN[n][2] for n in SEVEN)

# ---------------------------------------------------------------- new trigger functions
def fixed_fn(fn, col, what):
    return f"""CREATE OR REPLACE FUNCTION public.{fn}()
RETURNS trigger LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$
BEGIN
  IF (TG_OP = 'UPDATE' AND TG_WHEN = 'BEFORE' AND TG_LEVEL = 'ROW' AND TG_TABLE_SCHEMA = 'public'
      AND TG_TABLE_NAME = 'mcp_connections') IS NOT TRUE THEN
    RAISE EXCEPTION '{fn} runs only as the mcp_connections trigger';
  END IF;
  IF NEW.{col} IS DISTINCT FROM OLD.{col} THEN
    RAISE EXCEPTION 'mcp_connections.{col} cannot be changed (connection %)', OLD.id;    /*FIXED:{what}*/
  END IF;
  RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION public.{fn}() FROM PUBLIC, anon, authenticated, service_role;
"""


TRIGGERS = [('_mcp_connection_scope_fixed', 'scope', 'mcp_connections_scope_fixed'),
            ('_mcp_connection_scope_max_fixed', 'message_scope_max', 'mcp_connections_scope_max_fixed')]
TRIGGER_FNS = {fn: fixed_fn(fn, col, col) for fn, col, _t in TRIGGERS}
TRIGGER_FN_MD5 = {fn: md5(body(t)) for fn, t in TRIGGER_FNS.items()}
TRIGGER_DDL = ''.join(f"""{TRIGGER_FNS[fn]}CREATE OR REPLACE TRIGGER {trg}
  BEFORE UPDATE ON public.mcp_connections
  FOR EACH ROW WHEN (OLD.{col} IS DISTINCT FROM NEW.{col})
  EXECUTE FUNCTION public.{fn}();

""" for fn, col, trg in TRIGGERS)

# ---------------------------------------------------------------- the texts
FN_FACTS = """(SELECT md5(p.prosrc) = '{md5}' AND p.prosecdef = {secdef} AND p.provolatile = '{vol}'
          AND array_to_string(p.proconfig, ',') = 'search_path=""' AND p.proowner = '{owner}'::regrole::oid
          AND (SELECT array_agg(DISTINCT a.grantee::regrole::text ORDER BY a.grantee::regrole::text) FROM pg_catalog.aclexplode(p.proacl) a
                WHERE a.privilege_type = 'EXECUTE') = ARRAY[{grantees}]
          AND NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(p.proacl) a WHERE a.grantee = 0)
        FROM pg_catalog.pg_proc p WHERE p.oid = '{sig}'::regprocedure)"""


def facts(sig, m, owner, secdef, vol, grantees):
    return FN_FACTS.format(sig=sig, md5=m, owner=owner, secdef=secdef, vol=vol, grantees=', '.join(f"'{g}'" for g in grantees))


def fn_facts_all(md5s):
    return ',\n'.join(f"    '{n}', " + facts(v[0], md5s[n], v[3], v[4], v[5], v[6]) for n, v in SEVEN.items())


API_ROLES = ('anon', 'authenticated', 'service_role')
RETIRED_TABLES = ('public.cloud_deal_messages', 'public.cloud_deal_files')
TABLE_PRIVS = 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'
COLUMN_PRIVS = 'SELECT, INSERT, UPDATE, REFERENCES'
RETIRED_PRIV = 'NOT (' + '\n                                     OR '.join(
    f"has_table_privilege('{r}', '{t}', '{TABLE_PRIVS}') OR has_any_column_privilege('{r}', '{t}', '{COLUMN_PRIVS}')"
    for t in RETIRED_TABLES for r in API_ROLES) + ')'
# The readers (owner mcp_reader) read the message tables through M1's policies TO mcp_reader and cloud_deals through its
# policy TO authenticated (mcp_reader is a member). M2 creates no policy; it depends on these four, so its post-check
# requires each to be the only policy of its table, permissive, SELECT, for that role, with this exact predicate.
# B-c1: M1's three policy texts come from K1's measurement (MEASURED_POLICY_DRYRUN in backlog-4263-prod/gen.py), read
# from that block as data; generation stops if the block or a name is missing. B-c2: cloud_deals_select_own's text is
# UNTRACED (no measurement in the repo): EXPECTED_DEALS_QUAL below until model.MEASURED_DEALS_POLICY is transcribed from
# a dry-run call (scratchpad k2/nas: measure-deals-policy.sql, transcribe.py); `gen.py check --pr` fails until then.
import ast
_PROD_GEN = rd('supabase/tests/backlog-4263-prod/gen.py')
# Interim (reviewer's four conditions): the block between the marker lines, each exactly once; only the
# MEASURED_POLICY_DRYRUN literal is evaluated (no exec, no import); the prod generator's md5 goes into catalog-facts.
# This becomes a normal import once M2 is modelled in the prod generator (after K1 merges and final-m2 is appended).
PROD_GEN_PATH = 'supabase/tests/backlog-4263-prod/gen.py'
PROD_GEN_MD5 = md5(_PROD_GEN)


def measured_policy_block(text):
    lines = text.split('\n')
    nb, ne = lines.count('# >>> MEASURED_DRYRUN'), lines.count('# <<< MEASURED_DRYRUN')
    if nb != 1 or ne != 1 or lines.index('# >>> MEASURED_DRYRUN') > lines.index('# <<< MEASURED_DRYRUN'):
        raise SystemExit(f'B-c1: the MEASURED_DRYRUN marker lines are not each present exactly once, in order ({nb}, {ne}) in ' + PROD_GEN_PATH)
    blk = '\n'.join(lines[lines.index('# >>> MEASURED_DRYRUN') + 1:lines.index('# <<< MEASURED_DRYRUN')]) + '\n'
    m = re.findall(r'^MEASURED_POLICY_DRYRUN = (\{.*?^\})$', blk, re.S | re.M)
    if len(m) != 1:
        raise SystemExit('B-c1: MEASURED_POLICY_DRYRUN is not exactly once inside the MEASURED_DRYRUN block')
    return ast.literal_eval(m[0])


MEASURED_POLICY_DRYRUN = measured_policy_block(_PROD_GEN)
EXPECTED_DEALS_QUAL = '(owner_user_id = ( SELECT auth.uid() AS uid))'   # UNTRACED (20261112190000:337-338)


def policy_text(table, name):
    if table == 'cloud_deals':
        mp = getattr(M, 'MEASURED_DEALS_POLICY', None)
        return (mp['qual'], mp['with_check']) if mp else (EXPECTED_DEALS_QUAL, None)
    k = f'{table}.{name}'
    if k not in MEASURED_POLICY_DRYRUN:
        raise SystemExit(f'B-c1: {k} not in MEASURED_POLICY_DRYRUN')
    e = MEASURED_POLICY_DRYRUN[k]
    if (e['cmd'], e['roles'], e['permissive']) != ('r', 'mcp_reader', True):
        raise SystemExit(f'B-c1: {k} measured as {e}')
    return e['qual'], e['with_check']


READER_POLICIES_ON = (('cloud_messages', 'cloud_messages_select_own', 'mcp_reader'),
                      ('cloud_message_links', 'cloud_message_links_select_own', 'mcp_reader'),
                      ('cloud_message_files', 'cloud_message_files_select_own', 'mcp_reader'),
                      ('cloud_deals', 'cloud_deals_select_own', 'authenticated'))
def pol_pred(t, n):
    q, wc = policy_text(t, n)
    return "p.qual = '" + q.replace("'", "''") + "' AND p.with_check " + ("IS NULL" if wc is None else "= '" + wc.replace("'", "''") + "'")


READER_POLICIES = '(' + '\n                         AND '.join(
    f"(SELECT count(*) FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = '{t}') = 1"
    f"\n                         AND EXISTS (SELECT 1 FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = '{t}'"
    f" AND p.policyname = '{n}' AND p.permissive = 'PERMISSIVE' AND p.cmd = 'SELECT' AND p.roles = '{{{r}}}'"
    f" AND {pol_pred(t, n)})"
    for t, n, r in READER_POLICIES_ON) + ')'
RETIRED_NAMED = ("(SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace\n"
                 "                        AND (strpos(p.prosrc, 'cloud_deal_messages') > 0 OR strpos(p.prosrc, 'cloud_deal_files') > 0))")
PRE_OLD = ' AND '.join(f"md5s ->> '{n}' = '{v[2]}'" for n, v in SEVEN.items())
PRE_NEW = ' AND '.join(f"md5s ->> '{n}' = '{NEW_MD5[n]}'" for n in SEVEN)
MD5S = 'jsonb_build_object(' + ', '.join(f"'{n}', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{v[0]}'))"
                                         for n, v in SEVEN.items()) + ')'

MIG = f"""-- ============================================================================
-- Migration {VERSION}: message readers (BACKLOG-4272, step 1, M2)
-- Generated by {REL}/gen.py; do not hand-edit.
{'' if READY_FOR_PR else INCOMPLETE_LINE}--
-- Needs {M1_VERSION} (message layout) applied first: its ledger row and its tables.
-- Replaced functions (pre-check: all seven at their old bodies, or all seven at this file's):
--   _mcp_r_list_deal_messages, _mcp_r_get_message: whole new bodies (owner mcp_reader, as before). A list row is a
--     live link of the deal joined to its live message; get_message returns a message only when at least one of its
--     links meets every condition a list row meets, and lists those links (frame v 3: deals, deals_more; deal_id,
--     review_state and hidden_from_export leave the message). list_deal_messages keeps frame v 1. Both read files
--     from cloud_message_files; the about texts no longer describe files (the files and files_more keys stay).
--   mcp_get_message: one read-log row per call, through the first entry of deals.
--   mcp_list_my_message_reads: reads cloud_messages.
--   mcp_exchange_code: the connect notice records whether the connection may change todos.
--   ai_app_notice_claim: each claimed notice carries can_change_todos.
--   _mcp_todo_call: with one_computer on, a change to a deal of a computer that is not the active one answers
--     computer_not_active and writes nothing (its call-log row ends 'refused').
-- New: mcp_connections.message_scope_max ('deal', 'people' or 'all'; default 'deal'); triggers
--   mcp_connections_scope_fixed and mcp_connections_scope_max_fixed (an UPDATE that changes scope or message_scope_max
--   raises); mcp_message_reads.cloud_deal_id may be NULL; ai_app_connect_notices.can_change_todos (default false).
-- Revoked: SELECT on cloud_deal_messages and cloud_deal_files from authenticated.
-- Locks until commit: ACCESS EXCLUSIVE on mcp_connections (ADD COLUMN with a CHECK: one scan), mcp_message_reads
--   (DROP NOT NULL) and ai_app_connect_notices (ADD COLUMN); SHARE ROW EXCLUSIVE on mcp_connections (two triggers);
--   the pg_proc rows of the nine functions; the two retired tables' catalogue rows (REVOKE). lock_timeout 3s first: a
--   lock not obtained within 3 seconds fails the migration and nothing is applied.
-- Rollback: {ROLLBACK_PATH} (before {M1_VERSION}'s rollback).
-- ============================================================================

SET LOCAL lock_timeout = '3s';

DO $pre4271m2$
DECLARE md5s jsonb := {MD5S};
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{M1_VERSION}')
     OR to_regclass('public.cloud_messages') IS NULL OR to_regclass('public.cloud_message_links') IS NULL
     OR to_regclass('public.cloud_message_files') IS NULL THEN
    RAISE EXCEPTION 'MIGRATION {VERSION}: {M1_VERSION} is not applied';
  END IF;
  IF NOT (({PRE_OLD})
          OR ({PRE_NEW})) THEN
    RAISE EXCEPTION 'MIGRATION {VERSION}: the seven functions are not at the expected bodies: %', md5s;
  END IF;
END
$pre4271m2$;

-- ============================================================================ columns and triggers
ALTER TABLE public.mcp_connections ADD COLUMN IF NOT EXISTS message_scope_max text NOT NULL DEFAULT 'deal'
  CONSTRAINT mcp_connections_message_scope_max_ck CHECK (message_scope_max IN ('deal', 'people', 'all'));
ALTER TABLE public.mcp_message_reads ALTER COLUMN cloud_deal_id DROP NOT NULL;
ALTER TABLE public.ai_app_connect_notices ADD COLUMN IF NOT EXISTS can_change_todos boolean NOT NULL DEFAULT false;

{TRIGGER_DDL}-- ============================================================================ readers (owner mcp_reader)
{NEW_READER_BLOCK}
-- ============================================================================ tools, notices, todo writes (owner postgres)
-- Intentionally callable by anon: MCP tool call get_message from the broker portal server
{NEW['mcp_get_message']}
{NEW['mcp_list_my_message_reads']}
-- Intentionally callable by anon: OAuth token exchange for a registered client (portal secret checked inside)
{NEW['mcp_exchange_code']}
{NEW['ai_app_notice_claim']}
{NEW['_mcp_todo_call']}
-- ============================================================================ retired tables
REVOKE SELECT ON TABLE public.cloud_deal_messages, public.cloud_deal_files FROM authenticated;

-- ============================================================================ post-check
DO $post4271m2$
DECLARE v jsonb; bad text[];
BEGIN
  SELECT jsonb_build_object(
{fn_facts_all(NEW_MD5)},
""" + ',\n'.join(f"""    '{fn}', (SELECT md5(p.prosrc) = '{TRIGGER_FN_MD5[fn]}' AND NOT p.prosecdef AND p.provolatile = 'v'
          AND array_to_string(p.proconfig, ',') = 'search_path=""' AND p.proowner = 'postgres'::regrole::oid
          AND (SELECT array_agg(DISTINCT a.grantee::regrole::text) FROM pg_catalog.aclexplode(p.proacl) a
                WHERE a.privilege_type = 'EXECUTE') = ARRAY['postgres']
        FROM pg_catalog.pg_proc p WHERE p.oid = 'public.{fn}()'::regprocedure),
    '{trg}', EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = '{trg}' AND t.tgrelid = 'public.mcp_connections'::regclass
                      AND NOT t.tgisinternal AND t.tgenabled = 'O' AND t.tgfoid = 'public.{fn}()'::regprocedure)""" for fn, _c, trg in TRIGGERS) + f""",
    'message_scope_max', EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.mcp_connections'::regclass
                                  AND a.attname = 'message_scope_max' AND a.atttypid = 'text'::regtype AND a.attnotnull AND NOT a.attisdropped)
                         AND EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conname = 'mcp_connections_message_scope_max_ck'
                                      AND k.conrelid = 'public.mcp_connections'::regclass AND k.convalidated),
    'read_deal_nullable', EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.mcp_message_reads'::regclass
                                   AND a.attname = 'cloud_deal_id' AND NOT a.attnotnull AND NOT a.attisdropped),
    'can_change_todos', EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.ai_app_connect_notices'::regclass
                                 AND a.attname = 'can_change_todos' AND a.atttypid = 'boolean'::regtype AND a.attnotnull AND NOT a.attisdropped),
    'retired_no_api_privilege', {RETIRED_PRIV},
    'reader_policies', {READER_POLICIES},
    'retired_named_by_no_function', {RETIRED_NAMED} = 0) INTO v;
  SELECT array_agg(e.key ORDER BY e.key) INTO bad FROM jsonb_each(v) e WHERE e.value IS DISTINCT FROM 'true'::jsonb;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {VERSION} FAILED: %', bad;
  END IF;
END
$post4271m2$;
"""

APPLY = f"""-- apply-{VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)
{'' if READY_FOR_PR else INCOMPLETE_LINE}-- Migration: {MIG_PATH}  file md5 {md5(MIG)}
-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.
-- Re-run: the INSERT fails on the existing ledger row (23505) and the whole call rolls back, so nothing changes.

{MIG}
INSERT INTO supabase_migrations.schema_migrations (version, name, statements)
VALUES ('{VERSION}', '{NAME}', ARRAY[]::text[]);
"""

_OLD_OWNED = ''.join(OLD[n] + '\n' for n in ('mcp_get_message', 'mcp_list_my_message_reads', 'mcp_exchange_code',
                                              'ai_app_notice_claim', '_mcp_todo_call'))
ROLLBACK = f"""-- rollback-{VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Undoes {MIG_PATH}. Run it BEFORE the rollback of {M1_VERSION}, in the same window.
-- Puts back the seven function statements byte for byte from their frozen migrations (the two readers as the
-- 20261123180000 block, created as mcp_reader; the other five from 20261123140000, 20261123170000, 20261118180000,
-- 20261118130000), drops the two triggers and their functions and the two added columns, makes
-- mcp_message_reads.cloud_deal_id NOT NULL again, grants SELECT on the retired tables back to authenticated, and
-- removes the ledger row. Refuses (nothing changed) while any read-log row has no deal.
-- Not restored: the can_change_todos values (the column is dropped); message_scope_max (always 'deal' in step 1); read-log
-- rows written after {VERSION} for messages created by the new writer keep their message ids, which name no row once
-- {M1_VERSION} is rolled back (its id mapping covers only reads made before {M1_VERSION}).
-- Locks until commit: ACCESS EXCLUSIVE on mcp_connections, mcp_message_reads and ai_app_connect_notices; the pg_proc
-- rows of the nine functions; one ledger row. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';
DO $pre4271m2r$
DECLARE md5s jsonb := {MD5S};
BEGIN
  IF NOT ({PRE_NEW}) THEN
    RAISE EXCEPTION 'ROLLBACK {VERSION}: the seven functions are not at the bodies {VERSION} wrote: %', md5s;
  END IF;
  IF EXISTS (SELECT 1 FROM public.mcp_message_reads r WHERE r.cloud_deal_id IS NULL) THEN
    RAISE EXCEPTION 'ROLLBACK {VERSION}: read-log rows without a deal exist; nothing changed';
  END IF;
END
$pre4271m2r$;

{OLD_READER_BLOCK}
{_OLD_OWNED}DROP TRIGGER mcp_connections_scope_fixed ON public.mcp_connections;
DROP TRIGGER mcp_connections_scope_max_fixed ON public.mcp_connections;
DROP FUNCTION public._mcp_connection_scope_fixed();
DROP FUNCTION public._mcp_connection_scope_max_fixed();
ALTER TABLE public.mcp_connections DROP COLUMN message_scope_max;
ALTER TABLE public.ai_app_connect_notices DROP COLUMN can_change_todos;
ALTER TABLE public.mcp_message_reads ALTER COLUMN cloud_deal_id SET NOT NULL;
GRANT SELECT ON TABLE public.cloud_deal_messages, public.cloud_deal_files TO authenticated;
DELETE FROM supabase_migrations.schema_migrations WHERE version = '{VERSION}';

DO $post4271m2r$
DECLARE v jsonb; bad text[];
BEGIN
  SELECT jsonb_build_object(
{fn_facts_all({n: v[2] for n, v in SEVEN.items()})},
    'trigger_functions_gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace
                                           AND p.proname IN ('_mcp_connection_scope_fixed', '_mcp_connection_scope_max_fixed')),
    'columns_gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE NOT a.attisdropped
                                 AND ((a.attrelid = 'public.mcp_connections'::regclass AND a.attname = 'message_scope_max')
                                   OR (a.attrelid = 'public.ai_app_connect_notices'::regclass AND a.attname = 'can_change_todos'))),
    'read_deal_not_null', EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.mcp_message_reads'::regclass
                                   AND a.attname = 'cloud_deal_id' AND a.attnotnull),
    'retired_select_back', has_table_privilege('authenticated', 'public.cloud_deal_messages', 'SELECT')
                           AND has_table_privilege('authenticated', 'public.cloud_deal_files', 'SELECT'),
    'ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{VERSION}')) INTO v;
  SELECT array_agg(e.key ORDER BY e.key) INTO bad FROM jsonb_each(v) e WHERE e.value IS DISTINCT FROM 'true'::jsonb;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK {VERSION} FAILED, nothing changed: %', bad;
  END IF;
END
$post4271m2r$;
"""


# ---------------------------------------------------------------- PR1: the run texts and code_only (review 77fc5361c §6.2)
# The texts that ran on the dry-run database (C2 at 01:47 UTC, R2 at 04:22 UTC on 2026-12-04, and every stage that
# embeds them). Recoverable from git at RUN_TEXTS_COMMIT (the last commit that changed them; unchanged up to 7e1e3fe49):
#   git show <RUN_TEXTS_COMMIT>:<path>
# RUN_CODE_MD5 is md5(code_only(text)) of each, taken from those git texts; check compares the code_only of the texts
# generated now with it (no git needed), and, where the git object is present, also re-reads the run text and its md5.
RUN_TEXTS_COMMIT = M.RUN_TEXTS_COMMIT
RUN_TEXTS = {k: ({'migration': MIG_PATH, 'apply': APPLY_PATH, 'rollback': ROLLBACK_PATH}[k], v) for k, v in M.RUN_TEXTS_MD5.items()}
RUN_CODE_MD5 = M.RUN_CODE_MD5


def sql_scan(t):
    """[(kind, start, end)] of t's top-level comments, kind 'line' (-- to the end of the line, the newline not included) or
    'block' (/* */, nested). A lexer, not a pattern: it skips single-quoted literals ('' doubled; E'...' with backslash
    escapes), double-quoted identifiers and dollar-quoted bodies ($tag$ ... $tag$, tag optional), so '--' or '/*' inside
    any of them is never a comment. Comments INSIDE a dollar-quoted body are part of the body (its prosrc) and are code."""
    out, i, n = [], 0, len(t)
    dollar = re.compile(r'\$([A-Za-z_][A-Za-z_0-9]*)?\$')
    while i < n:
        ch = t[i]
        if ch == '-' and t.startswith('--', i):
            j = t.find('\n', i)
            j = n if j < 0 else j
            out.append(('line', i, j))
            i = j
        elif ch == '/' and t.startswith('/*', i):
            depth, j = 1, i + 2
            while j < n and depth:
                if t.startswith('/*', j):
                    depth, j = depth + 1, j + 2
                elif t.startswith('*/', j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            if depth:
                raise ValueError(f'unterminated block comment at {i}')
            out.append(('block', i, j))
            i = j
        elif ch == "'":
            esc = i > 0 and t[i - 1] in 'eE' and (i < 2 or not (t[i - 2].isalnum() or t[i - 2] == '_'))
            j = i + 1
            while True:
                if j >= n:
                    raise ValueError(f'unterminated literal at {i}')
                if esc and t[j] == '\\':
                    j += 2
                    continue
                if t[j] == "'":
                    if t.startswith("''", j):
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
        elif ch == '"':
            j = t.find('"', i + 1)
            while j >= 0 and t.startswith('""', j):
                j = t.find('"', j + 2)
            if j < 0:
                raise ValueError(f'unterminated identifier at {i}')
            i = j + 1
        elif ch == '$' and (i == 0 or not (t[i - 1].isalnum() or t[i - 1] == '_')) and dollar.match(t, i):
            tag = dollar.match(t, i).group(0)
            j = t.find(tag, i + len(tag))
            if j < 0:
                raise ValueError(f'unterminated dollar body {tag} at {i}')
            i = j + len(tag)
        else:
            i += 1
    return out


def code_only(t):
    """t without its top-level comments: a comment that is a whole line (only blanks before it) goes with its newline; a
    trailing comment goes with the blanks before it; a block comment inside a line is replaced by one space. Literals,
    quoted identifiers and dollar-quoted bodies are kept byte for byte (comments inside them included)."""
    out, last = [], 0
    for kind, a, b in sql_scan(t):
        ls = t.rfind('\n', 0, a) + 1
        whole = t[ls:a].strip() == '' and (b == len(t) or t[b] == '\n' or kind == 'line')
        if kind == 'line' and whole:
            out.append(t[last:ls])
            last = b + 1 if b < len(t) else b
        elif kind == 'line':
            k = a
            while k > last and t[k - 1] in ' \t':
                k -= 1
            out.append(t[last:k])
            last = b
        else:
            out.append(t[last:a] + ' ')
            last = b
    out.append(t[last:])
    return ''.join(out)


def measured_text_problems(harnesses=None, resend=None):
    """every stage measured or sent on the dry-run database (MEASURED_MS, SENT_DRYRUN: each calls.log line names the repo
    md5 sent) must still have that text, unless declared in RESEND (then STALE: printed by check, red in check --pr); a
    RESEND entry whose text equals its sent text is red"""
    h = HARNESSES if harnesses is None else harnesses
    rs = dict(getattr(M, 'RESEND', {}) if resend is None else resend)
    sent = {**{s: e[1] for s, e in getattr(M, 'MEASURED_MS', {}).items()}, **dict(getattr(M, 'SENT_DRYRUN', {}))}
    red, stale = [], []
    for s in sorted(set(sent) | set(rs)):
        mm = re.search(r'\trepo ([0-9a-f]{32})\t', sent.get(s, ''))
        cur = md5(h.get(f'{FILE_PREFIX}{s}.sql', ''))
        if not mm:
            red.append(f'measured: {s}: no calls.log line naming the repo md5 it was sent at')
        elif mm.group(1) != cur and s not in rs:
            red.append(f'measured: {s} was sent at {mm.group(1)}, its text is now {cur}: re-send it, or declare it in RESEND')
        elif mm.group(1) != cur:
            stale.append(f'STALE (to re-send): {s} sent at {mm.group(1)}, text now {cur} ({rs[s][:90]})')
        elif s in rs:
            red.append(f'measured: {s} is declared in RESEND but its text equals the sent text: remove the entry')
    return red, stale


# Ported from the m1 folder (backlog-4271-m1/gen.py; not imported across folders). R0's first send there (2026-12-05,
# 42804): `ORDER BY 1 COLLATE "C"` collates the integer 1, not column 1. No generated text may put COLLATE after an
# integer literal (outside comments, literals and quoted names: code_only)
INT_COLLATE = re.compile(r'(?i)(?<![\w.$"\'])\d+\s+COLLATE\b')


def collate_literal_problems(texts=None):
    texts = {k: v for k, v in OUTS.items() if k.endswith('.sql')} if texts is None else texts
    return [f'collate: {k}: COLLATE after an integer literal ({m.group(0)!r}): name the column' for k, t in sorted(texts.items())
            for m in [INT_COLLATE.search(code_only(t))] if m]


def model_name_problems(src=None):
    """model.py: no top-level name assigned twice (read with ast: a later assignment silently replaces an earlier one);
    ported from the m1 folder's model check (its rulings parts do not apply here: m2 has no off-plan rulings)"""
    import ast as _ast
    src = open(os.path.join(HERE, 'model.py'), encoding='utf-8').read() if src is None else src
    p, seen = [], {}
    for node in _ast.parse(src).body:
        targets = node.targets if isinstance(node, _ast.Assign) else [node.target] if isinstance(node, (_ast.AnnAssign, _ast.AugAssign)) else []
        names = [n.id for t in targets for n in _ast.walk(t) if isinstance(n, _ast.Name)]
        if isinstance(node, (_ast.FunctionDef, _ast.ClassDef)):
            names.append(node.name)
        for n in names:
            if n in seen and not isinstance(node, _ast.AugAssign):
                p.append(f'model: top-level name {n} assigned at line {seen[n]} and again at line {node.lineno}')
            seen.setdefault(n, node.lineno)
    return p


def ported_selftest():
    """the two checks ported from m1: green on the folder as generated; each red by its own rule under one mutation"""
    fails = 0
    base = model_name_problems() + collate_literal_problems()
    print(('ok   ' if not base else 'FAIL ') + f'ported checks green on the folder as generated ({len(base)} problems)')
    fails += bool(base)
    src = open(os.path.join(HERE, 'model.py'), encoding='utf-8').read()
    for what, new in (('a top-level name of model.py assigned twice (RESEND appended again)', src + '\nRESEND = {}\n'),
                      ('MEASURED_MS assigned twice (an empty dict appended)', src + '\nMEASURED_MS = {}\n')):
        pr = [x for x in model_name_problems(applied(what, src, new)) if 'assigned at line' in x]
        print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + what + (f' -> {pr[0]}' if pr else ''))
        fails += not pr
    f = f'{REL}/{FILE_PREFIX}controls-1.sql'
    t = OUTS[f]
    hit = re.search(r'ORDER BY \w+\.\w+::text COLLATE "C"', t)
    if not hit:
        print('FAIL MUTATION NOT APPLIED: no `ORDER BY <alias>.<column>::text COLLATE "C"` in controls-1 to replace')
        return fails + 1
    pr = collate_literal_problems({f: applied('ORDER BY 1 COLLATE "C" put into controls-1', t, t.replace(hit.group(0), 'ORDER BY 1 COLLATE "C"', 1))})
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'COLLATE after an integer literal' + (f' -> {pr[0]}' if pr else ''))
    fails += not pr
    pr = collate_literal_problems({f: applied('ORDER BY 1 COLLATE "C" inside a comment only', t, t + '-- ORDER BY 1 COLLATE "C"\n')})
    print(('ok   ' if not pr else 'FAIL ') + 'COLLATE after an integer inside a comment stays green' + (f' -> {pr[0]}' if pr else ''))
    fails += bool(pr)
    return fails


def run_text_problems(texts=None, pins=None):
    """PR1: the migration, apply and rollback texts generated now equal the run texts apart from top-level comments"""
    texts = {'migration': MIG, 'apply': APPLY, 'rollback': ROLLBACK} if texts is None else texts
    pins = RUN_CODE_MD5 if pins is None else pins
    p = []
    for k, t in texts.items():
        try:
            c = md5(code_only(t))
        except ValueError as e:
            p.append(f'PR1-code: {k}: the scanner cannot read it ({e})')
            continue
        if c != pins[k]:
            p.append(f'PR1-code: the {k} text differs from the run text {RUN_TEXTS[k][1]} outside comments (code md5 {c}, run {pins[k]})')
    return p


def run_text_git_problems():
    """where git has RUN_TEXTS_COMMIT: each run text there has its pinned md5 and its pinned code md5"""
    import subprocess
    p = []
    for k, (path, m) in RUN_TEXTS.items():
        r = subprocess.run(['git', '-C', REPO, 'show', f'{RUN_TEXTS_COMMIT}:{path}'], capture_output=True)
        if r.returncode != 0:
            return [], f'run texts: commit {RUN_TEXTS_COMMIT[:9]} not in this clone; the code md5 pins stand alone'
        t = r.stdout.decode('utf-8')
        inc = [x for x in t.splitlines(True) if 'INCOMPLETE' in x]
        top = [t[a:b] for kind, a, b in sql_scan(t) if kind == 'line' and 'INCOMPLETE' in t[a:b] and t[t.rfind('\n', 0, a) + 1:a].strip() == '']
        if md5(t) != m:
            p.append(f'PR1-code: the {k} text at {RUN_TEXTS_COMMIT[:9]} has md5 {md5(t)}, pinned {m}')
        elif len(top) != len(inc):
            p.append(f'PR1-code: the {k} run text holds an INCOMPLETE line that is not a whole-line comment outside every body')
        elif md5(code_only(t)) != RUN_CODE_MD5[k]:
            p.append(f'PR1-code: the code md5 of the {k} run text is {md5(code_only(t))}, pinned {RUN_CODE_MD5[k]}')
    return p, f'run texts: re-read from {RUN_TEXTS_COMMIT[:9]}, md5s and code md5s as pinned'


# ---------------------------------------------------------------- static checks (C6: one per static id)
GRANTS_AFTER = {  # every function this migration creates: the roles granted EXECUTE (besides the REVOKE ALL first)
    '_mcp_connection_scope_fixed': [], '_mcp_connection_scope_max_fixed': [],
    '_mcp_r_list_deal_messages': ['postgres'], '_mcp_r_get_message': ['postgres'], 'mcp_get_message': ['anon'],
    'mcp_list_my_message_reads': ['authenticated'], 'mcp_exchange_code': ['anon'], 'ai_app_notice_claim': ['service_role'],
    '_mcp_todo_call': [],
}
GET_V3_MESSAGE_KEYS = ['message_id', 'channel', 'direction', 'sent_at', 'from', 'to', 'cc', 'participants_more', 'subject',
                       'deals', 'deals_more', 'body_text', 'part', 'parts', 'body_cut_at_source', 'body_spaces_shortened']
FIXTURE_PATH = 'broker-portal/__tests__/mcp/fixtures/message-tools-4271-20261203110000.json'


def about_texts(stmts):
    return [re.search(r"'about', '((?:[^']|'')*)'", s).group(1) for s in stmts]


def st_EX1(mig):
    p = []
    for n in EDITS:
        if mig.count(NEW[n]) != 1:
            p.append(f'EX1: {n} is not its extracted old statement with the listed edits, exactly once')
    for n in ('_mcp_r_list_deal_messages', '_mcp_r_get_message'):
        if mig.count(NEW[n]) != 1:
            p.append(f'EX1: the whole new body of {n} is not in the migration exactly once')
    return p


def st_PRE1(mig):
    pre = re.findall(r'DO \$pre4271m2\$.*?\$pre4271m2\$;', mig, re.S)
    if len(pre) != 1:
        return ['PRE1: not exactly one pre-check']
    return [f'PRE1: the pre-check does not pin {n} at {v[2]} (old) and {NEW_MD5[n]} (new)' for n, v in SEVEN.items()
            if f"md5s ->> '{n}' = '{v[2]}'" not in pre[0] or f"md5s ->> '{n}' = '{NEW_MD5[n]}'" not in pre[0]
            or md5(body(statement(rd(v[1]), n))) != v[2]]


def st_GR1(mig):
    p = []
    made = [m.group(1) for m in re.finditer(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', mig)]
    if sorted(made) != sorted(GRANTS_AFTER):
        p.append(f'GR1: the functions created differ from the listed ones: {sorted(set(made) ^ set(GRANTS_AFTER))}')
    for fn in made:
        st = re.search(r'CREATE OR REPLACE FUNCTION public\.' + fn + r'\((.*?)\$fn\$;\n((?:(?:REVOKE|GRANT)[^\n]*\n)*)', mig, re.S)
        lines = st.group(2).splitlines() if st else []
        rv = [l for l in lines if l.startswith('REVOKE ALL ON FUNCTION public.' + fn + '(') and l.endswith(') FROM PUBLIC, anon, authenticated, service_role;')]
        gr = sorted(re.findall(r'^GRANT EXECUTE ON FUNCTION public\.' + fn + r'\(.*\) TO (\w+);$', '\n'.join(lines), re.M))
        if len(rv) != 1 or not lines or lines[0] != rv[0]:
            p.append(f'GR1: {fn} is not followed by REVOKE ALL ... FROM PUBLIC, anon, authenticated, service_role first')
        if gr != sorted(GRANTS_AFTER.get(fn, [])) or len(lines) != 1 + len(gr):
            p.append(f'GR1: {fn} grants {gr}, expected {GRANTS_AFTER.get(fn)}')
    return p


def st_ABT1(list_stmt, get_stmt):
    return [f'ABT1: the {w} about text names files' for w, t in zip(('list', 'get'), about_texts([list_stmt, get_stmt]))
            if 'file' in t.lower()]


def st_FR3(get_stmt):
    m = re.search(r"'message', jsonb_build_object\((.*?)\),\n    'files'", get_stmt, re.S)
    keys = re.findall(r"^\s*'(\w+)', ", m.group(1), re.M) if m else []
    p = [] if keys == GET_V3_MESSAGE_KEYS else [f'FR3: the get message keys are {keys}, expected {GET_V3_MESSAGE_KEYS}']
    if "    'v', 3,\n" not in get_stmt:
        p.append('FR3: get_message is not frame v 3')
    if os.path.exists(os.path.join(REPO, FIXTURE_PATH)):
        fx = json.load(open(os.path.join(REPO, FIXTURE_PATH), encoding='utf-8'))
        for k, a in fx.get('answers', {}).items():
            msg = ((a or {}).get('result') or {}).get('message') if isinstance(a, dict) else None
            if isinstance(msg, dict) and list(msg) != GET_V3_MESSAGE_KEYS and sorted(msg) != sorted(GET_V3_MESSAGE_KEYS):
                p.append(f'FR3: fixture answer {k} has message keys {sorted(msg)}')
    return p


def st_RB2(rollback):
    p = [] if rollback.count(OLD_READER_BLOCK) == 1 else ['RB2: the rollback does not hold the 20261123180000 reader block byte for byte']
    for n in ('mcp_get_message', 'mcp_list_my_message_reads', 'mcp_exchange_code', 'ai_app_notice_claim', '_mcp_todo_call'):
        if rollback.count(OLD[n]) != 1 or md5(body(OLD[n])) != SEVEN[n][2]:
            p.append(f'RB2: the rollback does not restore {n} byte for byte (md5 {SEVEN[n][2]})')
    return p


def st_QR1(todo_stmt):
    """the inactive-computer refusal: own rows only (item, checklist, deal), only when found, logged 'refused', before
    the day count, and the only place that answers computer_not_active"""
    p = []
    b = body(todo_stmt)
    i, j = b.find('/*OWN:inactive_deal*/'), b.find('/*WRITE:day*/')
    blk = b[b.rfind('SELECT d.source_install_id INTO v_inst', 0, max(i, 0)):b.find('END IF;', b.find('/*WRITE:inactive_computer*/')) + 7] if i >= 0 else ''
    for mk, cond in (('OWN:inactive_deal', 'd.owner_user_id = g.user_id /*OWN:inactive_deal*/'),
                     ('OWN:inactive_checklist', 'c.owner_user_id = g.user_id /*OWN:inactive_checklist*/'),
                     ('OWN:inactive_item', 't.owner_user_id = g.user_id /*OWN:inactive_item*/')):
        if blk.count(cond) != 1:
            p.append(f'QR1: the refusal lookup is not scoped to the caller\'s rows ({mk})')
    if 'IF FOUND AND public._cloud_install_inactive(g.user_id, v_inst) THEN' not in blk:
        p.append('QR1: the refusal is not limited to a deal found among the caller\'s rows')
    if "PERFORM public._mcp_finish(g.call_id, 'refused', 0, v_t0);\n    RETURN public._mcp_refuse('computer_not_active');" not in blk:
        p.append("QR1: the refusal does not finish 'refused' and answer computer_not_active")
    if b.count("'computer_not_active'") != 1:
        p.append('QR1: computer_not_active is answered in more than one place')
    if not (0 <= i < j):
        p.append('QR1: the refusal is not before the day count')
    return p


def post_check(mig):
    found = re.findall(r'DO \$post4271m2\$.*?\$post4271m2\$;', mig, re.S)
    return found[0] if len(found) == 1 else ''


def st_PRIV1(mig):
    """the post-check fails on ANY table or column privilege of an API role on a retired table"""
    pc = post_check(mig)
    return [f'PRIV1: the post-check does not fail on every privilege of {r} on {t}' for t in RETIRED_TABLES for r in API_ROLES
            if f"has_table_privilege('{r}', '{t}', '{TABLE_PRIVS}') OR has_any_column_privilege('{r}', '{t}', '{COLUMN_PRIVS}')" not in pc
            or "'retired_no_api_privilege', NOT (" not in pc]


def st_POL1(mig):
    """the post-check REQUIRES each policy the readers depend on, predicate included (not only reported)"""
    pc = post_check(mig)
    p = []
    for t, n, r in READER_POLICIES_ON:
        if (f"p.tablename = '{t}') = 1" not in pc or f"p.policyname = '{n}' AND p.permissive = 'PERMISSIVE' AND p.cmd = 'SELECT' AND p.roles = '{{{r}}}'"
                f" AND {pol_pred(t, n)})" not in pc):
            p.append(f'POL1: the post-check does not require policy {n} on {t} with its predicate')
    if "'reader_policies', (" not in pc or pc.count("  SELECT array_agg(e.key ORDER BY e.key) INTO bad FROM jsonb_each(v) e WHERE e.value IS DISTINCT FROM 'true'::jsonb;\n") != 1:
        p.append('POL1: reader_policies is not a must-hold key of the post-check')
    return p


def st_PR1(mig, apply_):
    """PR mode: the INCOMPLETE line is gone from the migration and the apply file"""
    return ['PR1: the INCOMPLETE line is still in the ' + w for w, t in (('migration', mig), ('apply file', apply_)) if 'INCOMPLETE' in t]


def st_PR3(measured=None):
    """PR mode (B-c2): cloud_deals_select_own's predicate has been measured on the dry-run database"""
    mp = getattr(M, 'MEASURED_DEALS_POLICY', None) if measured is None else measured
    if not mp:
        return ['PR3: cloud_deals_select_own\'s predicate is UNTRACED (model.MEASURED_DEALS_POLICY not transcribed yet)']
    ok = (isinstance(mp, dict) and set(mp) == {'qual', 'with_check', 'calls_log_line', 'sent_md5'}
          and isinstance(mp['qual'], str) and str(mp['calls_log_line']).strip() and re.fullmatch(r'[0-9a-f]{32}', str(mp['sent_md5'])))
    return [] if ok else [f'PR3: model.MEASURED_DEALS_POLICY is not (qual, with_check, calls_log_line, sent_md5): {mp}']


def st_PR2(fixture_path=None):
    """PR mode: the frame-v3 fixture has been captured (no _source.pending)"""
    f = os.path.join(REPO, FIXTURE_PATH if fixture_path is None else fixture_path)
    if not os.path.exists(f):
        return ['PR2: the frame-v3 fixture does not exist']
    fx = json.load(open(f, encoding='utf-8'))
    p = ['PR2: the frame-v3 fixture is still pending (_source.pending)'] if fx.get('_source', {}).get('pending') else []
    return p + ([] if fx.get('answers') else ['PR2: the frame-v3 fixture has no answers'])


def static_problems(mig, rollback, apply_, list_stmt=None, get_stmt=None, todo_stmt=None):
    list_stmt = NEW_LIST_STMT if list_stmt is None else list_stmt
    get_stmt = NEW_GET_STMT if get_stmt is None else get_stmt
    todo_stmt = NEW['_mcp_todo_call'] if todo_stmt is None else todo_stmt
    p = (st_EX1(mig) + st_PRE1(mig) + st_GR1(mig) + st_ABT1(list_stmt, get_stmt) + st_FR3(get_stmt) + st_RB2(rollback)
         + st_QR1(todo_stmt) + st_PRIV1(mig) + st_POL1(mig))
    for name, t in (('migration', mig), ('rollback', rollback)):
        if not re.search(r"\A(?:--[^\n]*\n|\n)*SET LOCAL lock_timeout = '3s';\n", t):
            p.append(f'the {name}: lock_timeout is not its first statement')
    if apply_.split(mig) != [apply_[:apply_.find(mig)], f"\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('{VERSION}', '{NAME}', ARRAY[]::text[]);\n"]:
        p.append('the apply file is not: comments, the migration once, the ledger INSERT')
    if 'cloud_deal_messages' in list_stmt + get_stmt or 'cloud_deal_files' in list_stmt + get_stmt:
        p.append('a new reader body names a retired table')
    if re.search(r'(?i)\bLIKE\b', re.findall(r'DO \$post4271m2\$.*?\$post4271m2\$;', mig, re.S)[0]):
        p.append('the post-check uses LIKE (exact text only)')
    for name, t in (('migration', mig), ('rollback', rollback), ('apply', apply_)):
        bad = sorted({hex(ord(c)) for c in t if (ord(c) > 126 and c != ELLIPSIS) or (ord(c) < 32 and c != '\n')})
        if bad:
            p.append(f'{name}: characters outside printable ASCII: {bad}')
    return p


STATIC_IDS = {'EX1_seven_bodies_extracted_each_edit_once': 'EX1', 'PRE1_precheck_md5s_equal_replay': 'PRE1',
              'GR1_new_functions_revoked_then_granted': 'GR1', 'ABT1_about_texts_match_step1_file_facts': 'ABT1',
              'FR3_fixture_file_matches_frame_v3': 'FR3', 'RB2_rollback_restores_seven_by_extraction': 'RB2',
              'QR1_inactive_refusal_owner_scoped_before_day_count': 'QR1',
              'PRIV1_retired_tables_no_api_privilege_any_kind': 'PRIV1', 'POL1_reader_policies_must_hold': 'POL1',
              'PR1_no_incomplete_line_at_pr': 'PR1', 'PR2_fixture_captured_at_pr': 'PR2', 'PR3_deals_policy_measured_at_pr': 'PR3'}
PR_PROBLEMS = lambda: st_PR1(MIG, APPLY) + st_PR2() + st_PR3()   # gen.py check --pr only
MIG_PROBLEMS = static_problems(MIG, ROLLBACK, APPLY)
if MIG_PROBLEMS:
    raise SystemExit('MIGRATION STATIC CHECKS RED:\n' + '\n'.join(MIG_PROBLEMS))
MIG_OUTS = {MIG_PATH: MIG, APPLY_PATH: APPLY, ROLLBACK_PATH: ROLLBACK}

WHAT = {
    'fixtures': 'the fixture alone (users fx4271-owner, fx4271-foreign; deals; messages and links written by the new writer; connections fx4271-conn-read, fx4271-conn-todos; one message on 22 deals).',
    'structure': 'the post-check and the catalogue facts of the applied M2 (reads only).',
    'controls-1': 'list predicates: one control per conjunct, the list halves of R5 and C-I1, list frame v1, one call through the list tool.',
    'controls-2': 'get predicates: one control per conjunct, the get halves of R5 and C-I1, deals_more, get frame v3, one call through the get tool.',
    'controls-3': 'C-I3 ceiling half (by INSERT), C-I4, read log (one row per get call), reads list, C-W3b, connect notice, C-W5d.',
    'controls-4': 'second send of the apply file (23505), rollback refusal and rollback then re-apply, C-I3 account-level half.',
    'controls-5': 'the mcp_connections writer-path set with both triggers installed, and the notice claim.',
    'cap': 'C-CAP: list cost independent of body size (bodies above 200,000 characters).',
    'capture': f'the capture SQL of {FIXTURE_PATH}: one fixture, both tools through declared calls; the final RAISE carries the answers.',
}
README_PARTS = {
    'title': f'BACKLOG-4272 (K2): harness of migration {VERSION} (message readers, M2)',
    'header_id': 'BACKLOG-4272 M2',
    'not_yet': ('The migration, its apply and rollback files are generated (PR1 cleared: their code equals the texts that ran on the\n'
                'dry-run database, `model.RUN_CODE_MD5`); the production post-check is `../backlog-4263-prod/postcheck-20261203110000.sql` (and `postcheck-final-m2.sql`). The frame-v3 fixture was filled by the `capture` stage on the dry-run\n'
                'database. The m2 foreign-rows fragment (`dryrun-foreign-rows.sql`) is retired, not written (review 77fc5361c §1): the\n'
                'fixture already carries a foreign owner with every row kind, and the two database-wide counts are negatively\n'
                'controlled by WP8n and CN2n in controls-6.'),
    'jest': 'broker-portal/__tests__/migrations/message-readers-4271.test.ts',
    'fixture_users': ('Fixture users and connections (invented, created and deleted inside each rolled-back call): `fx4271-owner`,\n'
                      '`fx4271-foreign`, connections `fx4271-conn-read` (`mcp:read`) and `fx4271-conn-todos`.\n\n'
                      'Fixture producers (real, through the kit\'s helper library): assign_member_addon (service_role), set_my_cloud_autosave,\n'
                      'cloud_upsert_deal, cloud_upsert_messages, cloud_tombstone, cloud_delete_deal, cloud_claim_install (the user);\n'
                      'mcp_register_client, mcp_authorize_begin, mcp_exchange_code (anon), mcp_authorize_view, mcp_authorize_approve (the user);\n'
                      'mcp_add_todo and mcp_get_message through the tools. Written directly (no SQL producer): the users, organization,\n'
                      'membership and plan rows, the release and write switches, the MCP settings for the call (`model.DIRECT_TABLES`).\n\n'
                      'SUBSTITUTE rows (no real producer can make them; each for the reviewer to rule):\n\n'
                      '| # | Row | Why | Where |\n|---|---|---|---|\n'
                      '| S1 | a message on a computer other than its deal\'s | the upload writer ties a message to its deal\'s computer | fixture: UPDATE cloud_messages.source_install_id |\n'
                      '| S2 | a linkless message with scope_reason \'all\' | no step-1 writer sets it | fixture: UPDATE scope_reason, then the real tombstone |\n'
                      '| S3 | a link in state \'suggested\' | the writer refuses review-queue rows | fixture: UPDATE cloud_message_links.link_state |\n'
                      '| S4 | a connection whose ceiling is \'all\' | approve inserts \'deal\'; the trigger forbids changing it | CI3: INSERT of a copy of K |\n'
                      '| S5 | the account level \'all\' | M1\'s gate refuses it | CI3b (DRY-RUN ONLY): trigger disabled, UPDATE |\n'
                      '| S6 | a read-log row without a deal | no step-1 writer logs one | RB1: INSERT |\n'
                      '| S7 | an OAuth client 31 days old | the register function stamps now() | WP8: UPDATE created_at |\n'
                      '| S8 | a removed message with a live link | the orphan rule removes a message only with its last link | fixture: UPDATE removed_at and scrub |\n'
                      '| S9 | an outdated notice (licensed, enabled, not entitled) | no producer sets an older or newer version | LP12, GP12: UPDATE notice_version |\n'
                      '| S10 | a message on the active computer linked to a deal of the other one | as S1 | fixture: UPDATE cloud_messages.source_install_id |\n'
                      '| S11 | a client of another ip, 31 days old (and one of the fixture\'s ip, 31 days old) | the register function stamps now() | WP8n (DRY-RUN ONLY): UPDATE created_at |\n'
                      '| S12 | a third user G outside fx_owners and a due notice of G\'s (address @example.test) | GoTrue writes users; the notice is written by an exchange of G\'s | CN2n (DRY-RUN ONLY): INSERT auth.users (replica), INSERT ai_app_connect_notices |\n\n'
                      '`model.DIRECT_TABLES` lists the rows the FIXTURE writes directly; rows units write directly are the substitutes above.'),
}
# C6: the static ids' implementing checks (gen.py check runs all of them: static_problems above)
STATIC_CHECKS = dict(STATIC_IDS)
MIGRATION_EXISTS = any(f.startswith(VERSION + '_') for f in os.listdir(os.path.join(REPO, 'supabase', 'migrations')))
# D3: the body of each database-wide function the database holds once M2 is applied: ai_app_notice_claim is M2's
# generated body; _mcp_prune_unused_clients is not replaced (its last definition, 20261118190000).
DBWIDE_BODIES = {'ai_app_notice_claim': body(NEW['ai_app_notice_claim']),
                 '_mcp_prune_unused_clients': body(statement(rd('supabase/migrations/20261118190000_backlog_4263_mcp_register_refresh_bounds.sql'), '_mcp_prune_unused_clients'))}
# The call a unit makes to a tool that catches 57014, as a unit body records it: the outcome is sticky (a later 'ok'
# never hides an earlier 'timeout' or error), and a 'timeout' ends the unit at once (its handler records the error).
def tool_call(fn, args):
    return (f"      wo := CASE WHEN wo IS NOT NULL AND wo <> 'ok' THEN wo ELSE (SELECT CASE WHEN (a ->> 'ok')::boolean THEN 'ok'\n"
            f"              ELSE coalesce(a ->> 'error', 'no answer') END FROM (SELECT public.{fn}({args}) AS a) q) END;\n"
            "      IF wo = 'timeout' THEN RAISE EXCEPTION 'tool answered timeout'; END IF;\n")


COMMITTING = {os.path.basename(APPLY_PATH): 'commits', os.path.basename(ROLLBACK_PATH): 'commits'}
# the fixture and unit bodies (bodies.py), built from this file's generated texts
B = _load('bodies4271m2', os.path.join(HERE, 'bodies.py'))
FIXTURE_BODIES, REAL_UNITS, MUTANT_BODIES, MUTANT_ANCHORS = B.build(globals())
M.FIXTURE_BODY = FIXTURE_BODIES
UNIT_BODIES = {None: UNIT_BODY, **REAL_UNITS}
ARGS = dict(here=HERE, rel=REL, version=VERSION, label='harness-m2', tag='4271m2', result_marker='M4272M2_RESULT',
            file_prefix=FILE_PREFIX, model=M, unit_body=UNIT_BODIES, what=WHAT, readme_parts=README_PARTS,
            static_checks=STATIC_CHECKS, migration_exists=MIGRATION_EXISTS, dbwide_bodies=DBWIDE_BODIES,
            extra_classes=COMMITTING,
            # K-3: the function bodies this folder installs (M2's new ones, the old ones its rollback restores, the triggers')
            generated_bodies=[*(body(NEW[n]) for n in SEVEN), *(body(OLD[n]) for n in SEVEN), *(body(t) for t in TRIGGER_FNS.values()), *MUTANT_BODIES],
            declared_mutants=tuple(B.DECLARED))
KIT = K.Kit(**ARGS)
HARNESSES, OUTS = KIT.HARNESSES, {**KIT.outs(), **MIG_OUTS}
_facts = json.loads(OUTS[f'{REL}/catalog-facts.json'])
_facts['measured_policy_source'] = {'file': PROD_GEN_PATH, 'md5': PROD_GEN_MD5,
                                    'policies': {k: MEASURED_POLICY_DRYRUN[k] for k in sorted(MEASURED_POLICY_DRYRUN)}}
OUTS[f'{REL}/catalog-facts.json'] = json.dumps(_facts, indent=2) + '\n'
CLASSES = {f'{FILE_PREFIX}{s}.sql': 'rolled_back' for s in M.STAGES}

class NotApplied(Exception):
    pass


def applied(name, before, after):
    """THE selftest helper (reviewer 77fc5361c §5): every selftest case of this folder builds its input through it. It
    refuses an input equal to the unmutated one (a hard failure: the case is counted neither red nor green) and prints
    MUTATION APPLIED otherwise. A case that only reads a state is a check, not a selftest case."""
    if before == after:
        raise NotApplied(name)
    print(f'MUTATION APPLIED {name}')
    return after


# Comments built from data (reviewer 77fc5361c §5): CM1 reads the folder's sources, CM2 the generated stage files. The two
# header lines of the apply and rollback texts interpolate constants only (VERSION, REL: no newline possible) and stay as
# written, because changing them would change the booked md5s of those files.
CM1_ALLOWED = {'APPLY = f"""-- apply-{VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)',
               'ROLLBACK = f"""-- rollback-{VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)'}
# an f-string whose text starts a '--' comment (at its start or after a newline) and interpolates a value after it
CM1_RE = re.compile(r'\bf("""|\'\'\'|"|\')(?:\s*|(?:(?!\1).)*?\\n\s*)--\s(?:(?!\1).)*?\{')


def comment_source_problems(sources=None):
    """CM1: no f-string in bodies.py or gen.py builds a '--' comment from a value, except bodies.sql_comment"""
    if sources is None:
        sources = {n: open(os.path.join(HERE, n), encoding='utf-8').read() for n in ('bodies.py', 'gen.py')}
    p = []
    for n, src in sources.items():
        lines = src.splitlines()
        if n == 'gen.py':   # the checks' own text (this block and its selftest) quotes the pattern it looks for
            a, b = src[:src.index('\nCM1_ALLOWED = ')].count('\n') + 1, src[:src.index('\ndef migration_selftest():')].count('\n') + 1
            lines = lines[:a] + [''] * (b - a) + lines[b:]
        for i, line in enumerate(lines, 1):
            if CM1_RE.search(line) and line.strip() not in CM1_ALLOWED:
                p.append(f'CM1: {n}:{i} builds a -- comment from a value outside sql_comment: {line.strip()[:120]}')
    return p


def comment_line_problems(h=None, comments=None):
    """CM2: every comment bodies.sql_comment made is one whole line of a generated stage file (a newline in its text
    would put the rest of it outside the comment, as SQL)"""
    h = HARNESSES if h is None else h
    comments = B.COMMENTS if comments is None else comments
    return [f'CM2: the generated comment {c.strip()[:100]!r} is not one whole line of any stage file' for c in sorted(set(comments))
            if '\n' in c or not any(('\n' + c + '\n') in t for t in h.values())]


def code_only_selftest():
    """PR1: the generated texts against the run texts, apart from comments (review 77fc5361c §6.2)"""
    fails = 0

    def case(name, problems, want_red):
        nonlocal fails
        ok = bool(problems) == want_red
        print(('ok   ' if ok else 'FAIL ') + ('red: ' if problems else 'green: ') + name + (f' -> {problems[0][:110]}' if problems else ''))
        fails += not ok
    base = {'migration': MIG, 'apply': APPLY, 'rollback': ROLLBACK}
    case('the texts as generated (READY_FOR_PR, no INCOMPLETE line)', run_text_problems(), False)
    old = "message_scope_max text NOT NULL DEFAULT 'deal'"
    case('one character of code changed in the migration', run_text_problems({**base, 'migration': applied(
        "the migration with 'deal' -> 'deaL' in its column default", MIG, MIG.replace(old, old.replace("'deal'", "'deaL'"), 1))}), True)
    case('one character of code changed in the rollback', run_text_problems({**base, 'rollback': applied(
        'the rollback with one character of code changed (SET NOT NULL -> SET NOT NULl)', ROLLBACK,
        ROLLBACK.replace('ALTER COLUMN cloud_deal_id SET NOT NULL;', 'ALTER COLUMN cloud_deal_id SET NOT NULl;', 1))}), True)
    case('a header comment of the rollback changed (its first NOT NULL is in a comment)', run_text_problems({**base, 'rollback': applied(
        'the rollback with one character of a comment changed', ROLLBACK, ROLLBACK.replace('NOT NULL', 'NOT NULl', 1))}), False)
    case('comments only changed in the apply file (a new comment line, a header comment rewritten)', run_text_problems({**base, 'apply': applied(
        'the apply file with comments added and changed', APPLY, '-- an added comment line\n' + APPLY.replace('Send this file as one call.', 'Send it as one call.', 1))}), False)
    case('the INCOMPLETE line put back into the migration (a comment: code unchanged)', run_text_problems({**base, 'migration': applied(
        'the INCOMPLETE line added to the migration', MIG, MIG.replace('--\n', INCOMPLETE_LINE + '--\n', 1))}), False)
    i = MIG.index('$fn$') + 4
    case('a comment inside a dollar-quoted body changed (part of prosrc: code)', run_text_problems({**base, 'migration': applied(
        'a comment added inside the first function body', MIG, MIG[:i] + '\n-- inside the body' + MIG[i:])}), True)
    lit0 = "SELECT '-- not a comment' AS a; -- a comment\n"
    case("'--' inside a string literal is code", [] if code_only(lit0) != code_only(applied(
        "the literal's '--' text changed", lit0, lit0.replace('-- not', '-- NOT'))) else ['x'], False)
    case('E-string with an escaped quote before a --', [] if code_only("SELECT E'a\\' -- b';\n") == "SELECT E'a\\' -- b';\n" else ['the scanner cut inside the literal'], False)
    return fails


def measured_text_selftest():
    """the standing rule: a measured stage's text changed without a RESEND entry is red; a RESEND entry whose text still
    matches is red; the folder as committed is green"""
    fails = 0
    red0 = measured_text_problems()[0]
    print(('ok   ' if not red0 else 'FAIL ') + f'measured-text check green on the folder as generated ({len(red0)} problems)')
    fails += bool(red0)
    f = f'{FILE_PREFIX}controls-1.sql'
    h = {**HARNESSES, f: applied('controls-1 (measured) changed by one comment line, no RESEND entry', HARNESSES[f], HARNESSES[f] + '-- x\n')}
    pr = [x for x in measured_text_problems(h)[0] if 'controls-1 was sent at' in x]
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'a measured stage changed without being declared' + (f' -> {pr[0][:110]}' if pr else ''))
    fails += not pr
    f = f'{FILE_PREFIX}mutants-3.sql'
    h = {**HARNESSES, f: applied('mutants-3 (sent, dry-run only) changed, no RESEND entry', HARNESSES[f], HARNESSES[f].replace('\n', '\n\n', 1))}
    pr = [x for x in measured_text_problems(h)[0] if 'mutants-3 was sent at' in x]
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'a sent dry-run-only stage changed without being declared' + (f' -> {pr[0][:110]}' if pr else ''))
    fails += not pr
    rs = dict(getattr(M, 'RESEND', {}))
    pr = [x for x in measured_text_problems(resend=applied('structure declared in RESEND while its text equals the sent text', rs,
                                                           {**rs, 'structure': 'selftest'}))[0] if 'structure is declared in RESEND' in x]
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'a declared stage whose text still matches' + (f' -> {pr[0][:110]}' if pr else ''))
    fails += not pr
    if rs:
        s0 = sorted(rs)[0]
        pr = [x for x in measured_text_problems(resend=applied(f'{s0} taken out of RESEND (its text differs from the sent one)', rs,
                                                               {k: v for k, v in rs.items() if k != s0}))[0] if f'{s0} was sent at' in x]
        print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + f'a stale stage ({s0}) taken out of RESEND' + (f' -> {pr[0][:110]}' if pr else ''))
        fails += not pr
    return fails


def comment_selftest():
    fails = 0
    green = comment_source_problems() + comment_line_problems()
    print(('ok   ' if not green else 'FAIL ') + f'comment checks green on the folder as generated ({len(green)} problems)')
    fails += bool(green)
    # red: the LPm11 anchor comment split by the newline its anchor begins with (the 42601 of 2026-12-04, mutants-1)
    f = f'{FILE_PREFIX}mutants-1.sql'
    line = next(c for c in B.COMMENTS if 'its control: LP11_messages_upload_gate' in c)
    h = dict(HARNESSES)
    h[f] = applied('the LPm11 anchor comment split by a newline (mutants-1, in memory)', HARNESSES[f],
                   h[f].replace(line, line.replace('-- mutant anchor: OR (', '-- mutant anchor:\n     OR (', 1), 1))
    pr = [x for x in comment_line_problems(h) if "'messages_upload')" in x]
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'a comment split by a newline' + (f' -> {pr[0][:120]}' if pr else ''))
    fails += not pr
    # green: an anchor that begins with a newline, through the helper, stays one line
    a0 = "OR (v_st -> 'entitled') IS DISTINCT FROM to_jsonb(true)"
    a1 = applied('an anchor beginning with a newline, given to sql_comment', a0, '\n     ' + a0)
    n_before = len(B.COMMENTS)
    out = B.sql_comment(f'mutant anchor: {a1}; its control: x')
    del B.COMMENTS[n_before:]
    ok = out.count('\n') == 1 and out.endswith('\n') and a0 in out
    print(('ok   green: ' if ok else 'FAIL ') + f'sql_comment keeps it one line: {out.strip()[:90]!r}')
    fails += not ok
    # red: an f-string comment built from a value outside the helper
    src = open(os.path.join(HERE, 'bodies.py'), encoding='utf-8').read()
    bad = applied('an f-string comment from a value added to bodies.py (in memory)', src,
                  src.replace('\nOFF = (', '\nX = f"        -- tables {RLS_TABLES}\\n"\nOFF = (', 1))
    pr = comment_source_problems({'bodies.py': bad})
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'a comment built outside sql_comment' + (f' -> {pr[0][:120]}' if pr else ''))
    fails += not pr
    # the helper refuses an unchanged input (its own refusal path, expected here)
    try:
        applied('the helper refusal path', 'x', 'x')
        print('FAIL the selftest helper accepted an unchanged input')
        fails += 1
    except NotApplied:
        print('ok   refused: the selftest helper refuses an unchanged input')
    return fails


def migration_selftest():
    """the migration's static checks, each made to fail on purpose (the mutation proven applied first)"""
    fails = 0

    def red(name, problems, want):
        nonlocal fails
        hit = [x for x in problems if want in x]
        print(('ok   red: ' if hit else 'FAIL not red by its rule: ') + name + (f' -> {hit[0]}' if hit else f' ({len(problems)} other problems)'))
        fails += not hit

    def mut(text, old, new, name):
        if text.count(old) != 1:
            raise NotApplied(f'{name}: {text.count(old)} matches')
        return applied(f'{name}: {old.strip()[:90]!r}', text, text.replace(old, new))
    base = static_problems(MIG, ROLLBACK, APPLY)
    print(('ok   ' if not base else 'FAIL ') + f'generated migration, apply and rollback green ({len(base)} problems)')
    fails += bool(base)
    # an anchor that matches twice stops the generation
    dup = applied('the mcp_get_message R1 anchor present twice in the extracted text', OLD['mcp_get_message'],
                  OLD['mcp_get_message'] + '-- ' + EDITS['mcp_get_message'][0][1] + '\n')
    try:
        apply_edits(dup, EDITS['mcp_get_message'], 'mcp_get_message')
        print('FAIL not red by its rule: an anchor matching twice did not stop the generation')
        fails += 1
    except SystemExit as e:
        print(f'ok   red: an anchor matching twice stops the generation -> {str(e)[:100]}')
    # the about texts: the deleted file sentence put back
    sent = 'Files are listed by name, type and size only; their contents cannot be read. '
    red('the list about text with its file sentence restored',
        st_ABT1(mut(NEW_LIST_STMT, 'cc is shown by get_message only;', sent + 'cc is shown by get_message only;', 'list about: file sentence restored'), NEW_GET_STMT),
        'the list about text names files')
    red('the get about text with "file names" restored',
        st_ABT1(NEW_LIST_STMT, mut(NEW_GET_STMT, 'senders and recipients were written', 'senders, recipients and file names were written', 'get about: file names restored')),
        'the get about text names files')
    # a function without its REVOKE
    rv = 'REVOKE ALL ON FUNCTION public.mcp_get_message(text, bytea, text, text, integer) FROM PUBLIC, anon, authenticated, service_role;\n'
    red('mcp_get_message without its REVOKE', st_GR1(mut(MIG, rv, '', 'REVOKE of mcp_get_message removed')), 'GR1: mcp_get_message is not followed by REVOKE ALL')
    red('a trigger function granted to anon',
        st_GR1(mut(MIG, 'REVOKE ALL ON FUNCTION public._mcp_connection_scope_fixed() FROM PUBLIC, anon, authenticated, service_role;\n',
                   'REVOKE ALL ON FUNCTION public._mcp_connection_scope_fixed() FROM PUBLIC, anon, authenticated, service_role;\n'
                   'GRANT EXECUTE ON FUNCTION public._mcp_connection_scope_fixed() TO anon;\n', 'GRANT to anon added')),
        'GR1: _mcp_connection_scope_fixed grants')
    # computer_not_active never for another account's item: the owner scope of the lookup, and the FOUND gate
    t = NEW['_mcp_todo_call']
    red('the item lookup without its owner scope', st_QR1(mut(t, ' AND t.owner_user_id = g.user_id /*OWN:inactive_item*/', '', 'item owner scope removed')),
        '(OWN:inactive_item)')
    red('the deal lookup without its owner scope', st_QR1(mut(t, 'WHERE d.owner_user_id = g.user_id /*OWN:inactive_deal*/\n     AND ', 'WHERE ', 'deal owner scope removed')),
        '(OWN:inactive_deal)')
    red('the refusal without the FOUND gate', st_QR1(mut(t, 'IF FOUND AND public._cloud_install_inactive', 'IF public._cloud_install_inactive', 'FOUND gate removed')),
        'limited to a deal found among')
    red('the refusal logged with its own outcome', st_QR1(mut(t, "_mcp_finish(g.call_id, 'refused', 0, v_t0);\n    RETURN public._mcp_refuse('computer_not_active')",
                                                             "_mcp_finish(g.call_id, 'computer_not_active', 0, v_t0);\n    RETURN public._mcp_refuse('computer_not_active')", 'outcome changed')),
        "finish 'refused'")
    # M2-2: the post-check narrowed to SELECT only, or without the column privileges -> PRIV1 red
    red('the retired-table check narrowed to SELECT', st_PRIV1(mut(MIG, f"has_table_privilege('authenticated', 'public.cloud_deal_files', '{TABLE_PRIVS}')",
                                                                  "has_table_privilege('authenticated', 'public.cloud_deal_files', 'SELECT')", 'narrowed to SELECT')),
        'PRIV1: the post-check does not fail on every privilege of authenticated on public.cloud_deal_files')
    red('the retired-table check without column privileges', st_PRIV1(mut(MIG, f" OR has_any_column_privilege('anon', 'public.cloud_deal_messages', '{COLUMN_PRIVS}')", '', 'column privileges dropped')),
        'PRIV1: the post-check does not fail on every privilege of anon on public.cloud_deal_messages')
    # policies: the predicate only reported, or widened -> POL1 red
    red('a reader policy predicate not required', st_POL1(mut(MIG, f" AND {pol_pred('cloud_messages', 'cloud_messages_select_own')})\n                         AND (SELECT count(*) FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = 'cloud_message_links'",
                                                              " AND p.with_check IS NULL)\n                         AND (SELECT count(*) FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = 'cloud_message_links'", 'qual dropped for cloud_messages')),
        'POL1: the post-check does not require policy cloud_messages_select_own')
    red('reader policies reported, not required', st_POL1(mut(MIG, "e.value IS DISTINCT FROM 'true'::jsonb;\n  IF bad IS NOT NULL THEN\n    RAISE EXCEPTION 'POST-CHECK",
                                                             "e.value IS DISTINCT FROM 'true'::jsonb AND e.key <> 'reader_policies';\n  IF bad IS NOT NULL THEN\n    RAISE EXCEPTION 'POST-CHECK", 'policies made report-only')),
        'POL1: reader_policies is not a must-hold key')
    # M2-8: PR mode
    _clean = ''.join(l for l in MIG.splitlines(True) if 'INCOMPLETE' not in l)
    red('the INCOMPLETE line present at PR time', st_PR1(applied('the INCOMPLETE line added to the migration without it', _clean, _clean + INCOMPLETE_LINE), ''),
        'PR1: the INCOMPLETE line is still in the migration')
    # PR2: the fixture marked pending again, in a temporary copy (the real file is captured; never edited here)
    import tempfile
    with tempfile.TemporaryDirectory() as _td:
        _fx = json.load(open(os.path.join(REPO, FIXTURE_PATH), encoding='utf-8'))
        _f0 = json.dumps(_fx)
        _fx['_source'] = {**_fx.get('_source', {}), 'pending': True}
        _tp = os.path.join(_td, 'fixture.json')
        open(_tp, 'w', encoding='utf-8').write(applied('the fixture pending at PR time (a temporary copy with _source.pending true)', _f0, json.dumps(_fx)))
        red('the fixture pending at PR time', st_PR2(_tp), 'PR2: the frame-v3 fixture is still pending')
        _fx['_source'].pop('pending')
        _fx['answers'] = {}
        open(_tp, 'w', encoding='utf-8').write(applied('the fixture captured with no answers (a temporary copy)', _f0, json.dumps(_fx)))
        red('the fixture with no answers', st_PR2(_tp), 'PR2: the frame-v3 fixture has no answers')
    # B-c1: the marker lines must each be present once; a second begin marker, or the literal outside the block, stops it
    for name, text in (('a second begin marker', _PROD_GEN.replace('\n# >>> MEASURED_DRYRUN\n', '\n# >>> MEASURED_DRYRUN\n# >>> MEASURED_DRYRUN\n', 1)),
                       ('the end marker removed', _PROD_GEN.replace('\n# <<< MEASURED_DRYRUN\n', '\n', 1))):
        applied(f'{name} (in memory, prod generator text)', _PROD_GEN, text)
        try:
            measured_policy_block(text)
            print(f'FAIL not red by its rule: {name}')
            fails += 1
        except SystemExit as e:
            print(f'ok   red: {name} -> {e}')
    # B-c1: a policy name absent from K1's measured block stops the generation
    _k0 = sorted(MEASURED_POLICY_DRYRUN)
    _saved = MEASURED_POLICY_DRYRUN.pop('cloud_message_links.cloud_message_links_select_own')
    applied('cloud_message_links_select_own removed from the measured block (in memory)', _k0, sorted(MEASURED_POLICY_DRYRUN))
    try:
        policy_text('cloud_message_links', 'cloud_message_links_select_own')
        print('FAIL not red by its rule: an absent measured policy did not stop the generation')
        fails += 1
    except SystemExit as e:
        print(f'ok   red: an absent measured policy stops the generation -> {e}')
    finally:
        MEASURED_POLICY_DRYRUN['cloud_message_links.cloud_message_links_select_own'] = _saved
    red('the deals policy unmeasured at PR time', st_PR3(measured=applied('MEASURED_DEALS_POLICY emptied (in memory)', M.MEASURED_DEALS_POLICY, {})),
        'PR3: cloud_deals_select_own')
    red('a measurement without its calls.log line', st_PR3(measured=applied('MEASURED_DEALS_POLICY without its calls.log line (in memory)',
        M.MEASURED_DEALS_POLICY, {**M.MEASURED_DEALS_POLICY, 'calls_log_line': ''})), 'PR3: model.MEASURED_DEALS_POLICY is not')
    return fails


def bodies_selftest():
    """the folder's own bodies: each mutant's anchor matches once and changes the text; the kit's rules go red on a
    deliberate violation in a real body"""
    fails = 0
    # (each mutant's anchor matching once is a state of the generated texts, asserted by bodies.reader_mut while
    # generating: not a selftest case)
    # an anchor matching twice stops the mutant build (bodies.reader_mut)
    src = body(NEW['_mcp_r_list_deal_messages'])
    a = 'x.removed_at IS NULL /*LIVE:lm_msg*/'
    dup = applied('the LPm04 anchor present twice in the list body (in memory)', src, src + '-- ' + a + '\n')
    try:
        B.reader_mut('LPm04', dup, [(a, 'true /*LIVE:lm_msg*/')])
        print('FAIL not red by its rule: a twice-matching anchor')
        fails += 1
    except AssertionError as e:
        print(f'ok   red: a twice-matching anchor stops the mutant build -> {e}')
    # an undeclared helper call: LW1 without its CALLS_TRAPPING declaration
    k = K.Kit(**{**ARGS, 'model': K._with(M, CALLS_TRAPPING=applied('LW1_list_tool_logs_listed_deal removed from CALLS_TRAPPING (its body calls pg_temp.lst)',
        M.CALLS_TRAPPING, {u: v for u, v in M.CALLS_TRAPPING.items() if u != 'LW1_list_tool_logs_listed_deal'}))})
    pr = [x for x in k.stage_problems(k.HARNESSES) if 'LW1_list_tool_logs_listed_deal' in x and 'mcp_list_deal_messages' in x]
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'an undeclared helper call in a real unit' + (f' -> {pr[0]}' if pr else ''))
    fails += not pr
    # a RETURN in a real unit
    f = f'{FILE_PREFIX}controls-2.sql'
    blk = KIT.unit('GP00_returned_when_a_link_satisfies_every_conjunct')
    o_ = "        res := pg_temp.pass("
    if HARNESSES[f].count(blk) != 1 or blk.count(o_) != 1:
        raise NotApplied('RETURN in GP00: its block or its pass line is not there once')
    h = dict(HARNESSES)
    h[f] = applied('RETURN; written into the real unit GP00_returned_when_a_link_satisfies_every_conjunct', HARNESSES[f],
                   h[f].replace(blk, blk.replace(o_, '        RETURN;\n' + o_), 1))
    pr = [x for x in KIT.stage_problems(h) if 'U1' in x and 'GP00' in x]
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'a RETURN in a real unit' + (f' -> {pr[0]}' if pr else ''))
    fails += not pr
    return fails


def folder_selftest(green_ok=False):
    """C2 on this folder's own declarations: a declared unit calling its tool is accepted; the same call from the unit
    with its declaration removed is red; a 'timeout' outcome (and a missing one) reads NOT OK"""
    fails = 0
    pick = 'LW1_list_tool_logs_listed_deal'
    fn = M.CALLS_TRAPPING[pick][0]
    f = f'{FILE_PREFIX}{next(s for s in M.STAGES if pick in M.STAGE_UNITS[s])}.sql'
    blk = KIT.unit(pick)
    call = tool_call(fn, "NULL::text, NULL::bytea, NULL::text, NULL::text, NULL::text, NULL::text, 1, NULL::text")
    ph = "      RAISE EXCEPTION 'undo-unit';\n"   # every unit holds it once, right before its handler
    if HARNESSES[f].count(blk) != 1 or blk.count(ph) != 1 or 'pg_temp.lst(' not in blk:
        raise NotApplied(f'the {fn} call in {pick}: its block is not there once')
    h = dict(HARNESSES)
    h[f] = applied(f'the {fn} call written into the declared unit {pick}', HARNESSES[f], h[f].replace(blk, blk.replace(ph, call + ph), 1))
    pr = [x for x in KIT.stage_problems(h) if pick in x or fn in x]
    print(('ok   ' if not pr else 'FAIL ') + f'declared unit {pick} calling {fn} is accepted ({len(pr)} problems)')
    fails += bool(pr)
    und = K.Kit(**{**ARGS, 'model': K._with(M, CALLS_TRAPPING=applied(f'{pick} removed from CALLS_TRAPPING', M.CALLS_TRAPPING,
                                                                       {k: v for k, v in M.CALLS_TRAPPING.items() if k != pick}))})
    ublk = und.unit(pick)
    hu = dict(und.HARNESSES)
    hu[f] = applied(f'the same call written into {pick} without its declaration', und.HARNESSES[f], hu[f].replace(ublk, ublk.replace(ph, call + ph), 1))
    pr = [x for x in und.stage_problems(hu) if f'calls {fn}, which catches 57014, without being declared' in x]
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + f'undeclared unit {pick} calling {fn}' + (f' -> {pr[0]}' if pr else ''))
    fails += not pr
    mode = next(m for m in KIT.MODES if pick in KIT.expected_units(m))
    for outcome, want in (('ok', 'OK'), ('timeout', 'NOT OK'), (None, 'NOT OK')):
        r = {'mode': mode, 'scaffold': False, 'rollback_part': 'ok', 'fixture': {'res': 'ok', 'ms': 3}}
        for u in KIT.expected_units(mode):
            r['unit:' + u] = {'res': 'PASS', 'ms': 5}
            if u in KIT.calls_trapping:
                r['unit:' + u]['wrapper_outcome'] = 'ok'
            if u in KIT.dbwide:
                r['unit:' + u]['other_owners_rows'] = 0
        r0 = json.dumps(r)
        if outcome is None:
            del r['unit:' + pick]['wrapper_outcome']
        else:
            r['unit:' + pick]['wrapper_outcome'] = outcome
        if outcome != 'ok':   # 'ok' is the green twin: the canned answer as the stage gives it
            applied(f'{pick} tool outcome {outcome!r} in a canned {mode} answer', r0, json.dumps(r))
        raw = json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {KIT.result_marker} ' + json.dumps(r) + '\nCONTEXT:  x'}) + '\nkt-sql: HTTP 400\n'
        _l, got = KIT.report(raw, mode)
        want = 'OK' if green_ok and outcome == 'timeout' else want
        print(('ok   ' if got == want else 'FAIL ') + f'report {mode}: {pick} tool outcome {outcome!r}: {got}, expected {want}')
        fails += got != want
    return fails


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['check']:
        if a[1:] not in ([], ['--pr']):
            raise SystemExit(f'unknown arguments {a}')
        bad = []
        if not call_shape.gen_check(HERE, {'harness-m2-fixtures.sql': 'rolled_back', 'harness-m2-structure.sql': 'rolled_back', 'harness-m2-controls-1.sql': 'rolled_back', 'harness-m2-controls-2.sql': 'rolled_back', 'harness-m2-controls-3.sql': 'rolled_back', 'harness-m2-controls-4.sql': 'rolled_back', 'harness-m2-controls-5.sql': 'rolled_back', 'harness-m2-controls-6.sql': 'rolled_back', 'harness-m2-mutants-1.sql': 'rolled_back', 'harness-m2-mutants-2.sql': 'rolled_back', 'harness-m2-mutants-3.sql': 'rolled_back', 'harness-m2-mutants-4.sql': 'rolled_back', 'harness-m2-mutants-5.sql': 'rolled_back', 'harness-m2-mutants-6.sql': 'rolled_back', 'harness-m2-cap.sql': 'rolled_back', 'harness-m2-capture.sql': 'rolled_back', 'apply-20261203110000.sql': 'commits', 'rollback-20261203110000.sql': 'commits'}):
            bad.append('call shape (folder)')
        if KIT.CALL_CLASSES != {**CLASSES, **COMMITTING} or {**CLASSES, **COMMITTING} != {'harness-m2-fixtures.sql': 'rolled_back', 'harness-m2-structure.sql': 'rolled_back', 'harness-m2-controls-1.sql': 'rolled_back', 'harness-m2-controls-2.sql': 'rolled_back', 'harness-m2-controls-3.sql': 'rolled_back', 'harness-m2-controls-4.sql': 'rolled_back', 'harness-m2-controls-5.sql': 'rolled_back', 'harness-m2-controls-6.sql': 'rolled_back', 'harness-m2-mutants-1.sql': 'rolled_back', 'harness-m2-mutants-2.sql': 'rolled_back', 'harness-m2-mutants-3.sql': 'rolled_back', 'harness-m2-mutants-4.sql': 'rolled_back', 'harness-m2-mutants-5.sql': 'rolled_back', 'harness-m2-mutants-6.sql': 'rolled_back', 'harness-m2-cap.sql': 'rolled_back', 'harness-m2-capture.sql': 'rolled_back', 'apply-20261203110000.sql': 'commits', 'rollback-20261203110000.sql': 'commits'}:
            bad.append('CALL_CLASSES differ from the classes written in check')
        disk = {k: open(os.path.join(REPO, k), encoding='utf-8').read() for k in OUTS if os.path.exists(os.path.join(REPO, k))}
        on_disk = {k[len(REL) + 1:]: v for k, v in disk.items() if k[len(REL) + 1:] in HARNESSES}
        sp = (KIT.stage_problems(on_disk) + KIT.stage_problems(HARNESSES) + KIT.partition_problems() + KIT.partition_problems(h=on_disk)
              + KIT.static_problems() + KIT.dbwide_problems() + KIT.answer_problems() + KIT.body_problems() + KIT.readme_problems()
              + KIT.folder_problems() + comment_source_problems() + comment_line_problems() + run_text_problems()
              + measured_text_problems()[0] + model_name_problems() + collate_literal_problems())
        for x in measured_text_problems()[1]:
            print(x)
        _gp, _gn = run_text_git_problems()
        sp += _gp
        print(_gn)
        for x in sp:
            print('STAGE ' + x)
        bad += ['stage rules'] if sp else []
        stale = [k for k in OUTS if disk.get(k) != OUTS[k]]
        extra = sorted(f for f in os.listdir(HERE) if f.endswith('.sql') and f not in HARNESSES and f not in COMMITTING)
        if extra:
            bad.append(f'.sql files not generated here: {extra}')
        print(f"stages {len(KIT.STAGES)} ({len(HARNESSES)} files); planned ids {len(M.PLANNED)} "
              f"({sum(1 for v in M.PLANNED.values() if v[0] == 'mutant')} mutants, {len(M.STAGE_UNITS['static'])} static); "
              f"estimates max {max(KIT.estimate_ms(s) for s in KIT.STAGES)} ms (budget {K.STAGE_BUDGET_MS})")
        for s in KIT.STAGES:
            tr = sorted({fn for u in KIT.units_of(s) for fn in KIT.calls_trapping.get(u, [])})
            dw = sorted({KIT.dbwide[u] for u in KIT.units_of(s) if u in KIT.dbwide})
            print(f'  {s:11} class {KIT.stage_class(s):12} est {KIT.estimate_ms(s):5} ms  units {len(KIT.units_of(s)):2}'
                  + (f'  calls {", ".join(tr)}' if tr else '') + (f'  database-wide {", ".join(dw)}' if dw else ''))
        print(f"deployed functions that catch 57014 (derived): {len(K.TRAPPING)}: {', '.join(K.TRAPPING)}")
        print(f'migration file present: {MIGRATION_EXISTS}; static ids with a check: {len(STATIC_CHECKS)}/{len(M.STAGE_UNITS["static"])}')
        print('differs: ' + ', '.join(stale) if stale else 'all generated files match')
        pr = PR_PROBLEMS() + KIT.pr_problems() + [f'stale stage text: {s} (RESEND)' for s in getattr(M, 'RESEND', {})]
        for x in pr:
            print(('PR ' if a[1:] == ['--pr'] else 'WARNING (fails `gen.py check --pr`): ') + x)
        if a[1:] == ['--pr'] and pr:
            bad.append('not ready for the PR')
        if bad:
            print('NOT OK: ' + '; '.join(bad))
        sys.exit(1 if stale or bad else 0)
    if a[:1] == ['selftest']:
        green_ok = a[1:2] == ['--control-green-ok']
        if a[1:] not in ([], ['--control-green-ok']):
            raise SystemExit(f'unknown arguments {a}')
        ff = 0
        for case in (migration_selftest, bodies_selftest, lambda: folder_selftest(green_ok), comment_selftest, code_only_selftest, measured_text_selftest,
                     ported_selftest):
            try:
                ff += case()
            except NotApplied as e:
                print(f'FAIL MUTATION NOT APPLIED {e}')
                ff += 1
        kf = KIT.selftest(green_ok=green_ok)
        print(f'folder cases (migration and C2): {"OK" if not ff else f"{ff} FAILED"}')
        sys.exit(1 if ff or kf else 0)
    if a[:1] == ['report']:
        lines, v = KIT.report(open(a[1], encoding='utf-8').read(), a[2] if len(a) > 2 else '')
        print('\n'.join(lines))
        sys.exit({'OK': 0, 'CUT': 2}.get(v, 1))
    if a[:1] == ['verdict']:
        lines, v = KIT.verdict([open(f, encoding='utf-8').read() for f in a[1:]])
        print('\n'.join(lines))
        sys.exit({'OK': 0, 'CUT': 2}.get(v, 1))
    if a:
        raise SystemExit(f'unknown arguments {a}')
    _sp = KIT.stage_problems(HARNESSES) + KIT.partition_problems()
    if _sp:
        raise SystemExit('STAGE CHECKS RED:\n' + '\n'.join(_sp))
    for k, v in OUTS.items():
        with open(os.path.join(REPO, k), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(v)
    print(f'wrote {len(OUTS)} files')
