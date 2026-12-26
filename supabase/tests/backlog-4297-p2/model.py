"""BACKLOG-4297 phase 2: the kit's own SQL text, run offline. NOT PostgreSQL.

SQLite runs the predicate, the expressions and the row statements as they are written in the migration (schema 'public' attached, so the
qualified names stay). A small reader walks the plpgsql around them: DECLARE defaults, IF / ELSIF / ELSE, :=, RETURN, SELECT INTO, and
INSERT / UPDATE / DELETE with RETURNING INTO. Anything else stops it. Nothing of the functions under test is re-written here, so a mutated
statement is a mutated run. What is stood in for: auth.uid(), _mcp_impersonating, _org_feature_allowed, _mcp_bump, _mcp_refuse (fixed below).
The two connect-page functions run up to the end of the new check only (cut()); the rest of them needs PostgreSQL.
Every textual rewrite between the two dialects is in REWRITES."""
import json
import re
import sqlite3

import migration as M

REWRITES = [(r'/\*.*?\*/', ' '), (r'--[^\n]*', ' '), (r'::\w+(\[\])?', ''), (r"\binterval\s+('[^']*')", r'\1'), (r'\bFOR UPDATE\b', ''),
            (r'\bauth\.uid\(\)', 'auth_uid()'), (r'\bpublic\.(\w+)\(', r'public_\1('), (r'\bIS NOT DISTINCT FROM\b', 'IS'), (r'\bIS DISTINCT FROM\b', 'IS NOT'),
            (r'\bUPDATE (public\.\w+) (\w+)\s+SET\b', r'UPDATE \1 AS \2 SET')]


def rewrite(t):
    for a, b in REWRITES:
        t = re.sub(a, b, t, flags=re.S)
    return t


def words(t, wanted):
    """(position, word) of the wanted words outside quotes, parentheses and CASE ... END"""
    depth = case = 0
    for m in re.finditer(r"'(?:[^']|'')*'|[()]|\b\w+\b|;", t):
        w = m.group(0).upper()
        if w == '(':
            depth += 1
        elif w == ')':
            depth -= 1
        elif w == 'CASE':
            case += 1
        elif w == 'END' and case and depth >= 0:
            case -= 1
        elif depth == 0 and case == 0 and w in wanted:
            yield m.start(), w, m.end()


class Fn:
    def __init__(self, stmt):
        head, body = stmt[:stmt.index('$fn$')], rewrite(M.prosrc(stmt))
        self.args = re.findall(r'(\w+) \w+', head[head.index('('):head.index(')')])
        d, _, rest = body.partition('BEGIN')
        self.decl = [(n, (x or 'NULL').strip()) for n, x in re.findall(r'(\w+)\s+[\w.%]+(?:\s+:=\s+([^;]+))?;', d.replace('DECLARE', ''))]
        self.code, pos = self.block(rest, 0, ('END',))

    def block(self, t, i, stop):
        out = []
        while True:
            while i < len(t) and t[i].isspace():
                i += 1
            w = re.match(r'\w+', t[i:])
            assert w, ('cannot read', t[i:i + 60])
            if w.group(0) in stop:
                return out, i
            if w.group(0) == 'IF':
                arms, other = [], []
                i += 2
                while True:
                    a, _, b = next(x for x in words(t[i:], ('THEN',)))
                    cond = t[i:i + a]
                    body, i = self.block(t, i + b, ('ELSIF', 'ELSE', 'END'))
                    arms.append((cond, body))
                    if t.startswith('ELSIF', i):
                        i += 5
                        continue
                    if t.startswith('ELSE', i):
                        other, i = self.block(t, i + 4, ('END',))
                    i += re.match(r'END IF;', t[i:]).end()
                    break
                out.append(('if', arms, other))
                continue
            a = next(p for p, x, _ in words(t[i:], (';',)))
            s = t[i:i + a].strip()
            i += a + 1
            m = re.match(r'([\w.]+)\s*:=\s*(.*)$', s, re.S)
            if m:
                out.append(('set', [m.group(1)], 'SELECT ' + m.group(2)))
            elif s.startswith('RETURN '):
                out.append(('return', s[7:]))
            elif re.match(r'(SELECT|INSERT|UPDATE|DELETE)\b', s):
                m = re.search(r'\bINTO\s+((?:[\w.]+\s*,\s*)*[\w.]+)(?=\s+FROM\b|\s*$)', s) if not s.startswith('INSERT') else re.search(r'(?<=\s)INTO\s+([\w.]+)\s*$', s)
                into = [x.strip() for x in m.group(1).split(',')] if m else []
                out.append(('set', into, s[:m.start()] + ' ' + s[m.end():] if m else s))
            else:
                raise SystemExit(f'model: a statement it does not know: {s[:80]!r}')


class Db:
    def __init__(self, stmts):
        self.c = sqlite3.connect(':memory:', isolation_level=None)
        self.c.execute("ATTACH ':memory:' AS public")
        self.uid, self.support, self.plan, self.bumps, self.audit = None, set(), set(), [], 0
        self.fns = {re.search(r'public\.(\w+)\(', s).group(1): Fn(cut(s)) for s in stmts.values() if 'plpgsql' in s.split('\n')[1]}
        self.pred = rewrite(M.prosrc(stmts['ai_connections_allowed']))
        f = self.c.create_function
        f('auth_uid', 0, lambda: self.uid)
        f('now', 0, lambda: 100)
        f('sha256', 1, lambda x: x)
        f('octet_length', 1, lambda x: None if x is None else 32)
        f('jsonb_build_object', -1, lambda *a: json.dumps(dict(zip(a[::2], a[1::2]))))
        f('public__mcp_refuse', 1, lambda c: json.dumps({'ok': 0, 'error': c}))
        f('public__mcp_impersonating', 1, lambda u: int(u in self.support))
        f('public__org_feature_allowed', 2, lambda o, k: int(k == M.KEY and o in self.plan))
        f('public__mcp_bump', 3, lambda b, w, n: self.bumps.append(b) or 'ok')
        f('public_ai_connections_allowed', 1, self.allowed)
        # the app's own definitions of a deactivated and of a seat-holding status, from the migration that wrote them
        t = M._t
        for n in ('member_status_is_deactivated', 'member_status_holds_seat'):
            i = t.index(f'CREATE OR REPLACE FUNCTION public.{n}(')
            q = t[t.index('$function$', i) + 10:t.index('$function$;', i)].strip().rstrip(';')
            f(f'public_{n}', 1, lambda s, q=q: sqlite3.connect(':memory:').execute(re.sub(r'\bp_license_status\b', ':s', q), {'s': s}).fetchone()[0])
        outcomes = re.search(r"mcp_call_log_outcome_check\s+CHECK \((outcome IN \(.*?\))\);", M.rd('supabase/migrations/20261118130000_backlog_4263_mcp_todo_write_tools.sql'), re.S).group(1)
        self.c.executescript(f"""
          CREATE TABLE public.organizations (id TEXT PRIMARY KEY, personal_owner_user_id TEXT);
          CREATE TABLE public.organization_members (organization_id TEXT, user_id TEXT, role TEXT, license_status TEXT);
          CREATE TABLE public.org_ai_connection_settings (organization_id TEXT PRIMARY KEY, connections_enabled INT, updated_by TEXT, updated_at INT);
          CREATE TABLE public.org_ai_connection_settings_audit (organization_id TEXT, changed_by TEXT, enabled_before INT, enabled_after INT);
          CREATE TABLE public.mcp_settings (id INT, enabled INT, pepper_version INT);
          CREATE TABLE public.mcp_connections (id TEXT, user_id TEXT, provider TEXT, status TEXT, resource TEXT, scope TEXT, team_access INT, last_used_at INT);
          CREATE TABLE public.mcp_tokens (connection_id TEXT, token_sha256 TEXT, kind TEXT, expires_at INT, pepper_version INT);
          CREATE TABLE public.mcp_call_log (id INTEGER PRIMARY KEY, user_id TEXT, connection_id TEXT, provider TEXT, event TEXT, tool TEXT, outcome TEXT CHECK ({outcomes}), ended_at INT);
          INSERT INTO public.mcp_settings VALUES (1, 1, 1);""")

    def allowed(self, u):
        return self.c.execute(re.sub(r'\bp_user\b', ':u', self.pred), {'u': u}).fetchone()[0]

    def run(self, sql, env):
        names = {n: 'v__' + n.replace('.', '__') for n in env if n != 'g'}
        for n in sorted(names, key=len, reverse=True):
            sql = re.sub(r'(?<![\w.:])' + re.escape(n) + r'(?![\w(.])', ':' + names[n], sql)
        cur = self.c.execute(sql, {names[n]: env[n] for n in names})
        return cur.fetchone() if cur.description else None

    def call(self, fn, **args):
        f = self.fns[fn]
        env = {**{a: args[a] for a in f.args}, **{f'g.{x}': None for x in ('connection_id', 'user_id', 'provider', 'outcome', 'call_id')}}
        for n, x in f.decl:
            env[n] = self.run('SELECT ' + x, env)[0] if n != 'g' else None

        def go(code):
            for s in code:
                if s[0] == 'if':
                    body = next((b for c, b in s[1] if self.run('SELECT ' + c, env)[0]), s[2])
                    r = go(body)
                    if r is not None:
                        return r
                elif s[0] == 'return':
                    return {k[2:]: v for k, v in env.items() if k.startswith('g.')} if s[1].strip() == 'g' else json.loads(self.run('SELECT ' + s[1], env)[0])
                else:
                    row = self.run(s[2], env)
                    for i, n in enumerate(s[1]):
                        env[n] = row[i] if row else None
        return go(f.code)


def cut(stmt):
    """the connect-page functions up to the first statement after their opening checks, then a mark"""
    for end in ('  -- BACKLOG-4271 S3-B: the person', '  IF (octet_length(p_code_digest) = 32)'):
        fn = re.search(r'public\.(\w+)\(', stmt).group(1)
        if (fn, end[:6]) in (('mcp_authorize_view', '  -- B'), ('mcp_authorize_approve', '  IF (')) and stmt.count(end):
            body = stmt[:stmt.index(end)]
            body = re.sub(r"  v_req   public\.mcp_authorization_requests%ROWTYPE;\n|  v_req  public\.mcp_authorization_requests%ROWTYPE;\n", '', body)
            return body + "  RETURN jsonb_build_object('ok', true, 'past_the_check', true);\nEND\n$fn$;\n"
    return stmt


OK, NO = {'ok': True}, lambda e: {'ok': False, 'error': e}


def checks(stmts, members, tools, team, counts, free):
    """the harness's checks that this can run, by the harness's names, on the statements given"""
    res = {}

    def put(name, fn):
        try:
            res[name] = bool(fn())
        except sqlite3.IntegrityError as e:
            res[name] = False
    d = Db(stmts)
    q = lambda s, *a: d.c.execute(s, a).fetchall()
    for o in ('OT', 'OX', 'ON', 'OP', 'OQ'):
        q('INSERT INTO public.organizations VALUES (?, ?)', o, 'PA' if o == 'OP' else None)
    for m in members:
        q('INSERT INTO public.organization_members VALUES (?, ?, ?, ?)', *m)
    for k, u, scope, ta in (('K_AG', 'AG', 'mcp:read', 0), ('K_BC', 'BC', 'mcp:todos', 1)):
        q("INSERT INTO public.mcp_connections VALUES (?, ?, 'anthropic', 'active', 'R', ?, ?, 1)", k, u, scope, ta)
        q("INSERT INTO public.mcp_tokens VALUES (?, ?, 'access', 999, 1)", k, 'dg' + k)
    d.plan = {'OT', 'OX'}

    def as_(u, fn, **a):
        d.uid = u
        try:
            return d.call(fn, **a)
        finally:
            d.uid = None
    setc = lambda u, o, on: as_(u, 'set_org_ai_connections', p_org=o, p_enabled=on)
    getc = lambda u, o: as_(u, 'get_org_ai_connections', p_org=o)
    my = lambda u: as_(u, M.NEWFN)
    enter = lambda k, t: d.call('_mcp_enter', p_at_digest='dg' + k, p_resource='R', p_tool=t)['outcome']
    page = lambda fn: as_('BC', fn, **{a: 'x' for a in d.fns[fn].args})
    every = lambda: {t: enter('K_BC', t) for t in tools}
    row = lambda o: q('SELECT connections_enabled FROM public.org_ai_connection_settings WHERE organization_id = ?', o)
    n_audit = lambda: q('SELECT count(*) FROM public.org_ai_connection_settings_audit')[0][0]
    al = lambda us, want: all(d.allowed(u) == want for u in us)
    past = {'ok': True, 'past_the_check': True}

    put('C_on_tools_work', lambda: set(every().values()) == {'ok'})
    put('C_on_page_works', lambda: page('mcp_authorize_view') == past and page('mcp_authorize_approve') == past)
    put('C_set_broker_refused', lambda: setc('BK', 'OT', 0) == NO('not_allowed'))
    put('C_set_other_admin_refused', lambda: setc('X', 'OT', 0) == NO('not_allowed'))
    put('C_set_suspended_admin_refused', lambda: setc('SA', 'OT', 0) == NO('not_allowed'))
    put('C_set_null_uid_refused', lambda: setc(None, 'OT', 0) == NO('not_signed_in'))
    d.support = {'SP'}
    put('C_set_support_refused', lambda: setc('SP', 'OT', 0) == NO('impersonating'))
    put('C_get_support_refused', lambda: getc('SP', 'OT') == NO('impersonating'))
    put('C_my_support_refused', lambda: my('SP') == NO('impersonating'))
    d.support = set()
    put('C_refusals_write_nothing', lambda: n_audit() == 0 and not row('OT'))
    q('DELETE FROM public.org_ai_connection_settings')
    put('C_off_without_plan_refused', lambda: setc('AN', 'ON', 0) == NO('not_in_plan'))
    put('C_off_without_plan_writes_nothing', lambda: not row('ON'))
    put('C_get_never_set_no_plan', lambda: getc('AN', 'ON') == {'ok': True, 'connections_enabled': True, 'plan_allows': False, 'updated_by': None, 'updated_at': None})
    n = n_audit()
    put('C_set_off_with_plan', lambda: setc('AD', 'OT', 0) == {'ok': True, 'connections_enabled': False} and row('OT') == [(0,)] and n_audit() == n + 1)
    put('C_get_five_keys', lambda: getc('IT', 'OT') == {'ok': True, 'connections_enabled': False, 'plan_allows': True, 'updated_by': 'AD', 'updated_at': 100})
    put('C_off_counts', lambda: al(counts, 0))
    put('C_off_free', lambda: al(free, 1))
    d.bumps, conns = [], q('SELECT * FROM public.mcp_connections ORDER BY id')
    n1 = q('SELECT coalesce(max(id), 0) FROM public.mcp_call_log')[0][0]
    put('C_off_every_tool', lambda: set(every().values()) == {'org_off'})
    put('C_off_logged_refused', lambda: sorted(q('SELECT tool, outcome, event, ended_at IS NOT NULL FROM public.mcp_call_log WHERE id > ?', n1)) == sorted((t, 'refused', 'call', 1) for t in tools))
    put('C_off_no_counter', lambda: d.bumps == [])
    put('C_off_connections_untouched', lambda: q('SELECT * FROM public.mcp_connections ORDER BY id') == conns)
    q('UPDATE public.mcp_settings SET enabled = 0')
    put('C_disabled_first', lambda: enter('K_AG', 'list_deals') == 'disabled')
    q('UPDATE public.mcp_settings SET enabled = 1')
    put('C_off_view', lambda: page('mcp_authorize_view') == NO('org_off'))
    put('C_off_approve', lambda: page('mcp_authorize_approve') == NO('org_off'))
    put('C_my_two_keys', lambda: my('AG') == {'ok': True, 'allowed': False} and my('SU') == my('NB') == {'ok': True, 'allowed': True})
    put('C_my_null_uid_refused', lambda: my(None) == NO('not_signed_in'))
    d.plan = {'OX'}
    a = getc('AD', 'OT')
    put('C_lost_plan_stays_off', lambda: a['plan_allows'] == 0 and a['connections_enabled'] == 0 and enter('K_AG', 'list_deals') == 'org_off')
    put('C_on_without_plan', lambda: setc('IT', 'OT', 1) == {'ok': True, 'connections_enabled': True} and setc('AD', 'OT', 0) == NO('not_in_plan') and row('OT') == [(1,)])
    d.plan = {'OT', 'OX'}
    q("UPDATE public.org_ai_connection_settings SET connections_enabled = 1")
    put('C_on_again', lambda: set(every().values()) == {'ok'} and enter('K_AG', 'list_deals') == 'ok')
    put('C_other_brokerage_off', lambda: setc('X', 'OX', 0)['ok'] == 1 and al(['TW', 'SX', 'X', 'IX'], 0) and al(['XS', 'AG', 'SA', 'AD'], 1))
    return res
