"""BACKLOG-4272: the catalogue model of migration lines 8-20 of supabase/tests/backlog-4263-prod/apply-order.txt.

Reads the migration files only (no database, no git). For each of the eight files 20261112170000 .. 20261116120000 it
replays the file's top-level statements into a cumulative state and records which objects the file creates or changes.
Every statement must match a modelled shape; anything else stops the generator (AssertionError), so a new statement
shape cannot pass unread.

The statement splitter and the small text helpers are taken, as source, from supabase/tests/backlog-4263-prod/gen.py
(that file writes its outputs when imported, so it is not imported; the slice markers are asserted).
"""
import hashlib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
MIGDIR = os.path.join(REPO, 'supabase', 'migrations')
KIT = 'supabase/tests/backlog-4263-prod'

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + str(s).replace("'", "''") + "'"
C = lambda xs: sorted(xs, key=lambda x: x.encode('utf-8'))  # COLLATE "C" order

# ------------------------------------------------------------------------------------------------ the kit's library
_KIT_SRC = rd(f'{KIT}/gen.py')
_LIB = {}
for _a, _b in (('def split(sql):', 'def paren(text, i):'), ('def paren(text, i):', 'def commas(text):'),
               ('def commas(text):', 'ws = lambda s:')):
    assert _KIT_SRC.count(_a) == 1 and _KIT_SRC.count(_b) == 1, ('kit library marker moved', _a, _b)
    exec(compile(_KIT_SRC[_KIT_SRC.index(_a):_KIT_SRC.index(_b)], f'{KIT}/gen.py', 'exec'), {'re': re}, _LIB)
split, paren, commas = _LIB['split'], _LIB['paren'], _LIB['commas']
ws = lambda s: re.sub(r'\s+', ' ', s).strip()

# ------------------------------------------------------------------------------------------------ the lines
# the shipped 2.50 runbook's rows, frozen (BACKLOG-4284): apply-order.txt itself grows after them, and
# backlog-4263-prod/apply_order_frozen.py checks that it starts with this file
APPLY_ORDER = f'{KIT}/apply-order-2.50.txt'
_ORDER = [l.split(' | ') for l in rd(APPLY_ORDER).split('\n') if re.match(r'^\d{14} \| ', l)]
LAST_LINE = '20261210100000'  # this lane covers the first 39 data rows; later lines (BACKLOG-4292 on) belong to other lanes
ORDER = [(x[0], x[1], x[2]) for x in _ORDER if x[0] <= LAST_LINE]  # (version, file, md5)
VERSIONS39 = [v for v, _, _ in ORDER]
assert len(ORDER) == 39 and VERSIONS39[0] == '20261112170000', len(ORDER)
APPLIED4 = ['20261112200000', '20261112210000', '20261112220000', '20261114100000']  # production's ledger, read 2026-12-10
HELD = ['20261112170000', '20261112180000', '20261112190000', '20261114110000', '20261114130000', '20261114140000',
        '20261116100000', '20261116120000']
NINTH = '20261117120000'
WRAPPED = HELD + [NINTH]
assert VERSIONS39[:13] == C(HELD + APPLIED4 + [NINTH]), VERSIONS39[:13]
FILE = {v: f for v, f, _ in ORDER}
FILE_MD5 = {v: m for v, _, m in ORDER}
NAME = {v: FILE[v][15:-4] for v in VERSIONS39}
for _v in WRAPPED:
    assert md5(rd(f'supabase/migrations/{FILE[_v]}')) == FILE_MD5[_v], ('migration file differs from apply-order.txt', _v)
TEXT = {v: rd(f'supabase/migrations/{FILE[v]}') for v in VERSIONS39}

# ------------------------------------------------------------------------------------------------ types and defaults
TYPES = {'timestamptz': 'timestamp with time zone', 'int': 'integer', 'int4': 'integer', 'int8': 'bigint', 'bool': 'boolean',
         'int2': 'smallint', 'varchar': 'character varying'}
KNOWN_TYPES = {'text', 'uuid', 'boolean', 'integer', 'bigint', 'smallint', 'timestamp with time zone', 'bytea', 'jsonb',
               'interval', 'date', 'regprocedure', 'text[]', 'uuid[]', 'public.mcp_gate', 'void', 'double precision', 'numeric'}


def ctype(t):
    t = ws(t).lower()
    arr = t.endswith('[]')
    b = t[:-2].strip() if arr else t
    b = TYPES.get(b, b)
    out = b + ('[]' if arr else '')
    assert out in KNOWN_TYPES, ('type not modelled', t)
    return out


def shown_type(t):
    """format_type's text: public.mcp_gate prints without its schema while public is on the search path"""
    return 'mcp_gate' if t == 'public.mcp_gate' else t


def default_text(src, typ):
    """PostgreSQL's pg_get_expr text of a column or argument default, predicted from the source text. A shape not listed
    stops the generator. Every text is MEASURE ON NAS (the stages read it back)."""
    s = ws(src)
    if s in ('now()', 'gen_random_uuid()', 'true', 'false'):
        return s
    if re.fullmatch(r'-?\d+', s):
        return s
    if s.upper() == 'NULL':
        return f'NULL::{shown_type(typ)}'
    m = re.fullmatch(r"'((?:[^']|'')*)'", s)
    if m and typ in ('text', 'text[]'):
        return f"{s}::{typ}"
    m = re.fullmatch(r"'((?:[^']|'')*)'::(\w+)", s)
    if m and m.group(2) == typ:
        return s
    raise AssertionError(('default not modelled', src, typ))


# interval literals as pg_get_constraintdef prints them (MEASURE ON NAS)
INTERVAL_TEXT = {'300 seconds': '00:05:00'}


def check_literals(expr):
    """the quoted literals of a CHECK expression as the catalogue's deparse carries them"""
    out = set()
    for m in re.finditer(r"(\binterval\s+)?'((?:[^']|'')*)'", expr, re.I):
        v = m.group(2)
        assert "''" not in v, ('a quote inside a CHECK literal is not modelled', v)
        if m.group(1):
            assert v in INTERVAL_TEXT, ('interval literal not modelled', v)
            v = INTERVAL_TEXT[v]
        out.add(v)
    return C(out)


def check_cols(expr, cols):
    e = re.sub(r"'(?:[^']|'')*'", ' ', expr)
    ids = {m.group(1) for m in re.finditer(r'(?<![.\w])([a-z_][a-z0-9_]*)\b(?!\s*\()', e)}
    return C(ids & set(cols))


# ------------------------------------------------------------------------------------------------ helpers
def sig_of(name, types):
    return f'public.{name}({",".join(types)})'


def show_sig(name, types):
    """name(type, type): the form the sweeps read (proname || '(' || oidvectortypes(proargtypes) || ')')"""
    return f'{name}({", ".join(shown_type(t) for t in types)})'


def parse_args(text):
    """[(name, type, default text or None)]"""
    out = []
    for a in commas(text):
        m = re.match(r'(\w+)\s+(.+?)(?:\s+DEFAULT\s+(.+))?$', ws(a), re.I | re.S)
        assert m and m.group(1).upper() not in ('IN', 'OUT', 'INOUT', 'VARIADIC'), ('argument not modelled', a)
        typ = ctype(m.group(2))
        out.append((m.group(1), typ, default_text(m.group(3), typ) if m.group(3) else None))
    return out


def args_text(args):
    """pg_get_function_arguments"""
    return ', '.join(f'{n} {shown_type(t)}' + (f' DEFAULT {d}' if d else '') for n, t, d in args)


def ret_model(h):
    """(format_type of prorettype, pg_get_function_result, proretset)"""
    h = ws(h)
    mt = re.fullmatch(r'TABLE\s*\((.*)\)', h, re.I)
    if mt:
        cols = []
        for c in commas(mt.group(1)):
            n, t = ws(c).split(' ', 1)
            cols.append(f'{n} {shown_type(ctype(t))}')
        # BACKLOG-4284: one OUT column -> prorettype is that column's type; two or more -> record
        return (cols[0].split(' ', 1)[1] if len(cols) == 1 else 'record'), 'TABLE(' + ', '.join(cols) + ')', 'true'
    assert not re.match(r'SETOF\b', h, re.I), ('SETOF not modelled', h)
    t = shown_type(ctype(h))
    return t, t, 'false'


DEL = {'cascade': 'c', 'restrict': 'r', 'set null': 'n', 'set default': 'd', 'no action': 'a'}
FK = re.compile(r'REFERENCES\s+(\w+)\.(\w+)\s*\(([^)]*)\)\s*(?:ON\s+DELETE\s+(CASCADE|RESTRICT|SET NULL|SET DEFAULT|NO ACTION)'
                r'(?:\s*\(([^)]*)\))?)?$', re.I)


def fk_value(cols, refs):
    m = FK.match(ws(refs))
    assert m, ('foreign key not modelled', refs)
    tcols = ','.join(c.strip() for c in m.group(3).split(','))
    dl = DEL[(m.group(4) or 'no action').lower()]
    setcols = ','.join(c.strip() for c in (m.group(5) or '').split(',') if c.strip())
    return f"f ({','.join(cols)}) {m.group(1)}.{m.group(2)}({tcols}) del {dl} upd a setcols ({setcols})"


ROLES_API = ('PUBLIC', 'anon', 'authenticated', 'service_role', 'mcp_reader')
PRIVS_ALL_TABLE = {'SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER', 'MAINTAIN'}


# ------------------------------------------------------------------------------------------------ the model
def new_state():
    return {'fn': {}, 'tables': {}, 'seq': {}, 'idx': {}, 'pol': {}, 'type': {}, 'role': None, 'members': set(),
            'schema_create': set(), 'bucket': None, 'keys': {}, 'comments': {}, 'dropped': set(), 'data': {}}


def per_new():
    return {'fn': [], 'dropped': [], 'tables': [], 'seq': [], 'idx': [], 'pol': [], 'type': [], 'role': False,
            'bucket': False, 'keys': [], 'comments': [], 'cons_tables': [], 'data': [], 'replaced': [], 'schema': False}


def touch(lst, x):
    if x not in lst:
        lst.append(x)


def add_table(st, per, t, body):
    cols, cons, n_check = [], {}, {}
    checknames = []

    def check_name(expr, colnames):
        refs = check_cols(expr, colnames)
        base = f'{t}_{refs[0]}_check' if len(refs) == 1 else f'{t}_check'
        name, i = base, 0
        while name in checknames:
            i += 1
            name = f'{base}{i}'
        assert len(name) <= 63, ('an auto constraint name longer than 63 bytes is not modelled', name)
        checknames.append(name)
        return name

    elements = commas(body)
    colnames = [ws(e).split(' ', 1)[0] for e in elements if not re.match(r'(CONSTRAINT|CHECK|PRIMARY|UNIQUE|FOREIGN)\b', ws(e), re.I)]
    pending_checks = []
    for e in elements:
        e = ws(e)
        mk = re.match(r'CONSTRAINT (\w+) (CHECK|UNIQUE|FOREIGN KEY|PRIMARY KEY)\s*(.*)$', e, re.I)
        if mk:
            name, kind, rest = mk.groups()
            kind = kind.upper()
            if kind == 'CHECK':
                assert rest.startswith('(') and paren(rest, 0) == len(rest) - 1, e
                cons[name] = ('c', rest, None)
            elif kind == 'UNIQUE':
                mu = re.fullmatch(r'\(([^)]*)\)', rest)
                assert mu, e
                cons[name] = ('u', [c.strip() for c in mu.group(1).split(',')], None)
            elif kind == 'FOREIGN KEY':
                mf = re.match(r'\(([^)]*)\)\s*(REFERENCES .*)$', rest, re.I)
                assert mf, e
                cons[name] = ('f', [c.strip() for c in mf.group(1).split(',')], mf.group(2))
            else:
                raise AssertionError(('named primary key not modelled', e))
            continue
        if re.match(r'CHECK\s*\(', e, re.I):
            i = e.index('(')
            assert paren(e, i) == len(e) - 1, e
            pending_checks.append(e[i:])
            continue
        mp = re.fullmatch(r'PRIMARY KEY \(([^)]*)\)', e, re.I)
        if mp:
            cons[f'{t}_pkey'] = ('p', [c.strip() for c in mp.group(1).split(',')], None)
            continue
        assert not re.match(r'(UNIQUE|FOREIGN)\b', e, re.I), ('table constraint not modelled', e)
        # a column
        m = re.match(r'(\w+)\s+(.*)$', e, re.S)
        name, rest = m.group(1), m.group(2)
        k = re.search(r'\b(NOT NULL|NULL|DEFAULT|PRIMARY KEY|REFERENCES|CHECK|GENERATED|UNIQUE|CONSTRAINT|COLLATE)\b', rest, re.I)
        typ = ctype(rest[:k.start()] if k else rest)
        rest = rest[k.start():] if k else ''
        notnull, default, ident = False, None, None
        while rest:
            rest = rest.strip()
            mm = re.match(r'NOT NULL\b', rest, re.I)
            if mm:
                notnull = True
                rest = rest[mm.end():]
                continue
            mm = re.match(r'NULL\b', rest, re.I)
            if mm:
                rest = rest[mm.end():]
                continue
            mm = re.match(r'PRIMARY KEY\b', rest, re.I)
            if mm:
                notnull = True
                cons[f'{t}_pkey'] = ('p', [name], None)
                rest = rest[mm.end():]
                continue
            mm = re.match(r'UNIQUE\b', rest, re.I)
            if mm:
                cons[f'{t}_{name}_key'] = ('u', [name], None)
                rest = rest[mm.end():]
                continue
            mm = re.match(r'GENERATED ALWAYS AS IDENTITY\b', rest, re.I)
            if mm:
                ident, notnull = 'a', True
                rest = rest[mm.end():]
                continue
            mm = re.match(r'DEFAULT\s+', rest, re.I)
            if mm:
                r2 = rest[mm.end():]
                stop = re.search(r'\s+(NOT NULL|NULL|PRIMARY KEY|REFERENCES|CHECK|UNIQUE)\b', r2, re.I)
                dsrc = r2[:stop.start()] if stop else r2
                default = default_text(dsrc, typ)
                rest = r2[len(dsrc):]
                continue
            mm = re.match(r'CHECK\s*\(', rest, re.I)
            if mm:
                close = paren(rest, mm.end() - 1)
                pending_checks.append(rest[mm.end() - 1:close + 1])
                rest = rest[close + 1:]
                continue
            mm = re.match(r'REFERENCES\s+\w+\.\w+\s*\([^)]*\)(\s*ON DELETE (CASCADE|RESTRICT|SET NULL|SET DEFAULT|NO ACTION))?', rest, re.I)
            if mm:
                cons[f'{t}_{name}_fkey'] = ('f', [name], mm.group(0))
                rest = rest[mm.end():]
                continue
            raise AssertionError(('column clause not modelled', t, name, rest[:80]))
        cols.append({'name': name, 'type': typ, 'notnull': notnull, 'default': default, 'ident': ident})
    # CHECK names are chosen after the columns exist, in the order written (column constraints then table constraints
    # in element order: PostgreSQL collects them in the same order)
    for expr in pending_checks:
        cons[check_name(expr, colnames)] = ('c', expr, None)
    for nm, (k, a, b) in cons.items():
        if k == 'c' and nm not in checknames:
            checknames.append(nm)
    st['tables'][t] = {'cols': cols, 'cons': cons, 'rls': False, 'privs': {r: set(PRIVS_ALL_TABLE) for r in ('anon', 'authenticated', 'service_role')},
                       'pol': [], 'kind': 'r'}
    touch(per['tables'], t)
    touch(per['cons_tables'], t)
    for c in cols:
        if c['ident']:
            s = f'{t}_{c["name"]}_seq'
            st['seq'][s] = {'privs': {r: {'SELECT', 'UPDATE', 'USAGE'} for r in ('anon', 'authenticated', 'service_role')}}
            touch(per['seq'], s)


def con_value(t, name, kind, a, b, cols):
    if kind == 'c':
        return f"c ({','.join(check_cols(a, cols))}) [{','.join(check_literals(a))}]"
    if kind in ('p', 'u'):
        return f"{kind} ({','.join(a)})"
    return fk_value(a, b)


def fn_statement(v, st, per, raw, code, spans, role):
    m = re.match(r'\s*CREATE\s+OR\s+REPLACE\s+FUNCTION\s+public\.(\w+)\s*\(', code, re.I)
    name = m.group(1)
    close = paren(code, m.end() - 1)
    args = parse_args(code[m.end():close])
    sig = sig_of(name, [t for _, t, _ in args])
    a, b = next(sp for sp in spans if sp[0] > close)
    header = ws(code[close + 1:a])
    body = raw[a:b]
    mr = re.match(r'RETURNS (.+?) LANGUAGE (\w+) (.*) AS \$\w*\$$', header, re.I)
    assert mr, ('function header not modelled', sig, header)
    attrs = ws(mr.group(3)).upper()
    assert re.fullmatch(r"(IMMUTABLE |STABLE |VOLATILE )?(SECURITY (DEFINER|INVOKER) )?SET SEARCH_PATH = ''", attrs), (sig, attrs)
    rett, result, retset = ret_model(mr.group(1))
    fact = {'name': name, 'args': args, 'md5': md5(body), 'body': body, 'secdef': str('SECURITY DEFINER' in attrs).lower(),
            'vol': 'i' if 'IMMUTABLE' in attrs else 's' if 'STABLE' in attrs else 'v', 'lang': mr.group(2).lower(),
            'config': 'search_path=""', 'returns': rett, 'result': result, 'retset': retset, 'strict': 'false',
            'leakproof': 'false', 'parallel': 'u', 'kind': 'f', 'last_def': v,
            'show': show_sig(name, [t for _, t, _ in args])}
    old = st['fn'].get(sig)
    if old is None:
        # a new function: the creating role owns it; Supabase's default privileges grant EXECUTE to the API roles for
        # objects postgres creates (their grants are fixed by the REVOKE ALL every created function carries); for a role
        # with no default privileges the ACL is NULL, which reads as PUBLIC EXECUTE
        execute = {'PUBLIC', 'anon', 'authenticated', 'service_role'} if role == 'postgres' else {'PUBLIC'}
        old = {'owner': role, 'execute': execute, 'created_in': v, 'replaces_existing': False}
    st['fn'][sig] = {**old, **fact}
    st['dropped'].discard(sig)
    touch(per['fn'], sig)
    return sig


def run(v, st):
    """replay migration v into st; return what it touches"""
    per = per_new()
    text = TEXT[v]
    role = 'postgres'
    for raw, code, spans in split(text):
        s = ws(code.rstrip().rstrip(';'))
        U = s.upper()
        if re.fullmatch(r'SET ROLE (\w+)', s, re.I):
            role = s.split()[-1]
            continue
        if U == 'RESET ROLE':
            role = 'postgres'
            continue
        if re.match(r'CREATE OR REPLACE FUNCTION', s, re.I):
            sig = fn_statement(v, st, per, raw, code, spans, role)
            continue
        if U.startswith('DO '):
            tag = s.split()[1]
            body = raw[spans[0][0]:spans[0][1]]
            if (v, tag) == ('20261112170000', '$role$'):
                assert "CREATE ROLE mcp_reader NOLOGIN;" in body
                st['role'] = {'login': 'false', 'bypassrls': 'false', 'createdb': 'false', 'createrole': 'false',
                              'replication': 'false', 'inherit': 'true', 'super': 'false'}
                per['role'] = True
            elif (v, tag) == ('20261112170000', '$type$'):
                mt = re.search(r'CREATE TYPE public\.mcp_gate AS \(([^)]*)\);', body)
                assert mt
                st['type']['mcp_gate'] = {'attrs': ', '.join(f'{ws(x).split(" ", 1)[0]} {ctype(ws(x).split(" ", 1)[1])}' for x in mt.group(1).split(',')),
                                          'usage': {'PUBLIC', 'anon', 'authenticated', 'service_role'}}
                touch(per['type'], 'mcp_gate')
            elif (v, tag) == ('20261114110000', '$chk4244$'):
                # drops every CHECK of mcp_call_log whose only column is tool or outcome
                assert "EXECUTE format('ALTER TABLE public.mcp_call_log DROP CONSTRAINT %I', v_name);" in body
                tb = st['tables']['mcp_call_log']
                cols = [c['name'] for c in tb['cols']]
                for nm in [n for n, (k, a, b) in tb['cons'].items() if k == 'c' and check_cols(a, cols) in (['tool'], ['outcome'])]:
                    del tb['cons'][nm]
                touch(per['cons_tables'], 'mcp_call_log')
            elif (v, tag) == ('20261114140000', '$precheck$'):
                assert "IS DISTINCT FROM 'ab7769fae1a97e4865a3522014b115b3'" in body, 'the get_org_features pin moved'
            elif (v, tag) in (('20261116120000', '$pre$'), ('20261116120000', '$post$')):
                pass  # raise-only checks of the file itself; no catalogue effect (read below for the policy)
            else:
                raise AssertionError(('DO block not modelled', v, tag))
            continue
        m = re.fullmatch(r'ALTER ROLE mcp_reader NOLOGIN NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION INHERIT', s)
        if m:
            continue
        if s == 'GRANT authenticated TO mcp_reader':
            st['members'].add(('mcp_reader', 'authenticated', 'inherit', 'set'))
            continue
        if s == 'GRANT mcp_reader TO postgres WITH INHERIT FALSE, SET TRUE':
            st['members'].add(('postgres', 'mcp_reader', 'noinherit', 'set'))
            continue
        m = re.match(r'CREATE TABLE IF NOT EXISTS public\.(\w+) \((.*)\)$', s, re.I | re.S)
        if m:
            add_table(st, per, m.group(1), m.group(2))
            continue
        m = re.fullmatch(r'ALTER TABLE public\.(\w+) ENABLE ROW LEVEL SECURITY', s)
        if m:
            st['tables'][m.group(1)]['rls'] = True
            touch(per['tables'], m.group(1))
            continue
        m = re.fullmatch(r'ALTER TABLE public\.(\w+) ADD COLUMN IF NOT EXISTS (.*)', s)
        if m:
            t = m.group(1)
            tmp_st, tmp_per = new_state(), per_new()
            add_table(tmp_st, tmp_per, '__col', m.group(2))
            c = tmp_st['tables']['__col']['cols']
            assert len(c) == 1 and not tmp_st['tables']['__col']['cons'], ('ADD COLUMN with a constraint not modelled', s)
            have = [x for x in st['tables'][t]['cols'] if x['name'] == c[0]['name']]
            if have:
                # IF NOT EXISTS on a column the CREATE TABLE above already made: a no-op, and only when identical
                assert have == c, ('ADD COLUMN IF NOT EXISTS differs from the existing column', s)
                continue
            st['tables'][t]['cols'].append(c[0])
            touch(per['tables'], t)
            continue
        m = re.fullmatch(r'ALTER TABLE public\.(\w+) DROP CONSTRAINT IF EXISTS (\w+)', s)
        if m:
            st['tables'][m.group(1)]['cons'].pop(m.group(2), None)
            touch(per['cons_tables'], m.group(1))
            continue
        m = re.fullmatch(r'ALTER TABLE public\.(\w+) ADD CONSTRAINT (\w+) CHECK (\(.*\))', s)
        if m:
            assert paren(m.group(3), 0) == len(m.group(3)) - 1, s
            st['tables'][m.group(1)]['cons'][m.group(2)] = ('c', m.group(3), None)
            touch(per['cons_tables'], m.group(1))
            continue
        m = re.fullmatch(r'(REVOKE|GRANT) (ALL|EXECUTE|SELECT|INSERT|UPDATE|DELETE|CREATE) ON (FUNCTION|TABLE|SEQUENCE|TYPE|SCHEMA) (.+?) (FROM|TO) (.+)', s)
        if m:
            verb, priv, kind, obj, _, roles = m.groups()
            roles = [r.strip() for r in roles.split(',')]
            if kind == 'FUNCTION':
                mo = re.fullmatch(r'public\.(\w+)\((.*)\)', obj)
                sig = sig_of(mo.group(1), [ctype(x) for x in commas(mo.group(2))])
                if sig not in st['fn']:
                    # the REVOKE / GRANT of a function this file creates further down (20261112190000 writes its
                    # grants first): kept until the CREATE, then applied
                    st.setdefault('pending_acl', []).append((sig, verb, roles))
                    continue
                apply_fn_acl(st, sig, verb, roles)
                touch(per['fn'], sig)
            elif kind in ('TABLE', 'SEQUENCE'):
                t = obj.replace('public.', '')
                tgt = st['tables'][t]['privs'] if kind == 'TABLE' else st['seq'][t]['privs']
                for r in roles:
                    if verb == 'GRANT':
                        assert priv != 'ALL'
                        tgt.setdefault(r, set()).add(priv)
                    else:
                        assert priv == 'ALL'
                        tgt.pop(r, None)
                touch(per['tables'] if kind == 'TABLE' else per['seq'], t)
            elif kind == 'TYPE':
                assert verb == 'REVOKE' and priv == 'ALL' and obj == 'public.mcp_gate'
                st['type']['mcp_gate']['usage'] -= set(roles)
            else:
                assert obj == 'public' and priv == 'CREATE' and roles == ['mcp_reader'], s
                (st['schema_create'].add if verb == 'GRANT' else st['schema_create'].discard)('mcp_reader')
                per['schema'] = True
            continue
        m = re.fullmatch(r'CREATE (UNIQUE )?INDEX IF NOT EXISTS (\w+) ON public\.(\w+) \(([^)]*)\)(?: WHERE (.*))?', s)
        if m:
            uq, name, t, keys, pred = m.groups()
            ks = []
            for k in keys.split(','):
                k = k.strip()
                mk = re.fullmatch(r'(\w+)( DESC)?', k)
                assert mk, ('an index key that is not a column is not modelled', name, k)
                ks.append(mk.group(1) + (' desc' if mk.group(2) else ''))
            st['idx'][name] = {'table': t, 'unique': str(bool(uq)).lower(), 'method': 'btree', 'keys': ','.join(ks),
                               'pred': predicate_text(pred) if pred else 'none'}
            touch(per['idx'], name)
            continue
        m = re.fullmatch(r'DROP POLICY IF EXISTS ("[^"]+"|\w+) ON (\w+)\.(\w+)', s)
        if m:
            st['pol'].pop(f"{m.group(2)}.{m.group(3)}.{m.group(1).strip(chr(34))}", None)
            continue
        m = re.match(r'CREATE POLICY ("[^"]+"|\w+) ON (\w+)\.(\w+) FOR (SELECT|INSERT) TO (\w+) (USING|WITH CHECK) \(', s)
        if m:
            name, sch, t, cmd, roles, clause = m.groups()
            name = name.strip('"')
            close = paren(s, m.end() - 1)
            assert close == len(s) - 1, ('policy text after its clause not modelled', s[:80])
            expr = s[m.end() - 1:close + 1]
            key = f'{sch}.{t}.{name}'
            qual, chk = (expr, None) if clause == 'USING' else (None, expr)
            st['pol'][key] = {'cmd': cmd.lower(), 'roles': roles, 'permissive': 'true',
                              'qual': policy_text(key, 'qual', qual), 'check': policy_text(key, 'check', chk)}
            if sch == 'public':
                touch(st['tables'][t]['pol'], name)
            touch(per['pol'], key)
            continue
        m = re.match(r'ALTER POLICY "IT admins can manage SCIM tokens" ON public\.scim_tokens USING \(', s)
        if m:
            key = 'public.scim_tokens.IT admins can manage SCIM tokens'
            st['pol'][key] = {'cmd': 'all', 'roles': 'authenticated', 'permissive': 'true',
                              'qual': policy_text(key, 'qual', s[m.end() - 1:]), 'check': '(none)'}
            touch(per['pol'], key)
            per['replaced'].append(('policy', key))
            continue
        m = re.fullmatch(r'INSERT INTO public\.mcp_settings \(id\) VALUES \(true\) ON CONFLICT \(id\) DO NOTHING', s)
        if m:
            # the one row, every column but id at its default as the table has it now (a later default change does not move it)
            row = {}
            for c in st['tables']['mcp_settings']['cols']:
                if c['name'] != 'updated_at':
                    d = c['default']
                    row[c['name']] = True if c['name'] == 'id' else None if d is None else (True if d == 'true' else False if d == 'false' else int(d))
            st['data']['mcp_settings_row'] = row
            touch(per['data'], 'mcp_settings')
            continue
        m = re.fullmatch(r"INSERT INTO public\.mcp_redirect_allowlist \(redirect_uri, provider\) VALUES (.*) ON CONFLICT \(redirect_uri\) DO NOTHING", s)
        if m:
            st['data']['mcp_redirect_allowlist'] = C(f'{a} {b}' for a, b in re.findall(r"\('([^']*)', '([^']*)'\)", m.group(1)))
            assert len(st['data']['mcp_redirect_allowlist']) == m.group(1).count('(')
            touch(per['data'], 'mcp_redirect_allowlist')
            continue
        m = re.fullmatch(r"INSERT INTO public\.feature_definitions \(key, name, description, category, value_type, default_value, min_tier, sort_order, is_built\) VALUES (.*) ON CONFLICT \(key\) DO NOTHING", s)
        if m:
            for row in re.findall(r"\(\s*('(?:[^']|'')*'),\s*('(?:[^']|'')*'),\s*('(?:[^']|'')*'),\s*'(\w+)',\s*'(\w+)',\s*'(\w+)',\s*NULL,\s*(\d+),\s*(false|true)\s*\)", m.group(1)):
                key = row[0][1:-1]
                st['keys'][key] = {'name': row[1][1:-1].replace("''", "'"), 'description_md5': md5(row[2][1:-1].replace("''", "'")),
                                   'category': row[3], 'value_type': row[4], 'default_value': row[5], 'min_tier': 'null',
                                   'sort_order': row[6], 'is_built': row[7]}
                touch(per['keys'], key)
            assert len(per['keys']) == m.group(1).count("'boolean'"), ('feature rows not all read', v)
            continue
        m = re.fullmatch(r"INSERT INTO public\.plan_features \(plan_id, feature_id, enabled, value\) SELECT p\.id, fd\.id, false, 'false' FROM public\.plans p CROSS JOIN public\.feature_definitions fd WHERE fd\.key (?:IN \(([^)]*)\)|= '(\w+)') ON CONFLICT \(plan_id, feature_id\) DO NOTHING", s)
        if m:
            ks = re.findall(r"'(\w+)'", m.group(1)) if m.group(1) else [m.group(2)]
            assert ks == per['keys'], ('plan rows for other keys than the file defines', ks, per['keys'])
            for k in ks:
                st['keys'][k]['plan_rows'] = 'every plan, enabled false, value false'
            continue
        m = re.fullmatch(r"INSERT INTO storage\.buckets \(id, name, public, file_size_limit, allowed_mime_types\) VALUES \('([\w-]+)', '([\w-]+)', (false|true), (\d+), NULL\) ON CONFLICT \(id\) DO NOTHING", s)
        if m:
            st['bucket'] = {'id': m.group(1), 'name': m.group(2), 'public': m.group(3), 'limit': m.group(4), 'mime': 'null'}
            per['bucket'] = True
            continue
        m = re.fullmatch(r'DROP FUNCTION IF EXISTS public\.(\w+)\((.*)\)', s)
        if m:
            sig = sig_of(m.group(1), [ctype(x) for x in commas(m.group(2))])
            st['fn'].pop(sig, None)
            st['dropped'].add(sig)
            touch(per['dropped'], sig)
            continue
        m = re.fullmatch(r"COMMENT ON FUNCTION public\.(\w+)\((\w+)\) IS '((?:[^']|'')*)'", s, re.S)
        if m:
            sig = sig_of(m.group(1), [ctype(m.group(2))])
            st['comments'][sig] = md5(m.group(3).replace("''", "'"))
            touch(per['comments'], sig)
            continue
        raise AssertionError(('statement not modelled', v, s[:160]))
    for sig, verb, roles in st.pop('pending_acl', []):
        assert sig in st['fn'], ('a grant on a function no file creates', sig)
        apply_fn_acl(st, sig, verb, roles)
        touch(per['fn'], sig)
    return per


def apply_fn_acl(st, sig, verb, roles):
    ex = st['fn'][sig]['execute']
    st['fn'][sig]['execute'] = (ex | set(roles)) if verb == 'GRANT' else (ex - set(roles))


# ------------------------------------------------------------------------------------------------ deparsed texts
def predicate_text(src):
    """pg_get_expr of a partial-index predicate: one column IS [NOT] NULL (the only shape in these files)"""
    m = re.fullmatch(r'(\w+) IS (NOT )?NULL', ws(src))
    assert m, ('index predicate not modelled', src)
    return f'({m.group(1)} IS {m.group(2) or ""}NULL)'


SELECT_OWN = {'user_id': '(user_id = ( SELECT auth.uid() AS uid))', 'owner_user_id': '(owner_user_id = ( SELECT auth.uid() AS uid))'}
# measured on the dry-run database for the same source text (backlog-4263-prod/gen.py MEASURED_POLICY_DRYRUN)
SCIM_QUAL_OLD = ("(EXISTS ( SELECT 1\n   FROM organization_members token_manager\n  WHERE ((token_manager.organization_id = scim_tokens.organization_id) "
                 "AND (token_manager.user_id = ( SELECT auth.uid() AS uid)) AND ((token_manager.role)::text = 'it_admin'::text) "
                 "AND member_status_grants_access((token_manager.license_status)::text))))")
# production's USING text before 20261116120000 (production's starting value, read 2026-12-10) and the literal the
# migration's own pre-check carries
SCIM_QUAL_OLD_MD5 = '650dd386970cc49956848392f8c5889f'
assert md5(SCIM_QUAL_OLD) == SCIM_QUAL_OLD_MD5, 'the deparse template no longer reproduces production\'s USING text'
assert f"md5(q) = '{SCIM_QUAL_OLD_MD5}'" in TEXT['20261116120000']
SCIM_QUAL_NEW = SCIM_QUAL_OLD.replace("((token_manager.role)::text = 'it_admin'::text)",
                                      "((token_manager.role)::text = ANY ((ARRAY['admin'::character varying, 'it_admin'::character varying])::text[]))")
assert SCIM_QUAL_NEW != SCIM_QUAL_OLD
# public.scim_sync_log "Admins can view SCIM sync logs": last set by 20261014002359 (ALTER POLICY ... USING, role IN
# ('admin', 'it_admin')); 20261116120000 leaves it as it is and its closing block requires it. The same deparse template as
# SCIM_QUAL_NEW with that policy's alias and table; production's starting value, read 2026-12-10: one policy, SELECT,
# {authenticated}, no WITH CHECK, USING md5 SCIM_SYNC_QUAL_MD5. Equal to the template: the IN-list deparse of
# SCIM_QUAL_NEW is the one production prints.
SCIM_SYNC_POLICY = 'Admins can view SCIM sync logs'
SCIM_SYNC_SRC = ("ALTER POLICY \"Admins can view SCIM sync logs\" ON public.scim_sync_log USING (EXISTS ( SELECT 1 FROM public.organization_members log_viewer "
                 "WHERE log_viewer.organization_id = scim_sync_log.organization_id AND log_viewer.user_id = (SELECT auth.uid()) "
                 "AND log_viewer.role IN ('admin', 'it_admin') AND public.member_status_grants_access(log_viewer.license_status)));")
_sync_files = [f for f in sorted(os.listdir(MIGDIR)) if f.endswith('.sql') and '"Admins can view SCIM sync logs"' in rd(f'supabase/migrations/{f}')]
assert _sync_files[-2:] == ['20261014002359_backlog_3917_member_status_allow_list.sql', '20261116120000_backlog_3986_scim_policies_admin.sql'], _sync_files
assert SCIM_SYNC_SRC in ws(rd('supabase/migrations/' + _sync_files[-2])), 'the scim_sync_log policy source moved'
assert '"Admins can view SCIM sync logs"' not in ws(TEXT['20261116120000']).split('DO $post$')[0].replace('-- Not changed: public.scim_sync_log "Admins can view SCIM sync logs"', '')
SCIM_SYNC_QUAL = SCIM_QUAL_NEW.replace('token_manager', 'log_viewer').replace('scim_tokens.organization_id', 'scim_sync_log.organization_id')
SCIM_SYNC_QUAL_MD5 = 'f40eb86f35f608858a8e4a999a4d3272'
assert md5(SCIM_SYNC_QUAL) == SCIM_SYNC_QUAL_MD5, 'the deparse template no longer reproduces production\'s scim_sync_log USING text'
STORAGE_INSERT = ("((bucket_id = 'cloud-deal-files'::text) AND (split_part(name, '/'::text, 1) = (( SELECT auth.uid() AS uid))::text) "
                  "AND ( SELECT cloud_autosave_entitled() AS cloud_autosave_entitled) AND (EXISTS ( SELECT 1\n   FROM cloud_blobs b\n  "
                  "WHERE ((b.storage_path = objects.name) AND (b.owner_user_id = ( SELECT auth.uid() AS uid)) AND (b.uploaded_at IS NULL) "
                  "AND (b.purge_requested_at IS NULL)))))")
STORAGE_SELECT = ("((bucket_id = 'cloud-deal-files'::text) AND (split_part(name, '/'::text, 1) = (( SELECT auth.uid() AS uid))::text) "
                  "AND (EXISTS ( SELECT 1\n   FROM cloud_blobs b\n  WHERE ((b.storage_path = objects.name) AND (b.owner_user_id = ( SELECT auth.uid() AS uid)) "
                  "AND (b.purge_requested_at IS NULL)))))")
# the source each predicted text stands for; a moved source stops the generator
_POLICY_SOURCE = {
    ('storage.objects.Cloud deal files: owner uploads registered blob', 'check'):
        ("( bucket_id = 'cloud-deal-files' AND split_part(objects.name, '/', 1) = (SELECT auth.uid())::text AND (SELECT public.cloud_autosave_entitled()) "
         "AND EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.storage_path = objects.name AND b.owner_user_id = (SELECT auth.uid()) "
         "AND b.uploaded_at IS NULL AND b.purge_requested_at IS NULL) )", STORAGE_INSERT),
    ('storage.objects.Cloud deal files: owner reads live blob', 'qual'):
        ("( bucket_id = 'cloud-deal-files' AND split_part(objects.name, '/', 1) = (SELECT auth.uid())::text AND EXISTS (SELECT 1 FROM public.cloud_blobs b "
         "WHERE b.storage_path = objects.name AND b.owner_user_id = (SELECT auth.uid()) AND b.purge_requested_at IS NULL) )", STORAGE_SELECT),
    ('public.scim_tokens.IT admins can manage SCIM tokens', 'qual'):
        ("(EXISTS ( SELECT 1 FROM public.organization_members token_manager WHERE token_manager.organization_id = scim_tokens.organization_id "
         "AND token_manager.user_id = (SELECT auth.uid()) AND token_manager.role IN ('admin', 'it_admin') "
         "AND public.member_status_grants_access(token_manager.license_status)))", SCIM_QUAL_NEW),
}
MEASURE_ON_NAS = {}  # id -> predicted text (filled while the model runs)


def policy_text(key, which, src):
    """the predicted pg_get_expr text of a policy's USING / WITH CHECK ('(none)' when absent)"""
    if src is None:
        return '(none)'
    s = ws(src)
    mo = re.fullmatch(r'\((\w+) = \(SELECT auth\.uid\(\)\) ?\)', s)
    if mo:
        out = SELECT_OWN[mo.group(1)]
    else:
        want_src, out = _POLICY_SOURCE[(key, which)]
        assert ws(want_src) == s, ('policy source moved', key, which)
    MEASURE_ON_NAS[f'policy {key} {which}'] = out
    return out


# ------------------------------------------------------------------------------------------------ run the eight
STATE = new_state()
PER = {}
SNAP = {}
for _v in HELD:
    PER[_v] = run(_v, STATE)
    SNAP[_v] = json.loads(json.dumps(STATE, default=lambda o: sorted(o, key=str) if isinstance(o, set) else o))


def live_state(v):
    """a deep copy of the state right after v (sets restored)"""
    s = json.loads(json.dumps(SNAP[v]))
    for f in s['fn'].values():
        f['execute'] = set(f['execute'])
    for t in s['tables'].values():
        t['privs'] = {r: set(p) for r, p in t['privs'].items()}
        t['cons'] = {k: tuple(x) for k, x in t['cons'].items()}
    for q in s['seq'].values():
        q['privs'] = {r: set(p) for r, p in q['privs'].items()}
    for ty in s['type'].values():
        ty['usage'] = set(ty['usage'])
    s['members'] = {tuple(x) for x in s['members']}
    s['schema_create'] = set(s['schema_create'])
    s['dropped'] = set(s['dropped'])
    return s


# census: what each file creates, by count (a moved file changes these and stops the generator)
CENSUS = {v: {k: len(PER[v][k]) for k in ('fn', 'dropped', 'tables', 'seq', 'idx', 'pol', 'type', 'keys', 'comments')} for v in HELD}
WANT_CENSUS = {
    '20261112170000': {'fn': 25, 'dropped': 0, 'tables': 9, 'seq': 1, 'idx': 7, 'pol': 0, 'type': 1, 'keys': 0, 'comments': 0},
    '20261112180000': {'fn': 0, 'dropped': 0, 'tables': 0, 'seq': 0, 'idx': 0, 'pol': 0, 'type': 0, 'keys': 2, 'comments': 0},
    '20261112190000': {'fn': 22, 'dropped': 13, 'tables': 9, 'seq': 0, 'idx': 17, 'pol': 11, 'type': 0, 'keys': 0, 'comments': 0},
    '20261114110000': {'fn': 14, 'dropped': 0, 'tables': 0, 'seq': 0, 'idx': 0, 'pol': 0, 'type': 0, 'keys': 0, 'comments': 0},
    '20261114130000': {'fn': 1, 'dropped': 0, 'tables': 0, 'seq': 0, 'idx': 0, 'pol': 0, 'type': 0, 'keys': 0, 'comments': 0},
    '20261114140000': {'fn': 0, 'dropped': 0, 'tables': 0, 'seq': 0, 'idx': 0, 'pol': 0, 'type': 0, 'keys': 1, 'comments': 0},
    '20261116100000': {'fn': 1, 'dropped': 0, 'tables': 0, 'seq': 0, 'idx': 0, 'pol': 0, 'type': 0, 'keys': 0, 'comments': 1},
    '20261116120000': {'fn': 0, 'dropped': 0, 'tables': 0, 'seq': 0, 'idx': 0, 'pol': 1, 'type': 0, 'keys': 0, 'comments': 0},
}
