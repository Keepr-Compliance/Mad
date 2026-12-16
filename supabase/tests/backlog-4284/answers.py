"""BACKLOG-4284 PR-1: reads the saved answers of the rolled-back hosted-test calls and judges them.

Each call ends in RAISE EXCEPTION 'CONTROLS-ANSWER {json}'; kt-sql prints the error text (HTTP 400). This script finds
that JSON in a saved answer file and checks:
  clean   every check PASS; the pick corpus agrees on every case (pick_ok, pick_cases)
  M_*     the checks named in EXPECT went red (the control is a control); any other red is listed, not hidden
A file with no CONTROLS-ANSWER (for example an HTTP 200: the call COMMITTED) is a failure.

Usage (from the repo root):
  python3 -I supabase/tests/backlog-4284/answers.py check <answer file>...
  python3 -I supabase/tests/backlog-4284/answers.py selftest      judges planted answers; exits 1 if it misjudges one
  python3 -I supabase/tests/backlog-4284/answers.py selftest --control-green-ok   one case expects the wrong verdict: must exit 1
  python3 -I supabase/tests/backlog-4284/answers.py pick <answer file>   writes answers/org-pick-sql.json from a clean answer
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))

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
        missing = [w for w in want if w not in reds]
        extra = [r for r in reds if r not in want]
        verdict = 'CONTROL' if not missing else 'NOT A CONTROL (stayed green: ' + ', '.join(missing) + ')'
        bad += bool(missing) + (not applied)
        out.append(f"{name}: applied={applied!r}; red: {reds}; {verdict}" + (f'; also red: {extra}' if extra else ''))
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
    cases = [('a planted control that goes red', wrapped, 0), ('the control stays green', 'CONTROLS-ANSWER ' + json.dumps(green), 1),
             ('the mutation not recorded as applied', 'CONTROLS-ANSWER ' + json.dumps(unapplied), 1),
             ('a red clean check', 'CONTROLS-ANSWER ' + json.dumps(cleanred), 1), ('an HTTP 200 answer (committed)', '[{"x":1}]', 1)]
    if green_ok:  # the negative control: one case expects the wrong verdict, so the selftest must fail
        cases[1] = cases[1][:2] + (0,)
    wrong = 0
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
