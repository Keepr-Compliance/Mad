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

WHAT = {
    'fixtures': 'the fixture alone (users fx4271-owner, fx4271-foreign; deals; messages and links written by the new writer; connections fx4271-conn-read, fx4271-conn-todos; one message on 22 deals).',
    'structure': 'the post-check and the catalogue facts of the applied M2 (reads only).',
    'controls-1': 'list predicates: one control per conjunct, the list halves of R5 and C-I1, list frame v1, one call through the list tool.',
    'controls-2': 'get predicates: one control per conjunct, the get halves of R5 and C-I1, deals_more, get frame v3, one call through the get tool.',
    'controls-3': 'C-I3 ceiling half (by INSERT), C-I4, read log (one row per get call), reads list, C-W3b, connect notice, C-W5d.',
    'controls-4': 'second send of the apply file (23505), rollback refusal and rollback then re-apply, C-I3 account-level half.',
    'controls-5': 'the mcp_connections writer-path set with both triggers installed, and the notice claim.',
    'cap': 'C-CAP: list cost independent of body size (bodies above 200,000 characters).',
}
README_PARTS = {
    'title': f'BACKLOG-4272 (K2): harness of migration {VERSION} (message readers, M2)',
    'header_id': 'BACKLOG-4272 M2',
    'not_yet': ('The migration, its apply and rollback files, `dryrun-foreign-rows.sql`, the\n'
                'production post-check and the frame-v3 fixture are not written yet.'),
    'jest': 'broker-portal/__tests__/migrations/message-readers-4271.test.ts',
    'fixture_users': ('Fixture users and connections (invented, created and deleted inside each rolled-back call): `fx4271-owner`,\n'
                      '`fx4271-foreign`, connections `fx4271-conn-read` (`mcp:read`) and `fx4271-conn-todos`.'),
}
# C6: the static ids' implementing checks (none until the migration is written) and whether its file exists
STATIC_CHECKS = {}
MIGRATION_EXISTS = any(f.startswith(VERSION + '_') for f in os.listdir(os.path.join(REPO, 'supabase', 'migrations')))
# D3: the body of each database-wide function the database will hold once M2 is applied. Today: the current last
# definition of each (M2's own ai_app_notice_claim body does not exist yet; the build passes the generated one).
DBWIDE_BODIES = {fn: K.last_bodies()[fn][1] for fn in M.DBWIDE_COUNT_SQL}
ARGS = dict(here=HERE, rel=REL, version=VERSION, label='harness-m2', tag='4271m2', result_marker='M4272M2_RESULT',
            file_prefix=FILE_PREFIX, model=M, unit_body=UNIT_BODY, what=WHAT, readme_parts=README_PARTS,
            static_checks=STATIC_CHECKS, migration_exists=MIGRATION_EXISTS, dbwide_bodies=DBWIDE_BODIES)
KIT = K.Kit(**ARGS)
HARNESSES, OUTS = KIT.HARNESSES, KIT.outs()
CLASSES = {f'{FILE_PREFIX}{s}.sql': 'rolled_back' for s in M.STAGES}

# The call a unit makes to a tool that catches 57014, as a unit body records it: the outcome is sticky (a later 'ok'
# never hides an earlier 'timeout' or error), and a 'timeout' ends the unit at once (its handler records the error).
def tool_call(fn, args):
    return (f"      wo := CASE WHEN wo IS NOT NULL AND wo <> 'ok' THEN wo ELSE (SELECT CASE WHEN (a ->> 'ok')::boolean THEN 'ok'\n"
            f"              ELSE coalesce(a ->> 'error', 'no answer') END FROM (SELECT public.{fn}({args}) AS a) q) END;\n"
            "      IF wo = 'timeout' THEN RAISE EXCEPTION 'tool answered timeout'; END IF;\n")


def folder_selftest(green_ok=False):
    """C2 on this folder's own declarations: a declared unit calling its tool is accepted; the same call from the unit
    with its declaration removed is red; a 'timeout' outcome (and a missing one) reads NOT OK"""
    fails = 0
    pick = 'LW1_list_tool_logs_listed_deal'
    fn = M.CALLS_TRAPPING[pick][0]
    f = f'{FILE_PREFIX}{next(s for s in M.STAGES if pick in M.STAGE_UNITS[s])}.sql'
    blk = KIT.unit(pick)
    call = tool_call(fn, "NULL::text, NULL::bytea, NULL::text, NULL::text, NULL::text, NULL::text, 1, NULL::text")
    ph = "      res := 'PLACEHOLDER';\n"
    if HARNESSES[f].count(blk) != 1 or blk.count(ph) != 1:
        print(f'FAIL MUTATION NOT APPLIED the {fn} call in {pick}')
        return 1
    h = dict(HARNESSES)
    h[f] = h[f].replace(blk, blk.replace(ph, call + ph), 1)
    print(f'MUTATION APPLIED the {fn} call written into the declared unit {pick}')
    pr = [x for x in KIT.stage_problems(h) if pick in x or fn in x]
    print(('ok   ' if not pr else 'FAIL ') + f'declared unit {pick} calling {fn} is accepted ({len(pr)} problems)')
    fails += bool(pr)
    und = K.Kit(**{**ARGS, 'model': K._with(M, CALLS_TRAPPING={k: v for k, v in M.CALLS_TRAPPING.items() if k != pick})})
    ublk = und.unit(pick)
    hu = dict(und.HARNESSES)
    hu[f] = hu[f].replace(ublk, ublk.replace(ph, call + ph), 1)
    print(f'MUTATION APPLIED the same call with {pick} removed from CALLS_TRAPPING')
    pr = [x for x in und.stage_problems(hu) if f'calls {fn}, which catches 57014, without being declared' in x]
    print(('ok   red: ' if pr else 'FAIL not red by its rule: ') + f'undeclared unit {pick} calling {fn}' + (f' -> {pr[0]}' if pr else ''))
    fails += not pr
    mode = next(m for m in KIT.MODES if pick in KIT.expected_units(m))
    for outcome, want in (('ok', 'OK'), ('timeout', 'NOT OK'), (None, 'NOT OK')):
        r = {'mode': mode, 'scaffold': False, 'rollback_part': 'ok'}
        for u in KIT.expected_units(mode):
            r['unit:' + u] = {'res': 'PASS', 'ms': 5}
            if u in KIT.calls_trapping:
                r['unit:' + u]['wrapper_outcome'] = 'ok'
            if u in KIT.dbwide:
                r['unit:' + u]['other_owners_rows'] = 0
        if outcome is None:
            del r['unit:' + pick]['wrapper_outcome']
        else:
            r['unit:' + pick]['wrapper_outcome'] = outcome
        raw = json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {KIT.result_marker} ' + json.dumps(r) + '\nCONTEXT:  x'}) + '\nkt-sql: HTTP 400\n'
        _l, got = KIT.report(raw, mode)
        want = 'OK' if green_ok and outcome == 'timeout' else want
        print(('ok   ' if got == want else 'FAIL ') + f'report {mode}: {pick} tool outcome {outcome!r}: {got}, expected {want}')
        fails += got != want
    return fails


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['check']:
        bad = []
        if not call_shape.gen_check(HERE, {'harness-m2-fixtures.sql': 'rolled_back', 'harness-m2-structure.sql': 'rolled_back', 'harness-m2-controls-1.sql': 'rolled_back', 'harness-m2-controls-2.sql': 'rolled_back', 'harness-m2-controls-3.sql': 'rolled_back', 'harness-m2-controls-4.sql': 'rolled_back', 'harness-m2-controls-5.sql': 'rolled_back', 'harness-m2-mutants-1.sql': 'rolled_back', 'harness-m2-mutants-2.sql': 'rolled_back', 'harness-m2-mutants-3.sql': 'rolled_back', 'harness-m2-mutants-4.sql': 'rolled_back', 'harness-m2-mutants-5.sql': 'rolled_back', 'harness-m2-cap.sql': 'rolled_back'}):
            bad.append('call shape (folder)')
        if KIT.CALL_CLASSES != CLASSES or CLASSES != {'harness-m2-fixtures.sql': 'rolled_back', 'harness-m2-structure.sql': 'rolled_back', 'harness-m2-controls-1.sql': 'rolled_back', 'harness-m2-controls-2.sql': 'rolled_back', 'harness-m2-controls-3.sql': 'rolled_back', 'harness-m2-controls-4.sql': 'rolled_back', 'harness-m2-controls-5.sql': 'rolled_back', 'harness-m2-mutants-1.sql': 'rolled_back', 'harness-m2-mutants-2.sql': 'rolled_back', 'harness-m2-mutants-3.sql': 'rolled_back', 'harness-m2-mutants-4.sql': 'rolled_back', 'harness-m2-mutants-5.sql': 'rolled_back', 'harness-m2-cap.sql': 'rolled_back'}:
            bad.append('CALL_CLASSES differ from the classes written in check')
        disk = {k: open(os.path.join(REPO, k), encoding='utf-8').read() for k in OUTS if os.path.exists(os.path.join(REPO, k))}
        on_disk = {k[len(REL) + 1:]: v for k, v in disk.items() if k[len(REL) + 1:] in HARNESSES}
        sp = (KIT.stage_problems(on_disk) + KIT.stage_problems(HARNESSES) + KIT.partition_problems() + KIT.partition_problems(h=on_disk)
              + KIT.static_problems() + KIT.dbwide_problems())
        for x in sp:
            print('STAGE ' + x)
        bad += ['stage rules'] if sp else []
        stale = [k for k in OUTS if disk.get(k) != OUTS[k]]
        extra = sorted(f for f in os.listdir(HERE) if f.endswith('.sql') and f not in HARNESSES)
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
        if bad:
            print('NOT OK: ' + '; '.join(bad))
        sys.exit(1 if stale or bad else 0)
    if a[:1] == ['selftest']:
        green_ok = a[1:2] == ['--control-green-ok']
        if a[1:] not in ([], ['--control-green-ok']):
            raise SystemExit(f'unknown arguments {a}')
        ff = folder_selftest(green_ok)
        try:
            kf = KIT.selftest(green_ok=green_ok)
        except StopIteration:
            # the kit's selftest picks a race stage (stagekit.Kit.picks); this folder plans none
            print('SELFTEST BLOCKED: the kit selftest needs a race stage (stagekit.Kit.picks); backlog-4271-m2 plans none')
            print(f'folder C2 cases: {"OK" if not ff else f"{ff} FAILED"}')
            sys.exit(2)
        print(f'folder C2 cases: {"OK" if not ff else f"{ff} FAILED"}')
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
