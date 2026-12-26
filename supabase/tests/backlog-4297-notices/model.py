"""BACKLOG-4297 switch notices: the recipients statement and the claim's choice of rows, run offline as they are written. NOT PostgreSQL.

SQLite runs the INSERT of _org_ai_connection_notice_queue and, of the claim, the CTEs r and c, the count of changes without notices and the
skipping of deleted accounts (schemas 'public' and 'auth' attached, so the names
stay). Stood in for: IS DISTINCT FROM -> IS NOT, btrim, left, least, greatest, now() and intervals as seconds, FOR UPDATE dropped, and
member_status_grants_access, which runs the body its migration wrote. Everything else of the migration (trigger, grants, leases, locks) is
decided only on the database."""
import random
import re
import sqlite3

import harness as H
import migration as M

GRANTS = re.sub(r'\bp_license_status\b', ':s', M.GRANTS_BODY.strip().rstrip(';'))


PROFILES = [(u, f'Fixture 4297 {u}', None, None) for u in H.PEOPLE]


def queue(stmt, changes, members=None, profiles=None, named=False):
    """apply the statement to each change (audit id, brokerage, by, before, after, at); who got what: {audit id: [person, ...]}"""
    c = sqlite3.connect(':memory:')
    c.execute("ATTACH ':memory:' AS public")
    c.execute("ATTACH ':memory:' AS auth")
    c.create_function('btrim', 1, lambda t: None if t is None else t.strip(' '))
    c.create_function('left_', 2, lambda t, n: None if t is None else t[:n])
    c.create_function('public_grants', 1, lambda s: sqlite3.connect(':memory:').execute(GRANTS, {'s': s}).fetchone()[0])
    c.executescript("""CREATE TABLE public.organization_members (organization_id TEXT, user_id TEXT, role TEXT, license_status TEXT);
      CREATE TABLE public.org_ai_connection_settings_audit (id TEXT PRIMARY KEY, organization_id TEXT, changed_by TEXT, enabled_before INT, enabled_after INT, changed_at INT);
      CREATE TABLE public.org_ai_connection_notices (audit_id TEXT NOT NULL, user_id TEXT NOT NULL, changed_at INT NOT NULL, changed_by_email TEXT, changed_by_name TEXT, UNIQUE (audit_id, user_id));
      CREATE TABLE auth.users (id TEXT, email TEXT);
      CREATE TABLE public.users (id TEXT, email TEXT, display_name TEXT, first_name TEXT, last_name TEXT);""")
    for o, u, r, s in H.MEMBERS if members is None else members:
        c.execute('INSERT INTO public.organization_members VALUES (?, ?, ?, ?)', (o, u, r, s))
    for u, disp, first, last in PROFILES if profiles is None else profiles:
        c.execute('INSERT INTO auth.users VALUES (?, ?)', (u, f'{u}@account'))
        c.execute('INSERT INTO public.users VALUES (?, ?, ?, ?, ?)', (u, f'{u}@profile', disp, first, last))
    sql = re.sub(r'/\*.*?\*/', ' ', M.prosrc(stmt))
    for a, b in ((r'\bIS DISTINCT FROM\b', 'IS NOT'), (r'\bpublic\.member_status_grants_access\(', 'public_grants('), (r'\bp_audit\b', ':p'), (r"interval '1 hour'", '3600'), (r'\bleft\(', 'left_(')):
        sql = re.sub(a, b, sql)
    for ch in changes:
        c.execute('INSERT INTO public.org_ai_connection_settings_audit VALUES (?, ?, ?, ?, ?, ?)', ch)
        for _ in range(2):      # twice: the trigger and a later claim may both queue the same change
            c.execute(sql, {'p': ch[0]})
    if named:
        return {a: (m, n) for a, m, n in c.execute('SELECT DISTINCT audit_id, changed_by_email, changed_by_name FROM public.org_ai_connection_notices')}
    out = {ch[0]: [] for ch in changes}
    for a, u in c.execute('SELECT audit_id, user_id FROM public.org_ai_connection_notices ORDER BY 1, 2'):
        out[a].append(u)
    return out


ALL_BEFORE_AFTER = [(b, a) for b in (None, 1, 0) for a in (1, 0)]


def checks(stmt):
    """the harness's checks this can decide, by the harness's names"""
    r = queue(stmt, [('off', 'OT', 'AD', None, 0, 100), ('same', 'OT', 'IT', 0, 0, 101), ('on', 'OT', 'IT', 0, 1, 102), ('xon', 'OX', 'XA', None, 1, 103)])
    return {'C_off_one_each': r['off'] == H.WANT, 'C_changer_included': 'AD' in r['off'], 'C_nobody_else': set(r['off']) <= set(H.WANT), 'C_same_value_none': r['same'] == [],
            'C_two_changes_two_sets': r['off'] == r['on'] == H.WANT, 'C_first_on_none': r['xon'] == [],
            'C_identity_at_change': queue(stmt, [('off', 'OT', 'AD', None, 0, 100)], named=True).get('off') == ('AD@account', 'Fixture 4297 AD')}


def sweep(stmt):
    """every role x status: who gets one; every before / after: which calls count"""
    roles, stats = ('agent', 'broker', 'admin', 'it_admin'), ('active', 'pending', 'unassigned', 'suspended', 'expired', None)
    people = [('O', f'{r}/{s}', r, s) for r in roles for s in stats]
    got = queue(stmt, [('a', 'O', 'x', None, 0, 1)], people)['a']
    ch = queue(stmt, [(f'{b}>{a}', 'O', 'x', b, a, i) for i, (b, a) in enumerate(ALL_BEFORE_AFTER)], people)
    return got, sorted(k for k, v in ch.items() if v)


def identities(stmt):
    """what a notice keeps about the changer: display name, else first and last name, else none; no account: nothing"""
    cases = [('both', 'Pat E', 'Patricia', 'Example'), ('blank', '   ', 'Patricia', 'Example'), ('last', None, None, 'Example'), ('none', '', ' ', None), ('long', 'x' * 201, None, None)]
    got = queue(stmt, [(k, 'O', k, None, 0, 1) for k, *_ in cases] + [('gone', 'O', None, None, 0, 1)], [('O', 'A', 'admin', 'active')], cases, named=True)
    return got == {'both': ('both@account', 'Pat E'), 'blank': ('blank@account', 'Patricia Example'), 'last': ('last@account', 'Example'), 'none': ('none@account', None),
                   'long': ('long@account', 'x' * 200), 'gone': (None, None)}


def claim_order(stmt, rows, limit):
    """rows (id, brokerage, changed_at, status, lease_until, next_attempt_at) at now = 1000: the ids the claim chooses, in its order"""
    body = M.prosrc(stmt)
    sql = body[body.index('  WITH r AS ('):body.index('  u AS (')].rstrip().rstrip(',') + ' SELECT id FROM c'
    for a, b in ((r'/\*.*?\*/', ' '), (r'FOR UPDATE OF x SKIP LOCKED', ''), (r"interval '1 minute'", '60'), (r'\bnow\(\)', '1000'), (r'\bleast\(', 'min('), (r'\bgreatest\(', 'max('), (r'\bp_limit\b', ':n')):
        sql = re.sub(a, b, sql)
    c = sqlite3.connect(':memory:')
    c.execute("ATTACH ':memory:' AS public")
    c.executescript("""CREATE TABLE public.org_ai_connection_settings_audit (id TEXT PRIMARY KEY, organization_id TEXT);
      CREATE TABLE public.org_ai_connection_notices (id TEXT, audit_id TEXT, changed_at INT, status TEXT, lease_until INT, next_attempt_at INT);""")
    for i, o, at, st, lease, nxt in rows:
        c.execute('INSERT INTO public.org_ai_connection_settings_audit VALUES (?, ?)', ('a' + i, o))
        c.execute('INSERT INTO public.org_ai_connection_notices VALUES (?, ?, ?, ?, ?, ?)', (i, 'a' + i, at, st, lease, nxt))
    return [r[0] for r in c.execute(sql, {'n': limit})]


def fair(stmt):
    """200 due rows of brokerage A before 1 of B, the sender's 20: B is in; all claims together hand out every row once"""
    rows = [(f'A{i:03}', 'A', i, 'due', None, 0) for i in range(200)] + [('B', 'B', 900, 'due', None, 0)]
    first, left, got = claim_order(stmt, rows, 20), rows, []
    while left:
        now = claim_order(stmt, left, 20)
        if not now:
            break
        got += now
        left = [r for r in left if r[0] not in now]
    skipped = claim_order(stmt, [('sent', 'A', 1, 'sent', None, 0), ('leased', 'A', 1, 'due', 1061, 0), ('free', 'A', 1, 'due', 1060, 0), ('later', 'A', 1, 'due', None, 1061), ('now', 'A', 2, 'due', None, 1060)], 20)
    return {'C_fair': 'B' in first and len(first) == 20, 'C_fair_drops_none': sorted(got) == sorted(r[0] for r in rows), 'C_sent_never_again': 'sent' not in skipped,
            'only due, free rows': skipped == ['free', 'now']}


def _claim_db():
    c = sqlite3.connect(':memory:')
    c.execute("ATTACH ':memory:' AS public")
    c.execute("ATTACH ':memory:' AS auth")
    c.create_function('public_grants', 1, lambda s: sqlite3.connect(':memory:').execute(GRANTS, {'s': s}).fetchone()[0])
    c.executescript("""CREATE TABLE public.organization_members (organization_id TEXT, user_id TEXT, role TEXT, license_status TEXT);
      CREATE TABLE public.org_ai_connection_settings_audit (id TEXT, organization_id TEXT, enabled_before INT, enabled_after INT, changed_at INT);
      CREATE TABLE public.org_ai_connection_notices (id TEXT, audit_id TEXT, user_id TEXT, status TEXT, last_error TEXT, lease_until INT,
        attempts INT DEFAULT 1, sent_at INT, alerted_at INT, changed_by_email TEXT DEFAULT 'who', changed_by_name TEXT DEFAULT 'Who');
      CREATE TABLE auth.users (id TEXT);""")
    return c


def _run(c, sql):
    for a, b in ((r'--[^\n]*', ' '), (r'/\*.*?\*/', ' '), (r'INTO v_missing', ''), (r'FOR UPDATE SKIP LOCKED', ''), (r"interval '7 days'", '604800'), (r"interval '1 minute'", '60'), (r'\bnow\(\)', '1000000'),
                 (r'\bIS DISTINCT FROM\b', 'IS NOT'), (r'\bpublic\.member_status_grants_access\(', 'public_grants('), (r'UPDATE (public\.\w+) n\b', r'UPDATE \1 AS n')):
        sql = re.sub(a, b, sql)
    return c.execute(sql)


def gaps(stmt):
    """the count of changes without notices, one row at a time; what happens to notices whose account is gone"""
    body = M.prosrc(stmt)
    out = {}
    for name, before, after, at, noticed, role, status, want in [
            ('missed', 1, 0, 999999, 0, 'admin', 'active', 1), ('first', None, 0, 999999, 0, 'it_admin', 'active', 1), ('noticed', 1, 0, 999999, 1, 'admin', 'active', 0),
            ('same value', 0, 0, 999999, 0, 'admin', 'active', 0), ('never set, on', None, 1, 999999, 0, 'admin', 'active', 0), ('nobody to tell', 1, 0, 999999, 0, 'broker', 'active', 0),
            ('only a suspended admin', 1, 0, 999999, 0, 'admin', 'suspended', 0), ('7 days old', 1, 0, 395200, 0, 'admin', 'active', 0), ('just under', 1, 0, 395201, 0, 'admin', 'active', 1)]:
        c = _claim_db()
        c.execute("INSERT INTO public.org_ai_connection_settings_audit VALUES ('a', 'O', ?, ?, ?)", (before, after, at))
        c.execute("INSERT INTO public.organization_members VALUES ('O', 'u', ?, ?)", (role, status))
        if noticed:
            c.execute("INSERT INTO public.org_ai_connection_notices (id, audit_id, user_id, status) VALUES ('n', 'a', 'u', 'due')")
        i = body.index('  SELECT count(*) INTO v_missing')
        out[name] = _run(c, body[i:body.index(';', i)]).fetchone()[0] == want
    c = _claim_db()
    c.execute("INSERT INTO auth.users VALUES ('here')")
    for row in [('gone', 'x', 'due', None, None), ('kept', 'here', 'due', None, None), ('sent', 'x', 'sent', None, None), ('leased', 'x', 'due', None, 1000061), ('free', 'x', 'due', None, 1000060)]:
        c.execute("INSERT INTO public.org_ai_connection_notices (id, audit_id, user_id, status, last_error, lease_until) VALUES (?, 'a', ?, ?, ?, ?)", row)
    if '/*LEASE:deleted*/' in body:
        i = body.rindex('  UPDATE ', 0, body.index('/*LEASE:deleted*/'))
        _run(c, body[i:body.index(';', i)])
    got = dict((i, (s, w)) for i, s, w in c.execute('SELECT id, status, last_error FROM public.org_ai_connection_notices'))
    skip = ('skipped', 'account_deleted')
    return {'C_gap_reported': out['missed'] and out['first'], 'C_gap_closed': all(v for k, v in out.items() if k not in ('missed', 'first')),
            'C_deleted_skipped': got == {'gone': skip, 'kept': ('due', None), 'sent': ('sent', None), 'leased': ('due', None), 'free': skip}}


def _statement(body, mark):
    i = body.rindex('  UPDATE ', 0, body.index(mark))
    return body[i:body.index(';', i)]


def copies(fns):
    """who made the change, in the row: kept while the notice may still be sent or its alert is open, gone when it is finished"""
    kept = lambda c, i='n': c.execute('SELECT changed_by_email IS NOT NULL, changed_by_name IS NOT NULL FROM public.org_ai_connection_notices WHERE id = ?', (i,)).fetchone()
    got = {}
    for st in ('due', 'sent', 'queued', 'skipped', 'failed'):
        c = _claim_db()
        c.create_function('left_', 2, lambda t, n: None if t is None else t[:n])
        c.execute("INSERT INTO public.org_ai_connection_notices (id, status) VALUES ('n', 'due')")
        sql = _statement(M.prosrc(fns['org_ai_connection_notice_done']), 'n.id = p_id').replace('left(', 'left_(')
        for a, b in (('p_id', "'n'"), ('p_attempts', '1'), ('p_status', f"'{st}'"), ('p_error', 'NULL')):
            sql = re.sub(rf'\b{a}\b', b, sql)
        _run(c, sql)
        assert c.execute('SELECT status FROM public.org_ai_connection_notices').fetchone() == (st,), st
        got[st] = kept(c)
    c = _claim_db()
    c.execute("INSERT INTO public.org_ai_connection_notices (id, status) VALUES ('n', 'failed'), ('other', 'failed')")
    _run(c, _statement(M.prosrc(fns['org_ai_connection_notice_gave_up_ack']), '/*ACK:scope*/').replace('= ANY (p_ids)', "IN ('n')"))
    acked, other = kept(c), kept(c, 'other')
    c = _claim_db()
    c.execute("INSERT INTO public.org_ai_connection_notices (id, user_id, status) VALUES ('n', 'gone', 'due')")
    _run(c, _statement(M.prosrc(fns['org_ai_connection_notice_claim']), '/*LEASE:deleted*/'))
    return {'C_copy_kept': got['due'] == (1, 1), 'C_copy_kept_unacked': got['failed'] == (1, 1) and other == (1, 1), 'C_copy_cleared_sent': got['sent'] == got['queued'] == got['skipped'] == (0, 0),
            'C_copy_cleared_acked': acked == (0, 0), 'C_copy_cleared_skipped': kept(c) == (0, 0)}


def answer_order(stmt, rows, limit):
    """as claim_order, but in the order of the claim's ANSWER: its own ORDER BY, taken from the text. rows: (id, brokerage, changed_at)"""
    body = M.prosrc(stmt)
    ctes = body[body.index('  WITH r AS ('):body.index('  u AS (')].rstrip().rstrip(',')
    last = body[:body.index('/*KEYS:claim*/')]
    order = last[last.rindex('ORDER BY '):last.rindex("), '[]'::jsonb)")]
    sql = ctes + f' SELECT u.id FROM (SELECT x.id, x.changed_at, c.turn FROM c JOIN public.org_ai_connection_notices x ON x.id = c.id) u {order}'
    for a, b in ((r'/\*.*?\*/', ' '), (r'FOR UPDATE OF x SKIP LOCKED', ''), (r"interval '1 minute'", '60'), (r'\bnow\(\)', '1000'), (r'\bleast\(', 'min('), (r'\bgreatest\(', 'max('), (r'\bp_limit\b', ':n')):
        sql = re.sub(a, b, sql)
    c = sqlite3.connect(':memory:')
    c.execute("ATTACH ':memory:' AS public")
    c.executescript("""CREATE TABLE public.org_ai_connection_settings_audit (id TEXT, organization_id TEXT);
      CREATE TABLE public.org_ai_connection_notices (id TEXT, audit_id TEXT, changed_at INT, status TEXT, lease_until INT, next_attempt_at INT);""")
    for i, o, at in rows:
        c.execute('INSERT INTO public.org_ai_connection_settings_audit VALUES (?, ?)', ('a' + i, o))
        c.execute("INSERT INTO public.org_ai_connection_notices VALUES (?, ?, ?, 'due', NULL, 0)", (i, 'a' + i, at))
    return [r[0] for r in c.execute(sql, {'n': limit})]


def order_sweep(stmt, seeds=2, size=20):
    """one notice of B, and one of C at B's time, against N of A: N = 1, 2, 3, the size, the size + 1, 200; B an hour older, at the same time as A's
    first, an hour newer; A's at one time or a second apart; ids random. Fair: the first three handed out are one of each. Determined: the promised
    order (turn, time, id), whatever order the rows were written in"""
    fair_, exact = True, True
    for seed in range(seeds):
        rnd = random.Random(seed)
        for many in (1, 2, 3, size, size + 1, 200):
            for shift in (-3600, 0, 3600):
                for tied in (True, False):
                    new = lambda: f'{rnd.getrandbits(64):016x}'
                    rows = [(new(), 'A', -10000 + (0 if tied else g)) for g in range(many)] + [(new(), 'B', -10000 + shift), (new(), 'C', -10000 + shift)]
                    turn = {r[0]: 1 + sum(1 for q in rows if q[1] == r[1] and (q[2], q[0]) < (r[2], r[0])) for r in rows}
                    want = [r[0] for r in sorted(rows, key=lambda r: (turn[r[0]], r[2], r[0]))][:size]
                    of = {r[0]: r[1] for r in rows}
                    for _ in range(2):
                        rnd.shuffle(rows)
                        got = answer_order(stmt, rows, size)
                        fair_ &= sorted(of[i] for i in got[:3]) == ['A', 'B', 'C']
                        exact &= got == want
    return {'C_fair_sweep': fair_ and exact, 'C_order_exact': exact}


def recipients_sweep(stmt):
    """the 30 cases as the harness writes them, through the recipients statement: OT's changes by A2, OX's by XA, after a notice of everybody at now.
    True when each change queues exactly one notice for AD (OT) or XI (OX) among the rows the case keeps"""
    ok = True
    for many in (1, 2, 3, 20, 21):
        for shift in (-3600, 0, 3600):
            for tied in (True, False):
                before = [('p', 'OT', 'A2', 1, 0, 1000000), ('q', 'OX', 'XA', 1, 0, 1000000)]
                now = [(f'a{g:02}', 'OT', 'A2', 1, 0, 989200 + (0 if tied else g)) for g in range(many)] + [('x', 'OX', 'XA', 1, 0, 989200 + shift)]
                got = queue(stmt, before + now)
                kept = [(a, u) for a, us in got.items() if a not in ('p', 'q') for u in us if u in ('AD', 'XI')]
                ok &= sorted(kept) == sorted([(f'a{g:02}', 'AD') for g in range(many)] + [('x', 'XI')])
    return ok


def earlier_changes(stmt):
    """the stand-ins for the database's real brokerages, through the recipients statement: FA is told of FO's two changes, nobody of FN's"""
    # FO's third call changed nothing: the claim's own filter never asks the statement about it (seen in sitting 3: M_every_call stayed green)
    ch = [('off', 'FO', 'FC', 1, 0, 1), ('on', 'FO', 'FC', 0, 1, 90000), ('none', 'FN', 'FC', None, 0, 90001)]
    return queue(stmt, ch, H.MEMBERS + [('FO', 'FA', 'admin', 'active')]) == {'off': ['FA'], 'on': ['FA'], 'none': []}


def foreign_gap(stmt, foreign, absolute=False):
    """the two gap checks with that many changes of other brokerages that nobody was told about and that stay so: (the clean unit passes, a missed change
    of the kit's own is seen, and is seen to be closed). absolute: the checks as they were before, against 1 and 0"""
    body = M.prosrc(stmt)
    i = body.index('  SELECT count(*) INTO v_missing')
    sql = body[i:body.index(';', i)]
    c = _claim_db()
    for o in ['F%d' % n for n in range(foreign)] + ['OX']:
        c.execute("INSERT INTO public.organization_members VALUES (?, 'u', 'admin', 'active')", (o,))
    for n in range(foreign):
        c.execute("INSERT INTO public.org_ai_connection_settings_audit VALUES (?, ?, 1, 0, 999999)", (f'f{n}', f'F{n}'))
    count = lambda: _run(c, sql).fetchone()[0]
    start = 0 if absolute else count()
    c.execute("INSERT INTO public.org_ai_connection_settings_audit VALUES ('own', 'OX', 1, 0, 999999)")
    reported = count() == start + 1
    c.execute("INSERT INTO public.org_ai_connection_notices (id, audit_id, user_id, status) VALUES ('n', 'own', 'u', 'due')")
    return reported and count() == start


def foreign_due(stmt, foreign, aside):
    """the order checks with that many due notices of other brokerages: the kit's 20 of one claim, OX's first or second"""
    rows = [(f'k{g:03}', 'OT', -7000 + g // 3) for g in range(201)] + [('ox', 'OX', 0)] + ([] if aside else [(f'f{n}', f'F{n}', -90000) for n in range(foreign)])
    got = answer_order(stmt, rows, 20)
    return len([i for i in got if i[0] != 'f']) == 20 and 'ox' in got[:2]


def exact_as_checked(stmt):
    """C_order_exact as the kit makes it: 201 due notices of OT, one newer of OX, one claim of 20; the rows that came out, in turn, time, id"""
    rnd = random.Random(7)
    new = lambda: f'{rnd.getrandbits(64):016x}'
    rows = [(new(), 'OT', -7200 + g // 3) for g in range(201)] + [(new(), 'OX', 0)]
    by = {r[0]: r for r in rows}
    out = [by[i] for i in answer_order(stmt, rows, 20)]
    turn = {r[0]: 1 + sum(1 for q in out if q[1] == r[1] and (q[2], q[0]) < (r[2], r[0])) for r in out}
    return bool(out) and out == sorted(out, key=lambda r: (turn[r[0]], r[2], r[0]))


def something_to_hand_out(stmt):
    """the changes of a unit up to C_order_exact, through the recipients statement: is anything of the 67 older changes or of XI's queued? now is 1000000"""
    ch = [('off', 'OT', 'AD', None, 0, 1000000), ('same', 'OT', 'IT', 0, 0, 1000000), ('on', 'OT', 'IT', 0, 1, 1000000), ('xon', 'OX', 'XA', None, 1, 1000000), ('xoff', 'OX', None, 1, 0, 1000000)]
    ch += [(f'g{g:02}', 'OT', 'AD', 1, 0, 992800 + g) for g in range(1, 68)] + [('xi', 'OX', 'XI', 0, 1, 1000000)]
    got = queue(stmt, ch)
    return any(us for a, us in got.items() if a[0] == 'g') or 'XI' in got['xi']
