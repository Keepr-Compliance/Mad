#!/usr/bin/env python3
"""BACKLOG-4297 phase 2: migration 20270105100000 (the brokerage switch for AI app connections takes effect) and its rolled-back controls.

  python3 -I gen.py                 write the migration, apply, rollback, pre-check, post-check and the five calls
  python3 -I gen.py check           fail if a written file differs, or a text rule is red
  python3 -I gen.py model           the committed text through the offline reader (model.py; SQLite, not PostgreSQL)
  python3 -I gen.py sends           md5 of every file, in sending order
  python3 -I gen.py judge <answers> [s0]
  python3 -I gen.py selftest [--control-green-ok]   every mutation applied and, where the reader can run it, red on its checks; every text
                                    rule red on a plant; the judge on planted answers (--control-green-ok: negative control, exits 1)
Texts: migration.py. Calls and mutations: harness.py. PostgreSQL has not parsed any of these files."""
import functools
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collisions  # noqa: E402
import harness as H  # noqa: E402
import migration as M  # noqa: E402
import model  # noqa: E402
from migration import MIG, REL, V, edit, md5, rd  # noqa: E402

README = f'{REL}/README.md'
RB_P, AP_P, PRE_P, POST_P = (f'{REL}/{n}-{V}.sql' for n in ('rollback', 'apply', 'precheck', 'postcheck'))
MEMBERS = list(H.H1.MEMBERS) + list(H.P1.EXTRA_MEMBERS) + H.EXTRA_MEMBERS
GATED_PAGES = ['mcp_authorize_view', 'mcp_authorize_approve']
OTHER_MCP = ['mcp_list_my_message_reads']   # the person's own list on the account page; no AI app calls it


def all_files():
    return {**M.FILES, **H.files()}


def run_model(stmts):
    return model.checks(stmts, MEMBERS, H.TOOLS, H.TEAM, H.COUNTS, H.FREE)


def mutated(what):
    """the statements the reader runs for a mutation, or None when it needs a database"""
    if not isinstance(what, str) or not what.startswith('CREATE OR REPLACE FUNCTION public.'):
        return None
    fn = re.search(r'public\.(\w+)\(', what).group(1)
    return {**M.NEW, fn: what} if fn in M.NEW else None


# ------------------------------------------------------------------------------------------------ text rules
def static_problems(files, latest=None, readme=None):
    bad = []
    mig, rb = files[MIG], files[RB_P]
    latest = H._last if latest is None else latest
    made = re.findall(r'(?m)^CREATE OR REPLACE FUNCTION public\.(\w+)\(', mig)
    if sorted(made) != sorted(M.NEW):
        bad.append(f'migration: writes {sorted(made)}, expected exactly {sorted(M.NEW)}')
    for fn in M.NEW:
        s = M.stmt_of(mig, fn) if fn in made else ''
        if s != M.NEW[fn]:
            bad.append(f'{fn}: not the generated statement')
        rev = [l for l in s.split('\n') if l.startswith('REVOKE ')]
        if len(rev) != 1 or not rev[0].endswith('FROM PUBLIC, anon, authenticated, service_role;'):
            bad.append(f'{fn}: not REVOKE ALL from PUBLIC, anon, authenticated, service_role, once')
        grants = [l.split(' TO ')[1].rstrip(';') for l in s.split('\n') if l.startswith('GRANT ')]
        if grants != [', '.join(M.MODES[fn][2])] * bool(M.MODES[fn][2]):
            bad.append(f'{fn}: granted to {grants}')
        if fn in M.REPLACED:
            old = M.OLD[fn]
            if s.split('$fn$')[0] != old.split('$fn$')[0] or s.split('$fn$;\n')[-1] != old.split('$fn$;\n')[-1]:
                bad.append(f'{fn}: signature, mode or grants differ from the text it replaces')
            if old not in rb:
                bad.append(f'rollback: {fn} is not put back byte for byte')
        if 'SECURITY DEFINER' in s and (s.count('_mcp_impersonating(v_uid) IS NOT FALSE') != 1 or 'IF v_uid IS NULL THEN' not in s):
            bad.append(f'{fn}: does not check its caller (signed in, no support session)')
    for m in re.finditer(r'(?im)^\s*(ALTER|DROP|TRUNCATE|CREATE\s+(?!OR REPLACE FUNCTION))\b.*', mig):
        bad.append(f'migration: {m.group(0).strip()[:80]}')
    top = H.H1.statements(mig)
    if top[0] != "SET LOCAL lock_timeout = '3s';" or top[1] != M.LOCK.strip() or not top[2].startswith('DO $pre4297p2$'):
        bad.append('migration: not lock_timeout, then the lock, then the pre-check')
    top = H.H1.statements(rb)
    if top[0] != "SET LOCAL lock_timeout = '3s';" or top[1] != M.LOCK.strip() or not top[2].startswith('DO $pre4297p2rb$'):
        bad.append('rollback: not lock_timeout, then the lock, then the pre-check')
    # every function an AI app or the connect page can reach is in exactly one list
    reach = {fn for fn, (_, s) in latest.items() if fn.startswith('mcp_')}
    lists = [t[0] for t in H.TOOLS.values()] + GATED_PAGES + [f for f in H.NOT_GATED if f.startswith('mcp_')] + OTHER_MCP
    if sorted(reach) != sorted(lists):
        bad.append(f'mcp functions in no list, or in two, or gone: {sorted(set(lists) ^ reach)}')
    for fn in H.NOT_GATED:
        s = latest[fn][1]
        if 'ai_connections_allowed' in s or '_mcp_enter' in s or fn in made:
            bad.append(f'{fn}: must not be gated')
    if len(H.TOOLS) != 20 or not set(H.TEAM) | set(H.WRITES) < set(H.TOOLS):
        bad.append(f'{len(H.TOOLS)} tools, expected 20')
    # phase 1's rollback must refuse while this migration is applied: it pins the bodies replaced here
    if any(H.P1.POST_PINS[f] == M.NEW_MD5[f] for f in H.P1.POST_PINS):
        bad.append('phase 1: its rollback would accept a body of this migration')
    for p in (PRE_P, POST_P):
        code = '\n'.join(l for l in files[p].split('\n') if not l.startswith('--'))
        bare = re.sub(r"'(?:[^']|'')*'", "''", code)
        if not code.startswith('WITH ') or bare.count(';') != 1 or re.search(r'(?i)\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|CREATE|ALTER|DROP|GRANT|REVOKE|DO|SET|CALL|LOCK|COPY|INTO|EXECUTE)\b', bare):
            bad.append(f'{p}: not one read-only statement')
        if '::integer::text END AS answer' not in code or 'REFUSED: ' not in code:
            bad.append(f'{p}: does not raise when a term is red')
    if 'plan_row' in '\n'.join(k for k, _ in M.POST_TERMS) or "('feature ai_connections_switch no plan row'" in files[POST_P]:
        bad.append('post-check: pins plan rows')
    hs = {p: t for p, t in files.items() if '/harness-' in p}
    for p, t in hs.items():
        own = H.H1.harness_own(t)
        bad += early_problems(p, own)
        bad += H.P1.pg_temp_problems(p, t)
        if re.findall(r"SET LOCAL (\w+) = '(\w+)';", own.split('CREATE TEMP TABLE')[0]) != [('statement_timeout', '25s'), ('lock_timeout', '3s'), ('idle_in_transaction_session_timeout', '60s'), ('transaction_timeout', '30s')]:
            bad.append(f'{p}: the time limits are not 25 s, 3 s, 60 s, 30 s')
        if re.search(r'\bCOMMIT\b', own.replace('ON COMMIT DROP', '')) or not own.rstrip().endswith('$;') or own.count(f"RAISE EXCEPTION '{H.MARK} ") != 1:
            bad.append(f'{p}: may commit, or does not end in the answer')
        for m in re.finditer(r'\b(UPDATE|DELETE FROM)\s+' + H.H1.TABLE + r'([^;]*);', own):
            w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
            if not w or not (re.fullmatch(r'\s*id\s*', w.group(1)) or 'pg_temp.' in w.group(1)):
                bad.append(f'{p}: not keyed to rows of this call: {m.group(0)[:100]!r}')
    for p, t in files.items():
        if p.endswith('.sql'):
            bad += name_problems(p, t)
    called = [u for c in H.CALLS.values() for u in c]
    if sorted(called) != sorted(H.MUT) or len(set(H.CHECKS)) != len(H.CHECKS):
        bad.append('harness: a mutation is in no call or in two, or a check name is used twice')
    for u, (_, red) in H.MUT.items():
        bad += [f'{u}: names a check that does not exist: {c}' for r in red for c in r.split('|') if c not in H.CHECKS]
    sec = (rd(README) if readme is None else readme).split('## Locks and tables written', 1)[-1].split('\n## ', 1)[0]
    for t in sorted(written(hs)):
        if not re.search(r'(?<![a-z_])' + re.escape(t.split('.')[1]) + r'(?![a-z_])', sec):
            bad.append(f'README: the tables-written section does not name {t}')
    return bad


def early_problems(p, own):
    """a LANGUAGE sql body is resolved when it is created: every temporary table and function it names must stand above it"""
    bad = []
    for m in re.finditer(r'(?s)CREATE FUNCTION pg_temp\.(\w+)\([^)]*\)[^$]*?LANGUAGE sql[^$]*?\$h\$(.*?)\$h\$', own):
        above = own[:m.start()]
        for call, name in set(re.findall(r'pg_temp\.(?:(\w+)\(|(t_\w+))', m.group(2))):
            if (f'CREATE FUNCTION pg_temp.{call}(' if call else f'CREATE TEMP TABLE {name} ') not in above:
                bad.append(f'{p}: the sql helper {m.group(1)} is created before {call or name}')
    return bad


@functools.lru_cache(maxsize=None)
def name_problems(p, t):
    return collisions.scan(p, t) + collisions.formats(p, t)


def written(hs):
    return {m.group(1) for t in hs.values() for m in re.finditer(r'(?:\bINSERT\s+INTO|(?<!DO )(?<!FOR )\bUPDATE|\bDELETE\s+FROM)\s+' + H.H1.TABLE, t)}


# ------------------------------------------------------------------------------------------------ judge
def judge(text, only=None):
    bad, calls, lines = [], {}, []
    text = H.P1.unwrap(text)
    if any('HTTP 200' in l and H.MARK not in l for l in text.split('\n')):
        bad.append('HTTP 200: a call COMMITTED. Stop and report')
    for m in re.finditer(H.MARK + r'\s+(?=\{)', text):
        try:
            a = json.JSONDecoder().raw_decode(text, m.end())[0]
        except ValueError as x:
            bad.append(f'unreadable answer: {x}')
            continue
        meta = a['meta']
        if meta['migration_md5'] != M.MIG_MD5 or meta['rollback_md5'] != md5(M.ROLLBACK):
            bad.append(f"{meta['call']}: made for other files ({meta['migration_md5']})")
        if meta['call'] in calls:
            bad.append(f"{meta['call']}: answered twice")
        calls[meta['call']] = a['units']
        lines.append(f"{meta['call']}: total_s {meta.get('total_s')}; unit_ms {json.dumps(meta.get('unit_ms'))}")
    for call in [only] if only else H.CALLS:
        units = calls.get(call)
        if units is None:
            bad.append(f'{call}: no answer')
            continue
        for u in ['clean'] + H.CALLS[call]:
            got = units.get(u)
            if not isinstance(got, dict):
                bad.append(f'{call} {u}: {str(got)[:300]}')
            elif u == 'clean':
                bad += [f'{call} clean: {c} {str(got.get(c, "missing"))[:300]}' for c in H.CHECKS if got.get(c) != 'PASS']
            else:
                if got.get('T_applied') != 'PASS':
                    bad.append(f"{call} {u}: did not apply ({str(got.get('T_applied'))[:200]})")
                for r in H.MUT[u][1]:
                    seen = [got.get(c) for c in r.split('|')]
                    if None in seen:
                        bad.append(f'{call} {u}: {r} missing')
                    elif all(s == 'PASS' for s in seen):
                        bad.append(f'{call} {u}: {r} stayed green (not a control)')
    return bad, lines


# ------------------------------------------------------------------------------------------------ selftest
TSQL = 'CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n'


# (what, file, text, mutated text, words): the shape that stopped the first send of the storage-limit kit (55000), in each kind of body
COLLISIONS = [
    ('a call variable as a table alias', f"{REL}/{H.FNAME['s0']}", 'FROM jsonb_each_text(m1) e WHERE e.value', 'FROM jsonb_each_text(m1) c WHERE c.value', 'unit: variable c is also a table alias'),
    ('a loop record as a table alias', f"{REL}/{H.FNAME['s0']}", 'FROM pg_temp.t_tools x ORDER BY x.tool LOOP', 'FROM pg_temp.t_tools t ORDER BY t.tool LOOP', 'tools: variable t is also a table alias'),
    ('the rollback pre-check: a DO block', RB_P, f"FROM {M.T_SET} s WHERE s.connections_enabled IS FALSE);\n  v_ack", f"FROM {M.T_SET} r WHERE r.connections_enabled IS FALSE);\n  v_ack", 'variable r is also a table alias'),
    ('a function of the migration: a variable named as a column', MIG, 'DECLARE\n  v_uid uuid := auth.uid();\n  v_old boolean;\n', 'DECLARE\n  v_uid uuid := auth.uid();\n  v_old boolean;\n  organization_id uuid := p_org;\n',
     'set_org_ai_connections: variable organization_id is also a column'),
    ('a placeholder too many', f"{REL}/{H.FNAME['s0']}", "'SELECT public.get_org_ai_connections(%L::uuid)'", "'SELECT public.get_org_ai_connections(%L::uuid, %L)'", 'getc: format() has 1 argument(s)')]


def plants():
    """(what, files, latest texts, README, words of the problem)"""
    base = all_files()
    sub = lambda p, old, new: {**base, p: edit(base[p], old, new, 'plant')}
    g = f'GRANT EXECUTE ON FUNCTION {M.NEWSIG} TO authenticated;\n'
    c0 = f"{REL}/{H.FNAME['s0']}"
    refresh = H._last['mcp_refresh']
    lat = lambda **k: {**H._last, **k}
    extra = H.gated('mcp_refresh', '  IF (octet_length(p_rt_digest) = 32 ', 'NULL::uuid')
    return [('the reader granted to anon', sub(MIG, g, g.replace('authenticated;', 'authenticated, anon;')), None, None, 'granted to'),
            ('a revoke missing', sub(MIG, f'REVOKE ALL ON FUNCTION {M.NEWSIG} FROM PUBLIC, anon, authenticated, service_role;\n', ''), None, None, 'not REVOKE ALL'),
            ('mcp_refresh gated by the migration', {**base, MIG: base[MIG] + extra}, None, None, 'expected exactly'),
            ('a function that must stay open names the predicate', base, lat(mcp_refresh=(refresh[0], extra)), None, 'mcp_refresh: must not be gated'),
            ('a tool function in no list', base, lat(mcp_new_tool=('x', 'x')), None, "['mcp_new_tool']"),
            ('the support check removed from the reader', sub(MIG, M.READER, M.READER.replace('public._mcp_impersonating(v_uid) IS NOT FALSE', 'false')), None, None, 'does not check its caller'),
            ('the lock after the pre-check', {**base, MIG: base[MIG].replace(M.LOCK, '').replace(M.PRE, M.PRE + M.LOCK)}, None, None, 'migration: not lock_timeout, then the lock'),
            ('the rollback without its lock', sub(RB_P, M.LOCK, ''), None, None, 'rollback: not lock_timeout'),
            ('the rollback with another old body', sub(RB_P, M.OLD['_mcp_enter'], M.OLD['_mcp_enter'].replace('30)', '31)')), None, None, 'rollback: _mcp_enter is not put back'),
            ('a table altered', {**base, MIG: base[MIG] + 'ALTER TABLE public.mcp_call_log ADD COLUMN x int;\n'}, None, None, 'migration: ALTER TABLE'),
            ('a write in the pre-check file', {**base, PRE_P: base[PRE_P] + 'DELETE FROM public.x;\n'}, None, None, 'not one read-only statement'),
            ('a post-check that answers a red term with a row', sub(POST_P, '::integer::text END AS answer', '::text END AS answer'), None, None, 'does not raise'),
            ('a call that commits', {**base, c0: base[c0] + 'COMMIT;\n'}, None, None, 'may commit'),
            ('a helper that is not there', sub(c0, 'CREATE FUNCTION pg_temp.my(u text)', 'CREATE FUNCTION pg_temp.mine(u text)'), None, None, 'calls pg_temp.my '),
            ('a sql helper created before its table', {**base, c0: base[c0].replace(TSQL, '').replace('CREATE FUNCTION pg_temp.unit(', TSQL + 'CREATE FUNCTION pg_temp.unit(')
                                                      .replace('LANGUAGE plpgsql STABLE AS $h$\nBEGIN RETURN (SELECT x.v FROM pg_temp.t_sql x WHERE x.k = p_key); END $h$;', 'LANGUAGE sql STABLE AS $h$ SELECT x.v FROM pg_temp.t_sql x $h$;')},
             None, None, 'the sql helper stmts is created before t_sql'),
            *[(what, sub(p, old, new), None, None, words) for what, p, old, new, words in COLLISIONS],
            ('an update of every row', sub(c0, '   WHERE op.organization_id = pg_temp.f(o);\n', ';\n'), None, None, 'not keyed'),
            ('a longer limit', sub(c0, "transaction_timeout = '30s'", "transaction_timeout = '90s'"), None, None, 'time limits'),
            ('the README without mcp_tokens', base, None, rd(README).replace('mcp_tokens', 'x'), 'does not name public.mcp_')]


def selftest(green_ok):
    wrong, offline, db = 0, 0, []

    def say(ok, text):
        nonlocal wrong
        wrong += not ok
        print(('ok  ' if ok else 'BAD ') + text)
    clean = run_model(M.NEW)
    say(all(clean.values()) and set(clean) <= set(H.CHECKS), f'offline reader, committed text: {len(clean)} checks, red: {[k for k, v in clean.items() if not v]}')
    old = run_model({**M.NEW, '_mcp_enter': M.OLD['_mcp_enter'], 'ai_connections_allowed': M.OLD['ai_connections_allowed']})
    say(not old['C_off_every_tool'] and not old['C_off_free'], 'offline reader, the texts before this migration: red')
    base = {**{f: s.split('\n') for f, s in M.NEW.items()}}
    for u, (what, red) in H.MUT.items():
        text = what if isinstance(what, str) else next(iter(what.values()))
        ref = M.MIGRATION + M.ROLLBACK + ''.join(s for _, s in H._last.values())
        diff = [l for l in text.split('\n') if l.strip() and l not in ref.split('\n')]
        fn = re.search(r'FUNCTION public\.(\w+)\(', text)
        gone = [l for l in (M.MIGRATION if 'mig' in what else M.ROLLBACK).split('\n') if l not in text.split('\n')] if isinstance(what, dict) else \
            [l for l in base.get(fn.group(1), []) if l not in text.split('\n')] if fn else []
        say(bool(diff or gone), f'MUTATION APPLIED {u}: ' + (f'+ {diff[0].strip()[:110]}' if diff else f'- {gone[0].strip()[:110]}' if gone else 'NOTHING CHANGED'))
        stmts = mutated(what)
        if stmts is None:
            db.append(u)
            continue
        got = run_model(stmts)
        runnable = [r for r in red if any(c in got for c in r.split('|'))]
        green = [r for r in runnable if all(got.get(c, True) for c in r.split('|'))]
        offline += 1
        say(bool(runnable) and not green, f'     offline red: {[c for c, v in got.items() if not v]}' + (f'; STAYED GREEN {green}' if green else ''))
    print(f'{offline} mutations red offline; {len(db)} decided only on the database: {", ".join(db)}')
    say(not static_problems(all_files()), f'text rules green on the committed files {static_problems(all_files())}')
    for what, p, old, new, _ in COLLISIONS:
        hit = [l for l in edit(all_files()[p], old, new, what).split('\n') if l not in all_files()[p].split('\n')]
        say(bool(hit), f'MUTATION APPLIED collision, {what}: + {hit[0].strip()[:150] if hit else "NOTHING"}')
    for what, files, latest, readme, words in plants():
        got = static_problems(files, latest, readme)
        say(any(words in g for g in got), f'text rule red on: {what}' + ('' if got else ' STAYED GREEN'))
    # the judge
    meta = lambda c, **k: {'call': c, 'migration_md5': M.MIG_MD5, 'rollback_md5': md5(M.ROLLBACK), **k}
    good = {c: {'clean': {x: 'PASS' for x in H.CHECKS}, **{u: {x: 'FAIL: x' if any(x in r.split('|') for r in H.MUT[u][1]) else 'PASS' for x in H.CHECKS} for u in us}} for c, us in H.CALLS.items()}
    wrap = lambda calls, **k: ''.join(json.dumps({'message': f'ERROR: P0001: {H.MARK} ' + json.dumps({'meta': meta(c, **k), 'units': u}) + '\nCONTEXT: x'}) + '\nHTTP 400\n' for c, u in calls.items())
    alter = lambda c, u, x, v: {**good, c: {**good[c], u: {**good[c][u], x: v} if x else v}}
    first = H.CALLS['c1'][0]
    cases = [('a good answer', wrap(good), None, False), ('s0 alone as s0', wrap({'s0': good['s0']}), 's0', False), ('s0 alone as all', wrap({'s0': good['s0']}), None, True),
             ('other files', wrap(good, migration_md5='0'), None, True), ('a clean check red', wrap(alter('c2', 'clean', 'C_off_every_tool', 'FAIL: x')), None, True),
             ('a clean check missing', wrap(alter('c2', 'clean', 'C_off_every_tool', None)), None, True),
             ('a mutation that stays green', wrap(alter('c1', first, None, {x: 'PASS' for x in H.CHECKS})), None, not green_ok),
             ('a mutation that did not apply', wrap(alter('c1', first, 'T_applied', 'FAIL: x')), None, True),
             ('a unit not run', wrap(alter('c3', H.CALLS['c3'][-1], None, 'NOT RUN: 20 s used')), None, True), ('a call twice', wrap(good) + wrap({'s0': good['s0']}), None, True),
             ('a committed call', wrap(good) + 'HTTP 200\n', None, True), ('no answer', 'HTTP 400', None, True)]
    if green_ok:
        print('NEGATIVE CONTROL: a mutation that stays green is expected to be judged fine; this selftest must exit 1')
    for what, text, only, want in cases:
        say(bool(judge(text, only)[0]) == want, f'judge: {what}')
    missed = [f'{c} {u} {r}' for c, us in H.CALLS.items() for u in us for r in H.MUT[u][1]
              if not judge(wrap({**good, c: {**good[c], u: {**good[c][u], **{x: 'PASS' for x in r.split('|')}}}}))[0]]
    say(not missed, f'judge: each named check alone staying green is caught {missed}')
    print(f'checks per unit: {len(H.CHECKS)}; mutations: {len(H.MUT)}; calls: {len(H.CALLS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} wrong'))
    return 1 if wrong else 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    files = all_files()
    if cmd == 'write':
        for p, t in files.items():
            with open(os.path.join(M.REPO, p), 'w', encoding='utf-8', newline='\n') as f:
                f.write(t)
            print(f'wrote {p} ({md5(t)})')
    if cmd in ('write', 'check'):
        bad = [f'{p} differs from what gen.py writes' for p, t in files.items() if not os.path.exists(os.path.join(M.REPO, p)) or rd(p) != t]
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'{len(files)} files match; text rules OK')
        return 1 if bad else 0
    if cmd == 'model':
        r = run_model(M.NEW)
        print('\n'.join(f"{'ok ' if v else 'RED'} {k}" for k, v in r.items()))
        return 0 if all(r.values()) else 1
    if cmd == 'sends':
        for p in [f'{REL}/{n}' for n in H.FNAME.values()] + [PRE_P, AP_P, POST_P, RB_P, MIG]:
            print(f'{md5(files[p])}  {len(files[p]):>7}  {p}')
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        bad, lines = judge(open(argv[2], encoding='utf-8').read(), argv[3] if len(argv) == 4 else None)
        print('\n'.join(lines + (bad or [f"{argv[3] if len(argv) == 4 else 'all calls'}: OK"])))
        return 1 if bad else 0
    if cmd == 'selftest':
        return selftest('--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
