#!/usr/bin/env python3
"""BACKLOG-4297: migration 20270109100000 (an e-mail notice for every change of the AI app connections switch) and its rolled-back controls.

  python3 -I gen.py                 write the migration, apply, rollback, pre-check, post-check and the calls
  python3 -I gen.py check           fail if a written file differs, or a text rule is red
  python3 -I gen.py sends           md5 of every file, in sending order
  python3 -I gen.py tables          the README's tables: the calls and what each needs, the time of every unit, the other reds and why
  python3 -I gen.py judge <answers> [call]
  python3 -I gen.py selftest [--control-green-ok]   the recipients statement and the claim's order offline (model.py; SQLite), every mutation applied and, where the
                                    model can run it, red; text rules on plants; the judge on planted answers (negative control: exits 1)
Texts: migration.py. Calls and mutations: harness.py. PostgreSQL has not parsed any of these files."""
import importlib.util
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H  # noqa: E402
import migration as M  # noqa: E402
import model  # noqa: E402
from migration import MIG, REL, V, md5, rd  # noqa: E402

_spec = importlib.util.spec_from_file_location('sql_scan', os.path.join(M.HERE, '..', 'backlog-4275-trim', 'sql_scan.py'))
SCAN = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SCAN)
COLUMNS = SCAN.table_columns()
Q, C = '_org_ai_connection_notice_queue', 'org_ai_connection_notice_claim'
RB_P, AP_P, PRE_P, POST_P = (f'{REL}/{n}-{V}.sql' for n in ('rollback', 'apply', 'precheck', 'postcheck'))


def all_files():
    return {**M.FILES, **H.files()}


def static_problems(files):
    bad, mig, rb = [], files[MIG], files[RB_P]
    top = H.H1.statements(mig)
    if top[0] != "SET LOCAL lock_timeout = '3s';" or not top[1].startswith('DO $pre4297n$') or not top[-1].startswith('DO $post4297n$'):
        bad.append('migration: not lock_timeout, pre-check, ..., post-check')
    if sorted(re.findall(r'(?m)^CREATE OR REPLACE FUNCTION public\.(\w+)\(', mig)) != sorted(M.FN):
        bad.append(f'migration: does not write exactly {sorted(M.FN)}')
    for m in re.finditer(r'(?m)^(ALTER|DROP|TRUNCATE|UPDATE|INSERT|DELETE|CREATE (?!OR REPLACE FUNCTION))\b.*', mig):
        if not re.match(rf'(CREATE TABLE|ALTER TABLE) {re.escape(M.T)} |CREATE INDEX org_ai_connection_notices_\w+ ON {re.escape(M.T)} |CREATE TRIGGER {M.TRG} AFTER INSERT ON ', m.group(0)):
            bad.append(f'migration: changes something else: {m.group(0)[:80]}')
    if f'REVOKE TRUNCATE ON TABLE {M.T} FROM anon, authenticated;' not in mig or f'REVOKE ALL ON TABLE {M.T} FROM PUBLIC, anon, authenticated, service_role;' not in mig or f'ALTER TABLE {M.T} ENABLE ROW LEVEL SECURITY;' not in mig:
        bad.append('migration: the notice table is not closed')
    for fn, (secdef, roles) in M.MODES.items():
        s = M.stmt_of(mig, fn)
        acl = [l for l in s.split('\n') if l.startswith(('REVOKE ', 'GRANT '))]
        if len(acl) != 1 + len(roles) or not acl[0].endswith('FROM PUBLIC, anon, authenticated, service_role;') or [l.split(' TO ')[1] for l in acl[1:]] != [r + ';' for r in roles]:
            bad.append(f'{fn}: grants are {acl}')
        if secdef and "IF auth.role() IS DISTINCT FROM 'service_role' THEN" not in s:
            bad.append(f'{fn}: does not check its caller')
        if ('SECURITY DEFINER' in s) != secdef:
            bad.append(f'{fn}: mode')
        if f'DROP FUNCTION {M.SIGS[fn]};' not in rb:
            bad.append(f'rollback: does not drop {fn}')
    on = M.stmt_of(mig, '_org_ai_connection_notice_on_change')
    if " SET lock_timeout = '1s' AS $fn$" not in on or mig.count(M.CONFIG_MD5['_org_ai_connection_notice_on_change']) != 1 or files[POST_P].count('lock_timeout=1s') != 2:
        bad.append('the trigger function: no lock limit, or no post-check pins it')
    for p in (MIG, RB_P):
        if re.search(r'REFERENCES auth\.|LOCK TABLE[^;]*auth\.|(ALTER|DROP) TABLE auth\.|(INSERT INTO|UPDATE|DELETE FROM) auth\.', files[p]):
            bad.append(f'{p}: locks or writes auth.users')
    for l in stop_lines() + time_lines() + red_lines():
        if l not in rd(f'{REL}/README.md'):
            bad.append(f'README: a table lacks this line (gen.py tables): {l[:120]}')
    if H.UNIT_TEXT != H.UNIT_PIN:
        bad.append(f'harness: what a unit runs has changed ({H.UNIT_TEXT}): the times of sitting 3 are not its times any more')
    # the test database holds real brokerages: nothing in a unit may rest on there being none
    if re.search(r"changes_without_notices' = '\d", H.BODY) or H.BODY.count('gap0') != 4:
        bad.append('harness: a gap check compares with a fixed number, not with where the unit started')
    if not re.search(r"pg_temp\.settle\(\).*pg_temp\.setc\('AD', 'OT', false\)", H.BODY, re.S) or 'changes_last_7_days' in H.FIXTURES or 'last 7 days' in H.FIXTURES:
        bad.append('harness: other brokerages are not set aside first, or their changes stop a call')
    # a check must answer red on any input, never raise: jsonb_object_keys and jsonb_array_* raise on a scalar. Keys go through pg_temp.keys, and
    # arrays only come from pg_temp.mine, which always answers one
    # a list built without an order comes in any order: every aggregate that builds one says its order
    for p, t in files.items():
        for m in re.finditer(r'\b(jsonb_agg|json_agg|array_agg|string_agg)\(', t):
            depth, i = 1, m.end()
            while depth:
                depth += {'(': 1, ')': -1}.get(t[i], 0)
                i += 1
            if 'ORDER BY' not in t[m.end():i]:
                bad.append(f'{p}: {m.group(0)}...) without ORDER BY: {t[m.start():i][:80]}')
    raw = 'jsonb_object_keys(' in H.BODY
    for m in re.finditer(r'jsonb_array_(?:elements|length)\((\w+)', H.BODY):
        raw |= m.group(1) != 'pg_temp' and re.findall(rf'(?<!\w){m.group(1)} := (\S+?)\(', H.BODY[:m.start()])[-1:] != ['pg_temp.mine']
    raw |= any(not x.startswith('.mine(') for x in re.findall(r'jsonb_array_(?:elements|length)\(pg_temp(\.\w+\()', H.BODY))
    if raw:
        bad.append('harness: a check may raise on a scalar')
    # phase 1's rollback refuses while a function names its tables
    if 'org_ai_connection_settings' not in M.prosrc(M.FN[Q]):
        bad.append("phase 1's rollback would not see this migration")
    for p in (PRE_P, POST_P):
        code = '\n'.join(l for l in files[p].split('\n') if not l.startswith('--'))
        bare = re.sub(r"'(?:[^']|'')*'", "''", code)
        if not code.startswith('WITH ') or bare.count(';') != 1 or re.search(r'(?i)\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|CREATE|ALTER|DROP|GRANT|REVOKE|DO|SET|CALL|LOCK|COPY|INTO|EXECUTE)\b', bare):
            bad.append(f'{p}: not one read-only statement')
        if '::integer::text END AS answer' not in code:
            bad.append(f'{p}: does not raise when a term is red')
    # names that only clash when a body runs (../backlog-4275-trim/sql_scan.py)
    for p, t in files.items():
        bad += [f'{p}: {x}' for x in SCAN.problems(t, COLUMNS)]
    for p, t in files.items():
        if '/harness-' not in p:
            continue
        own = H.H1.harness_own(t)
        bad += H.P1.pg_temp_problems(p, t)
        if re.findall(r"(?m)^SET LOCAL (\w+) = '(\w+)';", own.split('CREATE TEMP TABLE')[0]) != [('statement_timeout', '25s'), ('lock_timeout', '3s'), ('idle_in_transaction_session_timeout', '60s'), ('transaction_timeout', '30s')]:
            bad.append(f'{p}: the time limits are not 25 s, 3 s, 60 s, 30 s')
        if re.search(r'\bCOMMIT\b', own.replace('ON COMMIT DROP', '')) or not own.rstrip().endswith('$;') or own.count(f"RAISE EXCEPTION '{H.MARK} ") != 1:
            bad.append(f'{p}: may commit, or does not end in the answer')
        for m in re.finditer(r'(?s)CREATE FUNCTION pg_temp\.(\w+)\([^)]*\)[^$]*?LANGUAGE sql[^$]*?\$h\$(.*?)\$h\$', own):
            for call, name in set(re.findall(r'pg_temp\.(?:(\w+)\(|(t_\w+))', m.group(2))):
                if (f'CREATE FUNCTION pg_temp.{call}(' if call else f'CREATE TEMP TABLE {name} ') not in own[:m.start()]:
                    bad.append(f'{p}: the sql helper {m.group(1)} is created before {call or name}')
    if sorted(u for c in H.CALLS.values() for u in c) != sorted(H.MUT) or len(set(H.CHECKS)) != len(H.CHECKS):
        bad.append('harness: a mutation is in no call or in two, or a check name is used twice')
    bad += [f'{u}: names a check that does not exist: {c}' for u, (_, red) in H.MUT.items() for c in red if c not in H.CHECKS]
    return bad


def stop_lines():
    """per call: what it needs with the times known today; the judge prints the same line with the times of the sitting"""
    return [f'| {n} | {c} | `{H.FNAME[c]}` | {len(us)} | {sum(u == "clean" for u in us) or "-"} | {sum(u in H.RUNS for u in us) or "-"} | {", ".join(u for u in us if u in H.MUT) or "-"} | {H.say_needs(c)} |'
            for n, (c, us) in enumerate(H.UNITS.items(), 1)]


def time_lines():
    """every unit of the kit: what was measured, in which sitting, whether it is still that unit, and what the plan counts with"""
    ms = lambda v: f'{v:.0f}' if v is not None else 'never ran'
    out = [f'| clean | {min(H.CLEAN1):.0f} to {max(H.CLEAN1):.0f} | {H.SAT2["clean"]:.0f} | {min(H.CLEAN3):.0f} to {max(H.CLEAN3):.0f} | measured | {H.bound_ms("clean"):.0f} |',
           f'| a repeated run | - | - | - | unmeasured: the clean unit plus a fixture of its own | at most {H.bound_ms("run01")} |']
    for u in sorted(H.MUT, key=lambda u: (u not in H.SAT3, u)):
        out.append(f'| `{u}`{" (30 cases)" if u in H.SWEPT else ""} | {ms(H.SAT1.get(u))} | {ms(H.SAT2.get(u)) if u in H.SAT2 else "-"} | {ms(H.SAT3[u]) if u in H.SAT3 else "-"} | '
                   + ('measured' if u in H.SAT3 else 'unmeasured') + f' | {"" if u in H.SAT3 else "at most "}{H.bound_ms(u):.0f} |')
    return out


def red_lines():
    return [f'| `{u}` | {", ".join(H.MUT[u][1])} | {", ".join(sorted(set(H.ALSO[u]) - set(H.MUT[u][1])))} | {H.WHY[u]} |' for u in H.MUT if u in H.ALSO]


def in_effect(u, got):
    """what was really in place while the unit ran: exactly the committed state, plus exactly what the mutation changes"""
    want, live, ran = H.EXPECT.get(u, H.CLEAN_LIVE), got.get('live'), got.get('ran_as')
    if not isinstance(live, dict):
        return [f'does not say what was in place (live is {str(live)[:80]})']
    out = [f'NOT IN EFFECT: {k} is {str(live.get(k))[:80]!r}, must be {v!r}' for k, v in want.items() if live.get(k) != v] + [f'live names {k}, which nothing expects' for k in live if k not in want]
    if u in H.MUT and got.get('differs') != sorted(H.changes(u)):
        out.append(f"differs from the clean unit in {got.get('differs')}, must be {sorted(H.changes(u))}")
    if ran != H.RAN_AS:
        out.append(f'ran as {ran}, must be {H.RAN_AS}')
    return out


def judge(text, only=None):
    bad, calls, metas, lines = [], {}, {}, []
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
            bad.append(f"{meta['call']}: made for other files")
        if meta['call'] in calls:
            bad.append(f"{meta['call']}: answered twice")
        calls[meta['call']], metas[meta['call']] = a['units'], meta
        for u, got in a['units'].items():
            if isinstance(got, dict) and 'others' in got:
                lines.append(f"{meta['call']} {u}: other brokerages: {json.dumps(got['others'])}")
            if isinstance(got, dict) and 'place' in got:
                lines.append(f"{meta['call']} {u}: run {got.get('run')}, OX's notice handed out as number {got['place']}; in the sweep {json.dumps(got.get('sweep'))}")
            if isinstance(got, dict) and u in H.MUT:
                more = [c for c in H.checks_of(u) if got.get(c) != 'PASS' and c not in H.MUT[u][1]]
                lines.append(f"{meta['call']} {u}: also red {', '.join(more) or '-'}")
            if isinstance(got, dict) and u in H.MUT:
                lines.append(f"{meta['call']} {u}: differs {json.dumps(got.get('differs'))} " + ' '.join(str((got.get('live') or {}).get(k))[:40] for k in got.get('differs') or []))
        lines.append(f"{meta['call']}: total_s {meta.get('total_s')}; unit_ms {json.dumps(meta.get('unit_ms'))}")
    for call in [only] if only else H.UNITS:
        if call not in calls:
            bad.append(f'{call}: no answer')
            continue
        for u in H.UNITS[call]:
            got = calls[call].get(u)
            if not isinstance(got, dict):
                bad.append(f'{call} {u}: {str(got)[:300]}')
                continue
            bad += [f'{call} {u}: {x}' for x in in_effect(u, got)]
            if u in ['clean'] + H.RUNS:
                bad += [f'{call} {u}: {c} {str(got.get(c, "missing"))[:300]}' for c in H.checks_of(u) if got.get(c) != 'PASS']
            else:
                if isinstance(H.MUT[u][0], str) and got.get('T_applied') != 'PASS':
                    bad.append(f"{call} {u}: did not apply ({str(got.get('T_applied'))[:200]})")
                bad += [f'{call} {u}: {r} ' + ('missing' if r not in got else 'stayed green (not a control)') for r in H.MUT[u][1] if got.get(r, 'PASS') == 'PASS']
                # any other check that is red: a problem, unless the table says why it may be (harness.py, ALSO)
                bad += [f'{call} {u}: {c} is red and nothing says why it may be: {str(got.get(c, "missing"))[:200]}' for c in H.checks_of(u) if got.get(c) != 'PASS' and c not in H.may_be_red(u)]
    # the time rule: does the NEXT call fit, given the slowest unit of each kind so far
    if only in calls:
        order, seen = list(H.UNITS), {}
        for c, m in metas.items():
            for u, t in (m.get('unit_ms') or {}).items():
                if isinstance(t, (int, float)) and (u == 'clean' or u in H.RUNS or u in H.MUT):
                    seen[H.kind(u)] = max(seen.get(H.kind(u), 0), t)
        if not metas[only].get('unit_ms'):
            bad.append(f'{only}: no unit times: STOP')
        if only != order[-1]:
            nxt = order[order.index(only) + 1]
            fits = H.needs(nxt, seen)[1] <= H.STOP_MS
            lines.append(f'next {nxt} ({H.FNAME[nxt]}): {H.say_needs(nxt, seen)}, limit {H.STOP_MS} ms: {"send" if fits else "STOP"}')
            if not fits:
                bad.append(f'STOP: {nxt} would need {H.needs(nxt, seen)[1]:.0f} ms, over {H.STOP_MS} ms: do not send it')
    # the repeated clean unit: per file, and all 12 together
    asked = [c for c in ([only] if only else H.UNITS) if c in H.REPEATS and c in calls]
    names = [u for c in asked for u in H.REPEATS[c]]
    runs = [g for c in asked for g in (calls[c].get(u) for u in H.REPEATS[c]) if isinstance(g, dict)]
    if names and len({g.get('run') for g in runs}) != len(names):
        bad.append('the runs did not each build their own fixture')
    for c in H.ORDERED if names else []:
        n = sum(g.get(c) == 'PASS' for g in runs)
        lines.append(f'repeated clean unit: {c} {n} of {len(names)}')
        if n != len(names):
            bad.append(f'repeated clean unit: {c} holds in {n} of {len(names)} runs')
    return bad, lines


def plants():
    f = all_files()
    sub = lambda p, a, b: {**f, p: M.edit(f[p], a, b, 'plant')}
    c0 = f"{REL}/{H.FNAME['s0']}"
    done = M.FN['org_ai_connection_notice_done']
    return [('the claim granted to authenticated', sub(MIG, 'GRANT EXECUTE ON FUNCTION public.org_ai_connection_notice_claim(integer) TO service_role;', 'GRANT EXECUTE ON FUNCTION public.org_ai_connection_notice_claim(integer) TO authenticated;'), 'grants are'),
            ('done without its caller check', sub(MIG, done, done.replace("auth.role() IS DISTINCT FROM 'service_role'", 'false')), 'does not check its caller'),
            ('the setter replaced', {**f, MIG: f[MIG] + 'CREATE OR REPLACE FUNCTION public.set_org_ai_connections(p_org uuid)\n$fn$;\n'}, 'does not write exactly'),
            ('another table altered', sub(MIG, 'CREATE TRIGGER', f'ALTER TABLE {M.AUD} ADD COLUMN x int;\nCREATE TRIGGER'), 'changes something else'),
            ('no TRUNCATE revoke', sub(MIG, f'REVOKE TRUNCATE ON TABLE {M.T} FROM anon, authenticated;\n', ''), 'not closed'),
            ('no lock limit on the trigger function', sub(MIG, " SET lock_timeout = '1s' AS $fn$", ' AS $fn$'), 'no lock limit'),
            ('a post-check that does not pin it', {**f, POST_P: f[POST_P].replace(", 'lock_timeout=1s'", '')}, 'no lock limit'),
            ('a foreign key to auth.users', sub(MIG, '  user_id          uuid NOT NULL,', '  user_id          uuid NOT NULL REFERENCES auth.users (id),'), 'locks or writes auth.users'),
            ('a function left by the rollback', sub(RB_P, 'DROP FUNCTION public.org_ai_connection_notice_claim(integer);\n', ''), 'does not drop org_ai_connection_notice_claim'),
            ('a write in the pre-check file', {**f, PRE_P: f[PRE_P] + 'DELETE FROM public.x;\n'}, 'not one read-only statement'),
            ('a post-check that only answers', sub(POST_P, '::integer::text END AS answer', '::text END AS answer'), 'does not raise'),
            ('a call that commits', {**f, c0: f[c0] + 'COMMIT;\n'}, 'may commit'), ('a longer limit', sub(c0, "transaction_timeout = '30s'", "transaction_timeout = '90s'"), 'time limits'),
            ('a list built without an order (the helper as it was sent on 26 December)', sub(c0, 'jsonb_agg(x.v ORDER BY x.i)', 'jsonb_agg(x.v)'), 'without ORDER BY'),
            ('a variable that is also a table alias', sub(c0, 'i2 text; cnt bigint;', 'i2 text; n bigint; cnt bigint;'), 'alias'),
            ('a helper that is not there', sub(c0, 'CREATE FUNCTION pg_temp.due_now(', 'CREATE FUNCTION pg_temp.due_then('), 'pg_temp.due_now')]


def selftest(green_ok):
    wrong, offline, db = 0, 0, []

    def say(ok, text):
        nonlocal wrong
        wrong += not ok
        print(('ok  ' if ok else 'BAD ') + text)
    clean = model.checks(M.FN[Q])
    say(all(clean.values()) and set(clean) <= set(H.CHECKS), f'offline, committed text: {len(clean)} checks, red: {[k for k, v in clean.items() if not v]}')
    got, counted = model.sweep(M.FN[Q])
    say(got == ['admin/active', 'it_admin/active'], f'offline, 4 roles x 6 statuses: a notice goes to {got}')
    say(counted == ['0>1', '1>0', 'None>0'], f'offline, 6 before/after pairs: counted as a change {counted} (None: never set, which is on)')
    say(model.identities(M.FN[Q]), 'offline, who made the change: display name, first and last name, none, 200 characters, no account')
    k = model.copies(M.FN)
    say(all(k.values()), f'offline, the copy of who made the change, per way a notice ends: {k}')
    o = model.order_sweep(M.FN[C])
    say(all(o.values()), f'offline, the order of the answer: 36 cases, 2 sets of random ids, 2 orders of writing: {o}')
    # the boundary cases left out of a mutation unit: only where no offline run turns them red
    for u, (what, red) in H.MUT.items():
        fn = re.match(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', what) if isinstance(what, str) else None
        if fn and fn.group(1) in (Q, C):
            ok = model.order_sweep(what)['C_fair_sweep'] if fn.group(1) == C else model.recipients_sweep(what)
            say(ok or u in H.SWEPT, f'MUTATION APPLIED {u}: the 30 cases {"stay green" if ok else "GO RED"}; its unit {"runs" if u in H.SWEPT else "leaves out"} them')
    say(model.recipients_sweep(M.FN[Q]) and sorted(c for c in H.UNITS if not {'clean', *H.RUNS} & set(H.UNITS[c])) == [], 'offline, the 30 cases with the committed recipients: green; every call has a clean unit')
    for u, (what, red) in H.MUT.items():
        fn = re.match(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', what) if isinstance(what, str) else None
        if fn and fn.group(1) in (Q, C):
            ok = model.exact_as_checked(what) if fn.group(1) == C else model.something_to_hand_out(what)
            say(ok != ('C_order_exact' in H.may_be_red(u)), f'MUTATION APPLIED {u}: C_order_exact {"stays green" if ok else "GOES RED, and is listed"}')
    # other brokerages' changes in the same database
    say(model.earlier_changes(M.FN[Q]), 'offline, earlier changes of other brokerages: their admin is told of the two real ones, nobody else')
    for u, (what, red) in H.MUT.items():
        if isinstance(what, str) and what.startswith(f'CREATE OR REPLACE FUNCTION public.{Q}('):
            ok = model.earlier_changes(what)
            say(ok or 'C_earlier_changes_told' in H.may_be_red(u), f'MUTATION APPLIED {u}: C_earlier_changes_told {"stays green" if ok else "GOES RED, and is listed"}')
    say(all(model.foreign_gap(M.FN[C], n) for n in (0, 1, 2, 7)), "offline, the gap checks with 0, 1, 2 and 7 changes of others nobody was told about: a clean unit passes, the kit's own gap is seen and seen closed")
    say(model.foreign_gap(M.FN[C], 0, True) and not any(model.foreign_gap(M.FN[C], n, True) for n in (1, 2, 7)), 'MUTATION APPLIED: the gap checks against 1 and 0 instead of the difference: green alone, red with 1, 2 or 7 changes of others')
    hidden = H.MUT['M_gap_hidden'][0]
    say(not any(model.foreign_gap(hidden, n) for n in (0, 1, 2, 7)), "MUTATION APPLIED M_gap_hidden: with 0, 1, 2 or 7 changes of others the kit's own gap is still missed: red")
    say(all(model.foreign_due(M.FN[C], n, True) for n in (1, 5, 40)) and not any(model.foreign_due(M.FN[C], n, False) for n in (1, 5, 40)), 'MUTATION APPLIED: due notices of 1, 5 or 40 other brokerages not set aside: the order checks go red; set aside: green')
    # claims whose order is not determined, or not fair when times tie: refused
    final, ranked = 'ORDER BY u.turn, u.changed_at, u.id', 'PARTITION BY a.organization_id ORDER BY x.changed_at, x.id'
    for what, old, new in (('the answer ordered by the random id', final, 'ORDER BY u.id'), ('the answer without a unique last key', final, 'ORDER BY u.turn, u.changed_at'),
                           ('time before turn', final, 'ORDER BY u.changed_at, u.turn, u.id'), ('the turn without a unique last key', ranked, 'PARTITION BY a.organization_id ORDER BY x.changed_at'),
                           ('the choice of rows without the turn', 'ORDER BY r.turn, x.changed_at, x.id', 'ORDER BY x.changed_at, x.id')):
        t = M.edit(M.FN[C], old, new, what)
        o = model.order_sweep(t)
        say(not all(o.values()), f'MUTATION APPLIED: {new}: refused offline ({what}) {o}')
    f = model.fair(M.FN[C])
    g = model.gaps(M.FN[C])
    say(all(g.values()), f'offline, changes without notices (9 cases) and deleted accounts (5 rows): {g}')
    say(all(f.values()), f'offline, the claim with 200 due rows of one brokerage before 1 of another: {f}')
    for u, (what, red) in H.MUT.items():
        text = what if isinstance(what, str) else next(iter(what.values()))
        ref = (M.ROLLBACK if 'rb' in what else M.MIGRATION).split('\n')
        diff = [l for l in text.split('\n') if l.strip() and l not in ref]
        whole = M.stmt_of(M.MIGRATION, re.search(r'public\.(\w+)\(', text).group(1)) if text.startswith('CREATE OR') else ''
        gone = [l for l in (M.MIGRATION if 'mig' in what and not isinstance(what, str) else whole).split('\n') if l not in text.split('\n')]
        say(bool(diff or gone), f'MUTATION APPLIED {u}: ' + (f'+ {diff[0].strip()[:130]}' if diff else f'- {gone[0].strip()[:130]}' if gone else 'NOTHING CHANGED'))
        queued = text.startswith(f'CREATE OR REPLACE FUNCTION public.{Q}(')
        claim = {'M_oldest_first': lambda t: {**model.fair(t), **model.order_sweep(t)}, 'M_one_per_brokerage': model.fair, 'M_fair_but_sent_last': model.order_sweep, 'M_order_by_random_id': model.order_sweep, 'M_sent_again': model.fair, 'M_gap_hidden': model.gaps, 'M_gap_every_call': model.gaps,
                 'M_deleted_handed_out': model.gaps, 'M_deleted_alerted': model.gaps}.get(u)
        if u.startswith('M_copy_'):
            fn = re.search(r'public\.(\w+)\(', what).group(1)
            claim = lambda t, fn=fn: model.copies({**M.FN, fn: t})
        if not queued and claim is None:
            db.append(u)
            continue
        offline += 1
        r = model.checks(what) if queued else claim(what)
        say(not any(r.get(c, False) for c in red) and any(not v for v in r.values()), f'     offline red: {[c for c, v in r.items() if not v]}')
    print(f'{offline} mutations red offline; {len(db)} decided only on the database: {", ".join(db)}')
    say(not static_problems(all_files()), f'text rules green on the committed files {static_problems(all_files())}')
    for what, files, words in plants():
        say(any(words in g for g in static_problems(files)), f'text rule red on: {what}')
    body = H.BODY
    H.BODY = M.edit(body, "pg_temp.keys(x -> 'changed_by') = 'email,name'", "(SELECT string_agg(k, ',') FROM jsonb_object_keys(x -> 'changed_by') k) = 'email,name'")
    say('harness: a check may raise on a scalar' in static_problems(all_files()), 'text rule red on: a check that raises when changed_by is null')
    H.BODY = M.edit(body, 'c := pg_temp.mine(raw);', 'c := pg_temp.claim(20);')
    say('harness: a check may raise on a scalar' in static_problems(all_files()), 'text rule red on: a check that reads the raw answer as an array')
    H.BODY = M.edit(body, "= gap0 + 1 AND", "= 1 AND")
    say(any('fixed number' in x for x in static_problems(all_files())), 'text rule red on: a gap check against a fixed number')
    H.BODY = M.edit(body, 'others := pg_temp.settle();', 'PERFORM pg_temp.claim(0);')
    say(any('not set aside first' in x for x in static_problems(all_files())), 'text rule red on: other brokerages not set aside')
    H.BODY = body
    state = lambda u: {'live': H.EXPECT[u], 'ran_as': H.RAN_AS, **({} if u == 'clean' else {'differs': sorted(H.changes(u))})}
    good = {c: {'clean': {**state('clean'), **{x: 'PASS' for x in H.checks_of('clean')}}, **{u: {'T_applied': 'PASS', **state(u), **{x: 'FAIL: x' if x in H.MUT[u][1] else 'PASS' for x in H.checks_of(u)}} for u in us}} for c, us in H.CALLS.items()}
    for c, us in H.REPEATS.items():
        good[c] = {u: {**state('clean'), 'run': u, 'place': 2, 'sweep': [], **{x: 'PASS' for x in H.CHECKS}} for u in us}
    wrap = lambda calls, **k: ''.join(json.dumps({'message': f'ERROR: P0001: {H.MARK} ' + json.dumps({'meta': {'call': c, 'migration_md5': M.MIG_MD5, 'rollback_md5': md5(M.ROLLBACK), **k}, 'units': u}) + '\nCONTEXT: x'}) + '\nHTTP 400\n' for c, u in calls.items())
    alter = lambda c, u, x, v: {**good, c: {**good[c], u: {**good[c][u], x: v} if x else v}}
    first = H.CALLS['c1'][0]
    at = lambda u: next(c for c, us in H.CALLS.items() if u in us)
    # the time rule: a slow unit stops the next call only when that call would not fit
    usual = {'s0': {'clean': 1432.4, 'M_no_trigger': 1040.2}, 'c1': {'clean': 1044.0, 'M_to_admins_only': 888.5, 'M_to_any_status': 811.0}, 'c2': {'clean': 1039.1, 'M_off_only': 300.3}, 'r1': {'run01': 1100.0},
             'w1': {'clean': 1040.0, 'M_one_hour_window': 3951.2}}
    for what, last, change, want in (
            ('the times of sitting 3, after c2', 'c2', {}, False), ('a slow mutation (15 s, without the 30 cases) in c2: r1 has none of its kind', 'c2', {'M_off_only': 15000}, False),
            ('the same in c1: c2 has five of its kind', 'c1', {'M_to_any_status': 15000}, True), ('a mutation with the 30 cases at 12 s in s0: c1 has one', 's0', {'M_no_trigger': 12000}, False),
            ('at 13 s: c1 does not fit any more', 's0', {'M_no_trigger': 13000}, True), ('a clean unit at 2.4 s in c2: six runs fit', 'c2', {'clean': 2400}, False),
            ('at 2.5 s: they do not', 'c2', {'clean': 2500}, True), ('M_one_hour_window as measured in w1: u01 fits', 'w1', {}, False)):
        answered = list(H.UNITS)[:list(H.UNITS).index(last) + 1]
        text = ''.join(wrap({c: good[c]}, unit_ms={**usual.get(c, {'run07': 1100.0}), **(change if c == last else {})}) for c in answered)
        got = [b for b in judge(text, last)[0]]
        say(bool(got) == want and all('STOP' in b for b in got), f'time rule, {what}: {"STOP" if got else "send"}')
    for what, text, only, want in [
            ('a good answer', wrap(good), None, False), ('s0 alone as s0', wrap({'s0': good['s0']}, unit_ms={'clean': 1566.0, 'M_no_trigger': 1086.0}), 's0', False), ('s0 alone as all', wrap({'s0': good['s0']}), None, True), ('other files', wrap(good, migration_md5='0'), None, True),
            ('a clean check red', wrap(alter('c2', 'clean', 'C_leased', 'FAIL: x')), None, True), ('a clean check missing', wrap(alter('c2', 'clean', 'C_leased', None)), None, True),
            ('a mutation that stays green', wrap(alter('c1', first, None, {'T_applied': 'PASS', **state(first), **{x: 'PASS' for x in H.CHECKS}})), None, not green_ok),
            ('a role that is not the one a check needs', wrap(alter('u01', 'clean', 'ran_as', {**H.RAN_AS, 'job': 'postgres/service_role'})), None, True), ('a unit that does not say what was in place', wrap(alter('c1', first, 'live', None)), None, True),
            ('one of the runs with OX not first in line', wrap(alter('r2', 'run07', 'C_fair_sent_early', 'FAIL: x')), None, True), ('a run missing', wrap(alter('r2', 'run12', None, None)), None, True),
            ('a run of the second file on a fixture of the first', wrap(alter('r2', 'run07', 'run', 'run01')), None, True), ('r1 alone as r1', wrap({'r1': good['r1']}, unit_ms={'run01': 1600}), 'r1', False),
            ('a clean unit without the boundary cases', wrap(alter('u05', 'clean', 'C_fair_sweep', None)), None, True), ('a repeated run without them', wrap(alter('r1', 'run03', 'C_fair_sweep', None)), None, True),
            ('s0 as it was in sitting 3', wrap({'s0': good['s0']}, unit_ms={'clean': 1432.4, 'M_no_trigger': 1040.2}), 's0', False), ('s0 without times', wrap({'s0': good['s0']}), 's0', True),
            ('two runs on one fixture', wrap(alter('r1', 'run02', 'run', 'run01')), None, True),
            ('a red check nothing explains, in a mutation unit', wrap(alter(at('M_table_readable'), 'M_table_readable', 'C_order_exact', 'FAIL: x')), None, True),
            ('a red check the table explains, in a mutation unit', wrap(alter(at('M_name_read_later'), 'M_name_read_later', 'C_on_says', 'FAIL: x')), None, False),
            ('a mutation that did not apply', wrap(alter('c1', first, 'T_applied', 'FAIL: x')), None, True), ('a unit not run', wrap(alter('c2', H.CALLS['c2'][-1], None, 'NOT RUN: 20 s used')), None, True),
            ('a call twice', wrap(good) + wrap({'s0': good['s0']}), None, True), ('a committed call', wrap(good) + 'HTTP 200\n', None, True), ('no answer', 'HTTP 400', None, True)]:
        say(bool(judge(text, only)[0]) == want, f'judge: {what}')
    # a mutation that silently does not apply: every check answers as if it had, but the committed state was in place
    silent = {**state('clean'), 'differs': []}
    missed = [f'{c} {u}' for c, us in H.CALLS.items() for u in us if not any('NOT IN EFFECT' in b for b in judge(wrap({**good, c: {**good[c], u: {**good[c][u], **silent}}}))[0])]
    say(not missed, f'judge: a mutation that silently did not apply is refused, for each of {sum(map(len, H.CALLS.values()))} mutation units {missed}')
    other = [f'{c} {u}' for c, us in H.CALLS.items() for u in us for k in H.changes(u) if not judge(wrap({**good, c: {**good[c], u: {**good[c][u], 'live': {**H.EXPECT[u], k: 'another'}}}}))[0]]
    say(not other, f'judge: another mutant than the generated one in place is refused {other}')
    print(f'checks per unit: {len(H.CHECKS)}; mutations: {len(H.MUT)}; calls: {len(H.UNITS)}\nselftest: ' + ('OK' if not wrong else f'{wrong} wrong'))
    return 1 if wrong else 0


def main(argv):
    cmd, files = argv[1] if len(argv) > 1 else 'write', all_files()
    if cmd == 'write':
        for p, t in files.items():
            with open(os.path.join(M.REPO, p), 'w', encoding='utf-8', newline='\n') as f:
                f.write(t)
    if cmd in ('write', 'check'):
        bad = [f'{p} differs from what gen.py writes' for p, t in files.items() if not os.path.exists(os.path.join(M.REPO, p)) or rd(p) != t] + static_problems(files)
        print('\n'.join(bad) if bad else f'{len(files)} files match; text rules OK')
        return 1 if bad else 0
    if cmd == 'sends':
        for p in [f'{REL}/{n}' for n in H.FNAME.values()] + [PRE_P, AP_P, POST_P, RB_P, MIG]:
            print(f'{md5(files[p])}  {len(files[p]):>6}  {p}')
        return 0
    if cmd == 'tables':
        print('\n'.join(stop_lines() + [''] + time_lines() + [''] + red_lines()))
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        bad, lines = judge(open(argv[2], encoding='utf-8').read(), argv[3] if len(argv) == 4 else None)
        print('\n'.join(lines + (bad or ['OK'])))
        return 1 if bad else 0
    if cmd == 'selftest':
        return selftest('--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
