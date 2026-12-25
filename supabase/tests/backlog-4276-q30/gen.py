#!/usr/bin/env python3
"""BACKLOG-4276 q30: migration 20261229100000 "Submissions report rows, linear" and its rolled-back controls.

Writes (python3 -I gen.py):
  supabase/migrations/20261229100000_backlog_4276_submissions_rows_linear.sql   the migration
  supabase/tests/backlog-4276-q30/apply-20261229100000.sql                     the migration text unchanged, then its ledger row
  supabase/tests/backlog-4276-q30/rollback-20261229100000.sql                  restores 20261114100000's statement byte for byte,
                                                                               deletes the ledger row
  supabase/tests/backlog-4276-q30/postcheck-20261229100000.sql                 read-only, after the apply commits
  supabase/tests/backlog-4276-q30/harness-4276q30-*.sql                        staged rolled-back calls (WRITTEN, NOT SENT):
                                                                               s0 first (every mechanism once), then e1, e2,
                                                                               e3 (equivalence sweep) and k1 (cost)

What the migration does:
  - public.broker_report_submissions_rows_multi(...): the body only. The brokerage's non-uploading rows in the caller's
    scope are read once into a MATERIALIZED CTE; the latest-version test is an anti-join on that CTE. The new text is the
    rewrite measured on the hosted test database (probe_vis.py RM_CTE / RM_FROM_F1, "rows_multi F1", pm_comments 209c2631)
    put in place of the core of 20261114100000's body; every other byte of the statement is 20261114100000's.
  - REVOKE / GRANT restated as 20261114100000 wrote them. The post-check requires owner, language, result type,
    arguments and ACL to equal what the pre-check read (CREATE OR REPLACE keeps them).
  - Pre-check: 20261220190000 in the ledger, 20261229100000 not, the function at 20261114100000's body (md5 08ea5308),
    owner postgres, SECURITY INVOKER, STABLE, search_path=public, plpgsql, EXECUTE for authenticated only of the three.

  python3 -I gen.py                 write the files
  python3 -I gen.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen.py bodies          every body md5
  python3 -I gen.py combos          the equivalence sweep, per call and group
  python3 -I gen.py footprint       what the harness calls write, for the send note
  python3 -I gen.py judge <answers> [call]   verdict on the saved answers (all calls, or one)
  python3 -I gen.py selftest [--control-green-ok]   planted answers, every mutation proven to apply, every static
                                                     rule red on a plant (--control-green-ok: the negative control)
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4276-q30'
sys.path.insert(0, os.path.join(REPO, 'supabase', 'tests', 'backlog-4276'))
import gen_t1 as G1  # noqa: E402
import gen_t2 as G2  # noqa: E402
import harness_t1 as H1  # noqa: E402
import harness_t2 as H2  # noqa: E402
import probe_t2 as P  # noqa: E402
import probe_vis as PV  # noqa: E402

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"
edit = G1.edit

V = '20261229100000'
NAME = 'backlog_4276_submissions_rows_linear'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
PREV = '20261220190000'
SRC_V = '20261114100000'
M_SRC = f'supabase/migrations/{SRC_V}_backlog_3513_submissions_rows_multi.sql'
FN = 'broker_report_submissions_rows_multi'
SIG = 'public.broker_report_submissions_rows_multi(uuid,uuid,text[],uuid[],timestamptz,timestamptz,text,integer,integer)'
D = '$function$'

# ------------------------------------------------------------------------------------------------ the old statement
# 20261114100000's statement: the function through '$function$;', the blank line, its REVOKE and GRANT lines, byte for byte
_src = rd(M_SRC)
_i = _src.index(f'CREATE OR REPLACE FUNCTION public.{FN}(')
_j = _src.index(f'\n{D};\n', _i) + len(f'\n{D};')
OLD_FN = _src[_i:_j]
assert OLD_FN == G2.statement(M_SRC, FN, D)[:-1], 'the function text is not the one gen_t2.statement reads'
OLD_GRANTS = _src[_j:_src.index(' TO authenticated;\n', _j) + len(' TO authenticated;\n')]
OLD_STMT = OLD_FN + OLD_GRANTS
assert _src.count(OLD_STMT) == 1 and _src.endswith(OLD_STMT), 'the statement is not the file\'s last text'
assert OLD_GRANTS == (f"\n\nREVOKE EXECUTE ON FUNCTION public.{FN}(uuid, uuid, text[], uuid[], timestamptz, timestamptz, text, integer, integer) FROM PUBLIC, anon;\n"
                      f"GRANT EXECUTE ON FUNCTION public.{FN}(uuid, uuid, text[], uuid[], timestamptz, timestamptz, text, integer, integer) TO authenticated;\n"), OLD_GRANTS
OLD_PIN = md5(G1.prosrc(OLD_FN, D))
assert OLD_PIN == PV.RM_PIN == '08ea53083ce7d6f57a3a735617fcb4ef', OLD_PIN
assert G2.last_writer(FN) == M_SRC, 'a later migration writes the function'
for _f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
    if SRC_V < _f[:14] < V:
        _t = rd('supabase/migrations/' + _f)
        assert f'FUNCTION public.{FN}(' not in _t.replace(f'FROM public.{FN}(', ''), (_f, 'a later migration names the function in DDL')

# ------------------------------------------------------------------------------------------------ the new statement
RQ = '  RETURN QUERY\n'
NEW_FN = edit(edit(OLD_FN, RQ, RQ + PV.RM_CTE, 'CTE'), PV.RM_FROM_OLD, PV.RM_FROM_F1, 'FROM')
_core = NEW_FN[NEW_FN.index(RQ) + len(RQ):NEW_FN.index('   LIMIT v_limit OFFSET v_offset;') + len('   LIMIT v_limit OFFSET v_offset')]
assert PV.rm_query(_core) == PV.F1_RM, 'the new core is not the measured rows_multi F1 text'
NEW_STMT = NEW_FN + OLD_GRANTS
NEW_PIN = md5(G1.prosrc(NEW_FN, D))
HEAD_END = '#variable_conflict use_column\n'
assert NEW_FN[:NEW_FN.index(HEAD_END)] == OLD_FN[:OLD_FN.index(HEAD_END)], 'header differs'
assert NEW_PIN != OLD_PIN and NEW_FN.count('WITH ok AS MATERIALIZED (') == 1

LANE_OBJECT = re.compile(r'\b_?(mcp|cloud)_\w+|\bai_app_\w+')   # backlog-4263-prod/gen.py: keeps this file out of its lane set
P_ = "FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(" + lit(SIG) + ")"
FP = ("(SELECT jsonb_build_object('owner', pg_catalog.pg_get_userbyid(p.proowner)::text, 'lang', (SELECT l.lanname::text FROM pg_catalog.pg_language l WHERE l.oid = p.prolang),"
      " 'result', pg_catalog.pg_get_function_result(p.oid), 'args', pg_catalog.pg_get_function_arguments(p.oid), 'retset', p.proretset,"
      " 'acl', (SELECT to_jsonb(array_agg(a::text ORDER BY a::text)) FROM unnest(p.proacl) a)) " + P_ + ")")
EXEC = (('public', False), ('anon', False), ('authenticated', True))


def fp_rows(pin, same_fp):
    rows = [f"    ('rows body', (SELECT md5(p.prosrc) {P_}) IS NOT DISTINCT FROM {lit(pin)})",
            f"    ('rows owner mode config', (SELECT pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.prosecdef = false"
            f" AND p.provolatile = 's' AND p.proconfig = ARRAY['search_path=public'] {P_}) IS TRUE)",
            f"    ('rows language plpgsql', (SELECT l.lanname = 'plpgsql' FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_language l ON l.oid = p.prolang"
            f" WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG)})) IS TRUE)"]
    for role, want in EXEC:
        rows.append(f"    ('rows execute {role}', has_function_privilege({lit(role)}, pg_catalog.to_regprocedure({lit(SIG)}), 'EXECUTE') = {str(want).lower()})")
    if same_fp:
        rows.append(f"    ('rows owner language result arguments acl as before', {FP}::text IS NOT DISTINCT FROM current_setting('q30.fp', true))")
    return rows


def pre_block(tag, ledger_rows, pin, msg):
    return (f"DO ${tag}$\nDECLARE bad text[] := '{{}}'; r text[];\nBEGIN\n" + ledger_rows
            + "  SELECT array_agg(c.k ORDER BY c.k) INTO r FROM (VALUES\n" + ',\n'.join(fp_rows(pin, False)) + "\n  ) c(k, ok)\n"
            "   WHERE c.ok IS NOT TRUE;\n  bad := bad || coalesce(r, '{}');\n  IF cardinality(bad) > 0 THEN\n"
            f"    RAISE EXCEPTION '{msg}, nothing changed: %', bad;\n  END IF;\n"
            "  -- what the post-check compares: owner, language, result type, arguments, ACL as they are now\n"
            f"  PERFORM set_config('q30.fp', {FP}::text, true);\nEND\n${tag}$;\n")


def post_block(tag, pin, msg, extra=()):
    rows = fp_rows(pin, True) + list(extra)
    return (f"DO ${tag}$\nDECLARE bad text[];\nBEGIN\n  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(rows)
            + "\n  ) c(k, ok)\n   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
            f"    RAISE EXCEPTION '{msg}: %', bad;\n  END IF;\nEND\n${tag}$;\n")


HEADER = f"""-- ============================================================================
-- Migration {V}: the Submissions report rows, the brokerage's rows read once (BACKLOG-4276 q30)
--
-- Changes: public.{FN}(uuid, uuid, text[], uuid[], timestamptz, timestamptz, text, integer, integer),
--   its body only. The brokerage's non-uploading rows in the caller's scope are read once into a MATERIALIZED CTE and the
--   latest-version test is an anti-join on that CTE (before: a second read of transaction_submissions per row). The same
--   rows: the second read had exactly the CTE's conditions (brokerage, not uploading, the scope term). Everything else is
--   {SRC_V}'s text byte for byte: the header (LANGUAGE plpgsql, STABLE, SECURITY INVOKER, SET search_path = public:
--   it still runs as its caller and row level security still decides what it reads), the filters, the sorts,
--   total_count, LIMIT and OFFSET.
-- Grants restated as {SRC_V} wrote them: REVOKE EXECUTE FROM PUBLIC, anon; GRANT EXECUTE TO authenticated. The
--   post-check requires owner, language, result type, arguments and ACL to be exactly what the pre-check read.
-- Nothing else changes: no table, no data, no other function.
-- Order: pre-check ({PREV} in the ledger, {V} absent, the function at {SRC_V}'s body md5 {OLD_PIN},
--   owner, mode, config, language, EXECUTE); the function; post-check. No lock beyond the catalog's.
-- Rollback: {REL}/rollback-{V}.sql (restores {SRC_V}'s statement). Run it FIRST: every rollback of
--   20261220160000..{PREV} refuses while a later version is in the ledger.
-- Generated by {REL}/gen.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

LEDGER_PRE = (f"  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN\n"
              f"    bad := bad || 'ledger {V} already present'::text;\n  END IF;\n"
              f"  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}') THEN\n"
              f"    bad := bad || 'ledger {PREV} missing'::text;\n  END IF;\n")
PRE = pre_block('pre4276q30', LEDGER_PRE, OLD_PIN, f'MIGRATION {V} REFUSED')
POST = post_block('post4276q30', NEW_PIN, f'POST-CHECK {V} FAILED')


def migration(stmt=None):
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ changed: the body only\n'
            + (stmt or NEW_STMT) + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4276q30\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         f"-- Re-run: the pre-check refuses (the ledger row is present and the body is no longer {SRC_V}'s).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
LEDGER_RB = (f"  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}') THEN\n"
             f"    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}'));\n"
             "  END IF;\n")
RB_PRE = pre_block('pre4276q30rb', LEDGER_RB, NEW_PIN, f'ROLLBACK {V} REFUSED')
RB_POST = post_block('post4276q30rb', OLD_PIN, f'POST-CHECK ROLLBACK {V} FAILED',
                     [f"    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))"])


def rollback(stmt=None):
    return (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: puts back {SRC_V}'s statement for public.{FN} byte for byte\n"
            f"-- (body md5 {OLD_PIN}, the same header, REVOKE and GRANT) and deletes the ledger row.\n"
            f"-- ORDER: run this FIRST, before rollback-{PREV}.sql and every other BACKLOG-4276 rollback (each refuses while a\n"
            "-- later version is in the ledger).\n"
            "-- Pre-check: the body is the one this migration wrote; no later version in the ledger. Else nothing changes.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n'
            + f"-- restore: {SRC_V}'s statement, byte for byte\n" + (stmt or OLD_STMT)
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)


ROLLBACK = rollback()

POSTCHECK = (f"-- postcheck-{V}.sql (generated by {REL}/gen.py; do not hand-edit). Read-only; run right after apply-{V}.sql commits.\n"
             "-- One row; every column true.\n"
             "SELECT\n"
             f"  (SELECT md5(p.prosrc) {P_}) IS NOT DISTINCT FROM {lit(NEW_PIN)} AS body_is_q30,\n"
             f"  (SELECT pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.prosecdef = false AND p.provolatile = 's'"
             f" AND p.proconfig = ARRAY['search_path=public'] {P_}) IS TRUE AS owner_mode_config,\n"
             + ''.join(f"  has_function_privilege({lit(r)}, pg_catalog.to_regprocedure({lit(SIG)}), 'EXECUTE') = {str(w).lower()} AS execute_{r},\n" for r, w in EXEC)
             + f"  EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') AS ledger_row;\n")


def statements(sql):
    """top-level statements: a DO block from 'DO $tag$' through '$tag$;', a function through its '$function$;' line, any other
    statement through the line ending in ';'; comment and blank lines between statements dropped"""
    out, cur, tag = [], [], None
    for line in sql.split('\n'):
        if tag is None and not cur and (line.startswith('--') or not line.strip()):
            continue
        cur.append(line)
        if tag is None:
            m = re.match(r'DO (\$\w+\$)\s*$', line)
            if m and len(cur) == 1:
                tag = m.group(1) + ';'
                continue
            if line.startswith('CREATE OR REPLACE FUNCTION') and len(cur) == 1:
                tag = f'{D};'
                continue
            if line.rstrip().endswith(';'):
                out.append('\n'.join(cur))
                cur = []
        elif line.strip() == tag:
            out.append('\n'.join(cur))
            cur, tag = [], None
    assert not cur and tag is None, ('unterminated statement', cur[:2])
    return out


arr = H1.arr

# ------------------------------------------------------------------------------------------------ the sweep fixture
T0 = '2026-06-01 12:00:00+00'
ts = lambda h: f"('{T0}'::timestamptz + interval '{h} hours')"
ts_minus = lambda h: f"('{T0}'::timestamptz + interval '{h} hours' - interval '1 microsecond')"
ts_plus = lambda h: f"('{T0}'::timestamptz + interval '{h} hours' + interval '1 microsecond')"
# key, org, submitter, status, listing, sale, hour, parent
ROWS = [('Q01', 'OX', 'AX', 'submitted', 100000, None, 0, None), ('Q02', 'OX', 'AX', 'resubmitted', 200000, 0, 0, None),
        ('Q03', 'OX', 'BX', 'under_review', 200000, None, 0, None), ('Q04', 'OX', 'AX', 'needs_changes', None, None, 1, None),
        ('Q05', 'OX', 'BX', 'approved', 150000, 300000, 2, None), ('Q06', 'OX', 'MB', 'rejected', 300000, None, 2, None),
        ('Q07', 'OX', 'AX', 'approved', 50000, None, 3, None), ('Q07B', 'OX', 'AX', 'resubmitted', 50000, None, 4, 'Q07'),
        ('Q08', 'OX', 'AX', 'submitted', 70000, None, 5, None), ('Q08U', 'OX', 'AX', 'uploading', 70000, None, 6, 'Q08'),
        ('Q09', 'OX', 'AX', 'submitted', 80000, None, 7, None), ('Q09B', 'OX', 'BX', 'under_review', 80000, None, 8, 'Q09'),
        ('Q10', 'OX', 'AX', 'submitted', 90000, None, 9, None), ('Q10X', 'ON', 'NS', 'submitted', 90000, None, 9, 'Q10'),
        ('Q11', 'OX', 'AX', 'uploading', 60000, None, 10, None), ('Q12', 'OX', 'AX', 'submitted', 0, 0, 11, None),
        ('Q13', 'OX', 'BX', 'submitted', 120000, None, 11, None), ('Q14', 'OX', 'AX', 'under_review', 120000, None, 12, None),
        ('Q15', 'OX', 'BX', 'approved', 110000, None, 13, None), ('Q15B', 'OX', 'MB', 'needs_changes', 110000, None, 14, 'Q15')]
HOURS = sorted({r[6] for r in ROWS if r[1] == 'OX'})
KEYS = [r[0] for r in ROWS] + ['DEF']
# visible to each reader with the old function (by reading the body and the policy: own row OR can review); checked by the fixture
SEEN = {'MB_OX': 15, 'AX_OX': 10, 'BXD_OX': 5, 'MBD_OX': 15}
N_OT, N_ON, N_OQ = 57, 114, 228


def fx_rows_sql():
    v = lambda x: 'NULL' if x is None else str(x)
    vals = ',\n         '.join(
        f"(pg_temp.f('{k}'), pg_temp.f('{o}'), pg_temp.f('{u}'), 'fx-q30-{k.lower()}', 'fx-q30-row-{k.lower()}', NULL, NULL, 'purchase', "
        f"{v(lp)}, {v(sp)}, '{st}', {2 if par else 1}, {('pg_temp.f(' + lit(par) + ')') if par else 'NULL'}, {ts(h)})"
        for k, o, u, st, lp, sp, h, par in ROWS)
    return ("  INSERT INTO public.transaction_submissions (id, organization_id, submitted_by, local_transaction_id, property_address, property_city,\n"
            "         property_state, transaction_type, listing_price, sale_price, status, version, parent_submission_id, created_at)\n"
            f"  VALUES {vals};\n")


def fixtures():
    new = (f"  -- q30 runs where {PREV} is applied and {V} is not, with {FN} at {SRC_V}'s body\n"
           f"  PERFORM pg_temp.fx_check('{PREV} applied, {V} not, the {SRC_V} rows body',\n"
           f"    EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}')\n"
           f"    AND NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}')\n"
           f"    AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{SIG}')) IS NOT DISTINCT FROM '{OLD_PIN}'\n"
           f"    AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.can_review_submission(uuid)')) IS NOT DISTINCT FROM '{PV.CR_PIN}',\n"
           "    NULL);\n")
    base = PV._once(PV.FIXTURES, PV.LEDGER_NEW, new, 'q30 ledger check')
    sweep = (f"DO $fxq30$\nDECLARE r jsonb;\nBEGIN\n"
             f"  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY[{', '.join(lit(k) for k in KEYS)}]) x;\n"
             "  -- the sweep rows (OX; Q10X in ON, a newer version of Q10 in another brokerage) and one report definition, triggers off\n"
             "  SET LOCAL session_replication_role = replica;\n" + fx_rows_sql()
             + "  -- DEF: OX, owned by MB, open to the brokerage, rows 'own': a broker who is not the owner (BX) reads it with scope own\n"
             "  INSERT INTO public.broker_report_definitions (id, organization_id, dataset_key, name, owner_user_id, general_access, row_scope, created_by)\n"
             "  VALUES (pg_temp.f('DEF'), pg_temp.f('OX'), 'submissions', 'Fx q30 own rows', pg_temp.f('MB'), 'organization', 'own', pg_temp.f('MB'));\n"
             "  SET LOCAL session_replication_role = origin;\n"
             "  -- the premises of the sweep, read with the old body\n"
             "  r := pg_temp.as_user('AX', format('SELECT to_jsonb(public.org_report_scope(%L::uuid))', pg_temp.s('OX')));\n"
             "  PERFORM pg_temp.fx_check('AX reads OX with scope own', r = '\"own\"'::jsonb, r::text);\n"
             "  r := pg_temp.as_user('BX', format('SELECT public.broker_report_scope(%L::uuid, %L::uuid) -> ''effective_scope''', pg_temp.s('OX'), pg_temp.s('DEF')));\n"
             "  PERFORM pg_temp.fx_check('BX reads DEF with scope own', r = '\"own\"'::jsonb, r::text);\n"
             f"  PERFORM pg_temp.fx_check('three OX rows share the first time', (SELECT count(*) FROM public.transaction_submissions s WHERE s.organization_id = pg_temp.f('OX') AND s.created_at = {ts(0)}) = 3, NULL);\n"
             + ''.join(f"  r := pg_temp.q30_rows('{u}', {lit(a)});\n  PERFORM pg_temp.fx_check('{k} rows', (r ->> 'total')::int = {n}, r::text);\n"
                       for k, (u, a, n) in {'MB_OX': ('MB', "{{OX}}, NULL::uuid", SEEN['MB_OX']), 'AX_OX': ('AX', "{{OX}}, NULL::uuid", SEEN['AX_OX']),
                                            'BXD_OX': ('BX', "{{OX}}, {{DEF}}", SEEN['BXD_OX']), 'MBD_OX': ('MB', "{{OX}}, {{DEF}}", SEEN['MBD_OX'])}.items())
             + "END\n$fxq30$;\n")
    return base + sweep


# ------------------------------------------------------------------------------------------------ the sweep
STATUSES = ['NULL::text[]', "'{}'::text[]", "ARRAY['all']", 'ARRAY[NULL]::text[]'] + [f"ARRAY['{s}']" for s in (
    'new', 'submitted', 'pending', 'under_review', 'needs_changes', 'approved', 'rejected', 'resubmitted', 'uploading', 'zzz')] + [
    "ARRAY['new', 'approved']", "ARRAY['pending', 'needs_changes']", "ARRAY['submitted', 'all']"]
AGENTS = ['NULL::uuid[]', "'{}'::uuid[]", 'ARRAY[{{AX}}]', 'ARRAY[{{BX}}]', 'ARRAY[{{AX}}, {{BX}}]',
          "ARRAY[{{MB}}, '00000000-0000-0000-0000-000000000000'::uuid]"]
SORTS = ["'newest'", "'oldest'", "'status'", "'price_desc'", "'price_asc'", 'NULL::text', "'bogus'"]
NT = 'NULL::timestamptz'
DATES = [(NT, NT), (ts(14), ts(0))] + [x for h in HOURS for x in ((ts(h), NT), (NT, ts(h)), (ts(h), ts(h)), (ts_minus(h), ts_plus(h)))]
LIMITS = ['NULL', '0', '1', '2', '14', '15', '16', '200', '201', '-5']
OFFSETS = ['NULL', '-1', '0', '1', '14', '15', '16']


def A(org, dfn='NULL::uuid', st='NULL::text[]', ag='NULL::uuid[]', fr=NT, to=NT, so="'newest'", lim='200', off='0'):
    return f"{{{{{org}}}}}, {dfn}, {st}, {ag}, {fr}, {to}, {so}, {lim}, {off}"


def sweep():
    """group -> [(user, args)]"""
    g = {}
    g['status'] = [('MB', A('OX', st=s, so=o)) for o in SORTS for s in STATUSES]
    g['agent'] = [('MB', A('OX', ag=a, so=o)) for o in SORTS for a in AGENTS]
    g['mixed'] = ([('MB', A('OX', st="ARRAY['pending']", ag='ARRAY[{{AX}}]', fr=ts(1), to=ts(12), so=o)) for o in SORTS]
                  + [('MB', A('OX', st="ARRAY['approved', 'needs_changes']", ag="ARRAY[{{BX}}, {{MB}}]", fr=ts(0), so=o)) for o in SORTS])
    g['ot'] = [('BK', "{{OT}}"), ('BK', A('OT', so="'price_desc'")), ('BK', A('OT', so="'status'")), ('AG', "{{OT}}"), ('MB', A('OT', so="'oldest'"))]
    g['dates'] = [('MB', A('OX', fr=f, to=t, so=o)) for o in ("'newest'", "'oldest'") for f, t in DATES]
    g['pages'] = [('MB', A('OX', so=o, lim=l, off=f)) for o in ("'newest'", "'price_asc'") for l in LIMITS for f in OFFSETS]
    own = []
    for u, dfn, sts in (('AX', 'NULL::uuid', ['NULL::text[]', "ARRAY['pending']", "ARRAY['approved']", "ARRAY['resubmitted']"]),
                        ('BX', '{{DEF}}', ['NULL::text[]', "ARRAY['pending']", "ARRAY['approved']", "ARRAY['needs_changes']"])):
        own += [(u, A('OX', dfn=dfn, st=s, so=o)) for o in SORTS for s in sts]
        own += [(u, A('OX', dfn=dfn, ag=a)) for a in AGENTS]
        own += [(u, A('OX', dfn=dfn, fr=f, to=t)) for f, t in DATES]
    own += [('MB', A('OX', dfn='{{DEF}}', so=o)) for o in SORTS] + [('AX', A('OX', dfn='{{DEF}}', so=o)) for o in SORTS]
    g['own'] = own
    g['errors'] = [('BK', A('OX')), ('MB', A('OT', dfn='{{DEF}}')), ('MB', 'NULL::uuid'), ('AX', A('OT')),
                   ('MB', A('OX', dfn="'00000000-0000-0000-0000-000000000000'::uuid")), ('NS', A('OX'))]
    return g


SWEEP = sweep()
# distinct old results each group must show (the sweep can tell rows apart), and the errors it expects
MIN_DISTINCT = {'status': 10, 'agent': 5, 'mixed': 2, 'ot': 3, 'dates': 15, 'pages': 15, 'own': 10, 'errors': 1}
CALLS = {  # call -> (groups, cost, units after clean, expected seconds, file)
    's0': (['status', 'agent', 'mixed', 'ot', 'dates', 'pages', 'own', 'errors'], True, ['M_grant_anon'], '10 to 18', 'harness-4276q30-s0-structure.sql'),
    'e1': (['status', 'agent', 'mixed', 'ot'], False, ['M_drop_uploading', 'M_drop_agent_filter', 'M_latest_version_lost', 'M_secdef'],
           '15 to 28', 'harness-4276q30-equiv-1.sql'),
    'e2': (['dates', 'pages'], False, ['M_tiebreak', 'M_drop_to_date', 'M_rb_one_char'], '15 to 28', 'harness-4276q30-equiv-2.sql'),
    'e3': (['own', 'errors'], False, ['M_drop_scope', 'M_antijoin_unscoped'], '12 to 24', 'harness-4276q30-equiv-3.sql'),
    'k1': (['ot'], True, ['M_not_materialized', 'M_inner_table'], '12 to 22', 'harness-4276q30-cost-1.sql'),
}
S0_PER_GROUP = 1


def combos(call):
    """[(key, group, user, args)] of one call"""
    out = []
    for grp in CALLS[call][0]:
        items = SWEEP[grp][:S0_PER_GROUP] if call == 's0' else SWEEP[grp]
        out += [(f'{grp}-{i:03d}', grp, u, a) for i, (u, a) in enumerate(items)]
    return out


HITS_MAX, RATIO_MAX = 2000, 3
MARK = 'CONTROLS-ANSWER'
TIMEOUT = '45s'
SKIP_AFTER_S = 38
RECHECK = 6   # combos re-read with the old body after the rollback


def head(call):
    units = ', '.join(['clean'] + CALLS[call][2])
    return (f"-- (generated by {REL}/gen.py; do not hand-edit). Many statements sent as one call (one transaction). Ends in RAISE: nothing persists.\n"
            "-- A call that answers HTTP 200 COMMITTED: stop and report.\n"
            f"-- q30 controls, call {call} (send order s0, e1, e2, e3, k1; stop unless s0 is OK). Expected {CALLS[call][3]} s (estimate, unmeasured).\n"
            f"-- Needs: {PREV} APPLIED, {V} NOT applied, {FN} at {SRC_V}'s body. Test database only.\n"
            f"-- Units: {units}. Combos: {len(combos(call))}. Migration {V} md5 {MIG_MD5}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/gen.py judge <saved answers> [{call}]\n"
            f"SET LOCAL statement_timeout = '{TIMEOUT}';\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "CREATE TEMP TABLE t_probe (k text PRIMARY KEY, v numeric) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_start', extract(epoch FROM clock_timestamp()));\n")


Q30_HELPERS = r"""-- q30 tables and helpers (plpgsql)
CREATE TEMP TABLE t_q30_combo (k text PRIMARY KEY, grp text NOT NULL, u text NOT NULL, a text NOT NULL) ON COMMIT DROP;
CREATE TEMP TABLE t_q30_old (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
CREATE TEMP TABLE t_q30_new (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
CREATE TEMP TABLE t_q30_base (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
-- q30_args: the argument text with every {{KEY}} replaced by the fixture's uuid as a literal (resolved as postgres, before
-- the role switch)
CREATE FUNCTION pg_temp.q30_args(a text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE r record; t text := a;
BEGIN
  FOR r IN SELECT x.k, x.v FROM pg_temp.t_fx x LOOP
    t := replace(t, '{{' || r.k || '}}', quote_literal(r.v::text) || '::uuid');
  END LOOP;
  IF t LIKE '%{{%' THEN
    RAISE EXCEPTION 'q30_args: unresolved placeholder in %', left(t, 200);
  END IF;
  RETURN t;
END $h$;
-- q30_rows: the function's rows for user u with arguments a, as authenticated with u's claims: row count, total_count and
-- the md5 of every column of every row in the order returned; an error is the jsonb string 'ERR <state> <message>'
CREATE FUNCTION pg_temp.q30_rows(u text, a text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.as_user(u, 'SELECT jsonb_build_object(''n'', count(*), ''total'', max(x.total_count), '
    || '''md5'', md5(coalesce(jsonb_agg(to_jsonb(x) ORDER BY x.rk), ''[]''::jsonb)::text)) '
    || 'FROM public.broker_report_submissions_rows_multi(' || pg_temp.q30_args(a) || ') WITH ORDINALITY '
    || 'x(id, submitted_by, property_address, property_city, property_state, transaction_type, status, listing_price, sale_price, created_at, closed_at, total_count, rk)');
END $h$;
-- q30_fill: every combo of this call into t_q30_old ('old') or t_q30_new ('new')
CREATE FUNCTION pg_temp.q30_fill(dest text) RETURNS integer LANGUAGE plpgsql AS $h$
DECLARE c record; n integer := 0;
BEGIN
  FOR c IN SELECT x.k, x.u, x.a FROM pg_temp.t_q30_combo x ORDER BY x.k LOOP
    IF dest = 'old' THEN
      INSERT INTO pg_temp.t_q30_old (k, v) VALUES (c.k, pg_temp.q30_rows(c.u, c.a));
    ELSE
      INSERT INTO pg_temp.t_q30_new (k, v) VALUES (c.k, pg_temp.q30_rows(c.u, c.a));
    END IF;
    n := n + 1;
  END LOOP;
  RETURN n;
END $h$;
-- q30_cmp: one group, new against old: combos, how many differ, the first three keys that differ with both answers
CREATE FUNCTION pg_temp.q30_cmp(g text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb;
BEGIN
  SELECT jsonb_build_object('n', count(*), 'diff', count(*) FILTER (WHERE nw.v IS DISTINCT FROM o.v),
         'first', coalesce(to_jsonb((array_agg(c.k ORDER BY c.k) FILTER (WHERE nw.v IS DISTINCT FROM o.v))[1:3]), '[]'::jsonb),
         'old', (array_agg(o.v ORDER BY c.k) FILTER (WHERE nw.v IS DISTINCT FROM o.v))[1],
         'new', (array_agg(nw.v ORDER BY c.k) FILTER (WHERE nw.v IS DISTINCT FROM o.v))[1])
    INTO r
    FROM pg_temp.t_q30_combo c JOIN pg_temp.t_q30_old o ON o.k = c.k LEFT JOIN pg_temp.t_q30_new nw ON nw.k = c.k
   WHERE c.grp = g;
  RETURN r;
END $h$;
-- q30_stats: one group of the old answers: combos, distinct answers, errors
CREATE FUNCTION pg_temp.q30_stats(g text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb;
BEGIN
  SELECT jsonb_build_object('n', count(*), 'distinct', count(DISTINCT o.v), 'errs', count(*) FILTER (WHERE jsonb_typeof(o.v) = 'string'),
         'first_err', (array_agg(o.v ORDER BY c.k) FILTER (WHERE jsonb_typeof(o.v) = 'string'))[1])
    INTO r
    FROM pg_temp.t_q30_combo c JOIN pg_temp.t_q30_old o ON o.k = c.k
   WHERE c.grp = g;
  RETURN r;
END $h$;
-- q30_recheck: the first n combos read again now; how many differ from the old answers
CREATE FUNCTION pg_temp.q30_recheck(n integer) RETURNS integer LANGUAGE plpgsql AS $h$
DECLARE c record; d integer := 0;
BEGIN
  FOR c IN SELECT x.k, x.u, x.a FROM pg_temp.t_q30_combo x ORDER BY x.k LIMIT n LOOP
    IF pg_temp.q30_rows(c.u, c.a) IS DISTINCT FROM (SELECT o.v FROM pg_temp.t_q30_old o WHERE o.k = c.k) THEN
      d := d + 1;
    END IF;
  END LOOP;
  RETURN d;
END $h$;
-- q30_hits: EXPLAIN (ANALYZE, BUFFERS) of the function's default page for user u in brokerage o, as authenticated (v_ro)
CREATE FUNCTION pg_temp.q30_hits(u text, o text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.v_ro(format('SELECT x.id FROM public.broker_report_submissions_rows_multi(%L::uuid) x', pg_temp.s(o)), pg_temp.f(u), 'authenticated', 'explain', 0);
END $h$;
-- q30_fp: the function's catalog facts (as postgres)
CREATE FUNCTION pg_temp.q30_fp() RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  SELECT jsonb_build_object('md5', md5(p.prosrc), 'owner', pg_catalog.pg_get_userbyid(p.proowner)::text, 'secdef', p.prosecdef,
         'vol', p.provolatile::text, 'config', to_jsonb(p.proconfig), 'lang', (SELECT l.lanname::text FROM pg_catalog.pg_language l WHERE l.oid = p.prolang),
         'result', pg_catalog.pg_get_function_result(p.oid), 'args', pg_catalog.pg_get_function_arguments(p.oid),
         'acl', (SELECT to_jsonb(array_agg(a::text ORDER BY a::text)) FROM unnest(p.proacl) a),
         'exec', (SELECT jsonb_object_agg(x, has_function_privilege(x, p.oid, 'EXECUTE')) FROM unnest(ARRAY['public', 'anon', 'authenticated']) x))
    INTO r FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.broker_report_submissions_rows_multi(uuid,uuid,text[],uuid[],timestamptz,timestamptz,text,integer,integer)');
  RETURN coalesce(r, '{}'::jsonb);
END $h$;
CREATE FUNCTION pg_temp.q30_ledger(v text) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  RETURN EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = v);
END $h$;
"""


def pick(text, names):
    out = []
    for m in re.finditer(r'((?:--[^\n]*\n)*)CREATE FUNCTION pg_temp\.(\w+)\(.*?\$h\$;\n', text, re.S):
        if m.group(2) in names:
            out.append(m.group(0))
    assert sorted(re.findall(r'CREATE FUNCTION pg_temp\.(\w+)\(', ''.join(out))) == sorted(names), names
    return ''.join(out)


def helpers():
    return H2.HELPERS + pick(P.PROBE_HELPERS, ['p_ms']) + pick(PV.VIS_HELPERS, ['v_trim', 'v_ro', 'v_add', 'v_count']) + Q30_HELPERS


# ------------------------------------------------------------------------------------------------ checks
def PASS(name, cond, detail):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"


EXEC_JSON = """'{"anon": false, "public": false, "authenticated": true}'::jsonb"""
INVOKER = ("fp ->> 'owner' = 'postgres' AND fp -> 'secdef' = 'false'::jsonb AND fp ->> 'vol' = 's'"
           " AND fp -> 'config' = to_jsonb(ARRAY['search_path=public']) AND fp ->> 'lang' = 'plpgsql'")
SAME_AS_BASE = ("fp -> 'acl' = (SELECT b.v -> 'acl' FROM pg_temp.t_q30_base b WHERE b.k = 'fp') AND fp -> 'result' = (SELECT b.v -> 'result' FROM pg_temp.t_q30_base b WHERE b.k = 'fp')"
                " AND fp -> 'args' = (SELECT b.v -> 'args' FROM pg_temp.t_q30_base b WHERE b.k = 'fp') AND fp -> 'exec' = " + EXEC_JSON)


def check_body(call):
    groups, cost = CALLS[call][0], CALLS[call][1]
    n_of = {g: sum(1 for c in combos(call) if c[1] == g) for g in groups}
    out = ("  -- the migration as committed (with this unit's statement on top for a mutation unit)\n"
           "  applied := pg_temp.run({{MIG}});\n"
           + PASS('T_applied', "applied = 'ok'", "applied")
           + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
           + "  fp := pg_temp.q30_fp();\n"
           + PASS('T_live_body', "fp ->> 'md5' = '{{LIVE}}'", "fp ->> 'md5'")
           + "  -- the function's catalog facts: the new body, the same header facts, the same ACL, result type and arguments as before\n"
           + PASS('C_body_md5', f"fp ->> 'md5' = '{NEW_PIN}'", "fp ->> 'md5'")
           + PASS('C_invoker', INVOKER, "fp - 'acl' - 'exec' - 'args' - 'result'")
           + PASS('C_acl_exact', SAME_AS_BASE, "jsonb_build_object('acl', fp -> 'acl', 'exec', fp -> 'exec')")
           + "  -- the same rows, in the same order, as the old body for every combo of this call (read before any unit)\n"
           + "  DELETE FROM pg_temp.t_q30_new;\n"
           + "  f := pg_temp.q30_fill('new');\n")
    for g in groups:
        out += (f"  e := pg_temp.q30_cmp('{g}');\n"
                + PASS(f'C_eq_{g}', f"(e ->> 'n')::int = {n_of[g]} AND (e ->> 'diff')::int = 0", "e"))
    if cost:
        out += ("  -- cost: buffer hits of the function as authenticated at 57 (BK on OT), 114 (NS on ON), 228 (NP on OQ): linear\n"
                "  x1 := pg_temp.q30_hits('BK', 'OT');\n  x2 := pg_temp.q30_hits('NS', 'ON');\n  x3 := pg_temp.q30_hits('NP', 'OQ');\n"
                "  res := res || jsonb_build_object('@cost', jsonb_build_object('n', x1, '2n', x2, '4n', x3));\n"
                + PASS('C_cost_linear', f"x1 ->> 'ok' = 'true' AND x2 ->> 'ok' = 'true' AND x3 ->> 'ok' = 'true' AND (x1 ->> 'hits')::numeric < {HITS_MAX}"
                                        f" AND (x2 ->> 'hits')::numeric < {RATIO_MAX} * (x1 ->> 'hits')::numeric"
                                        f" AND (x3 ->> 'hits')::numeric < {RATIO_MAX} * (x2 ->> 'hits')::numeric",
                       "jsonb_build_object('n', x1 -> 'hits', '2n', x2 -> 'hits', '4n', x3 -> 'hits', 'err', coalesce(x1 -> 'err', x2 -> 'err', x3 -> 'err'))"))
    out += ("  -- a second run refuses\n"
            "  t := pg_temp.run({{COMMITTED}});\n"
            + PASS('C_rerun_refused', f"t LIKE 'ERR P0001 MIGRATION {V} REFUSED%'", "t")
            + "  -- the rollback (the committed statement put back first: the mutation units leave their own statement in place)\n"
            + "  t := pg_temp.run({{COMMITTED_FN}} || {{RB}});\n"
            + PASS('C_rb_runs', "t = 'ok'", "t")
            + "  fp := pg_temp.q30_fp();\n"
            + PASS('C_rb_restored', f"fp ->> 'md5' = '{OLD_PIN}' AND {INVOKER} AND {SAME_AS_BASE} AND NOT pg_temp.q30_ledger('{V}')", "fp - 'exec'")
            + f"  d := pg_temp.q30_recheck({RECHECK});\n"
            + PASS('C_rb_same_rows', 'd = 0', 'd'))
    return out


def check_names(call):
    return re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", check_body(call))


def all_check_names():
    return sorted({n for c in CALLS for n in check_names(c)})


def mutations():
    """name -> (statement put on top of the committed migration, rollback text, checks that must go red, why)"""
    E = lambda name, old, new: edit(NEW_STMT, old, new, name)
    rb = ROLLBACK
    grant = f"GRANT EXECUTE ON FUNCTION public.{FN}(uuid, uuid, text[], uuid[], timestamptz, timestamptz, text, integer, integer) TO authenticated;\n"
    inner_old = ("   WHERE NOT EXISTS (SELECT 1 FROM public.transaction_submissions c WHERE c.parent_submission_id = s.id"
                 " AND c.status <> 'uploading' AND c.organization_id = p_org")
    return {
        'M_grant_anon': (E('M_grant_anon', grant, grant + grant.replace('TO authenticated;', 'TO anon;')), rb,
                         ['C_acl_exact'], 'EXECUTE granted to anon'),
        'M_drop_uploading': (E('M_drop_uploading', "     AND s.status <> 'uploading'\n     AND (v_eff", "     AND (v_eff"), rb,
                             ['C_eq_status', 'C_eq_ot'], "drops a filter: uploading rows shown, a version with an uploading child hidden"),
        'M_drop_agent_filter': (E('M_drop_agent_filter', "     AND (v_agents IS NULL OR s.submitted_by = ANY (v_agents))\n", ""), rb,
                                ['C_eq_agent', 'C_eq_mixed'], 'drops a filter: the agent filter ignored'),
        'M_latest_version_lost': (E('M_latest_version_lost', "   WHERE NOT EXISTS (SELECT 1 FROM ok c WHERE c.parent_submission_id = s.id)\n", "   WHERE true\n"), rb,
                                  ['C_eq_status', 'C_eq_ot'], 'loses the latest-version-per-deal rule: replaced versions shown'),
        'M_secdef': (E('M_secdef', '\nSECURITY INVOKER\n', '\nSECURITY DEFINER\n'), rb, ['C_invoker'], 'SECURITY DEFINER: row level security skipped'),
        'M_tiebreak': (E('M_tiebreak', '     s.created_at DESC, s.id DESC\n', '     s.created_at DESC, s.id ASC\n'), rb,
                       ['C_eq_dates', 'C_eq_pages'], 'changes a tie-break: rows with the same time in the other id order'),
        'M_drop_to_date': (E('M_drop_to_date', "     AND (p_to IS NULL OR s.created_at < p_to)\n", ""), rb,
                           ['C_eq_dates'], 'drops a filter: the end of the date range ignored'),
        'M_rb_one_char': (NEW_STMT, rollback(edit(OLD_STMT, 'BEGIN\n  v_eff :=', 'BEGIN\n   v_eff :=', 'M_rb_one_char')),
                          ['C_rb_runs', 'C_rb_restored'], 'the rollback restores a body one character off'),
        'M_drop_scope': (E('M_drop_scope', "     AND s.status <> 'uploading'\n     AND (v_eff = 'all' OR s.submitted_by = v_uid))\n",
                           "     AND s.status <> 'uploading')\n"), rb,
                         ['C_eq_own'], "drops a filter: scope own ignored (a broker reading an own-rows report sees every row)"),
        'M_antijoin_unscoped': (E('M_antijoin_unscoped', "   WHERE NOT EXISTS (SELECT 1 FROM ok c WHERE c.parent_submission_id = s.id)\n", inner_old + ")\n"), rb,
                                ['C_eq_own'], "the latest-version test without the scope term: another person's newer version hides an own row"),
        'M_not_materialized': (E('M_not_materialized', 'WITH ok AS MATERIALIZED (', 'WITH ok AS NOT MATERIALIZED ('), rb,
                               ['C_cost_linear'], 'NOT MATERIALIZED: the CTE may be folded back into a per-row read'),
        'M_inner_table': (E('M_inner_table', "   WHERE NOT EXISTS (SELECT 1 FROM ok c WHERE c.parent_submission_id = s.id)\n",
                            inner_old + " AND (v_eff = 'all' OR c.submitted_by = v_uid))\n"), rb,
                          ['C_cost_linear'], 'the inner side reads the table per row (the old shape, the same rows)'),
    }


def live_md5(stmt):
    return md5(G1.prosrc(stmt[:stmt.index(f'\n{D};') + len(f'\n{D};')], D))


def unit_fn(call, fname, live, extra, rbkey):
    m = "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')" + (' || ' + arr(statements(extra), '$m$') if extra else '')
    body = (check_body(call).replace('{{MIG}}', m).replace('{{COMMITTED}}', "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')")
            .replace('{{COMMITTED_FN}}', "(SELECT v FROM pg_temp.t_sql WHERE k = 'fn')")
            .replace('{{RB}}', f"(SELECT v FROM pg_temp.t_sql WHERE k = '{rbkey}')").replace('{{LIVE}}', live))
    return (f"CREATE FUNCTION pg_temp.{fname}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; e jsonb; fp jsonb; x1 jsonb; x2 jsonb; x3 jsonb; applied text; t text; f integer; d integer;\n"
            "BEGIN\n" + body + "  RETURN res;\nEND $h$;\n")


def main_block(call, units):
    groups, cost = CALLS[call][0], CALLS[call][1]
    out = [f"DO $q30{call}$",
           "DECLARE res jsonb := '{}'; base jsonb := '{}'; um jsonb := '{}'; meta jsonb; main_err text; fin text; started numeric; f integer;",
           "  t0 timestamptz;",
           "BEGIN",
           "  SELECT v INTO started FROM pg_temp.t_probe WHERE k = 't_start';",
           f"  meta := jsonb_build_object('call', '{call}', 'migration_md5', '{MIG_MD5}', 'rollback_md5', '{md5(ROLLBACK)}',",
           f"    'rows_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{SIG}')),",
           "    'setup_ms', round(((SELECT v FROM pg_temp.t_probe WHERE k = 't_fx0') - started) * 1000, 2),",
           "    'fixture_ms', round(((SELECT v FROM pg_temp.t_probe WHERE k = 't_fx1') - (SELECT v FROM pg_temp.t_probe WHERE k = 't_fx0')) * 1000, 2));",
           "  -- the base: its errors are recorded (main_err) and no unit runs after one; a timeout is not caught",
           "  BEGIN",
           "    t0 := clock_timestamp();",
           "    INSERT INTO pg_temp.t_q30_base (k, v) VALUES ('fp', pg_temp.q30_fp());",
           "    base := base || jsonb_build_object('fp', (SELECT b.v - 'md5' FROM pg_temp.t_q30_base b WHERE b.k = 'fp'));"]
    if cost:
        out += [f"    -- ON grows to {N_ON} rows (Q10X and {N_ON - 1} more), OQ to {N_OQ}; triggers off as the fixture writes rows",
                f"    {PV.REPLICA}",
                f"    f := pg_temp.v_add('ON', 'NS', {N_ON - 1}) + pg_temp.v_add('OQ', 'NP', {N_OQ});",
                f"    {PV.ORIGIN}",
                "    base := base || jsonb_build_object('added', f, 'n_ot', pg_temp.v_count('OT'), 'n_on', pg_temp.v_count('ON'), 'n_oq', pg_temp.v_count('OQ'));",
                "    -- the cost check's own control: the old body's buffer hits at the three sizes must fail it",
                "    base := base || jsonb_build_object('old_cost', jsonb_build_object('n', pg_temp.q30_hits('BK', 'OT'), '2n', pg_temp.q30_hits('NS', 'ON'), '4n', pg_temp.q30_hits('NP', 'OQ')));"]
    out += ["    -- the old body's answers for every combo of this call, before any unit",
            "    f := pg_temp.q30_fill('old');",
            "    base := base || jsonb_build_object('combos', f, 'groups', jsonb_build_object("
            + ', '.join(f"'{g}', pg_temp.q30_stats('{g}')" for g in groups) + "));",
            "    base := base || jsonb_build_object('base_ms', pg_temp.p_ms(t0, clock_timestamp()));",
            "  EXCEPTION WHEN OTHERS THEN",
            "    main_err := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300);",
            "  END;"]
    for u in units:
        out += [f"  -- unit {u}",
                "  IF main_err IS NOT NULL THEN",
                f"    res := res || jsonb_build_object('{u}', 'NOT RUN: the base failed');",
                f"  ELSIF extract(epoch FROM clock_timestamp()) - started > {SKIP_AFTER_S} THEN",
                f"    res := res || jsonb_build_object('{u}', 'SKIPPED: the call has run ' || round(extract(epoch FROM clock_timestamp()) - started, 1) || ' s');",
                "  ELSE",
                "    t0 := clock_timestamp();",
                "    BEGIN",
                *([] if u == 'clean' else [f"      RAISE NOTICE 'MUTATION APPLIED {u}';"]),
                f"      res := res || jsonb_build_object('{u}', pg_temp.u_{u.lower()}());",
                "      RAISE EXCEPTION 'undo-unit';",
                "    EXCEPTION WHEN OTHERS THEN",
                f"      IF SQLERRM <> 'undo-unit' THEN res := res || jsonb_build_object('{u}', 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;",
                "    END;",
                f"    um := um || jsonb_build_object('{u}', pg_temp.p_ms(t0, clock_timestamp()));",
                "  END IF;"]
    out += ["  BEGIN",
            "    fin := jsonb_build_object('meta', meta || jsonb_build_object('unit_ms', um, 'total_s', round(extract(epoch FROM clock_timestamp()) - started, 3)),",
            "                              'main_err', main_err, 'base', base, 'units', res)::text;",
            "  EXCEPTION WHEN OTHERS THEN",
            f"    fin := jsonb_build_object('meta', jsonb_build_object('call', '{call}'), 'main_err', 'answer assembly: ' || SQLERRM)::text;",
            "  END;",
            f"  RAISE EXCEPTION '{MARK} %', fin;",
            f"END\n$q30{call}$;\n"]
    return '\n'.join(out)


def call_text(call):
    muts = mutations()
    units = ['clean'] + CALLS[call][2]
    store = {'mig': (MIGRATION, '$m$'), 'fn': (NEW_STMT, '$m$'), 'rb': (ROLLBACK, '$r$')}
    fns = unit_fn(call, 'u_clean', NEW_PIN, '', 'rb')
    for u in units[1:]:
        stmt, rbt, _, _ = muts[u]
        key = 'rb'
        if rbt != ROLLBACK:
            key = 'rb:' + u
            store[key] = (rbt, '$r$')
        fns += unit_fn(call, 'u_' + u.lower(), live_md5(stmt), '' if stmt == NEW_STMT else stmt, key)
    rows = [f"('{k}', {arr(statements(v), tag)})" for k, (v, tag) in store.items()]
    sql = ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
           "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n")
    cmb = ("INSERT INTO pg_temp.t_q30_combo (k, grp, u, a) VALUES\n"
           + ',\n'.join(f"({lit(k)}, {lit(g)}, {lit(u)}, {lit(a)})" for k, g, u, a in combos(call)) + ";\n")
    fx = ("INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx0', extract(epoch FROM clock_timestamp()));\n" + fixtures()
          + "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx1', extract(epoch FROM clock_timestamp()));\n")
    return head(call) + helpers() + sql + cmb + fx + fns + main_block(call, units)


def harness_files():
    return {f'{REL}/{CALLS[c][4]}': call_text(c) for c in CALLS}


FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/postcheck-{V}.sql': POSTCHECK}


def all_files():
    out = dict(FILES)
    out.update(harness_files())
    return out


# ------------------------------------------------------------------------------------------------ static rules
ALLOWED = set(P.ALLOWED_WRITES) | {'public.broker_report_definitions'}


def _stmt_in(text):
    i = text.index(f'CREATE OR REPLACE FUNCTION public.{FN}(')
    j = text.index(f'\n{D};\n', i) + len(f'\n{D};\n')
    tail, lines = '', text[j:].split('\n')
    if lines and lines[0] == '':
        tail, lines = '\n', lines[1:]
    for line in lines:
        if line.startswith('REVOKE ') or line.startswith('GRANT '):
            tail += line + '\n'
        else:
            break
    return text[i:j - 1], text[i:j] + tail


def static_one(text, call):
    bad = []
    o = P.own(text)
    for p in P.FORBIDDEN:
        if re.search(p, o, re.I):
            bad.append(f'{call}: forbidden: {p}')
    if 'COMMIT' in re.sub(r'ON COMMIT DROP|COMMITTED', '', o):
        bad.append(f'{call}: COMMIT')
    end = f"  RAISE EXCEPTION '{MARK} %', fin;\nEND\n$q30{call}$;"
    if not o.rstrip().endswith(end):
        bad.append(f'{call}: the main block does not end in the unconditional answer RAISE')
    mb = o[o.rfind(f'DO $q30{call}$'):]
    if re.search(r'^\s*RETURN\b', mb, re.M) or o.count(f'DO $q30{call}$') != 1 or len(re.findall(r'^DO \$q30', o, re.M)) != 1:
        bad.append(f'{call}: the main block has a RETURN, or there is not exactly one main block')
    first = '\n'.join(o.split('\n')[:12])
    for s in (f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL lock_timeout = '3s';", "SET LOCAL idle_in_transaction_session_timeout = '60s';"):
        if s not in first:
            bad.append(f'{call}: {s} not set first')
    for m in re.finditer(r'\b(UPDATE|DELETE FROM)\s+' + H1.TABLE + r'([^;]*);', o):
        w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
        cond = w.group(1) if w else ''
        if not (re.fullmatch(r'\s*id\s*', cond) or 'pg_temp.' in cond):
            bad.append(f'{call}: not keyed to rows of this call: {m.group(0)[:120]!r}')
    for m in re.finditer(r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+' + H1.TABLE, o):
        if m.group(1) not in ALLOWED:
            bad.append(f'{call}: writes {m.group(1)}, outside the fixture footprint')
    if re.search(r'\b(CREATE|ALTER|DROP)\s+(OR\s+REPLACE\s+)?(FUNCTION|TABLE|POLICY|INDEX)\s+public\.', o, re.I):
        bad.append(f'{call}: DDL on a public object in the call text (only the stored migration, rollback and unit statements may)')
    if re.search(r"set_config\(\s*'session_replication_role'", o, re.I):
        bad.append(f'{call}: session_replication_role set by set_config() (only a SET LOCAL statement in a DO block may set it)')
    for fm in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\(.*?\$h\$(.*?)\$h\$;', o, re.S):
        if 'session_replication_role' in fm.group(2):
            bad.append(f'{call}: pg_temp.{fm.group(1)} sets session_replication_role inside a function (only the DO blocks may)')
    if text.count(f"('mig', {arr(statements(MIGRATION), '$m$')})") != 1:
        bad.append(f'{call}: the stored migration is not the committed one')
    if text.count(f"('fn', {arr(statements(NEW_STMT), '$m$')})") != 1:
        bad.append(f'{call}: the stored function statement is not the committed one')
    if text.count(f"('rb', {arr(statements(ROLLBACK), '$r$')})") != 1:
        bad.append(f'{call}: the stored rollback is not the committed one')
    if text.count("applied := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = 'mig')") != text.count('CREATE FUNCTION pg_temp.u_'):
        bad.append(f'{call}: a unit does not apply the committed migration first')
    fx = o.split('$fx$;')[0]
    if f"IS NOT DISTINCT FROM '{OLD_PIN}'" not in fx or f"    AND NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}')\n" not in fx \
            or f"    EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}')\n" not in fx:
        bad.append(f'{call}: the fixture does not refuse unless the {SRC_V} body is live, {PREV} present and {V} absent')
    if text.count('INSERT INTO pg_temp.t_q30_combo') != 1:
        bad.append(f'{call}: the combos are not stored once')
    return bad


def static_problems(files):
    bad = []
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    fn, stmt = _stmt_in(mig)
    if stmt != NEW_STMT or md5(G1.prosrc(fn, D)) != NEW_PIN:
        bad.append(f'migration: the function statement is not {SRC_V}\'s with the measured rewrite of its core and its grants')
    if fn[:fn.index(HEAD_END)] != OLD_FN[:OLD_FN.index(HEAD_END)]:
        bad.append(f'migration: the function header is not {SRC_V}\'s byte for byte')
    if fn.count('WITH ok AS MATERIALIZED (') != 1:
        bad.append('migration: the CTE is not declared AS MATERIALIZED (a NOT MATERIALIZED or folded CTE re-reads the table per row)')
    if '\nSECURITY INVOKER\n' not in fn or 'SECURITY DEFINER' in fn:
        bad.append('migration: not SECURITY INVOKER')
    grants = [l for l in stmt.split('\n') if l.startswith('REVOKE ') or l.startswith('GRANT ')]
    if grants != [l for l in OLD_GRANTS.split('\n') if l]:
        bad.append(f'migration: REVOKE / GRANT are not {SRC_V}\'s lines')
    if [l for l in mig.split('\n') if l.startswith('GRANT ') or l.startswith('REVOKE ')] != grants:
        bad.append('migration: a GRANT or REVOKE other than the function\'s own two')
    body = re.sub(r'--[^\n]*', '', mig)
    for word in ('INSERT ', 'UPDATE ', 'DELETE ', 'ALTER ', 'DROP ', 'TRUNCATE', 'CREATE TABLE', 'CREATE POLICY', 'CREATE INDEX'):
        if word in body:
            bad.append(f'migration: {word.strip()} (the migration changes one function only)')
    if mig.count('CREATE OR REPLACE FUNCTION') != 1 or mig.count('CREATE ') != 1:
        bad.append('migration: more than one CREATE')
    if mig.index('$pre4276q30$;') > mig.index('CREATE OR REPLACE FUNCTION') or mig.index('CREATE OR REPLACE FUNCTION') > mig.index('DO $post4276q30$'):
        bad.append('migration: order is not pre-check, function, post-check')
    pre = mig[:mig.index('CREATE OR REPLACE FUNCTION')]
    if f"IS NOT DISTINCT FROM '{OLD_PIN}'" not in pre or f"m.version = '{PREV}'" not in pre or f"m.version = '{V}'" not in pre:
        bad.append(f'migration: the pre-check does not pin the {SRC_V} body, {PREV} and the absence of {V}')
    if f"IS NOT DISTINCT FROM '{NEW_PIN}'" not in mig[mig.index('DO $post4276q30$'):]:
        bad.append('migration: the post-check does not pin the new body')
    if LANE_OBJECT.search(mig):
        bad.append('migration: names an mcp_ / cloud_ / ai_app_ object (backlog-4263-prod would take it into its lane set)')
    rfn, rstmt = _stmt_in(rb)
    if rstmt != OLD_STMT or md5(G1.prosrc(rfn, D)) != OLD_PIN:
        bad.append(f'rollback: the restore is not {SRC_V}\'s statement byte for byte')
    if rb.index('$pre4276q30rb$;') > rb.index('CREATE OR REPLACE FUNCTION') or rb.index('DELETE FROM supabase_migrations') < rb.index(f'{D};'):
        bad.append('rollback: the restore does not come after the pre-check')
    if f"'{NEW_PIN}'" not in rb.split('CREATE OR REPLACE')[0]:
        bad.append('rollback: the pre-check does not require the new body')
    if files[f'{REL}/apply-{V}.sql'].split(MIGRATION)[0].count('\n') < 3 or files[f'{REL}/apply-{V}.sql'].count(MIGRATION) != 1:
        bad.append('apply: the migration text is not in it once')
    hs = {p: t for p, t in files.items() if '/harness-4276q30-' in p}
    if sorted(hs) != sorted(f'{REL}/{c[4]}' for c in CALLS.values()):
        bad.append(f'harness: {len(hs)} files, expected {len(CALLS)}')
    for c, spec in CALLS.items():
        t = files.get(f'{REL}/{spec[4]}')
        if t is not None:
            bad += static_one(t, c)
    muts = mutations()
    placed = [u for c in CALLS.values() for u in c[2]]
    if sorted(placed) != sorted(muts) or len(set(placed)) != len(placed):
        bad.append('harness: every mutation must be placed in exactly one call')
    for c, spec in CALLS.items():
        names = check_names(c)
        if len(set(names)) != len(names):
            bad.append(f'{c}: duplicate check names')
        for u in spec[2]:
            stmt, rbt, red, _ = muts[u]
            if stmt == NEW_STMT and rbt == ROLLBACK:
                bad.append(f'{u}: the mutation changes nothing')
            for k in red:
                if k not in names:
                    bad.append(f'{u}: names a check its call {c} does not run: {k}')
    for g in SWEEP:
        if not any(g in c[0] for k, c in CALLS.items() if k != 's0'):
            bad.append(f'sweep group {g} is in no full call')
    return bad


def footprint():
    text = '\n'.join(harness_files().values())
    o = P.own(text)
    ins = sorted({m.group(1) for m in re.finditer(r'\bINSERT\s+INTO\s+' + H1.TABLE, o)})
    upd = sorted({m.group(1) for m in re.finditer(r'(?<!DO )\bUPDATE\s+' + H1.TABLE, o)})
    dele = sorted({m.group(1) for m in re.finditer(r'\bDELETE\s+FROM\s+' + H1.TABLE, o)})
    return '\n'.join([
        f'calls: {len(CALLS)} (' + ', '.join(f'{c} {CALLS[c][4]} ~{CALLS[c][3]} s, {len(combos(c))} combos' for c in CALLS) + '); each ends in RAISE (rolled back)',
        'harness writes directly (INSERT): ' + ', '.join(ins),
        'harness writes directly (UPDATE): ' + (', '.join(upd) or 'none'),
        'harness writes directly (DELETE): ' + (', '.join(dele) or 'none'),
        f'main block of s0 and k1: {N_ON - 1 + N_OQ} more public.transaction_submissions rows in ON and OQ, triggers off by SET LOCAL session_replication_role',
        f'product functions called: public.{FN} (reads, as authenticated), broker_report_scope, org_report_scope, can_review_submission',
        f'DDL per unit, undone with the unit: CREATE OR REPLACE FUNCTION public.{FN}, its REVOKE / GRANT, and the rollback\'s;'
        ' the unit holds that function\'s catalog row until the call ends (a concurrent replace of it waits; callers do not)',
        'the rollback under test: DELETE supabase_migrations.schema_migrations (0 rows: the harness applies the migration without its ledger row)',
    ])


# ------------------------------------------------------------------------------------------------ judge
def extract(text):
    # a saved line that is the sender's JSON object is read as its message only: in the line itself the answer is still escaped
    out, errs, seen = {}, [], set()
    for t in ['\n'.join(P.unwrap(l) for l in text.split('\n'))]:
        i = t.find(MARK + ' {')
        while i >= 0:
            try:
                a, _ = json.JSONDecoder().raw_decode(t[i + len(MARK) + 1:])
                key = json.dumps(a, sort_keys=True)
                if isinstance(a, dict) and key not in seen:
                    seen.add(key)
                    out[(a.get('meta') or {}).get('call', '?')] = a
            except ValueError as e:
                errs.append(f'unreadable answer: {e}')
            i = t.find(MARK + ' {', i + 1)
    return out, errs


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def cost_passes(c):
    h = [fnum((c.get(k) or {}).get('hits')) for k in ('n', '2n', '4n')]
    if None in h:
        return None
    return h[0] < HITS_MAX and h[1] < RATIO_MAX * h[0] and h[2] < RATIO_MAX * h[1]


def judge(text, want=None, green_ok=False):
    calls = [want] if want else list(CALLS)
    ans, bad = extract(text)
    lines = []
    muts = mutations()
    if not ans and not bad:
        return [f'no {MARK} in the answers'], lines
    for c in calls:
        a = ans.get(c)
        if not isinstance(a, dict):
            bad.append(f'{c}: no answer')
            continue
        names = check_names(c)
        groups, cost = CALLS[c][0], CALLS[c][1]
        meta, base, units = a.get('meta') or {}, a.get('base') or {}, a.get('units') or {}
        lines.append(f"{c}: total {meta.get('total_s')} s; fixture {meta.get('fixture_ms')} ms; base {base.get('base_ms')} ms; units ms {json.dumps(meta.get('unit_ms'))}")
        if meta.get('migration_md5') != MIG_MD5:
            bad.append(f"{c}: migration md5 {meta.get('migration_md5')} is not {MIG_MD5}")
        if meta.get('rows_md5') != OLD_PIN:
            bad.append(f"{c}: {FN} was {meta.get('rows_md5')} at the start, not {OLD_PIN}")
        if a.get('main_err'):
            bad.append(f"{c}: main block error: {str(a.get('main_err'))[:200]}")
        cmb = combos(c)
        if base.get('combos') != len(cmb):
            bad.append(f"{c}: base read {base.get('combos')} combos, expected {len(cmb)}")
        for g in groups:
            st = (base.get('groups') or {}).get(g) or {}
            n = sum(1 for x in cmb if x[1] == g)
            want_errs = n if g == 'errors' else 0
            mind = 1 if c == 's0' else MIN_DISTINCT[g]
            lines.append(f"{c} base {g}: {st.get('n')} combos, {st.get('distinct')} distinct answers, {st.get('errs')} errors")
            if st.get('n') != n or st.get('errs') != want_errs:
                bad.append(f"{c}: base group {g} {json.dumps(st)[:200]}, expected {n} combos and {want_errs} errors")
            if (st.get('distinct') or 0) < mind:
                bad.append(f"{c}: base group {g} has {st.get('distinct')} distinct answers, fewer than {mind}: the sweep cannot tell rows apart")
        if cost:
            if base.get('n_ot') != N_OT or base.get('n_on') != N_ON or base.get('n_oq') != N_OQ:
                bad.append(f"{c}: base sizes {base.get('n_ot')} / {base.get('n_on')} / {base.get('n_oq')}, expected {N_OT} / {N_ON} / {N_OQ}")
            oc = base.get('old_cost') or {}
            lines.append(f"{c}: old body hits " + ', '.join(f"{k} {(oc.get(k) or {}).get('hits')} ({(oc.get(k) or {}).get('exec_ms')} ms)" for k in ('n', '2n', '4n')))
            p = cost_passes(oc)
            if p is None:
                bad.append(f'{c}: the old body\'s cost was not measured')
            elif p:
                bad.append(f'{c}: the old body passes the cost check: the check cannot tell linear from quadratic')
        for u in ['clean'] + CALLS[c][2]:
            got = units.get(u)
            if not isinstance(got, dict):
                bad.append(f'{c} {u}: {str(got)[:200]}')
                continue
            cs = got.get('@cost') or {}
            hl = (', hits ' + ', '.join(f"{k} {(cs.get(k) or {}).get('hits')}" for k in ('n', '2n', '4n'))) if cost else ''
            lines.append(f"{c} {u}{hl}" + ('' if u == 'clean' else '; red: ' + ', '.join(k for k in names if k in got and got[k] != 'PASS')))
            if u == 'clean':
                bad += [f'{c} clean: {k} missing' for k in names if k not in got]
                bad += [f'{c} clean: {k} {str(got[k])[:200]}' for k in names if k in got and got[k] != 'PASS']
                continue
            for k in ('T_applied', 'T_live_body'):
                if got.get(k) != 'PASS':
                    bad.append(f'{c} {u}: the mutation is not in place ({k} {str(got.get(k))[:120]})')
            if green_ok:
                continue
            for k in muts[u][2]:
                if k not in got:
                    bad.append(f'{c} {u}: {k} missing')
                elif got[k] == 'PASS':
                    bad.append(f'{c} {u}: {k} stayed green (not a control)')
    return bad, lines


# ------------------------------------------------------------------------------------------------ selftest
def planted():
    muts = mutations()
    out = {}
    for c, (groups, cost, us, _, _) in CALLS.items():
        names = check_names(c)
        cl = {k: 'PASS' for k in names}
        if cost:
            cl['@cost'] = {'n': {'hits': 300}, '2n': {'hits': 560}, '4n': {'hits': 1100}}
        units = {'clean': cl}
        for u in us:
            units[u] = {k: ('FAIL: x' if k in muts[u][2] else 'PASS') for k in names}
        cmb = combos(c)
        gs = {g: {'n': sum(1 for x in cmb if x[1] == g), 'distinct': 1 if c == 's0' else MIN_DISTINCT[g],
                  'errs': sum(1 for x in cmb if x[1] == g) if g == 'errors' else 0} for g in groups}
        base = {'combos': len(cmb), 'groups': gs, 'base_ms': 9000}
        if cost:
            base.update({'n_ot': N_OT, 'n_on': N_ON, 'n_oq': N_OQ,
                         'old_cost': {'n': {'hits': 13240}, '2n': {'hits': 52450}, '4n': {'hits': 209993}}})
        out[c] = {'meta': {'call': c, 'migration_md5': MIG_MD5, 'rows_md5': OLD_PIN, 'total_s': 20}, 'main_err': None, 'base': base, 'units': units}
    return out


def wrap(answers):
    return '\nkt-sql: HTTP 400\n'.join(f'ERROR: P0001: {MARK} ' + json.dumps(a) for a in answers.values())


def wrap_saved(answers):
    """the answers as kt-sql saves them: one JSON line per call, then its status line (shape of the answers of 2026-12-24)"""
    msg = lambda a: f'Failed to run sql query: ERROR:  P0001: {MARK} {json.dumps(a)}\nCONTEXT:  PL/pgSQL function inline_code_block line 66 at RAISE\n'
    return ''.join(json.dumps({'message': msg(a)}, separators=(',', ':')) + '\nkt-sql: HTTP 400\n' for a in answers.values())


def mutate(answers, path, value):
    a = json.loads(json.dumps(answers))
    cur = a
    for p in path[:-1]:
        cur = cur[p]
    if value is KeyError:
        del cur[path[-1]]
    else:
        cur[path[-1]] = value
    return a


def static_plants():
    base = all_files()
    mk, rk = MIG, f'{REL}/rollback-{V}.sql'
    hk = f'{REL}/{CALLS["e1"][4]}'
    sub = lambda k, old, new: {**base, k: edit(base[k], old, new, 'plant')}
    tail = f"  RAISE EXCEPTION '{MARK} %', fin;"
    grant = f"GRANT EXECUTE ON FUNCTION public.{FN}(uuid, uuid, text[], uuid[], timestamptz, timestamptz, text, integer, integer) TO authenticated;\n"
    return [
        ('CTE not declared MATERIALIZED', 'not declared AS MATERIALIZED', sub(mk, 'WITH ok AS MATERIALIZED (', 'WITH ok AS (')),
        ('header drifted (SECURITY DEFINER)', 'not SECURITY INVOKER', sub(mk, '\nSECURITY INVOKER\n', '\nSECURITY DEFINER\n')),
        ('header drifted (search_path)', 'header is not', sub(mk, 'SET search_path = public\nAS $function$\n#variable', "SET search_path = ''\nAS $function$\n#variable")),
        ('a filter dropped', 'measured rewrite', sub(mk, "     AND (v_agents IS NULL OR s.submitted_by = ANY (v_agents))\n", "")),
        ('a tie-break changed', 'measured rewrite', sub(mk, '     s.created_at DESC, s.id DESC\n', '     s.created_at DESC, s.id ASC\n')),
        ('grant to anon', 'REVOKE / GRANT are not', sub(mk, grant, grant.replace('authenticated;', 'authenticated, anon;'))),
        ('revoke missing', 'REVOKE / GRANT are not', sub(mk, f"REVOKE EXECUTE ON FUNCTION public.{FN}(uuid, uuid, text[], uuid[], timestamptz, timestamptz, text, integer, integer) FROM PUBLIC, anon;\n", '')),
        ('a table write in the migration', 'migration: DELETE', sub(mk, "SET LOCAL lock_timeout = '3s';\n", "SET LOCAL lock_timeout = '3s';\nDELETE FROM public.transaction_submissions WHERE false;\n")),
        ('the pre-check pin changed', 'pre-check does not pin', sub(mk, f"IS NOT DISTINCT FROM '{OLD_PIN}'", "IS NOT DISTINCT FROM '0'")),
        ('a lane object named', 'names an mcp_', sub(mk, '-- Nothing else changes: no table', '-- Nothing else changes (not _mcp_team_visible): no table')),
        ('rollback restores a body one character off', 'restore is not', sub(rk, 'BEGIN\n  v_eff :=', 'BEGIN\n   v_eff :=')),
        ('rollback pre-check without the new body', 'does not require the new body', sub(rk, f"IS NOT DISTINCT FROM '{NEW_PIN}'", "IS NOT DISTINCT FROM 'x'")),
        ('harness: set_config of session_replication_role', 'set by set_config()', sub(hk, tail, "  PERFORM set_config('session_replication_role', 'origin', true);\n" + tail)),
        ('harness: SET LOCAL session_replication_role inside a function', 'inside a function', sub(hk, '  GET DIAGNOSTICS c = ROW_COUNT;\n',
                                                                               '  GET DIAGNOSTICS c = ROW_COUNT;\n  SET LOCAL session_replication_role = origin;\n')),
        ('harness: a write outside the footprint', 'outside the fixture footprint', sub(hk, tail, "  INSERT INTO public.org_deals (organization_id) VALUES (NULL);\n" + tail)),
        ('harness: an unkeyed DELETE', 'not keyed to rows', sub(hk, tail, "  DELETE FROM public.transaction_submissions WHERE true;\n" + tail)),
        ('harness: a COMMIT', ': COMMIT', sub(hk, tail, "  COMMIT;\n" + tail)),
        ('harness: a pg_sleep', 'pg_sleep', sub(hk, tail, "  PERFORM pg_sleep(1);\n" + tail)),
        ('harness: the answer RAISE made a NOTICE', 'unconditional answer RAISE', sub(hk, tail, tail.replace('RAISE EXCEPTION', 'RAISE NOTICE'))),
        ('harness: statement_timeout 120s', 'statement_timeout', sub(hk, f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL statement_timeout = '120s';")),
        ('harness: the fixture precondition inverted', 'the fixture does not refuse', sub(hk, f"    AND NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}')\n",
                                                           f"    AND EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}')\n")),
        ('harness: DDL in the call text', 'DDL on a public object', sub(hk, tail, "  CREATE OR REPLACE FUNCTION public.x() RETURNS int LANGUAGE sql AS 'SELECT 1';\n" + tail)),
    ]


def selftest(green_ok=False):
    muts = mutations()
    good = planted()
    J = lambda text, want=None: judge(text, want, green_ok)[0]
    first = CALLS['e1'][2][0]
    cases = [
        ('five good answers', good, None, False),
        ('only s0, judged as s0', {'s0': good['s0']}, 's0', False),
        ('s0 alone judged as all calls', {'s0': good['s0']}, None, True),
        ('another migration md5', mutate(good, ['e2', 'meta', 'migration_md5'], '0' * 32), None, True),
        ('not the old body at the start', mutate(good, ['e1', 'meta', 'rows_md5'], '0' * 32), None, True),
        ('a clean check red', mutate(good, ['e1', 'units', 'clean', 'C_eq_status'], 'FAIL: x'), None, True),
        ('a clean check missing', mutate(good, ['e2', 'units', 'clean', 'C_rb_restored'], KeyError), None, True),
        ('a mutation that stays green', mutate(good, ['e1', 'units', first, muts[first][2][0]], 'PASS'), None, True),
        ('a mutation not in place', mutate(good, ['k1', 'units', 'M_inner_table', 'T_live_body'], 'FAIL: md5'), None, True),
        ('a mutation that did not apply', mutate(good, ['e1', 'units', first, 'T_applied'], 'FAIL: ERR'), None, True),
        ('a unit errored', mutate(good, ['e3', 'units', 'M_drop_scope'], 'ERROR 42601 x'), None, True),
        ('a unit skipped for time', mutate(good, ['e2', 'units', 'M_tiebreak'], 'SKIPPED: the call has run 38.4 s'), None, True),
        ('a main-block error', mutate(good, ['e1', 'main_err'], 'ERROR 42501 x'), None, True),
        ('fewer combos read', mutate(good, ['e2', 'base', 'combos'], 3), None, True),
        ('a group that cannot tell rows apart', mutate(good, ['e2', 'base', 'groups', 'dates', 'distinct'], 1), None, True),
        ('an error where rows were expected', mutate(good, ['e1', 'base', 'groups', 'status', 'errs'], 1), None, True),
        ('rows where an error was expected', mutate(good, ['e3', 'base', 'groups', 'errors', 'errs'], 0), None, True),
        ('the base not grown', mutate(good, ['k1', 'base', 'n_oq'], 1), None, True),
        ('the old body passes the cost check', mutate(mutate(mutate(good, ['s0', 'base', 'old_cost', 'n', 'hits'], 300), ['s0', 'base', 'old_cost', '2n', 'hits'], 600),
                                                      ['s0', 'base', 'old_cost', '4n', 'hits'], 1200), 's0', True),
        ('the old cost not measured', mutate(good, ['k1', 'base', 'old_cost', '4n'], KeyError), 'k1', True),
        ('a missing call', mutate(good, ['e3'], KeyError), None, True),
        ('no answer', None, None, True),
        ('five good answers, as saved', wrap_saved(good), None, False),
        ('s0, as saved', wrap_saved({'s0': good['s0']}), 's0', False),
        ('a clean check red, as saved', wrap_saved(mutate(good, ['e1', 'units', 'clean', 'C_eq_status'], 'FAIL: x')), None, True),
        ('a saved line cut short', wrap_saved(good)[:-400], None, True),
    ]
    wrong = 0
    for what, answers, want, expect_bad in cases:
        got = bool(J('kt-sql: HTTP 200' if answers is None else answers if isinstance(answers, str) else wrap(answers), want))
        ok = got == expect_bad
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (' (problems found)' if got else ' (clean)'))
    call_of = {u: c for c, spec in CALLS.items() for u in spec[2]}
    one = [(u, k) for u, m in muts.items() for k in m[2]]
    missed = [f'{u}: only {k} stays green' for u, k in one if not J(wrap(mutate(good, [call_of[u], 'units', u, k], 'PASS')))]
    wrong += len(missed)
    print(f'ok  each named check alone staying green is caught ({len(one)} plants)' if not missed else 'BAD ' + '; '.join(missed))
    base_lines, rb_lines = NEW_STMT.split('\n'), ROLLBACK.split('\n')
    for u, (stmt, rbt, red, why) in muts.items():
        diff = [l for l in stmt.split('\n') if l.strip() and l not in base_lines] + [l for l in rbt.split('\n') if l.strip() and l not in rb_lines]
        gone = [l for l in base_lines if l.strip() and l not in stmt.split('\n')]
        if not (diff or gone) or not red or (stmt == NEW_STMT and rbt == ROLLBACK):
            wrong += 1
            print(f'BAD {u}: the mutation did not apply')
            continue
        shown = (diff or ['- ' + gone[0]])[0].strip()
        print(f'MUTATION APPLIED {u}: {shown[:100]}  -> red {", ".join(red)} ({why}); live body {live_md5(stmt)[:8]}')
    for what, rule, plant in static_plants():
        got = [p for p in static_problems(plant) if rule in p]
        ok = bool(got)
        wrong += 0 if ok else 1
        print(('STATIC RED ' if ok else 'BAD static rule did not fire: ') + what + (f': {got[0][:100]}' if got else f' (wanted: {rule})'))
    print(f'checks: {", ".join(all_check_names())}; mutation units: {len(muts)}; calls: {", ".join(CALLS)}; '
          f'combos: {sum(len(combos(c)) for c in CALLS if c != "s0")} (+{len(combos("s0"))} in s0)')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'write':
        files = all_files()
        for p, t in files.items():
            fp = os.path.join(REPO, p)
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            with open(fp, 'w', encoding='utf-8') as f:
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
        print(f'{FN}  before ({SRC_V}) {OLD_PIN}')
        print(f'{FN}  after  (q30)            {NEW_PIN}')
        print(f'migration file md5 {MIG_MD5}')
        print(f'rollback file md5  {md5(ROLLBACK)}')
        return 0
    if cmd == 'combos':
        for c in CALLS:
            cm = combos(c)
            print(f'{c}: {len(cm)} combos: ' + ', '.join(f'{g} {sum(1 for x in cm if x[1] == g)}' for g in CALLS[c][0]))
        return 0
    if cmd == 'footprint':
        print(footprint())
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        want = argv[3] if len(argv) == 4 else None
        probs, lines = judge(open(argv[2], encoding='utf-8').read(), want)
        print('\n'.join(lines))
        print('\n'.join(probs) if probs else ('s0: structure OK' if want == 's0' else
                                              f'q30 controls{" " + want if want else ""}: OK (every clean unit all PASS; every mutation unit red on its named checks)'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return selftest(green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
