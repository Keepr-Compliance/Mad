"""BACKLOG-4284 PR-1: reads the saved answers of the rolled-back hosted-test calls and judges them.

Each call ends in RAISE EXCEPTION 'CONTROLS-ANSWER {json}'; kt-sql prints the error text (HTTP 400). This script finds
that JSON in a saved answer file and checks:
  clean   every check PASS; the pick corpus agrees on every case (pick_ok, pick_cases)
  M_*     the checks named in EXPECT went red (the control is a control); any other red is listed, not hidden
A file with no CONTROLS-ANSWER (for example an HTTP 200: the call COMMITTED) is a failure.

Usage (from the repo root):
  python3 -I supabase/tests/backlog-4284/answers.py check <answer file>...   (PR-1 and PR-2 answers; PR-2's units are W_*,
      their expectations come from build_pr2.py, and their answers also carry the write-side migration md5)
  python3 -I supabase/tests/backlog-4284/answers.py selftest      judges planted answers; exits 1 if it misjudges one
  python3 -I supabase/tests/backlog-4284/answers.py selftest --control-green-ok   one case expects the wrong verdict: must exit 1
  python3 -I supabase/tests/backlog-4284/answers.py shipped <answer file>...   harness-4284w-shipped(-mut).sql answers: every step
      equal under the old and the new bodies, the planted difference reported, the bodies as claimed; each mutation unit
      differs at its named step
  python3 -I supabase/tests/backlog-4284/answers.py time <answer file>...   PR-2 timing answers: time-cap-anon judged GREEN
      only for ok = true AND status = added AND wall_ms < 3000, with "within 1500 ms" reported beside it; the explain and
      list-cold answers are printed with their clock stamps (recorded, not judged)
  python3 -I supabase/tests/backlog-4284/answers.py pick <answer file>   writes answers/org-pick-sql.json from a clean answer
  python3 -I supabase/tests/backlog-4284/answers.py cost <answer file>... judges cost answers (harness-4284-cost-*.sql):
      GREEN only for a normal frame (ok, not timeout) measured at or under COST_BOUND_MS. The time is the one the call
      takes around the anon tool call in pg_temp.cost_step (t0 at entry, ms after pg_temp.lst returns), the same
      measurement for every variant. Expected: cost-new GREEN; cost-old and cost-wrong RED (they are its controls).
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))

# the cost bound: 2x headroom under anon's 3 s statement_timeout (PLAN-S1 section 6). Never moved to fit a result.
COST_BOUND_MS = 1500
# variant -> the verdict its answer must get
COST_EXPECT = {'committed': 'GREEN', 'M_cost_old': 'RED', 'M_cost_wrong': 'RED'}

# mutation -> the checks that must go red
EXPECT = {
    'M_owner': ['V_direct_person', 'V_direct_other_member'],
    'M_archived': ['C4a_archived_absent', 'V_direct_person'],
    'M_feature': ['C4b_feature_off_empty'],
    'M_active': ['C4c_suspended_membership_not_used'],
    'M_get_user_org_ids': ['C5_other_org_absent', 'V_direct_person'],
    'M_brokerage_first': ['C5p_pick_corpus'],
    'M_caller': ['V_other_caller_empty'],
    'M_reader_rls_only': ['C4a_archived_absent', 'C5_other_org_absent'],
    'M_no_write_gate': ['C9_read_only_v3', 'C9_read_only_v2'],
    'M_gates_swapped': ['C9_read_only_v2'],
    'M_min_notice_1': ['C9c_v2_write_reconnect_needed', 'C9c_access'],
    'M_access_no_version': ['C9c_access'],
    'M_personal_not_read': ['P_personal_org_not_picked'],
    'M_no_entitlement': ['E_not_entitled'],
    'M_no_fallback': ['IO_walk_reaches_all', 'IO_big_omitted'],
    'M_length': ['IO_walk_reaches_all', 'IO_multibyte_omitted'],
    'M_no_item_cap': ['IO_page_item_cap'],
    'M_no_byte_bound': ['IO_byte_bound_splits'],
    'M_name_not_cleaned': ['X2_name_cleaned_stored_unchanged'],
    'M_access_any_kind': ['X3_refresh_token_refused'],
    'M_no_count_omit': ['SW_201_omitted'],
    'M_cursor_ge': ['SW_walk_reaches_all'],
    'M_next_from_returned': ['SW_walk_reaches_all'],
}
# BACKLOG-4284 PR-2 (harness-4284w-*.sql): its units and the checks each must turn red, from build_pr2.py
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from build_pr2 import EXPECT as _EXPECT_W  # noqa: E402
from build_pr2 import SHIPPED_BASES, SHIPPED_NEW, SHIPPED_MUTATIONS, SHIPPED_STEPS  # noqa: E402
assert not set(_EXPECT_W) & set(EXPECT), 'a PR-2 unit name collides with a PR-1 one'
EXPECT.update(_EXPECT_W)


def short(u):
    assert re.fullmatch(r'00000000-0000-0000-0000-[0-9a-f]{12}', u), ('not a corpus id', u)
    return u[24:].lstrip('0')


def extract(text):
    try:  # kt-sql prints the API's error object: {"message": "... CONTROLS-ANSWER {...}"}
        outer = json.loads(text.strip().splitlines()[0])
        if isinstance(outer, dict) and isinstance(outer.get('message'), str):
            text = outer['message']
    except (ValueError, IndexError):
        pass
    m = re.search(r'CONTROLS-ANSWER (\{.*\})', text, re.S)
    if not m:
        return None
    raw = m.group(1)
    # the answer is JSON inside a JSON error string: undo one level of escaping when present
    for cand in (raw, raw.encode('utf-8').decode('unicode_escape') if '\\"' in raw else raw):
        try:
            dec = json.JSONDecoder()
            obj, _ = dec.raw_decode(cand)
            return obj
        except ValueError:
            continue
    return None


def migration_md5():
    t = open(os.path.join(REPO, 'supabase/migrations/20261217100000_backlog_4284_templates_read_side.sql'), encoding='utf-8', newline='').read()
    return hashlib.md5(t.encode('utf-8')).hexdigest()


def write_side_md5():
    t = open(os.path.join(REPO, 'supabase/migrations/20261217110000_backlog_4284_templates_write_side.sql'), encoding='utf-8', newline='').read()
    return hashlib.md5(t.encode('utf-8')).hexdigest()


def judge(ans, want_md5=None):
    """lines of the verdict and the number of problems"""
    out, bad = [], 0
    if ans is None:
        return ['NO CONTROLS-ANSWER in the file (did the call commit?)'], 1
    units = ans.get('units', {})
    clean = units.get('clean')
    if not isinstance(clean, dict):
        return ['no clean unit'], 1
    red = sorted(k for k, v in clean.items() if v != 'PASS')
    meta = ans.get('meta', {})
    if want_md5 is not None and meta.get('migration_md5') != want_md5:
        out.append(f"migration md5 {meta.get('migration_md5')} is not the committed file's {want_md5}: the answer is of another text")
        bad += 1
    if want_md5 is not None and 'write_side_md5' in meta and meta.get('write_side_md5') != write_side_md5():
        out.append(f"write-side migration md5 {meta.get('write_side_md5')} is not the committed file's {write_side_md5()}: the answer is of another text")
        bad += 1
    out.append(f"clean: {len(clean)} checks, red: {red or 'none'}; pick_ok={meta.get('pick_ok')} pick_cases={meta.get('pick_cases')}")
    bad += bool(red) + (meta.get('pick_ok') is not True)
    for name, res in units.items():
        if name == 'clean':
            continue
        if not isinstance(res, dict):
            out.append(f'{name}: UNIT ERROR {res}')
            bad += 1
            continue
        applied = res.get('applied')
        reds = sorted(k for k, v in res.items() if k != 'applied' and v != 'PASS')
        want = EXPECT.get(name)
        if want is None:
            out.append(f'{name}: no expectation recorded')
            bad += 1
            continue
        not_run = [w for w in want if w not in res]
        missing = [w for w in want if w not in reds and w in res]
        extra = [r for r in reds if r not in want]
        verdict = ('CONTROL' if not missing and not not_run else
                   'NOT A CONTROL (' + '; '.join(x for x in (('stayed green: ' + ', '.join(missing)) if missing else '',
                                                             ('not run: ' + ', '.join(not_run)) if not_run else '') if x) + ')')
        bad += bool(missing) + bool(not_run) + (not applied)
        out.append(f"{name}: applied={applied!r}; red: {reds}; {verdict}" + (f'; also red: {extra}' if extra else ''))
    return out, bad


def extract_cost(text):
    """the COST-ANSWER object, or a dict naming a cancelled statement, or None"""
    try:
        outer = json.loads(text.strip().splitlines()[0])
        if isinstance(outer, dict) and isinstance(outer.get('message'), str):
            text = outer['message']
    except (ValueError, IndexError):
        pass
    if 'canceling statement due to statement timeout' in text:
        return {'page': {'ok': None, 'error': 'statement_timeout'}}
    m = re.search(r'COST-ANSWER (\{.*\})', text, re.S)
    if not m:
        return None
    obj, _ = json.JSONDecoder().raw_decode(m.group(1))
    return obj


def cost_verdict(ans):
    """('GREEN' | 'RED', reason)"""
    if ans is None:
        return 'RED', 'no COST-ANSWER (did the call commit?)'
    page = ans.get('page') or {}
    if page.get('ok') != 'true':
        return 'RED', f"not a normal frame: error={page.get('error')}"
    ms = page.get('ms')
    if not isinstance(ms, (int, float)):
        return 'RED', 'no measured time'
    if ms > COST_BOUND_MS:
        return 'RED', f'{ms} ms > {COST_BOUND_MS} ms'
    return 'GREEN', f'{ms} ms <= {COST_BOUND_MS} ms'


# PR-2 timing (harness-4284w-time-*.sql): anon's statement_timeout, and the 2x headroom reported beside it
ANON_LIMIT_MS = 3000


def extract_time(text):
    """the TIME-ANSWER object, or a dict naming a cancelled statement, or None"""
    try:
        outer = json.loads(text.strip().splitlines()[0])
        if isinstance(outer, dict) and isinstance(outer.get('message'), str):
            text = outer['message']
    except (ValueError, IndexError):
        pass
    if 'canceling statement due to statement timeout' in text:
        return {'kind': 'cap_anon', 'run': {'ok': None, 'error': 'statement_timeout'}}
    m = re.search(r'TIME-ANSWER (\{.*\})', text, re.S)
    if not m:
        return None
    obj, _ = json.JSONDecoder().raw_decode(m.group(1))
    return obj


def cap_anon_verdict(ans):
    """('GREEN' | 'RED', reason, within the 1500 ms headroom or None): GREEN only for ok = true AND status = added AND
    wall_ms < 3000 (anon's limit); the headroom is reported beside it, not judged"""
    if ans is None:
        return 'RED', 'no TIME-ANSWER (did the call commit?)', None
    run = ans.get('run') or {}
    ms = run.get('wall_ms')
    within = ms <= COST_BOUND_MS if isinstance(ms, (int, float)) else None
    if run.get('ok') != 'true':
        return 'RED', f"not ok: error={run.get('error')}", within
    if run.get('status') != 'added':
        return 'RED', f"status {run.get('status')}, not added", within
    if not isinstance(ms, (int, float)):
        return 'RED', 'no measured time', within
    if ms >= ANON_LIMIT_MS:
        return 'RED', f'{ms} ms >= {ANON_LIMIT_MS} ms', within
    return 'GREEN', f'{ms} ms < {ANON_LIMIT_MS} ms', within


def explain_verdict(ans):
    """('GREEN' | 'RED', reasons): an explain timing answer counts only when both measured attaches really wrote: run (the
    file's size N) leaves 300 + N items on the deal and logs ok with rows N + 1; run2 (a 50-item template) leaves 300 + N + 50
    and logs ok with rows 51"""
    if ans is None:
        return 'RED', ['no TIME-ANSWER (did the call commit?)']
    size = ans.get('size')
    bad = []
    for key, items, rows in (('run', 300 + (size or 0), (size or 0) + 1), ('run2', 300 + (size or 0) + 50, 51)):
        run = ans.get(key) or {}
        after = run.get('after') or {}
        log = after.get('log') or {}
        if after.get('items_after') != items:
            bad.append(f"{key}: items_after {after.get('items_after')}, expected {items}")
        if log.get('outcome') != 'ok' or log.get('rows') != rows:
            bad.append(f"{key}: call log {log}, expected outcome ok with rows {rows}")
    return ('RED' if bad else 'GREEN'), bad


def extract_shipped(text):
    """(kind, object): kind 'SHIPPED' or 'SHIPPED-MUT'; (None, None) when the file holds neither"""
    try:
        outer = json.loads(text.strip().splitlines()[0])
        if isinstance(outer, dict) and isinstance(outer.get('message'), str):
            text = outer['message']
    except (ValueError, IndexError):
        pass
    m = re.search(r'(SHIPPED(?:-MUT)?)-ANSWER (\{.*\})', text, re.S)
    if not m:
        return None, None
    obj, _ = json.JSONDecoder().raw_decode(m.group(2))
    return m.group(1), obj


def shipped_judge(kind, ans):
    """lines, problems. SHIPPED: every step equal under the old and the new bodies, the planted difference reported, the
    bodies each block ran as claimed. SHIPPED-MUT: the clean run equal; each unit applied and its named steps differ."""
    if ans is None:
        return ['no SHIPPED answer (did the call commit?)'], 1
    out, bad = [], 0
    if 'summary_error' in ans:
        out.append(f"the answer could not be built: {ans.get('summary_error')}"); bad += 1
    # a step that raised: RED, named
    for side in ('old', 'new'):
        tx = ans.get(side)
        if side in ans and not isinstance(tx, list):
            out.append(f'{side}: no transcript: {str(tx)[:200]}'); bad += 1
        for e in (tx if isinstance(tx, list) else []):
            if isinstance(e, dict) and 'ERR' in e:
                out.append(f"{side}: step {e.get('step')} raised: {e.get('ERR')}"); bad += 1
    if ans.get('bodies_old') != SHIPPED_BASES:
        out.append(f"bodies_old {ans.get('bodies_old')} are not the base bodies"); bad += 1
    if kind == 'SHIPPED':
        if ans.get('bodies_new') != SHIPPED_NEW:
            out.append(f"bodies_new {ans.get('bodies_new')} are not the 20261217110000 bodies"); bad += 1
        if ans.get('steps') != SHIPPED_STEPS:
            out.append(f"steps {ans.get('steps')}, expected {SHIPPED_STEPS}"); bad += 1
        if ans.get('steps_differ') != [] or ans.get('all_equal') is not True:
            out.append(f"steps that differ between the old and the new bodies: {ans.get('steps_differ')}"); bad += 1
        if ans.get('order_swap_detected') is not True:
            out.append(f"the order control was not reported: {ans.get('order_swap')}"); bad += 1
        if ans.get('planted_detected') is not True or 'add_with_request_id' not in (ans.get('planted_steps_differ') or []):
            out.append(f"the planted difference was not reported: {ans.get('planted_steps_differ')}"); bad += 1
        out.append(f"steps {ans.get('steps')}, differ {ans.get('steps_differ')}, planted differs at {ans.get('planted_steps_differ')}")
        return out, bad
    units = ans.get('units') or {}
    clean = units.get('clean')
    if not isinstance(clean, dict) or clean.get('steps_differ') != [] or clean.get('bodies') != SHIPPED_NEW:
        out.append(f'clean run not equal, or not on the new bodies: {clean}'); bad += 1
    for name, (_, _, want) in SHIPPED_MUTATIONS.items():
        u = units.get(name)
        if not isinstance(u, dict):
            out.append(f'{name}: UNIT ERROR or missing: {u}'); bad += 1
            continue
        missing = [w for w in want if w not in (u.get('steps_differ') or [])]
        bad += bool(missing) + (not u.get('applied'))
        out.append(f"{name}: applied={u.get('applied')!r}; differ {u.get('steps_differ')}; "
                   + ('CONTROL' if not missing else 'NOT A CONTROL (equal at: ' + ', '.join(missing) + ')'))
    return out, bad


def selftest(green_ok=False):
    good = {'meta': {'pick_ok': True, 'pick_cases': 14},
            'units': {'clean': {'a': 'PASS', 'C4b_feature_off_empty': 'PASS'},
                      'M_feature': {'applied': 'removed: x', 'a': 'PASS', 'C4b_feature_off_empty': 'FAIL: y'}}}
    green = json.loads(json.dumps(good))
    green['units']['M_feature']['C4b_feature_off_empty'] = 'PASS'
    unapplied = json.loads(json.dumps(good))
    del unapplied['units']['M_feature']['applied']
    cleanred = json.loads(json.dumps(good))
    cleanred['units']['clean']['a'] = 'FAIL: z'
    wrapped = 'ERROR: P0001: CONTROLS-ANSWER ' + json.dumps(good)
    cases_cost_wrong = []
    # the narrow shape (PR-2 split calls): a unit runs only some checks
    narrow = {'meta': {'pick_ok': True, 'pick_cases': 14},
              'units': {'clean': {'C1_added_frame': 'PASS', 'C4c_suspended_membership': 'PASS'},
                        'W_active': {'applied': 'removed: x', 'C1_added_frame': 'PASS', 'C4c_suspended_membership': 'FAIL: y'}}}
    narrow_green = json.loads(json.dumps(narrow))
    narrow_green['units']['W_active']['C4c_suspended_membership'] = 'PASS'
    narrow_not_run = json.loads(json.dumps(narrow))
    del narrow_not_run['units']['W_active']['C4c_suspended_membership']
    cases = [('a planted control that goes red', wrapped, 0), ('the control stays green', 'CONTROLS-ANSWER ' + json.dumps(green), 1),
             ('narrow: the named check ran and went red', 'CONTROLS-ANSWER ' + json.dumps(narrow), 0),
             ('narrow: the named check ran and stayed green', 'CONTROLS-ANSWER ' + json.dumps(narrow_green), 1),
             ('narrow: the named check did not run', 'CONTROLS-ANSWER ' + json.dumps(narrow_not_run), 1),
             ('the mutation not recorded as applied', 'CONTROLS-ANSWER ' + json.dumps(unapplied), 1),
             ('a red clean check', 'CONTROLS-ANSWER ' + json.dumps(cleanred), 1), ('an HTTP 200 answer (committed)', '[{"x":1}]', 1)]
    def cost_text(ms, ok='true', error=None):
        return 'CONTROLS ' + 'COST-ANSWER ' + json.dumps({'variant': 'committed', 'page': {'ms': ms, 'ok': ok, 'error': error}})
    cost_cases = [('cost: 1500 ms, a normal frame', cost_text(1500), 'GREEN'), ('cost: 1501 ms', cost_text(1501), 'RED'),
                  ('cost: answer timeout', cost_text(2999, ok='false', error='timeout'), 'RED'),
                  ('cost: statement cancelled', '{"message": "ERROR: 57014: canceling statement due to statement timeout"}', 'RED'),
                  ('cost: no answer', '[{"x":1}]', 'RED')]
    def cap_text(ms, ok='true', status='added'):
        return 'ERROR: P0001: TIME-ANSWER ' + json.dumps({'kind': 'cap_anon', 'run': {'wall_ms': ms, 'ok': ok, 'status': status}})
    cap_cases = [('cap: 2999 ms, added', cap_text(2999), ('GREEN', False)), ('cap: 3000 ms', cap_text(3000), ('RED', False)),
                 ('cap: 1500 ms, added (within the headroom)', cap_text(1500), ('GREEN', True)),
                 ('cap: status exists', cap_text(100, status='exists'), ('RED', True)), ('cap: ok false', cap_text(100, ok='false'), ('RED', True)),
                 ('cap: statement cancelled', '{"message": "ERROR: 57014: canceling statement due to statement timeout"}', ('RED', None)),
                 ('cap: no answer', '[{"x":1}]', ('RED', None))]
    def ex(size, items1, rows1, items2, rows2, outcome='ok'):
        run = lambda i, r: {'after': {'items_after': i, 'log': {'tool': 'attach_template', 'outcome': outcome, 'rows': r}}}
        return 'ERROR: P0001: TIME-ANSWER ' + json.dumps({'kind': 'explain', 'size': size, 'run': run(items1, rows1), 'run2': run(items2, rows2)})
    ex_cases = [('explain: both attaches wrote', ex(200, 500, 201, 550, 51), 'GREEN'),
                ('explain: the first attach was refused (nothing written)', ex(200, 300, 0, 350, 51, outcome='rate_limited'), 'RED'),
                ('explain: the second attach wrote nothing', ex(50, 350, 51, 350, 0), 'RED'),
                ('explain: no answer', '[{"x":1}]', 'RED')]
    for name, text, want in ex_cases:
        got, why = explain_verdict(extract_time(text))
        ok = got == want
        print(f"{'ok ' if ok else 'BAD'} {name}: {got} {why}")
        cases_cost_wrong.append(0 if ok else 1)
    for name, text, want in cap_cases:
        got, why, within = cap_anon_verdict(extract_time(text))
        ok = (got, within) == want
        print(f"{'ok ' if ok else 'BAD'} {name}: {got}, within 1500: {within} ({why})")
        cases_cost_wrong.append(0 if ok else 1)
    good_s = {'bodies_old': SHIPPED_BASES, 'bodies_new': SHIPPED_NEW, 'steps': SHIPPED_STEPS, 'steps_differ': [], 'all_equal': True, 'order_swap_detected': True,
              'planted_detected': True, 'planted_steps_differ': ['add_with_request_id', 'add_replay']}
    def sh(**kw):
        d = dict(good_s); d.update(kw)
        return 'ERROR: P0001: SHIPPED-ANSWER ' + json.dumps(d)
    good_m = {'bodies_old': SHIPPED_BASES, 'units': dict({'clean': {'steps_differ': [], 'bodies': SHIPPED_NEW}},
              **{n: {'applied': 'x', 'steps_differ': list(w)} for n, (_, _, w) in SHIPPED_MUTATIONS.items()})}
    def shm(unit=None, differ=None):
        d = json.loads(json.dumps(good_m))
        if unit:
            d['units'][unit]['steps_differ'] = differ
        return 'ERROR: P0001: SHIPPED-MUT-ANSWER ' + json.dumps(d)
    first = next(iter(SHIPPED_MUTATIONS))
    shipped_cases = [('shipped: equal everywhere, planted reported', sh(), 0), ('shipped: one step differs', sh(steps_differ=['remove'], all_equal=False), 1),
                     ('shipped: planted difference not reported', sh(planted_detected=False, planted_steps_differ=[]), 1),
                     ('shipped: new block ran the old bodies', sh(bodies_new=SHIPPED_BASES), 1),
                     ('shipped: transcript empty (steps 0)', sh(steps=0), 1),
                     ('shipped-mut: every unit differs at its step', shm(), 0),
                     ('shipped-mut: a unit equal at its step', shm(first, []), 1),
                     ('shipped: no answer', '[{"x":1}]', 1),
                     ('shipped: a step raised in both blocks (equal, still red)', sh(old=[{'step': 'v2_add', 'ERR': {'sqlstate': '23514'}}], new=[{'step': 'v2_add', 'ERR': {'sqlstate': '23514'}}]), 1),
                     ('shipped: transcripts without a raised step', sh(old=[{'step': 'v2_add', 'answer': {}}], new=[{'step': 'v2_add', 'answer': {}}]), 0),
                     ('shipped: the answer could not be built', sh(summary_error='22023 x'), 1),
                     ('shipped: two rows with different sort keys swapped, not reported', sh(order_swap_detected=False), 1)]
    for name, text, want_bad in shipped_cases:
        k, a = extract_shipped(text)
        _, b = shipped_judge(k or 'SHIPPED', a)
        ok = (b > 0) == (want_bad > 0)
        print(f"{'ok ' if ok else 'BAD'} {name}: {b} problem(s)")
        cases_cost_wrong.append(0 if ok else 1)
    for name, text, want in cost_cases:
        got, why = cost_verdict(extract_cost(text))
        ok = got == want
        wrong_cost = 0 if ok else 1
        print(f"{'ok ' if ok else 'BAD'} {name}: {got} ({why})")
        cases_cost_wrong.append(wrong_cost)
    if green_ok:  # the negative control: one case expects the wrong verdict, so the selftest must fail
        cases[1] = cases[1][:2] + (0,)
    wrong = sum(cases_cost_wrong)
    for name, text, want_bad in cases:
        _, b = judge(extract(text))
        ok = (b > 0) == (want_bad > 0)
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'} {name}: {b} problem(s)")
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['selftest']:
        sys.exit(selftest('--control-green-ok' in a))
    if a[:1] == ['check'] and a[1:]:
        total = 0
        for f in a[1:]:
            lines, b = judge(extract(open(f, encoding='utf-8').read()), migration_md5())
            print(f'== {os.path.basename(f)}: ' + ('OK' if not b else f'{b} problem(s)'))
            print('\n'.join('  ' + l for l in lines))
            total += b
        sys.exit(1 if total else 0)
    if a[:1] == ['cost'] and a[1:]:
        bad = 0
        for f in a[1:]:
            ans = extract_cost(open(f, encoding='utf-8').read())
            got, why = cost_verdict(ans)
            variant = (ans or {}).get('variant', '?')
            want = COST_EXPECT.get(variant)
            md5_ok = ans is not None and ans.get('migration_md5') in (None, migration_md5())
            ok = want == got and md5_ok
            bad += not ok
            print(f"{os.path.basename(f)}: variant {variant}, reader md5 run {(ans or {}).get('reader_md5_run')}: {got} ({why}); "
                  f"expected {want}{'' if md5_ok else '; migration md5 differs from the committed file'} -> {'as expected' if ok else 'NOT AS EXPECTED'}")
        sys.exit(1 if bad else 0)
    if a[:1] == ['shipped'] and a[1:]:
        total = 0
        for f in a[1:]:
            k, ans = extract_shipped(open(f, encoding='utf-8').read())
            lines, b = shipped_judge(k or 'SHIPPED', ans)
            md5_ok = ans is not None and ans.get('migration_md5') == migration_md5() and ans.get('write_side_md5') == write_side_md5()
            b += not md5_ok
            print(f"== {os.path.basename(f)} ({k}): " + ('OK' if not b else f'{b} problem(s)') + ('' if md5_ok else '; migration md5 differs from the committed files'))
            print('\n'.join('  ' + l for l in lines))
            total += b
        sys.exit(1 if total else 0)
    if a[:1] == ['time'] and a[1:]:
        bad = 0
        for f in a[1:]:
            ans = extract_time(open(f, encoding='utf-8').read())
            kind = (ans or {}).get('kind')
            md5_ok = ans is not None and ans.get('migration_md5') in (None, migration_md5()) and ans.get('write_side_md5') in (None, write_side_md5())
            if kind == 'cap_anon':
                got, why, within = cap_anon_verdict(ans)
                bad += got != 'GREEN' or not md5_ok
                print(f"{os.path.basename(f)}: cap_anon {got} ({why}); within 1500 ms: {within}; stamps {(ans or {}).get('stamps')}"
                      f"{'' if md5_ok else '; migration md5 differs from the committed files'}")
            elif kind == 'explain':
                got, why = explain_verdict(ans)
                bad += got != 'GREEN' or not md5_ok
                r1, r2 = (ans or {}).get('run') or {}, (ans or {}).get('run2') or {}
                print(f"{os.path.basename(f)}: explain size {(ans or {}).get('size')}: {got} {why or ''}; run wall {r1.get('wall_ms')} ms exec {r1.get('execution_ms')} ms;"
                      f" run2 wall {r2.get('wall_ms')} ms exec {r2.get('execution_ms')} ms; stamps {(ans or {}).get('stamps')}"
                      f"{'' if md5_ok else '; migration md5 differs from the committed files'}")
            else:
                print(f"{os.path.basename(f)}: {kind}: run {(ans or {}).get('run')}; stamps {(ans or {}).get('stamps')} (recorded, not judged)")
                bad += ans is None or not md5_ok
        sys.exit(1 if bad else 0)
    if a[:1] == ['pick'] and a[1:]:
        ans = extract(open(a[1], encoding='utf-8').read())
        assert ans['meta'].get('migration_md5') == migration_md5(), 'the answer is not of the committed migration text'
        out = {'about': 'public._mcp_pick_org_from on every case of org-pick-corpus.json, from a rolled-back hosted-test call (harness-4284-controls.sql).',
               # md5(prosrc) of the function as the database ran it, and the md5 of the migration text the call applied
               'pick_from_md5': ans['meta']['pick_from_md5_run'], 'migration_md5': ans['meta']['migration_md5'],
               # ids written short, as in the corpus: the last group of the uuid without its leading zeros
               'cases': {k: (None if v is None else short(v)) for k, v in ans['meta']['pick'].items()}}
        os.makedirs(os.path.join(HERE, 'answers'), exist_ok=True)
        open(os.path.join(HERE, 'answers', 'org-pick-sql.json'), 'w', encoding='utf-8', newline='').write(json.dumps(out, indent=2, sort_keys=True) + '\n')
        print('written answers/org-pick-sql.json')
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
