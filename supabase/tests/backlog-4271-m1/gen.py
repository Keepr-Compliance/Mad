#!/usr/bin/env python3
"""BACKLOG-4272 (K1): the harness of migration 20261203100000 (message layout, M1). SCAFFOLD: every stage file has its
real guard, its bounds, its cut checks, its rolled-back call shape and its final RAISE; each unit of work is a
placeholder until its stage is built. The migration, its apply and rollback files and the post-check are not written
yet. Writes:

  harness-m1-<stage>.sql         one call per stage (fixtures, structure, controls-1..6, mutants-1..6)
  races/races-<k>-a.sql, -b.sql  the two sessions of each race stage (races-1..5)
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
"""
import hashlib
import importlib.util as _ilu
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4271-m1'
VERSION = '20261203100000'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()


def _load(name, path):
    spec = _ilu.spec_from_file_location(name, path)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load('model4271m1', os.path.join(HERE, 'model.py'))
call_shape = _load('call_shape4271m1', os.path.join(HERE, '..', 'backlog-4263-sync2-t', 'call_shape.py'))
UNIT_BODY = rd(f'{REL}/lib/unit-placeholder.sql')

# ------------------------------------------------------------------------------------------------ the rules (one place)
HOSTED_MD5 = '53a385187695375e2e8695625a20a77a'   # the hosted test database's marker row (as backlog-4263-sync2-t)
GUARD_B = f"md5(u.id::text) = '{HOSTED_MD5}'"
NAS_MARKER = "md5(u.id::text) = 'bbde4ef0aae0710f8ce0c22454224882'"   # the dry-run database's marker row
REFUSE_HOSTED = ("  IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = ('53a38518' || '7695375e2e8695625a20a77a')) THEN   /*REFUSE:hosted*/\n"
                 "    RAISE EXCEPTION 'harness-m1 refuses to run: the hosted test database (its marker is present); this stage is for the dry-run database only';\n"
                 "  END IF;\n")
CALL_LIMIT_S = 30        # a call ends itself within this, whatever the transport does
GUARD_BOUND_S = 3        # statement_timeout for the guard
STAGE_BOUND_S = 25       # statement_timeout for the stage statement (57014, an ordinary error, if it runs past it)
CUT_AFTER_S = 22         # no unit starts once the call has run this long; the rest are recorded not_run
STAGE_BUDGET_MS = 15000  # the most a stage may be estimated to take on the dry-run database
HOSTED_BODY_MAX = 200000  # characters: the largest literal a hosted-bound stage may carry
COST_MS = {'S': 300, 'M': 800, 'L': 2000}   # UNMEASURED per-unit estimates until the dry-run database records 'ms'
OVERHEAD_MS, APPLY_MS, RACE_HOLD_MS = 1500, 5000, 3000   # UNMEASURED: guard + fixtures + rollback part; in-call apply; hold
RESULT_MARKER = 'M4271_RESULT'
SESSION_ENDING = re.compile(r'(?i)\b(transaction_timeout|idle_in_transaction_session_timeout|idle_session_timeout|pg_terminate_backend)\b')
TRAPS_CANCEL = re.compile(r"(?i)\bWHEN\s+(?:query_canceled|SQLSTATE\s+'57014')")
TRIGGER_DDL = re.compile(r'(?i)\b(?:DROP\s+TRIGGER|DISABLE\s+TRIGGER)\b')
assert CUT_AFTER_S < STAGE_BOUND_S and GUARD_BOUND_S + STAGE_BOUND_S <= CALL_LIMIT_S

# ------------------------------------------------------------------------------------------------ stages (from model.py)
STAGES = ['fixtures', 'structure'] + [f'controls-{i}' for i in range(1, 7)] + [f'mutants-{i}' for i in range(1, 7)] \
    + [f'races-{i}' for i in range(1, 6)]
assert set(M.STAGE_UNITS) == set(STAGES) | {'static'}, sorted(set(M.STAGE_UNITS) ^ (set(STAGES) | {'static'}))


def is_race(stage):
    return stage.startswith('races-')


def is_mutants(stage):
    return stage.startswith('mutants-')


def files_of(stage):
    """{relative file: mode} of one stage"""
    if is_race(stage):
        return {f'races/{stage}-a.sql': f'{stage}-a', f'races/{stage}-b.sql': f'{stage}-b'}
    return {f'harness-m1-{stage}.sql': stage}


def units_of(stage, stage_units=None):
    su = M.STAGE_UNITS if stage_units is None else stage_units
    return list(su[stage]) + ([M.NEG] if is_mutants(stage) else [])


def flags(uid):
    return M.PLANNED[uid][3] if uid in M.PLANNED else ()


def estimate_ms(stage, stage_units=None):
    su = M.STAGE_UNITS if stage_units is None else stage_units
    est = OVERHEAD_MS + sum(COST_MS[M.PLANNED[u][2]] for u in su[stage] if u in M.PLANNED)
    if is_mutants(stage):
        est += COST_MS['S']   # the negative control
    if 'apply' in M.STAGE_LOCKS[stage] or any('in_call_apply' in flags(u) for u in su[stage]):
        est += APPLY_MS
    if is_race(stage):
        est += RACE_HOLD_MS
    return est


def stage_class(stage, stage_units=None):
    """the class of the stage's call on the hosted test database (coordinator ruling D)"""
    su = M.STAGE_UNITS if stage_units is None else stage_units
    if stage in M.DRY_RUN_ONLY_BY_RULING or any('drops_trigger' in flags(u) for u in su[stage]):
        return 'DRY-RUN ONLY'
    if is_race(stage):
        return '3'   # two-session race
    if 'apply' in M.STAGE_LOCKS[stage] or any('in_call_apply' in flags(u) for u in su[stage]):
        return '3'   # an in-call M1 rollback/apply holds table locks to the final RAISE
    if M.STAGE_LOCKS[stage] == ['reads']:
        return '1'
    return '2'


CLASS_TEXT = {
    '1': 'class 1 (reads only)',
    '2': 'class 2 (rolled back; proven on the dry-run database first; row locks only)',
    '3': 'class 3 (before-note and the coordinator\'s answer first)',
    'DRY-RUN ONLY': 'DRY-RUN DATABASE ONLY (its guard refuses the hosted test database)',
}


# ------------------------------------------------------------------------------------------------ the stage text
def guard(dry_run_only):
    marker = (REFUSE_HOSTED + f"""  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {NAS_MARKER}) THEN
    RAISE EXCEPTION 'harness-m1 refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)';
  END IF;
""") if dry_run_only else f"""  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN
    RAISE EXCEPTION 'harness-m1 refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
"""
    return f"""DO $guard4271m1$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'harness-m1 refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
{marker}END
$guard4271m1$;
"""


def cut_check(label):
    return f"""  IF NOT cut AND clock_timestamp() - now() > interval '{CUT_AFTER_S} seconds' THEN   /*CUT:check*/
    cut := true;
    r := r || jsonb_build_object('cut', jsonb_build_object('before', '{label}', 'elapsed_ms', round(extract(epoch FROM clock_timestamp() - now()) * 1000)::int));
  END IF;
"""


def unit(uid, marker='UNIT'):
    """one unit of work: the cut check, then (unless cut) the unit in its own subtransaction, undone; its record carries
    res and ms. QUERY_CANCELED (57014) is not caught by WHEN OTHERS: the statement bound ends the whole call."""
    return f"""  -- {uid}
{cut_check(uid)}  IF cut THEN
    r := r || jsonb_build_object('unit:{uid}', jsonb_build_object('not_run', true));
  ELSE
    t_u := clock_timestamp();
    res := NULL;
    BEGIN   /*{marker}:{uid}*/
{UNIT_BODY}      RAISE EXCEPTION 'undo-unit';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM <> 'undo-unit' THEN res := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300); END IF;
    END;
    r := r || jsonb_build_object('unit:{uid}', jsonb_build_object('res', res, 'ms', round(extract(epoch FROM clock_timestamp() - t_u) * 1000)::int));
  END IF;
"""


def header(name, stage, mode, cls, est, what):
    locks = '; '.join(M.LOCKS[k] for k in M.STAGE_LOCKS[stage])
    return f"""-- {name} (generated by {REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a rollback and must never be run on production.
-- BACKLOG-4272 M1 ({VERSION}), stage {stage}, call {mode}: {what}
-- SCAFFOLD: each unit below is a placeholder until this stage is built; its report reads NOT OK until then.
-- Hosted test database: {CLASS_TEXT[cls]}.
-- Estimated dry-run time {est} ms (budget {STAGE_BUDGET_MS} ms; UNMEASURED).
-- Bounds (error-level only): statement_timeout {GUARD_BOUND_S}s for the guard and {STAGE_BOUND_S}s for the stage statement
-- (a statement past it is cancelled with 57014: the call rolls back and that error is the answer); no unit starts after
-- {CUT_AFTER_S} s of the call; the rollback part and the final RAISE run after a cut. lock_timeout 3s.
-- Locks until the call ends: {locks}.
-- ONE call that ends in RAISE {RESULT_MARKER}, so nothing persists. Read with: gen.py report <out> {mode}
"""


def stage_text(stage, name, mode, units, dry_run_only, cls, est, what, hold=False):
    body = ''.join(unit(u, 'HOLD' if hold else 'UNIT') for u in units)
    return (header(name, stage, mode, cls, est, what)
            + "SET LOCAL lock_timeout = '3s';\n"
            + f"SET LOCAL statement_timeout = '{GUARD_BOUND_S}s';\n"
            + guard(dry_run_only)
            + f"SET LOCAL statement_timeout = '{STAGE_BOUND_S}s';\n"
            + f"""DO $stage4271m1$
DECLARE
  r jsonb := jsonb_build_object('mode', '{mode}', 'scaffold', true);
  res text;
  cut boolean := false;
  t_u timestamptz;
BEGIN
  r := r || jsonb_build_object('t_start', clock_timestamp(),
    'ledger_m1', (SELECT count(*) FROM supabase_migrations.schema_migrations WHERE version = '{VERSION}'));
{body}  -- the rollback part: runs after the units whether or not the call was cut   /*ROLLBACK:part*/
  r := r || jsonb_build_object('rollback_part', 'PLACEHOLDER');
  r := r || jsonb_build_object('t_end', clock_timestamp());
  RAISE EXCEPTION '{RESULT_MARKER} %', r;
END $stage4271m1$;
""")


WHAT = {
    'fixtures': 'the fixture alone (users fx4271-owner, fx4271-foreign; deals D, E; messages M0, M1, M2, files, blobs).',
    'structure': 'the post-check and the catalogue facts of the applied M1 (reads only).',
    'controls-1': 'R1 turn-off, R2 daily purge, R2b (x 0/1/2 links; converted and new-writer rows).',
    'controls-2': 'R3 delete for good, R4 account deletion (fx4271-deleted).',
    'controls-3': 'R5 table half, R6/R6b/R6c erase, R7 sweep and its negatives.',
    'controls-4': 'R9 tombstone, C-I1 orphan half, C-I2, C-I2b, C-I5, C-T1, the retired tables refuse writes.',
    'controls-5': 'conversion C-C1..C-C5 and C-D2 (M1 rolled back and re-applied inside the call).',
    'controls-6': 'second send of the apply file (23505), rollback then re-apply.',
    'races-a': 'session A: holds its locks for at most 3 s, then ends in its RAISE.',
    'races-b': 'session B: the race outcome under lock_timeout.',
}


def build(stage_units=None):
    """{relative file: text} for every stage file"""
    out = {}
    for stage in STAGES:
        cls, est = stage_class(stage, stage_units), estimate_ms(stage, stage_units)
        dro = cls == 'DRY-RUN ONLY'
        units = units_of(stage, stage_units)
        if is_race(stage):
            (fa, ma), (fb, mb) = files_of(stage).items()
            out[fa] = stage_text(stage, os.path.basename(fa), ma, [f'{stage}-hold'], dro, cls, est, WHAT['races-a'], hold=True)
            out[fb] = stage_text(stage, os.path.basename(fb), mb, units, dro, cls, est, WHAT['races-b'])
        else:
            (f, mode), = files_of(stage).items()
            what = WHAT.get(stage, f'mutants call: {len(units) - 1} mutants and the negative control {M.NEG}, each proven installed, every control of the stage under each.')
            out[f] = stage_text(stage, os.path.basename(f), mode, units, dro, cls, est, what)
    return out


HARNESSES = build()
MODE_OF = {f: m for s in STAGES for f, m in files_of(s).items()}
STAGE_OF_MODE = {m: s for s in STAGES for m in files_of(s).values()}
MODES = list(STAGE_OF_MODE)


# ------------------------------------------------------------------------------------------------ the checks
def bound_values(t):
    """[(statement start, statement_timeout in force, in seconds, or None)] for every top-level statement of t that is
    not a SET of statement_timeout or lock_timeout (call_shape's split skips comments, literals and dollar bodies)"""
    out, cur = [], None
    for st in call_shape.statements(t):
        m = re.match(r"(?is)^SET\s+LOCAL\s+statement_timeout\s*=\s*'(\d+)s'$", st.strip())
        if m:
            cur = int(m.group(1))
            continue
        if re.match(r"(?is)^SET\s+LOCAL\s+lock_timeout\s*=\s*'\d+s'$", st.strip()):
            continue
        out.append((st[:40], cur))
    return out


def literal_lengths(t):
    """the length of every single-quoted literal of t, with -- and /* */ comments skipped (an apostrophe in a comment
    does not open a literal). Dollar-quoted bodies are scanned as code, so a literal inside a DO block is measured."""
    out, i, n = [], 0, len(t)
    while i < n:
        if t.startswith('--', i):
            j = t.find('\n', i)
            i = n if j < 0 else j
        elif t.startswith('/*', i):
            j = t.find('*/', i + 2)
            i = n if j < 0 else j + 2
        elif t[i] == "'":
            j, k = i + 1, 0
            while j < n:
                if t[j] == "'":
                    if t[j + 1:j + 2] == "'":
                        j, k = j + 2, k + 1
                        continue
                    break
                j, k = j + 1, k + 1
            out.append(k)
            i = j + 1
        else:
            i += 1
    return out


def stage_problems(h, stage_units=None):
    """the stage rules on {relative file: text}"""
    p = []
    for f, t in sorted(h.items()):
        mode = MODE_OF.get(f)
        if mode is None:
            p.append(f'{f}: not a stage file of this folder')
            continue
        stage = STAGE_OF_MODE[mode]
        dro = stage_class(stage, stage_units) == 'DRY-RUN ONLY'
        if not t.startswith(f'-- {os.path.basename(f)} ') or [c for c in t if ord(c) > 126 or (ord(c) < 32 and c != '\n')]:
            p.append(f'{f}: header, or a character outside printable ASCII')
        p += [f'{f}: call shape: {x}' for x in call_shape.rolled_back(t)]
        # the guard: first statement after the bounds, exactly once
        bv = bound_values(t)
        if not bv or not bv[0][0].startswith('DO $guard4271m1$') or t.count('DO $guard4271m1$') != 1:
            p.append(f'{f}: the guard is not the first statement, exactly once')
        if dro:
            if t.count(REFUSE_HOSTED) != 1 or t.count('/*REFUSE:hosted*/') != 1 or t.count(NAS_MARKER) != 1 or HOSTED_MD5 in t:
                p.append(f'{f}: DRY-RUN ONLY stage without the dry-run-only guard (refuse the hosted marker, require the dry-run marker)')
        else:
            if t.count(HOSTED_MD5) != 1 or t.count(GUARD_B) != 1 or 'REFUSE:hosted' in t or NAS_MARKER in t:
                p.append(f'{f}: hosted-bound stage without exactly one test database marker (one occurrence, so a dry-run substitution is one)')
        # the bounds: error-level only; every statement bounded; the worst case within the call limit
        if SESSION_ENDING.search(t):
            p.append(f'{f}: a session-ending limit ({SESSION_ENDING.search(t).group(1)}): bounds are error-level only')
        if TRAPS_CANCEL.search(t):
            p.append(f'{f}: a handler that catches 57014 (the statement bound must end the call)')
        if [s for s, v in bv if v is None]:
            p.append(f'{f}: a statement runs without a statement_timeout: {[s for s, v in bv if v is None][0]!r}')
        worst = sum(v or 0 for _s, v in bv)
        if worst > CALL_LIMIT_S:
            p.append(f'{f}: worst case {worst} s over the call limit {CALL_LIMIT_S} s')
        lt = t.find("SET LOCAL lock_timeout = '3s';\n")
        if lt < 0 or lt > t.find('DO $guard4271m1$'):
            p.append(f'{f}: lock_timeout 3s is not set before the guard')
        work = [(s, v) for s, v in bv if not s.startswith('DO $guard4271m1$')]
        if len(work) != 1 or not work[0][0].startswith('DO $stage4271m1$') or work[0][1] != STAGE_BOUND_S:
            p.append(f'{f}: after the guard there must be exactly one statement, the stage block, under statement_timeout {STAGE_BOUND_S}s')
        g = [v for s, v in bv if s.startswith('DO $guard4271m1$')]
        if g and (g[0] or 99) > GUARD_BOUND_S:
            p.append(f'{f}: the guard runs under a statement_timeout above {GUARD_BOUND_S}s')
        # the units: each preceded by the cut check; the threshold below the stage bound
        n_units = len(re.findall(r'/\*(?:UNIT|HOLD):[\w-]+\*/', t))
        cuts = [int(x) for x in re.findall(r"interval '(\d+) seconds' THEN   /\*CUT:check\*/", t)]
        if t.count('/*CUT:check*/') != n_units or len(cuts) != n_units or not n_units:
            p.append(f'{f}: not every unit is preceded by the cut check ({len(cuts)} checks, {n_units} units)')
        stage_bound = work[0][1] if work and work[0][1] else 0
        if [c for c in cuts if c != CUT_AFTER_S or c >= stage_bound]:
            p.append(f'{f}: a cut threshold that is not {CUT_AFTER_S} s, below the stage bound ({stage_bound} s): {sorted(set(cuts))}')
        rb, last_unit, res = t.find('/*ROLLBACK:part*/'), t.rfind('/*CUT:check*/'), t.find(f"RAISE EXCEPTION '{RESULT_MARKER} %'")
        if t.count('/*ROLLBACK:part*/') != 1 or not (last_unit < rb < res):
            p.append(f'{f}: the rollback part is not once, after the last unit and before the final RAISE')
        if t.count(f"RAISE EXCEPTION '{RESULT_MARKER} %'") != 1:
            p.append(f'{f}: not exactly one final RAISE {RESULT_MARKER}')
        # what may not go to the hosted test database
        if not dro:
            if TRIGGER_DDL.search(t):
                p.append(f'{f}: a trigger dropped or disabled in a hosted-bound stage')
            big = [int(x) for x in re.findall(r'repeat\((?:[^()]|\([^()]*\))*?,\s*(\d+)\)', t) if int(x) > HOSTED_BODY_MAX]
            lit = max(literal_lengths(t), default=0)
            if big or lit > HOSTED_BODY_MAX:
                p.append(f'{f}: a body above {HOSTED_BODY_MAX} characters in a hosted-bound stage')
    return p


def text_units(h):
    """{stage: [unit ids read out of the generated text]} (HOLD units of race session A are not planned ids)"""
    out = {}
    for f, t in h.items():
        if f in MODE_OF:
            out.setdefault(STAGE_OF_MODE[MODE_OF[f]], []).extend(re.findall(r'/\*UNIT:([\w-]+)\*/', t))
    return out


def partition_problems(planned=None, stage_units=None, h=None):
    """every planned id in exactly one stage (data), no stage naming anything else, every stage's text holding exactly
    its units (plus the negative control in a mutants stage), and every estimate within the budget"""
    planned = M.PLANNED if planned is None else planned
    su = M.STAGE_UNITS if stage_units is None else stage_units
    h = HARNESSES if h is None else h
    p = []
    seen = [u for s in su for u in su[s]]
    for u in planned:
        n = seen.count(u)
        if n != 1:
            p.append(f'partition: {u} is in {n} stages (want 1)')
    for u in sorted(set(seen) - set(planned)):
        p.append(f'partition: {u} is not a planned id')
    for s in su:
        for u in su[s]:
            if u in planned and planned[u][0] == 'static' and s != 'static':
                p.append(f'partition: the static check {u} is in database stage {s}')
            if u in planned and planned[u][0] != 'static' and s == 'static':
                p.append(f'partition: {u} is a database unit listed as static')
            if u in planned and planned[u][0] == 'mutant' and not (is_mutants(s) or is_race(s)):
                p.append(f'partition: the mutant {u} is in {s}, not a mutants or races stage')
    tu = text_units(h)
    for s in STAGES:
        want = sorted(units_of(s, su)) if s in su else []
        got = sorted(tu.get(s, []))
        if got != want:
            p.append(f'partition: the text of {s} holds {sorted(set(got) ^ set(want))} differently from its stage list')
        if s in su and estimate_ms(s, su) > STAGE_BUDGET_MS:
            p.append(f'partition: {s} is estimated at {estimate_ms(s, su)} ms (budget {STAGE_BUDGET_MS} ms): split it')
    return p


# ------------------------------------------------------------------------------------------------ README and facts
CALL_CLASSES = {f: 'rolled_back' for f in HARNESSES if '/' not in f}


def readme():
    rows = []
    for s in STAGES:
        cls = stage_class(s)
        units = ', '.join(f'`{u}`' for u in units_of(s))
        rows.append(f"| {s} | {', '.join(f'`{f}`' for f in files_of(s))} | {CLASS_TEXT[cls]} | {estimate_ms(s)} | "
                    f"{'; '.join(M.LOCKS[k] for k in M.STAGE_LOCKS[s])} | {units} |")
    static = ', '.join(f'`{u}`' for u in M.STAGE_UNITS['static'])
    classes = '\n'.join(f'| `{f}` | rolled_back | one call; ends in its result RAISE, so nothing persists |' for f in sorted(CALL_CLASSES))
    races = '\n'.join(f'| `{f}` | rolled_back | one call (one session of a race); ends in its result RAISE |' for f in sorted(HARNESSES) if '/' in f)
    return f"""# BACKLOG-4272 (K1): harness of migration {VERSION} (message layout, M1)

**SCAFFOLD.** Every stage file below has its real guard, its bounds, its cut checks, its rolled-back call shape and its
final RAISE. Each unit of work is a placeholder (`lib/unit-placeholder.sql`) until its stage is built, and `gen.py
report` reads every placeholder as `NOT OK`. The migration, its apply and rollback files, `dryrun-foreign-rows.sql` and
the production post-check are not written yet.

**Generated by `gen.py`; do not hand-edit** this README, the stage files or `catalog-facts.json`. `model.py` (the
planned ids and their stages) and `lib/` are its sources.

- `python3 gen.py check`: fails when a generated file is stale, a stage rule is red, the partition is red, or the call
  classes differ (through `../backlog-4263-sync2-t/call_shape.py`).
- `python3 gen.py selftest`: mutates the generated texts and the stage data; each mutation must turn a check red; then
  the reporter and the verdict on canned outputs. `python3 gen.py selftest --control-green-ok` must exit 1.
- `python3 gen.py report <out> <mode>`: one call's output. The last line is `OK <mode> ...` (exit 0), `CUT <mode> ...`
  (exit 2: the call stopped starting units at its {CUT_AFTER_S} s check, or was cancelled at its {STAGE_BOUND_S} s statement bound
  with 57014; not judged; never re-sent: a finer split is a new commit) or `NOT OK <mode> ...` (exit 1).
- `python3 gen.py verdict <out>...`: several outputs. Every stage of each family given (fixtures, structure,
  controls, mutants, races) must be present exactly once; `OK verdict` only when every one reads OK; any CUT and no
  NOT OK reads `CUT verdict`.

## Rules every stage file follows (checked by `gen.py check`)

1. `SET LOCAL lock_timeout = '3s'` and `SET LOCAL statement_timeout = '{GUARD_BOUND_S}s'`, then the guard as the first statement
   that does anything. The guard reads only: it refuses when the production tracker has rows; a hosted-bound stage
   requires the test database's marker row (one occurrence in the file, so a dry run substitutes it once); a DRY-RUN ONLY
   stage refuses the hosted test database by its marker (written split, so no substitution reaches it) and requires the
   dry-run database's marker.
2. `SET LOCAL statement_timeout = '{STAGE_BOUND_S}s'`, then exactly one statement: the stage block. Bounds are error-level only: a
   statement past its bound is cancelled with 57014, an ordinary error (the call rolls back and the error is the
   answer). Worst case {GUARD_BOUND_S} s + {STAGE_BOUND_S} s, within {CALL_LIMIT_S} s. No file sets a session-ending limit
   (`transaction_timeout`, `idle_in_transaction_session_timeout`, `idle_session_timeout`), and no handler catches 57014.
3. Each unit is preceded by a check that starts no unit once the call has run {CUT_AFTER_S} s (the rest are recorded
   `not_run` and the result carries `cut`); each unit runs in its own subtransaction and is undone; it records `res` and
   `ms`.
4. The rollback part runs after the units whether or not the call was cut; then the final `RAISE {RESULT_MARKER}`, so
   nothing persists.
5. A hosted-bound stage drops or disables no trigger and carries no literal above {HOSTED_BODY_MAX} characters.
6. Every planned id (`model.PLANNED`) is in exactly one stage (`model.STAGE_UNITS`), and each stage file holds exactly
   its units; each stage is estimated at most {STAGE_BUDGET_MS} ms on the dry-run database.

## Stages

Class on the hosted test database (coordinator ruling D): **1** read-only; **2** rolled back, proven on the dry-run
database first, row locks only; **3** needs a before-note and the coordinator's answer (two-session races; every stage
with an in-call M1 rollback or apply, which holds table locks to its final RAISE); **DRY-RUN ONLY** (every mutants stage,
controls-6, any stage that drops a trigger or carries a body above {HOSTED_BODY_MAX} characters). Estimates are in ms on the
dry-run database and UNMEASURED.

| Stage | Files | Class | Estimate (ms, budget {STAGE_BUDGET_MS}) | May lock until its RAISE | Units |
|---|---|---|---|---|---|
{chr(10).join(rows)}

Static checks (no database; `gen.py check` and `broker-portal/__tests__/migrations/message-layout-4271.test.ts`, once the
migration is written): {static}.

Fixture users (invented, created and deleted inside each rolled-back call): `fx4271-owner`, `fx4271-foreign`, and in
controls-2 `fx4271-deleted`.

## Call classes

What each `.sql` file in this folder is when it is sent. `gen.py check` compares this table with its own list.

| File | Class | Sent as |
|---|---|---|
{classes}

Race sessions (`races/`, one call each; the two sessions of a race run at the same time):

| File | Class | Sent as |
|---|---|---|
{races}
"""


def facts():
    f = {'version': VERSION, 'scaffold': True,
         'rules': {'call_limit_s': CALL_LIMIT_S, 'guard_bound_s': GUARD_BOUND_S, 'stage_bound_s': STAGE_BOUND_S,
                   'cut_after_s': CUT_AFTER_S, 'stage_budget_ms': STAGE_BUDGET_MS, 'hosted_body_max': HOSTED_BODY_MAX},
         'planned': {u: {'kind': v[0], 'plan': v[1], 'cost': v[2], 'flags': list(v[3])} for u, v in M.PLANNED.items()},
         'stages': {s: {'class': stage_class(s), 'estimate_ms': estimate_ms(s), 'units': units_of(s), 'files': list(files_of(s))}
                    for s in STAGES},
         'static': M.STAGE_UNITS['static'],
         'files': {f'{REL}/{k}': md5(v) for k, v in sorted(HARNESSES.items())}}
    return json.dumps(f, indent=2) + '\n'


OUTS = {**{f'{REL}/{k}': v for k, v in HARNESSES.items()}, f'{REL}/README.md': readme()}
OUTS[f'{REL}/catalog-facts.json'] = facts()


# ------------------------------------------------------------------------------------------------ reporter
def stmt_timeout(raw):
    """'ok' when raw is one 'kt-sql: HTTP 400' answer whose message is ERROR 57014 canceling statement due to statement
    timeout (envelope as recorded in ../backlog-4244/results-2026-11-14.txt:7427); else what was found"""
    lines = raw.replace('\r\n', '\n').split('\n')
    http = [l.strip() for l in lines if l.startswith('kt-sql: HTTP')]
    if http != ['kt-sql: HTTP 400']:
        return f'HTTP lines {http or "none"}'
    try:
        msg = json.loads('\n'.join(l for l in lines if not l.startswith('kt-sql: ')).strip())['message']
    except (ValueError, KeyError, TypeError):
        return 'no JSON error envelope'
    return 'ok' if re.match(r'^(?:Failed to run sql query: )?ERROR:  57014: canceling statement due to statement timeout', msg) else 'other'


def transport(raw):
    """(problem or None, result object): exactly one 'kt-sql: HTTP 400' line; the message is
    'ERROR:  P0001: M4271_RESULT {...}' with the JSON closing right before CONTEXT"""
    lines = raw.replace('\r\n', '\n').split('\n')
    http = [l.strip() for l in lines if l.startswith('kt-sql: HTTP')]
    if http != ['kt-sql: HTTP 400']:
        note = ' (HTTP 200: the call COMMITTED, an incident: stop)' if 'kt-sql: HTTP 200' in http else ''
        return f'transport: expected exactly one "kt-sql: HTTP 400" line, got {http or "none"}{note}', None
    try:
        msg = json.loads('\n'.join(l for l in lines if not l.startswith('kt-sql: ')).strip())['message']
    except (ValueError, KeyError, TypeError):
        return 'transport: no JSON error envelope', None
    m = re.match(r'^(?:Failed to run sql query: )?ERROR:  ([0-9A-Z]{5}): ', msg)
    if not m:
        return 'transport: the message does not start with an ERROR and its SQLSTATE', None
    if m.group(1) != 'P0001':
        return f'transport: SQLSTATE {m.group(1)} (only P0001, the stage RAISE, is a result)', None
    rest = msg[m.end():]
    if not rest.startswith(RESULT_MARKER + ' '):
        return 'transport: the message is not ' + RESULT_MARKER + ': ' + rest[:160].replace('\n', ' '), None
    try:
        res, end = json.JSONDecoder().raw_decode(rest[len(RESULT_MARKER) + 1:])
    except ValueError as e:
        return f'transport: {RESULT_MARKER} is not complete JSON ({e})', None
    if not rest[len(RESULT_MARKER) + 1 + end:].startswith('\nCONTEXT:'):
        return 'transport: the JSON does not close right before CONTEXT', None
    return None, res


def expected_units(mode):
    stage = STAGE_OF_MODE[mode]
    return [f'{stage}-hold'] if mode.endswith('-a') and is_race(stage) else units_of(stage)


def unit_good(uid, rec):
    res = str(rec.get('res'))
    if uid == M.NEG:
        return res == 'NOT_APPLIED'
    kind = M.PLANNED[uid][0] if uid in M.PLANNED else 'hold'
    if kind == 'mutant':
        return res == 'CAUGHT'
    if kind == 'hold':
        return res.startswith('HELD')
    return res.startswith('PASS')


def report(raw, mode):
    """(lines, verdict) for one call; verdict is 'OK', 'CUT' or 'NOT OK'"""
    if mode not in MODES:
        return [f'NOT OK {mode}: unknown mode (one of {", ".join(MODES)})'], 'NOT OK'
    if 'kt-sql: HTTP 200' in raw:
        return [f'NOT OK {mode}: HTTP 200: the call COMMITTED, an incident: stop'], 'NOT OK'
    if stmt_timeout(raw) == 'ok':
        return [f'CUT {mode}: cancelled at its {STAGE_BOUND_S} s statement bound (57014); everything rolled back; no result; '
                'not judged; do not re-send (a finer split is a new commit)'], 'CUT'
    if '25P04' in raw or 'terminating connection' in raw:
        return [f'NOT OK {mode}: ended by a session-ending limit, which these files do not set: stop and report'], 'NOT OK'
    prob, res = transport(raw)
    if prob:
        return [f'NOT OK {mode}: {prob}'], 'NOT OK'
    if not isinstance(res, dict) or res.get('mode') != mode:
        return [f'NOT OK {mode}: the result is from another call ({res.get("mode") if isinstance(res, dict) else None})'], 'NOT OK'
    out, bad, not_run = [f'mode: {mode}'], 0, 0
    if res.get('scaffold') is not False:
        out.append('PLACEHOLDER the stage is a scaffold: its units are placeholders, so there is no result')
        bad += 1
    for uid in expected_units(mode):
        rec = res.get('unit:' + uid)
        if not isinstance(rec, dict):
            out.append(f'MISSING {uid}')
            bad += 1
        elif rec.get('not_run') is True:
            out.append(f'NOT_RUN {uid} (after the cut)')
            not_run += 1
        elif str(rec.get('res')) == 'PLACEHOLDER':
            out.append(f'PLACEHOLDER {uid}')
            bad += 1
        elif unit_good(uid, rec):
            out.append(f"GOOD {uid} {str(rec.get('res'))[:120]} ms={rec.get('ms')}")
        else:
            out.append(f"BAD  {uid} {str(rec.get('res'))[:300]} ms={rec.get('ms')}")
            bad += 1
    extra = sorted(k for k in res if k.startswith('unit:') and k[5:] not in expected_units(mode))
    if extra:
        out.append(f'BAD  units not of this call: {extra}')
        bad += 1
    if res.get('rollback_part') != 'ok':
        out.append(f"BAD  rollback part {res.get('rollback_part')!r}")
        bad += 1
    if res.get('cut') is not None and not not_run:
        out.append('BAD  a cut record but no unit recorded not_run')
        bad += 1
    if not_run and res.get('cut') is None:
        out.append('BAD  units recorded not_run without a cut record')
        bad += 1
    n = len(expected_units(mode))
    if bad:
        out.append(f'NOT OK {mode}: units={n} problems={bad} not_run={not_run}')
        return out, 'NOT OK'
    if res.get('cut') is not None:
        out.append(f"CUT {mode}: no unit started after {CUT_AFTER_S} s ({json.dumps(res.get('cut'))}); units={n} not_run={not_run}; "
                   'not judged; do not re-send (a finer split is a new commit)')
        return out, 'CUT'
    out.append(f'OK {mode}: units={n} problems=0')
    return out, 'OK'


def family(mode):
    s = STAGE_OF_MODE.get(mode, '')
    return s.split('-')[0] if '-' in s else s


def verdict(raws):
    """(lines, verdict) over several outputs: for each family given, every call of it present exactly once"""
    out, by_mode, bad = [], {}, 0
    for i, raw in enumerate(raws, 1):
        mode = None
        if stmt_timeout(raw) != 'ok':
            _p, res = transport(raw)
            mode = res.get('mode') if isinstance(res, dict) else None
        if mode not in MODES:
            out.append(f'output {i}: no stage result to place (cancelled, refused or not a result): give it to `report` with its mode')
            bad += 1
            continue
        by_mode.setdefault(mode, []).append(raw)
    fams = sorted({family(m) for m in by_mode})
    if not raws:
        out.append('no output given')
        bad += 1
    cut = 0
    for fam in fams:
        for mode in [m for m in MODES if family(m) == fam]:
            got = by_mode.get(mode, [])
            if len(got) != 1:
                out.append(f'{mode}: {"MISSING" if not got else f"given {len(got)} times"}')
                bad += 1
                continue
            lines, v = report(got[0], mode)
            out.append(lines[-1])
            bad += v == 'NOT OK'
            cut += v == 'CUT'
    if bad:
        out.append(f'NOT OK verdict: families={",".join(fams) or "-"} problems={bad}')
        return out, 'NOT OK'
    if cut:
        out.append(f'CUT verdict: families={",".join(fams)} cut={cut}; not judged')
        return out, 'CUT'
    out.append(f'OK verdict: families={",".join(fams)} calls={len(by_mode)}')
    return out, 'OK'


# ------------------------------------------------------------------------------------------------ selftest
def report_selftest(green_ok=False):
    env = lambda obj, code='P0001', http='kt-sql: HTTP 400', marker=RESULT_MARKER: (
        json.dumps({'message': f'Failed to run sql query: ERROR:  {code}: {marker} ' + json.dumps(obj) + '\nCONTEXT:  x'}) + f'\n{http}\n')
    # 57014 as the transport returns it (shape transcribed from ../backlog-4244/results-2026-11-14.txt:7427)
    t57 = json.dumps({'message': 'Failed to run sql query: ERROR:  57014: canceling statement due to statement timeout\nCONTEXT:  PL/pgSQL function inline_code_block line 9 at PERFORM\n'}) + '\nkt-sql: HTTP 400\n'
    t25 = json.dumps({'message': 'transport failure: FATAL:  25P04: terminating connection due to transaction timeout'}) + '\nkt-sql: HTTP 599\n'

    def good(mode):
        r = {'mode': mode, 'scaffold': False, 'rollback_part': 'ok', 't_start': 'x', 't_end': 'y'}
        for uid in expected_units(mode):
            kind = 'neg' if uid == M.NEG else (M.PLANNED[uid][0] if uid in M.PLANNED else 'hold')
            r['unit:' + uid] = {'res': {'neg': 'NOT_APPLIED', 'mutant': 'CAUGHT', 'hold': 'HELD 3000 ms'}.get(kind, 'PASS'), 'ms': 5}
        return r
    cases = [(f'{m}: all good', m, env(good(m)), 'OK') for m in MODES]
    m = good('mutants-1'); m['unit:R1m_explicit_message_delete_dropped']['res'] = 'MISSED'
    cases.append(('mutants-1: a mutant not caught', 'mutants-1', env(m), 'OK' if green_ok else 'NOT OK'))
    m = good('mutants-1'); m['unit:' + M.NEG]['res'] = 'APPLIED'
    cases.append(('mutants-1: the negative control applied', 'mutants-1', env(m), 'NOT OK'))
    c = good('controls-1'); c['unit:R1_turn_off']['res'] = 'FAIL: x'
    cases.append(('controls-1: a control fails', 'controls-1', env(c), 'NOT OK'))
    c = good('controls-1'); c['unit:R1_turn_off']['res'] = 'PLACEHOLDER'
    cases.append(('controls-1: a placeholder unit', 'controls-1', env(c), 'NOT OK'))
    c = good('controls-1'); c['scaffold'] = True
    cases.append(('controls-1: the scaffold flag set', 'controls-1', env(c), 'NOT OK'))
    c = good('controls-1'); del c['unit:R2_daily_purge']
    cases.append(('controls-1: a unit missing', 'controls-1', env(c), 'NOT OK'))
    c = good('controls-1'); c['unit:R3_delete_for_good'] = {'res': 'PASS'}
    cases.append(('controls-1: a unit of another stage', 'controls-1', env(c), 'NOT OK'))
    c = good('controls-1'); c['rollback_part'] = 'ERROR 42501'
    cases.append(('controls-1: the rollback part failed', 'controls-1', env(c), 'NOT OK'))
    c = good('controls-3'); c['cut'] = {'before': 'R7_orphan_sweep', 'elapsed_ms': 22050}
    for uid in units_of('controls-3')[4:]:
        c['unit:' + uid] = {'not_run': True}
    cases.append(('controls-3: cut before R7 (the rest not run)', 'controls-3', env(c), 'CUT'))
    c2 = json.loads(json.dumps(c)); c2['unit:R1_turn_off'] = {'res': 'PASS'}
    cases.append(('controls-3: cut, and a unit of another stage', 'controls-3', env(c2), 'NOT OK'))
    c3 = json.loads(json.dumps(c)); del c3['cut']
    cases.append(('controls-3: not_run without a cut record', 'controls-3', env(c3), 'NOT OK'))
    cases.append(('controls-3: cancelled at the statement bound (57014)', 'controls-3', t57, 'CUT'))
    cases.append(('controls-3: ended by a session-ending limit (25P04)', 'controls-3', t25, 'NOT OK'))
    cases.append(('controls-3: HTTP 200 (committed)', 'controls-3', env(good('controls-3'), http='kt-sql: HTTP 200'), 'NOT OK'))
    cases.append(('controls-3: another SQLSTATE', 'controls-3', env(good('controls-3'), code='42501'), 'NOT OK'))
    cases.append(('controls-3: the controls-4 output given', 'controls-3', env(good('controls-4')), 'NOT OK'))
    cases.append(('fixtures: the guard refused', 'fixtures', env({}, marker='harness-m1 refuses to run: TEST DATABASE ONLY (test database marker absent)'), 'NOT OK'))
    cases.append(('races-1-a: the session B output given', 'races-1-a', env(good('races-1-b')), 'NOT OK'))
    cases.append(('an unknown mode', 'mutants', env(good('mutants-1')), 'NOT OK'))
    fails = 0
    for name, mode, raw, want in cases:
        _l, got = report(raw, mode)
        fails += got != want
        print(('ok   ' if got == want else 'FAIL ') + f'report {name}: {got}, expected {want}')
    allm = [env(good(f'mutants-{i}')) for i in range(1, 7)]
    allr = [env(good(m)) for m in MODES if m.startswith('races-')]
    m = good('mutants-2'); m['unit:R6m_cut_dropped_inside_delete']['res'] = 'MISSED'
    missed = [env(m) if i == 1 else r for i, r in enumerate(allm)]
    vcases = [('mutants: all six good', allm, 'OK'), ('mutants: all six, reverse order', allm[::-1], 'OK'),
              ('races: all ten sessions good', allr, 'OK'),
              ('mutants: mutants-6 missing', allm[:-1], 'NOT OK'), ('mutants: mutants-1 given twice', allm + allm[:1], 'NOT OK'),
              ('mutants: a mutant not caught in mutants-2', missed, 'OK' if green_ok else 'NOT OK'),
              ('races: session 3-b missing', [r for r in allr if 'races-3-b' not in r], 'NOT OK'),
              ('mutants: one cancelled at its bound (57014)', allm[:-1] + [t57], 'NOT OK'),
              ('mutants: one cut by its check', [env({**good('mutants-3'), 'cut': {'before': 'R9m_tombstone_without_orphan_call'}, 'unit:R9m_tombstone_without_orphan_call': {'not_run': True}, 'unit:' + M.NEG: {'not_run': True}}) if i == 2 else r for i, r in enumerate(allm)], 'CUT'),
              ('no output', [], 'NOT OK')]
    for name, raws, want in vcases:
        _l, got = verdict(raws)
        fails += got != want
        print(('ok   ' if got == want else 'FAIL ') + f'verdict {name}: {got}, expected {want}')
    return fails


# the rule each selftest mutation must trip (a substring of the problem it must produce), so a case that goes red for
# another reason does not count
WANT_RULE = {
    'the guard removed (hosted-bound stage)': 'test database marker',
    'the guard block removed whole (race session)': 'the guard is not the first statement',
    'the guard moved after the stage block': 'the guard is not the first statement',
    'the statement-level bound removed': 'under statement_timeout',
    'the stage bound raised to 29 s (worst case over 30 s)': 'worst case',
    'the guard bound removed': 'without a statement_timeout',
    'lock_timeout removed': 'lock_timeout 3s is not set',
    'the cut threshold moved past the bound (26 s)': 'below the stage bound',
    'the cut check before one unit removed': 'preceded by the cut check',
    'a session-ending limit added to a hosted-bound stage': 'session-ending limit (transaction_timeout)',
    'an idle-session limit added to a hosted-bound stage': 'session-ending limit (idle_in_transaction_session_timeout)',
    'a handler that catches 57014': 'catches 57014',
    'a DRY-RUN ONLY stage without the refusal': 'without the dry-run-only guard',
    'controls-6 (DRY-RUN ONLY) without the refusal': 'without the dry-run-only guard',
    'a DRY-RUN ONLY stage given the hosted guard': 'without the dry-run-only guard',
    'two marker occurrences in a hosted-bound stage': 'exactly one test database marker',
    'a trigger dropped in a hosted-bound stage': 'trigger dropped or disabled',
    'a body of 250,000 characters in a hosted-bound stage': 'a body above',
    'a plain 250,000-character literal in the second unit of controls-1': 'a body above',
    'a plain 250,000-character literal in the first unit of controls-5': 'a body above',
    'the stage bound lowered below the cut threshold (20 s)': 'below the stage bound (20 s)',
    'a second statement after the stage block': 'is not the last statement',
    'the final RAISE removed (the call would commit)': '0 result blocks',
    'the rollback part removed': 'the rollback part is not once',
    'a unit in two stages (text)': "controls-2 holds ['R1_turn_off']",
    'a unit in no stage (text)': "controls-1 holds ['R2_daily_purge']",
    'a unit in two stages (data)': 'is in 2 stages',
    'a unit in no stage (data)': 'is in 0 stages',
    'a unit in no stage (data and text)': 'is in 0 stages',
    'an id that is not planned': 'is not a planned id',
    'a mutant in a controls stage': 'not a mutants or races stage',
    'a static check in a database stage': 'the static check',
    'controls-5 and controls-6 in one stage (over the budget)': 'controls-5 is estimated at',
    'a trigger-dropping mutant in controls-4': 'controls-4.sql: DRY-RUN ONLY stage without the dry-run-only guard',
}


def _verdict_line(name, pr):
    hit = [x for x in pr if WANT_RULE[name] in x]
    print(('ok   red: ' if hit else 'FAIL not red by its rule: ') + name + (f' -> {hit[0]}' if hit else f' ({len(pr)} other problems)'))
    return 0 if hit else 1


def _replace_once(text, old, new):
    return text.replace(old, new, 1) if text.count(old) >= 1 else None


def selftest(green_ok=False):
    fails = 0
    base = stage_problems(HARNESSES) + partition_problems()
    print(('ok   ' if not base else 'FAIL ') + f'unmutated scaffold green ({len(base)} problems)')
    fails += bool(base)
    hosted_f, dro_f = 'harness-m1-controls-1.sql', 'harness-m1-mutants-1.sql'
    stage_line = f"SET LOCAL statement_timeout = '{STAGE_BOUND_S}s';\n"
    one_cut = f"interval '{CUT_AFTER_S} seconds' THEN   /*CUT:check*/"
    text_cases = [
        ('the guard removed (hosted-bound stage)', hosted_f, f"  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN\n    RAISE EXCEPTION 'harness-m1 refuses to run: TEST DATABASE ONLY (test database marker absent)';\n  END IF;\n", ''),
        ('the guard block removed whole (race session)', 'races/races-2-b.sql', guard(False), ''),
        ('the guard moved after the stage block', 'harness-m1-fixtures.sql', guard(False), ''),
        ('the statement-level bound removed', hosted_f, stage_line, ''),
        ('the stage bound raised to 29 s (worst case over 30 s)', hosted_f, stage_line, "SET LOCAL statement_timeout = '29s';\n"),
        ('the guard bound removed', 'harness-m1-structure.sql', f"SET LOCAL statement_timeout = '{GUARD_BOUND_S}s';\n", ''),
        ('lock_timeout removed', 'harness-m1-structure.sql', "SET LOCAL lock_timeout = '3s';\n", ''),
        ('the cut threshold moved past the bound (26 s)', hosted_f, one_cut, one_cut.replace(f"'{CUT_AFTER_S} seconds'", "'26 seconds'")),
        ('the cut check before one unit removed', 'harness-m1-controls-3.sql', f"  IF NOT cut AND clock_timestamp() - now() > {one_cut}\n", "  IF false THEN\n"),
        ('a session-ending limit added to a hosted-bound stage', hosted_f, stage_line, stage_line + "SET LOCAL transaction_timeout = '30s';\n"),
        ('an idle-session limit added to a hosted-bound stage', 'harness-m1-fixtures.sql', stage_line, stage_line + "SET LOCAL idle_in_transaction_session_timeout = '30s';\n"),
        ('a handler that catches 57014', hosted_f, "    EXCEPTION WHEN OTHERS THEN\n", "    EXCEPTION WHEN query_canceled THEN res := 'x';\n    WHEN OTHERS THEN\n"),
        ('a DRY-RUN ONLY stage without the refusal', dro_f, REFUSE_HOSTED, ''),
        ('controls-6 (DRY-RUN ONLY) without the refusal', 'harness-m1-controls-6.sql', REFUSE_HOSTED, ''),
        ('a DRY-RUN ONLY stage given the hosted guard', 'harness-m1-mutants-4.sql', REFUSE_HOSTED, f"  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN RAISE EXCEPTION 'x'; END IF;\n"),
        ('two marker occurrences in a hosted-bound stage', 'harness-m1-fixtures.sql', '-- ONE call that ends', f'-- marker {HOSTED_MD5}\n-- ONE call that ends'),
        ('a trigger dropped in a hosted-bound stage', hosted_f, "      res := 'PLACEHOLDER';\n", "      DROP TRIGGER x ON public.cloud_messages;\n      res := 'PLACEHOLDER';\n"),
        ('a body of 250,000 characters in a hosted-bound stage', hosted_f, "      res := 'PLACEHOLDER';\n", "      res := repeat('a', 250000);\n"),
        ('a plain 250,000-character literal in the second unit of controls-1', hosted_f, unit('R2_daily_purge'),
         unit('R2_daily_purge').replace("      res := 'PLACEHOLDER';\n", "      res := '" + 'a' * 250000 + "';\n")),
        ('a plain 250,000-character literal in the first unit of controls-5', 'harness-m1-controls-5.sql', unit('CC1_counts_per_owner'),
         unit('CC1_counts_per_owner').replace("      res := 'PLACEHOLDER';\n", "      res := '" + 'a' * 250000 + "';\n")),
        ('the stage bound lowered below the cut threshold (20 s)', hosted_f, stage_line, "SET LOCAL statement_timeout = '20s';\n"),
        ('a second statement after the stage block', hosted_f, 'END $stage4271m1$;\n', 'END $stage4271m1$;\nSELECT 1;\n'),
        ('the final RAISE removed (the call would commit)', hosted_f, f"  RAISE EXCEPTION '{RESULT_MARKER} %', r;\n", ''),
        ('the rollback part removed', hosted_f, '   /*ROLLBACK:part*/', ''),
        ('a unit in two stages (text)', 'harness-m1-controls-2.sql', '  -- the rollback part', unit('R1_turn_off') + '  -- the rollback part'),
        ('a unit in no stage (text)', hosted_f, unit('R2_daily_purge'), ''),
    ]
    for name, f, o_, n_ in text_cases:
        h = dict(HARNESSES)
        if name == 'the guard moved after the stage block':
            t = h[f].replace(o_, '', 1)
            h[f] = t + o_ if t != h[f] else None
        else:
            h[f] = _replace_once(h[f], o_, n_)
        if h[f] is None:
            print(f'FAIL MUTATION NOT APPLIED {name}')
            fails += 1
            continue
        print(f'MUTATION APPLIED {name}')
        fails += _verdict_line(name, stage_problems(h) + partition_problems(h=h))
    victim, other = 'R2b_purge_keeps_message_with_other_live_link', 'controls-2'
    su = lambda **kw: {**M.STAGE_UNITS, **kw}
    data_cases = [
        ('a unit in two stages (data)', su(**{other: M.STAGE_UNITS[other] + [victim]}), None),
        ('a unit in no stage (data)', su(**{'controls-1': [u for u in M.STAGE_UNITS['controls-1'] if u != victim]}), None),
        ('a unit in no stage (data and text)', su(**{'controls-1': [u for u in M.STAGE_UNITS['controls-1'] if u != victim]}), 'rebuild'),
        ('an id that is not planned', su(**{'controls-1': M.STAGE_UNITS['controls-1'] + ['ZZ_unplanned']}), None),
        ('a mutant in a controls stage', su(**{'controls-1': M.STAGE_UNITS['controls-1'] + ['PCm_fourth_function_names_retired_table'],
                                               'mutants-6': ['CT1m_todo_history_delete_dropped']}), 'rebuild'),
        ('a static check in a database stage', su(**{'structure': M.STAGE_UNITS['structure'] + ['FKL_cross_table_keys_last'],
                                                     'static': [u for u in M.STAGE_UNITS['static'] if u != 'FKL_cross_table_keys_last']}), 'rebuild'),
        ('controls-5 and controls-6 in one stage (over the budget)', su(**{'controls-5': M.STAGE_UNITS['controls-5'] + M.STAGE_UNITS['controls-6'],
                                                                           'controls-6': []}), 'rebuild'),
    ]
    for name, sux, mode in data_cases:
        h = build(sux) if mode == 'rebuild' else HARNESSES
        print(f'MUTATION APPLIED {name}')
        fails += _verdict_line(name, partition_problems(stage_units=sux, h=h) + stage_problems(h, sux))
    # a trigger-dropping mutant moved into a hosted-bound stage: the stage becomes DRY-RUN ONLY by data, and its text
    # (generated with the hosted guard) is then red
    sux = su(**{'controls-4': M.STAGE_UNITS['controls-4'] + ['CI2m_scope_gate_trigger_dropped'],
                'mutants-4': [u for u in M.STAGE_UNITS['mutants-4'] if u != 'CI2m_scope_gate_trigger_dropped']})
    print('MUTATION APPLIED a trigger-dropping mutant in controls-4 with the hosted guard kept')
    fails += _verdict_line('a trigger-dropping mutant in controls-4', stage_problems(HARNESSES, sux) + partition_problems(stage_units=sux))
    fails += report_selftest(green_ok)
    print('selftest: OK' if fails == 0 else f'selftest: {fails} FAILED')
    return 1 if fails else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['check']:
        bad = []
        if not call_shape.gen_check(HERE, {'harness-m1-fixtures.sql': 'rolled_back', 'harness-m1-structure.sql': 'rolled_back', 'harness-m1-controls-1.sql': 'rolled_back', 'harness-m1-controls-2.sql': 'rolled_back', 'harness-m1-controls-3.sql': 'rolled_back', 'harness-m1-controls-4.sql': 'rolled_back', 'harness-m1-controls-5.sql': 'rolled_back', 'harness-m1-controls-6.sql': 'rolled_back', 'harness-m1-mutants-1.sql': 'rolled_back', 'harness-m1-mutants-2.sql': 'rolled_back', 'harness-m1-mutants-3.sql': 'rolled_back', 'harness-m1-mutants-4.sql': 'rolled_back', 'harness-m1-mutants-5.sql': 'rolled_back', 'harness-m1-mutants-6.sql': 'rolled_back'}):
            bad.append('call shape (folder)')
        if CALL_CLASSES != {f'harness-m1-{s}.sql': 'rolled_back' for s in STAGES if not is_race(s)}:
            bad.append('CALL_CLASSES differ from the classes written in check')
        disk = {k: open(os.path.join(REPO, k), encoding='utf-8').read() for k in OUTS if os.path.exists(os.path.join(REPO, k))}
        on_disk = {k[len(REL) + 1:]: v for k, v in disk.items() if k[len(REL) + 1:] in HARNESSES}
        sp = stage_problems(on_disk) + stage_problems(HARNESSES) + partition_problems() + partition_problems(h=on_disk)
        for x in sp:
            print('STAGE ' + x)
        bad += ['stage rules'] if sp else []
        stale = [k for k in OUTS if disk.get(k) != OUTS[k]]
        races_dir = os.path.join(HERE, 'races')
        extra = sorted(f for f in (os.listdir(races_dir) if os.path.isdir(races_dir) else []) if f'races/{f}' not in HARNESSES)
        if extra:
            bad.append(f'races/ files not generated here: {extra}')
        print(f"stages {len(STAGES)} ({len(HARNESSES)} files); planned ids {len(M.PLANNED)} "
              f"({sum(1 for v in M.PLANNED.values() if v[0] == 'mutant')} mutants, {len(M.STAGE_UNITS['static'])} static); "
              f"estimates max {max(estimate_ms(s) for s in STAGES)} ms (budget {STAGE_BUDGET_MS})")
        for s in STAGES:
            print(f'  {s:11} class {stage_class(s):12} est {estimate_ms(s):5} ms  units {len(units_of(s))}')
        print('differs: ' + ', '.join(stale) if stale else 'all generated files match')
        if bad:
            print('NOT OK: ' + '; '.join(bad))
        sys.exit(1 if stale or bad else 0)
    if a[:1] == ['selftest']:
        sys.exit(selftest(green_ok=a[1:2] == ['--control-green-ok']))
    if a[:1] == ['report']:
        lines, v = report(open(a[1], encoding='utf-8').read(), a[2] if len(a) > 2 else '')
        print('\n'.join(lines))
        sys.exit({'OK': 0, 'CUT': 2}.get(v, 1))
    if a[:1] == ['verdict']:
        lines, v = verdict([open(f, encoding='utf-8').read() for f in a[1:]])
        print('\n'.join(lines))
        sys.exit({'OK': 0, 'CUT': 2}.get(v, 1))
    if a:
        raise SystemExit(f'unknown arguments {a}')
    _sp = stage_problems(HARNESSES) + partition_problems()
    if _sp:
        raise SystemExit('STAGE CHECKS RED:\n' + '\n'.join(_sp))
    os.makedirs(os.path.join(HERE, 'races'), exist_ok=True)
    for k, v in OUTS.items():
        with open(os.path.join(REPO, k), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(v)
    print(f'wrote {len(OUTS)} files')
