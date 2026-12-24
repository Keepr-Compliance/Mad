#!/usr/bin/env python3
"""BACKLOG-4276 T5: migration 20261220190000 "team visible, linear" and its rolled-back controls.

Writes (python3 -I gen_t5.py):
  supabase/migrations/20261220190000_backlog_4276_team_visible_linear.sql   the migration
  supabase/tests/backlog-4276/apply-20261220190000.sql                      the migration text unchanged, then its ledger row
  supabase/tests/backlog-4276/rollback-20261220190000.sql                   restores 20261220160000's statement byte for byte,
                                                                            deletes the ledger row
  supabase/tests/backlog-4276/harness-4276t5-s0-structure.sql               staged rolled-back calls (WRITTEN, NOT SENT):
  supabase/tests/backlog-4276/harness-4276t5-controls-1.sql                 s0 first (every mechanism once), then c1,
  supabase/tests/backlog-4276/harness-4276t5-controls-2.sql                 c2 and c3
  supabase/tests/backlog-4276/harness-4276t5-controls-3.sql

What the migration does:
  - public._mcp_team_visible(uuid): the body only. The brokerage's non-uploading submissions are read once into a
    MATERIALIZED CTE; the latest-version test is an anti-join on that CTE. The body is the candidate F1 text from
    probe_vis.py (F1_FN), byte for byte. The header (RETURNS, LANGUAGE sql, STABLE, SECURITY INVOKER, search_path '')
    is 20261220160000's, byte for byte (a static rule fails otherwise).
  - REVOKE ALL / GRANT EXECUTE TO mcp_reader restated exactly as 20261220160000 wrote them.
  - Pre-check: 20261220180000 in the ledger, 20261220190000 not, the function at 20261220160000's body, owner, mode,
    config, result type and ACL. Post-check: the new body, the same owner, mode, config, result type and ACL.

  python3 -I gen_t5.py                 write the files
  python3 -I gen_t5.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_t5.py bodies          every body md5
  python3 -I gen_t5.py footprint       what the harness calls write, for the send note
  python3 -I gen_t5.py judge <answers> [s0]   verdict on the saved answers (all calls, or s0 alone)
  python3 -I gen_t5.py selftest [--control-green-ok]   planted answers, every mutation proven to apply, every static
                                                       rule red on a plant (--control-green-ok: the negative control)
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4276'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"

V = '20261220190000'
NAME = 'backlog_4276_team_visible_linear'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
PREV = '20261220180000'
T2V = '20261220160000'
M_T2 = f'supabase/migrations/{T2V}_backlog_4276_team_readers.sql'

sys.path.insert(0, HERE)
import gen_t1 as G1  # noqa: E402
import gen_t2 as G2  # noqa: E402
import probe_vis as PV  # noqa: E402
from gen_t1 import once, edit, prosrc  # noqa: E402

SIG = 'public._mcp_team_visible(uuid)'
# ------------------------------------------------------------------------------------------------ the old statement (T2)
# 20261220160000's statement: the function through '$fn$;', then its REVOKE and GRANT lines, byte for byte
OLD_FN = PV.VIS_FN
OLD_GRANTS = G2.VISIBLE[len(OLD_FN):]
OLD_STMT = OLD_FN + OLD_GRANTS
assert OLD_STMT == G2.VISIBLE and rd(M_T2).count(OLD_STMT) == 1, '20261220160000 does not hold the T2 statement'
assert OLD_GRANTS == ("\nREVOKE ALL ON FUNCTION public._mcp_team_visible(uuid) FROM PUBLIC, anon, authenticated, service_role;\n"
                      "GRANT EXECUTE ON FUNCTION public._mcp_team_visible(uuid) TO mcp_reader;\n"), OLD_GRANTS
OLD_PIN = md5(prosrc(OLD_FN))
assert OLD_PIN == G2.POST_PINS['_mcp_team_visible'] == PV.VIS_PIN == 'c6edad5b1152ebeb4204300ffb26ebcb'
# no migration after 20261220160000 writes the function
for _f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
    if T2V < _f[:14] < V:
        assert f'FUNCTION {SIG[:-6]}(' not in rd('supabase/migrations/' + _f), (_f, 'a later migration writes _mcp_team_visible')

# ------------------------------------------------------------------------------------------------ the new statement (F1)
NEW_FN = PV.F1_FN   # the body that was measured as the replaced function (probe_vis v3), not re-derived
NEW_STMT = NEW_FN + OLD_GRANTS
NEW_PIN = md5(prosrc(NEW_FN))
HEAD_LINES = 2      # CREATE OR REPLACE ... (p_org uuid) / RETURNS ... AS $fn$
assert NEW_FN.split('\n')[:HEAD_LINES] == OLD_FN.split('\n')[:HEAD_LINES], 'the F1 header is not the T2 header'
assert NEW_PIN != OLD_PIN and NEW_FN.count('WITH ok AS MATERIALIZED (') == 1
RESULT = 'TABLE(submission_id uuid)'
ACL = ['mcp_reader=X/postgres', 'postgres=X/postgres']   # measured on the hosted test database (pm_comments 209c2631)
ROLES = (('public', False), ('anon', False), ('authenticated', False), ('service_role', False), ('mcp_reader', True))


def fp_rows(pin):
    """the function's fingerprint as (name, condition) rows: body, owner/mode/config, result type, ACL, EXECUTE per role"""
    p = f"FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG)})"
    rows = [f"    ('visible body', (SELECT md5(p.prosrc) {p}) IS NOT DISTINCT FROM {lit(pin)})",
            f"    ('visible owner mode config', (SELECT pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.prosecdef = false"
            f" AND p.provolatile = 's' AND p.proconfig = ARRAY['search_path=\"\"'] {p}) IS TRUE)",
            f"    ('visible result', (SELECT pg_catalog.pg_get_function_result(p.oid) {p}) IS NOT DISTINCT FROM {lit(RESULT)})",
            f"    ('visible acl', (SELECT array_agg(a::text ORDER BY a::text) FROM pg_catalog.pg_proc p, unnest(p.proacl) a"
            f" WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG)})) IS NOT DISTINCT FROM ARRAY[{', '.join(lit(x) for x in ACL)}])"]
    for role, want in ROLES:
        rows.append(f"    ('visible execute {role}', has_function_privilege({lit(role)}, pg_catalog.to_regprocedure({lit(SIG)}), 'EXECUTE') = {str(want).lower()})")
    return rows


def check_block(tag, rows, msg):
    return (f"DO ${tag}$\nDECLARE bad text[];\nBEGIN\n"
            "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(rows) + "\n  ) c(k, ok)\n"
            "   WHERE c.ok IS NOT TRUE;\n"
            "  IF bad IS NOT NULL THEN\n"
            f"    RAISE EXCEPTION '{msg}: %', bad;\n"
            "  END IF;\nEND\n" f"${tag}$;\n")


HEADER = f"""-- ============================================================================
-- Migration {V}: the team readers' visible submissions, read once (BACKLOG-4276 T5)
--
-- Changes: public._mcp_team_visible(uuid), its body only. The brokerage's non-uploading submissions are read once into a
--   MATERIALIZED CTE and the latest-version test is an anti-join on that CTE (before: a second read of
--   transaction_submissions per submission). The same rows: the second read was already "this brokerage, not
--   uploading". The header is 20261220160000's byte for byte (RETURNS TABLE (submission_id uuid), LANGUAGE sql, STABLE,
--   SECURITY INVOKER, search_path ''): it still runs as its caller.
-- Grants restated as 20261220160000 wrote them: REVOKE ALL from PUBLIC, anon, authenticated, service_role; EXECUTE mcp_reader.
-- Nothing else changes: no table, no data, no other function.
-- Order: pre-check ({PREV} in the ledger, {V} absent, the function at {T2V}'s body, owner, mode, config,
--   result type and ACL); the function; post-check. No lock beyond the catalog's.
-- Rollback: {REL}/rollback-{V}.sql (restores {T2V}'s statement). Run it BEFORE rollback-{PREV}.sql.
-- Generated by {REL}/gen_t5.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

PRE = f"""DO $pre4276t5$
DECLARE bad text[] := '{{}}'; r text[];
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN
    bad := bad || 'ledger {V} already present'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}') THEN
    bad := bad || 'ledger {PREV} missing'::text;
  END IF;
  SELECT array_agg(c.k ORDER BY c.k) INTO r FROM (VALUES
{(',' + chr(10)).join(fp_rows(OLD_PIN))}
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  bad := bad || coalesce(r, '{{}}');
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276t5$;
"""

POST = check_block('post4276t5', fp_rows(NEW_PIN), f'POST-CHECK {V} FAILED')


def migration(stmt=None):
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ changed: the body only\n'
            + (stmt or NEW_STMT) + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

# line 1 ends with the marker the lost-answer read searches for (BACKLOG-4276 release list; the gen4a.py shape)
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_t5.py; do not hand-edit) marker: pre4276t5\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present and the body is no longer 20261220160000's).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_PRE = f"""DO $pre4276t5rb$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{SIG}'));
  IF v IS DISTINCT FROM '{NEW_PIN}' THEN
    bad := bad || ('{SIG} is ' || coalesce(v, 'missing') || ', expected {NEW_PIN}');
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}') THEN
    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}'));
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276t5rb$;
"""
RB_POST = check_block('post4276t5rb', fp_rows(OLD_PIN) + [
    f"    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))"],
    f'POST-CHECK ROLLBACK {V} FAILED')


def rollback(stmt=None):
    return (f"-- rollback-{V}.sql (generated by {REL}/gen_t5.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: puts back {T2V}'s statement for public._mcp_team_visible(uuid) byte for byte (body\n"
            f"-- md5 {OLD_PIN}, the same header, REVOKE and GRANT) and deletes the ledger row.\n"
            f"-- ORDER: run this BEFORE rollback-{PREV}.sql (that rollback refuses while {V} is in the ledger).\n"
            "-- Pre-check: the body is the one this migration wrote; no later version in the ledger. Else nothing changes.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n'
            + "-- restore: 20261220160000's statement, byte for byte\n" + (stmt or OLD_STMT)
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)


ROLLBACK = rollback()

# ------------------------------------------------------------------------------------------------ the harness
import harness_t5 as H  # noqa: E402

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK}


def all_files():
    out = dict(FILES)
    out.update(H.files(sys.modules[__name__]))
    return out


def _stmt_in(text):
    """the CREATE OR REPLACE of _mcp_team_visible in a migration or rollback, with the REVOKE / GRANT lines after it"""
    i = text.index('CREATE OR REPLACE FUNCTION public._mcp_team_visible(')
    j = text.index('\n$fn$;\n', i) + 7
    tail = ''
    for line in text[j:].split('\n'):
        if line.startswith('REVOKE ') or line.startswith('GRANT '):
            tail += line + '\n'
        else:
            break
    return text[i:j - 1], text[i:j] + tail


def static_problems(files):
    """text rules on the generated files (the migration, the rollback, the harness)"""
    bad = []
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    fn, stmt = _stmt_in(mig)
    if stmt != NEW_STMT or md5(prosrc(fn)) != NEW_PIN:
        bad.append('migration: the function statement is not the F1 statement probe_vis measured, with the T2 grants')
    if fn.split('\n')[:HEAD_LINES] != OLD_FN.split('\n')[:HEAD_LINES]:
        bad.append('migration: the function header is not 20261220160000\'s byte for byte')
    if fn.count('WITH ok AS MATERIALIZED (') != 1:
        bad.append('migration: the CTE is not declared AS MATERIALIZED (a NOT MATERIALIZED or folded CTE re-reads the table per row)')
    if 'SECURITY INVOKER' not in fn.split('\n')[1] or 'SECURITY DEFINER' in fn:
        bad.append('migration: not SECURITY INVOKER')
    grants = [l for l in stmt.split('\n') if l.startswith('REVOKE ') or l.startswith('GRANT ')]
    if grants != [l for l in OLD_GRANTS.split('\n') if l]:
        bad.append('migration: REVOKE / GRANT are not 20261220160000\'s lines')
    if [l for l in mig.split('\n') if l.startswith('GRANT ')] != [grants[-1] if grants else '-']:
        bad.append('migration: a GRANT other than the function\'s EXECUTE to mcp_reader')
    body = re.sub(r'--[^\n]*', '', mig)
    for word in ('INSERT ', 'UPDATE ', 'DELETE ', 'ALTER ', 'DROP ', 'TRUNCATE', 'CREATE TABLE', 'CREATE POLICY'):
        if word in body:
            bad.append(f'migration: {word.strip()} (the migration changes one function only)')
    if mig.count('CREATE OR REPLACE FUNCTION') != 1:
        bad.append('migration: more than one function')
    if mig.index('$pre4276t5$;') > mig.index('CREATE OR REPLACE FUNCTION') or mig.index('CREATE OR REPLACE FUNCTION') > mig.index('DO $post4276t5$'):
        bad.append('migration: order is not pre-check, function, post-check')
    rfn, rstmt = _stmt_in(rb)
    if rstmt != OLD_STMT or md5(prosrc(rfn)) != OLD_PIN:
        bad.append('rollback: the restore is not 20261220160000\'s statement byte for byte')
    if rb.index('$pre4276t5rb$;') > rb.index('CREATE OR REPLACE FUNCTION') or rb.index('DELETE FROM supabase_migrations') < rb.index('$fn$;'):
        bad.append('rollback: the restore does not come after the pre-check')
    if f"'{NEW_PIN}'" not in rb.split('CREATE OR REPLACE')[0]:
        bad.append('rollback: the pre-check does not require the F1 body')
    bad += H.static_problems(files, sys.modules[__name__])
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
                bad.append(f'{p} differs from what gen_t5.py writes')
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        print(f'_mcp_team_visible  before (20261220160000) {OLD_PIN}')
        print(f'_mcp_team_visible  after  (F1)             {NEW_PIN}')
        print(f'migration file md5 {MIG_MD5}')
        print(f'rollback file md5  {md5(ROLLBACK)}')
        return 0
    if cmd == 'footprint':
        print(H.footprint(sys.modules[__name__]))
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        want = argv[3] if len(argv) == 4 else None
        probs, lines = H.judge(open(argv[2], encoding='utf-8').read(), sys.modules[__name__], want)
        print('\n'.join(lines))
        print('\n'.join(probs) if probs else ('s0: structure OK' if want == 's0' else
                                              'T5 controls: OK (every clean unit all PASS; every mutation unit red on its named checks)'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__], green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
