#!/usr/bin/env python3
"""BACKLOG-4272 (K1): the harness of migration 20261203100000 (message layout, M1). SCAFFOLD: every stage file has its
real guard, its bounds, its cut checks, its rolled-back call shape and its final RAISE; each unit of work is a
placeholder until its stage is built. The migration, its apply and rollback files and the post-check are not written
yet. The stage machinery is ../backlog-4271-common/stagekit.py (shared with the other step-1 folders); this file holds
the folder's configuration, texts and entry points. Writes:

  harness-m1-<stage>.sql         one call per stage (fixtures, structure, controls-1..6, mutants-1..6)
  races/races-e-a.sql, -b.sql, -pre.sql   the race pair R8e: session 1 (COMMITS), session 2, the precondition (kit K-I);
                                 races/races-e-m-*.sql the same for its twin
  races/race-setup.sql, race-teardown.sql, fp-db.sql   the files the lane's holder sends around the pairs (races.py)
  catalog-facts.json             the planned ids, the stage of each, the estimates, md5s of every generated file
  README.md                      the stage table (class, budget, locks) and the call classes, from the same data

  python3 gen.py              write the files
  python3 gen.py check        regenerate in memory; exit 1 if a written file differs, a stage rule or the partition is
                              red, or a call class differs from the README's
  python3 gen.py selftest     mutate the generated texts and the stage data; each mutation must turn a check red; then
                              the reporter and the verdict on canned outputs
  python3 gen.py selftest --control-green-ok   the selftest's own control: it must exit 1
  python3 gen.py report <out> <mode>          one call's output: last line OK / CUT / NOT OK (exit 0 / 2 / 1)
  python3 gen.py verdict <out>...             several outputs: every stage of each family given is present once
  python3 gen.py pair <stage> <s1 out> <s2 out> one race pair, session 1 first: OK / NO RESULT / NOT OK (exit 0 / 4 / 1)
  python3 gen.py pre <out> <stage> <setup out>  the pair precondition against the setup's fingerprint (exit 0 / 1)
  python3 gen.py r0 <out> <r0|r0m|r0m2>        the rehearsal call: OK (r0) / CAUGHT (r0m, r0m2), else NOT OK or MISSED (exit 0 / 1)
  python3 gen.py fpdb <before out> <after out>  two FP-db answers: EQUAL character for character, else each differing table (exit 0 / 1)
"""
import importlib.util as _ilu
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4271-m1'
VERSION = '20261203100000'


def _load(name, path):
    spec = _ilu.spec_from_file_location(name, path)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load('model4271m1', os.path.join(HERE, 'model.py'))
K = _load('stagekit4271m1', os.path.join(HERE, '..', 'backlog-4271-common', 'stagekit.py'))
call_shape = K.call_shape
UNIT_BODY = open(os.path.join(HERE, 'lib', 'unit-placeholder.sql'), encoding='utf-8').read()

WHAT = {
    'fixtures': 'the fixture alone (owner A: deals D, E, messages M1 on D, M2 on D and E, M3 on E, blobs bS and b1, SUBSTITUTE file rows; foreign owner F).',
    'structure': 'the post-check and the catalogue facts of the applied M1 (reads only).',
    'controls-1': 'R1 turn-off, R2 daily purge (the per-deal body, as the job calls it), R2b (messages with one and two links, new-writer rows).',
    'controls-2': 'R3 delete for good, R4 account deletion (owner A deleted).',
    'controls-3': 'R5 table half, R6/R6b/R6c erase, R7 sweep and its negatives.',
    'controls-4': 'R9 tombstone, C-I1 orphan half, C-I2, C-I2b, C-I5, C-T1, the retired tables refuse writes.',
    'controls-5': 'conversion on the pre-M1 layout: C-C1..C-C3, C-D2, M0 and C-T1\'s catalogue half (M1 applied in the fixture, rolled back by the rollback part).',
    'controls-6': 'second send of the apply file (23505), rollback then re-apply.',
    'controls-7': 'C-C4 round trip, C-C5 live mismatch and C-C6 removed-copy divergence (M1 applied inside the units; not written).',
    'races-a': "session 1 of R8e (COMMITS): E's link to M through the real upsert, M held until session 2 is seen blocked on it.",
    'races-b': "session 2 of R8e: the tombstone of D's link while session 1 holds M; M must stay intact (declared outcome).",
    'races-m-a': "session 1 of the R8e twin (COMMITS; nothing changed in it): the same upsert on copy t.",
    'races-m-b': "session 2 of the R8e twin: the double mutant installed here only, then the tombstone; M scrubbed = CAUGHT.",
}
README_PARTS = {
    'title': f'BACKLOG-4272 (K1): harness of migration {VERSION} (message layout, M1)',
    'header_id': 'BACKLOG-4272 M1',
    'not_yet': 'The production post-check is not written yet. `dryrun-eligible-rows.sql` (the fragment of kind eligible) is composed\n'
               'by the runner in front of controls-3 only, on the dry-run database; it is never sent alone.',
    'jest': 'broker-portal/__tests__/migrations/message-layout-4271.test.ts',
    'fixture_users': 'Fixture users (invented, created and deleted inside each rolled-back call): `fx4271-owner`, `fx4271-foreign`, and in\ncontrols-2 `fx4271-deleted`.',
}
MG = _load('migration4271m1', os.path.join(HERE, 'migration.py'))
ST = _load('static4271m1', os.path.join(HERE, 'static.py'))
# grantees of every function the migration creates (GR1); internal functions: none
GRANTS = getattr(MG, 'GRANTS', {})


def static_results(mig=None, grants=None):
    return ST.run(call_shape, MG.MIG if mig is None else mig, GRANTS if grants is None else grants)


# C6: the static ids' implementing checks and whether the migration file exists
STATIC_CHECKS = {k: True for k in static_results()}
MIGRATION_EXISTS = any(f.startswith(VERSION + '_') for f in os.listdir(os.path.join(REPO, 'supabase', 'migrations')))
# D3: the body of each database-wide function that M1 will deploy. Today: its current last definition (M1's own claim
# body does not exist yet); the build replaces this with the body M1 generates.
DBWIDE_BODIES = {'cloud_blob_erase_claim': MG.CLAIM_BODY}
# the fixture and the real unit bodies (fixture.py); stages without them stay scaffolds
FX = _load('fixture4271m1', os.path.join(HERE, 'fixture.py'))
for _k in ('FIXTURE_PRODUCERS', 'DIRECT_TABLES', 'FIXTURE_COPIES', 'FIXTURE_TABLES', 'FIXTURE_BODY', 'REQUIRES_LEDGER', 'EXCLUDES_LEDGER',
           'FRAGMENTS', 'ROLLBACK_SQL'):
    setattr(M, _k, getattr(FX, _k))
# the README's fixture section: users, producers, direct tables, unit SUBSTITUTEs and the rows left out (fixture.py)
README_PARTS['fixture_users'] = '\n'.join(
    ['Fixture users (invented, created and deleted inside each rolled-back call): `fx4271-owner` (A) and `fx4271-foreign` (F);',
     'C-I2b adds three new accounts (`fx4271-new-*`); R4 deletes A.', '',
     '### Fixture (fixtures, controls-1..4): producers, direct tables, SUBSTITUTEs', '',
     'Real producers (the kit asserts each body md5 before the fixture runs; derived from the frozen migrations, `check` red '
     'when a pin differs):', '']
    + [f'- `{k}` `{v}`' for k, v in sorted(FX.FIXTURE_PRODUCERS_M1.items())]
    + ['', 'Phase-A stages (' + ', '.join(f'`{s}`' for s in FX.PHASE_A) + '): the layout before 20261203100000 '
       '(EXCLUDES_LEDGER 20261203100000 and 20261203110000); their fixture asserts the pre-M1 producers:', '']
    + [f'- `{k}` `{v}`' for k, v in sorted(FX.FIXTURE_PRODUCERS_PRE_M1.items())]
    + ['', 'Tables the fixture writes directly (DIRECT_TABLES), each with its reason:', '']
    + [f'- `{k}`: {v}' for k, v in sorted(FX.DIRECT_TABLES.items())]
    + ['', 'Direct writes inside units (the kit reads only the fixture for F5), each a SUBSTITUTE or a negative control\'s '
           'violating state, with whether the product can reach that state:', '']
    + [f'- `{t}`: {what}: {cls} (units: {", ".join(us)})' for t, rows in sorted(FX.UNIT_DIRECT_WRITES.items()) for what, cls, us in rows]
    + ['', 'Rows left out, with the reason:', '']
    + [f'- {k}: {v}' for k, v in FX.LEFT_OUT.items()]
    + ['', '### Mutants ruled (recorded, not counted as caught)', '']
    + [f'- `{k}`: {st}: {why}' for k, (st, why) in M.MUTANT_RULINGS.items()]
    + ['', '### Races (plan h.5; m1-sr-review.md "K1 at 662c5646c" 1)', '',
       '- `R8e_tombstone_vs_upsert_other_link` (stages `races-e`, twin `races-e-m`): a two-session pair whose session 1 COMMITS, on the '
       'dry-run database only, each pair on its own copy of the race rows (race-setup.sql, race-teardown.sql). Declared outcomes '
       '(RACE_PAIRS): plain PASS, twin CAUGHT; the plain pair counts only with its twin CAUGHT in the same window.']
    + [f'- `{k}`: {st}: {why}' for k, (st, why) in M.RACE_RULINGS.items()]
    + ['', '### Departures from plan h.1 (ruled acceptable)', '',
       '- R2 calls `_cloud_todo_purge_deal` as the daily job does (postgres, claim role service_role), not `_cloud_todo_purge()`: M1 '
       'replaces only the per-deal body; the restorable_until selection is 20261118110000\'s, unchanged by M1. R3 reaches the same body '
       'through `cloud_purge_deal_now`.',
       '- C-I2 runs as the stage role: no API role has UPDATE on cloud_autosave_settings, so the plan\'s "as the owner" refusal is '
       'replaced by "no grant, and the trigger refuses every role".',
       '- The conversion (converted rows, link id = message id) and M0 are covered only by the dry-run-only stages of phase A '
       '(controls-5, M1 applied inside the call), not by these hosted-bound stages.'])
import re as _re
import json as _json
import hashlib as _hl
_md5 = lambda t: _hl.md5(t.encode('utf-8')).hexdigest()
# (table, constraint, referenced table, delete action letter) of each cross-table key, read from the migration's FKS
_DEL = {'CASCADE': 'c', 'SET NULL': 'n', 'RESTRICT': 'r', 'NO ACTION': 'a'}
_fk_rows = ', '.join("('{}', '{}', '{}', '{}')".format(
    t, c, (_re.search(r'REFERENCES ([\w.]+)\(', d).group(1) if '.' in _re.search(r'REFERENCES ([\w.]+)\(', d).group(1) else 'public.' + _re.search(r'REFERENCES ([\w.]+)\(', d).group(1)),
    _DEL[_re.search(r'ON DELETE (CASCADE|SET NULL|RESTRICT|NO ACTION)', d).group(1)]) for t, c, d in MG.FKS)
_readers = ', '.join("'" + x + "'" for x in MG.READERS_SPELLED)
STRUCTURE_UNITS = {
    # mutant for this control: any post-check fact broken (e.g. SELECT revoked from mcp_reader) -> ERROR POST-CHECK FAILED
    'ST1_postcheck_passes': "      EXECUTE $stpc$" + MG.POSTCHECK.rstrip() + "$stpc$;\n      res := pg_temp.pass(true, 'the migration post-check passed');\n",
    # mutant: another function naming a retired table -> FAIL with the list
    'ST2_retired_tables_named_by_the_three_readers_only': (
        "      res := pg_temp.pass((SELECT coalesce(array_agg(x.sig || ' ' || x.m ORDER BY x.sig COLLATE \"C\"), '{}')\n"
        "                             FROM (SELECT p.proname || '(' || pg_catalog.oidvectortypes(p.proargtypes) || ')' AS sig, md5(p.prosrc) AS m\n"
        "                                     FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace\n"
        "                                      AND (strpos(p.prosrc, 'cloud_deal_messages') > 0 OR strpos(p.prosrc, 'cloud_deal_files') > 0)) x)\n"
        f"                          = ARRAY[{_readers}], 'functions naming the retired tables are the three readers');\n"),
    # mutant: one cross-table key dropped or not validated -> FAIL naming it
    'ST3_cross_table_keys_present_and_validated': (
        "      res := pg_temp.pass(NOT EXISTS (SELECT 1 FROM (VALUES " + _fk_rows + ") w(t, c, r, a)\n"
        "                                      WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.' || w.t)\n"
        "                                                          AND k.conname = w.c AND k.contype = 'f' AND k.convalidated AND k.confrelid = pg_catalog.to_regclass(w.r) AND k.confdeltype = w.a::\"char\")),\n"
        "                          'missing or not validated: ' || coalesce((SELECT string_agg(w.c, ', ') FROM (VALUES " + _fk_rows + ") w(t, c, r, a)\n"
        "                                      WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.' || w.t)\n"
        "                                                          AND k.conname = w.c AND k.contype = 'f' AND k.convalidated AND k.confrelid = pg_catalog.to_regclass(w.r) AND k.confdeltype = w.a::\"char\")), 'none'));\n"),
}
# the window-D1 mutant units and the negative control (mutants.py), each built from its control's own unit text
MU = _load('mutants4271m1', os.path.join(HERE, 'mutants.py'))
# the race pair R8e and its twin (races.py; kit K-I): RACE_PAIRS, session 2's units and fixtures, the twin's mutant bodies
RC = _load('races4271m1', os.path.join(HERE, 'races.py'))
_M1_TEXT = open(os.path.join(REPO, 'supabase', 'migrations', FX.M1_FILE), encoding='utf-8').read()
RACE_UNITS, RACE_BODIES, RACE_MUTANT_MD5 = RC.build(MU, MG, _M1_TEXT, FX.sql_comment)
M.RACE_PAIRS = RC.race_pairs()
M.FIXTURE_BODY = {**M.FIXTURE_BODY, **{st: RC.s2_fixture(c) for c, st in RC.COPIES.items()}}
M.REQUIRES_LEDGER = {**M.REQUIRES_LEDGER, **{st: ['20261203100000'] for st in RC.COPIES.values()}}
M.EXCLUDES_LEDGER = {**M.EXCLUDES_LEDGER, **{st: ['20261203110000'] for st in RC.COPIES.values()}}
FX.UNIT_BODIES.update(RACE_UNITS)
# the twin's install statement is not a write of its unit (as for every mutant unit); its control is the plain race
MU.CONTROL_OF['R8em2_tombstone_and_orphan_locks_dropped'] = 'R8e_tombstone_vs_upsert_other_link'
MUT_UNITS, MUT_BODIES = MU.build(FX, MG, K, STRUCTURE_UNITS, open(os.path.join(REPO, 'supabase', 'migrations', FX.M1_FILE), encoding='utf-8').read(),
                                 dbwide=set(M.DBWIDE_CALLS))
# the rollback part's catalogue fingerprint (FP0): every function M1 writes and its four tables (unless the model names them)
if not getattr(M, 'FINGERPRINT_OBJECTS', None):
    M.FINGERPRINT_OBJECTS = ([f"function:{MG.SIGS[fn] if MG.SIGS[fn].startswith('public.') else 'public.' + MG.SIGS[fn]}" for fn in sorted(MG.SIGS)]
                             + [f'table:public.{t}' for t in MG.NEW_TABLES])
# phase A after controls-5 (mutants.build_phase_a): slot units of controls-6 (RBRA), controls-7 and mutants-5, and the
# declared mutant copies; RBRA reads the catalogue with the kit's own FP0 expression (the same text as the rollback part's)
import types as _types
M.UCOPY_MUTANTS = dict(MU.UCOPY_MUTANTS)
# K-J (item 3): the rehearsal call R0's slot sources: the folder's race setup, teardown and plain session 1, whole and
# md5-pinned (SLOT_SOURCES: the whole file; FIXTURE_COPIES: the anchored text = the file without its trailing newline);
# session 1 without its wait as a declared EDIT copy; R0m's two teardown copies as declared MUTANT copies. Every pin is
# typed here: a changed source turns check red until the pin is re-taken (generation then needs a second pass).
R0_SOURCES = {'race_setup': ('races/race-setup.sql', '-- race-setup.sql (generated', "SELECT 'RACE_SETUP_FP t ' || current_setting('fx.fp_t');",
                             'ff41c830c95484fc2a7a086ec2acd63e', 'eb51c059d32ffe1ecfe500bb631c66a8'),
              'race_teardown': ('races/race-teardown.sql', '-- race-teardown.sql (generated', "SELECT current_setting('fx.td');",
                                '9aea78ff36e5d45c5617db9cf291e782', 'f0011227916b1ac0dbfbe95f23e0cd50'),
              'race_s1_plain': ('races/races-e-a.sql', '-- races-e-a.sql (generated', "SELECT current_setting('fx.race_seen');",
                                '7689da491cdb7093aa79ead2fb55646c', 'b7a9b6641150c9bcf5c012ad80a041f7')}
R0_COPY_MD5 = {'race_s1_plain_nowait': '75cb4e0c27c3fac1fa1301c560845260', 'race_teardown_m_order': 'e4b829e185b3fed0b6a83f0d92c4479a', 'race_teardown_m_order_unchecked': 'b69e0a1155a23831cfa5754063e5ceb4'}
M.SLOT_SOURCES = {f: whole for f, _a, _b, whole, _an in R0_SOURCES.values()}
M.FIXTURE_COPIES = {**M.FIXTURE_COPIES, **{n: (f, a, b, an, {}) for n, (f, a, b, _w, an) in R0_SOURCES.items()}}
_rd = lambda f: open(os.path.join(HERE, f), encoding='utf-8').read() if os.path.exists(os.path.join(HERE, f)) else ''
_r0e, _r0m = RC.r0_copies(_rd('races/race-teardown.sql'), _rd('races/races-e-a.sql'))
M.UCOPY_EDITS = {n: (src, ed, R0_COPY_MD5[n]) for n, (src, ed) in _r0e.items()}
M.UCOPY_MUTANTS.update({n: (src, ed, R0_COPY_MD5[n]) for n, (src, ed) in _r0m.items()})
PHASE_A_UNITS = MU.build_phase_a(FX, K, K.Kit.fp0_sql(_types.SimpleNamespace(fingerprint_objects=list(M.FINGERPRINT_OBJECTS))))
FX.UNIT_BODIES.update(PHASE_A_UNITS)
UNIT_BODY = {**FX.UNIT_BODIES, **STRUCTURE_UNITS, **MUT_UNITS, None: UNIT_BODY}
KIT = K.Kit(here=HERE, rel=REL, version=VERSION, label='harness-m1', tag='4271m1', result_marker='M4271_RESULT',
            file_prefix='harness-m1-', model=M, unit_body=UNIT_BODY, what=WHAT, readme_parts=README_PARTS,
            static_checks=STATIC_CHECKS, migration_exists=MIGRATION_EXISTS, dbwide_bodies=DBWIDE_BODIES,
            extra_classes={f'apply-{VERSION}.sql': 'commits', f'rollback-{VERSION}.sql': 'commits', 'dryrun-eligible-rows.sql': 'fragment'},
            generated_bodies=[*MG.NEW.values(), *(MG.OLD[fn][2] for fn in MG.OLD),
                              *(MG.fn_body(MG.SCOPE, fn) for fn in MG.HELPER_SIGS), *MUT_BODIES, *RACE_BODIES])
HARNESSES, OUTS = KIT.HARNESSES, KIT.outs()
OUTS.update(MG.OUTS)
# the holder's files around the pairs (window D2): written here, classes below, not stages of the kit
RACE_FILES = {'races/race-setup.sql': RC.setup_text(KIT, FX), 'races/race-teardown.sql': RC.teardown_text(KIT), 'races/fp-db.sql': RC.fpdb_text(KIT)}
# R0 / R0m / R0m2 (rolled back, before window D2): written from the pinned copies; a copy that cannot be built (its source or
# pin changed) leaves the file out, and check is red until the pin is re-taken
for _f, (_mode, _td, _det) in RC.R0_FILES.items():
    try:
        RACE_FILES[_f] = RC.r0_text(KIT, _f, _mode, _td)
    except (ValueError, OSError) as _e:
        R0_BUILD_PROBLEMS = globals().get('R0_BUILD_PROBLEMS', []) + [f'r0: {_f} not written: {_e}']
OUTS.update({f'{REL}/{k}': v for k, v in RACE_FILES.items()})
# the README's race table gains the three holder files (the kit's table lists the pair files only)
_rt = OUTS[f'{REL}/README.md']
_last = max(_rt.rfind(f'| `{f}` |') for f in HARNESSES if f.startswith('races/'))
_eol = _rt.index('\n', _last) + 1
OUTS[f'{REL}/README.md'] = _rt[:_eol] + (
    "| `races/race-setup.sql` | commits | the race setup (window D2, the lane's holder): one test owner, two disjoint copies; prints RACE_SETUP_FP per copy |\n"
    "| `races/race-teardown.sql` | commits | the race teardown (window D2, the lane's holder): removes what the setup made; asserts nothing of it remains |\n"
    "| `races/fp-db.sql` | rolled_back | the database fingerprint before the setup and after the teardown: reads only; ends in its RAISE |\n"
    "| `races/r0-rehearsal.sql` | rolled_back | R0, before window D2 on the pre-M1 layout: apply copy, setup, session 1 without its wait, teardown, rollback copy; counts compared; ends in its RAISE |\n"
    "| `races/r0m-rehearsal-teardown-order.sql` | rolled_back | R0m: R0 with the teardown's backstop removed and its old order (members first); its own remainder check must name public.billing_change_log |\n"
    "| `races/r0m2-rehearsal-teardown-order-unchecked.sql` | rolled_back | R0m2: R0m with the teardown's remainder check neutered; R0's count comparison must name public.billing_change_log |\n") + _rt[_eol:]
# the README brought to the final state (run K1-m): the status paragraph replaces the kit's scaffold paragraph (the stage files
# keep their kit header line, so their sent bytes stay the measured ones), and the results sections go before "## The runner"
README_STATUS = "**Status: built and run.** Every stage's units are real; the stage files keep the kit's `-- SCAFFOLD` header line, unchanged\nso that each file's bytes stay the ones sent and measured. The production post-check of 20261203100000 is generated in\n`../backlog-4263-prod/` (`postcheck-20261203100000.sql`, `postcheck-final-m1.sql`). `dryrun-eligible-rows.sql` (the fragment of\nkind eligible) is composed by the runner in front of controls-3 only, on the dry-run database; it is never sent alone."
README_RESULTS = "## What ran where (the dry-run database; every answer recorded in `model.py`)\n\n| When (UTC) | Database state | What was sent | Answer |\n|---|---|---|---|\n| 2026-12-03 20:17 | pre-M1 | M1 applied and committed (apply file 9851b545), its post-check and a final read | committed |\n| 2026-12-03 22:48-23:16 | M1 committed | phase B: hosted-bound stages fixtures, structure, controls-1..4, each with one hand mutant (R2m, R4m, R6bm, R9m, fixture and structure mutants) | each stage OK; each hand mutant NOT OK naming its unit |\n| 2026-12-04 05:55-06:47 | M1 committed | window D1: fixtures and controls-1..4 re-sent; controls-3 composed with `dryrun-eligible-rows.sql` (foreign owner's rows present) and its hand mutant (one DELETE of the foreign owner's messages); mutants-1, -2, -3, -4, -6 | stages OK; the composed hand mutant NOT OK naming the touched tables; the five mutant stages OK |\n| 2026-12-04 08:37 | M1 committed | M1 rolled back (rollback, first text), its second send | rolled back; the second send raised 42P01 in its pre-check |\n| 2026-12-04 09:55 | pre-M1 | rollback pre-check fix (rollback fddf64c3) probed by a rolled-back second send | refused as designed (HTTP 400) |\n| 2026-12-04 09:57-14:14 | pre-M1 (M1 applied inside each call) | phase A: controls-5, controls-6 (with its hand mutant on the second apply), controls-7, mutants-5, mutants-7 | each OK; the controls-6 hand mutant NOT OK naming SEND2 |\n| 2026-12-05 02:11-03:42 | pre-M1 | R0 rehearsal (apply, race setup, session 1 without its wait, race teardown, rollback, all rolled back); hand mutants R0m, R0m2; T0 trigger list | R0 OK over 170 tables (174 with M1); R0m and R0m2 CAUGHT; T0 see below |\n| 2026-12-05 05:11-05:15 | pre-M1, M1 committed inside the window, pre-M1 again | window D2: FP-pre; apply and its second send; canary controls-3; FP-db twice; race setup; twin and plain pairs with their preconditions; teardown; FP-db; rollback and its second send; FP-pre | every call as required on its first send (below) |\n\nWindow D2 answers: FP-pre byte-equal to the reference at both ends; apply committed, second send 23505 on\n`schema_migrations_pkey`; canary `OK controls-3: units=11 problems=0`; FP-db 174 tables, EQUAL before the setup, a minute later,\nand after the teardown; twin pair `OK races-e-m` (session 2 CAUGHT); plain pair `OK races-e` (session 2 PASS); teardown\n`RACE_TEARDOWN removed owners 1 organizations 1 log_backstop 0 remaining 0`; rollback committed, second send P0001 containing\n`cloud_message_files absent (20261203100000 is not applied)`. Session 1 of both pairs printed `tuple_lock_on=cloud_messages`; the\npair reporter compares the relation name after its last dot.\n\n## Coverage per race\n\n- R8e (tombstone against an upsert of another link): run as a committing two-session pair on the dry-run database, with its twin\n  (both session-2 locks dropped): twin CAUGHT, plain PASS, in the same window.\n- R8a (relink upsert against the erase claim): first order structural (pinned by the claim body md5), R6m equivalent; second order\n  not run.\n- R8b (upsert against purge of the deal) and R8c (upsert against turn-off): structural; their mutants R8bm and R8cm equivalent.\n- R8d (two upserts in opposite order): not run.\n\n## Recorded gaps\n\n- C-C1 has no mutant of its own.\n- M0's purge half, C-T1c and RBRA have no mutant.\n\n## The dry-run database's live triggers (T0, read 2026-12-05 on the pre-M1 layout)\n\nNo trigger is enabled ALWAYS or REPLICA, and no trigger function on the delete closure of organizations, auth.users and\npublic.users calls out of the database. Against the triggers these migrations create: `public.users.update_users_updated_at` is\npresent and created by none of them; `auth.users.on_auth_user_created`, `auth.users.on_auth_user_created_link_invitations`,\n`public.organization_members.org_members_track_deactivation` and `public.users.users_keep_onboarding_completed` are absent; M1's\nthree triggers were absent because M1 was not applied at that read.\n"
_rt = OUTS[f'{REL}/README.md']
_a = _rt.index('**SCAFFOLD.**')
_b = _rt.index('\n\n', _a)
_rt = _rt[:_a] + README_STATUS + _rt[_b:]
_r = _rt.index('## The runner\n')
OUTS[f'{REL}/README.md'] = _rt[:_r] + README_RESULTS + '\n' + _rt[_r:]
# K4 (BACKLOG-4272, C-D1b): the desktop recorded pass (desktop.py). Its stage files go under desktop-pass/, generated from the
# desktop's own requests (desktop-pass/script.json, written by the jest suite in capture mode); not stages of the kit
DP = _load('desktop4271m1', os.path.join(HERE, 'desktop.py'))
DESKTOP_FILES = DP.build(KIT, FX, HERE)
OUTS.update({f'{REL}/{k}': v for k, v in DESKTOP_FILES.items()})
_rt = OUTS[f'{REL}/README.md']
_r = _rt.index('## The runner\n')
OUTS[f'{REL}/README.md'] = _rt[:_r] + DP.README + '\n' + _rt[_r:]
# the classes of every file in races/ (the portal call-shape test reads this dict; the README's race table must agree)
RACE_FILE_CLASSES = {'races/races-e-a.sql': 'commits', 'races/races-e-b.sql': 'rolled_back', 'races/races-e-pre.sql': 'rolled_back', 'races/races-e-m-a.sql': 'commits', 'races/races-e-m-b.sql': 'rolled_back', 'races/races-e-m-pre.sql': 'rolled_back', 'races/race-setup.sql': 'commits', 'races/race-teardown.sql': 'commits', 'races/fp-db.sql': 'rolled_back', 'races/r0-rehearsal.sql': 'rolled_back', 'races/r0m-rehearsal-teardown-order.sql': 'rolled_back', 'races/r0m2-rehearsal-teardown-order-unchecked.sql': 'rolled_back'}


def race_file_problems(files=None, classes=None):
    """the races/ files: each declared in RACE_FILE_CLASSES with the class the kit gives it (setup and teardown commit; FP-db
    reads), with its class's call shape (call_shape), its dry-run guard, and listed in the README's race table"""
    files = {**{k: v for k, v in HARNESSES.items() if k.startswith('races/')}, **RACE_FILES} if files is None else files
    classes = RACE_FILE_CLASSES if classes is None else classes
    p = []
    kit_cls = {f: {'commit': 'commits'}.get(KIT.file_kind(f), 'rolled_back') for f in HARNESSES if f.startswith('races/')}
    want = {**kit_cls, 'races/race-setup.sql': 'commits', 'races/race-teardown.sql': 'commits', 'races/fp-db.sql': 'rolled_back', **{f: 'rolled_back' for f in RC.R0_FILES}}
    if classes != want:
        p.append(f'races: RACE_FILE_CLASSES differs from the classes of the generated files: {sorted(set(classes.items()) ^ set(want.items()))}')
    if sorted(files) != sorted(classes):
        p.append(f'races: files {sorted(set(files) ^ set(classes))} are not exactly the declared ones')
    for f, t in sorted(files.items()):
        k = classes.get(f)
        if k:
            p += [f'races: {f} ({k}): {x}' for x in call_shape.KINDS[k](t)]
        if K.UCOPY_RE.sub(' ', t).count(KIT.guard(True)) != 1:   # a slot's copy carries its own source's guard
            p.append(f'races: {f} without the dry-run guard (refuse the hosted test database, require the dry-run marker)')
    rd = OUTS[f'{REL}/README.md']
    rows = dict(_re.findall(r'^\| `(races/[\w.-]+\.sql)` \| (rolled_back|commits) \|', rd, _re.M))
    if rows != classes:
        p.append(f'races: the README race table differs: {sorted(set(rows.items()) ^ set(classes.items()))}')
    return p



HOLDER_COMMIT_FILES = ('races/race-setup.sql', 'races/race-teardown.sql')


def holder_file_problems(files=None):
    """m1-sr-review.md "K1 at 7be4bc974" 5: the committing setup and teardown get a session-1 file's static guards: the
    dry-run-database refusal as the first statement, exactly once; lock_timeout 3s before it; statement_timeout set by
    exactly the two top-level SET LOCALs (3 s for the guard, 25 s after) and bounding every statement; declared by name as
    committing (RACE_FILE_CLASSES); no DDL outside the kit's helpers region (pg_temp only); and a refusal on a second run
    (/*RACE:rerun*/, a RAISE) before the first write"""
    files = {f: RACE_FILES[f] for f in HOLDER_COMMIT_FILES} if files is None else files
    p = []
    for f, t in sorted(files.items()):
        if RACE_FILE_CLASSES.get(f) != 'commits':
            p.append(f'holder: {f} is not declared by name as committing in RACE_FILE_CLASSES')
        if t.count(KIT.guard(True)) != 1 or t.count(KIT.REFUSE_HOSTED) != 1 or t.count(K.NAS_MARKER) != 1 or K.HOSTED_MD5 in t:
            p.append(f'holder: {f} without the dry-run-database refusal exactly once (refuse the hosted marker, require the dry-run marker)')
        bv = K.bound_values(t)
        if not bv or not bv[0][0].startswith(KIT.GUARD_DO) or t.count(KIT.GUARD_DO) != 1:
            p.append(f'holder: {f}: the guard is not the first statement, exactly once')
        lt = t.find("SET LOCAL lock_timeout = '3s';\n")
        if lt < 0 or lt > t.find(KIT.GUARD_DO):
            p.append(f'holder: {f}: lock_timeout 3s is not set before the guard')
        c = K.code_only(t.replace(KIT.helpers_region(), ''))
        sets = _re.findall(r"(?im)^SET\s+LOCAL\s+statement_timeout\s*=\s*'(\d+)s';$", t)
        if len(_re.findall(r'(?i)statement_timeout', c)) != 2 or sets != [str(K.GUARD_BOUND_S), str(K.STAGE_BOUND_S)] or [s for s, v in bv if v is None] \
                or [v for s, v in bv if not s.startswith(KIT.GUARD_DO) and v != K.STAGE_BOUND_S]:
            p.append(f'holder: {f}: statement_timeout must be set by the two top-level SET LOCALs ({K.GUARD_BOUND_S}s, {K.STAGE_BOUND_S}s) and bound every statement')
        if K.COMMIT_DDL.search(c):
            p.append(f'holder: {f}: DDL ({K.COMMIT_DDL.search(c).group(0)!r}) outside the kit helpers region')
        if '/*UCOPY:' in t or _re.search(r'(?i)\bmutant\s+anchor\b', t):
            p.append(f'holder: {f}: a copy slot or a mutant anchor in a committing file')
        if K.SESSION_ENDING.search(t) or K.F3_RE.search(c) or K.ADV_XACT_RE.search(c):
            p.append(f'holder: {f}: a session-ending limit, an advisory lock, dblink, HTTP or another F3 call')
        i = t.find('/*RACE:rerun*/')
        g0 = t.find(KIT.guard(True)) + len(KIT.guard(True)) if KIT.guard(True) in t else 0
        w = K.WRITE_RE.search(K.code_only(t[g0:]).replace(KIT.helpers_region(), ''))
        first_write = g0 + t[g0:].find(w.group(0)) if w else len(t)
        if t.count('/*RACE:rerun*/') != 1 or i > first_write or 'RAISE EXCEPTION' not in t[i:i + 400]:
            p.append(f'holder: {f}: no refusal on a second run (/*RACE:rerun*/ followed by its RAISE) before the first write')
    return p

def r0_problems(texts=None):
    """R0 / R0m / R0m2 (races/r0*.sql): rolled back on the pre-M1 layout; the dry-run guard first; the two bounds; exactly
    the declared slots in their order, each carrying exactly its pinned copy (kit slot sources: FIXTURE_COPIES with
    SLOT_SOURCES, UCOPY_EDITS, UCOPY_MUTANTS); around the slots only a raise_exception handler; ends in its R0_RESULT RAISE"""
    texts = {f: RACE_FILES[f] for f in RC.R0_FILES} if texts is None else texts
    p = []
    for f, t in sorted(texts.items()):
        mode, td, _det = RC.R0_FILES.get(f, (None, None, None))
        if mode is None:
            p.append(f'r0: {f} is not declared in R0_FILES')
            continue
        p += [f'r0: {f}: call shape: {x}' for x in call_shape.rolled_back(t)]
        bv = K.bound_values(t)
        if not bv or not bv[0][0].startswith(KIT.GUARD_DO) or K.UCOPY_RE.sub(' ', t).count(KIT.guard(True)) != 1 or K.HOSTED_MD5 in K.UCOPY_RE.sub(' ', t):
            p.append(f'r0: {f}: the dry-run guard is not the first statement, exactly once (outside its slots)')
        if [s for s, v in bv if v is None] or [v for s, v in bv if not s.startswith(KIT.GUARD_DO) and v != K.STAGE_BOUND_S]:
            p.append(f'r0: {f}: a statement without its bound')
        got = [(m.group(1), m.group(2)) for m in K.UCOPY_RE.finditer(t)]
        want = [x if x != 'race_teardown' else td for x in RC.R0_SLOTS]
        if [n for n, _x in got] != want:
            p.append(f'r0: {f}: slots {[n for n, _x in got]}, declared {want}')
        for n, x in got:
            try:
                pin = KIT.ucopy_text(n)
            except (ValueError, OSError) as e:
                p.append(f'r0: {f}: slot {n}: {e}')
                continue
            if x != pin:
                p.append(f'r0: {f}: the text in slot {n} differs from its pinned copy (md5 {_md5(x)}, pinned {_md5(pin)})')
        if len(_re.findall(r'/\*UCOPY:(?!end\*/)\w+\*/', t)) != len(got) or t.count('/*UCOPY:end*/') != len(got):
            p.append(f'r0: {f}: a slot marker outside the form /*UCOPY:<name>*/ EXECUTE $uc$<copy>$uc$; /*UCOPY:end*/')
        blank = K.UCOPY_RE.sub(' ', t)
        cl = [' '.join(m.group(1).split()) for m in K.UCOPY_HANDLER_CLAUSE.finditer(K.code_only(blank))]
        if cl != ['raise_exception']:
            p.append(f'r0: {f}: handlers {cl}: only the one raise_exception clause around the teardown slot')
        if K.COMMIT_DDL.search(K.code_only(blank)) or K.WRITE_RE.search(K.code_only(blank)) or K.F3_RE.search(K.code_only(blank)):
            p.append(f'r0: {f}: a write, DDL or F3 call outside its slots')
        if f"RAISE EXCEPTION '{RC.R0_MARKER} %'" not in t:
            p.append(f'r0: {f}: does not end in its {RC.R0_MARKER} RAISE')
    return p


R0_NEW_TABLES = 4   # M1's tables: cloud_messages, cloud_message_links, cloud_message_files, cloud_message_conversion_4271


def r0_report(raw, mode):
    """(lines, verdict) of one R0 call. r0: OK only with the teardown's line, C2 = C1 and C3 = C0 table by table and session 1's
    rehearsal row. A mutant call (R0_FILES) is CAUGHT when its declared detector names public.billing_change_log."""
    want = {m: (cp, det) for _f, (m, cp, det) in RC.R0_FILES.items()}
    if mode not in want:
        return [f'NOT OK {mode}: unknown mode (one of {", ".join(sorted(want))})'], 'NOT OK'
    if 'kt-sql: HTTP 200' in raw:
        return [f'NOT OK {mode}: HTTP 200: the rehearsal COMMITTED, an incident: stop'], 'NOT OK'
    prob, res = K.transport(raw, RC.R0_MARKER)
    if prob or not isinstance(res, dict) or res.get('mode') != mode:
        return [f'NOT OK {mode}: {prob or "the result is from another call"}'], 'NOT OK'
    out = [f"{k}: {res.get(k)}" for k in ('mode', 'teardown_copy', 'tables', 'tables_c1', 'c1_vs_c0', 'session1', 'teardown', 'c2_vs_c1', 'c3_vs_c0')]
    cp, det = want[mode]
    if res.get('teardown_copy') != cp:
        out.append(f'NOT OK {mode}: the teardown slot holds {res.get("teardown_copy")}, not {cp}')
        return out, 'NOT OK'
    if det is None:
        # the go conditions (m1-sr-review.md "K1 at dda7f2f63" 1a): tables compared > 0; C1 = C0 + M1's four new tables (so
        # window D2's FP-db, taken with M1 committed, lists tables + 4); session 1's rehearsal row; the teardown's line; C2 = C1
        # and C3 = C0 in every table
        nt, nt1 = res.get('tables'), res.get('tables_c1')
        counted = isinstance(nt, int) and nt > 0 and isinstance(nt1, int) and nt1 == nt + R0_NEW_TABLES
        ok = (counted and res.get('session1') == RC.S1_DONE and res.get('teardown') == RC.TD_OK and res.get('c2_vs_c1') == 'equal'
              and res.get('c3_vs_c0') == 'equal')
        if not counted:
            out.append(f'NOT OK {mode}: tables compared {nt}, C1 {nt1}: need more than 0, and C1 = C0 + {R0_NEW_TABLES} (M1\'s new tables)')
        out.append(f'OK {mode}: setup, session 1 and teardown ran; C2 = C1 and C3 = C0 in every table; tables compared {nt} (C0, C3), '
                   f'{nt1} (C1, C2) = {nt} + {R0_NEW_TABLES}' if ok else
                   f'NOT OK {mode}: see the lines above (a table that differs, the teardown raised, or session 1 did not finish)')
        return out, 'OK' if ok else 'NOT OK'
    # as declared (m1-sr-review.md "K1 at dda7f2f63" 1b, 1c): r0m: the teardown's own remainder RAISE naming the log's
    # organization_id with 1 row; r0m2: the teardown did not raise and C2 has the log at C1 + 1
    td = str(res.get('teardown', ''))
    if det == 'teardown':
        hit = td.startswith('RAISED race teardown: rows remain, nothing removed:') and '"public.billing_change_log.organization_id 1"' in td
        other = False
    else:
        m = _re.search(r'(?:^|, )public\.billing_change_log (\d+)->(\d+)(?:,|$)', str(res.get(det)))
        hit = bool(m) and int(m.group(2)) == int(m.group(1)) + 1
        other = td.startswith('RAISED')
    out.append(f'CAUGHT {mode}: {det} names public.billing_change_log as declared' if hit and not other else
               f'MISSED {mode}: {det} does not name public.billing_change_log as declared')
    return out, 'CAUGHT' if hit and not other else 'MISSED'

def rehearsal_problems(rec=None, srcs=None, files=None):
    """the recorded rehearsal sends (model REHEARSALS, REHEARSED_SOURCES): every R0 file recorded with its verdict, its
    calls.log line naming the sent md5, and the file as generated still at that md5; every rehearsed text still at the md5
    R0 ran (the window must commit those bytes, apart from session 1's declared edit)"""
    rec = dict(getattr(M, 'REHEARSALS', {}) if rec is None else rec)
    srcs = dict(getattr(M, 'REHEARSED_SOURCES', {}) if srcs is None else srcs)
    if files is None:
        files = {**{f: RACE_FILES.get(f, '') for f in RC.R0_FILES},
                 **{f: OUTS.get(f'{REL}/{f}') or open(os.path.join(HERE, f), encoding='utf-8').read() for f in srcs}}
    p = []
    for f, (mode, _cp, det) in sorted(RC.R0_FILES.items()):
        e = rec.get(f)
        if not e:
            p.append(f'rehearsal: {f} has no recorded send (REHEARSALS)')
            continue
        if e.get('verdict') != ('OK' if det is None else 'CAUGHT'):
            p.append(f"rehearsal: {f} recorded {e.get('verdict')}, needs {'OK' if det is None else 'CAUGHT'}")
        if f"\tsent {e.get('sent')}\t" not in e.get('call', '') or f"\trepo {e.get('sent')}\t" not in e.get('call', ''):
            p.append(f'rehearsal: {f}: its calls.log line does not name the recorded md5 as repo and sent')
        if _md5(files.get(f, '')) != e.get('sent'):
            p.append(f"rehearsal: {f} is now {_md5(files.get(f, ''))}, rehearsed at {e.get('sent')}: send it again and record it")
    for f, want in sorted(srcs.items()):
        if _md5(files.get(f, '')) != want:
            p.append(f'rehearsal: the rehearsed text {f} is now {_md5(files.get(f, ""))}, R0 ran it at {want}: a new rehearsal (R0, R0m, R0m2) is needed')
    for k, e in sorted(dict(getattr(M, 'T0_CALLS', {})).items()):
        if f"\tsent {e.get('sent')}\t" not in e.get('call', '') or not e.get('call', '').endswith(f'\t{k}') or not e.get('verdict'):
            p.append(f'rehearsal: T0 call {k}: its calls.log line does not name the recorded sent md5 and label, or no verdict')
    if set(srcs) != {'races/race-setup.sql', 'races/races-e-a.sql', 'races/race-teardown.sql', f'apply-{VERSION}.sql', f'rollback-{VERSION}.sql'}:
        p.append(f'rehearsal: REHEARSED_SOURCES {sorted(srcs)} is not the setup, plain session 1, teardown, apply and rollback')
    return p


D2_LABELS = ('d2-1-fp-pre', 'd2-2-apply', 'd2-3-apply-again', 'd2-4-canary', 'd2-5-fpdb', 'd2-5b-fpdb', 'd2-6-setup', 'd2-7-pre-twin',
             'd2-9-pre-plain', 'd2-11-teardown', 'd2-12-fpdb', 'd2-13-rollback', 'd2-14-rollback-again', 'd2-15-fp-pre')


def window_d2_problems(results=None, window=None, files=None):
    """window D2 as recorded (model RACE_RESULTS for the two pairs, WINDOW_D2 for every other call): each calls.log line names
    its label and its sent md5; each file of this folder named in a line still has the repo md5 the line names; both pairs
    recorded OK at their files' md5s with their lines"""
    results = dict(getattr(M, 'RACE_RESULTS', {}) if results is None else results)
    window = dict(getattr(M, 'WINDOW_D2', {}) if window is None else window)
    pre = f'Mad-4272-k1/{REL}/'
    def text(rel):
        if files is not None and rel in files:
            return files[rel]
        return OUTS.get(f'{REL}/{rel}') or (open(os.path.join(HERE, rel), encoding='utf-8').read() if os.path.exists(os.path.join(HERE, rel)) else '')
    def line_problems(name, line):
        f = line.split('\t')
        if len(f) < 7 or not f[4].startswith('sent ') or not f[3].startswith('repo ') or f[6] != name:
            return [f'window D2: {name}: not a calls.log line naming its repo md5, sent md5 and label']
        rel = f[2][len(pre):] if f[2].startswith(pre) else None
        if rel is not None and _md5(text(rel)) != f[3][5:]:
            return [f'window D2: {name}: {rel} is now {_md5(text(rel))}, sent in the window at repo {f[3][5:]}']
        return []
    p = []
    for k in D2_LABELS:
        if k not in window:
            p.append(f'window D2: {k} not recorded (WINDOW_D2)')
    for k, (line, verdict) in sorted(window.items()):
        p += line_problems(k, line)
        if not verdict:
            p.append(f'window D2: {k} without its answer')
    for st in sorted(M.RACE_PAIRS):
        e = results.get(st) or {}
        for side in ('a', 'b'):
            line = e.get(f'{side}_call', '')
            p += line_problems(f'd2-{st}-{side}', line) if line else [f'window D2: pair {st} session {side}: no calls.log line']
            if line and f"\tsent {e.get(f'{side}_md5')}\t" not in line:
                p.append(f'window D2: pair {st} session {side}: the line does not name the recorded md5')
        if e.get('verdict') != 'OK':
            p.append(f'window D2: pair {st} not recorded OK')
    return p


# R0's first send (2026-12-05, 42804): `ORDER BY 1 COLLATE "C"` collates the integer 1, not column 1. No generated text may put
# COLLATE after an integer literal (outside comments)
INT_COLLATE = _re.compile(r'(?i)(?<![\w.$"\'])\d+\s+COLLATE\b')


def collate_literal_problems(texts=None):
    texts = {k: v for k, v in OUTS.items() if k.endswith('.sql')} if texts is None else texts
    return [f'collate: {k}: COLLATE after an integer literal ({m.group(0)!r}): name the column' for k, t in sorted(texts.items())
            for m in [INT_COLLATE.search(K.code_only(t))] if m]

# K1-2: each unit writes only the tables UNIT_DIRECT_WRITES declares for it (a static scan of its body, literals included)
WRITE_TARGET = _re.compile(r'(?i)\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+((?:public|auth)\.\w+)')


class NotApplied(Exception):
    pass


def applied(name, before, after, quiet=False):
    """THE selftest helper (m2-sr-review.md "K2 stages on committed M2 at 77fc5361c" point 5): every selftest case of this
    folder builds its input through it. It refuses an input equal to the unmutated one (MUTATION NOT APPLIED, a hard
    failure) and prints MUTATION APPLIED otherwise. A case that only reads a state is a check (gen.py check), not a case."""
    if before == after:
        if not quiet:   # quiet only for the helper's own refusal case below, where the refusal is the expected answer
            print(f'FAIL MUTATION NOT APPLIED {name}: the input is unchanged')
        raise NotApplied(name)
    print(f'MUTATION APPLIED {name}')
    return after


# CM1 / CM2: comments built from values (same point 5): CM1 reads the folder's stage-text sources, CM2 the generated files
CM1_SOURCES = ('fixture.py', 'gen.py', 'mutants.py')
# an f-string whose text starts a '--' comment (at its start or after a newline) and interpolates a value after it
CM1_RE = _re.compile(r'\bf("""|\'\'\'|"|\')(?:\s*|(?:(?!\1).)*?\\n\s*)--\s(?:(?!\1).)*?\{')


def comment_source_problems(sources=None):
    """CM1: no f-string in the folder's stage-text sources builds a '--' comment from a value (sql_comment does)"""
    if sources is None:
        sources = {n: open(os.path.join(HERE, n), encoding='utf-8').read() for n in CM1_SOURCES}
    p = []
    for n, src in sources.items():
        lines = src.splitlines()
        if n == 'gen.py':   # the checks' own text quotes the pattern it looks for
            a, b = src[:src.index('\nCM1_SOURCES = ')].count('\n') + 1, src[:src.index('\ndef measured_text_problems(')].count('\n') + 1
            lines = lines[:a] + [''] * (b - a) + lines[b:]
        for i, line in enumerate(lines, 1):
            if CM1_RE.search(line):
                p.append(f'CM1: {n}:{i} builds a -- comment from a value outside sql_comment: {line.strip()[:120]}')
    return p


def comment_line_problems(h=None, comments=None):
    """CM2: every comment sql_comment made is one whole line of a generated stage file (a newline in its text would put
    the rest of it outside the comment, as SQL)"""
    h = HARNESSES if h is None else h
    comments = FX.COMMENTS if comments is None else comments
    lines = {x.strip() for t in h.values() for x in t.split('\n')}   # a unit the kit wraps (a precondition) is indented further
    return [f'CM2: the generated comment {c.strip()[:100]!r} is not one whole line of any stage file' for c in sorted(set(comments))
            if '\n' in c or c.strip() not in lines]


def comment_selftest():
    """CM1 / CM2: one red and one green case each way, every input through applied()"""
    fails = 0
    f = 'harness-m1-controls-1.sql'
    n0 = len(FX.COMMENTS)
    try:
        line = FX.sql_comment('mutant anchor: v_x := 1; its control: R1_turn_off')
        c = line.rstrip('\n')
        u = M.STAGE_UNITS['controls-1'][0]
        h = {f: applied('a generated comment written into a unit of controls-1 (in memory)', HARNESSES[f],
                        HARNESSES[f].replace(KIT.unit(u), KIT.unit(u).replace(K.UNDO_ANCHOR, line + K.UNDO_ANCHOR), 1))}
        g0 = comment_line_problems(h, [c])
        print(('ok   green: ' if not g0 else 'FAIL not green: ') + 'a sql_comment line is one whole line of the stage' + (f' -> {g0[0]}' if g0 else ''))
        fails += bool(g0)
        h2 = {f: applied('the same comment split by a newline (the rest of its text left as SQL)', h[f],
                         h[f].replace(c, c.replace(' its control:', '\n its control:', 1), 1))}
        pr = comment_line_problems(h2, [c])
        print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'a comment split by a newline' + (f' -> {pr[0][:120]}' if pr else ''))
        fails += not pr
        a0 = "IF v_ok THEN"
        a1 = applied('an anchor beginning with a newline, given to sql_comment', a0, '\n     ' + a0)
        out = FX.sql_comment(f'mutant anchor: {a1}; its control: x')
        ok = out.count('\n') == 1 and out.endswith('\n') and a0 in out
        print(('ok   green: ' if ok else 'FAIL ') + f'sql_comment keeps it one line: {out.strip()[:90]!r}')
        fails += not ok
        src = open(os.path.join(HERE, 'fixture.py'), encoding='utf-8').read()
        bad = applied('an f-string comment from a value added to fixture.py (in memory)', src,
                      src.replace('\nWHO = ', '\nX = f"      -- owner {M1_FILE}\\n"\nWHO = ', 1))
        pr = comment_source_problems({'fixture.py': bad})
        print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + 'a comment built outside sql_comment' + (f' -> {pr[0][:120]}' if pr else ''))
        fails += not pr
    except NotApplied:
        fails += 1
    finally:
        del FX.COMMENTS[n0:]
    try:
        applied('the helper refusal path', 'x', 'x', quiet=True)
        print('FAIL the selftest helper accepted an unchanged input')
        fails += 1
    except NotApplied:
        print('ok   refused: the selftest helper refuses an unchanged input (expected here)')
    return fails


def measured_text_problems(harnesses=None, resend=None):
    """each MEASURED_MS entry names the repo md5 it was taken at; the stage text must still have it, unless the stage is
    declared in RESEND_D1 (then STALE, a warning in plain check, red in check --pr)"""
    h = HARNESSES if harnesses is None else harnesses
    rs = dict(getattr(M, 'RESEND_D1', {}) if resend is None else resend)
    red, stale = [], []
    for s, e in getattr(M, 'MEASURED_MS', {}).items():
        mm = _re.search(r'\trepo ([0-9a-f]{32})\t', e[1])
        cur = _md5(h.get(f'harness-m1-{s}.sql', ''))
        if not mm:
            red.append(f'measured: {s}: no repo md5 in its calls.log line')
        elif mm.group(1) != cur and s not in rs:
            red.append(f'measured: {s} was measured at {mm.group(1)}, its text is now {cur}: re-send it, or declare it in RESEND_D1')
        elif mm.group(1) != cur:
            stale.append(f'STALE (re-send in window D1): {s} measured at {mm.group(1)}, text now {cur} ({rs[s]})')
        elif s in rs:
            red.append(f'measured: {s} is declared in RESEND_D1 but its text equals the measured text: remove the entry')
    return red, stale


def composed_run_problems(runs=None, harnesses=None, fragments=None):
    """each COMPOSED_RUNS entry: the fragment and the stage text still have the md5 they were sent at, the calls.log line
    names the sent md5 and both parts, and the hand mutant's call is recorded"""
    runs = dict(getattr(M, 'COMPOSED_RUNS', {}) if runs is None else runs)
    h = HARNESSES if harnesses is None else harnesses
    p = []
    for k, e in runs.items():
        ff, fm = e['fragment']
        ftext = (fragments or {}).get(ff) if fragments is not None else open(os.path.join(HERE, ff), encoding='utf-8').read()
        s, sm = e['stage']
        if _md5(ftext or '') != fm:
            p.append(f'composed: {k}: fragment {ff} is now {_md5(ftext or "")}, sent at {fm}: re-send it through the compose kind')
        if _md5(h.get(f'harness-m1-{s}.sql', '')) != sm:
            p.append(f'composed: {k}: stage {s} is now {_md5(h.get(f"harness-m1-{s}.sql", ""))}, sent at {sm}: re-send it through the compose kind')
        if f"sent {e['sent']}" not in e['call'] or f'fragment {fm} stage {sm}' not in e['call']:
            p.append(f'composed: {k}: its calls.log line does not name the sent md5 and both parts')
        mu = e.get('mutant') or {}
        if not mu.get('call') or f"sent {mu.get('sent')}" not in mu.get('call', '') or 'NOT OK' not in mu.get('report', ''):
            p.append(f'composed: {k}: no hand mutant recorded NOT OK through the compose kind')
    return p


def unit_write_problems(bodies=None):
    bodies = {u: b for u, b in ({**FX.UNIT_BODIES, **MUT_UNITS} if bodies is None else bodies).items() if u}
    # a mutant unit's install statement (the function body it EXECUTEs) and its anchor comment are not writes of the unit
    bodies = {u: (K.code_only(_re.sub(r'(?s)\$mut4271m1\$.*?\$mut4271m1\$', '', b)) if u in MU.CONTROL_OF else b) for u, b in bodies.items()}
    declared = {}
    for t, rows in FX.UNIT_DIRECT_WRITES.items():
        for _what, _cls, us in rows:
            for u in us:
                declared.setdefault(u, set()).add(t)
    # a mutant unit runs its control's statements: it may write what its control is declared to write
    for u, ctl in MU.CONTROL_OF.items():
        declared.setdefault(u, set()).update(declared.get(ctl, set()))
    p = []
    for u, b in sorted(bodies.items()):
        for t in sorted({m.group(1) for m in WRITE_TARGET.finditer(b)} - declared.get(u, set())):
            p.append(f'unit writes: {u} writes {t} directly, not declared for it in UNIT_DIRECT_WRITES')
    return p


# m1-sr-review.md "K1 at 7be4bc974" 1.5: mutants ruled equivalent that are not PLANNED ids (no stage runs them); each must
# be recorded in MUTANT_RULINGS
RULED_OFF_PLAN = ('R6m_cut_dropped_inside_delete', 'R8bm_messages_locked_before_deal', 'R8cm_no_settings_lock')
STAGE_NAME_RE = _re.compile(r'(?<![\w-])(?:controls|mutants|races)-[\w-]*\w')   # not a calls.log label such as k1c-controls-4-ct1m


def model_problems(src=None, rulings=None, race_rulings=None):
    """model.py: no top-level name assigned twice (read with ast: a later assignment silently replaces an earlier one);
    every RULED_OFF_PLAN mutant in MUTANT_RULINGS and not a PLANNED id; no ruling names a stage that is not in STAGES"""
    import ast as _ast
    src = open(os.path.join(HERE, 'model.py'), encoding='utf-8').read() if src is None else src
    rulings = M.MUTANT_RULINGS if rulings is None else rulings
    race_rulings = M.RACE_RULINGS if race_rulings is None else race_rulings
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
    for k in RULED_OFF_PLAN:
        if k not in rulings:
            p.append(f'model: {k} is ruled equivalent (m1-sr-review.md "K1 at 7be4bc974" 1.5) and missing from MUTANT_RULINGS')
        elif k in M.PLANNED:
            p.append(f'model: {k} is a PLANNED id; a ruled off-plan mutant has no stage')
    for d in (rulings, race_rulings):
        for k, v in d.items():
            if not isinstance(v, tuple) or len(v) != 2:
                p.append(f'model: ruling {k} is not (status, reason)')
                continue
            for s in sorted(set(STAGE_NAME_RE.findall(' '.join(v))) - set(M.STAGES)):
                p.append(f'model: ruling {k} names stage {s}, which is not in STAGES')
    return p


def fpdb_answer(raw):
    """(problem or None, {'md5', 'tail', 'fields', 'counts'}) from one FP-db answer (HTTP 400, P0001, FPDB_RESULT ... | list | FPDB_END)"""
    lines = raw.replace('\r\n', '\n').split('\n')
    if [l.strip() for l in lines if l.startswith('kt-sql: HTTP')] != ['kt-sql: HTTP 400']:
        return 'not exactly one "kt-sql: HTTP 400" line (an HTTP 200 is an incident: stop)', None
    try:
        msg = _json.loads('\n'.join(l for l in lines if not l.startswith('kt-sql: ')).strip())['message']
    except (ValueError, KeyError, TypeError):
        return 'no JSON error envelope', None
    m = _re.search(r'ERROR:  P0001: FPDB_RESULT md5 ([0-9a-f]{32}) (.*? \| FPDB_END)(?:\n|$)', msg, _re.S)
    if not m:
        return 'no complete FPDB_RESULT ... FPDB_END line (cut, or another error): ' + msg[:200].replace('\n', ' '), None
    tail = m.group(2)
    if _md5(tail) != m.group(1):
        return f'the FPDB_RESULT md5 {m.group(1)} is not the md5 of its own text ({_md5(tail)})', None
    head, lst, _end = tail.split(' | ')
    f = head.split(' ')
    fields = dict(zip(f[0::2], f[1::2]))
    counts = dict(x.rsplit('=', 1) for x in lst.split(';') if x)
    if _md5(lst) != fields.get('counts_md5') or str(len(counts)) != fields.get('tables'):
        return 'the count list does not match its counts_md5 or its table number', None
    return None, {'md5': m.group(1), 'tail': tail, 'fields': fields, 'counts': counts}


def fpdb_compare(before_raw, after_raw):
    """(lines, verdict): EQUAL only when the two FP-db answers are equal character for character; otherwise each differing
    md5 and each table whose count differs (or that exists on one side only)"""
    pa, a = fpdb_answer(before_raw)
    pb, b = fpdb_answer(after_raw)
    if pa or pb:
        return [f'NOT OK fp-db: before: {pa or "ok"}; after: {pb or "ok"}'], 'NOT OK'
    out = [f"before md5 {a['md5']} ({a['fields'].get('tables')} tables), after md5 {b['md5']} ({b['fields'].get('tables')} tables)"]
    for k in sorted(set(a['fields']) | set(b['fields'])):
        if k not in ('counts_md5', 'tables') and a['fields'].get(k) != b['fields'].get(k):
            out.append(f"DIFF {k}: {a['fields'].get(k)} -> {b['fields'].get(k)}")
    for t in sorted(set(a['counts']) | set(b['counts'])):
        if a['counts'].get(t) != b['counts'].get(t):
            out.append(f"DIFF count {t}: {a['counts'].get(t, 'absent')} -> {b['counts'].get(t, 'absent')}")
    if a['tail'] == b['tail']:
        out.append('EQUAL fp-db: character for character')
        return out, 'EQUAL'
    out.append('NOT EQUAL fp-db: STOP (see the DIFF lines)')
    return out, 'NOT EQUAL'


RB_FILES = "EXISTS (SELECT 1 FROM public.cloud_message_files)"
# ruling 4b (m1-sr-review.md "K1 delta at dc8bc71f9"): the copy controls-5 EXECUTEs is the whole committed migration file:
# the copy plus the file's remaining text (whitespace only) has the migration's md5
M1_FILE_MD5 = '215c37e4e8a0b3a787fd7d6f7294264a'


def copy_equality_problems(copy=None):
    """the m1_migration copy is the committed migration file from offset 0, followed only by whitespace, and copy +
    that whitespace has md5 M1_FILE_MD5"""
    whole = open(os.path.join(REPO, 'supabase', 'migrations', FX.M1_FILE), encoding='utf-8').read()
    copy = KIT.copy_text('m1_migration') if copy is None else copy
    p = []
    if not whole.startswith(copy):
        p.append('copy equality: the m1_migration copy is not the migration file from offset 0')
    else:
        rest = whole[len(copy):]
        if rest.strip():
            p.append(f'copy equality: the text after the m1_migration copy is not whitespace only ({len(rest.strip())} other characters)')
        if _md5(copy + rest) != M1_FILE_MD5:
            p.append(f'copy equality: copy + trailing whitespace has md5 {_md5(copy + rest)}, not {M1_FILE_MD5}')
    if _md5(whole) != M1_FILE_MD5:
        p.append(f'copy equality: the migration file has md5 {_md5(whole)}, not {M1_FILE_MD5}')
    return p


def rollback_rules(rb=None):
    """the rollback refuses, in its pre-check, while any message file row exists (nothing could restore it)"""
    rb = MG.ROLLBACK if rb is None else rb
    pre_end = rb.find('$prerb4271m1$;')
    return ([] if 0 < rb.find(RB_FILES) < pre_end and rb.count('/*RB:no_files*/') == 1 else
            ['rollback: the pre-check does not refuse while cloud_message_files has rows'])


GUARD_COND = _re.compile(r'(?is)\b(?:ELSIF|IF|WHEN)\b(.*?)\bTHEN\b')


def guard_query_problems(texts=None):
    """no condition both tests a relation's existence (to_regclass) and queries that relation: PL/pgSQL plans a condition
    whole, so on a database where the relation is absent it fails with 42P01 instead of reporting (R1's second send)"""
    if texts is None:
        texts = {'migration': open(os.path.join(REPO, 'supabase', 'migrations', FX.M1_FILE), encoding='utf-8').read(),
                 'apply': open(os.path.join(HERE, f'apply-{VERSION}.sql'), encoding='utf-8').read(), 'rollback': MG.ROLLBACK}
    p = []
    for n, t in texts.items():
        for m in GUARD_COND.finditer(t):
            c = m.group(1)
            both = set(_re.findall(r"to_regclass\(\s*'(public\.\w+)'", c)) & set(_re.findall(r'(?i)\b(?:FROM|JOIN|UPDATE|INTO)\s+(public\.\w+)\b', c))
            if both:
                p.append(f"{n}:{t[:m.start()].count(chr(10)) + 1}: one condition tests the existence of {sorted(both)} and queries it (split it: IF ... IS NULL / ELSIF)")
    return p


def static_selftest():
    """each static check must go red on a mutated migration text (each mutation proven applied)"""
    fails = 0   # (the unmutated "static checks green" state is read by check, not here)
    fn_text = ("CREATE OR REPLACE FUNCTION public._m4271_probe(p uuid)\nRETURNS void LANGUAGE sql AS $fn$ SELECT 1 $fn$;\n"
               "GRANT EXECUTE ON FUNCTION public._m4271_probe(uuid) TO authenticated;\n")
    cases = [
        ('a cross-table key written inline in CREATE TABLE', '  owner_user_id          uuid NOT NULL,\n  source_install_id',
         '  owner_user_id          uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,\n  source_install_id', 'FKL_cross_table_keys_last'),
        ('a function created without its REVOKE', '-- ============================================================================ table privileges',
         fn_text + '-- ============================================================================ table privileges', 'GR1_new_functions_revoked_then_granted'),
        ('a scope_reason key read from the row', '-- ============================================================================ table privileges',
         "SELECT '{}'::jsonb ->> 'scope_reason';\n-- ============================================================================ table privileges", 'CI1m_writer_copies_scope_reason_red'),
    ] + list(getattr(MG, 'STATIC_MUTATIONS', []))
    for name, o_, n_, sid in cases:
        if MG.MIG.count(o_) != 1:
            print(f'FAIL MUTATION NOT APPLIED {name}: matched {MG.MIG.count(o_)} times')
            fails += 1
            continue
        try:
            mut = applied(name, MG.MIG, n_(MG.MIG) if callable(n_) else MG.MIG.replace(o_, n_, 1))
        except NotApplied:
            fails += 1
            continue
        got = static_results(mut, {**GRANTS, '_m4271_probe': ['authenticated']})[sid]
        print(('ok   red: ' if got else 'FAIL stayed green: ') + f'{name} -> {got[0] if got else sid}')
        fails += not got
    try:
        # the existence test and the row test in ONE condition (the shape R1's second send hit: 42P01 on planning) -> red
        _fixed = ("  IF pg_catalog.to_regclass('public.cloud_message_files') IS NULL THEN\n")
        _i = MG.ROLLBACK.find(_fixed)
        try:
            _j = MG.ROLLBACK.index('ELSIF EXISTS (SELECT 1 FROM public.cloud_message_files) THEN', _i)
            _old = MG.ROLLBACK[:_i] + "  IF pg_catalog.to_regclass('public.cloud_message_files') IS NOT NULL AND EXISTS (SELECT 1 FROM public.cloud_message_files) THEN\n    PERFORM 1;\n  " + MG.ROLLBACK[_j:].replace('ELSIF EXISTS (SELECT 1 FROM public.cloud_message_files) THEN', 'ELSIF false THEN', 1)
            _hit = guard_query_problems({'rollback': applied('the rollback pre-check guard and row test joined in one condition', MG.ROLLBACK, _old)})
        except (ValueError, NotApplied):
            _hit = []
        print(('ok   red: ' if _hit else 'FAIL stayed green: ') + 'guard and query in one condition' + (f' -> {_hit[0]}' if _hit else ''))
        fails += not _hit
        mut = applied('the rollback refusal on file rows removed', MG.ROLLBACK, MG.ROLLBACK.replace(RB_FILES, 'false', 1))
        got = rollback_rules(mut)
    except NotApplied:
        got = []
    print(('ok   red: ' if got else 'FAIL stayed green: ') + f'the rollback refusal on file rows removed -> {got[0] if got else "-"}')
    fails += not got
    return fails

if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['check']:
        bad = []
        if not call_shape.gen_check(HERE, {'harness-m1-fixtures.sql': 'rolled_back', 'harness-m1-structure.sql': 'rolled_back', 'harness-m1-controls-1.sql': 'rolled_back', 'harness-m1-controls-2.sql': 'rolled_back', 'harness-m1-controls-3.sql': 'rolled_back', 'harness-m1-controls-4.sql': 'rolled_back', 'harness-m1-controls-5.sql': 'rolled_back', 'harness-m1-controls-6.sql': 'rolled_back', 'harness-m1-controls-7.sql': 'rolled_back', 'harness-m1-mutants-1.sql': 'rolled_back', 'harness-m1-mutants-2.sql': 'rolled_back', 'harness-m1-mutants-3.sql': 'rolled_back', 'harness-m1-mutants-4.sql': 'rolled_back', 'harness-m1-mutants-5.sql': 'rolled_back', 'harness-m1-mutants-6.sql': 'rolled_back', 'harness-m1-mutants-7.sql': 'rolled_back', 'apply-20261203100000.sql': 'commits', 'rollback-20261203100000.sql': 'commits', 'dryrun-eligible-rows.sql': 'fragment'}):
            bad.append('call shape (folder)')
        if KIT.CALL_CLASSES != {**{f'harness-m1-{s}.sql': 'rolled_back' for s in KIT.STAGES if not K.is_race(s)},
                                f'apply-{VERSION}.sql': 'commits', f'rollback-{VERSION}.sql': 'commits',
                                'dryrun-eligible-rows.sql': 'fragment'}:  # races/: own table
            bad.append('CALL_CLASSES differ from the classes written in check')
        disk = {k: open(os.path.join(REPO, k), encoding='utf-8').read() for k in OUTS if os.path.exists(os.path.join(REPO, k))}
        on_disk = {k[len(REL) + 1:]: v for k, v in disk.items() if k[len(REL) + 1:] in HARNESSES}
        sp = (KIT.stage_problems(on_disk) + KIT.stage_problems(HARNESSES) + KIT.partition_problems() + KIT.partition_problems(h=on_disk)
              + KIT.static_problems() + KIT.dbwide_problems()
              + [f'static {k}: {x}' for k, v in static_results().items() for x in v] + rollback_rules() + guard_query_problems() + KIT.answer_problems()
              + KIT.body_problems() + KIT.readme_problems() + unit_write_problems() + measured_text_problems()[0]
              + ([] if _md5(FX.TODO_FP) == FX.TODO_FP_MD5 else ['C-T1: the todo-tables fingerprint expression differs from its source (TODO_FP_MD5)'])
              + DP.problems(KIT, HERE, OUTS, REL) + copy_equality_problems() + comment_source_problems() + comment_line_problems() + composed_run_problems() + race_file_problems() + model_problems() + holder_file_problems() + r0_problems() + collate_literal_problems() + rehearsal_problems() + window_d2_problems() + globals().get('R0_BUILD_PROBLEMS', []))
        for x in measured_text_problems()[1]:
            print(x)
        for x in sp:
            print('STAGE ' + x)
        bad += ['stage rules'] if sp else []
        if '--pr' in a:   # PR mode: no stage may still be a scaffold
            pr = KIT.pr_problems() + [f'stale measurement: {s} (RESEND_D1)' for s in getattr(M, 'RESEND_D1', {})]
            # a declared race pair counts only with its result recorded from window D2 (RACE_RESULTS: the two calls.log lines and
            # the pair reporter's verdict at the files' md5s); a plain pair only with its twin recorded OK too
            rr = dict(getattr(M, 'RACE_RESULTS', {}))
            for st, sp in sorted(M.RACE_PAIRS.items()):
                e = rr.get(st) or {}
                fa, fb = f'races/{st}-a.sql', f'races/{st}-b.sql'
                if e.get('verdict') != 'OK' or e.get('a_md5') != _md5(HARNESSES[fa]) or e.get('b_md5') != _md5(HARNESSES[fb]):
                    pr.append(f'race pair {st}: no recorded OK result at its files\' md5s (window D2; RACE_RESULTS)')
                elif sp.get('twin') and (rr.get(sp['twin']) or {}).get('verdict') != 'OK':
                    pr.append(f"race pair {st}: its twin {sp['twin']} is not recorded OK in the same window")
            for x in pr:
                print('PR ' + x)
            bad += ['scaffold stages or race pairs without a recorded result (check --pr)'] if pr else []
        stale = [k for k in OUTS if disk.get(k) != OUTS[k]]
        races_dir = os.path.join(HERE, 'races')
        extra = sorted(f for f in (os.listdir(races_dir) if os.path.isdir(races_dir) else []) if f'races/{f}' not in HARNESSES and f'races/{f}' not in RACE_FILES)
        if extra:
            bad.append(f'races/ files not generated here: {extra}')
        print(f"stages {len(KIT.STAGES)} ({len(HARNESSES)} files); planned ids {len(M.PLANNED)} "
              f"({sum(1 for v in M.PLANNED.values() if v[0] == 'mutant')} mutants, {len(M.STAGE_UNITS['static'])} static); "
              f"estimates max {max(KIT.estimate_ms(s) for s in KIT.STAGES)} ms (budget {K.STAGE_BUDGET_MS})")
        for s in KIT.STAGES:
            print(f'  {s:11} class {KIT.stage_class(s):12} est {KIT.estimate_ms(s):5} ms  units {len(KIT.units_of(s))}  answer {KIT.answer(s)}')
        for s in KIT.STAGES:
            if KIT.answer(s).startswith('unknown'):
                print(f'WARNING (not a failure in this run): {s} is hosted-bound and unmeasured: answer unknown (ruling F)')
        print(f"deployed functions that catch 57014 (derived): {len(K.TRAPPING)}: {', '.join(K.TRAPPING)}")
        print(f'migration file present: {MIGRATION_EXISTS}; static ids with a check: {len(STATIC_CHECKS)}/{len(M.STAGE_UNITS["static"])}')
        print('differs: ' + ', '.join(stale) if stale else 'all generated files match')
        if bad:
            print('NOT OK: ' + '; '.join(bad))
        sys.exit(1 if stale or bad else 0)
    if a[:1] == ['selftest']:
        rc = KIT.selftest(green_ok=a[1:2] == ['--control-green-ok'])   # K-A: the kit's mutations anchor on each unit's undo line
        # the real stages: one unit-level mutation on a real unit of fixtures and of structure must turn red (U1)
        for _st in ('fixtures', 'structure'):
            _f = f'harness-m1-{_st}.sql'
            _u = M.STAGE_UNITS[_st][0]
            _b = KIT.unit(_u)
            _t = HARNESSES[_f]
            if _t.count(_b) != 1 or _b.count(K.UNDO_ANCHOR) != 1 or "'PLACEHOLDER'" in _b:
                print(f'FAIL MUTATION NOT APPLIED a RETURN in the real unit {_u} of {_st}')
                rc = 1
                continue
            try:
                _h = {**HARNESSES, _f: applied(f'a RETURN in the real unit {_u} of {_st}', _t, _t.replace(_b, _b.replace(K.UNDO_ANCHOR, '      RETURN;\n' + K.UNDO_ANCHOR), 1))}
            except NotApplied:
                rc = 1
                continue
            _hit = [x for x in KIT.stage_problems(_h) if x.startswith(_f) and 'U1:' in x]
            print(('ok   red: ' if _hit else 'FAIL not red by its rule: ') + f'a RETURN in the real unit {_u} of {_st}' + (f' -> {_hit[0]}' if _hit else ''))
            rc = rc if _hit else 1
        # K1-2: an undeclared direct write in a real unit must turn the folder check red
        _u = 'R1_turn_off'
        _w = "      UPDATE public.cloud_deals SET last_synced_at = now() WHERE id = pg_temp.f('dD');\n"
        # (the unmutated "unit writes as declared" state is read by check, not here)
        try:
            _mb = applied(f'an undeclared write in {_u}: {_w.strip()}', FX.UNIT_BODIES.get(_u, ''), _w + FX.UNIT_BODIES.get(_u, ''))
        except NotApplied:
            _mb = None
        if _u not in FX.UNIT_BODIES or _mb is None:
            print(f'FAIL MUTATION NOT APPLIED an undeclared write in {_u}: the unit is not built')
            rc = 1
        else:
            _hit = [x for x in unit_write_problems({**FX.UNIT_BODIES, _u: _mb}) if _u in x and 'public.cloud_deals' in x]
            print(('ok   red: ' if _hit else 'FAIL stayed green: ') + f'an undeclared write in {_u}' + (f' -> {_hit[0]}' if _hit else ''))
            rc = rc if _hit else 1
        # D1 bookkeeping: a stale stage taken out of RESEND_D1 must turn check red
        _rs = dict(getattr(M, 'RESEND_D1', {}))
        _st = next(iter(_rs), None)
        if _st is None:
            _s0 = next(iter(M.MEASURED_MS))
            _fs = f'harness-m1-{_s0}.sql'
            _hit = measured_text_problems({**HARNESSES, _fs: applied(f'the measured text of {_s0} changed with no RESEND_D1 entry', HARNESSES[_fs], HARNESSES[_fs] + '-- x\n')})[0]
        else:
            _hit = measured_text_problems(resend=applied(f'{_st} taken out of RESEND_D1', _rs, {k: v for k, v in _rs.items() if k != _st}))[0]
        print(('ok   red: ' if _hit else 'FAIL stayed green: ') + 'a measurement whose text changed, undeclared' + (f' -> {_hit[0]}' if _hit else ''))
        rc = rc if _hit else 1
        # COMPOSED_RUNS: the fragment changed after its composed send -> red
        _fr = open(os.path.join(HERE, 'dryrun-eligible-rows.sql'), encoding='utf-8').read()
        try:
            _hit = composed_run_problems(fragments={'dryrun-eligible-rows.sql': applied('the fragment changed after its composed send', _fr, _fr + '-- x\n')})
        except NotApplied:
            _hit, rc = [], 1
        print(('ok   red: ' if _hit else 'FAIL stayed green: ') + 'a composed run whose fragment changed' + (f' -> {_hit[0]}' if _hit else ''))
        rc = rc if _hit else 1
        # ruling 4b: one character changed in the m1_migration copy turns the copy equality red
        _c = KIT.copy_text('m1_migration')
        _i = _c.index('message layout')
        try:
            _m = applied('one character changed in the m1_migration copy', _c, _c[:_i] + 'M' + _c[_i + 1:])
        except NotApplied:
            _m = None
            rc = 1
        if _m is not None:
            _hit = copy_equality_problems(_m)
            print(('ok   red: ' if _hit else 'FAIL stayed green: ') + 'the m1_migration copy with one character changed' + (f' -> {_hit[0]}' if _hit else ''))
            rc = rc if _hit else 1
        # the R8e twin: an anchor of the double mutant that matches nothing must raise (no silent non-install)
        _te = {k: list(v) for k, v in RC.TWIN_EDITS.items()}
        _o0, _n0 = _te['_cloud_message_orphans'][0]
        try:
            _te['_cloud_message_orphans'][0] = (applied('the ORPHAN:keyorder anchor of the R8e twin changed by one character', _o0, _o0.replace('FOR UPDATE) x;', 'FOR UPDATE ) x;', 1)), _n0)
            _saved, RC.TWIN_EDITS = RC.TWIN_EDITS, _te
            try:
                RC.build(MU, MG, _M1_TEXT, FX.sql_comment)
                print('FAIL stayed green: the R8e twin built with an anchor that matches nothing')
                rc = 1
            except ValueError as _e:
                print(f'ok   red: the R8e twin anchor that matches nothing raises -> {_e}')
            finally:
                RC.TWIN_EDITS = _saved
        except NotApplied:
            rc = 1
        # model.py (m1-sr-review.md "K1 at 7be4bc974" 1.5): a name assigned twice, an off-plan ruling missing, a ruling naming no stage
        _src = open(os.path.join(HERE, 'model.py'), encoding='utf-8').read()
        _mr = dict(M.MUTANT_RULINGS)
        for _nm, _kw in (('a top-level name of model.py assigned twice (NEG appended again)', lambda: {'src': applied('a top-level name of model.py assigned twice (NEG appended again)', _src, _src + "\nNEG = 'N0_noop'\n")}),
                         ('MUTANT_RULINGS assigned twice (the old dict appended)', lambda: {'src': applied('MUTANT_RULINGS assigned twice (the old dict appended)', _src, _src + "\nMUTANT_RULINGS = {}\n")}),
                         ('R8bm taken out of MUTANT_RULINGS', lambda: {'rulings': applied('R8bm taken out of MUTANT_RULINGS', _mr, {k: v for k, v in _mr.items() if k != 'R8bm_messages_locked_before_deal'})}),
                         ('R6m ruled as a race of stage races-1-m', lambda: {'rulings': applied('R6m ruled as a race of stage races-1-m', _mr, {**_mr, 'R6m_cut_dropped_inside_delete': ('race (stage races-1-m)', 'old text')})})):
            try:
                _hit = model_problems(**_kw())
            except NotApplied:
                _hit, rc = [], 1
            print(('ok   red: ' if _hit else 'FAIL stayed green: ') + _nm + (f' -> {_hit[0]}' if _hit else ''))
            rc = rc if _hit else 1
        # FP-db reader (item 2): a canned answer in the shape fp-db.sql raises; one count changed -> NOT EQUAL naming the table; the end cut -> NOT OK
        def _fp(lst):
            _t = ('counts_md5 ' + _md5(lst) + ' tables ' + str(len([x for x in lst.split(';') if x])) + ' switches ' + 'a' * 32 + ' mcp_settings ' + 'b' * 32
                  + ' mcp_write_settings ' + 'c' * 32 + ' ledger ' + 'd' * 32 + ' functions ' + 'e' * 32 + ' | ' + lst + ' | FPDB_END')
            return _json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: FPDB_RESULT md5 {_md5(_t)} {_t}\nCONTEXT:  PL/pgSQL function inline_code_block line 30 at RAISE\n'}) + '\nkt-sql: HTTP 400\n'
        _l0 = 'auth.users=3;public.billing_change_log=7;public.organizations=2;'
        _v = fpdb_compare(_fp(_l0), _fp(_l0))[1]
        print(('ok   green: ' if _v == 'EQUAL' else 'FAIL not green: ') + f'fp-db reader: two equal answers -> {_v}')
        rc = rc if _v == 'EQUAL' else 1
        try:
            _ls, _v = fpdb_compare(_fp(_l0), _fp(applied('fp-db: public.billing_change_log 7 -> 8 in the second answer', _l0, _l0.replace('billing_change_log=7', 'billing_change_log=8'))))
            _ok = _v == 'NOT EQUAL' and any('public.billing_change_log: 7 -> 8' in x for x in _ls)
        except NotApplied:
            _ok, _ls = False, []
        print(('ok   red: ' if _ok else 'FAIL not red: ') + 'fp-db reader: a count differs -> ' + ' / '.join(x for x in _ls if x.startswith('DIFF'))[:150])
        rc = rc if _ok else 1
        try:
            _cut = applied('fp-db: the answer cut before FPDB_END', _fp(_l0), _fp(_l0).replace(' | FPDB_END', ' | FPDB_EN', 1))
            _v = fpdb_compare(_fp(_l0), _cut)[1]
        except NotApplied:
            _v = None
        print(('ok   red: ' if _v == 'NOT OK' else 'FAIL not red: ') + f'fp-db reader: an answer without its FPDB_END -> {_v}')
        rc = rc if _v == 'NOT OK' else 1
        # item 6: the committing setup and teardown carry a session-1 file's static guards; each mutation must turn check red
        _st_t, _td_t = RACE_FILES['races/race-setup.sql'], RACE_FILES['races/race-teardown.sql']
        _cases = [('races/race-teardown.sql', 'the dry-run refusal removed from the teardown', KIT.REFUSE_HOSTED, '', 'dry-run-database refusal'),
                  ('races/race-setup.sql', 'the dry-run refusal removed from the setup', KIT.REFUSE_HOSTED, '', 'dry-run-database refusal'),
                  ('races/race-teardown.sql', 'lock_timeout 3s removed from the teardown', "SET LOCAL lock_timeout = '3s';\n", '', 'lock_timeout 3s'),
                  ('races/race-setup.sql', 'the 25 s statement bound removed from the setup', "SET LOCAL statement_timeout = '25s';\n", '', 'statement_timeout'),
                  ('races/race-teardown.sql', 'a statement before the guard in the teardown', "SET LOCAL statement_timeout = '3s';\n", "SET LOCAL statement_timeout = '3s';\nSELECT 1;\n", 'the guard is not the first statement'),
                  ('races/race-teardown.sql', 'DDL in the teardown', "  DELETE FROM public.organizations WHERE id = ANY (v_orgs);\n", "  DELETE FROM public.organizations WHERE id = ANY (v_orgs);\n  EXECUTE 'ALTER TABLE public.organizations DISABLE TRIGGER USER';\n", 'DDL'),
                  ('races/race-setup.sql', 'DDL in the setup outside the helpers region', "  UPDATE public.cloud_release_switches SET messages_upload = true WHERE id;\n", "  CREATE TABLE public.fx_race_x (i int);\n  UPDATE public.cloud_release_switches SET messages_upload = true WHERE id;\n", 'DDL'),
                  ('races/race-teardown.sql', 'the second-run refusal removed from the teardown', '   /*RACE:rerun*/', '', 'no refusal on a second run'),
                  ('races/race-setup.sql', 'the second-run refusal removed from the setup', '   /*RACE:rerun*/', '', 'no refusal on a second run'),
                  ('races/race-teardown.sql', 'a copy slot in the teardown', "  DELETE FROM public.organizations WHERE id = ANY (v_orgs);\n", "  DELETE FROM public.organizations WHERE id = ANY (v_orgs);\n  /*UCOPY:m1_rollback*/ EXECUTE $uc$SELECT 1;$uc$; /*UCOPY:end*/\n", 'a copy slot or a mutant anchor'),
                  ('races/race-setup.sql', 'a mutant anchor in the setup', "  UPDATE public.cloud_release_switches SET messages_upload = true WHERE id;\n", "  -- mutant anchor: TOMB:lockmessages dropped\n  UPDATE public.cloud_release_switches SET messages_upload = true WHERE id;\n", 'a copy slot or a mutant anchor')]
        for _f, _nm, _o, _n, _want in _cases:
            _t0 = RACE_FILES[_f]
            try:
                if _t0.count(_o) != 1:
                    raise NotApplied(_nm)
                _hit = [x for x in holder_file_problems({**{f: RACE_FILES[f] for f in HOLDER_COMMIT_FILES}, _f: applied(_nm, _t0, _t0.replace(_o, _n, 1))}) if _f in x and _want in x]
            except NotApplied:
                print(f'FAIL MUTATION NOT APPLIED {_nm}')
                _hit, rc = [], 1
            print(('ok   red: ' if _hit else 'FAIL stayed green: ') + _nm + (f' -> {_hit[0]}' if _hit else ''))
            rc = rc if _hit else 1
        _saved = dict(RACE_FILE_CLASSES)
        try:
            RACE_FILE_CLASSES['races/race-teardown.sql'] = applied('the teardown declared rolled_back, not committing', 'commits', 'rolled_back')
            _hit = [x for x in holder_file_problems() if 'not declared by name as committing' in x]
        finally:
            RACE_FILE_CLASSES.clear(); RACE_FILE_CLASSES.update(_saved)
        print(('ok   red: ' if _hit else 'FAIL stayed green: ') + 'the teardown not declared committing' + (f' -> {_hit[0]}' if _hit else ''))
        rc = rc if _hit else 1
        # item 3: R0. Its files' slots must carry their pinned copies; a copy slot never sits in a committing file; the R0m
        # teardown copies differ from R0's by exactly the declared hand mutant; the R0 reader on canned answers
        import difflib as _dl
        _f0 = 'races/r0-rehearsal.sql'
        _t0 = RACE_FILES[_f0]
        _sl = {m.group(1): m.group(2) for m in K.UCOPY_RE.finditer(_t0)}
        for _nm, _new in (('one character changed in R0\'s race_setup slot', _t0.replace(_sl['race_setup'], _sl['race_setup'].replace("'race setup refuses", "'race setup Refuses", 1), 1)),
                          ('an undeclared edit in R0\'s session-1 slot (its wait kept: the plain session 1 text)', _t0.replace(_sl['race_s1_plain_nowait'], KIT.copy_text('race_s1_plain'), 1)),
                          ('R0\'s teardown slot named as a copy that is not declared', _t0.replace('/*UCOPY:race_teardown*/', '/*UCOPY:race_teardown_x*/', 1))):
            try:
                _hit = r0_problems({_f0: applied(_nm, _t0, _new)})
            except NotApplied:
                _hit, rc = [], 1
            print(('ok   red: ' if _hit else 'FAIL stayed green: ') + _nm + (f' -> {_hit[0][:160]}' if _hit else ''))
            rc = rc if _hit else 1
        _fa = 'races/races-e-a.sql'
        try:
            _ta = applied("R0's race_setup slot placed in the committing session 1 file", HARNESSES[_fa],
                          HARNESSES[_fa].replace('  /*S1:end*/\n', '  /*S1:end*/\n  /*UCOPY:race_setup*/ EXECUTE $uc$' + _sl['race_setup'] + '$uc$; /*UCOPY:end*/\n', 1))
            _hit = [x for x in KIT.stage_problems({_fa: _ta}) if 'a committing file carries' in x]
        except NotApplied:
            _hit, rc = [], 1
        print(('ok   red: ' if _hit else 'FAIL stayed green: ') + "R0's setup copy in a committing file" + (f' -> {_hit[0][:160]}' if _hit else ''))
        rc = rc if _hit else 1
        for _fm, _cp in (('races/r0m-rehearsal-teardown-order.sql', 'race_teardown_m_order'), ('races/r0m2-rehearsal-teardown-order-unchecked.sql', 'race_teardown_m_order_unchecked')):
            _a, _b = KIT.ucopy_text('race_teardown'), KIT.ucopy_text(_cp)
            try:
                applied(f'the R0 hand mutant {_cp} (its teardown copy against R0\'s)', _a, _b)
                for _x in _dl.unified_diff(_a.split('\n'), _b.split('\n'), lineterm='', n=0):
                    if _x[:1] in '+-' and not _x.startswith(('+++', '---')):
                        print('     ' + _x[:150])
                _ok = RACE_FILES[_fm] == RACE_FILES[_f0].replace(_sl['race_teardown'], _b, 1).replace('/*UCOPY:race_teardown*/', f'/*UCOPY:{_cp}*/', 1).replace(
                    "call r0: teardown slot race_teardown", f"call {RC.R0_FILES[_fm][0]}: teardown slot {_cp}", 1).replace(
                    "r0-rehearsal.sql (generated", _fm.split('/')[-1] + ' (generated', 1).replace("'mode', 'r0', 'teardown_copy', 'race_teardown'", f"'mode', '{RC.R0_FILES[_fm][0]}', 'teardown_copy', '{_cp}'", 1).replace(
                    "Read with: gen.py r0 <out> r0\n", f"Read with: gen.py r0 <out> {RC.R0_FILES[_fm][0]}\n", 1)
            except NotApplied:
                _ok, rc = False, 1
            print(('ok   ' if _ok else 'FAIL ') + f'{_fm} differs from R0 only by its teardown copy and its names')
            rc = rc if _ok else 1
        _env = lambda o, http='kt-sql: HTTP 400': _json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {RC.R0_MARKER} ' + _json.dumps(o) + '\nCONTEXT:  PL/pgSQL function inline_code_block line 99 at RAISE\n'}) + f'\n{http}\n'
        _good = {'mode': 'r0', 'teardown_copy': 'race_teardown', 'tables': 250, 'tables_c1': 254, 'c1_vs_c0': 'public.cloud_messages absent->0', 'session1': RC.S1_DONE, 'teardown': RC.TD_OK, 'c2_vs_c1': 'equal', 'c3_vs_c0': 'equal'}
        _bcl = 'public.billing_change_log 12->13'
        for _nm, _raw, _mode, _want in (('R0 as traced', _env(_good), 'r0', 'OK'),
                                        ('R0 with a table that differs after the teardown', _env({**_good, 'c2_vs_c1': _bcl}), 'r0', 'NOT OK'),
                                        ('R0 whose teardown raised', _env({**_good, 'teardown': 'RAISED race teardown: rows remain, nothing removed: {x}'}), 'r0', 'NOT OK'),
                                        ('R0 whose backstop deleted a row (log_backstop 1)', _env({**_good, 'teardown': RC.TD_OK.replace('log_backstop 0', 'log_backstop 1')}), 'r0', 'NOT OK'),
                                        ('R0 answered HTTP 200', _env(_good).replace('HTTP 400', 'HTTP 200'), 'r0', 'NOT OK'),
                                        ('R0 that compared no table', _env({**_good, 'tables': 0, 'tables_c1': 4}), 'r0', 'NOT OK'),
                                        ('R0 without the table count', _env({k: v for k, v in _good.items() if k != 'tables'}), 'r0', 'NOT OK'),
                                        ('R0 whose C1 is not C0 + 4 tables', _env({**_good, 'tables_c1': 253}), 'r0', 'NOT OK'),
                                        ('R0m: the teardown raised naming the log', _env({**_good, 'mode': 'r0m', 'teardown_copy': 'race_teardown_m_order', 'teardown': 'RAISED race teardown: rows remain, nothing removed: {"public.billing_change_log.organization_id 1"}', 'c2_vs_c1': 'auth.users 5->6'}), 'r0m', 'CAUGHT'),
                                        ('R0m: the teardown did not raise', _env({**_good, 'mode': 'r0m', 'teardown_copy': 'race_teardown_m_order'}), 'r0m', 'MISSED'),
                                        ('R0m2: C2 differs in the log', _env({**_good, 'mode': 'r0m2', 'teardown_copy': 'race_teardown_m_order_unchecked', 'c2_vs_c1': _bcl}), 'r0m2', 'CAUGHT'),
                                        ('R0m2: C2 equal', _env({**_good, 'mode': 'r0m2', 'teardown_copy': 'race_teardown_m_order_unchecked'}), 'r0m2', 'MISSED'),
                                        ('R0m2: the log up by 2, not 1', _env({**_good, 'mode': 'r0m2', 'teardown_copy': 'race_teardown_m_order_unchecked', 'c2_vs_c1': 'public.billing_change_log 12->14'}), 'r0m2', 'MISSED'),
                                        ('R0m2: another table named like the log', _env({**_good, 'mode': 'r0m2', 'teardown_copy': 'race_teardown_m_order_unchecked', 'c2_vs_c1': 'public.billing_change_log_x 12->13'}), 'r0m2', 'MISSED'),
                                        ('R0m: the log named but not by the remainder RAISE', _env({**_good, 'mode': 'r0m', 'teardown_copy': 'race_teardown_m_order', 'teardown': 'RAISED race teardown refuses: {"public.billing_change_log.organization_id 1"}'}), 'r0m', 'MISSED'),
                                        ('R0m: the log with 2 rows', _env({**_good, 'mode': 'r0m', 'teardown_copy': 'race_teardown_m_order', 'teardown': 'RAISED race teardown: rows remain, nothing removed: {"public.billing_change_log.organization_id 2"}'}), 'r0m', 'MISSED')):
            print(f'MUTATION APPLIED R0 reader: {_nm}')
            _v = r0_report(_raw, _mode)[1]
            print(('ok   ' if _v == _want else 'FAIL ') + f'R0 reader: {_nm}: {_v}, expected {_want}')
            rc = rc if _v == _want else 1
        # a rehearsed text or an R0 file changed after its rehearsal (REHEARSALS)
        _rf = {**{f: RACE_FILES[f] for f in RC.R0_FILES}, **{f: OUTS.get(f'{REL}/{f}') or open(os.path.join(HERE, f), encoding='utf-8').read() for f in M.REHEARSED_SOURCES}}
        print(('ok   ' if not rehearsal_problems(files=_rf) else 'FAIL ') + 'rehearsal record green on the generated texts')
        rc = rc if not rehearsal_problems(files=_rf) else 1
        for _nm, _f, _a, _b in (('the teardown after its rehearsal (its backstop DELETE removed)', 'races/race-teardown.sql',
                                 '  DELETE FROM public.billing_change_log WHERE organization_id = ANY (v_orgs);\n', ''),
                                ('the setup after its rehearsal', 'races/race-setup.sql', '-- race-setup.sql (generated', '-- race-setup.sql  (generated'),
                                ('M1 rollback after its rehearsal', f'rollback-{VERSION}.sql', 'cloud_message_files absent', 'cloud_message_files missing'),
                                ('R0 after its send (one statement bound changed)', 'races/r0-rehearsal.sql', "SET LOCAL statement_timeout = '25s';", "SET LOCAL statement_timeout = '24s';")):
            try:
                _hit = rehearsal_problems(files={**_rf, _f: applied(f'rehearsal record: {_nm}', _rf[_f], _rf[_f].replace(_a, _b, 1))})
            except NotApplied:
                _hit, rc = [], 1
            print(('ok   red: ' if _hit else 'FAIL stayed green: ') + f'rehearsal record: {_nm}' + (f' -> {_hit[0][:160]}' if _hit else ''))
            rc = rc if _hit else 1
        _t0 = dict(M.T0_CALLS)
        try:
            _t0['t0b'] = {**_t0['t0b'], 'call': applied('T0 record: t0b call line with another sent md5', _t0['t0b']['call'], _t0['t0b']['call'].replace('sent 54d798d4', 'sent 54d798d5', 1))}
            M.T0_CALLS, _keep = _t0, M.T0_CALLS
            _hit = rehearsal_problems(files=_rf)
            M.T0_CALLS = _keep
        except NotApplied:
            _hit, rc = [], 1
        print(('ok   red: ' if _hit else 'FAIL stayed green: ') + 'T0 record: a call line not naming its sent md5' + (f' -> {_hit[0][:160]}' if _hit else ''))
        rc = rc if _hit else 1
        try:
            _hit = rehearsal_problems(rec={k: v for k, v in M.REHEARSALS.items() if k != 'races/r0m2-rehearsal-teardown-order-unchecked.sql'}, files=_rf)
            print('MUTATION APPLIED rehearsal record: R0m2 dropped from REHEARSALS')
        except Exception as _e:
            _hit = []
        print(('ok   red: ' if _hit else 'FAIL stayed green: ') + 'rehearsal record: R0m2 not recorded' + (f' -> {_hit[0][:160]}' if _hit else ''))
        rc = rc if _hit else 1
        # window D2 as recorded (RACE_RESULTS, WINDOW_D2)
        print(('ok   ' if not window_d2_problems() else 'FAIL ') + 'window D2 record green on the generated texts')
        rc = rc if not window_d2_problems() else 1
        _fd = OUTS[f'{REL}/races/fp-db.sql']
        _rr = {k: dict(v) for k, v in M.RACE_RESULTS.items()}
        for _nm, _kw in (('fp-db.sql changed after the window', {'files': {'races/fp-db.sql': applied('window D2: fp-db.sql changed after the window', _fd, _fd.replace("SET LOCAL statement_timeout = '25s';", "SET LOCAL statement_timeout = '24s';", 1))}}),
                         ('the twin\'s session 2 line naming another sent md5', {'results': {**_rr, 'races-e-m': {**_rr['races-e-m'], 'b_call': applied('window D2: twin session 2 line with another sent md5', _rr['races-e-m']['b_call'], _rr['races-e-m']['b_call'].replace('sent 1f28a884', 'sent 1f28a885', 1))}}}),
                         ('the teardown call not recorded', {'window': {k: v for k, v in M.WINDOW_D2.items() if k != 'd2-11-teardown'}}),
                         ('the plain pair not recorded OK', {'results': {**_rr, 'races-e': {**_rr['races-e'], 'verdict': 'NO RESULT'}}})):
            _hit = window_d2_problems(**_kw)
            if _nm in ('the teardown call not recorded', 'the plain pair not recorded OK'):
                print(f'MUTATION APPLIED window D2: {_nm}')
            print(('ok   red: ' if _hit else 'FAIL stayed green: ') + f'window D2: {_nm}' + (f' -> {_hit[0][:160]}' if _hit else ''))
            rc = rc if _hit else 1
        # COLLATE after an integer literal (R0's first send, 42804)
        _tf = f'{REL}/races/race-teardown.sql'
        try:
            _hit = collate_literal_problems({_tf: applied('ORDER BY 1 COLLATE "C" put back into the teardown', OUTS[_tf],
                                                          OUTS[_tf].replace('ORDER BY s.nspname COLLATE "C"', 'ORDER BY 1 COLLATE "C"', 1))})
        except NotApplied:
            _hit, rc = [], 1
        print(('ok   red: ' if _hit else 'FAIL stayed green: ') + 'COLLATE after an integer literal' + (f' -> {_hit[0]}' if _hit else ''))
        rc = rc if _hit else 1
        rc = 1 if comment_selftest() else rc
        sf = static_selftest()
        print('static selftest: OK' if not sf else f'static selftest: {sf} FAILED')
        sys.exit(1 if rc or sf else 0)
    if a[:1] == ['report']:
        lines, v = KIT.report(open(a[1], encoding='utf-8').read(), a[2] if len(a) > 2 else '')
        print('\n'.join(lines))
        sys.exit({'OK': 0, 'CUT': 2, 'COMMITTED': 0, 'NO RESULT': 4}.get(v, 1))
    if a[:1] == ['pair'] and len(a) == 4:
        lines, v = KIT.report_pair(a[1], open(a[2], encoding='utf-8').read(), open(a[3], encoding='utf-8').read())
        print('\n'.join(lines))
        sys.exit({'OK': 0, 'NO RESULT': 4}.get(v, 1))
    if a[:1] == ['pre'] and len(a) == 4:
        lines, v = KIT.report_pre(open(a[1], encoding='utf-8').read(), f'{a[2]}-pre', open(a[3], encoding='utf-8').read())
        print('\n'.join(lines))
        sys.exit(0 if v == 'OK' else 1)
    if a[:1] == ['r0'] and len(a) == 3:
        lines, v = r0_report(open(a[1], encoding='utf-8').read(), a[2])
        print('\n'.join(lines))
        sys.exit(0 if v in ('OK', 'CAUGHT') else 1)
    if a[:1] == ['desktop-record'] and len(a) == 4:
        # K4: one runner output of a desktop-pass stage -> the scrubbed recording the jest suite replays
        _st = [f for f, v in DP.FILES.items() if v[0] == a[2]]
        if len(_st) != 1:
            raise SystemExit(f'unknown mode {a[2]}; one of {sorted(v[0] for v in DP.FILES.values())}')
        _src = {'stage': _st[0], 'stage_md5': _md5(OUTS[f'{REL}/{_st[0]}']), 'script_md5': _md5(open(os.path.join(HERE, DP.SCRIPT), encoding='utf-8').read()),
                'raw_md5': _md5(open(a[1], encoding='utf-8').read())}
        _rec, _n = DP.record(open(a[1], encoding='utf-8').read(), a[2], _src)
        with open(a[3], 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(DP.zid_encode(_json.dumps(_rec, indent=1, sort_keys=True, ensure_ascii=False)) + '\n')
        _v = DP.verdict(_rec)
        print(f'{a[2]}: {_n} server ids mapped to placeholders; units ' + ', '.join(f'{k} {v[:120]}' for k, v in sorted(_rec["units"].items())))
        print(f'{_v} {a[2]}')
        sys.exit(0 if _v.startswith(DP.FILES[_st[0]][3]) else 1)
    if a[:1] == ['fpdb'] and len(a) == 3:
        lines, v = fpdb_compare(open(a[1], encoding='utf-8').read(), open(a[2], encoding='utf-8').read())
        print('\n'.join(lines))
        sys.exit(0 if v == 'EQUAL' else 1)
    if a[:1] == ['verdict']:
        lines, v = KIT.verdict([open(f, encoding='utf-8').read() for f in a[1:]])
        print('\n'.join(lines))
        sys.exit({'OK': 0, 'CUT': 2}.get(v, 1))
    if a:
        raise SystemExit(f'unknown arguments {a}')
    _sp = KIT.stage_problems(HARNESSES) + KIT.partition_problems()
    if _sp:
        raise SystemExit('STAGE CHECKS RED:\n' + '\n'.join(_sp))
    os.makedirs(os.path.join(HERE, 'races'), exist_ok=True)
    os.makedirs(os.path.join(HERE, DP.DIR), exist_ok=True)
    for k, v in OUTS.items():
        with open(os.path.join(REPO, k), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(v)
    print(f'wrote {len(OUTS)} files')
