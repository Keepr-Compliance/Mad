#!/usr/bin/env python3
"""BACKLOG-4276 q27 (T6): migration 20261229110000 "IT admins read the team switch" and its rolled-back controls.

Writes (python3 -I gen_t6.py):
  supabase/migrations/20261229110000_backlog_4276_it_admin_switch_read.sql   the migration
  supabase/tests/backlog-4276/apply-20261229110000.sql                       the migration text unchanged, then its ledger row
  supabase/tests/backlog-4276/rollback-20261229110000.sql                    restores 20261220180000's getter, deletes the
                                                                             ledger row
  supabase/tests/backlog-4276/harness-4276t6-s0-structure.sql                staged rolled-back calls (WRITTEN, NOT SENT):
  supabase/tests/backlog-4276/harness-4276t6-controls-1.sql                  s0 first (every mechanism once), then c1

What the migration does:
  - get_org_ai_team_tools(p_org uuid) (20261220180000) is replaced by the same statement with ONE change in its member
    check: the role line admits 'admin' or 'it_admin' (was 'admin'). Its comment line says so. Everything else is
    20261220180000's text byte for byte: the guards and their order, the organization, active-licence and
    brokerage-only terms, the five answer keys, SECURITY DEFINER, search_path '', REVOKE ALL from every API role, EXECUTE
    to authenticated only.
  - Nothing else changes: the setter set_org_ai_team_tools keeps refusing an IT admin (pinned before and after), no table,
    no grant on a table, no other function.

  python3 -I gen_t6.py                 write the files
  python3 -I gen_t6.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_t6.py bodies          every body md5 (pre and post)
  python3 -I gen_t6.py footprint       what the harness calls write, for the send note
  python3 -I gen_t6.py judge <answers> [s0]   verdict on saved CONTROLS answers (all calls, or s0 alone); reads the sender's
                                       raw saved files as they are
  python3 -I gen_t6.py selftest [--control-green-ok]   planted answers, every mutation proven to apply, every static rule
                                       red on a plant (--control-green-ok: the negative control; must exit 1)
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

V = '20261229110000'
NAME = 'backlog_4276_it_admin_switch_read'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
PREV = '20261220180000'          # the getter's writer; must be in the ledger
M_PREV = f'supabase/migrations/{PREV}_backlog_4276_team_switch_read.sql'

sys.path.insert(0, HERE)
import gen_t4 as G4  # noqa: E402
from gen_t1 import once, edit, prosrc  # noqa: E402

# ------------------------------------------------------------------------------------------------ the getter before
SIG = G4.SIG
OLD_GETTER = G4.GETTER
OLD_PIN = G4.POST_PIN
assert OLD_PIN == '71a83e5ededd57137f7c415ea98e9813', OLD_PIN
assert rd(M_PREV).count(OLD_GETTER) == 1, 'gen_t4.GETTER is not the statement 20261220180000 holds'
# no migration between 20261220180000 and this one writes the getter, the setter or a pinned dependency
for _f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
    if PREV < _f[:14] < V:
        for _fn in ('set_org_ai_team_tools', 'get_org_ai_team_tools', '_mcp_impersonating', '_org_feature_allowed'):
            assert f'FUNCTION public.{_fn}(' not in rd('supabase/migrations/' + _f), (_f, _fn, 'a later migration writes it')

# functions the getter calls or must stand beside, unchanged: pinned before and after
SET_SIG = 'public.set_org_ai_team_tools(uuid,boolean)'
DEP_PINS = dict(G4.DEP_PINS)
SET_PIN = DEP_PINS[SET_SIG]
assert SET_PIN == 'cd24338598397e6ec644ccb315ca30a3', SET_PIN

# ------------------------------------------------------------------------------------------------ the getter after
OLD_ROLE = "                    AND m.role = 'admin'                                                         /*SET:admin*/\n"
NEW_ROLE = "                    AND m.role IN ('admin', 'it_admin')                                          /*GET:admin_or_it_admin*/\n"
OLD_NOTE = "  -- the setter's member check (set_org_ai_team_tools, 20261220150000), byte for byte\n"
NEW_NOTE = ("  -- the setter's member check (set_org_ai_team_tools, 20261220150000), byte for byte but for the role line: an\n"
            "  -- IT admin reads the switch too (BACKLOG-4276 q27); the setter still admits an admin only\n")
once(G4.ADMIN_BLOCK, OLD_ROLE, 'role line in the setter member check')
GETTER = edit(edit(OLD_GETTER, OLD_ROLE, NEW_ROLE, 'getter role line'), OLD_NOTE, NEW_NOTE, 'getter note')
NEW_BLOCK = edit(G4.ADMIN_BLOCK, OLD_ROLE, NEW_ROLE, 'member block')
POST_PIN = md5(prosrc(GETTER))
ANSWER_KEYS = G4.ANSWER_KEYS
GRANT_LINES = ["REVOKE ALL ON FUNCTION public.get_org_ai_team_tools(uuid) FROM PUBLIC, anon, authenticated, service_role;",
               "GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated;"]


def pins_values(d):
    return ',\n'.join(f"      ({lit(sig)}, {lit(v)})" for sig, v in d.items())


HEADER = f"""-- ============================================================================
-- Migration {V}: IT admins read the brokerage switch for AI team tools (BACKLOG-4276 q27)
--
-- Changed: get_org_ai_team_tools(p_org uuid) (written by {PREV}). One line of its member check: the caller's role
--   may be 'admin' or 'it_admin' (was 'admin'), so an active IT admin of THAT brokerage reads the switch, who changed it
--   last and when (read-only on the portal's settings page). Every other term is unchanged: not signed in, a support
--   session, no organization, another organization, a licence that is not active, a personal organization, a broker or
--   an agent are refused as before; the answer keys stay {', '.join(ANSWER_KEYS)}.
-- Not changed: set_org_ai_team_tools (the setter) still admits an active admin only; pinned before and after.
-- Callers: SECURITY DEFINER, search_path ''. EXECUTE authenticated only (REVOKE ALL from PUBLIC, anon, authenticated,
--   service_role first).
-- Order: pre-check ({PREV} in the ledger, {V} absent, the getter at {PREV}'s body, the setter and two
--   dependencies at their pinned bodies); the getter; post-check. No lock beyond the catalog's.
-- Rollback: {REL}/rollback-{V}.sql (restores {PREV}'s getter).
-- Generated by {REL}/gen_t6.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

PRE = f"""DO $pre4276t6$
DECLARE bad text[] := '{{}}'; v text; r record;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN
    bad := bad || 'ledger {V} already present'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}') THEN
    bad := bad || 'ledger {PREV} missing'::text;
  END IF;
  FOR r IN SELECT * FROM (VALUES
      ({lit(SIG)}, {lit(OLD_PIN)}),
{pins_values(DEP_PINS)}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  IF pg_catalog.to_regclass('public.org_ai_settings') IS NULL THEN
    bad := bad || 'public.org_ai_settings missing'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276t6$;
"""


def state_rows(pin):
    """the getter's catalog facts at a body pin, and the setter unchanged"""
    rows = [f"    ('getter body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG)})) IS NOT DISTINCT FROM {lit(pin)})",
            f"    ('getter owner definer config', (SELECT p.prosecdef AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG)})) IS TRUE)"]
    for role in ('public', 'anon', 'authenticated', 'service_role'):
        want = 'true' if role == 'authenticated' else 'false'
        rows.append(f"    ('getter execute {role}', has_function_privilege({lit(role)}, pg_catalog.to_regprocedure({lit(SIG)}), 'EXECUTE') = {want})")
    rows.append(f"    ('setter unchanged', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(SET_SIG)})) IS NOT DISTINCT FROM {lit(SET_PIN)})")
    return rows


POST_ROWS = state_rows(POST_PIN) + [
    "    ('settings tables no API privilege', NOT has_table_privilege('anon', 'public.org_ai_settings', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')"
    " AND NOT has_table_privilege('authenticated', 'public.org_ai_settings', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')"
    " AND NOT has_table_privilege('authenticated', 'public.org_ai_settings_audit', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE'))",
]

POST = f"""DO $post4276t6$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(',' + chr(10)).join(POST_ROWS)}
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4276t6$;
"""


def migration(getter=None):
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ changed: the switch, read side\n'
            + '-- Signed-in callers only; the caller check is inside (an active admin or IT admin of that brokerage)\n'
            + (getter or GETTER) + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

# line 1 ends with the marker the lost-answer read searches for (the gen_t4.py shape)
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_t6.py; do not hand-edit) marker: pre4276t6\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present and the getter is no longer at its old body).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_PRE = f"""DO $pre4276t6rb$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{SIG}'));
  IF v IS DISTINCT FROM '{POST_PIN}' THEN
    bad := bad || ('{SIG} is ' || coalesce(v, 'missing') || ', expected {POST_PIN}');
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}') THEN
    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}'));
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4276t6rb$;
"""

RB_POST = f"""DO $post4276t6rb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(',' + chr(10)).join(state_rows(OLD_PIN))},
    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;
  END IF;
END
$post4276t6rb$;
"""
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen_t6.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: restores {PREV}'s get_org_ai_team_tools statement byte for byte (an IT admin is refused\n"
            "-- again) and deletes the ledger row. The switch rows, the audit rows and the setter are untouched.\n"
            "-- Pre-check: the getter is the one this migration wrote; no later version in the ledger. Else nothing changes.\n"
            "-- Deploy order: none needed; a portal built for q27 shows an IT admin no card while the getter refuses one.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n'
            + "-- restore: 20261220180000's statement\n" + OLD_GETTER
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)

# ------------------------------------------------------------------------------------------------ the harness
import harness_t6 as H  # noqa: E402

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK}


def all_files():
    out = dict(FILES)
    out.update(H.files(sys.modules[__name__]))
    return out


def _getter_in(mig):
    i = mig.index('CREATE OR REPLACE FUNCTION public.get_org_ai_team_tools(')
    j = mig.index('\n$fn$;\n', i) + 7
    tail = ''
    for line in mig[j:].split('\n'):
        if line.startswith('REVOKE ') or line.startswith('GRANT '):
            tail += line + '\n'
        else:
            break
    return mig[i:j] + tail


def static_problems(files):
    """text rules on the generated files (the migration, the rollback, the harness)"""
    bad = []
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    try:
        g = _getter_in(mig)
    except ValueError:
        return ['migration: no getter statement']
    if g != GETTER or md5(prosrc(g)) != POST_PIN:
        bad.append('getter: the statement in the migration is not the generated one')
    # one change against 20261220180000: the role line (and its note)
    old_l, new_l = OLD_GETTER.split('\n'), g.split('\n')
    removed = [l for l in old_l if l not in new_l]
    added = [l for l in new_l if l not in old_l]
    if removed != [OLD_NOTE.rstrip('\n'), OLD_ROLE.rstrip('\n')] or added != [NEW_NOTE.split('\n')[0], NEW_NOTE.split('\n')[1], NEW_ROLE.rstrip('\n')]:
        bad.append(f'getter: differs from 20261220180000 in more than the role line and its note (removed {len(removed)}, added {len(added)})')
    # the member check is the setter's, byte for byte, but for the role line; the setter in 20261220150000 still has it
    if g.count(NEW_BLOCK) != 1 or rd(G4.M_T1).count(G4.ADMIN_BLOCK) != 1:
        bad.append("getter: the member check is not the setter's block with only the role line changed")
    if "m.role IN ('admin', 'it_admin')" not in g or "'broker'" in g or "'agent'" in g:
        bad.append('getter: the role line is not exactly admin or IT admin')
    try:
        order = [g.index(G4.GUARD_SIGNED_IN), g.index(G4.GUARD_SUPPORT), g.index("  IF p_org IS NULL THEN\n"), g.index(NEW_BLOCK),
                 g.index('/*GET:row*/'), g.index(G4.GET_PLAN)]
        if order != sorted(order):
            bad.append('getter: the refusals do not all run before the switch row and the plan are read')
    except ValueError as e:
        bad.append(f'getter: a guard is missing ({e})')
    if "SECURITY DEFINER SET search_path = ''" not in g or 'STABLE' not in g.split('\n')[1]:
        bad.append('getter: not SECURITY DEFINER with an empty search_path')
    if [l for l in g.split('\n') if l.startswith('REVOKE ') or l.startswith('GRANT ')] != GRANT_LINES:
        bad.append('getter: grants are not REVOKE ALL from every API role, then EXECUTE to authenticated only')
    if len([l for l in mig.split('\n') if l.startswith('GRANT ')]) != 1:
        bad.append("migration: a GRANT other than the getter's")
    if mig.count('CREATE OR REPLACE FUNCTION') != 1 or 'FUNCTION public.set_org_ai_team_tools(' in mig:
        bad.append('migration: writes a function other than the getter (the setter must not change)')
    for word in ('INSERT ', 'UPDATE ', 'DELETE ', 'ALTER TABLE', 'DROP '):
        if word in g:
            bad.append(f'getter: writes ({word.strip()})')
    for line in g.split('\n'):
        if "'ok', false" in line and not re.fullmatch(r"\s*RETURN jsonb_build_object\('ok', false, 'error', '[a-z_]+'\);\s*(/\*[A-Z:_a-z]+\*/)?", line):
            bad.append(f'getter: a refusal answers more than ok and error: {line.strip()[:80]}')
    if g.count("'ok', false") != 4:
        bad.append(f"getter: {g.count(chr(39) + 'ok' + chr(39) + ', false')} refusals, expected 4 (signed in, support, input, member)")
    pre = mig[mig.index('$pre4276t6$'):mig.rindex('$pre4276t6$;')]
    for pin in (OLD_PIN, SET_PIN):
        if pin not in pre:
            bad.append(f'pre-check: does not pin {pin}')
    post = mig[mig.index('$post4276t6$'):mig.rindex('$post4276t6$;')]
    if POST_PIN not in post or SET_PIN not in post:
        bad.append('post-check: does not pin the new getter and the setter')
    # rollback: the old statement, byte for byte, after the pre-check, before the ledger delete
    if rb.count(OLD_GETTER) != 1 or not (rb.index('$pre4276t6rb$;') < rb.index(OLD_GETTER) < rb.index('DELETE FROM supabase_migrations')):
        bad.append("rollback: does not restore 20261220180000's statement after its pre-check")
    if OLD_PIN not in rb[rb.index('$post4276t6rb$'):]:
        bad.append('rollback: its post-check does not pin the restored body')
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
                bad.append(f'{p} differs from what gen_t6.py writes')
        stale = [p for p in sorted(os.listdir(HERE)) if p.startswith('harness-4276t6-') and f'{REL}/{p}' not in files]
        bad += [f'{REL}/{p}: not written by gen_t6.py (stale)' for p in stale]
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        print(f'get_org_ai_team_tools    pre  {OLD_PIN}')
        print(f'get_org_ai_team_tools    post {POST_PIN}')
        for sig, v in DEP_PINS.items():
            print(f'{sig:46} dep {v}')
        print(f'migration file md5 {MIG_MD5}')
        return 0
    if cmd == 'footprint':
        print(H.footprint(sys.modules[__name__]))
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        want = argv[3] if len(argv) == 4 else None
        saved = open(argv[2], encoding='utf-8').read()
        probs = H.judge(saved, sys.modules[__name__], want)
        print('\n'.join(H.timing(saved)))
        ok_line = 's0: structure OK' if want == 's0' else 'T6 controls: OK (clean all PASS; every mutation unit red on its checks)'
        print('\n'.join(probs) if probs else ok_line)
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__], green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
