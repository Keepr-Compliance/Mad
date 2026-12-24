#!/usr/bin/env python3
"""BACKLOG-4276 PR-4 (T4): migration 20261220180000 "team switch read" and its rolled-back controls.

Writes (python3 -I gen_t4.py):
  supabase/migrations/20261220180000_backlog_4276_team_switch_read.sql   the migration
  supabase/tests/backlog-4276/apply-20261220180000.sql                   the migration text unchanged, then its ledger row
  supabase/tests/backlog-4276/rollback-20261220180000.sql                drops the getter, deletes the ledger row
  supabase/tests/backlog-4276/harness-4276t4-controls-1.sql              ONE rolled-back call: the getter's refusals and
                                                                         answers; one unit per named mutation
                                                                         (WRITTEN, NOT SENT)

What the migration does:
  - get_org_ai_team_tools(p_org uuid) -> jsonb: the brokerage switch (org_ai_settings, 20261220150000) for one
    organization, who changed it last and when, and whether the organization's plan allows ai_team_tools. Nothing else
    reads those tables from the API (T1 revoked every API privilege on them).
  - SECURITY DEFINER, search_path ''. EXECUTE: authenticated only (REVOKE ALL FROM PUBLIC, anon, authenticated,
    service_role first). Refuses, in the setter's order: not signed in (NULL auth.uid()), a support session
    (_mcp_impersonating), no organization given, and any caller who is not an active 'admin' member of THAT
    organization, or when it is a personal organization. The member check is the setter's own block
    (set_org_ai_team_tools, 20261220150000), taken byte for byte from gen_t1.SETTER: a static rule fails if the two drift.
    A refusal answers ok and error only. The plan flag is computed after the admin check.

  python3 -I gen_t4.py                 write the files
  python3 -I gen_t4.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_t4.py bodies          every body md5 (pre and post)
  python3 -I gen_t4.py footprint       what the harness call writes, for the send note
  python3 -I gen_t4.py judge <answer>  verdict on a saved CONTROLS answer
  python3 -I gen_t4.py selftest        planted answers, every mutation proven to apply, every static rule red on a plant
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

V = '20261220180000'
NAME = 'backlog_4276_team_switch_read'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
PREV = '20261220170000'
T1V = '20261220150000'
M_T1 = f'supabase/migrations/{T1V}_backlog_4276_team_settings.sql'

sys.path.insert(0, HERE)
import gen_t1 as G1  # noqa: E402
from gen_t1 import once, edit, prosrc  # noqa: E402

# ------------------------------------------------------------------------------------------------ the setter's member check
SETTER = G1.SETTER
assert SETTER in rd(M_T1), 'gen_t1.SETTER is not the statement 20261220150000 holds'
# no migration after 20261220150000 writes the setter or the getter
for _f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
    if T1V < _f[:14] < V:
        for _fn in ('set_org_ai_team_tools', 'get_org_ai_team_tools'):
            assert f'FUNCTION public.{_fn}(' not in rd('supabase/migrations/' + _f), (_f, _fn, 'a later migration writes it')
ADMIN_START = "  IF NOT EXISTS (SELECT 1\n"
ADMIN_END = "    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');\n  END IF;\n"
_a = once(SETTER, ADMIN_START, 'setter member check start')
ADMIN_BLOCK = SETTER[_a:SETTER.index(ADMIN_END, _a) + len(ADMIN_END)]
for _tag in ('/*SET:org*/', '/*SET:admin*/', '/*SET:active*/', '/*SET:brokerage*/'):
    assert ADMIN_BLOCK.count(_tag) == 1, (_tag, 'not in the setter member check')
# the setter's opening guards, in its order
GUARD_SIGNED_IN = ("  IF v_uid IS NULL THEN\n"
                   "    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');                             /*SET:signed_in*/\n"
                   "  END IF;\n")
GUARD_SUPPORT = ("  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                         /*SET:support*/\n"
                 "    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');\n"
                 "  END IF;\n")
for _g in (GUARD_SIGNED_IN, GUARD_SUPPORT):
    once(SETTER, _g, 'setter guard')
assert SETTER.index(GUARD_SIGNED_IN) < SETTER.index(GUARD_SUPPORT) < SETTER.index(ADMIN_BLOCK)

# functions the getter calls or must stand beside, unchanged: pinned in the pre-check
DEP_PINS = {
    'public.set_org_ai_team_tools(uuid,boolean)': G1.POST_PINS['set_org_ai_team_tools'],
    'public._mcp_impersonating(uuid)': G1.DEP_PINS['public._mcp_impersonating(uuid)'],
    'public._org_feature_allowed(uuid,text)': G1.DEP_PINS['public._org_feature_allowed(uuid,text)'],
}
assert DEP_PINS['public.set_org_ai_team_tools(uuid,boolean)'] in rd(M_T1), 'setter pin not in 20261220150000'

# ------------------------------------------------------------------------------------------------ the getter
SIG = 'public.get_org_ai_team_tools(uuid)'
GET_PLAN = "      'plan_allows', coalesce(public._org_feature_allowed(p_org, 'ai_team_tools'), false),            /*GET:plan*/\n"
GETTER = ("CREATE OR REPLACE FUNCTION public.get_org_ai_team_tools(p_org uuid)\n"
          "RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $fn$\n"
          "DECLARE\n"
          "  v_uid uuid := auth.uid();\n"
          "  v_on boolean;\n"
          "  v_by uuid;\n"
          "  v_at timestamptz;\n"
          "BEGIN\n"
          + GUARD_SIGNED_IN + GUARD_SUPPORT +
          "  IF p_org IS NULL THEN\n"
          "    RETURN jsonb_build_object('ok', false, 'error', 'invalid_input');\n"
          "  END IF;\n"
          "  -- the setter's member check (set_org_ai_team_tools, 20261220150000), byte for byte\n"
          + ADMIN_BLOCK +
          "  SELECT s.team_tools_enabled, s.updated_by, s.updated_at INTO v_on, v_by, v_at\n"
          "    FROM public.org_ai_settings s WHERE s.organization_id = p_org;                                 /*GET:row*/\n"
          "  RETURN jsonb_build_object(\n"
          "      'ok', true,\n"
          "      'team_tools_enabled', coalesce(v_on, false),                                                 /*GET:enabled*/\n"
          + GET_PLAN +
          "      'updated_by', v_by,\n"
          "      'updated_at', v_at);\n"
          "END\n"
          "$fn$;\n"
          "REVOKE ALL ON FUNCTION public.get_org_ai_team_tools(uuid) FROM PUBLIC, anon, authenticated, service_role;\n"
          "GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated;\n")
POST_PIN = md5(prosrc(GETTER))
ANSWER_KEYS = ['ok', 'plan_allows', 'team_tools_enabled', 'updated_at', 'updated_by']


def pins_values(d):
    return ',\n'.join(f"      ({lit(sig)}, {lit(v)})" for sig, v in d.items())


HEADER = f"""-- ============================================================================
-- Migration {V}: the brokerage switch for AI team tools, read side (BACKLOG-4276 PR-4)
--
-- New: get_org_ai_team_tools(p_org uuid) -> jsonb. For one organization: the switch (org_ai_settings.team_tools_enabled,
--   false when no row), who changed it last and when (updated_by, updated_at; null when no row), and whether the
--   organization's plan allows ai_team_tools (_org_feature_allowed). Keys: {', '.join(ANSWER_KEYS)}.
--   The broker portal's organization settings page reads it for the switch card.
-- Callers: SECURITY DEFINER, search_path ''. EXECUTE authenticated only. Refused, as the setter refuses them
--   (set_org_ai_team_tools, 20261220150000, same order, same member check byte for byte): not signed in; a support
--   session; no organization; anyone who is not an active 'admin' member of that organization; a personal
--   organization. A refusal answers ok and error only.
-- Nothing else changes: no table, no grant on a table, no other function.
-- Order: pre-check (20261220170000 in the ledger, the getter absent, the setter and two dependencies at their pinned
--   bodies); the getter; post-check. No lock beyond the catalog's.
-- Rollback: {REL}/rollback-{V}.sql (drops the getter). Run it BEFORE rollback-{PREV}.sql.
-- Generated by {REL}/gen_t4.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

PRE = f"""DO $pre4276t4$
DECLARE bad text[] := '{{}}'; v text; r record;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN
    bad := bad || 'ledger {V} already present'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}') THEN
    bad := bad || 'ledger {PREV} missing'::text;
  END IF;
  IF pg_catalog.to_regprocedure('{SIG}') IS NOT NULL THEN
    bad := bad || '{SIG} already present'::text;
  END IF;
  FOR r IN SELECT * FROM (VALUES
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
$pre4276t4$;
"""


def grant_rows(pin):
    rows = [f"    ('getter body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG)})) IS NOT DISTINCT FROM {lit(pin)})",
            f"    ('getter owner definer config', (SELECT p.prosecdef AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(SIG)})) IS TRUE)"]
    for role in ('public', 'anon', 'authenticated', 'service_role'):
        want = 'true' if role == 'authenticated' else 'false'
        rows.append(f"    ('getter execute {role}', has_function_privilege({lit(role)}, pg_catalog.to_regprocedure({lit(SIG)}), 'EXECUTE') = {want})")
    return rows


POST_ROWS = grant_rows(POST_PIN) + [
    "    ('settings tables no API privilege', NOT has_table_privilege('anon', 'public.org_ai_settings', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')"
    " AND NOT has_table_privilege('authenticated', 'public.org_ai_settings', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')"
    " AND NOT has_table_privilege('authenticated', 'public.org_ai_settings_audit', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE'))",
]

POST = f"""DO $post4276t4$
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
$post4276t4$;
"""


def migration(getter=None):
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ new: the switch, read side\n'
            + '-- Signed-in callers only; the caller check is inside (an active admin of that brokerage)\n'
            + (getter or GETTER) + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

# line 1 ends with the marker the lost-answer read searches for (BACKLOG-4276 release list; the gen4a.py shape)
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_t4.py; do not hand-edit) marker: pre4276t4\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row and the getter are present).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_PRE = f"""DO $pre4276t4rb$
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
$pre4276t4rb$;
"""

RB_DROP = "DROP FUNCTION public.get_org_ai_team_tools(uuid);   /*RB:drop*/\n"
RB_POST = f"""DO $post4276t4rb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    ('getter gone', pg_catalog.to_regprocedure('{SIG}') IS NULL),
    ('setter unchanged', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.set_org_ai_team_tools(uuid,boolean)')) IS NOT DISTINCT FROM '{DEP_PINS['public.set_org_ai_team_tools(uuid,boolean)']}'),
    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;
  END IF;
END
$post4276t4rb$;
"""
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen_t4.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: drops get_org_ai_team_tools and deletes the ledger row. The switch rows and the audit\n"
            "-- rows are untouched (they belong to 20261220150000).\n"
            f"-- ORDER: run this BEFORE rollback-{PREV}.sql (that rollback refuses while {V} is in the ledger).\n"
            "-- Pre-check: the getter is the one this migration wrote; no later version in the ledger. Else nothing changes.\n"
            "-- Deploy order: first a portal that no longer calls the getter (the settings card fails closed to hidden).\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n' + RB_DROP
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)

# ------------------------------------------------------------------------------------------------ the harness
import harness_t4 as H  # noqa: E402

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
    g = _getter_in(mig)
    if g != GETTER or md5(prosrc(g)) != POST_PIN:
        bad.append('getter: the statement in the migration is not the generated one')
    # the member check is the setter's, byte for byte, and the setter in 20261220150000 still has it
    if g.count(ADMIN_BLOCK) != 1 or rd(M_T1).count(ADMIN_BLOCK) != 1:
        bad.append('getter: the member check is not the setter\'s block byte for byte')
    # the guards run in the setter's order, before anything is read
    try:
        order = [g.index(GUARD_SIGNED_IN), g.index(GUARD_SUPPORT), g.index("  IF p_org IS NULL THEN\n"), g.index(ADMIN_BLOCK),
                 g.index('/*GET:row*/'), g.index(GET_PLAN)]
        if order != sorted(order):
            bad.append('getter: the refusals do not all run before the switch row and the plan are read')
    except ValueError as e:
        bad.append(f'getter: a guard is missing ({e})')
    if 'SECURITY DEFINER SET search_path = \'\'' not in g or 'STABLE' not in g.split('\n')[1]:
        bad.append('getter: not SECURITY DEFINER with an empty search_path')
    grants = [l for l in g.split('\n') if l.startswith('REVOKE ') or l.startswith('GRANT ')]
    if grants != ["REVOKE ALL ON FUNCTION public.get_org_ai_team_tools(uuid) FROM PUBLIC, anon, authenticated, service_role;",
                  "GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated;"]:
        bad.append('getter: grants are not REVOKE ALL from every API role, then EXECUTE to authenticated only')
    if len([l for l in mig.split('\n') if l.startswith('GRANT ')]) != 1:
        bad.append('migration: a GRANT other than the getter\'s')
    for word in ('INSERT ', 'UPDATE ', 'DELETE ', 'ALTER TABLE', 'DROP '):
        if word in g:
            bad.append(f'getter: writes ({word.strip()})')
    # a refusal answers ok and error only
    for line in g.split('\n'):
        if "'ok', false" in line and not re.fullmatch(r"\s*RETURN jsonb_build_object\('ok', false, 'error', '[a-z_]+'\);\s*(/\*[A-Z:_a-z]+\*/)?", line):
            bad.append(f'getter: a refusal answers more than ok and error: {line.strip()[:80]}')
    if g.count("'ok', false") != 4:
        bad.append(f"getter: {g.count(chr(39) + 'ok' + chr(39) + ', false')} refusals, expected 4 (signed in, support, input, member)")
    if RB_DROP not in rb or rb.index('$pre4276t4rb$;') > rb.index(RB_DROP):
        bad.append('rollback: the drop does not come after the pre-check')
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
                bad.append(f'{p} differs from what gen_t4.py writes')
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        print(f'get_org_ai_team_tools    post {POST_PIN}')
        for sig, v in DEP_PINS.items():
            print(f'{sig:46} dep {v}')
        print(f'migration file md5 {MIG_MD5}')
        return 0
    if cmd == 'footprint':
        print(H.footprint(sys.modules[__name__]))
        return 0
    if cmd == 'judge' and len(argv) == 3:
        probs = H.judge(open(argv[2], encoding='utf-8').read(), sys.modules[__name__])
        print('\n'.join(probs) if probs else 'T4 controls: OK (clean all PASS; every mutation unit red on its checks)')
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__])
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
