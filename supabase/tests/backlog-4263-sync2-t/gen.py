#!/usr/bin/env python3
"""BACKLOG-4263 sync 2.49, P9 (migration T-S 20261123140000): test-project files, generated from the migration text.

  apply-20261123140000.sql     the migration text unchanged + its ledger row, in one transaction
  rollback-20261123140000.sql  drops what T-S created, puts back the call-log tool CHECK, removes the ledger row; one
                               transaction; RAISEs unless its post-check holds
  harness-t.sql                TEST DATABASE ONLY, run AFTER T-S is applied. One call that ends in RAISE (nothing is
                               kept): guard, applied check, helpers and fixtures (lib/), the controls (lib/controls.sql),
                               each control's mutants (proven applied first), the rollback file, then RAISE with every
                               result.

`python3 gen.py`          writes these files
`python3 gen.py check`    fails when a written file differs from what the migration gives now, or a mutant fragment
                          does not match exactly once (MUTATION NOT APPLIED); prints MUTATION APPLIED for each mutant
`python3 gen.py report <kt-sql output> [full|controls|mutants]`  reads one call's result (the call names its mode)
`python3 gen.py report-split <controls output> <mutants output>`  the verdict of the two split calls together
`python3 gen.py report-fixtures <kt-sql output>`  reads harness-t-fixtures.sql's result: OK / NOT OK
`python3 gen.py selftest`  report() on canned outputs in both transport shapes and on a real captured kt-sql output;
                          `selftest --control-green-ok` is its control (must fail)
"""
import hashlib
import importlib.util
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4263-sync2-t'
T_NAME = '20261123140000_backlog_4263_mcp_message_tools.sql'
T_PATH = f'supabase/migrations/{T_NAME}'
T_VERSION, T_LEDGER = T_NAME[:14], T_NAME[15:-4]
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()

# Not applicable after 20261203100000 (declared): every stage file's guard gains ONE refusal once the ledger holds
# that version (the message layout replaced what these stages test). M1_HUNK is the only difference from the files as
# they ran; selftest proves new bytes minus the hunk = OLD_MD5.
M1_VERSION = '20261203100000'
M1_MARKER = 'H4263T_LATER'
M1_HUNK = (f"  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{M1_VERSION}') THEN\n"
           f"    RAISE EXCEPTION '{M1_MARKER} %', jsonb_build_object('later_version', '{M1_VERSION}');\n  END IF;\n")
# md5 of each stage file as it ran (the run record), before the guard refusal was added
M1_OLD_MD5 = {
    "harness-t-controls.sql": "8aca5f613c9ba00ee4b42fbd653ac3c1",
    "harness-t-fixtures.sql": "4fca70ea22c2c838fd4681a4557d70da",
    "harness-t-mutants.sql": "7362b6035e32f971f90042b6e65c1122",
    "harness-t-structure.sql": "dc0e4870df731d7dc69d2a74b855da67",
    "harness-t.sql": "b892069f3d6f329fdcfffaa60b7fab8e",
}
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
T = rd(T_PATH)
LIB = {n: rd(f'{REL}/lib/{n}.sql') for n in ('helpers', 'fixtures', 'controls')}
_rspec = importlib.util.spec_from_file_location('roles4263t', os.path.join(HERE, 'roles.py'))
roles = importlib.util.module_from_spec(_rspec)
_rspec.loader.exec_module(roles)
_cspec = importlib.util.spec_from_file_location('casts4263t', os.path.join(HERE, 'casts.py'))
casts = importlib.util.module_from_spec(_cspec)
_cspec.loader.exec_module(casts)
_spec = importlib.util.spec_from_file_location('answers4263t', os.path.join(HERE, 'answers.py'))
answers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(answers)
GUARD_B = "md5(u.id::text) = '53a385187695375e2e8695625a20a77a'"  # the reserved test account (same marker as backlog-4263-prod)
READERS = ('_mcp_r_list_deal_messages', '_mcp_r_get_message')
OLD_TOOLS = ['get_status', 'list_deals', 'get_deal', 'get_deal_checklists', 'list_all_deals', 'update_todo', 'add_todo',
             'remove_todo', 'restore_todo', 'find_people', 'list_todos']
NEW_TOOLS = ['list_deal_messages', 'get_message']


def unit(name):
    """(CREATE statement, body, signature) of one function of T."""
    start = f'CREATE OR REPLACE FUNCTION public.{name}('
    assert T.count(start) == 1, name
    i = T.index(start)
    b0 = T.index('AS $fn$', i) + len('AS $fn$')
    b1 = T.index('$fn$;', b0)
    sig = re.search(r'REVOKE ALL ON FUNCTION (public\.' + re.escape(name) + r'\([^)]*\))', T[b1:]).group(1)
    return T[i:b1 + 5], T[b0:b1], sig


FUNCS = [m.group(1) for m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.(\w+)\(', T, re.M)]
assert len(FUNCS) == 9, FUNCS
SIGS = {f: unit(f)[2] for f in FUNCS}
BODY_MD5 = {f: md5(unit(f)[1]) for f in FUNCS}
for t in LIB.values():
    assert '$mu' not in t


def _args(text, i):
    """Top-level argument count of the call whose '(' is at text[i] (quotes and dollar quotes respected)."""
    d, j, n, empty = 0, i, 0, True
    while True:
        c = text[j]
        if c == "'":
            j = text.index("'", j + 1)
            while text[j + 1:j + 2] == "'":
                j = text.index("'", j + 2)
        elif c == '$' and re.match(r'\$[A-Za-z_]*\$', text[j:]):
            tag = re.match(r'\$[A-Za-z_]*\$', text[j:]).group(0)
            j = text.index(tag, j + len(tag)) + len(tag) - 1
        elif c in '([':
            d += 1
        elif c in ')]':
            d -= 1
            if d == 0:
                return 0 if empty else n + 1
        elif c == ',' and d == 1:
            n += 1
        if d >= 1 and j > i and not c.isspace():
            empty = False
        j += 1


def arity_problems(text):
    """Every pg_temp.<name>( call whose argument count differs from its definition (VARIADIC: at least)."""
    defs = {}
    for m in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\(', text):
        k = _args(text, m.end() - 1)
        var = 'VARIADIC' in text[m.end():text.index(')', m.end())]
        assert m.group(1) not in defs, m.group(1)
        defs[m.group(1)] = (k, var)
    bad = []
    for m in re.finditer(r'(?<!FUNCTION )pg_temp\.(\w+)\(', text):
        name = m.group(1)
        if name not in defs:
            bad.append(f'{name}: not defined')
            continue
        k, var = defs[name]
        got = _args(text, m.end() - 1)
        if (var and got < k) or (not var and got != k):
            bad.append(f'{name}: {got} arguments, defined with {k}')
    return bad


def dq(s, tag):
    assert tag not in s, tag
    return tag + '\n' + s + '\n' + tag


# ------------------------------------------------------------------------------------------------ apply file
APPLY = f"""-- apply-{T_VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Migration: {T_PATH}  file md5 {md5(T)}
-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call. If the apply tool
-- writes the ledger row itself, remove the INSERT below.
-- Re-run: the migration text is re-runnable; the INSERT is not. When the ledger row already exists the INSERT fails
-- (duplicate version) and the whole call rolls back, so nothing changes (inferred from the ledger's version key; not run).
-- Then run supabase/tests/backlog-4263-prod/postcheck-{T_VERSION}.sql (read-only; it requires this ledger row).

{T}
INSERT INTO supabase_migrations.schema_migrations (version, name, statements)
VALUES ('{T_VERSION}', '{T_LEDGER}', ARRAY[]::text[]);
"""

# ------------------------------------------------------------------------------------------------ rollback file
SIG_LIST = ', '.join("'" + SIGS[f] + "'" for f in FUNCS)
ROLLBACK = f"""-- rollback-{T_VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Undoes {T_PATH}. One transaction; RAISEs (nothing changed) unless its post-check holds.
-- Refuses while public.mcp_message_reads holds any row (the read log of AI apps; keep a copy first).
-- Deleted: the call log rows of list_deal_messages and get_message (counted in the NOTICE; their audit record is lost).
-- Then the job 'mcp-message-reads-prune' is unscheduled, the nine functions (the two readers under the role that owns
-- them, mcp_reader) and the table are dropped, the 11-name tool
-- CHECK is put back (found by the tool column; the outcome CHECK is not touched) and the ledger row is removed.
-- Locks: DROP TABLE takes ACCESS EXCLUSIVE on mcp_message_reads and, through its foreign key, a lock on auth.users;
-- the CHECK swap takes ACCESS EXCLUSIVE on mcp_call_log; both until commit, lock_timeout 3s.
-- Deploy order: the portal without the message tools first, then this file.
-- lock_timeout 3s is set before the first statement.
SET LOCAL lock_timeout = '3s';
DO $pre4263tr$
DECLARE r record; v_md5 text;
BEGIN
  FOR r IN SELECT * FROM (VALUES {', '.join(f"('{SIGS[f]}', '{BODY_MD5[f]}')" for f in FUNCS)}) x(sig, md5) LOOP
    SELECT md5(p.prosrc) INTO v_md5 FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure(r.sig);
    IF v_md5 IS DISTINCT FROM r.md5 THEN
      RAISE EXCEPTION 'ROLLBACK {T_VERSION}: % is not at the body {T_VERSION} wrote (md5 %)', r.sig, coalesce(v_md5, 'missing');
    END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM public.mcp_message_reads) THEN
    RAISE EXCEPTION 'ROLLBACK {T_VERSION}: public.mcp_message_reads holds rows; keep a copy, then delete them first';
  END IF;
END
$pre4263tr$;
CREATE TEMP TABLE p4263tr_fn_before ON COMMIT DROP AS
  SELECT p.oid::regprocedure::text AS sig, md5(p.prosrc) AS src_md5, p.proacl::text AS acl, p.proconfig AS config, p.prosecdef AS secdef,
         p.proowner AS owner, p.provolatile AS vol
    FROM pg_catalog.pg_proc p
   WHERE p.pronamespace = 'public'::regnamespace AND p.oid NOT IN (SELECT to_regprocedure(s) FROM unnest(ARRAY[{SIG_LIST}]) s);
CREATE TEMP TABLE p4263tr_counts ON COMMIT DROP AS
  SELECT (SELECT count(*) FROM public.mcp_call_log WHERE tool IN ('list_deal_messages', 'get_message')) AS log_rows;
DELETE FROM public.mcp_call_log WHERE tool IN ('list_deal_messages', 'get_message');
DO $cron4263tr$
BEGIN
  PERFORM cron.unschedule(j.jobid) FROM cron.job j WHERE j.jobname = 'mcp-message-reads-prune';
END
$cron4263tr$;
""" + ''.join(f"DROP FUNCTION IF EXISTS {SIGS[f]};\n" for f in reversed(FUNCS) if f not in READERS) + "SET LOCAL ROLE mcp_reader;\n" + ''.join(
    f"DROP FUNCTION IF EXISTS {SIGS[f]};\n" for f in reversed(FUNCS) if f in READERS) + "RESET ROLE;\n" + f"""DROP TABLE IF EXISTS public.mcp_message_reads;
DO $chk4263tr$
DECLARE
  v_name text;
BEGIN
  FOR v_name IN
    SELECT c.conname FROM pg_catalog.pg_constraint c
     WHERE c.conrelid = 'public.mcp_call_log'::regclass AND c.contype = 'c'
       AND c.conkey = ARRAY[(SELECT a.attnum FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.mcp_call_log'::regclass AND a.attname = 'tool')]
  LOOP
    EXECUTE format('ALTER TABLE public.mcp_call_log DROP CONSTRAINT %I', v_name);
  END LOOP;
END
$chk4263tr$;
ALTER TABLE public.mcp_call_log ADD CONSTRAINT mcp_call_log_tool_check
  CHECK (tool IS NULL OR tool IN ({', '.join("'" + t + "'" for t in OLD_TOOLS)}));
DELETE FROM supabase_migrations.schema_migrations WHERE version = '{T_VERSION}';

DO $post4263tr$
DECLARE v jsonb;
BEGIN
  SELECT jsonb_build_object(
    'functions_left', (SELECT count(*) FROM unnest(ARRAY[{SIG_LIST}]) s WHERE to_regprocedure(s) IS NOT NULL),
    'table_left', to_regclass('public.mcp_message_reads') IS NOT NULL,
    'job_left', EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'mcp-message-reads-prune'),
    'other_functions_changed', (SELECT count(*) FROM pg_temp.p4263tr_fn_before b
         WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.oid::regprocedure::text = b.sig
                             AND md5(p.prosrc) = b.src_md5 AND p.proacl::text IS NOT DISTINCT FROM b.acl AND p.proconfig IS NOT DISTINCT FROM b.config
                             AND p.prosecdef = b.secdef AND p.proowner = b.owner AND p.provolatile = b.vol)),
    'tool_check', (SELECT array_agg(m[1] ORDER BY m[1] COLLATE "C") FROM pg_catalog.pg_constraint c, regexp_matches(pg_catalog.pg_get_constraintdef(c.oid), '''([a-z_]+)''', 'g') m
        WHERE c.conrelid = 'public.mcp_call_log'::regclass AND c.conname = 'mcp_call_log_tool_check')
        = (SELECT array_agg(x ORDER BY x COLLATE "C") FROM unnest(ARRAY[{', '.join("'" + t + "'" for t in OLD_TOOLS)}]::text[]) x),
    'log_rows_deleted', (SELECT log_rows FROM pg_temp.p4263tr_counts),
    'ledger', (SELECT count(*) FROM supabase_migrations.schema_migrations WHERE version = '{T_VERSION}')) INTO v;
  IF (v ->> 'functions_left')::int <> 0 OR (v ->> 'table_left')::boolean OR (v ->> 'job_left')::boolean
     OR (v ->> 'other_functions_changed')::int <> 0 OR (v ->> 'tool_check')::boolean IS NOT TRUE OR (v ->> 'ledger')::int <> 0 THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK {T_VERSION} FAILED, nothing changed: %', v;
  END IF;
  RAISE NOTICE 'ROLLBACK POST-CHECK {T_VERSION} OK: %', v;
END
$post4263tr$;
"""

# ------------------------------------------------------------------------------------------------ mutants
CONTROLS = ['c_c9a_permission', 'c_c9a_access', 'c_c9b_parts_big', 'c_c9b_list_big', 'c_c9b_sweep', 'c_c9c_log_rows', 'c_c9d_filters',
            'c_c9e_entitlement', 'c_c9f_log_fails', 'c_c9g_no_read_no_row', 'c_c9h_inactive', 'c_p9a_log_survives', 'c_log_view',
            'c_marks_args', 'c_keyset_null', 'c_prune', 'c_catalogue', 'c_strip', 'c_people', 'c_prune_loop']
for c in CONTROLS:
    assert LIB['controls'].count(f'CREATE FUNCTION pg_temp.{c}()') == 1, c
assert len(re.findall(r'^CREATE FUNCTION pg_temp\.c_', LIB['controls'], re.M)) == len(CONTROLS)

LOG_COMMENT = '  -- read log: after the read-only block, outside any exception handler, only for an answer that is returned\n'


def log_block(name, marker):
    u = unit(name)[0]
    i = u.index(LOG_COMMENT)
    j = u.index(marker, i) + len(marker)
    j = u.index('  END IF;\n', j) + len('  END IF;\n')
    return u[i:j]


def insert_stmt(name, marker):
    b = log_block(name, marker)
    i = b.index('    INSERT INTO public.mcp_message_reads')
    j = b.index(marker) + len(marker)
    return b[i:j]


CLIENT = "coalesce((SELECT c.client_name FROM public.mcp_connections c WHERE c.id = g.connection_id), '')"
MC000 = "      RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'mcp read block done';\n"

# (id, function, [(old, new)], primary controls, want)
FN_MUTANTS = [
    ('perm_version_ignored', '_mcp_conn_reads_messages', [("AND c.notice_version >= 2)   /*PERM:version*/", "AND true)")], ['c_c9a_permission', 'c_c9a_access'], 'red'),
    ('perm_gate_list_dropped', 'mcp_list_deal_messages', [("IF public._mcp_conn_reads_messages(g.connection_id) IS NOT TRUE THEN                        /*PERM:list*/", "IF false THEN")], ['c_c9a_permission'], 'red'),
    ('perm_gate_get_dropped', 'mcp_get_message', [("IF public._mcp_conn_reads_messages(g.connection_id) IS NOT TRUE THEN                        /*PERM:get*/", "IF false THEN")], ['c_c9a_permission'], 'red'),
    ('access_permission_ignored', 'mcp_message_access', [("public._mcp_conn_reads_messages(v_conn) IS TRUE                                            /*ACCESS:permission*/", "true")], ['c_c9a_access'], 'red'),
    ('access_switch_ignored', 'mcp_message_access', [("AND coalesce((SELECT w.messages_upload FROM public.cloud_release_switches w WHERE w.id), false));   /*ACCESS:switch*/", ");")], ['c_c9a_access'], 'red'),
    ('part_cut_by_characters', '_mcp_r_get_message', [("v_w := octet_length(to_jsonb(v_b)::text) - 2;", "v_w := char_length(v_b);")], ['c_c9b_sweep'], 'red'),
    ('part_budget_ignores_header', '_mcp_r_get_message', [("v_budget := least(60000, 86000 - octet_length(v_frame::text));", "v_budget := 88000;")], ['c_c9b_parts_big'], 'red'),
    ('cap_people_to_uncapped', '_mcp_msg_people', [("WHERE s.n <= 20 /*CAP:people*/ AND", "WHERE")], ['c_c9b_parts_big', 'c_c9b_list_big'], 'red'),
    ('people_extra_from_not_counted', '_mcp_msg_people', [("'more', (SELECT count(*) FROM s) - (SELECT count(*) FROM v))", "'more', (SELECT count(*) FROM s WHERE s.r <> 'from_more') - (SELECT count(*) FROM v))")], ['c_people'], 'red'),
    ('people_cc_not_counted_in_list', '_mcp_msg_people', [("'more', (SELECT count(*) FROM s) - (SELECT count(*) FROM v))", "'more', (SELECT count(*) FROM s WHERE s.r <> 'cc' OR p_with_cc IS TRUE) - (SELECT count(*) FROM v))")], ['c_people', 'c_c9b_list_big'], 'red'),
    ('body_not_stripped', '_mcp_r_get_message', [("v_text := public._mcp_strip(m.body_text);", "v_text := m.body_text;")], ['c_strip'], 'red'),
    ('hide_needs_active_list', '_mcp_r_list_deal_messages', [("v_hide := (v_st -> 'switches' -> 'one_computer') = to_jsonb(true);", "v_hide := (v_st -> 'switches' -> 'one_computer') = to_jsonb(true) AND jsonb_typeof(v_st -> 'active_install_id') = 'string';")], ['c_c9h_inactive'], 'red'),
    ('hide_needs_active_get', '_mcp_r_get_message', [("v_hide := (v_st -> 'switches' -> 'one_computer') = to_jsonb(true);", "v_hide := (v_st -> 'switches' -> 'one_computer') = to_jsonb(true) AND jsonb_typeof(v_st -> 'active_install_id') = 'string';")], ['c_c9h_inactive'], 'red'),
    ('prune_single_batch', '_mcp_prune_message_reads', [("EXIT WHEN v_b < 100000 OR", "EXIT WHEN true OR")], ['c_prune_loop'], 'red'),
    ('cap_files_list_uncapped', '_mcp_r_list_deal_messages', [("ORDER BY f.n) FILTER (WHERE f.n <= 20), '[]'::jsonb) AS files,", "ORDER BY f.n), '[]'::jsonb) AS files,")], ['c_c9b_list_big'], 'red'),
    ('cap_files_get_uncapped', '_mcp_r_get_message', [("ORDER BY f.n) FILTER (WHERE f.n <= 20), '[]'::jsonb),   /*CAP:files:get*/", "ORDER BY f.n), '[]'::jsonb),")], ['c_c9b_parts_big'], 'red'),
    ('cap_subject_list_uncapped', '_mcp_r_list_deal_messages', [("'subject', public._mcp_clean(left(m.subject, 2000), 300),", "'subject', m.subject,")], ['c_c9b_list_big'], 'red'),
    ('cap_subject_get_uncapped', '_mcp_r_get_message', [("'subject', public._mcp_clean(left(m.subject, 2000), 300),", "'subject', m.subject,")], ['c_c9b_parts_big'], 'red'),
    ('list_byte_bound_dropped', '_mcp_r_list_deal_messages', [(" AND (s.cum <= 80000 OR s.rk = 1) /*BOUND:bytes*/", "")], ['c_c9b_list_big'], 'red'),
    # the first-row arm is reached only by a row over 80000 bytes, which the caps rule out: expected equivalent
    ('list_first_row_arm_dropped', '_mcp_r_list_deal_messages', [("(s.cum <= 80000 OR s.rk = 1) /*BOUND:bytes*/", "s.cum <= 80000")], ['c_c9b_list_big'], 'green'),
    ('keyset_on_sent_at_only', '_mcp_r_list_deal_messages', [("(coalesce(x.sent_at, x.received_at, x.created_at), x.id) < (p_after_key, p_after_id)) /*KEY:after*/", "(x.sent_at, x.id) < (p_after_key, p_after_id))")], ['c_keyset_null'], 'red'),
    ('log_inside_read_block_list', 'mcp_list_deal_messages',
     [(log_block('mcp_list_deal_messages', '/*LOG:list*/'), ''),
      (MC000, insert_stmt('mcp_list_deal_messages', '/*LOG:list*/').replace('v_client', CLIENT).replace('\n    ', '\n      ').replace('    INSERT', '      INSERT', 1) + '\n' + MC000)],
     ['c_c9c_log_rows'], 'red'),
    ('log_dropped_get', 'mcp_get_message', [(log_block('mcp_get_message', '/*LOG:get*/'), '')], ['c_c9c_log_rows'], 'red'),
    ('log_swallowed_get', 'mcp_get_message', [(insert_stmt('mcp_get_message', '/*LOG:get*/'),
                                               '    BEGIN\n' + insert_stmt('mcp_get_message', '/*LOG:get*/') + '\n    EXCEPTION WHEN OTHERS THEN NULL;\n    END;')], ['c_c9f_log_fails'], 'red'),
    ('log_swallowed_list', 'mcp_list_deal_messages', [(insert_stmt('mcp_list_deal_messages', '/*LOG:list*/'),
                                                       '    BEGIN\n' + insert_stmt('mcp_list_deal_messages', '/*LOG:list*/') + '\n    EXCEPTION WHEN OTHERS THEN NULL;\n    END;')], ['c_c9f_log_fails'], 'red'),
    ('log_before_outcome_get', 'mcp_get_message', [(LOG_COMMENT + "  IF v_out = 'ok' THEN", LOG_COMMENT + "  IF v_res IS NOT NULL THEN")], ['c_c9g_no_read_no_row'], 'red'),
    ('log_before_outcome_list', 'mcp_list_deal_messages', [(LOG_COMMENT + "  IF v_out = 'ok' THEN", LOG_COMMENT + "  IF v_res IS NOT NULL THEN")], ['c_c9g_no_read_no_row'], 'red'),
    ('removed_messages_listed', '_mcp_r_list_deal_messages', [("\n         AND x.removed_at IS NULL /*LIVE:lm_msgs*/", "")], ['c_c9d_filters'], 'red'),
    ('removed_message_by_id', '_mcp_r_get_message', [("\n     AND x.removed_at IS NULL /*LIVE:gm_msg*/", "")], ['c_c9d_filters'], 'red'),
    ('suggested_listed', '_mcp_r_list_deal_messages', [("\n         AND x.link_state IN ('linked', 'needs_review') /*STATE:lm*/", "")], ['c_c9d_filters'], 'red'),
    ('suggested_by_id', '_mcp_r_get_message', [("\n     AND x.link_state IN ('linked', 'needs_review') /*STATE:gm*/", "")], ['c_c9d_filters'], 'red'),
    ('unconfirmed_deal_list', '_mcp_r_list_deal_messages', [(" AND d.is_confirmed /*CONF:lm_deal*/", "")], ['c_c9d_filters'], 'red'),
    ('unconfirmed_deal_by_id', '_mcp_r_get_message', [(" AND d.is_confirmed /*CONF:gm_deal*/", "")], ['c_c9d_filters'], 'red'),
    ('removed_deal_list', '_mcp_r_list_deal_messages', [(" AND d.removed_at IS NULL /*LIVE:lm_deal*/", "")], ['c_c9d_filters'], 'red'),
    ('removed_deal_by_id', '_mcp_r_get_message', [(" AND d.removed_at IS NULL /*LIVE:gm_deal*/", "")], ['c_c9d_filters'], 'red'),
    ('removed_files_list', '_mcp_r_list_deal_messages', [(" AND y.removed_at IS NULL /*LIVE:lm_files*/", "")], ['c_c9d_filters'], 'red'),
    ('removed_files_get', '_mcp_r_get_message', [(" AND y.removed_at IS NULL /*LIVE:gm_files*/", "")], ['c_c9d_filters'], 'red'),
    ('files_not_through_message', '_mcp_r_list_deal_messages', [("WHERE y.cloud_message_id = m.id AND y.cloud_deal_id = m.cloud_deal_id /*FILE:via_message:list*/", "WHERE y.cloud_deal_id = m.cloud_deal_id")], ['c_c9d_filters'], 'red'),
    ('notice_ignored_list', '_mcp_r_list_deal_messages', [("\n     OR (v_st -> 'entitled') IS DISTINCT FROM to_jsonb(true)                                   /*ENT:notice:list*/", "")], ['c_c9e_entitlement'], 'red'),
    ('notice_ignored_get', '_mcp_r_get_message', [("\n     OR (v_st -> 'entitled') IS DISTINCT FROM to_jsonb(true)                                   /*ENT:notice:get*/", "")], ['c_c9e_entitlement'], 'red'),
    ('switch_ignored_list', '_mcp_r_list_deal_messages', [("\n     OR (v_st -> 'switches' -> 'messages_upload') IS DISTINCT FROM to_jsonb(true) THEN         /*ENT:switch:list*/", " THEN")], ['c_c9e_entitlement'], 'red'),
    ('switch_ignored_get', '_mcp_r_get_message', [("\n     OR (v_st -> 'switches' -> 'messages_upload') IS DISTINCT FROM to_jsonb(true) THEN         /*ENT:switch:get*/", " THEN")], ['c_c9e_entitlement'], 'red'),
    ('inactive_shown_list', '_mcp_r_list_deal_messages', [("v_hidden := v_hide AND v_inst IS DISTINCT FROM v_active;", "v_hidden := false;")], ['c_c9h_inactive'], 'red'),
    ('inactive_rows_list', '_mcp_r_list_deal_messages', [("\n         AND v_hidden IS NOT TRUE /*HIDE:lm_rows*/", "")], ['c_c9h_inactive'], 'red'),
    ('inactive_by_id', '_mcp_r_get_message', [("\n     AND (v_hide IS NOT TRUE OR d.source_install_id IS NOT DISTINCT FROM v_active) /*HIDE:inactive:get*/", "")], ['c_c9h_inactive'], 'red'),
    ('log_view_support_allowed', 'mcp_list_my_message_reads', [("IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                        /*LOGVIEW:support*/", "IF false THEN")], ['c_log_view'], 'red'),
    ('log_view_any_owner', 'mcp_list_my_message_reads', [("WHERE x.user_id = v_uid /*OWN:log*/", "WHERE true")], ['c_log_view'], 'red'),
    ('mark_review_constant', '_mcp_r_list_deal_messages', [("'review_state', m.link_state,", "'review_state', 'linked',")], ['c_marks_args'], 'red'),
    ('mark_hidden_constant', '_mcp_r_list_deal_messages', [("'hidden_from_export', m.hidden_from_export,", "'hidden_from_export', false,")], ['c_marks_args'], 'red'),
    ('review_filter_ignored', '_mcp_r_list_deal_messages', [("\n         AND (p_linked_only IS NOT TRUE OR x.link_state = 'linked') /*ARG:review*/", "")], ['c_marks_args'], 'red'),
    ('channel_filter_ignored', '_mcp_r_list_deal_messages', [("\n         AND (p_channel IS NULL OR x.channel_kind = p_channel) /*ARG:channel*/", "")], ['c_marks_args'], 'red'),
    ('prune_one_day', '_mcp_prune_message_reads', [("WHERE x.read_at < now() - interval '1 year'", "WHERE x.read_at < now() - interval '1 day'")], ['c_prune'], 'red'),
]
# (id, statement, proof that it applied, primary controls, want, as the reader owner)
DDL_MUTANTS = [
    ('log_cascades_with_connection',
     'ALTER TABLE public.mcp_message_reads ADD CONSTRAINT t4263_m_conn_fk FOREIGN KEY (connection_id) REFERENCES public.mcp_connections (id) ON DELETE CASCADE NOT VALID',
     "EXISTS (SELECT 1 FROM pg_catalog.pg_constraint WHERE conname = 't4263_m_conn_fk')", ['c_p9a_log_survives'], 'red', False),
    ('prune_granted_service_role', 'GRANT EXECUTE ON FUNCTION public._mcp_prune_message_reads() TO service_role',
     "has_function_privilege('service_role', pg_catalog.to_regprocedure('public._mcp_prune_message_reads()'), 'EXECUTE')", ['c_catalogue'], 'red', False),
    ('log_table_select_authenticated', 'GRANT SELECT ON TABLE public.mcp_message_reads TO authenticated',
     "has_table_privilege('authenticated', 'public.mcp_message_reads'::regclass::oid, 'SELECT')", ['c_catalogue'], 'red', False),
    ('reader_granted_anon', 'GRANT EXECUTE ON FUNCTION public._mcp_r_get_message(uuid, integer) TO anon',
     "has_function_privilege('anon', pg_catalog.to_regprocedure('public._mcp_r_get_message(uuid,integer)'), 'EXECUTE')", ['c_catalogue'], 'red', True),
    ('reader_volatile', 'ALTER FUNCTION public._mcp_r_get_message(uuid, integer) VOLATILE',
     "(SELECT p.provolatile::text FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_r_get_message(uuid,integer)')) = 'v'", ['c_catalogue'], 'red', True),
]
# database-side negative control: a no-op "mutant" checked with reader_granted_anon's proof; it must record
# applied = false with error 'MUTATION NOT APPLIED IN DB' (the proof can say "not applied"), and the report requires that
NEG_MUTANTS = [('noop_probe', 'SELECT 1', "has_function_privilege('anon', pg_catalog.to_regprocedure('public._mcp_r_get_message(uuid,integer)'), 'EXECUTE')")]
NEG_IDS = [m[0] for m in NEG_MUTANTS]
NOT_APPLIED_ERROR = 'MUTATION NOT APPLIED IN DB'
WANT = {}
PRIMARY = {}


def fn_mutant(i, mid, fn, reps, prim, want, show):
    stmt, body, sig = unit(fn)
    mu = stmt
    for old, new in reps:
        n = mu.count(old)
        if n != 1:
            raise SystemExit(f'MUTATION NOT APPLIED {mid}: fragment matched {n} times in {fn}: {old[:120]!r}')
        mu = mu.replace(old, new)
    assert mu != stmt
    mbody = mu[mu.index('AS $fn$') + len('AS $fn$'):mu.rindex('$fn$;')]
    if show:
        removed = sum(1 for l in stmt.splitlines() if l not in mu.splitlines())
        added = sum(1 for l in mu.splitlines() if l not in stmt.splitlines())
        print(f'MUTATION APPLIED {mid} ({fn}; numstat +{added} -{removed}; mutated body md5 {md5(mbody)})')
        for old, new in reps:
            for l in old.splitlines()[:3]:
                print('  - ' + l.strip()[:150])
            for l in new.splitlines()[:3]:
                print('  + ' + l.strip()[:150])
    WANT[mid], PRIMARY[mid] = want, prim
    q = dq(mu, f'$mu{i}$')
    apply_ = (f"    PERFORM pg_temp.as_reader({q});\n" if fn in READERS else f"    EXECUTE {q};\n")
    proof = f"(SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{sig}')) = '{md5(mbody)}'"
    return mid, apply_, proof, prim


def ddl_mutant(i, mid, sql, proof, prim, want, as_reader, show):
    if show:
        print(f'MUTATION APPLIED {mid} (ddl)\n  + {sql}')
    WANT[mid], PRIMARY[mid] = want, prim
    q = dq(sql, f'$mu{i}$')
    return mid, (f"    PERFORM pg_temp.as_reader({q});\n" if as_reader else f"    EXECUTE {q};\n"), proof, prim


def mutants(show=False):
    out = [fn_mutant(i, *m, show) for i, m in enumerate(FN_MUTANTS)]
    out += [ddl_mutant(len(FN_MUTANTS) + i, *m, show) for i, m in enumerate(DDL_MUTANTS)]
    for k, (mid, sql, proof) in enumerate(NEG_MUTANTS):
        WANT[mid], PRIMARY[mid] = 'not_applied', []
        out.append((mid, f"    EXECUTE {dq(sql, f'$neg{k}$')};\n", proof, []))
        if show:
            print(f'NEGATIVE CONTROL {mid}: applies {sql!r}; must record applied=false, error {NOT_APPLIED_ERROR!r}')
    ids = [m[0] for m in out]
    assert len(ids) == len(set(ids))
    for m in out:
        assert m[3] or m[0] in NEG_IDS, ('mutant without a primary control', m[0])
        for c in m[3]:
            assert c in CONTROLS, c
    return out


def run_controls(names, var):
    return ''.join(f"""    BEGIN
      res := pg_temp.{c}();
      RAISE EXCEPTION 'undo-case';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM <> 'undo-case' THEN res := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 400); END IF;
    END;
    {var} := {var} || jsonb_build_object('{c}', res);
""" for c in names)


MUTS = mutants()
def mut_block(mid, apply_, proof, prim):
    return f"""  -- {mid}
  BEGIN
    o := '{{}}';
    applied := NULL;
{apply_}    applied := {proof};
    IF applied IS NOT TRUE THEN RAISE EXCEPTION 'MUTATION NOT APPLIED IN DB'; END IF;
{run_controls(prim, 'o')}    RAISE EXCEPTION 'undo-mutant';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-mutant' THEN o := o || jsonb_build_object('error', SQLERRM); END IF;
  END;
  PERFORM pg_temp.rec('mutant:{mid}', o || jsonb_build_object('applied', applied, 'want', '{WANT[mid]}'));
  IF pg_temp.fingerprint() IS DISTINCT FROM (SELECT v #>> '{{}}' FROM pg_temp.t_out WHERE k = 'baseline_fp') THEN
    RAISE EXCEPTION 'MUTANT NOT RESTORED {mid}';
  END IF;
"""


mut_blocks = ''.join(mut_block(*m) for m in MUTS)
FINGERPRINT = f"""-- catalogue fingerprint of what the mutants change: the nine functions (body md5, ACL, volatility, security definer,
-- owner), the read log's ACL, and the constraint names of mcp_message_reads and mcp_call_log. Every operand is cast to
-- text explicitly ("char", boolean, oid, name and aclitem are not text); ACL items are sorted, so their order in the
-- catalogue array does not change the result; a NULL ACL (default privileges) reads 'acl:default'.
CREATE FUNCTION pg_temp.fingerprint() RETURNS text LANGUAGE sql STABLE AS $h$
  SELECT md5(concat_ws('|',
    (SELECT string_agg(concat_ws(':', p.oid::regprocedure::text, md5(p.prosrc), pa.acl, p.provolatile::text, p.prosecdef::text,
                                 pg_catalog.pg_get_userbyid(p.proowner)::text), ';' ORDER BY p.oid::regprocedure::text)
       FROM pg_catalog.pg_proc p
       CROSS JOIN LATERAL (SELECT CASE WHEN p.proacl IS NULL THEN 'acl:default'
                                       ELSE coalesce(string_agg(x.item::text, ',' ORDER BY x.item::text), '') END AS acl
                             FROM unnest(p.proacl) AS x(item)) pa
      WHERE p.oid IN (SELECT pg_catalog.to_regprocedure(s.sig)::oid FROM unnest(ARRAY[{', '.join("'" + SIGS[f] + "'" for f in FUNCS)}]::text[]) AS s(sig))),
    (SELECT CASE WHEN c.relacl IS NULL THEN 'acl:default'
                 ELSE coalesce((SELECT string_agg(x.item::text, ',' ORDER BY x.item::text) FROM unnest(c.relacl) AS x(item)), '') END
       FROM pg_catalog.pg_class c WHERE c.oid = 'public.mcp_message_reads'::regclass::oid),
    (SELECT string_agg(k.conname::text, ',' ORDER BY k.conname::text) FROM pg_catalog.pg_constraint k
      WHERE k.conrelid IN ('public.mcp_message_reads'::regclass::oid, 'public.mcp_call_log'::regclass::oid))))
$h$;
"""

# A later migration that re-creates the two readers (20261123180000, backlog-4263-sync2-w) makes this harness not
# applicable. That state is read from the ledger and the body md5s (taken here from that migration's text), and the
# applied check then raises the declared refusal H4263T_LATER instead of its generic one; the reporters read it as
# "not applicable after 20261123180000 (declared)" and any other refusal as a problem.
W_VERSION = '20261123180000'
_W = rd(next(f'supabase/migrations/{x}' for x in sorted(os.listdir(os.path.join(REPO, 'supabase/migrations'))) if x.startswith(W_VERSION)))
_w_body = lambda name: [m.group(1) for m in re.finditer(r'CREATE OR REPLACE FUNCTION public\.' + name + r'\(.*?AS \$fn\$(.*?)\$fn\$;', _W, re.S)]
assert len(_w_body('_mcp_r_list_deal_messages')) == 1 and len(_w_body('_mcp_r_get_message')) == 1
W_MD5 = {'_mcp_r_list_deal_messages': md5(_w_body('_mcp_r_list_deal_messages')[0]), '_mcp_r_get_message': md5(_w_body('_mcp_r_get_message')[0])}
assert all(f in FUNCS for f in W_MD5) and all(W_MD5[f] != BODY_MD5[f] for f in W_MD5)
LATER_CHECK = (f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{W_VERSION}') AND "
               + ' AND '.join(f"(SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{SIGS[f]}')) IS NOT DISTINCT FROM '{W_MD5.get(f, BODY_MD5[f])}'"
                              for f in FUNCS))
LATER_MARKER = 'H4263T_LATER'
APPLIED_CHECK = ' OR '.join(f"(SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{SIGS[f]}')) IS DISTINCT FROM '{BODY_MD5[f]}'"
                            for f in FUNCS)
HARNESS = f"""-- harness-t.sql (generated by {REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a rollback and must never be run on production.
-- BACKLOG-4263 sync 2.49, P9: run AFTER {T_PATH} is applied (file md5 {md5(T)}), which needs 20261123100000 and
-- 20261123130000 applied first.
-- ONE call (~/.claude/bin/kt-sql harness-t.sql) that ends in RAISE, so nothing persists. Order: guard (refuses any
-- database that is not the test database) -> applied check -> helpers and fixtures -> {len(CONTROLS)} controls, each in a
-- subtransaction that is undone -> {len(MUTS)} mutants, each proven installed (md5 of the function body, or a catalogue
-- probe) before its primary controls run under it -> the rollback file and its post-check -> RAISE 'T4263_RESULT <json>'.
-- Afterwards: ~/.claude/bin/kt-sql -c "select extensions.pg_stat_statements_reset()". Prints counts, ids of its own
-- invented rows and verdicts only.
-- Locks (every one is released by the final RAISE; lock_timeout 3s throughout):
--   row locks on the rows it inserts or changes: the fixture users (auth.users, public.users, organizations,
--     organization_members, organization_plans, member_addons, cloud_* and mcp_* rows of those users), the ONE row of
--     cloud_release_switches and the ONE row of mcp_settings until this call ends. Waiting on them: a switch flip, a
--     portal-secret change, and the erase job's scrub (cloud_blob_erase_scrub takes the switch row FOR SHARE; the job
--     runs at minute 23 of every hour, so do not start this call between minute 15 and minute 30). Plain reads are not
--     blocked;
--   a mutant or control that changes a function or a constraint holds that lock only inside its own subtransaction,
--     which is undone (and its locks released) at its end: pg_proc rows (CREATE OR REPLACE), mcp_message_reads
--     (ADD CONSTRAINT, ACCESS EXCLUSIVE), and for one mutant SHARE ROW EXCLUSIVE on mcp_connections (a NOT VALID foreign
--     key; milliseconds);
--   last step only, right before the RAISE, the rollback file: ACCESS EXCLUSIVE on mcp_message_reads and mcp_call_log,
--     and, NOT MEASURED, very likely a lock on auth.users (dropping the table removes its foreign-key triggers there).
-- Duration: NOT MEASURED; harness-t-fixtures.sql measures its parts first (see README). statement_timeout 240s: below
--   the transport's own 300 s limit (curl -m 300 in kt-sql), so the server stops before the client gives up.
DO $guard4263t$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'harness-t.sql refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN
    RAISE EXCEPTION 'harness-t.sql refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
{M1_HUNK}END
$guard4263t$;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '240s';
DO $applied4263t$
BEGIN
  IF {APPLIED_CHECK} THEN
    IF {LATER_CHECK} THEN
      RAISE EXCEPTION '{LATER_MARKER} %', jsonb_build_object('later_version', '{W_VERSION}');
    END IF;
    RAISE EXCEPTION 'harness-t.sql: migration {T_VERSION} is not applied at this file''s text';
  END IF;
END
$applied4263t$;
{LIB['helpers']}
{LIB['fixtures']}
{LIB['controls']}
{FINGERPRINT}DO $controls4263t$
DECLARE res text; base jsonb := '{{}}'; o jsonb; applied boolean;
BEGIN
  PERFORM pg_temp.rec('t_start', to_jsonb(clock_timestamp()));
  PERFORM pg_temp.rec('baseline_fp', to_jsonb(pg_temp.fingerprint()));
  PERFORM pg_temp.rec('mode', to_jsonb('full'::text));
{run_controls(CONTROLS, 'base')}  PERFORM pg_temp.rec('controls', base);
  PERFORM pg_temp.rec('t_controls_end', to_jsonb(clock_timestamp()));
{mut_blocks}  PERFORM pg_temp.rec('t_mutants_end', to_jsonb(clock_timestamp()));
END
$controls4263t$;
-- ================================================================ the rollback file, verbatim
DO $rb4263t$
BEGIN
  IF to_regclass('pg_temp.t_out') IS NULL THEN
    RAISE EXCEPTION 'harness-t.sql must run as one transaction (pg_temp.t_out is gone); the rollback step did not run';
  END IF;
  BEGIN
    EXECUTE {dq(ROLLBACK, '$rbq$')};
    PERFORM pg_temp.rec('rollback', to_jsonb('ok'::text));
  EXCEPTION WHEN OTHERS THEN
    PERFORM pg_temp.rec('rollback', to_jsonb('ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 900)));
  END;
END
$rb4263t$;
DO $end4263t$
BEGIN
  PERFORM pg_temp.rec('t_end', to_jsonb(clock_timestamp()));
  RAISE EXCEPTION 'T4263_RESULT %', (SELECT jsonb_object_agg(k, v) FROM pg_temp.t_out);
END
$end4263t$;
"""

# the same call without the mutants: a cheaper first run (controls, rollback, RAISE)
HARNESS_CONTROLS = (HARNESS.replace(mut_blocks, '')
                    .replace(f'-> {len(MUTS)} mutants, each proven installed (md5 of the function body, or a catalogue\n-- probe) before its primary controls run under it ', '(no mutants: harness-t.sql runs them) ')
                    .replace('harness-t.sql', 'harness-t-controls.sql'))
assert HARNESS_CONTROLS.count('(no mutants: harness-t-controls.sql runs them)') == 1
HARNESS_CONTROLS = HARNESS_CONTROLS.replace('(no mutants: harness-t-controls.sql runs them)', '(no mutants: harness-t.sql runs them)')
assert 'mutant:' not in HARNESS_CONTROLS
HARNESS_CONTROLS = HARNESS_CONTROLS.replace("rec('mode', to_jsonb('full'::text))", "rec('mode', to_jsonb('controls'::text))")
# the same call without the plain controls pass: its own fixtures, the mutants, the rollback step, RAISE
_plain = run_controls(CONTROLS, 'base') + "  PERFORM pg_temp.rec('controls', base);\n"
assert HARNESS.count(_plain) == 1
HARNESS_MUTANTS = (HARNESS.replace(_plain, '')
                   .replace("rec('mode', to_jsonb('full'::text))", "rec('mode', to_jsonb('mutants'::text))")
                   .replace(f'-> {len(CONTROLS)} controls, each in a\n-- subtransaction that is undone -> ', '(no plain controls pass: harness-t-controls.sql runs it) -> ')
                   .replace('harness-t.sql', 'harness-t-mutants.sql'))
assert HARNESS_MUTANTS.count('(no plain controls pass: harness-t-controls.sql runs it)') == 1
assert HARNESS_MUTANTS.count("pg_temp.rec('mutant:") == len(MUTS) and "rec('controls', base)" not in HARNESS_MUTANTS
assert HARNESS_MUTANTS.count("RAISE EXCEPTION 'MUTANT NOT RESTORED ") == len(MUTS) == HARNESS.count("RAISE EXCEPTION 'MUTANT NOT RESTORED ")
assert HARNESS.count("pg_temp.rec('baseline_fp', to_jsonb(pg_temp.fingerprint()))") == 1
# the fixtures alone: everything the full call runs before its first control, then RAISE with the rows it made
FIXTURE_EXPECT = {'A_deals': 6, 'B_deals': 1, 'A_messages': 22, 'B_messages': 1, 'A_files': 1005, 'connections': 3,
                  'A_active_is_IA': True, 'switches': {'one_computer': True, 'messages_upload': True}}
_head_end = HARNESS.index("{LIB['controls']}") if "{LIB['controls']}" in HARNESS else HARNESS.index(LIB['controls'])
_fx_at = HARNESS.index(LIB['fixtures'])
HARNESS_FIXTURES = (HARNESS[:_fx_at].replace('harness-t.sql', 'harness-t-fixtures.sql')
                    + "DO $fxt0_4263t$ BEGIN PERFORM pg_temp.rec('t_fixture_start', to_jsonb(clock_timestamp())); END $fxt0_4263t$;\n"
                    + HARNESS[_fx_at:_head_end] + """DO $fxtime4263t$
DECLARE t0 timestamptz; v_body text; v_n bigint; g jsonb;
BEGIN
  PERFORM pg_temp.rec('fixture_ms', to_jsonb(ceil(extract(epoch FROM clock_timestamp() - (SELECT (v #>> '{}')::timestamptz FROM pg_temp.t_out WHERE k = 't_fixture_start')) * 1000)));
  SELECT m.body_text INTO v_body FROM public.cloud_deal_messages m WHERE m.id = pg_temp.f('m_big1');
  t0 := clock_timestamp();
  v_n := char_length(public._mcp_strip(v_body));
  PERFORM pg_temp.rec('strip_big1_ms', to_jsonb(ceil(extract(epoch FROM clock_timestamp() - t0) * 1000)));
  PERFORM pg_temp.rec('strip_big1_chars', to_jsonb(v_n));
  t0 := clock_timestamp();
  g := pg_temp.getm('K2', pg_temp.s('m_big1'), 1);
  PERFORM pg_temp.rec('getm_big1_ms', to_jsonb(ceil(extract(epoch FROM clock_timestamp() - t0) * 1000)));
  PERFORM pg_temp.rec('getm_big1_ok', to_jsonb(g ->> 'ok' = 'true'));
  PERFORM pg_temp.rec('big1_parts', coalesce(g -> 'result' -> 'message' -> 'parts', 'null'));
  PERFORM pg_temp.rec('big1_frame_bytes', to_jsonb(octet_length(jsonb_set(g -> 'result', '{message,body_text}', '""')::text)));
  PERFORM pg_temp.rec('big1_part1_bytes', to_jsonb(octet_length((g -> 'result')::text)));
END
$fxtime4263t$;
DO $fxend4263t$
BEGIN
  RAISE EXCEPTION 'T4263_FIXTURES_OK %', jsonb_build_object(
    'timings', (SELECT jsonb_object_agg(k, v) FROM pg_temp.t_out WHERE k IN ('fixture_ms', 'strip_big1_ms', 'strip_big1_chars', 'getm_big1_ms',
                                                                           'getm_big1_ok', 'big1_parts', 'big1_frame_bytes', 'big1_part1_bytes')),
    'A_deals', (SELECT count(*) FROM public.cloud_deals WHERE owner_user_id = pg_temp.f('A')),
    'B_deals', (SELECT count(*) FROM public.cloud_deals WHERE owner_user_id = pg_temp.f('B')),
    'A_messages', (SELECT count(*) FROM public.cloud_deal_messages WHERE owner_user_id = pg_temp.f('A')),
    'B_messages', (SELECT count(*) FROM public.cloud_deal_messages WHERE owner_user_id = pg_temp.f('B')),
    'A_files', (SELECT count(*) FROM public.cloud_deal_files WHERE owner_user_id = pg_temp.f('A')),
    'connections', (SELECT count(*) FROM public.mcp_connections WHERE user_id IN (pg_temp.f('A'), pg_temp.f('B'))),
    'A_active_is_IA', (SELECT active_install_id = pg_temp.f('IA') FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('A')),
    'switches', (SELECT jsonb_build_object('one_computer', w.one_computer, 'messages_upload', w.messages_upload)
                   FROM public.cloud_release_switches w WHERE w.id));
END
$fxend4263t$;
""")
_hdr = HARNESS_FIXTURES[:HARNESS_FIXTURES.index('DO $guard4263t$')]
HARNESS_FIXTURES = HARNESS_FIXTURES.replace(_hdr, f"""-- harness-t-fixtures.sql (generated by {REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a rollback and must never be run on production.
-- BACKLOG-4263 sync 2.49, P9: the fixture section of harness-t.sql alone, run before the full call. Needs
-- {T_PATH} applied (file md5 {md5(T)}).
-- ONE call (~/.claude/bin/kt-sql harness-t-fixtures.sql) that ends in RAISE, so nothing persists. Order: guard -> lock and
-- statement timeouts -> applied check -> helpers and fixtures (the same text as harness-t.sql) -> RAISE
-- 'T4263_FIXTURES_OK <rows the fixtures made, and timings>'. After the fixtures it times one _mcp_strip of the stored
-- m_big1 body and one get_message of m_big1 part 1 (that call writes a read-log row and a call-log row, rolled back
-- with everything else) and records the frame size and part count. No control, no mutant, no rollback step. Read the
-- output with `python3 gen.py report-fixtures <output>` (OK only when every count is as expected; timings printed).
-- Locks until the RAISE (lock_timeout 3s): the ONE row of cloud_release_switches and the ONE row of mcp_settings
--   (UPDATEs; a switch flip, a portal-secret change and the erase job's scrub, which takes the switch row FOR SHARE at
--   minute 23 of the hour, wait until this call ends; plain reads are not blocked); the rows it inserts (and the
--   fixture users' own rows it locks, such as their settings rows). Duration: what it measures.
""")
assert HARNESS_FIXTURES.count(LIB['fixtures']) == 1 and LIB['controls'] not in HARNESS_FIXTURES and 'mutant:' not in HARNESS_FIXTURES
assert '$controls4263t$' not in HARNESS_FIXTURES and '$rb4263t$' not in HARNESS_FIXTURES

# the answer check over this folder's harness files, with the inputs it was derived from (md5), pinned by `check`
_ans = answers.check_folder(HERE)
_inputs = sorted(set(_ans['files']) | {os.path.relpath(os.path.join(answers.MIGDIR, f), REPO) for f in os.listdir(answers.MIGDIR)
                                        if f.endswith('.sql') and answers.FIRST <= f[:14] <= answers.LAST}
                 | {f'{REL}/answers.py'})
ANSWERS_REPORT = (f"# answers-report.txt (generated by {REL}/gen.py; do not hand-edit)\n"
                  f"# answer check of {REL}/lib/*.sql against the migrations {answers.FIRST}..{answers.LAST} (answers.py)\n"
                  f"checked {_ans['checked']}\nfindings {len(_ans['findings'])}\nnot_checkable {len(_ans['unchecked'])}\n"
                  + ''.join(f"finding {f}: {lit!r} not emitted by {','.join(fns)}: {expr}\n" for f, expr, lit, fns in _ans['findings'])
                  + ''.join(f"not_checkable {f}: {expr}\n" for f, expr in _ans['unchecked'])
                  + ''.join(f"input {md5(rd(x))} {x}\n" for x in _inputs))

# the structure call: every statement the full call runs, except the plain controls pass and 55 of the 57 mutants; the
# negative control, one function-body mutant (body_not_stripped: its primary control c_strip makes one get_message
# call on a 40-character message) and one ACL mutant (reader_granted_anon: c_catalogue reads the catalogue only)
STRUCTURE_MUTANTS = ['noop_probe', 'body_not_stripped', 'reader_granted_anon']
STRUCTURE_BASE = ['c_strip', 'c_catalogue']  # the two mutants' primary controls, once without a mutant: they must PASS
assert all(run_controls([c], 'base') in HARNESS for c in STRUCTURE_BASE)
_blocks = {m[0]: mut_block(*m) for m in MUTS if m[0] in STRUCTURE_MUTANTS}
for _mid, _b in _blocks.items():
    assert _b.count(f"pg_temp.rec('mutant:{_mid}'") == 1 and _b.count('MUTANT NOT RESTORED') == 1 and _b in HARNESS, _mid
_pre = HARNESS[:HARNESS.index('DO $controls4263t$')]
_pre_body = _pre[_pre.index('DO $guard4263t$'):]
_fx_start = "DO $fxt0_4263t$ BEGIN PERFORM pg_temp.rec('t_fixture_start', to_jsonb(clock_timestamp())); END $fxt0_4263t$;\n"
_rb = HARNESS[HARNESS.index('-- ================================================================ the rollback file, verbatim'):HARNESS.index('DO $end4263t$')]
HARNESS_STRUCTURE = (f"""-- harness-t-structure.sql (generated by {REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a rollback and must never be run on production.
-- BACKLOG-4263 sync 2.49, P9: the structure call. Every statement in it is byte-identical to its counterpart in
-- harness-t.sql (checked by gen.py check), so a pass proves those texts run: guard, timeouts, applied check, every helper
-- and control definition, the fixture, the fingerprint twice, the negative control, ONE function-body mutant
-- (body_not_stripped -> c_strip) and ONE ACL mutant (reader_granted_anon -> c_catalogue) end to end, after running those two
-- controls once without a mutant (they must PASS), the rollback step,
-- then RAISE 'T4263_STRUCTURE_OK <json>'. Not in it: the other 18 controls' plain pass, the other 55 mutants, the 100,001-row
-- loop.
-- Statement texts of harness-t.sql keep that file's name in their messages (byte-identical).
-- Locks: the fixture's row locks (as harness-t.sql: the fixture users' rows, the ONE row of cloud_release_switches
--   and of mcp_settings) until the RAISE; inside the undone mutant subtransactions the pg_proc row of
--   _mcp_r_get_message and the pg_namespace row of public (GRANT CREATE to mcp_reader); last, the rollback step:
--   ACCESS EXCLUSIVE on mcp_message_reads and mcp_call_log and, NOT MEASURED, a lock on auth.users.
-- Duration: NOT MEASURED; estimate about the fixtures call (3.2 s measured) plus under 2 s. Do not start it between
--   minute 15 and minute 30 of the hour. statement_timeout 240s.
""" + _pre_body.replace(LIB['fixtures'], _fx_start + LIB['fixtures'], 1) + """DO $structure4263t$
DECLARE res text; base jsonb := '{}'; o jsonb; applied boolean; fp2 text;
BEGIN
  PERFORM pg_temp.rec('t_start', to_jsonb(clock_timestamp()));
  PERFORM pg_temp.rec('baseline_fp', to_jsonb(pg_temp.fingerprint()));
  PERFORM pg_temp.rec('mode', to_jsonb('structure'::text));
  fp2 := pg_temp.fingerprint();
  PERFORM pg_temp.rec('fingerprints', jsonb_build_object('first', (SELECT v #>> '{}' FROM pg_temp.t_out WHERE k = 'baseline_fp'), 'second', fp2,
    'equal', fp2 IS NOT NULL AND fp2 = (SELECT v #>> '{}' FROM pg_temp.t_out WHERE k = 'baseline_fp')));
""" + run_controls(STRUCTURE_BASE, 'base') + """  PERFORM pg_temp.rec('controls_base', base);
""" + ''.join(_blocks[m] for m in STRUCTURE_MUTANTS) + """  PERFORM pg_temp.rec('t_mutants_end', to_jsonb(clock_timestamp()));
END
$structure4263t$;
""" + _rb + """DO $endstructure4263t$
BEGIN
  PERFORM pg_temp.rec('t_end', to_jsonb(clock_timestamp()));
  RAISE EXCEPTION 'T4263_STRUCTURE_OK %', (SELECT jsonb_object_agg(k, v) FROM pg_temp.t_out);
END
$endstructure4263t$;
""")
# byte-identity: every statement is a statement of harness-t.sql (or the fixtures call's start-time statement), except
# the structure driver (its three header lines and every mutant block are taken from harness-t.sql) and the end RAISE
_full_st = set(roles.split(HARNESS)) | set(roles.split(HARNESS_FIXTURES))
STRUCTURE_OWN = [st for st in roles.split(HARNESS_STRUCTURE) if st not in _full_st]
assert [st.split('$', 2)[1] for st in STRUCTURE_OWN] == ['structure4263t', 'endstructure4263t'], [st[:60] for st in STRUCTURE_OWN]
for _l in ("  PERFORM pg_temp.rec('t_start', to_jsonb(clock_timestamp()));\n", "  PERFORM pg_temp.rec('baseline_fp', to_jsonb(pg_temp.fingerprint()));\n",
           "  PERFORM pg_temp.rec('t_mutants_end', to_jsonb(clock_timestamp()));\nEND\n"):
    assert _l in HARNESS and _l in HARNESS_STRUCTURE, _l
assert HARNESS_STRUCTURE.count("pg_temp.rec('mutant:") == 3 and 'c_prune_loop();' not in HARNESS_STRUCTURE.split('DO $structure4263t$')[1]
assert "rec('controls', base)" not in HARNESS_STRUCTURE and HARNESS_STRUCTURE.count(LIB['fixtures']) == 1 and HARNESS_STRUCTURE.count(LIB['controls']) == 1
OUTS = {os.path.join(HERE, f'apply-{T_VERSION}.sql'): APPLY,
        os.path.join(HERE, 'harness-t-structure.sql'): HARNESS_STRUCTURE,
        os.path.join(HERE, 'harness-t-controls.sql'): HARNESS_CONTROLS,
        os.path.join(HERE, 'harness-t-fixtures.sql'): HARNESS_FIXTURES,
        os.path.join(HERE, 'harness-t-mutants.sql'): HARNESS_MUTANTS,
        os.path.join(HERE, 'answers-report.txt'): ANSWERS_REPORT,
        os.path.join(HERE, f'rollback-{T_VERSION}.sql'): ROLLBACK,
        os.path.join(HERE, 'harness-t.sql'): HARNESS}

# the role check over every test folder of the hosted-MCP and Keepr Cloud migrations (this run's generated files are
# checked as they are about to be written), plus the erase harness as composed at run time; pinned by `check`
_gen_texts = {os.path.relpath(p, REPO): v for p, v in OUTS.items()}
_role_files = roles.lane_files()
_role_per = roles.check(_role_files, {'(erase harness, composed)': roles.erase_harness_text()}, _gen_texts)
_role_wrong = [(f, o) for f, ops in _role_per.items() for o in ops if o[4] != o[5]]
_role_mig = [o for o in roles.model_after_migrations().ops if o[4] != o[5]]
_rd_gen = lambda x: _gen_texts[x] if x in _gen_texts else rd(x)
ROLES_REPORT = (f"# roles-report.txt (generated by {REL}/gen.py; do not hand-edit)\n"
                f"# statements on objects another role owns, with the role in force (roles.py); files: every .sql under\n"
                f"# supabase/tests/<folder> for the folders in roles.FOLDERS (roles.FRAGMENTS read under their block's role) and the\n"
                f"# erase harness as composed; owners from the migrations up to {roles.LAST}\n"
                f"files {len(_role_per)}\nstatements {sum(len(v) for v in _role_per.values())}\nwrong_role {len(_role_wrong)}\n"
                f"migration_wrong_role {len(_role_mig)}\n"
                + ''.join(f"{'WRONG' if o[4] != o[5] else 'ok'} {f}:{o[1]} {o[3]} owner {o[4]} role {o[5]}\n" for f, ops in _role_per.items() for o in ops)
                + ''.join(f"input {md5(_rd_gen(x))} {x}\n" for x in sorted(set(_role_files) | {f'{REL}/roles.py'})))
OUTS[os.path.join(HERE, 'roles-report.txt')] = ROLES_REPORT


def unwrap(raw):
    """The harness's RAISE text from kt-sql's output: drop its 'kt-sql: ...' status lines; when what is left is the
    Management API's JSON body {"message": "..."}, take the message; otherwise (plain psql-style text) keep it."""
    text = '\n'.join(l for l in raw.replace('\r\n', '\n').split('\n') if not l.startswith('kt-sql: ')).strip()
    try:
        body = json.loads(text)
    except ValueError:
        return text
    if isinstance(body, dict) and isinstance(body.get('message'), str):
        return body['message']
    return text


MODES = {'full': 'harness-t.sql', 'controls': 'harness-t-controls.sql', 'mutants': 'harness-t-mutants.sql'}


def transport(raw, marker):
    """(problem or None, the JSON text after the marker). The shape every harness call must have: exactly one line
    'kt-sql: HTTP 400'; the API's message is 'Failed to run sql query: ERROR:  P0001: <marker> {...}' with exactly one
    'ERROR:' outside the JSON (a result value may contain the word); the JSON closes right before '\\nCONTEXT:'."""
    lines = raw.replace('\r\n', '\n').split('\n')
    http = [l.strip() for l in lines if l.startswith('kt-sql: HTTP')]
    if http != ['kt-sql: HTTP 400']:
        note = ' (HTTP 200 with rows: the transaction COMMITTED, an incident)' if 'kt-sql: HTTP 200' in http else ''
        return f'transport: expected exactly one "kt-sql: HTTP 400" line, got {http or "none"}{note}', None
    msg = unwrap(raw)
    m = re.match(r'^(?:Failed to run sql query: )?ERROR:  ([0-9A-Z]{5}): ', msg)
    if not m:
        return 'transport: the message does not start with an ERROR and its SQLSTATE: ' + msg[:200].replace('\n', ' '), None
    if m.group(1) != 'P0001':
        return f'transport: SQLSTATE {m.group(1)} (only P0001, the harness RAISE, is a result): ' + msg[:200].replace('\n', ' '), None
    rest = msg[m.end():]
    if not rest.startswith(marker + ' '):
        nr = re.search(r'MUTANT NOT RESTORED (\w+)', rest)
        if nr:
            return f'NOT OK: MUTANT NOT RESTORED {nr.group(1)} (the catalogue differed from the baseline after that mutant)', None
        return f'transport: the message is not {marker}: ' + rest[:200].replace('\n', ' '), None
    body = rest[len(marker) + 1:]
    try:
        _, end = json.JSONDecoder().raw_decode(body)
    except ValueError as e:
        return f'transport: {marker} is not complete JSON ({e})', None
    extra = msg[:m.start()].count('ERROR:') + body[end:].count('ERROR:')
    if extra:
        return f"transport: expected exactly one 'ERROR:' outside the result JSON, got {extra + 1}", None
    if not body[end:].startswith('\nCONTEXT:'):
        return f'transport: the JSON does not close right before CONTEXT: {body[end:end + 60]!r}', None
    return None, body


def later_declared(raw):
    """None unless the call ended in the applied check's declared refusal (H4263T_LATER, P0001, one HTTP 400 line);
    then (lines, ok): ok only when it names exactly the later version 20261123180000."""
    declared_m1 = m1_declared(raw)   # the guard's refusal once 20261203100000 is in the ledger (same marker)
    if declared_m1 and declared_m1[1]:
        return declared_m1
    lines = raw.replace('\r\n', '\n').split('\n')
    if [l.strip() for l in lines if l.startswith('kt-sql: HTTP')] != ['kt-sql: HTTP 400']:
        return None
    msg = unwrap(raw)
    m = re.match(r'^(?:Failed to run sql query: )?ERROR:  P0001: ' + LATER_MARKER + ' ', msg)
    if not m:
        return None
    try:
        got, end = json.JSONDecoder().raw_decode(msg[m.end():])
    except ValueError:
        return [f'NOT OK: {LATER_MARKER} is not complete JSON'], False
    if got != {'later_version': W_VERSION} or not msg[m.end() + end:].startswith('\nCONTEXT:'):
        return [f'NOT OK: {LATER_MARKER} without the later version {W_VERSION}: {json.dumps(got)[:200]}'], False
    return [f'not applicable after {W_VERSION} (declared)'], True


def m1_declared(raw):  # the guard refusal; read by later_declared() in the reports
    """None unless the output is the guard's declared refusal (M1_MARKER, P0001); then (lines, ok): ok only when it names
    exactly M1_VERSION. Read as 'not applicable after 20261203100000 (declared)'."""
    text = raw
    for line in raw.replace('\r\n', '\n').split('\n'):
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if isinstance(j, dict) and isinstance(j.get('message'), str):
            text = j['message']
            break
    m = re.search(r'P0001: ' + M1_MARKER + r' ', text)
    if not m:
        return None
    try:
        got, _ = json.JSONDecoder().raw_decode(text[m.end():])
    except ValueError:
        return [f'NOT OK: {M1_MARKER} is not complete JSON'], False
    if got != {'later_version': M1_VERSION}:
        return [f'NOT OK: {M1_MARKER} without the later version {M1_VERSION}: {json.dumps(got)[:120]}'], False
    return [f'not applicable after {M1_VERSION} (declared)'], True


def m1_selftest(texts):
    """the one-hunk proof (every changed stage file = its text as it ran plus M1_HUNK once) and the declared-refusal
    reading; returns the number of failed cases"""
    bad = 0
    for f, want in sorted(M1_OLD_MD5.items()):
        t = texts[f]
        ok = t.count(M1_HUNK) == 1 and md5(t.replace(M1_HUNK, '', 1)) == want
        bad += not ok
        print(('ok   ' if ok else 'FAIL ') + f'one hunk: {f}: new {md5(t)} minus the guard refusal = {want} as it ran')
    wrapj = lambda m: json.dumps({'message': 'Failed to run sql query: ERROR:  P0001: ' + m + '\nCONTEXT:  PL/pgSQL function inline_code_block line 12 at RAISE\n'}) + '\nkt-sql: HTTP 400\n'
    for label, raw, want in (('the declared refusal after 20261203100000', wrapj(M1_MARKER + ' ' + json.dumps({'later_version': M1_VERSION})), True),
                             ('the declared refusal naming another version', wrapj(M1_MARKER + ' ' + json.dumps({'later_version': '20261123170000'})), False),
                             ('the declared refusal without its JSON', wrapj(M1_MARKER + ' {'), False)):
        r = m1_declared(raw)
        ok = r is not None and r[1] is want and (not want or r[0] == [f'not applicable after {M1_VERSION} (declared)'])
        bad += not ok
        print(('ok   ' if ok else 'FAIL ') + f'm1 refusal: {label}: {r}')
    return bad


def report(raw, expect=None):
    """(printed lines, ok) for one call. The call names its own mode ('full', 'controls', 'mutants'); with expect, a call
    of another mode is not ok. ok only when: every control is PASS (modes full, controls); every mutant is applied and
    caught (FAIL: from a primary control, none ERROR) or, if want=green, passes (modes full, mutants); the rollback step
    is ok (every mode). Unreadable output, a missing mode or zero tests is not ok."""
    declared = later_declared(raw)
    if declared:
        return declared
    prob, body = transport(raw, 'T4263_RESULT')
    if prob:
        return [prob if prob.startswith('NOT OK') else 'NOT OK: ' + prob], False
    res, _ = json.JSONDecoder().raw_decode(body)
    if not isinstance(res, dict) or res.get('mode') not in MODES:
        return ['NOT OK: T4263_RESULT names no known mode'], False
    mode = res['mode']
    if expect and mode != expect:
        return [f'NOT OK: this is the {mode} call ({MODES[mode]}), expected the {expect} call ({MODES[expect]})'], False
    out, bad = [f'mode: {mode} ({MODES[mode]})'], 0
    n_ctl = n_mut = n_neg = 0
    if mode in ('full', 'controls'):
        ctl = res.get('controls')
        if not isinstance(ctl, dict):
            return out + ['NOT OK: no controls object'], False
        for c in CONTROLS:
            v = ctl.get(c, 'MISSING')
            n_ctl += 1
            ok = v == 'PASS'
            bad += 0 if ok else 1
            out.append(f"{'PASS' if ok else 'FAIL'} {c} {'' if ok else str(v)[:900]}")
    elif 'controls' in res:
        return out + ['NOT OK: a mutants call carries a plain controls pass'], False
    if mode in ('full', 'mutants'):
        for mid, *_ in MUTS:
            o = res.get('mutant:' + mid)
            if mid in NEG_IDS:
                n_neg += 1
                good = isinstance(o, dict) and o.get('applied') is False and o.get('error') == NOT_APPLIED_ERROR
                bad += 0 if good else 1
                out.append(f"{'NEG_OK' if good else 'NEG_FAILED':14} {mid} (required: applied false, error {NOT_APPLIED_ERROR!r}) -> {json.dumps(o)[:300]}")
                continue
            n_mut += 1
            if not isinstance(o, dict):
                out.append(f'MISSING mutant {mid}')
                bad += 1
                continue
            vals = [str(o.get(c, 'MISSING')) for c in PRIMARY[mid]]
            if o.get('applied') is not True or 'error' in o:
                tag = 'NOT_APPLIED' if o.get('applied') is not True else 'CRASH'
            elif WANT[mid] == 'green':
                tag = 'EQUIV' if all(v == 'PASS' for v in vals) else 'UNEXPECTED_RED'
            elif any(v.startswith('ERROR') or v == 'MISSING' for v in vals):
                tag = 'CRASH'
            elif any(v.startswith('FAIL') for v in vals):
                tag = 'CAUGHT'
            else:
                tag = 'MISSED'
            bad += 0 if tag in ('CAUGHT', 'EQUIV') else 1
            out.append(f'{tag:14} {mid} want={WANT[mid]} -> {json.dumps(o)[:300]}')
    elif any(k.startswith('mutant:') for k in res):
        return out + ['NOT OK: a controls call carries mutant results'], False
    out.append(f"rollback: {res.get('rollback')}")
    if res.get('rollback') != 'ok':
        bad += 1
    out.append(f'controls={n_ctl} mutant_entries={n_mut + n_neg} (real={n_mut} + negative_control_required_not_applied={n_neg}) problems={bad}')
    if mode in ('full', 'mutants') and n_neg != len(NEG_IDS):
        out.append('NOT OK: the negative control is missing')
        return out, False
    if n_ctl + n_mut == 0:
        out.append('NOT OK: zero tests ran')
        return out, False
    return out, bad == 0


def report_split(raw_controls, raw_mutants):
    """The verdict of harness-t-controls.sql + harness-t-mutants.sql together: ok only when each is ok in its own mode.
    The two calls together run what harness-t.sql runs (each with its own fixtures and its own rollback step)."""
    lc, okc = report(raw_controls, 'controls')
    lm, okm = report(raw_mutants, 'mutants')
    verdict = 'OK' if okc and okm else 'NOT OK'
    return (['== controls call'] + lc + ['== mutants call'] + lm + [f'combined: {verdict} (controls {"ok" if okc else "NOT OK"}, '
                                                                     f'mutants {"ok" if okm else "NOT OK"})']), okc and okm


PROBE_KEYS = ('fixture_ms', 'strip_big1_ms', 'getm_big1_ms', 'big1_parts', 'big1_frame_bytes')
PARTS_RANGE = (55, 70)   # m_big1's part count as derived offline (about 60); outside it the size assumption is wrong


def fixtures_decision(t):
    """(decision, estimates, why) from the fixtures call's timings. decision: FULL, SPLIT or STOP.
    STOP when the probe failed, a value is missing, not a finite number or not above 0 (big1_parts: not a whole number),
    or the part count is outside PARTS_RANGE. Otherwise
    FULL if the full call's estimate is at most 45 s; else SPLIT if the controls and the mutants estimates are both at
    most 200 s; else STOP. Estimates (rule of thumb, not measured): the fixtures once, every get_message call on m_big1
    (all parts and the one after the last in c_c9b_parts_big, its first call, about 8 fast-failing mutant calls), plus a
    fixed allowance for every other call and the 100,001-row loops."""
    if not isinstance(t, dict) or t.get('getm_big1_ok') is not True:
        return 'STOP', None, 'probe: get_message of m_big1 part 1 did not answer ok'
    num = lambda v: not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
    bad = [k for k in PROBE_KEYS if not num(t.get(k)) or (k != 'big1_parts' and not t.get(k) > 0)]
    if bad:
        return 'STOP', None, 'probe: missing, not a finite number, or not above 0: ' + ', '.join(bad)
    parts = t['big1_parts']
    if parts != int(parts) or not PARTS_RANGE[0] <= parts <= PARTS_RANGE[1]:
        return 'STOP', None, f'probe: big1_parts {parts} is outside {PARTS_RANGE[0]}..{PARTS_RANGE[1]}'
    fx, gm, parts = float(t['fixture_ms']), float(t['getm_big1_ms']), int(parts)
    est = {'full': (fx + gm * (parts + 10) + 15000) / 1000, 'controls': (fx + gm * (parts + 2) + 8000) / 1000,
           'mutants': (fx + gm * 8 + 9000) / 1000}
    if est['full'] <= 45:
        return 'FULL', est, 'full call estimate at most 45 s'
    if est['controls'] <= 200 and est['mutants'] <= 200:
        return 'SPLIT', est, 'full call estimate over 45 s; both split calls at most 200 s'
    return 'STOP', est, 'a split call estimate is over 200 s'


def report_fixtures(raw):
    """(text, ok) for harness-t-fixtures.sql's output. ok only when T4263_FIXTURES_OK carries every expected count, the
    timing probe answered ok with numbers, and the decision is FULL or SPLIT; NOT OK or STOP otherwise (exit 1)."""
    declared = later_declared(raw)
    if declared:
        return '\n'.join(declared[0]) + ('\ndecision: NOT APPLICABLE (declared)' if declared[1] else '\ndecision: STOP (not the declared refusal)'), declared[1]
    prob, body = transport(raw, 'T4263_FIXTURES_OK')
    if prob:
        return 'NOT OK: the fixtures call did not succeed: ' + prob + '\ndecision: STOP (the fixtures call did not succeed)', False
    got, _ = json.JSONDecoder().raw_decode(body)
    if not isinstance(got, dict):
        return 'NOT OK: T4263_FIXTURES_OK is not an object' + '\ndecision: STOP (the fixtures call did not succeed)', False
    t = got.get('timings') if isinstance(got.get('timings'), dict) else {}
    tline = 'timings: ' + json.dumps(t, sort_keys=True)
    diff = {k: (got.get(k), v) for k, v in FIXTURE_EXPECT.items() if got.get(k) != v}
    if diff:
        return 'NOT OK: counts differ (got, expected): ' + json.dumps(diff) + '\n' + tline + '\ndecision: STOP (counts)', False
    decision, est, why = fixtures_decision(t)
    if est is None:
        return 'NOT OK: ' + why + '\n' + tline + '\ndecision: STOP (no estimate from a failed probe)', False
    eline = (f"decision: {decision} ({why}); estimates: full {est['full']:.3f} s, controls {est['controls']:.3f} s, "
             f"mutants {est['mutants']:.3f} s")
    if decision == 'STOP':
        return 'NOT OK: fixtures ran, but no call fits the rule\n' + tline + '\n' + eline, False
    return 'OK: fixtures ran to the end; counts as expected\n' + tline + '\n' + eline, True


def report_structure(raw):
    """(lines, ok) for harness-t-structure.sql. ok only when: the transport shape holds (as for the other calls); the mode
    is 'structure'; both fingerprints are present and equal; the negative control reads NOT_APPLIED; body_not_stripped and
    reader_granted_anon are applied and caught (every primary control FAIL, none ERROR, no error); the rollback step is
    ok; and nothing else ran (no controls pass, no other mutant)."""
    declared = later_declared(raw)
    if declared:
        return declared
    prob, body = transport(raw, 'T4263_STRUCTURE_OK')
    if prob:
        return [prob if prob.startswith('NOT OK') else 'NOT OK: ' + prob], False
    res, _ = json.JSONDecoder().raw_decode(body)
    out, bad = [], []
    if not isinstance(res, dict) or res.get('mode') != 'structure':
        return ['NOT OK: the result is not from the structure call'], False
    fp = res.get('fingerprints')
    fp_ok = (isinstance(fp, dict) and fp.get('equal') is True and isinstance(fp.get('first'), str) and len(fp['first']) == 32
             and fp.get('first') == fp.get('second') == res.get('baseline_fp'))
    out.append(f"fingerprints: {'equal' if fp_ok else 'NOT EQUAL OR MISSING'} {json.dumps(fp)[:200]}")
    if not fp_ok:
        bad.append('fingerprints')
    cb = res.get('controls_base')
    cb_ok = isinstance(cb, dict) and sorted(cb) == sorted(STRUCTURE_BASE) and all(cb[c] == 'PASS' for c in STRUCTURE_BASE)
    out.append(f"controls without a mutant ({', '.join(STRUCTURE_BASE)}): {'PASS' if cb_ok else 'NOT PASS'} {json.dumps(cb)[:300]}")
    if not cb_ok:
        bad.append('controls_base')
    neg = res.get('mutant:noop_probe')
    neg_ok = isinstance(neg, dict) and neg.get('applied') is False and neg.get('error') == NOT_APPLIED_ERROR
    out.append(f"{'NEG_OK' if neg_ok else 'NEG_FAILED':14} noop_probe -> {json.dumps(neg)[:200]}")
    if not neg_ok:
        bad.append('noop_probe')
    for mid in STRUCTURE_MUTANTS[1:]:
        o = res.get('mutant:' + mid)
        vals = [str(o.get(c, 'MISSING')) for c in PRIMARY[mid]] if isinstance(o, dict) else []
        if not isinstance(o, dict):
            tag = 'MISSING'
        elif o.get('applied') is not True:
            tag = 'NOT_APPLIED'
        elif 'error' in o or any(v.startswith('ERROR') or v == 'MISSING' for v in vals):
            tag = 'CRASH'
        elif vals and all(v.startswith('FAIL') for v in vals):
            tag = 'CAUGHT'
        else:
            tag = 'MISSED'
        out.append(f'{tag:14} {mid} -> {json.dumps(o)[:300]}')
        if tag != 'CAUGHT':
            bad.append(mid)
    extra = sorted(k for k in res if k == 'controls' or (k.startswith('mutant:') and k[7:] not in STRUCTURE_MUTANTS))
    if extra:
        out.append('NOT OK: the structure call ran more than it should: ' + ', '.join(extra[:5]))
        bad.append('extra')
    out.append(f"rollback: {res.get('rollback')}")
    if res.get('rollback') != 'ok':
        bad.append('rollback')
    ts = {}
    for k in ('t_fixture_start', 't_start', 't_mutants_end', 't_end'):
        try:
            from datetime import datetime
            v = re.sub(r'\.(\d+)', lambda m: '.' + (m.group(1) + '000000')[:6], str(res.get(k)).replace('Z', '+00:00'))
            ts[k] = datetime.fromisoformat(v)
        except ValueError:
            ts[k] = None
    d = lambda a, b: f'{(ts[b] - ts[a]).total_seconds():.3f} s' if ts[a] and ts[b] else 'unknown'
    out.append(f"durations: fixture {d('t_fixture_start', 't_start')}, fingerprints and mutant blocks {d('t_start', 't_mutants_end')}, "
               f"rollback step {d('t_mutants_end', 't_end')}")
    out.append(f"structure: {'OK' if not bad else 'NOT OK (' + ', '.join(bad) + ')'}")
    return out, not bad


def selftest(green_ok=False):
    """report() on canned outputs in both transport shapes. With green_ok (the selftest's own control) a missed mutant
    is asserted to be ok, which must fail."""
    def full(mutant_override=None, control_override=None, rollback='ok', mode='full'):
        res = {'mode': mode, 'controls': {c: 'PASS' for c in CONTROLS}, 'rollback': rollback}
        if control_override:
            res['controls'].update(control_override)
        for mid, *_ in MUTS:
            o = {c: ('PASS' if WANT[mid] == 'green' else 'FAIL: x') for c in PRIMARY[mid]}
            o.update({'applied': True, 'want': WANT[mid]})
            if mid in NEG_IDS:
                o = {'error': NOT_APPLIED_ERROR, 'applied': False, 'want': WANT[mid]}
            res['mutant:' + mid] = o
        if mutant_override:
            res['mutant:' + mutant_override[0]] = mutant_override[1]
        if mode == 'controls':
            res = {k: v for k, v in res.items() if not k.startswith('mutant:')}
        if mode == 'mutants':
            del res['controls']
        return 'T4263_RESULT ' + json.dumps(res)
    # the shape kt-sql prints: the Management API's JSON body, then its status line
    wrap = lambda t, code='P0001', http='kt-sql: HTTP 400': (json.dumps({'message': f'Failed to run sql query: ERROR:  {code}: ' + t
                                                                 + '\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\n'})
                                                                 + ('\n' + http if http else '') + '\n')
    plain = lambda t: 'ERROR:  ' + t + '\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE'
    neg = [m[0] for m in MUTS if m[0] in NEG_IDS][0]
    red = [m[0] for m in MUTS if WANT[m[0]] == 'red'][0]
    missed = (red, {**{c: 'PASS' for c in PRIMARY[red]}, 'applied': True, 'want': 'red'})
    crash = (red, {**{c: 'ERROR XX000 boom' for c in PRIMARY[red]}, 'applied': True, 'want': 'red'})
    controls_only = full(mode='controls')
    cases = [('full, wrapped', wrap(full()), True),
             ('controls only, wrapped', wrap(controls_only), True),
             ('missed mutant', wrap(full(missed)), green_ok), ('crash is not caught', wrap(full(crash)), False),
             ('failed control', wrap(full(control_override={CONTROLS[0]: 'FAIL: x'})), False),
             ('failed rollback', wrap(full(rollback='ERROR x')), False),
             ('truncated', wrap(full())[:400], False), ('no result', wrap('something else'), False),
             ('mutants only, wrapped', wrap(full(mode='mutants')), True),
             ('mutants only, a missed mutant', wrap(full(missed, mode='mutants')), green_ok),
             ('no mode named', wrap(full().replace('"mode": "full", ', '')), False),
             # the shape SR's by-eye checks name: plain psql text has no HTTP status line, so it is not a harness result
             ('plain psql text, no kt-sql status line', plain(full()), False, 'HTTP 400'),
             ('HTTP 200 (committed)', wrap(full(), http='kt-sql: HTTP 200'), False, 'COMMITTED'),
             ('no HTTP status line', wrap(full(), http=None), False, 'HTTP 400'),
             ('two HTTP status lines', wrap(full()) + 'kt-sql: HTTP 400\n', False, 'HTTP 400'),
             ('ERROR: inside a result value', wrap(full((neg, {'error': NOT_APPLIED_ERROR, 'applied': False, 'want': 'not_applied', 'note': 'ERROR:  x'}))), True),
             ('two ERROR lines', wrap(full()).replace('\\nCONTEXT:', '\\nERROR:  P0001: again\\nCONTEXT:', 1), False, "exactly one 'ERROR:'"),
             ('SQLSTATE 57014 (statement timeout)', wrap('canceling statement due to statement timeout', code='57014'), False, 'SQLSTATE 57014'),
             ('SQLSTATE 55P03 (lock timeout)', wrap('canceling statement due to lock timeout', code='55P03'), False, 'SQLSTATE 55P03'),
             ('SQLSTATE P0002 with a result', wrap(full(), code='P0002'), False, 'SQLSTATE P0002'),
             ('JSON not closed right before CONTEXT', wrap(full() + ' trailing'), False, 'right before CONTEXT'),
             ('MUTANT NOT RESTORED', wrap('MUTANT NOT RESTORED reader_granted_anon'), False, 'NOT OK: MUTANT NOT RESTORED reader_granted_anon (the catalogue differed'),
             ('negative control missing', wrap(full().replace(f'"mutant:{neg}"', '"x_absent"')), False, 'NEG_FAILED'),
             ('negative control applied', wrap(full((neg, {'applied': True, 'want': 'not_applied'}))), False, 'NEG_FAILED'),
             ('negative control: another error', wrap(full((neg, {'applied': False, 'error': 'boom', 'want': 'not_applied'}))), False, 'NEG_FAILED'),
             ('mutants only: negative control missing', wrap(full(mode='mutants').replace(f'"mutant:{neg}"', '"x_absent"')), False, 'NEG_FAILED'),
             # after 20261123180000: only the applied check's declared refusal naming that version reads as not applicable
             ('after 180000: the declared refusal', wrap(LATER_MARKER + ' ' + json.dumps({'later_version': W_VERSION})), True),
             ('after 180000: the harness ran (no refusal)', wrap(full()), True),
             ('after 180000: another SQLSTATE', wrap(LATER_MARKER + ' ' + json.dumps({'later_version': W_VERSION}), code='42883'), False, 'SQLSTATE 42883'),
             ('after 180000: another refusal (P0001)', wrap("harness-t.sql: migration 20261123140000 is not applied at this file's text"), False, 'is not T4263_RESULT'),
             ('the declared refusal without the later version', wrap(LATER_MARKER + ' ' + json.dumps({'later_version': None})), False, 'without the later version'),
             ('the declared refusal naming another version', wrap(LATER_MARKER + ' ' + json.dumps({'later_version': '20261123170000'})), False, 'without the later version')]
    split_cases = [('split ok', wrap(full(mode='controls')), wrap(full(mode='mutants')), True),
                   ('split: controls part missing', wrap('something else'), wrap(full(mode='mutants')), False),
                   ('split: mutants part missing', wrap(full(mode='controls')), wrap(full())[:300], False),
                   ('split: a control fails', wrap(full(control_override={CONTROLS[0]: 'FAIL: x'}, mode='controls')), wrap(full(mode='mutants')), False),
                   ('split: a mutant crashes', wrap(full(mode='controls')), wrap(full(crash, mode='mutants')), False),
                   ('split: mutants rollback failed', wrap(full(mode='controls')), wrap(full(rollback='ERROR x', mode='mutants')), False),
                   ('split: the full call given as a part', wrap(full()), wrap(full(mode='mutants')), False),
                   ('split: parts swapped', wrap(full(mode='mutants')), wrap(full(mode='controls')), False)]
    sample = '/Users/daniel/Developer/Mad/scratchpad/4263/sync2/window1/s1-run2-out.txt'
    bad = 0
    for name, raw, want, *need in cases:
        lines, got = report(raw)
        why = '' if got else ' (' + next((l for l in lines if l.startswith(('NOT OK', 'NEG_FAILED', 'MISSED', 'CRASH', 'FAIL', 'rollback: E', 'MISSING'))), lines[-1])[:220] + ')'
        right = got == want and all(x in why for x in need)
        print(f"{'ok ' if right else 'BAD'} {name}: report ok={got}, expected {want}{' for ' + repr(need[0]) if need else ''}{why}")
        bad += not right
    if os.path.exists(sample):  # a real captured transport output (another harness): unwrap must find its RAISE text
        u = unwrap(open(sample, encoding='utf-8').read())
        found = 'S1_RESULT {' in u
        print(f"{'ok ' if found else 'BAD'} real kt-sql sample unwrapped ({len(u)} characters)")
        bad += not found
    for name, rc, rm, want in split_cases:
        got = report_split(rc, rm)[1]
        print(f"{'ok ' if got == want else 'BAD'} {name}: report-split ok={got}, expected {want}")
        bad += got != want
    cases += [(n_, None, w) for n_, _, _, w in split_cases]
    fwrap = wrap
    def T(fx_ms, gm_ms, parts, ok=True, drop=None, **over):
        tm = {'fixture_ms': fx_ms, 'getm_big1_ms': gm_ms, 'big1_parts': parts, 'strip_big1_ms': 200, 'strip_big1_chars': 833334,
              'getm_big1_ok': ok, 'big1_frame_bytes': 56000, 'big1_part1_bytes': 86000, **over}
        if drop:
            tm.pop(drop)
        return fwrap('T4263_FIXTURES_OK ' + json.dumps({**FIXTURE_EXPECT, 'timings': tm}))  # NaN/Infinity: Python's json writes them
    # full = (fx + gm*(parts+10) + 15000)/1000; controls = (fx + gm*(parts+2) + 8000)/1000; mutants = (fx + 8*gm + 9000)/1000
    fcases = [('fixtures: no timings at all', fwrap('T4263_FIXTURES_OK ' + json.dumps(FIXTURE_EXPECT)), False),
              ('fixtures crashed', fwrap('FIXTURE tombstone message failed: {}'), False),
              ('fixtures count differs', fwrap('T4263_FIXTURES_OK ' + json.dumps({**FIXTURE_EXPECT, 'A_files': 1004})), False),
              ('fixtures truncated', fwrap('T4263_FIXTURES_OK {"A_deals": 6'), False),
              ('probe failed: getm not ok, parts null', T(3000, 15, None, ok=False), False),
              ('probe failed: getm not ok, parts present', T(3000, 15, 60, ok=False), False),
              ('probe: a timing missing', T(3000, 400, 60, drop='strip_big1_ms'), False),
              ('probe: a timing not a number', fwrap('T4263_FIXTURES_OK ' + json.dumps({**FIXTURE_EXPECT, 'timings': {'fixture_ms': '3000', 'getm_big1_ms': 400, 'big1_parts': 60, 'strip_big1_ms': 1, 'big1_frame_bytes': 1, 'getm_big1_ok': True}})), False),
              ('FULL: full estimate exactly 45 s', T(23000, 100, 60), True),
              ('SPLIT: full estimate just over 45 s', T(23001, 100, 60), True),
              ('SPLIT: controls estimate exactly 200 s', T(130000, 1000, 60), True),
              ('STOP: controls estimate just over 200 s', T(130001, 1000, 60), False),
              ('SPLIT: mutants estimate exactly 200 s', T(190920, 10, 55), True),
              ('STOP: mutants estimate just over 200 s', T(190921, 10, 55), False),
              ('STOP: parts 54', T(10000, 100, 54), False),
              ('FULL: parts 55', T(10000, 100, 55), True),
              ('FULL: parts 70', T(10000, 100, 70), True),
              ('STOP: parts 71', T(10000, 100, 71), False),
              ('STOP: getm 0 ms', T(3000, 0, 60), False, 'getm_big1_ms'),
              ('STOP: getm negative', T(3000, -500, 60), False, 'getm_big1_ms'),
              ('STOP: fixture negative', T(-1000000, 400, 60), False, 'fixture_ms'),
              ('STOP: getm -inf', T(3000, float('-inf'), 60), False, 'getm_big1_ms'),
              ('STOP: getm +inf', T(3000, float('inf'), 60), False, 'getm_big1_ms'),
              ('STOP: getm NaN', T(3000, float('nan'), 60), False, 'getm_big1_ms'),
              ('STOP: parts NaN', T(3000, 400, float('nan')), False, 'big1_parts'),
              ('STOP: parts not whole', T(3000, 400, 60.5), False, 'big1_parts'),
              ('STOP: frame bytes 0', T(3000, 400, 60, big1_frame_bytes=0), False, 'big1_frame_bytes'),
              ('STOP: strip negative', T(3000, 400, 60, strip_big1_ms=-1), False, 'strip_big1_ms'),
              ('STOP: getm ok key absent', T(3000, 400, 60, drop='getm_big1_ok'), False, 'did not answer ok'),
              ('STOP: frame bytes absent', T(3000, 400, 60, drop='big1_frame_bytes'), False, 'big1_frame_bytes'),
              ('STOP: fixtures HTTP 200', wrap('T4263_FIXTURES_OK ' + json.dumps(FIXTURE_EXPECT), http='kt-sql: HTTP 200'), False, 'COMMITTED'),
              ('STOP: fixtures SQLSTATE 57014', wrap('canceling statement due to statement timeout', code='57014'), False, 'SQLSTATE 57014'),
              ('STOP: fixtures SQLSTATE 55P03', wrap('canceling statement due to lock timeout', code='55P03'), False, 'SQLSTATE 55P03'),
              ('STOP: fixtures two ERROR lines', T(3000, 400, 60).replace('\\nCONTEXT:', '\\nERROR:  P0001: again\\nCONTEXT:', 1), False, "exactly one 'ERROR:'"),
              ('STOP: fixtures JSON not closed before CONTEXT', wrap('T4263_FIXTURES_OK ' + json.dumps(FIXTURE_EXPECT) + ' x'), False, 'right before CONTEXT'),
              ('fixtures after 180000: the declared refusal', wrap(LATER_MARKER + ' ' + json.dumps({'later_version': W_VERSION})), True, 'not applicable after 20261123180000 (declared)'),
              ('STOP: fixtures, the declared refusal without the later version', wrap(LATER_MARKER + ' {}'), False, 'without the later version'),
              ('STOP: fixtures, another refusal (P0001)', wrap("harness-t.sql: migration 20261123140000 is not applied at this file's text"), False)]
    for name, raw, want, *need in fcases:
        text, got = report_fixtures(raw)
        dec = re.search(r'^decision: (FULL|SPLIT|STOP)\b', text, re.M)
        dec = dec.group(1) if dec else None
        want_dec = name.split(':')[0] if name.split(':')[0] in ('FULL', 'SPLIT', 'STOP') else ('STOP' if not want else None)
        right = got == want and (want_dec is None or dec == want_dec) and all(x in text for x in need)
        print(f"{'ok ' if right else 'BAD'} {name}: report-fixtures ok={got} decision={dec}, expected {want} {want_dec or ''}")
        bad += not right
    cases += fcases
    def S(**over):
        res = {'mode': 'structure', 'baseline_fp': 'a' * 32, 'fingerprints': {'first': 'a' * 32, 'second': 'a' * 32, 'equal': True},
               'controls_base': {'c_strip': 'PASS', 'c_catalogue': 'PASS'},
               'mutant:noop_probe': {'error': NOT_APPLIED_ERROR, 'applied': False, 'want': 'not_applied'},
               'mutant:body_not_stripped': {'c_strip': 'FAIL: x', 'applied': True, 'want': 'red'},
               'mutant:reader_granted_anon': {'c_catalogue': 'FAIL: x', 'applied': True, 'want': 'red'}, 'rollback': 'ok',
               't_fixture_start': '2026-11-23T10:00:00.12345+00:00', 't_start': '2026-11-23T10:00:03.2+00:00',
               't_mutants_end': '2026-11-23T10:00:04.000+00:00', 't_end': '2026-11-23T10:00:05.000+00:00'}
        for k, v in over.items():
            k = k.replace('__', ':')
            if v is None:
                res.pop(k, None)
            else:
                res[k] = v
        return 'T4263_STRUCTURE_OK ' + json.dumps(res)
    scases = [('structure ok', wrap(S()), True, 'structure: OK'),
              ('structure: durations read from PostgreSQL timestamps', wrap(S()), True, 'durations: fixture 3.077 s'),
              ('structure: a control fails without a mutant', wrap(S(controls_base={'c_strip': 'PASS', 'c_catalogue': 'FAIL: x'})), False, 'controls_base'),
              ('structure: controls without a mutant missing', wrap(S(controls_base=None)), False, 'controls_base'),
              ('structure: fingerprints differ', wrap(S(fingerprints={'first': 'a' * 32, 'second': 'b' * 32, 'equal': False})), False, 'fingerprints'),
              ('structure: equal true but values differ', wrap(S(fingerprints={'first': 'a' * 32, 'second': 'b' * 32, 'equal': True})), False, 'fingerprints'),
              ('structure: fingerprints missing', wrap(S(fingerprints=None)), False, 'fingerprints'),
              ('structure: negative control applied', wrap(S(mutant__noop_probe={'applied': True})), False, 'noop_probe'),
              ('structure: negative control missing', wrap(S(mutant__noop_probe=None)), False, 'noop_probe'),
              ('structure: body mutant not applied', wrap(S(mutant__body_not_stripped={'c_strip': 'FAIL: x', 'applied': False})), False, 'NOT_APPLIED'),
              ('structure: body mutant control ERROR', wrap(S(mutant__body_not_stripped={'c_strip': 'ERROR 42883 x', 'applied': True})), False, 'CRASH'),
              ('structure: body mutant error', wrap(S(mutant__body_not_stripped={'error': 'boom', 'applied': True})), False, 'CRASH'),
              ('structure: body mutant missed', wrap(S(mutant__body_not_stripped={'c_strip': 'PASS', 'applied': True})), False, 'MISSED'),
              ('structure: ACL mutant not applied', wrap(S(mutant__reader_granted_anon={'error': NOT_APPLIED_ERROR, 'applied': False})), False, 'NOT_APPLIED'),
              ('structure: ACL mutant missing', wrap(S(mutant__reader_granted_anon=None)), False, 'MISSING'),
              ('structure: rollback failed', wrap(S(rollback='ERROR 2BP01 x')), False, 'rollback'),
              ('structure: a controls pass ran', wrap(S(controls={})), False, 'more than it should'),
              ('structure: another mutant ran', wrap(S(mutant__prune_one_day={'applied': True})), False, 'more than it should'),
              ('structure: wrong mode', wrap(S(mode='full')), False, 'not from the structure call'),
              ('structure: the full call given', wrap(full()), False, 'not T4263_STRUCTURE_OK'),
              ('structure after 180000: the declared refusal', wrap(LATER_MARKER + ' ' + json.dumps({'later_version': W_VERSION})), True, 'not applicable after 20261123180000 (declared)'),
              ('structure: the declared refusal naming another version', wrap(LATER_MARKER + ' ' + json.dumps({'later_version': '1'})), False, 'without the later version'),
              ('structure: HTTP 200', wrap(S(), http='kt-sql: HTTP 200'), False, 'COMMITTED'),
              ('structure: SQLSTATE 42725', wrap('operator is not unique: text || "char"', code='42725'), False, 'SQLSTATE 42725'),
              ('structure: MUTANT NOT RESTORED', wrap('MUTANT NOT RESTORED body_not_stripped'), False, 'MUTANT NOT RESTORED body_not_stripped (the catalogue differed'),
              ('structure: JSON not closed before CONTEXT', wrap(S() + ' x'), False, 'right before CONTEXT')]
    for name, raw, want, need in scases:
        lines, got = report_structure(raw)
        text = '\n'.join(lines)
        right = got == want and need in text
        print(f"{'ok ' if right else 'BAD'} {name}: report-structure ok={got}, expected {want} for {need!r}")
        bad += not right
    cases += scases
    bad += m1_selftest({os.path.basename(p): v for p, v in OUTS.items()})
    print(f'selftest: {len(cases)} cases, {bad} wrong')
    return 1 if bad else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a and a[0] == 'report-split':
        lines, ok = report_split(open(a[1], encoding='utf-8').read(), open(a[2], encoding='utf-8').read())
        print('\n'.join(lines))
        sys.exit(0 if ok else 1)
    if a and a[0] == 'report':
        lines, ok = report(open(a[1], encoding='utf-8').read(), a[2] if len(a) > 2 else None)
        print('\n'.join(lines))
        sys.exit(0 if ok else 1)
    if a and a[0] == 'report-fixtures':
        line, ok = report_fixtures(open(a[1], encoding='utf-8').read())
        print(line)
        sys.exit(0 if ok else 1)
    if a and a[0] == 'report-structure':
        lines, ok = report_structure(open(a[1], encoding='utf-8').read())
        print('\n'.join(lines))
        sys.exit(0 if ok else 1)
    if a and a[0] == 'selftest':
        sys.exit(selftest(green_ok=len(a) > 1 and a[1] == '--control-green-ok'))
    if a and a[0] == 'check':
        import importlib.util as _ilu
        _cs = _ilu.spec_from_file_location('call_shape4263', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'backlog-4263-sync2-t', 'call_shape.py'))
        call_shape = _ilu.module_from_spec(_cs); _cs.loader.exec_module(call_shape)
        _shape_ok = call_shape.gen_check(os.path.dirname(os.path.abspath(__file__)), {'harness-t.sql': 'rolled_back', 'harness-t-controls.sql': 'rolled_back', 'harness-t-mutants.sql': 'rolled_back', 'harness-t-fixtures.sql': 'rolled_back', 'harness-t-structure.sql': 'rolled_back', 'apply-20261123140000.sql': 'commits', 'rollback-20261123140000.sql': 'commits'})
        if not _shape_ok:
            sys.exit(1)
        mutants(show=True)
        bad = arity_problems(HARNESS)
        for b in bad:
            print('CALL MISMATCH', b)
        print(f'pg_temp calls checked against their definitions: {len(bad)} mismatches')
        if bad:
            sys.exit(1)
        for f, expr, lit, fns in _ans['findings']:
            print(f"ANSWER MISMATCH {f}: {lit!r} is not emitted by {','.join(fns)}: {expr}")
        print(f"answers compared with product functions: {_ans['checked']} checked, {len(_ans['findings'])} not emitted, "
              f"{len(_ans['unchecked'])} not checkable")
        if _ans['findings'] or _ans['checked'] == 0:
            sys.exit(1)
        _cast = [(os.path.relpath(p_, REPO), x) for p_, v in OUTS.items() if p_.endswith('.sql') for x in casts.findings(v)]
        _cast += [(f'{REL}/lib/{n}.sql', x) for n in ('helpers', 'fixtures', 'controls') for x in casts.findings(LIB[n])]
        for f, x in _cast:
            print(f'CAST {f}:{x[0]} {x[1]} ({x[2]}) {x[3]} without an explicit cast: {x[4]}')
        print(f'cast check: {len([p_ for p_ in OUTS if p_.endswith(".sql")]) + 3} files, {len(_cast)} findings')
        if _cast:
            sys.exit(1)
        print(f'structure call: {len(roles.split(HARNESS_STRUCTURE))} statements, all but {len(STRUCTURE_OWN)} byte-identical to harness-t.sql '
              f'(the structure driver, whose header lines and {len(STRUCTURE_MUTANTS)} blocks are, and the end RAISE)')
        for f, o in _role_wrong:
            print(f'WRONG ROLE {f}:{o[1]} {o[3]} (owner {o[4]}, role {o[5]}): {o[2]}')
        print(f'statements on objects another role owns: {sum(len(v) for v in _role_per.values())} in {len(_role_per)} files, '
              f'{len(_role_wrong)} under the wrong role; migrations: {len(_role_mig)}')
        if _role_wrong:
            sys.exit(1)
        stale = [p for p, v in OUTS.items() if not os.path.exists(p) or open(p, encoding='utf-8').read() != v]
        for p in stale:
            print('differs:', os.path.relpath(p, REPO))
        print(f'{len(MUTS) - len(NEG_IDS)} mutants, every fragment matched exactly once; {len(NEG_IDS)} negative control; {len(CONTROLS)} controls')
        sys.exit(1 if stale else 0)
    if a:
        print(__doc__)
        sys.exit(2)
    for p, v in OUTS.items():
        open(p, 'w', encoding='utf-8').write(v)
        print('written', os.path.relpath(p, REPO), md5(v))
