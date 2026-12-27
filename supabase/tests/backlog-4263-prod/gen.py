#!/usr/bin/env python3
"""BACKLOG-4263: read-only post-checks for the ten hosted-MCP migrations 20261118100000 .. 20261118190000.

Writes, from the migration files alone:

  postcheck-<version>.sql   one per migration: the catalogue state right after that migration (one SELECT)
  postcheck-final.sql       the state after the last of the ten (each object at its latest definition)
  expected.json             the facts each file pins, the anon-callable list per stage, the predicted failures
  README.md                 what each file checks; which earlier files fail after which later migration

and, in ../backlog-4263-prod-verify/ (TEST DATABASE ONLY, never production; kept apart from the read-only files):

  verify-run.sql            reads only: runs postcheck-final and the ten files once each, ends in RAISE
  verify-controls.sql       breaks the catalogue in one transaction that ends in RAISE; its first statement refuses any
                            database that is not the test database
  README.md

and, in ../backlog-4276-term/ (TEST DATABASE ONLY): harness-4276-term.sql and README.md, the ai_team_tools term on four states.

`python3 gen.py guard-control <out>`  writes the refusal control (two mutant guards, then the unmodified controls file)

`python3 gen.py`          writes the files
`python3 gen.py check`    regenerates in memory and fails if any written file differs
`python3 gen.py selftest` the trigger parser on the statement shapes the lane uses (no file is read or written)
`python3 gen.py selftest --control-green-ok`  the selftest's own control: a missed second trigger is expected to read
                          OK, so the selftest must FAIL (exit 1)
`python3 gen.py report <kt-sql output>`  prints a verify-run / verify-controls result and compares it to the prediction

The migrations are parsed statement by statement (comments, quoted strings and dollar-quoted bodies respected).
A function body is the dollar-quoted text exactly as written, which is what PostgreSQL stores in pg_proc.prosrc.
"""
import ast
import hashlib
import json
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
MIGDIR = os.path.join(REPO, 'supabase', 'migrations')
REL = 'supabase/tests/backlog-4263-prod'
FIRST, LAST = '20261118100000', '20261118190000'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"
C = lambda xs: sorted(xs, key=lambda x: x.encode('utf-8'))  # COLLATE "C" order

# The ten files FIRST .. LAST, then (as the jest tripwire selects them) every later migration that names an mcp_, _mcp_,
# cloud_, _cloud_ or ai_app_ object. postcheck-final.sql stays the state after the ten (production runs it before the
# later ones); postcheck-final-249.sql is the state after the last lane migration.
# BACKLOG-4293: and every later migration that names a brokerage-group object or an object the groups migrations replaced
# or altered (20261230110000 replaces five functions and alters three policies whose names say nothing about groups). The
# jest tripwire holds the same pattern (it compares the two) and checks it against every object of those migrations.
# BACKLOG-4297: and every later migration that names an object of the AI connections switch (20270109100000 names no other).
# And the objects of 20270110100000 (org_ai_disconnect_*, disconnect_org_ai_apps), whose names say nothing about the switch.
LANE_OBJECT = re.compile(r'\b_?(mcp|cloud)_\w+|\bai_app_\w+'
                         r'|organization_group|\b_org_group_\w+|\w*ai_connection\w*|\b_?org_ai_disconnect_\w+|\bdisconnect_org_ai_apps\b'
                         r'|\b(can_review_submission_of|my_fully_reviewed_organizations|my_reviewable_submitters|group_review_scope_for)\b'
                         r'|\b(guard_status_history_append_only|set_submission_checklist_reviewer_check|(add|remove|restore)_submission_checklist_at_review)\b'
                         r'|\bPOLICY\s+("[^"]+"|\S+)\s+ON\s+(public\.)?(transaction_submissions|submission_attempts)\b')
TEN = sorted(f for f in os.listdir(MIGDIR) if f.endswith('.sql') and FIRST <= f[:14] <= LAST)
LATER = sorted(f for f in os.listdir(MIGDIR) if f.endswith('.sql') and f[:14] > LAST
               and LANE_OBJECT.search(open(os.path.join(MIGDIR, f), encoding='utf-8').read()))
MIGS = TEN + LATER
VERSIONS = [f[:14] for f in MIGS]
TEN_VERSIONS = [f[:14] for f in TEN]
assert len(TEN) == 10, TEN
F249 = 'final-249'
PRE_LANE = sorted(f for f in os.listdir(MIGDIR) if f.endswith('.sql') and f[:14] < FIRST)
# tables a migration before the lane puts a trigger on: the lane's replay cannot list their triggers in full
PRE_LANE_TRIGGER_TABLES = {m.group(1) for f in PRE_LANE for m in re.finditer(
    r'CREATE (?:OR REPLACE )?(?:CONSTRAINT )?TRIGGER \w+ [^;]*?\bON (?:public\.)?"?(\w+)"?',
    re.sub(r'\s+', ' ', re.sub(r'--[^\n]*', '', open(os.path.join(MIGDIR, f), encoding='utf-8').read())), re.I)}
assert PRE_LANE_TRIGGER_TABLES, 'the pre-lane trigger scan found nothing: its pattern no longer matches'
# RULE for a trigger on a table older than the lane (first: 20270111100000 on organization_members). The list of the table's trigger names
# is replayed from EVERY migration (older_table_triggers), and the replay must give the number that was counted in the catalogue of both hosted
# databases: a trigger made by hand, or inside a DO block, is seen as a wrong number and stops the generator. To add a table: count its
# triggers that are not internal on both databases and write table -> (number, the highest version applied when it was counted).
TRIGGERS_COUNTED = {'organization_members': (23, '20270110100000')}   # 2026-12-26, BACKLOG-4306
# from this version on a file reads the name list and the WHEN of every trigger it pins, also of one with a single event
TRIGGER_LIST_FROM = '20270111100000'


# ------------------------------------------------------------------------------------------------ statement splitter
def split(sql):
    """Top-level statements as (raw, code, dollar_spans). code = raw with top-level comments blanked (same offsets)."""
    code, spans, out = list(sql), [], []
    i, n, start = 0, len(sql), 0
    while i < n:
        if sql.startswith('--', i):
            j = sql.find('\n', i)
            j = n if j < 0 else j
            for k in range(i, j):
                code[k] = ' '
            i = j
            continue
        if sql.startswith('/*', i):
            j = sql.index('*/', i) + 2
            for k in range(i, j):
                if code[k] != '\n':
                    code[k] = ' '
            i = j
            continue
        c = sql[i]
        if c == "'":
            j = i + 1
            while True:
                j = sql.index("'", j)
                if j + 1 < n and sql[j + 1] == "'":
                    j += 2
                    continue
                break
            i = j + 1
            continue
        if c == '"':
            i = sql.index('"', i + 1) + 1
            continue
        if c == '$' and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == '_')):
            m = re.match(r'\$([A-Za-z_][A-Za-z0-9_]*)?\$', sql[i:])
            if m:
                tag = m.group(0)
                j = sql.index(tag, i + len(tag))
                spans.append((i + len(tag), j))
                i = j + len(tag)
                continue
        if c == ';':
            out.append((start, i + 1))
            start = i + 1
        i += 1
    assert not ''.join(code[start:]).strip(), 'text after the last statement'
    code = ''.join(code)
    return [(sql[s:e], code[s:e], [(a - s, b - s) for a, b in spans if s <= a < e]) for s, e in out]


def paren(text, i):
    """Index of the parenthesis closing the one at text[i] (text has comments blanked; quotes respected)."""
    assert text[i] == '('
    d, j = 0, i
    while True:
        c = text[j]
        if c == "'":
            j = text.index("'", j + 1)
            while text[j + 1:j + 2] == "'":
                j = text.index("'", j + 2)
        elif c == '(':
            d += 1
        elif c == ')':
            d -= 1
            if d == 0:
                return j
        j += 1


def commas(text):
    """Split on top-level commas."""
    parts, d, cur, q = [], 0, '', False
    for c in text:
        if c == "'":
            q = not q
        if not q:
            if c == '(':
                d += 1
            elif c == ')':
                d -= 1
            elif c == ',' and d == 0:
                parts.append(cur)
                cur = ''
                continue
        cur += c
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


ws = lambda s: re.sub(r'\s+', ' ', s).strip()
TYPES = {'timestamptz': 'timestamp with time zone', 'int': 'integer', 'int4': 'integer', 'int8': 'bigint', 'bool': 'boolean',
         'int2': 'smallint', 'varchar': 'character varying'}


def ctype(t):
    t = ws(t).lower()
    arr = t.endswith('[]')
    b = t[:-2].strip() if arr else t
    b = TYPES.get(b, b)
    return b + ('[]' if arr else '')


def arg_types(args):
    out = []
    for a in commas(args):
        a = re.split(r'\s+DEFAULT\s+|\s*=\s*', a, flags=re.I)[0].strip()
        toks = a.split(None, 1)
        assert toks[0].upper() not in ('OUT', 'INOUT', 'VARIADIC', 'IN'), a
        out.append(ctype(toks[1]))
    return out


def sig_of(name, types):
    return f'{name}({",".join(types)})'


KW = {'is', 'null', 'or', 'and', 'not', 'in', 'between', 'date', 'true', 'false', 'char_length'}


def check_cols(expr):
    e = re.sub(r"'(?:[^']|'')*'", ' ', expr)
    ids = [m.group(1) for m in re.finditer(r'\b([a-z_][a-z0-9_]*)\b(?!\s*\()', e, re.I)]
    return C({i for i in ids if i.lower() not in KW})


def check_literals(expr):
    return C({m.group(1).replace("''", "'") for m in re.finditer(r"'((?:[^']|'')*)'", expr)})


def col_def(text):
    """'name type ...' -> (name, type, notnull, rest)."""
    m = re.match(r'(\w+)\s+(.*)$', text, re.S)
    name, rest = m.group(1), m.group(2)
    k = re.search(r'\b(NOT|NULL|DEFAULT|PRIMARY|REFERENCES|CHECK|GENERATED|UNIQUE|CONSTRAINT|COLLATE)\b', rest, re.I)
    typ = ctype(rest[:k.start()] if k else rest)
    notnull = bool(re.search(r'\bNOT\s+NULL\b|\bPRIMARY\s+KEY\b|\bGENERATED\b.*\bIDENTITY\b', rest, re.I))
    return name, typ, notnull, rest


DEL = {'cascade': 'c', 'restrict': 'r', 'set null': 'n', 'set default': 'd', 'no action': 'a'}


FK_REFS = re.compile(r'REFERENCES\s+(\w+)\.(\w+)\s*\(([^)]*)\)\s*(?:ON\s+DELETE\s+(CASCADE|RESTRICT|SET NULL|SET DEFAULT|NO ACTION)'
                     r'(?:\s*\(([^)]*)\))?)?\s*$', re.I)


def fk_detail(refs):
    m = FK_REFS.match(ws(refs))
    assert m, refs
    cols = ','.join(c.strip() for c in m.group(3).split(','))
    return f'{m.group(1)}.{m.group(2)}({cols}) on delete {DEL[(m.group(4) or "no action").lower()]}'


def fk_delete_cols(refs):
    """The column list of ON DELETE SET NULL (...) / SET DEFAULT (...) ('' when none; pg_constraint.confdelsetcols)."""
    m = FK_REFS.match(ws(refs))
    assert m, refs
    assert not m.group(5) or m.group(4).upper() in ('SET NULL', 'SET DEFAULT'), ('delete columns on', m.group(4))
    return ','.join(c.strip() for c in (m.group(5) or '').split(',') if c.strip())


check_value = lambda e: f'c ({",".join(check_cols(e))}) [{",".join(check_literals(e))}]'


def table_constraint(t, dd):
    """One 'CONSTRAINT name ...' element (CREATE TABLE element, or ALTER TABLE ... ADD CONSTRAINT) ->
    (name, value, CHECK expression or None, foreign key delete columns). Anything else stops the generator."""
    mk = re.match(r'CONSTRAINT (\w+) CHECK\s*\(', dd, re.I)
    if mk:
        close = paren(dd, mk.end() - 1)
        assert not dd[close + 1:].strip(), ('text after a CHECK constraint', dd)
        e = dd[mk.end() - 1:close + 1]
        return mk.group(1), check_value(e), e, ''
    mp = re.match(r'CONSTRAINT (\w+) PRIMARY KEY \(([^)]*)\)$', dd, re.I)
    if mp:
        return mp.group(1), 'p (' + ','.join(x.strip() for x in mp.group(2).split(',')) + ')', None, ''
    mc = re.match(r'CONSTRAINT (\w+) (FOREIGN KEY|UNIQUE) \(([^)]*)\)\s*(.*)$', dd, re.I)
    assert mc, ('constraint not modelled', dd)
    cname, ck, ccols, rest = mc.groups()
    ccols = ','.join(x.strip() for x in ccols.split(','))
    if ck.upper() == 'FOREIGN KEY':
        return cname, f'f ({ccols}) ' + fk_detail(rest), None, fk_delete_cols(rest)
    return cname, f'u ({ccols})', None, ''


def split_on_update(dd):
    """A 'CONSTRAINT n FOREIGN KEY ... ON UPDATE <action>' element -> (the element without it, pg_constraint.confupdtype);
    ('...', '') when it names no update action. The action is its own check kind, so the files before it keep their text."""
    m = re.match(r'(CONSTRAINT \w+ FOREIGN KEY .*?) ON UPDATE (CASCADE|RESTRICT|SET NULL|SET DEFAULT|NO ACTION)$', dd, re.I)
    return (m.group(1), DEL[m.group(2).lower()]) if m else (dd, '')


def add_column(t, part):
    """'ADD COLUMN [IF NOT EXISTS] name type ... [CONSTRAINT n CHECK (...)]' -> (name, type with not null, [constraints]).
    A column constraint other than a named CHECK stops the generator."""
    ma = re.match(r'ADD COLUMN (?:IF NOT EXISTS )?(.*)$', part, re.I | re.S)
    assert ma, part
    name, typ, notnull, rest = col_def(ma.group(1))
    cons = []
    mk = re.search(r'\bCONSTRAINT (\w+) CHECK\s*\(', rest, re.I)
    if mk:
        cons.append(table_constraint(t, ws(rest[mk.start():])))
        rest = rest[:mk.start()]
    assert not re.search(r'\b(CHECK|REFERENCES|UNIQUE|PRIMARY|CONSTRAINT|GENERATED)\b', rest, re.I), ('column constraint not modelled', part)
    return name, typ + (' not null' if notnull else ''), cons


def table_grant(privs, verb, priv, roles):
    """GRANT/REVOKE of table privileges on a table the lane created: privs is role -> set of privilege names.
    GRANT ALL and column-level grants are not modelled: they stop the generator."""
    assert re.fullmatch(r'[A-Z]+(, ?[A-Z]+)*', priv.upper()), ('table privilege list not modelled', priv)
    ps = {p.strip().upper() for p in priv.split(',')}
    for r in roles:
        if verb.upper() == 'GRANT':
            assert 'ALL' not in ps, ('GRANT ALL on a table not modelled', roles)
            privs[r] = privs.get(r, set()) | ps
        elif 'ALL' in ps:
            privs.pop(r, None)
        else:
            assert 'ALL' not in privs.get(r, set()), ('partial REVOKE from a default grant not modelled', r)
            privs.get(r, set()).difference_update(ps)
            if r in privs and not privs[r]:
                privs.pop(r)
    return privs


def rls_enable(tables, t):
    assert t in tables, ('RLS enabled on a table the lane did not create', t)
    tables[t]['rls'] = True
    return tables[t]


def pre_revoke(rev, t, verb, priv, roles):
    """REVOKE of named table privileges from PUBLIC, anon or authenticated on a table created before the lane: rev is
    table -> role -> set of privilege names revoked. A GRANT, or a revoke from another role, stops the generator."""
    assert verb.upper() == 'REVOKE', ('GRANT on a table created before the lane not modelled', t, roles)
    assert re.fullmatch(r'[A-Z]+(, ?[A-Z]+)*', priv.upper()), ('table privilege list not modelled', priv)
    assert set(roles) <= {'PUBLIC', 'anon', 'authenticated'}, ('revoke on a table created before the lane from', roles)
    for r in roles:
        rev.setdefault(t, {}).setdefault(r, set()).update(p.strip().upper() for p in priv.split(','))
    return rev


def pre_grant_after(granted, revoked):
    """A replayed pre-lane grant ('A,B' or '') less the privileges a lane migration revoked (ALL revokes every one)."""
    revoked = set(revoked)
    return '' if 'ALL' in revoked else ','.join(C({x for x in granted.split(',') if x} - revoked))


def drop_not_null(st, t, col):
    """ALTER COLUMN <col> DROP NOT NULL on a table the lane created: the column (in the table's column list and as a
    column pin) loses ' not null'. A column that is not NOT NULL, or a table the lane did not create, stops the generator."""
    assert t in st['tables'], ('DROP NOT NULL on a table the lane did not create', t)
    cols = st['tables'][t]['columns'].split(', ')
    hit = [i for i, c in enumerate(cols) if c.split(' ')[0] == col]
    assert len(hit) == 1 and cols[hit[0]].endswith(' not null'), ('DROP NOT NULL on a column that is not NOT NULL', t, col)
    cols[hit[0]] = cols[hit[0]][:-len(' not null')]
    st['tables'][t]['columns'] = ', '.join(cols)
    st['cols'][f'{t}.{col}'] = cols[hit[0]].split(' ', 1)[1]


def set_not_null(st, t, col):
    """ALTER COLUMN <col> SET NOT NULL on a table the lane created: the column (in the table's column list and as a
    column pin) gains ' not null'. A column that is already NOT NULL, or a table the lane did not create, stops the generator."""
    assert t in st['tables'], ('SET NOT NULL on a table the lane did not create', t)
    cols = st['tables'][t]['columns'].split(', ')
    hit = [i for i, c in enumerate(cols) if c.split(' ')[0] == col]
    assert len(hit) == 1 and not cols[hit[0]].endswith(' not null'), ('SET NOT NULL on a column that is already NOT NULL', t, col)
    cols[hit[0]] = cols[hit[0]] + ' not null'
    st['tables'][t]['columns'] = ', '.join(cols)
    st['cols'][f'{t}.{col}'] = cols[hit[0]].split(' ', 1)[1]


def do_tag(v, s, body):
    """A DO block is accepted only by its dollar tag on DO_TAGS[v], and its body creates no function, table or policy
    and grants nothing."""
    tag = s.split()[1]
    assert tag in DO_TAGS.get(v, ()), ('DO block not on the list', v, tag)
    assert not re.search(r'CREATE (OR REPLACE )?FUNCTION|CREATE TABLE|CREATE POLICY|GRANT |REVOKE ', body, re.I), ('DO block with a catalogue effect', v, tag)
    return tag


def lock_timeout_first(text):
    """True only when the file's FIRST statement (comments aside) is a top-level SET LOCAL lock_timeout (the apply-wrappers
    rule). A set_config('lock_timeout', ...) inside a later block bounds only that block: it does not count."""
    st = split(text)
    return bool(st) and bool(re.match(r"SET LOCAL lock_timeout\s*=\s*'\d+(?:ms|s)'$", ws(st[0][1].rstrip().rstrip(';')), re.I))


POLCMD = {'ALL': 'all', 'SELECT': 'select', 'INSERT': 'insert', 'UPDATE': 'update', 'DELETE': 'delete'}


def policy_exprs(s, at):
    """(USING text, WITH CHECK text or None) of a policy statement whose USING parenthesis opens at s[at]"""
    close = paren(s, at)
    using, rest = s[at:close + 1], s[close + 1:].strip()
    if not rest:
        return using, None
    m = re.match(r'WITH CHECK \(', rest, re.I)
    assert m and paren(rest, m.end() - 1) == len(rest) - 1, ('policy text after USING not modelled', s[:120])
    return using, rest[m.end() - 1:]


def parse_policy(s):
    """('create', table, name, value, USING text, WITH CHECK text or None) for CREATE POLICY; ('drop', table, name) for DROP
    POLICY [IF EXISTS]; ('alter', table, name, USING text, WITH CHECK text or None) for ALTER POLICY ... USING; None
    otherwise. value = '<command> to <roles> <permissive|restrictive>' (roles sorted, PUBLIC as 'public').
    A policy with no USING, ALTER POLICY ... TO / RENAME and a policy on another schema stop the generator."""
    m = re.match(r'DROP POLICY (?:IF EXISTS )?(\w+) ON public\.(\w+)$', s, re.I)
    if m:
        return ('drop', m.group(2), m.group(1))
    m = re.match(r'ALTER POLICY (\w+) ON public\.(\w+) USING \(', s, re.I)
    if m:
        return ('alter', m.group(2), m.group(1), *policy_exprs(s, m.end() - 1))
    m = re.match(r'CREATE POLICY (\w+) ON public\.(\w+)(?: AS (PERMISSIVE|RESTRICTIVE))?(?: FOR (ALL|SELECT|INSERT|UPDATE|DELETE))?'
                 r'(?: TO ((?:\w+)(?:, ?\w+)*))? USING \(', s, re.I)
    if not m:
        assert not re.match(r'(CREATE|DROP|ALTER) POLICY', s, re.I), ('policy statement not modelled', s[:120])
        return None
    roles = C({('public' if r.strip().upper() == 'PUBLIC' else r.strip()) for r in (m.group(5) or 'PUBLIC').split(',')})
    value = f"{POLCMD[(m.group(4) or 'ALL').upper()]} to {','.join(roles)} {(m.group(3) or 'PERMISSIVE').lower()}"
    return ('create', m.group(2), m.group(1), value, *policy_exprs(s, m.end() - 1))


# ------------------------------------------------------------------------------------------------ the model
ALL_ROLES = ('PUBLIC', 'anon', 'authenticated', 'service_role')
ANON9 = sorted(ast.literal_eval(re.search(r'ANON9 = (\{.*?\n\})', rd('supabase/tests/backlog-4263/harness.py'), re.S).group(1)))
FINAL17 = json.loads(rd('supabase/tests/backlog-4263-notice/catalog-facts.json'))['anon_callable_mcp']


def pre_lane_function(name):
    pat = re.compile(r'^CREATE (?:OR REPLACE )?FUNCTION public\.' + re.escape(name) + r'\(', re.M)
    return [f for f in PRE_LANE if pat.search(open(os.path.join(MIGDIR, f), encoding='utf-8').read())]


def no_comments(sql):
    return re.sub(r'--[^\n]*', '', re.sub(r'/\*.*?\*/', '', sql, flags=re.S))


# BACKLOG-4293: a function created before the lane and first replaced by a lane migration from FN_REPLAY_FROM on starts with
# the EXECUTE grants its earlier migrations left (CREATE OR REPLACE keeps them, and 20261230110000 repeats none of them).
# The lane migrations before it revoke and grant in full what they replace, so their files stay as they are.
FN_REPLAY_FROM = '20261230100000'
FN_DEFAULT = ('PUBLIC', 'anon', 'authenticated', 'service_role')


def pre_lane_function_grants(name, sig):
    ex, seen = set(FN_DEFAULT), 0
    pat = re.compile(r'^\s*(?:(GRANT|REVOKE) (?:ALL|EXECUTE)(?: PRIVILEGES)? ON FUNCTION public\.' + re.escape(name) + r'\s*\(([^)]*)\)\s+(?:TO|FROM) ([\w, ]+)'
                     r'|(DROP) FUNCTION (?:IF EXISTS )?public\.' + re.escape(name) + r'\s*\(([^)]*)\))\s*;', re.M | re.I)
    for f in PRE_LANE:
        text, read = no_comments(open(os.path.join(MIGDIR, f), encoding='utf-8').read()), set()
        for m in pat.finditer(text):
            if sig_of(name, [ctype(x) for x in commas(m.group(2) if m.group(1) else m.group(5))]) != sig:
                continue
            seen += 1
            if m.group(4):
                ex = set(FN_DEFAULT)
                continue
            read.add(m.start(1))
            roles = {r.strip() for r in m.group(3).split(',')}
            ex = ex | roles if m.group(1).upper() == 'GRANT' else ex - roles
        # a grant statement that names the function and was not read as one on this signature (no argument list, argument
        # names, quoted names, several functions, another overload) would be a wrong grant in the model
        unread = [ws(m.group(0)) for m in re.finditer(r'\b(?:GRANT|REVOKE)\b[^;]*;', text, re.I)
                  if re.search(r'\b' + re.escape(name) + r'\b', m.group(0)) and m.start() not in read]
        assert not unread, ('a grant statement before the lane names a replayed function and was not read', f, sig, unread)
    assert seen, ('a function created before the lane with no grant statement before it: its grants are not known', sig)
    return ex


def pre_lane_policies(table):
    """name -> value ('<command> to <roles> <permissive|restrictive>') of the policies of a table created before the lane,
    replayed from every pre-lane CREATE / DROP / ALTER POLICY ... TO / RENAME on it"""
    out = {}
    pat = re.compile(r'\b(CREATE|DROP|ALTER)\s+POLICY\s+(?:IF\s+EXISTS\s+)?"?(\w+)"?\s+ON\s+(?:public\.)?"?' + re.escape(table) + r'"?(?=[\s;])([^;(]*)', re.I)
    for f in PRE_LANE:
        for m in pat.finditer(no_comments(open(os.path.join(MIGDIR, f), encoding='utf-8').read())):
            verb, name, head = m.group(1).upper(), m.group(2), ws(m.group(3))
            to = re.search(r'\bTO (\w+(?:, ?\w+)*?)(?= USING| WITH|$)', head, re.I)
            roles = ','.join(C(r.strip().lower() if r.strip().upper() == 'PUBLIC' else r.strip() for r in to.group(1).split(','))) if to else None
            if verb == 'DROP':
                out.pop(name, None)
            elif verb == 'CREATE':
                cmd = re.search(r'\bFOR (ALL|SELECT|INSERT|UPDATE|DELETE)\b', head, re.I)
                kind = 'restrictive' if re.search(r'\bAS RESTRICTIVE\b', head, re.I) else 'permissive'
                out[name] = (POLCMD[cmd.group(1).upper()] if cmd else 'all', roles or 'public', kind)
            else:
                assert name in out and not re.search(r'\bRENAME\b', head, re.I), ('ALTER POLICY before the lane not modelled', f, name)
                out[name] = (out[name][0], roles or out[name][1], out[name][2])
    return {n: f'{c} to {r} {k}' for n, (c, r, k) in out.items()}


# Index keys. The catalogue read of every file up to 20261209100000 names each key through pg_attribute, so an
# expression key (attnum 0) is dropped from what it reads (the first real run of 20261209110000's post-check showed it).
# Indexes created by IDX_KEYS_FROM or later are read key by key with pg_get_indexdef(index, k, true) instead, in their own
# check block, so every earlier file keeps its bytes. The generator refuses an expression key in an index created earlier.
IDX_KEYS_FROM = '20261209110000'
IDX_CREATED = {}
# pg_get_indexdef's text of each expression key, per index (keys joined by ','). NOT measured: PostgreSQL's ruleutils
# prints a CoalesceExpr key without extra parentheses, keyword upper case, ', ' between arguments; the first send of
# postcheck-20261209110000 measures it (a raw text compare, no normalisation).
PREDICTED_INDEX_KEYS = {'cloud_messages_scope_owner_idx': 'owner_user_id,COALESCE(sent_at, received_at)',
                        # 20261230100000: measured on the test database, 2026-12-25 10:27 UTC (PostgreSQL 17.11)
                        'organization_groups_live_name_key': 'organization_id,lower(name)'}
# Function results (BACKLOG-4268 review). The shared 'returns' row reads format_type(prorettype): 'record' for a RETURNS
# TABLE function, the element type for SETOF; its model says so. Functions last (re)defined at RESULT_FROM or later also
# get a 'function result' row read with pg_get_function_result (the OUT column names and types, SETOF) in their own check
# block, so every earlier file keeps its bytes. The generator refuses a RETURNS TABLE or SETOF function defined earlier.
# The model text of 'function result' is a PREDICTION (PostgreSQL's format: 'TABLE(name type, ...)', 'SETOF type'):
# NOT measured until the first send of postcheck-20261210100000.
RESULT_FROM = '20261210100000'
# BACKLOG-4276: format_type and pg_get_function_result print a type WITHOUT its schema when the type is visible on the
# session's search_path (public.mcp_gate reads 'mcp_gate' in a session whose path has public, 'public.mcp_gate' in one
# whose path does not), while the model spells it as the migration does (schema-qualified, search_path=''). Files whose
# last version is QUALIFIED_FROM or later read both rows with a reader that does not depend on search_path: a type outside
# pg_catalog as quote_ident(schema).quote_ident(name) ('[]' for its array), a pg_catalog type as format_type prints it
# (pg_catalog is searched first unless a path names it later, and a pg_catalog type that no earlier schema shadows is
# printed without its schema), and the result rebuilt from pg_proc the way pg_get_function_result prints it
# ('TABLE(name type, ...)', 'SETOF type', 'type'). Every catalogue table and function the readers name is written
# pg_catalog-qualified EXCEPT unnest and string_agg in FRES_READER_NEW, which resolve through that implicit
# pg_catalog-first search; a path that lists pg_catalog explicitly after a schema holding a same-named function would
# shadow them. Left as is: qualifying them would change the generated post-check bytes. The selftest checks the
# qualification of pg_type, pg_namespace, pg_proc, format_type and quote_ident only. Earlier files keep their bytes
# (they ran with the old reader: no lane function before 20261220150000 returns a type outside pg_catalog).
QUALIFIED_FROM = '20261220150000'
_QTYPE = ("(SELECT CASE WHEN qe.typnamespace = 'pg_catalog'::regnamespace THEN pg_catalog.format_type(qt.oid, NULL)"
          " ELSE pg_catalog.quote_ident(qn.nspname::text) || '.' || pg_catalog.quote_ident(qe.typname::text)"
          " || CASE WHEN qe.oid <> qt.oid THEN '[]' ELSE '' END END"
          " FROM pg_catalog.pg_type qt JOIN pg_catalog.pg_type qe ON qe.oid = CASE WHEN qt.typcategory = 'A' AND qt.typelem <> 0 THEN qt.typelem ELSE qt.oid END"
          " JOIN pg_catalog.pg_namespace qn ON qn.oid = qe.typnamespace WHERE qt.oid = @@OID@@)")
qtype_sql = lambda oid: _QTYPE.replace('@@OID@@', oid)
RET_READER_OLD = 'pg_catalog.format_type(p.prorettype, NULL)),'
RET_READER_NEW = qtype_sql('p.prorettype') + '),'
FRES_READER_OLD = 'pg_catalog.pg_get_function_result(pg_catalog.to_regprocedure(x.sig))\n'
FRES_READER_NEW = ("""(SELECT CASE WHEN q.proargmodes @> '{t}'::"char"[]
                   THEN 'TABLE(' || (SELECT string_agg(pg_catalog.quote_ident(u.nm) || ' ' || """ + qtype_sql('u.ty') + """, ', ' ORDER BY u.ord)
                                       FROM unnest(q.proargnames, q.proallargtypes, q.proargmodes) WITH ORDINALITY u(nm, ty, md, ord)
                                      WHERE u.md = 't') || ')'
                   ELSE CASE WHEN q.proretset THEN 'SETOF ' ELSE '' END || """ + qtype_sql('q.prorettype') + """ END
            FROM pg_catalog.pg_proc q WHERE q.oid = pg_catalog.to_regprocedure(x.sig))
""")


def qualify_readers(sql):
    """the post-check text with the search_path-free readers (files whose last version is QUALIFIED_FROM or later)"""
    assert sql.count(RET_READER_OLD) == 1, ('the returns reader is not in the checks exactly once', sql.count(RET_READER_OLD))
    assert sql.count(FRES_READER_OLD) <= 1
    return sql.replace(RET_READER_OLD, RET_READER_NEW).replace(FRES_READER_OLD, FRES_READER_NEW)


def pg_format_type_model(typ, path):
    """PostgreSQL's format_type spelling of the model type typ in a session with search_path path (a list of schemas):
    a type outside pg_catalog loses its schema when that schema is on the path (the defect QUALIFIED_FROM removes;
    measured on the test database 2026-12-20: _mcp_enter reads 'mcp_gate' with public on the path, 'public.mcp_gate'
    with search_path '')"""
    base, arr = (typ[:-2], '[]') if typ.endswith('[]') else (typ, '')
    if '.' in base and base.split('.', 1)[0] in path:
        return base.split('.', 1)[1] + arr
    return typ


def ret_model(header, v):
    """(returns, result) for the RETURNS clause of a function defined at version v"""
    h = ws(header)
    mt = re.fullmatch(r'TABLE\s*\((.*)\)', h, re.I | re.S)
    ms = re.fullmatch(r'SETOF\s+(.+)', h, re.I)
    if mt or ms:
        assert v >= RESULT_FROM, ('a RETURNS TABLE or SETOF function before RESULT_FROM: its result is not read; move the boundary', v, h)
    if mt:
        cols = []
        for c in commas(mt.group(1)):
            n, t = ws(c).split(' ', 1)
            assert re.fullmatch(r'[a-z_][a-z0-9_]*', n), ('an OUT column name pg_get_function_result would quote', n)
            cols.append(f'{n} {ctype(t)}')
        # BACKLOG-4284: PostgreSQL stores a ONE-column RETURNS TABLE with prorettype = that column's type
        # (format_type 'uuid' for TABLE (template_id uuid)); two or more columns store prorettype = record.
        rt = cols[0].split(' ', 1)[1] if len(cols) == 1 else 'record'
        return rt, 'TABLE(' + ', '.join(cols) + ')'
    if ms:
        return ctype(ms.group(1)), 'SETOF ' + ctype(ms.group(1))
    return ctype(h), ctype(h)


state = {'fn': {}, 'dropped': set(), 'tables': {}, 'cols': {}, 'cons': {}, 'conexpr': {}, 'idx': {}, 'cron': {}, 'ledger': set(), 'trg': {}, 'trg_when': {},
         'sr_revoked': set(), 'fkdelcols': {}, 'fkupd': {}, 'pol': {}, 'altpol': {}, 'pre_revoked': {}, 'prepol': {}}
# DO blocks the generator accepts, by dollar tag per version: none creates a function, table or policy or grants
# (checked below), and cron.schedule calls in them are read as cron jobs. Any other DO block stops the generator.
DO_TAGS = {'20261118100000': ('$chk4263$',), '20261118110000': ('$precheck4263$', '$backfill4263$', '$cron4263$'),
           '20261118120000': ('$precheck4263a$', '$backfill4263a$', '$scrubbed4263a$'),
           '20261118130000': ('$precheck4263p5$', '$scope4263p5$', '$chk4263p5$'), '20261118140000': ('$pre4263p6$',),
           '20261118150000': ('$chk4263p8$',), '20261118160000': ('$pre4263addr$', '$post4263addr$'),
           '20261118170000': ('$pre4263age$', '$post4263age$'), '20261118180000': ('$pre4263notice$', '$post4263notice$'),
           '20261118190000': ('$pre4263bounds$', '$cron4263bounds$', '$post4263bounds$'), '20261119100000': ('$precheck4263w$',),
           '20261123100000': ('$pre4263s1$', '$backfill4263s1$', '$post4263s1$'), '20261123110000': ('$pre4263e1$', '$secret4263e1$'),
           '20261123120000': ('$cron4263e3$',), '20261123130000': ('$pre4263s2$', '$post4263s2$'),
           '20261123140000': ('$pre4263t$', '$cron4263t$', '$chk4263t$'), '20261123150000': ('$pre4263n$', '$bump4263n$', '$post4263n$'),
           '20261123160000': ('$pre4265$', '$post4265$'), '20261123170000': ('$pre4266$', '$post4266$'),
           '20261123180000': ('$pre4263w$', '$post4263w$'),
           # 20261203100000: pre-check, conversion (rows only), the key-timing setting, post-check
           '20261203100000': ('$pre4271m1$', '$conv4271m1$', '$fkt4271m1$', '$post4271m1$'),
           # 20261203110000: pre-check (the seven bodies before or after), post-check
           '20261203110000': ('$pre4271m2$', '$post4271m2$'),
           # 20261207100000 (BACKLOG-4273): pre-check (the 20261118110000 body; reads the settings), post-check
           '20261207100000': ('$pre4273r$', '$post4273r$'),
           # 20261209100000 (BACKLOG-4271 S3-A part 1): pre-check (the three replaced bodies, ledger, objects absent), post-check
           '20261209100000': ('$pre4271s3a$', '$post4271s3a$'),
           # 20261209110000 (BACKLOG-4271 S3-A part 2): pre-check (the two replaced bodies, 20261209100000, objects absent), post-check
           '20261209110000': ('$pre4271s3b$', '$post4271s3b$'),
           # 20261210100000 (BACKLOG-4268 PR-1): pre-check (the three claim and three done bodies, ledger, objects absent), post-check
           '20261210100000': ('$pre4268$', '$post4268$'),
           # 20261217100000 (BACKLOG-4284 PR-1): pre-check (ledger, objects absent, the tool CHECK), the tool CHECK's drop, post-check
           '20261217100000': ('$pre4284$', '$chk4284$', '$post4284$'),
           # 20261217110000 (BACKLOG-4284 PR-2): pre-check (the three replaced bodies, the template functions, objects absent), post-check
           '20261217110000': ('$pre4284w$', '$post4284w$'),
           # 20261217120000 (BACKLOG-4284 PR-5): pre-check (the pinned bodies, the trigger, version 2), the bump, post-check
           '20261217120000': ('$pre4284c$', '$bump4284c$', '$post4284c$'),
           # 20261220100000 (BACKLOG-4271 S3-B part 1, V_4a): pre-check (the five replaced bodies, 20261209110000, objects
           # absent, no ceiling-all connection), post-check
           '20261220100000': ('$pre4271v4a$', '$post4271v4a$'),
           # 20261220110000 (BACKLOG-4271 PR-B): pre-check (the two writer bodies, ledger, objects absent), post-check
           '20261220110000': ('$pre4271sw$', '$post4271sw$'),
           # 20261220120000 (BACKLOG-4271 PR-B): the sort key backfill (rows only; its own pre- and post-check inside)
           '20261220120000': ('$backfill4271sk$',),
           # 20261220130000 (BACKLOG-4271 X3): pre-check (ledger, writer, trigger, keys, reader, index absent), post-check
           '20261220130000': ('$pre4271x3$', '$post4271x3$'),
           # 20261220150000 (BACKLOG-4276 T1): pre-check (the five replaced bodies, four dependencies, objects absent, the
           # two scope CHECKs by name), the scope CHECKs' drop, post-check
           '20261220150000': ('$pre4276t1$', '$scope4276t1$', '$post4276t1$'),
           # 20261220160000 (BACKLOG-4276 T2): pre-check (_mcp_enter at the T1 body, eleven dependencies, objects absent, the
           # tool CHECK, no organization_id column), the tool CHECK's drop, post-check
           '20261220160000': ('$pre4276t2$', '$chk4276t2$', '$post4276t2$'),
           # 20261220170000 (BACKLOG-4276 PR-3): pre-check (exchange and claim at 20261220100000's bodies, three dependencies,
           # the notice-version trigger, no team column, version 3), the bump (version 3 only), post-check
           '20261220170000': ('$pre4276t3$', '$bump4276t3$', '$post4276t3$'),
           # 20261220180000 (BACKLOG-4276 PR-4): pre-check (20261220170000 in the ledger, the getter absent, the setter and
           # two dependencies at their pinned bodies), post-check
           '20261220180000': ('$pre4276t4$', '$post4276t4$'),
           # 20261220190000 (BACKLOG-4276 T5): pre-check (20261220180000 in the ledger, _mcp_team_visible at 20261220160000's
           # body, owner, mode, config, result type and ACL), post-check
           '20261220190000': ('$pre4276t5$', '$post4276t5$'),
           # 20261220200000 (BACKLOG-4276 team connect): pre-check (20261220190000 in the ledger, the eight replaced bodies, seven
           # dependencies, objects absent), the backfill (rows only), post-check
           '20261220200000': ('$pre4276tc$', '$backfill4276tc$', '$post4276tc$'),
           # 20261221100000 (BACKLOG-4275 PR-1, files gate): pre-check (20261220190000 in the ledger, the four message
           # functions at their pinned bodies, no object of the migration present), post-check
           '20261221100000': ('$pre4275f1$', '$post4275f1$'),
           # 20261221110000 (BACKLOG-4275 PR-2a, file writes): pre-check (20261221100000 in the ledger, the five functions at
           # their pinned bodies, the trigger at its 20261221100000 definition, no removed file row holding a name, type,
           # size, blob or text, no object of the migration present), post-check
           '20261221110000': ('$pre4275f2$', '$post4275f2$'),
           # 20261221115000 (BACKLOG-4275 PR-2b, attachments off): pre-check (20261221110000 in the ledger, no later version
           # of the item, the five functions at their pinned bodies, the storage INSERT policy as in 20261112190000, no object
           # of the migration present), post-check
           '20261221115000': ('$pre4275f3$', '$post4275f3$'),
           # 20261229110000 (BACKLOG-4276 q27): pre-check (20261220180000 in the ledger, the getter at 20261220180000's body,
           # the setter and two dependencies at their pinned bodies), post-check
           '20261229110000': ('$pre4276t6$', '$post4276t6$'),
           # 20261231100000 (BACKLOG-4295 PR-1): pre-check (ledger, the four web_ wrappers absent, ten dependencies at their
           # pinned bodies), post-check
           '20261231100000': ('$pre4295w1$', '$post4295w1$'),
           # 20270101100000 (BACKLOG-4297 P1): pre-check (ledger row and the new objects absent, _mcp_impersonating at its
           # pinned body), post-check
           '20270101100000': ('$pre4297p1$', '$post4297p1$'),
           # 20261230100000 (BACKLOG-4293 P1): pre-check, post-check; 20261230110000 (P2): the same; 20270102100000 (P2b): the same
           '20261230100000': ('$pre4293p1$', '$post4293p1$'), '20261230110000': ('$pre4293p2$', '$post4293p2$'),
           '20270102100000': ('$pre4293p2b$', '$post4293p2b$'),
           # 20270103100000 (BACKLOG-4275 quota trim): pre-check (20261221115000 in the ledger, no version from this one on, the
           # claim and the four functions the new ones call at their pinned bodies, objects absent), post-check
           '20270103100000': ('$pre4275trim$', '$post4275trim$'),
           # 20270105100000 (BACKLOG-4297 phase 2): pre-check (20270101100000 in the ledger, no later version, no brokerage off,
           # the six replaced bodies and four helpers at their pinned bodies, the new objects absent), post-check
           '20270105100000': ('$pre4297p2$', '$post4297p2$'),
           # 20270106100000 (BACKLOG-4294 phase 1): pre-check (no version from this one on, the three replaced bodies, objects and
           # job absent), the purge job, post-check
           '20270106100000': ('$pre4294$', '$cron4294$', '$post4294$'),
           # 20270108100000 (BACKLOG-4294 phase 2): pre-check (20270102100000 in the ledger, no version from this one on, the three
           # replaced bodies, no erase run that scrubbed rows), post-check
           '20270108100000': ('$pre4294p2$', '$post4294p2$'),
           # 20270109100000 (BACKLOG-4297 switch notices, :27-50 and :294-332): pre-check (20270101100000 and 20270105100000 in the
           # ledger, no version from this one on, the columns it reads, three pinned bodies, none of its objects), post-check
           '20270109100000': ('$pre4297n$', '$post4297n$'),
           # 20270110100000 (BACKLOG-4305 disconnect everyone, :35-66 and :440-488): pre-check (20270105100000 and 20270109100000 in the
           # ledger, no version from this one on, the columns it reads, five pinned bodies, the log's nine events, none of its
           # objects), post-check
           '20270110100000': ('$pre4305$', '$post4305$'),
           # 20270111100000 (BACKLOG-4306 a member who left): pre-check (20270110100000 in the ledger, no version from this one on, the columns
           # and rules it relies on, two pinned bodies, none of its objects), the job, post-check
           '20270111100000': ('$pre4306$', '$cron4306$', '$post4306$')}
# data values a migration sets and its post-check pins (one row of a settings table; no personal data): version -> [(name, value)]
DATA_SET = {'20261123150000': [('mcp_settings.notice_version', '2')],
            # BACKLOG-4266: the notice row the exchange must write passes the notice table's provider CHECK for every
            # provider a connection can have; 'equal' when both tables' provider CHECK definitions are the same text
            '20261123170000': [('provider CHECK of ai_app_connect_notices = mcp_connections', 'equal')],
            # BACKLOG-4271 S3-A: the turn-off thresholds hold the measured values (backlog-4271-s3a/gen.py THRESHOLD_BYTES,
            # THRESHOLD_ROWS); read from the catalogue only (the constant in each function's body)
            '20261209100000': [('turn-off byte threshold set', 'true'), ('turn-off row threshold set', 'true')],
            # BACKLOG-4284 PR-5: approval page version 3 (the template tools' consent gate)
            '20261217120000': [('mcp_settings.notice_version', '3')],
            # BACKLOG-4276 PR-3: approval page version 4, the team wording (claims 007dc7dc, 3b820590)
            '20261220170000': [('mcp_settings.notice_version', '4')],
            # BACKLOG-4276 T1: the plan key ai_team_tools exists, default 'false', with no plan row (off everywhere)
            '20261220150000': [('feature ai_team_tools default and plan rows', 'false/false')],
            # BACKLOG-4297 phase 2: the plan key ai_connections_switch exists: off by default, from tier team. Which plans
            # include it is a setting: no plan row is read
            '20270105100000': [('feature ai_connections_switch default and tier', 'false/team')],
            # BACKLOG-4294 phase 2: the message readers run as mcp_reader; row security binds that role (20261112170000:32, the
            # kit's C_reader_bound) and it may not create in public (the kit's post-check); cloud_deals has row security on
            '20270108100000': [('role mcp_reader', 'skips row security false, superuser false, creates in public false'),
                               ('row level security on cloud_deals', 'true')],
            # BACKLOG-4305: an event written without a kind is one of 'everyone' (20270110100000:72)
            '20270110100000': [('default of org_ai_disconnect_events.kind', "'everyone'::text")],
            # BACKLOG-4306: the two triggers of organization_members with their conditions, as the migration's own post-check requires them
            # word for word (read out of its text below), and the one that must run last after a change
            '20270111100000': [('last after trigger of organization_members', 'zz_end_ai_apps_of_deactivated_member')]}
_MIG4306 = rd('supabase/migrations/20270111100000_backlog_4306_member_left_ends_ai_apps.sql')
TRIGGER_DEFS = {m.group(1): m.group(2).replace("''", "'") for m in re.finditer(
    r"^    \('the trigger (\w+)', \(SELECT replace\(pg_catalog\.pg_get_triggerdef\(t\.oid\), 'public\.', ''\) FROM .* = '(CREATE TRIGGER (?:[^']|'')*)'\),$", _MIG4306, re.M)}
assert C(TRIGGER_DEFS) == ['end_ai_apps_of_removed_member', 'zz_end_ai_apps_of_deactivated_member'], TRIGGER_DEFS
DATA_SET['20270111100000'] += [(f'definition of trigger {n}', d) for n, d in TRIGGER_DEFS.items()]
_PROVIDER_CHECK = lambda t: (f"(SELECT string_agg(pg_catalog.pg_get_constraintdef(k.oid)::text, ' & ' ORDER BY pg_catalog.pg_get_constraintdef(k.oid)::text) "
                             f"FROM pg_catalog.pg_constraint k WHERE k.conrelid = 'public.{t}'::regclass AND k.contype = 'c' "
                             f"AND k.conkey = ARRAY[(SELECT a.attnum FROM pg_catalog.pg_attribute a WHERE a.attrelid = k.conrelid AND a.attname = 'provider')]::smallint[])")
DATA_EXPR = {'mcp_settings.notice_version': '(SELECT s.notice_version::text FROM public.mcp_settings s WHERE s.id)',
             'feature ai_team_tools default and plan rows': ("(SELECT f.default_value || '/' || (EXISTS (SELECT 1 FROM public.plan_features pf "
                                                            "WHERE pf.feature_id = f.id))::text FROM public.feature_definitions f WHERE f.key = 'ai_team_tools')"),
             'feature ai_connections_switch default and tier': ("coalesce((SELECT f.default_value || '/' || f.min_tier FROM public.feature_definitions f "
                                                                "WHERE f.key = 'ai_connections_switch'), '(no such feature, or no tier)')"),
             'role mcp_reader': ("coalesce((SELECT 'skips row security ' || r.rolbypassrls::text || ', superuser ' || r.rolsuper::text || ', creates in public ' "
                                 "|| has_schema_privilege(r.oid, 'public', 'CREATE')::text FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader'), '(no such role)')"),
             'default of org_ai_disconnect_events.kind': ("coalesce((SELECT pg_catalog.pg_get_expr(d.adbin, d.adrelid) FROM pg_catalog.pg_attrdef d JOIN pg_catalog.pg_attribute a "
                                                          "ON a.attrelid = d.adrelid AND a.attnum = d.adnum WHERE d.adrelid = pg_catalog.to_regclass('public.org_ai_disconnect_events') "
                                                          "AND a.attname = 'kind'), '(none)')"),
             # tgtype: 2 before, 64 instead of; triggers of one kind run in the byte order of their names
             'last after trigger of organization_members': ("coalesce((SELECT t.tgname::text FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('public.organization_members') "
                                                            "AND NOT t.tgisinternal AND t.tgtype::int & 66 = 0 ORDER BY t.tgname::text COLLATE \"C\" DESC LIMIT 1), '(none)')"),
             **{f'definition of trigger {n}': (f"coalesce((SELECT replace(pg_catalog.pg_get_triggerdef(t.oid), 'public.', '') FROM pg_catalog.pg_trigger t WHERE t.tgrelid = "
                                               f"pg_catalog.to_regclass('public.organization_members') AND t.tgname = '{n}' AND NOT t.tgisinternal), '(absent)')") for n in TRIGGER_DEFS},
             'row level security on cloud_deals': "(SELECT c.relrowsecurity::text FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('public.cloud_deals'))",
             'turn-off byte threshold set': ("(SELECT (strpos(p.prosrc, 'SELECT 204864000::bigint') > 0)::text FROM pg_catalog.pg_proc p "
                                             "WHERE p.oid = pg_catalog.to_regprocedure('public._cloud_off_inline_max_bytes()'))"),
             'turn-off row threshold set': ("(SELECT (strpos(p.prosrc, 'SELECT 48685::bigint') > 0)::text FROM pg_catalog.pg_proc p "
                                            "WHERE p.oid = pg_catalog.to_regprocedure('public._cloud_off_inline_max_rows()'))"),
             'provider CHECK of ai_app_connect_notices = mcp_connections':
                 f"(SELECT CASE WHEN x.a IS NOT NULL AND x.a = x.b THEN 'equal' ELSE coalesce(x.a, '(none)') || ' <> ' || coalesce(x.b, '(none)') END "
                 f"FROM (SELECT {_PROVIDER_CHECK('ai_app_connect_notices')} AS a, {_PROVIDER_CHECK('mcp_connections')} AS b) x)"}
# BACKLOG-4272 (20261203110000): the readers rely on cloud_deals_select_own (created before the lane, 20261112190000) as
# their policy layer; its command, roles, USING and WITH CHECK are MUST HOLD in the files of that version and later finals.
# USING as the dry-run database deparsed it: supabase/tests/backlog-4271-m2/model.py MEASURED_DEALS_POLICY (call
# 2026-12-04T01:27:08Z m-a-policy, sent md5 e0873a37d12476eb51d40cfc198ee939); command and roles are read from the
# pre-lane CREATE POLICY below (asserted), and M2's own post-check requires the same four values.
PRE_LANE_POLICY_PINS = {'20261203110000': {'cloud_deals.cloud_deals_select_own': {
    'value': 'select to authenticated permissive', 'qual': '(owner_user_id = ( SELECT auth.uid() AS uid))', 'with_check': None,
    'source_file': '20261112190000_backlog_4236_cloud_autosave_schema.sql'}}}
# Tables a migration does not change but whose policies its own post-check requires (M2's reader_policies): their
# relation pins (policies with USING and WITH CHECK, grants, RLS, triggers, columns) are repeated in that version's file.
RELIED_ON_TABLES = {'20261203110000': ['cloud_messages', 'cloud_message_links', 'cloud_message_files']}
DATA_SET['20261203110000'] = [
    # the policy list of cloud_deals: the pinned policy is the only one (M2's post-check: count 1)
    ('policies on cloud_deals', 'cloud_deals_select_own'),
    # the two retired tables: no API role holds a column privilege (table privileges are the pre-lane table pins)
    ('column privileges of anon, authenticated, service_role on cloud_deal_messages, cloud_deal_files', '(none)'),
    # no function in public names a retired table
    ('functions in public naming cloud_deal_messages or cloud_deal_files', '(none)')]
_RETIRED_COLPRIV = ' UNION ALL '.join(
    f"SELECT '{r} {t}' AS x WHERE pg_catalog.has_any_column_privilege('{r}', 'public.{t}', 'SELECT, INSERT, UPDATE, REFERENCES')"
    for t in ('cloud_deal_messages', 'cloud_deal_files') for r in ('anon', 'authenticated', 'service_role'))
DATA_EXPR.update({
    'policies on cloud_deals': "(SELECT coalesce(string_agg(y.polname::text, ',' ORDER BY y.polname::text COLLATE \"C\"), '') "
                               "FROM pg_catalog.pg_policy y WHERE y.polrelid = 'public.cloud_deals'::regclass)",
    'column privileges of anon, authenticated, service_role on cloud_deal_messages, cloud_deal_files':
        f"(SELECT coalesce(string_agg(z.x, ', ' ORDER BY z.x COLLATE \"C\"), '(none)') FROM ({_RETIRED_COLPRIV}) z)",
    'functions in public naming cloud_deal_messages or cloud_deal_files':
        "(SELECT coalesce(string_agg(p.oid::regprocedure::text, ', ' ORDER BY p.oid::regprocedure::text COLLATE \"C\"), '(none)') "
        "FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace "
        "AND (strpos(p.prosrc, 'cloud_deal_messages') > 0 OR strpos(p.prosrc, 'cloud_deal_files') > 0))"})
# BACKLOG-4275 PR-2b (20261221115000): the storage INSERT policy "Cloud deal files: owner uploads registered blob" is
# dropped and re-created with the upload helper as a fourth conjunct. Its WITH CHECK deparse text is NOT measured on
# production, so the fact is a pattern (as the migration's own post-check): 'helper' when the INSERT policy for
# authenticated holds the three earlier conjuncts and the helper call, else the text read.
STORAGE_POLICY_VERSIONS = ('20261221115000',)
_STO_WC = ("(SELECT p.with_check FROM pg_catalog.pg_policies p WHERE p.schemaname = 'storage' AND p.tablename = 'objects'"
           " AND p.policyname = 'Cloud deal files: owner uploads registered blob' AND p.cmd = 'INSERT' AND p.roles = ARRAY['authenticated']::name[])")
DATA_SET['20261221115000'] = [('storage policy Cloud deal files: owner uploads registered blob', 'helper')]
# strpos, not LIKE: '_' is a LIKE wildcard and the folder holds no backslash (no escapes)
DATA_EXPR['storage policy Cloud deal files: owner uploads registered blob'] = (
    "(SELECT CASE WHEN strpos(x.w, 'bucket_id = ''cloud-deal-files''') > 0 AND strpos(x.w, 'split_part(') > 0 AND strpos(x.w, 'cloud_autosave_entitled()') > 0 AND strpos(x.w, 'b.uploaded_at IS NULL') > 0 AND strpos(x.w, 'b.purge_requested_at IS NULL') > 0 AND strpos(x.w, '_cloud_files_upload_open(objects.name)') > 0"
    f" THEN 'helper' ELSE coalesce(x.w, '(none)') END FROM (SELECT {_STO_WC} AS w) x)")
# BACKLOG-4276: whether a plan includes ai_team_tools is a setting a person changes, not something a migration sets. The
# finals whose last version is FEATURE_TERM_FROM or later pin only what 20261220150000 set: the key exists and its
# default is 'false'. Every earlier file keeps the first term (its bytes ran on production).
FEATURE_TERM_FROM = '20261221100000'
FEATURE_TERM_OLD, FEATURE_TERM_NEW = 'feature ai_team_tools default and plan rows', 'feature ai_team_tools default'
FEATURE_TERM_WANT = 'false'
DATA_EXPR[FEATURE_TERM_NEW] = "coalesce((SELECT f.default_value FROM public.feature_definitions f WHERE f.key = 'ai_team_tools'), '(no such feature)')"
# BACKLOG-4293: functions the groups migrations (and 20270103100000, 20270105100000) rely on and no selected migration writes. Their own pre-
# and post-checks pin these bodies, so the files of those versions and the later finals do too. The md5 is that of the last migration that writes the function.
_ROWS_MULTI = 'broker_report_submissions_rows_multi(uuid,uuid,text[],uuid[],timestamp with time zone,timestamp with time zone,text,integer,integer)'
RELIED_BODIES = {'20261230100000': ('can_review_submission(uuid)', 'broker_report_scope(uuid,uuid)', 'org_report_scope(uuid)', _ROWS_MULTI),
                 '20261230110000': ('can_review_submission(uuid)', 'broker_report_scope(uuid,uuid)', 'org_report_scope(uuid)', _ROWS_MULTI),
                 '20270102100000': ('can_review_submission(uuid)',),
                 '20270103100000': ('_cloud_autosave_license(uuid)', '_override_effective(jsonb)'),
                 '20270105100000': ('_mcp_impersonating(uuid)', '_mcp_refuse(text)', '_org_feature_allowed(uuid,text)', 'member_status_is_deactivated(text)'),
                 '20270109100000': ('member_status_grants_access(text)',),
                 # _mcp_bump: the counter of the action's hourly limit; pinned nowhere before (only its variant _mcp_bump_n)
                 '20270110100000': ('_mcp_bump(text,interval,integer)', '_mcp_impersonating(uuid)', 'member_status_grants_access(text)'),
                 # _activity_actor: who is written down as the one who did it
                 '20270111100000': ('member_status_is_deactivated(text)', '_activity_actor()')}
KIT_POSTCHECKS = {'20261230100000': 'supabase/tests/backlog-4293/postcheck-20261230100000.sql',
                  '20261230110000': 'supabase/tests/backlog-4293/postcheck-20261230110000.sql',
                  '20270102100000': 'supabase/tests/backlog-4293-p2b/postcheck-20270102100000.sql',
                  '20270103100000': 'supabase/tests/backlog-4275-trim/postcheck-20270103100000.sql',
                  '20270105100000': 'supabase/tests/backlog-4297-p2/postcheck-20270105100000.sql',
                  '20270106100000': 'supabase/tests/backlog-4294/postcheck-20270106100000.sql',
                  '20270108100000': 'supabase/tests/backlog-4294-p2/postcheck-20270108100000.sql',
                  '20270109100000': 'supabase/tests/backlog-4297-notices/postcheck-20270109100000.sql',
                  '20270110100000': 'supabase/tests/backlog-4305/postcheck-20270110100000.sql',
                  '20270111100000': 'supabase/tests/backlog-4306/postcheck-20270111100000.sql'}


def last_body(name, upto):
    """(version, md5) of the last CREATE FUNCTION public.<name> in any migration up to a version"""
    last = None
    for f in sorted(x for x in os.listdir(MIGDIR) if x.endswith('.sql') and x[:14] <= upto):
        text = open(os.path.join(MIGDIR, f), encoding='utf-8').read()
        if not re.search(r'FUNCTION\s+public\.' + name + r'\s*\(', text):
            continue
        for raw, code, spans in split(text):
            if re.match(r'\s*CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+public\.' + name + r'\s*\(', code, re.I):
                last = (f[:14], md5(raw[spans[0][0]:spans[0][1]]))
    assert last, ('no migration writes', name)
    return last


for _v, _sigs in RELIED_BODIES.items():
    for _sig in _sigs:
        _name, _dn = _sig.split('(')[0], f'body md5 of {_sig}'
        _w = last_body(_name, _v)
        assert last_body(_name, VERSIONS[-1]) == _w, ('a function a file relies on is written again later: pin it at that version too', _v, _sig)
        assert re.search(f"'(pinned {_name}|{_name} unchanged|{re.escape('public.' + _sig)} unchanged)'", rd(KIT_POSTCHECKS[_v])) and lit(_w[1]) in rd(KIT_POSTCHECKS[_v]), ("the kit's own post-check pins another body", _v, _sig)
        DATA_SET.setdefault(_v, []).append((_dn, _w[1]))
        DATA_EXPR[_dn] = f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit('public.' + _sig)}))"
# the two tables of the policies 20261230110000 alters: every policy by name (a second one could open the table), and RLS on
ALTERED_POLICY_TABLES = ('submission_attempts', 'transaction_submissions')
for _t in ALTERED_POLICY_TABLES:
    DATA_SET['20261230110000'].append((f'policies on {_t}', ','.join(C(pre_lane_policies(_t)))))
    DATA_EXPR[f'policies on {_t}'] = DATA_EXPR['policies on cloud_deals'].replace('public.cloud_deals', f'public.{_t}')
    DATA_SET['20261230110000'].append((f'row level security on {_t}', 'true'))
    DATA_EXPR[f'row level security on {_t}'] = f"(SELECT c.relrowsecurity::text FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('public.{_t}'))"
# the term of the readers' role is what the migrations and the kit say: the only statements on the role are its CREATE and the
# ALTER that binds it to row security, and the kit's post-check holds that it may not create in public
_role = [ws(x) for f in sorted(os.listdir(MIGDIR)) if f.endswith('.sql')
         for x in re.findall(r'\b(?:CREATE|ALTER) ROLE mcp_reader\b[^;]*;', re.sub(r'--[^\n]*', '', open(os.path.join(MIGDIR, f), encoding='utf-8').read()))]
assert _role == ['CREATE ROLE mcp_reader NOLOGIN;', 'ALTER ROLE mcp_reader NOLOGIN NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION INHERIT;'] \
    and "('mcp_reader cannot create in schema public', NOT has_schema_privilege('mcp_reader', 'public', 'CREATE'))" in rd(KIT_POSTCHECKS['20270108100000']) \
    and dict(DATA_SET['20270108100000'])['role mcp_reader'] == 'skips row security false, superuser false, creates in public false', ('the role term', _role)
assert re.search(r"CREATE TABLE public\.org_ai_disconnect_events \([^;]*?\n  kind +text NOT NULL DEFAULT 'everyone',\n", rd('supabase/migrations/20270110100000_backlog_4305_disconnect_org_ai_apps.sql')), 'the default of kind'
# the term of the plan key is what the migration inserts (its row: key, name, description, category, type, default, tier, ...)
_m = re.search(r"\nVALUES \('ai_connections_switch', '(?:[^']|'')*', '(?:[^']|'')*', '\w+', 'boolean', '(\w+)', '(\w+)', \d+, (?:true|false)\)\n",
               rd('supabase/migrations/20270105100000_backlog_4297_ai_connections_enforce.sql'))
assert _m and f'{_m.group(1)}/{_m.group(2)}' == dict(DATA_SET['20270105100000'])['feature ai_connections_switch default and tier'], \
    ('the plan key of the migration is not the one the post-checks pin', _m and _m.groups())
per = {}          # version -> what the migration touched
default_dep = {}  # assertion id -> why it rests on a default or on state from before the lane
stmt_kinds = {}


TRG_EVENT_ORDER = ('insert', 'delete', 'update', 'truncate')  # the order pg_trigger's tgtype bits are read back in


def parse_trigger(s):
    """('create', name, table, value) for CREATE [OR REPLACE] TRIGGER, ('drop', name, table) for DROP TRIGGER [IF EXISTS],
    None otherwise. value = '{table} {timing} {events} {level} {fn}() enabled'; the create tuple ends with the WHEN
    condition's presence ('present' / 'none'), pinned separately (trigger when). A single event without columns is its
    lower-case word (as before the write work); several events are joined by ' or ' in source order, ' of col1, col2'
    after an UPDATE that names columns. The WHEN condition is not part of the value (no pin carried it before)."""
    m = re.match(r'CREATE (?:OR REPLACE )?TRIGGER (\w+) (BEFORE|AFTER) (.+?) ON public\.(\w+) FOR EACH (ROW|STATEMENT)'
                 r'(?: WHEN \((.*)\))? EXECUTE FUNCTION public\.(\w+)\(\)$', s, re.I)
    if m:
        name, timing, events, t, level, _cond, fn = m.groups()
        parts = []
        for e in re.split(r'\s+OR\s+(?=INSERT\b|UPDATE\b|DELETE\b|TRUNCATE\b)', events, flags=re.I):
            mu = re.fullmatch(r'(INSERT|UPDATE|DELETE|TRUNCATE)(?: OF (.+))?', e.strip(), re.I)
            assert mu, ('trigger event', name, e)
            ev, cols = mu.group(1).lower(), [c.strip() for c in (mu.group(2) or '').split(',') if c.strip()]
            assert not cols or ev == 'update', ('columns on a non-UPDATE event', name, e)
            parts.append(ev + (' of ' + ', '.join(cols) if cols else ''))
        evs = [x.split(' ')[0] for x in parts]
        assert len(set(evs)) == len(evs), ('trigger event twice', name, events)
        # the post-check reads the events back from tgtype in TRG_EVENT_ORDER: a pin in another order could never hold
        assert evs == sorted(evs, key=TRG_EVENT_ORDER.index), ('trigger events not in catalogue order', name, events)
        return ('create', name, t, f"{t} {timing.lower()} {' or '.join(parts)} {level.lower()} {fn}() enabled",
                'present' if _cond else 'none')
    m = re.match(r'DROP TRIGGER (?:IF EXISTS )?(\w+) ON public\.(\w+)$', s, re.I)
    if m:
        return ('drop', m.group(1), m.group(2))
    return None


def trg_apply(trg, tr, whens=None):
    """Apply one parse_trigger() result to a name -> value map (and name -> WHEN presence). Trigger names are the key:
    one name on two tables would make two triggers one pin, so it stops the generator."""
    whens = {} if whens is None else whens
    name, t = tr[1], tr[2]
    assert name not in trg or trg[name].split(' ')[0] == t, ('trigger name on two tables', name, trg[name].split(' ')[0], t)
    if tr[0] == 'create':
        trg[name], whens[name] = tr[3], tr[4]
    else:
        trg.pop(name, None)
        whens.pop(name, None)
    return name, t


def reads_every_event(value):
    """A trigger value with several events or UPDATE OF columns: its post-check reads every event back (EVENTS_FULL)."""
    return ' or ' in value or ' of ' in value


def single_reader_reads(value):
    """EVENTS_SINGLE knows one event word, 'update'; any other event needs EVENTS_FULL (20270109100000's insert trigger was the
    first pinned with one other event: its file's first run on a database was red for the reading, not for the trigger)."""
    return re.match(r'\w+ (?:before|after) update (?:row|statement) ', value) is not None


def older_table_triggers(t, last, files=None):
    """{name: timing} of the triggers of a table after migration `last`: every top-level CREATE and DROP TRIGGER on it, in version order"""
    out = {}
    for f in sorted(x for x in os.listdir(MIGDIR) if x.endswith('.sql') and x[:14] <= last) if files is None else files:
        for _, code, _ in split(files[f] if files else open(os.path.join(MIGDIR, f), encoding='utf-8').read()):
            st = ws(code.rstrip().rstrip(';'))
            m = re.match(r'CREATE (?:OR REPLACE )?(?:CONSTRAINT )?TRIGGER "?(\w+)"? (BEFORE|AFTER) .+? ON (?:public\.)?"?(\w+)"?(?= )', st, re.I)
            if m and m.group(3) == t:
                out[m.group(1)] = m.group(2).lower()
            m = re.match(r'DROP TRIGGER (?:IF EXISTS )?"?(\w+)"? ON (?:public\.)?"?(\w+)"?', st, re.I)
            if m and m.group(2) == t:
                out.pop(m.group(1), None)
            assert not re.match(r'(ALTER|DROP) TABLE (IF EXISTS )?(ONLY )?(public\.)?"?' + t + r'"?( CASCADE$|$| .*(RENAME TO|TRIGGER))|ALTER TRIGGER \w+ ON (public\.)?' + t, st, re.I), \
                ('a change of the table or its triggers the replay does not model', t, f, st[:90])
    return out


def older_trigger_list(t, last, counted=None, files=None):
    counted = TRIGGERS_COUNTED if counted is None else counted
    assert t in counted, ('a migration before the lane creates a trigger on', t, 'count its triggers on both hosted databases and add it to TRIGGERS_COUNTED')
    n, at = counted[t]
    got = len(older_table_triggers(t, at, files))
    assert got == n, ('the replay does not give the counted number of triggers', t, got, n)
    return ','.join(C(older_table_triggers(t, last, files)))


def full_trigger_facts(trg, whens, names, last=''):
    """For a file that pins a trigger read with every event: the full list of trigger names on each table of a pinned
    trigger (a second trigger on the table turns it red), and per pinned trigger whether it has a WHEN condition. These
    are separate from the trigger value, so the files that read single events keep their bytes."""
    out = {}
    if not any(reads_every_event(trg.get(n, '')) for n in names) and not (names and last >= TRIGGER_LIST_FROM):
        return out
    for t in sorted({trg[n].split(' ')[0] for n in names if n in trg}):
        own = C(n for n, v in trg.items() if v.split(' ')[0] == t)
        out[f'trigger list {t}'] = ('trigger list', older_trigger_list(t, last) if t in PRE_LANE_TRIGGER_TABLES else ','.join(own))
        assert set(own) <= set(out[f'trigger list {t}'][1].split(',')), ('a pinned trigger is not in the list of its table', t, own)
    for n in names:
        out[f'trigger when {n}'] = ('trigger when', whens.get(n, '(absent)'))
    return out


def named_in_grants(t):
    """whether any migration grants or revokes something on this table by its name"""
    pat = re.compile(r'^(GRANT|REVOKE) .*\bON (TABLE )?[^;]*\b' + re.escape(t) + r'\b[^;]* (TO|FROM) ', re.I)
    return [f for f in sorted(os.listdir(MIGDIR)) if f.endswith('.sql') and any(pat.match(ws(code)) for _, code, _ in split(open(os.path.join(MIGDIR, f), encoding='utf-8').read()))]


def default_grants_withheld(t, files=None):
    """RULE for a table older than the lane that no migration grants or revokes anything on by name (first: organization_members). Pinned is what the
    migrations say: what a REVOKE ... ON ALL TABLES IN SCHEMA public after its CREATE TABLE took from a role (returned here: {role: privileges}); and
    that PUBLIC and mcp_reader hold nothing of their own, because no migration grants on all tables or by default to them."""
    made, out = None, {}
    for f in PRE_LANE if files is None else files:
        for _, code, _ in split(files[f] if files else open(os.path.join(MIGDIR, f), encoding='utf-8').read()):
            st = ws(code.rstrip().rstrip(';'))
            if re.match(r'CREATE TABLE (IF NOT EXISTS )?(public\.)?' + re.escape(t) + r' ?\(', st, re.I):
                made, out = f, {}
            m = re.match(r'(GRANT|REVOKE) (.+?) ON ALL TABLES IN SCHEMA public (?:TO|FROM) (.+)$', st, re.I)
            assert not re.match(r'ALTER DEFAULT PRIVILEGES .*\bGRANT .* ON TABLES\b', st, re.I) and not (m and m.group(1).upper() == 'GRANT'), ('a grant on all tables is not modelled', f, st[:90])
            if m and made:
                for r_ in m.group(3).split(','):
                    out.setdefault(r_.strip(), set()).update(p.strip().upper() for p in m.group(2).split(','))
    assert made and out and set(out) <= {'PUBLIC', 'anon', 'authenticated', 'service_role'}, ('no migration creates the table, or none revokes anything from it', t, made, out)
    return {r_: C(p) for r_, p in out.items()}


def trigger_selftest(green_ok=False):
    """parse_trigger / trg_apply on the statement shapes the lane uses (as the splitter hands them over: one line)."""
    cases = []
    def case(label, fn, want):
        try:
            got = fn()
        except AssertionError as e:
            got = ('AssertionError', e.args[0][0] if e.args and isinstance(e.args[0], tuple) else str(e))
        except Exception as e:  # noqa: BLE001 - a case that raises reads as a failed case, not a crash
            got = (type(e).__name__, str(e))
        cases.append((label, got == want, got, want))
    # 20261123150000: OR REPLACE, one event, a WHEN condition (not part of the value)
    case('single event, OR REPLACE, WHEN', lambda: parse_trigger(
        'CREATE OR REPLACE TRIGGER mcp_settings_notice_change_expires_requests AFTER UPDATE ON public.mcp_settings FOR EACH ROW '
        'WHEN (OLD.notice_version IS DISTINCT FROM NEW.notice_version) EXECUTE FUNCTION public._mcp_notice_change_expires_requests()'),
        ('create', 'mcp_settings_notice_change_expires_requests', 'mcp_settings',
         'mcp_settings after update row _mcp_notice_change_expires_requests() enabled', 'present'))
    # 20261119100000: several events, UPDATE OF columns
    case('several events, UPDATE OF columns', lambda: parse_trigger(
        'CREATE TRIGGER cloud_deal_checklist_items_part_app BEFORE INSERT OR UPDATE OF done_rev, done_by, note_rev, note_by '
        'ON public.cloud_deal_checklist_items FOR EACH ROW EXECUTE FUNCTION public._cloud_todo_part_app()'),
        ('create', 'cloud_deal_checklist_items_part_app', 'cloud_deal_checklist_items',
         'cloud_deal_checklist_items before insert or update of done_rev, done_by, note_rev, note_by row _cloud_todo_part_app() enabled',
         'none'))
    case('statement level', lambda: parse_trigger('CREATE TRIGGER t1 AFTER DELETE ON public.x FOR EACH STATEMENT EXECUTE FUNCTION public.f()'),
         ('create', 't1', 'x', 'x after delete statement f() enabled', 'none'))
    case('DROP TRIGGER IF EXISTS', lambda: parse_trigger('DROP TRIGGER IF EXISTS cloud_deal_checklist_items_part_app ON public.cloud_deal_checklist_items'),
         ('drop', 'cloud_deal_checklist_items_part_app', 'cloud_deal_checklist_items'))
    case('DROP TRIGGER', lambda: parse_trigger('DROP TRIGGER t1 ON public.x'), ('drop', 't1', 'x'))
    case('not a trigger statement', lambda: parse_trigger('CREATE TABLE public.x (a int)'), None)
    case('events out of catalogue order', lambda: parse_trigger(
        'CREATE TRIGGER t2 BEFORE UPDATE OR INSERT ON public.x FOR EACH ROW EXECUTE FUNCTION public.f()'),
        ('AssertionError', 'trigger events not in catalogue order'))
    case('columns on INSERT', lambda: parse_trigger('CREATE TRIGGER t3 BEFORE INSERT OF a ON public.x FOR EACH ROW EXECUTE FUNCTION public.f()'),
         ('AssertionError', 'columns on a non-UPDATE event'))
    def two_tables():
        trg = {}
        trg_apply(trg, parse_trigger('CREATE TRIGGER same_name AFTER UPDATE ON public.x FOR EACH ROW EXECUTE FUNCTION public.f()'))
        trg_apply(trg, parse_trigger('CREATE TRIGGER same_name AFTER UPDATE ON public.y FOR EACH ROW EXECUTE FUNCTION public.f()'))
        return trg
    case('one name on two tables', two_tables, ('AssertionError', 'trigger name on two tables'))
    def drop_other_table():
        trg = {}
        trg_apply(trg, parse_trigger('CREATE TRIGGER same_name AFTER UPDATE ON public.x FOR EACH ROW EXECUTE FUNCTION public.f()'))
        trg_apply(trg, parse_trigger('DROP TRIGGER IF EXISTS same_name ON public.y'))
        return trg
    case('drop of the name on another table', drop_other_table, ('AssertionError', 'trigger name on two tables'))
    def replace_same_table():
        trg = {}
        trg_apply(trg, parse_trigger('CREATE TRIGGER n AFTER UPDATE ON public.x FOR EACH ROW EXECUTE FUNCTION public.f()'))
        trg_apply(trg, parse_trigger('CREATE OR REPLACE TRIGGER n BEFORE UPDATE ON public.x FOR EACH ROW EXECUTE FUNCTION public.f()'))
        return trg
    case('OR REPLACE on the same table', replace_same_table, {'n': 'x before update row f() enabled'})
    # the trigger list and WHEN pins of a file that reads every event (F1)
    part_app = ('CREATE TRIGGER part_app BEFORE INSERT OR UPDATE OF a, b ON public.items FOR EACH ROW '
                'EXECUTE FUNCTION public.f()')
    def full_facts(extra=(), names=('part_app',)):
        trg, whens = {}, {}
        for st in (part_app,) + tuple(extra):
            trg_apply(trg, parse_trigger(st), whens)
        return full_trigger_facts(trg, whens, list(names))
    case('trigger list and WHEN pinned for an every-event file', full_facts,
         {'trigger list items': ('trigger list', 'part_app'), 'trigger when part_app': ('trigger when', 'none')})
    # a second trigger on the table (harness-11a break_second_trigger) changes the list; with --control-green-ok the
    # case expects the list unchanged, so the selftest must FAIL (its own control)
    case('a second trigger on the table is in the list', lambda: full_facts(
        ['CREATE TRIGGER x11a_extra BEFORE UPDATE ON public.items FOR EACH ROW EXECUTE FUNCTION public.f()'])['trigger list items'],
         ('trigger list', 'part_app' if green_ok else 'part_app,x11a_extra'))
    case('a WHEN condition reads present', lambda: full_facts(
        ['CREATE OR REPLACE TRIGGER part_app BEFORE INSERT OR UPDATE OF a, b ON public.items FOR EACH ROW WHEN (NEW.a IS NOT NULL) '
         'EXECUTE FUNCTION public.f()'])['trigger when part_app'], ('trigger when', 'present'))
    case('a single-event file gets neither pin', lambda: full_trigger_facts(
        {'n': 'x after update row f() enabled'}, {'n': 'present'}, ['n']), {})
    # a trigger on a table older than the lane (20270111100000)
    old = {'20250101000000_a.sql': 'CREATE TABLE public.m (id int);\nCREATE TRIGGER t_a BEFORE UPDATE ON public.m FOR EACH ROW EXECUTE FUNCTION public.f();\n'
                                   'CREATE TRIGGER "t_b" AFTER INSERT OR UPDATE OF x, y ON m FOR EACH ROW EXECUTE FUNCTION f();\nCREATE TRIGGER t_c AFTER DELETE ON public.other FOR EACH ROW EXECUTE FUNCTION public.f();',
           '20250102000000_b.sql': 'DROP TRIGGER IF EXISTS t_a ON public.m;\nCREATE TRIGGER z_d AFTER DELETE ON public.m FOR EACH ROW EXECUTE FUNCTION public.f();'}
    case('older table: the replay follows CREATE and DROP and leaves other tables out', lambda: older_table_triggers('m', '', old), {'t_b': 'after', 'z_d': 'after'})
    case('older table: the list, when the count is right', lambda: older_trigger_list('m', '', {'m': (2, '')}, old), 't_b,z_d')
    case('older table: a wrong count stops', lambda: older_trigger_list('m', '', {'m': (3, '')}, old), ('AssertionError', 'the replay does not give the counted number of triggers'))
    case('older table: a table nobody counted stops', lambda: older_trigger_list('m', '', {}, old), ('AssertionError', 'a migration before the lane creates a trigger on'))
    case('older table: a switched-off trigger stops', lambda: older_table_triggers('m', '', {'20250103000000_c.sql': 'ALTER TABLE public.m DISABLE TRIGGER t_b;'}),
         ('AssertionError', 'a change of the table or its triggers the replay does not model'))
    case('a single-event trigger gets the list and WHEN pins from TRIGGER_LIST_FROM on', lambda: full_trigger_facts(
        {'e': 'items after delete row f() enabled'}, {'e': 'present'}, ['e'], TRIGGER_LIST_FROM), {'trigger list items': ('trigger list', 'e'), 'trigger when e': ('trigger when', 'present')})
    # the grants of a table no migration grants anything on by name
    made, off = 'CREATE TABLE IF NOT EXISTS m (id int);', 'REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public FROM anon, authenticated;'
    case('default grants: what was taken after the table was made', lambda: default_grants_withheld('m', {'1': made, '2': off}), {'anon': ['TRUNCATE'], 'authenticated': ['TRUNCATE']})
    case('default grants: a REVOKE before the table was made does not count', lambda: default_grants_withheld('m', {'1': off, '2': made}), ('AssertionError', 'no migration creates the table, or none revokes anything from it'))
    case('default grants: a GRANT on all tables stops', lambda: default_grants_withheld('m', {'1': made, '2': 'GRANT SELECT ON ALL TABLES IN SCHEMA public TO anon;'}), ('AssertionError', 'a grant on all tables is not modelled'))
    case('a dropped pinned trigger reads absent', lambda: full_facts(
        ['DROP TRIGGER part_app ON public.items', part_app.replace('part_app', 'other')], names=('part_app', 'other'))['trigger when part_app'],
         ('trigger when', '(absent)'))
    # BACKLOG-4271 (20261203100000): the statement kinds the layout migration adds, as the splitter hands them over
    case('table-level CHECK in CREATE TABLE', lambda: table_constraint('x', "CONSTRAINT x_ck CHECK (k <> 'text' OR tk IS NOT NULL)"),
         ('x_ck', 'c (k,tk) [text]', "(k <> 'text' OR tk IS NOT NULL)", ''))
    case('table-level CHECK with text after it', lambda: table_constraint('x', 'CONSTRAINT x_ck CHECK (a > 0) NOT VALID'),
         ('AssertionError', 'text after a CHECK constraint'))
    case('ADD COLUMN with a named CHECK', lambda: add_column('s', "ADD COLUMN IF NOT EXISTS sc text NOT NULL DEFAULT 'deal' "
                                                                  "CONSTRAINT s_sc_ck CHECK (sc IN ('deal', 'all'))"),
         ('sc', 'text not null', [('s_sc_ck', 'c (sc) [all,deal]', "(sc IN ('deal', 'all'))", '')]))
    case('ADD COLUMN with REFERENCES', lambda: add_column('s', 'ADD COLUMN b uuid REFERENCES public.y(id)'),
         ('AssertionError', 'column constraint not modelled'))
    case('ADD CONSTRAINT FOREIGN KEY ON DELETE SET NULL (column)', lambda: table_constraint(
        'f', 'CONSTRAINT f_blob_fk FOREIGN KEY (blob_id, owner_user_id) REFERENCES public.b(id, owner_user_id) ON DELETE SET NULL (blob_id)'),
         ('f_blob_fk', 'f (blob_id,owner_user_id) public.b(id,owner_user_id) on delete ' + ('c' if green_ok else 'n'), None, 'blob_id'))
    case('ADD CONSTRAINT FOREIGN KEY ON DELETE CASCADE', lambda: table_constraint(
        'm', 'CONSTRAINT m_owner_fk FOREIGN KEY (owner_user_id) REFERENCES auth.users(id) ON DELETE CASCADE'),
         ('m_owner_fk', 'f (owner_user_id) auth.users(id) on delete c', None, ''))
    case('delete columns on CASCADE', lambda: table_constraint('m', 'CONSTRAINT m_fk FOREIGN KEY (a) REFERENCES public.y(id) ON DELETE CASCADE (a)'),
         ('AssertionError', 'delete columns on'))
    def grants():
        privs = {r: {'ALL'} for r in ('anon', 'authenticated', 'service_role')}
        table_grant(privs, 'REVOKE', 'ALL', ['PUBLIC', 'anon', 'authenticated', 'service_role'])
        return table_grant(privs, 'GRANT', 'SELECT', ['mcp_reader'])
    case('table REVOKE ALL then GRANT SELECT', grants, {'mcp_reader': {'SELECT'}})
    case('table GRANT of two privileges', lambda: table_grant({}, 'GRANT', 'SELECT, TRUNCATE', ['authenticated']),
         {'authenticated': {'SELECT', 'TRUNCATE'}})
    case('column-level table GRANT', lambda: table_grant({}, 'GRANT', 'SELECT (subject)', ['authenticated']),
         ('AssertionError', 'table privilege list not modelled'))
    case('table GRANT ALL', lambda: table_grant({}, 'GRANT', 'ALL', ['mcp_reader']), ('AssertionError', 'GRANT ALL on a table not modelled'))
    case('ENABLE ROW LEVEL SECURITY', lambda: rls_enable({'x': {'rls': False}}, 'x'), {'rls': True})
    case('ENABLE ROW LEVEL SECURITY on a table the lane did not create', lambda: rls_enable({}, 'x'),
         ('AssertionError', 'RLS enabled on a table the lane did not create'))
    case('CREATE POLICY FOR SELECT TO one role', lambda: parse_policy(
        'CREATE POLICY m_select_own ON public.m FOR SELECT TO mcp_reader USING (owner_user_id = (SELECT auth.uid()))'),
         ('create', 'm', 'm_select_own', 'select to mcp_reader permissive', '(owner_user_id = (SELECT auth.uid()))', None))
    case('CREATE POLICY defaults', lambda: parse_policy('CREATE POLICY p ON public.m USING (true)'),
         ('create', 'm', 'p', 'all to public permissive', '(true)', None))
    case('DROP POLICY IF EXISTS', lambda: parse_policy('DROP POLICY IF EXISTS m_select_own ON public.m'), ('drop', 'm', 'm_select_own'))
    case('CREATE POLICY WITH CHECK', lambda: parse_policy('CREATE POLICY p ON public.m FOR INSERT TO a USING (true) WITH CHECK (true)'),
         ('create', 'm', 'p', 'insert to a permissive', '(true)', '(true)'))
    # BACKLOG-4293 (20261230110000): ALTER POLICY with USING and WITH CHECK; a named primary key; ON UPDATE
    case('ALTER POLICY USING WITH CHECK', lambda: parse_policy("ALTER POLICY p ON public.m USING (a = ')') WITH CHECK (b IN (1, 2))"),
         ('alter', 'm', 'p', "(a = ')')", '(b IN (1, 2))' if not green_ok else None))
    case('ALTER POLICY USING only', lambda: parse_policy('ALTER POLICY p ON public.m USING (true)'), ('alter', 'm', 'p', '(true)', None))
    case('ALTER POLICY with text after WITH CHECK', lambda: parse_policy('ALTER POLICY p ON public.m USING (true) WITH CHECK (true) x'),
         ('AssertionError', 'policy text after USING not modelled'))
    case('ALTER POLICY TO', lambda: parse_policy('ALTER POLICY p ON public.m TO b'), ('AssertionError', 'policy statement not modelled'))
    case('named PRIMARY KEY', lambda: table_constraint('x', 'CONSTRAINT x_pk PRIMARY KEY (a, b)'), ('x_pk', 'p (a,b)', None, ''))
    case('FOREIGN KEY ON UPDATE CASCADE', lambda: split_on_update('CONSTRAINT f FOREIGN KEY (a) REFERENCES public.y(id) ON DELETE CASCADE ON UPDATE CASCADE'),
         ('CONSTRAINT f FOREIGN KEY (a) REFERENCES public.y(id) ON DELETE CASCADE', 'c'))
    case('FOREIGN KEY without ON UPDATE', lambda: split_on_update('CONSTRAINT f FOREIGN KEY (a) REFERENCES public.y(id) ON DELETE CASCADE')[1], '')
    case('DO block on the list', lambda: do_tag('20261203100000', 'DO $fkt4271m1$ BEGIN END $fkt4271m1$', ' BEGIN END '), '$fkt4271m1$')
    case('DO block not on the list', lambda: do_tag('20261203100000', 'DO $x4271$ BEGIN END $x4271$', ' BEGIN END '),
         ('AssertionError', 'DO block not on the list'))
    # BACKLOG-4272 (20261203110000): the statement kinds the readers migration adds
    case('DO block of 20261203110000 on the list', lambda: do_tag('20261203110000', 'DO $post4271m2$ BEGIN END $post4271m2$', ' BEGIN END '), '$post4271m2$')
    def dnn(col='b', tbl='x', cols='a uuid not null, b uuid not null'):
        st = {'tables': {'x': {'columns': cols}}, 'cols': {}}
        drop_not_null(st, tbl, col)
        return st['tables']['x']['columns'], st['cols']
    case('ALTER COLUMN DROP NOT NULL', dnn, ('a uuid not null, b uuid' if not green_ok else 'a uuid not null, b uuid not null', {'x.b': 'uuid'}))
    case('DROP NOT NULL on a nullable column', lambda: dnn(cols='a uuid not null, b uuid'),
         ('AssertionError', 'DROP NOT NULL on a column that is not NOT NULL'))
    case('DROP NOT NULL on a table the lane did not create', lambda: dnn(tbl='y'), ('AssertionError', 'DROP NOT NULL on a table the lane did not create'))
    # BACKLOG-4271 X3 (20261220130000): SET NOT NULL on a column the lane added
    def snn(col='b', tbl='x', cols='a uuid not null, b timestamptz'):
        st = {'tables': {'x': {'columns': cols}}, 'cols': {}}
        set_not_null(st, tbl, col)
        return st['tables']['x']['columns'], st['cols']
    case('ALTER COLUMN SET NOT NULL', snn, ('a uuid not null, b timestamptz not null', {'x.b': 'timestamptz not null'}))
    case('SET NOT NULL on a column already NOT NULL', lambda: snn(cols='a uuid not null, b timestamptz not null'),
         ('AssertionError', 'SET NOT NULL on a column that is already NOT NULL'))
    case('SET NOT NULL on a table the lane did not create', lambda: snn(tbl='y'), ('AssertionError', 'SET NOT NULL on a table the lane did not create'))
    case('DO block of 20261220130000 on the list', lambda: do_tag('20261220130000', 'DO $pre4271x3$ BEGIN END $pre4271x3$', ' BEGIN END '), '$pre4271x3$')
    case('REVOKE SELECT on a pre-lane table from authenticated', lambda: pre_grant_after('SELECT', pre_revoke({}, 't', 'REVOKE', 'SELECT', ['authenticated'])['t']['authenticated']), '')
    case('REVOKE of one of two privileges', lambda: pre_grant_after('INSERT,SELECT', {'SELECT'}), 'INSERT')
    case('GRANT on a pre-lane table', lambda: pre_revoke({}, 't', 'GRANT', 'SELECT', ['authenticated']),
         ('AssertionError', 'GRANT on a table created before the lane not modelled'))
    case('REVOKE on a pre-lane table from another role', lambda: pre_revoke({}, 't', 'REVOKE', 'SELECT', ['mcp_reader']),
         ('AssertionError', 'revoke on a table created before the lane from'))
    # apply-order flag (B2-c2)
    case('lock_timeout first: SET LOCAL as the first statement', lambda: lock_timeout_first("-- c\nSET LOCAL lock_timeout = '3s';\nCREATE TABLE public.x (a int);\n"), True)
    case('lock_timeout only through set_config in a later block', lambda: lock_timeout_first(
        "CREATE TABLE public.x (a int);\nDO $b$ BEGIN PERFORM set_config('lock_timeout', '1000ms', true); END $b$;\n"), False)
    case('SET LOCAL lock_timeout after another statement', lambda: lock_timeout_first("SELECT 1;\nSET LOCAL lock_timeout = '3s';\n"), False)
    case('listed DO block that grants', lambda: do_tag('20261203100000', 'DO $conv4271m1$ ... $conv4271m1$', ' GRANT SELECT ON TABLE public.x TO anon; '),
         ('AssertionError', 'DO block with a catalogue effect'))
    # BACKLOG-4268 review: the function result model and its boundary
    case('RETURNS TABLE at the boundary', lambda: ret_model('TABLE (give_up_after interval, give_up_min_claims integer)', RESULT_FROM),
         ('record', 'TABLE(give_up_after interval, give_up_min_claims integer)'))
    # BACKLOG-4284: a one-column RETURNS TABLE stores prorettype = the column's type (keepr-test: _mcp_templates_visible
    # format_type uuid); the spellings are format_type's (keepr-test: integer, boolean), as the 'returns' row reads
    case('one-column RETURNS TABLE returns the column type',
         lambda: (ret_model('TABLE (template_id uuid)', RESULT_FROM), ret_model('TABLE (n int4)', RESULT_FROM),
                  ret_model('TABLE (ok bool)', RESULT_FROM)),
         (('uuid', 'TABLE(template_id uuid)'), ('integer', 'TABLE(n integer)'), ('boolean', 'TABLE(ok boolean)')))
    case('two-column RETURNS TABLE returns record', lambda: ret_model('TABLE (template_id uuid, n integer)', RESULT_FROM)[0], 'record')
    case('RETURNS TABLE before the boundary stops the generator', lambda: ret_model('TABLE (a integer)', '20261209110000'),
         ('AssertionError', 'a RETURNS TABLE or SETOF function before RESULT_FROM: its result is not read; move the boundary'))
    case('SETOF before the boundary stops the generator', lambda: ret_model('SETOF uuid', '20261207100000'),
         ('AssertionError', 'a RETURNS TABLE or SETOF function before RESULT_FROM: its result is not read; move the boundary'))
    case('an OUT column renamed reads a different result (the check is red)',
         lambda: ret_model('TABLE (give_up_after interval, give_up_claims integer)', RESULT_FROM)[1]
         == ret_model('TABLE (give_up_after interval, give_up_min_claims integer)', RESULT_FROM)[1], green_ok)
    case('a quoted OUT column name stops the generator', lambda: ret_model('TABLE ("Give" integer)', RESULT_FROM),
         ('AssertionError', 'an OUT column name pg_get_function_result would quote'))
    case('SETOF and a plain type', lambda: (ret_model('SETOF uuid', RESULT_FROM), ret_model('jsonb', '20261118100000')),
         (('uuid', 'SETOF uuid'), ('jsonb', 'jsonb')))
    # BACKLOG-4276: a function returning a composite type in public (public.mcp_gate) and the search_path-free reader
    case('a public composite type keeps its schema in the model', lambda: ret_model('public.mcp_gate', QUALIFIED_FROM),
         ('public.mcp_gate', 'public.mcp_gate'))
    case('format_type drops the schema when public is on the path (the defect)',
         lambda: (pg_format_type_model('public.mcp_gate', ['public']), pg_format_type_model('public.mcp_gate', [])), ('mcp_gate', 'public.mcp_gate'))
    case('the old reader would match the model with public on the path (the check is red)',
         lambda: pg_format_type_model('public.mcp_gate', ['public']) == ret_model('public.mcp_gate', QUALIFIED_FROM)[0], green_ok)
    case('qualify_readers swaps both readers and keeps nothing of the old ones',
         lambda: (lambda q: (RET_READER_NEW in q, FRES_READER_NEW in q, 'format_type(p.prorettype' in q, 'pg_get_function_result' in q))(
             qualify_readers('x ' + RET_READER_OLD + ' y\n' + FRES_READER_OLD)), (True, True, False, False))
    case('the type reader names only its own aliases (qt, qe, qn) and the oid it is given',
         lambda: sorted(set(re.findall(r'\b([a-z]+)\.(?:oid|typ[a-z]*|nspname)\b', qtype_sql('z.zz')))), ['qe', 'qn', 'qt'])
    # BACKLOG-4276 SR review fe0cc468 (S2): these read the reader's text, not a database. They fail when the array
    # handling is removed from the reader; whether the reader is right on every real type is measured on keepr-test.
    case('the type reader resolves an array type through its element type (text[] / public.x[])',
         lambda: "qe.oid = CASE WHEN qt.typcategory = 'A' AND qt.typelem <> 0 THEN qt.typelem ELSE qt.oid END" in _QTYPE, True)
    case('the type reader appends [] for an array of a type outside pg_catalog',
         lambda: "|| CASE WHEN qe.oid <> qt.oid THEN '[]' ELSE '' END" in _QTYPE, True)
    case('an array of a pg_catalog type goes through format_type on the array type itself (text[], bigint[])',
         lambda: "THEN pg_catalog.format_type(qt.oid, NULL)" in _QTYPE, True)
    case('qualify_readers needs the returns reader', lambda: qualify_readers('no reader here'),
         ('AssertionError', 'the returns reader is not in the checks exactly once'))
    case('the qualified reader has no unqualified catalog name or text concatenation of a name column',
         lambda: (re.findall(r'(?<![.\w])(pg_type|pg_namespace|pg_proc|format_type|quote_ident)\b', RET_READER_NEW + FRES_READER_NEW),
                  re.findall(r'(?:nspname|typname)(?!::text)\b', RET_READER_NEW + FRES_READER_NEW)), ([], []))
    bad = 0
    for label, ok, got, want in cases:
        bad += not ok
        print(('ok   ' if ok else 'FAIL ') + label + ('' if ok else f': got {got!r}, want {want!r}'))
    print('trigger selftest: OK' if not bad else f'trigger selftest: {bad} FAILED')
    return 1 if bad else 0


if __name__ == '__main__' and sys.argv[1:2] == ['selftest']:
    sys.exit(trigger_selftest(green_ok='--control-green-ok' in sys.argv[2:]))


def touch(v, kind, key):
    per[v][kind].append(key) if key not in per[v][kind] else None


for f in MIGS:
    v = f[:14]
    per[v] = {'file': f'supabase/migrations/{f}', 'file_md5': md5(rd(f'supabase/migrations/{f}')),
              'fn': [], 'dropped': [], 'tables': [], 'cols': [], 'cons': [], 'idx': [], 'cron': [], 'pretables': [], 'trg': [], 'data': [],
              'prepol': [], 'altpol': []}
    text = rd(f'supabase/migrations/{f}')
    role = 'postgres'
    stmts = split(text)
    n_create = len(re.findall(r'^\s*CREATE (?:OR REPLACE )?FUNCTION\b', '\n'.join(c for _, c, _ in stmts), re.M | re.I))
    seen_create = 0
    for raw, code, spans in stmts:
        s = ws(code.rstrip().rstrip(';'))
        head = ' '.join(s.split()[:3]).upper()
        if re.match(r'SET ROLE (\w+)$', s, re.I):
            role = re.match(r'SET ROLE (\w+)$', s, re.I).group(1)
            continue
        if re.match(r'RESET ROLE$', s, re.I):
            role = 'postgres'
            continue
        m = re.match(r'\s*CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+public\.(\w+)\s*\(', code, re.I)
        if m:
            seen_create += 1
            name = m.group(1)
            close = paren(code, m.end() - 1)
            types = arg_types(code[m.end():close])
            sig = sig_of(name, types)
            a, b = next(sp for sp in spans if sp[0] > close)
            header = ws(code[close + 1:a])
            body = raw[a:b]
            mr = re.match(r'RETURNS (.+?) LANGUAGE (\w+) (.*) AS \$\w*\$$', header, re.I)
            assert mr, (sig, header)
            attrs = mr.group(3).upper()
            vol = 'i' if 'IMMUTABLE' in attrs else 's' if 'STABLE' in attrs else 'v'
            secdef = 'SECURITY DEFINER' in attrs
            # settings in the order written, as CREATE FUNCTION stores them; the lock wait limit is the only one but search_path so far
            ma = re.fullmatch(r"(IMMUTABLE |STABLE |VOLATILE )?(SECURITY (DEFINER|INVOKER) )?SET SEARCH_PATH = ''(?: SET LOCK_TIMEOUT = '(\d+)(MS|S)')?", attrs)
            assert ma, (sig, attrs)
            fact = {'md5': md5(body), 'security_definer': str(secdef).lower(), 'volatility': vol, 'language': mr.group(2).lower(),
                    'config': 'search_path=""' + (f',lock_timeout={ma.group(4)}{ma.group(5).lower()}' if ma.group(4) else ''), 'returns': ret_model(mr.group(1), v)[0], 'strict': 'false', 'leakproof': 'false', 'parallel': 'u',
                    'result': ret_model(mr.group(1), v)[1], 'last_def': v}
            old = state['fn'].get(sig)
            if old is None:
                pre = pre_lane_function(name)
                execute = {role} | ({'PUBLIC', 'anon', 'authenticated', 'service_role'} if role == 'postgres' else {'PUBLIC'})
                if pre and v >= FN_REPLAY_FROM:
                    execute = {role} | pre_lane_function_grants(name, sig)
                old = {'owner': role, 'execute': execute, 'pre_lane': pre, 'created_in': v}
            state['fn'][sig] = {**old, **fact}
            state['dropped'].discard(sig)
            touch(v, 'fn', sig)
            continue
        m = re.match(r'(GRANT|REVOKE) (.+?) ON (FUNCTION|TABLE|SEQUENCE|SCHEMA) (.+?) (TO|FROM) (.+)$', s, re.I)
        if m:
            verb, priv, kind, obj, _, roles = m.groups()
            roles = [r.strip() for r in roles.split(',')]
            if kind.upper() == 'FUNCTION':
                mo = re.match(r'public\.(\w+)\((.*)\)$', obj)
                sig = sig_of(mo.group(1), [ctype(t) for t in commas(mo.group(2))])
                assert sig in state['fn'], ('grant on a function the lane did not create', sig)
                assert priv.upper() in ('ALL', 'EXECUTE')
                ex = state['fn'][sig]['execute']
                state['fn'][sig]['execute'] = (ex | set(roles)) if verb.upper() == 'GRANT' else (ex - set(roles))
                touch(v, 'fn', sig)
            elif kind.upper() in ('TABLE', 'SEQUENCE'):
                objs = [o.strip() for o in obj.split(',')]
                assert all(o.startswith('public.') for o in objs), s
                for t in (o[len('public.'):] for o in objs):
                    if t not in state['tables'] and roles == ['service_role']:
                        # a relation created before the lane: only REVOKE ALL ... FROM service_role (BACKLOG-4265)
                        assert verb.upper() == 'REVOKE' and priv.upper() == 'ALL', s
                        state['sr_revoked'].add(t)
                        touch(v, 'pretables', t)
                        continue
                    if t not in state['tables']:
                        # a relation created before the lane: a REVOKE of named privileges from PUBLIC, anon or
                        # authenticated (20261203110000); the pin is the replayed pre-lane grant minus what was revoked
                        pre_revoke(state['pre_revoked'], t, verb, priv, roles)
                        touch(v, 'pretables', t)
                        continue
                    table_grant(state['tables'][t]['privs'], verb, priv, roles)
            else:
                assert obj == 'public' and priv.upper() == 'CREATE' and roles == ['mcp_reader'], s
            continue
        m = re.match(r'DROP FUNCTION (?:IF EXISTS )?public\.(\w+)\((.*)\)$', s, re.I)
        if m:
            sig = sig_of(m.group(1), [ctype(t) for t in commas(m.group(2))])
            state['fn'].pop(sig, None)
            state['dropped'].add(sig)
            touch(v, 'dropped', sig)
            continue
        m = re.match(r'\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?public\.(\w+)\s*\(', code, re.I)
        if m:
            t = m.group(1)
            close = paren(code, m.end() - 1)
            cols, cons = [], {}
            for d in commas(code[m.end():close]):
                dd = ws(d)
                if re.match(r'CONSTRAINT ', dd, re.I):
                    dd, upd = split_on_update(dd)
                    cname, val, e, delcols = table_constraint(t, dd)
                    if upd:
                        state['fkupd'][f'{t}.{cname}'] = upd
                    cons[cname] = val
                    if e is not None:
                        state['conexpr'][f'{t}.{cname}'] = e
                    if delcols:
                        state['fkdelcols'][f'{t}.{cname}'] = delcols
                    continue
                mp = re.match(r'PRIMARY KEY \((.*)\)$', dd, re.I)
                if mp:
                    cons[f'{t}_pkey'] = 'p (' + ','.join(x.strip() for x in mp.group(1).split(',')) + ')'
                    continue
                name, typ, notnull, rest = col_def(d)
                cols.append(f'{name} {typ}' + (' not null' if notnull else ''))
                if re.search(r'\bPRIMARY KEY\b', rest, re.I):
                    cons[f'{t}_pkey'] = f'p ({name})'
                mf = re.search(r'\bREFERENCES\b.*?(?=\bCHECK\b|$)', ws(rest), re.I)
                if mf:
                    cons[f'{t}_{name}_fkey'] = f'f ({name}) ' + fk_detail(mf.group(0))
                ck = re.search(r'\bCHECK\s*\(', rest, re.I)
                if ck:
                    e = rest[ck.end() - 1:paren(rest, ck.end() - 1) + 1]
                    assert f'{t}_{name}_check' not in cons
                    cons[f'{t}_{name}_check'] = f'c ({",".join(check_cols(e))}) [{",".join(check_literals(e))}]'
                    state['conexpr'][f'{t}.{t}_{name}_check'] = e
                assert not re.search(r'\bUNIQUE\b', rest, re.I), d
            assert t not in state['tables']
            state['tables'][t] = {'kind': 'r', 'owner': role, 'rls': False, 'columns': ', '.join(cols), 'policies': '',
                                  'privs': {r: {'ALL'} for r in ('anon', 'authenticated', 'service_role')}, 'created_in': v}
            for cname, val in cons.items():
                state['cons'][f'{t}.{cname}'] = val
                touch(v, 'cons', f'{t}.{cname}')
            touch(v, 'tables', t)
            continue
        m = re.match(r'CREATE SEQUENCE (?:IF NOT EXISTS )?public\.(\w+) AS (\w+)$', s, re.I)
        if m:
            state['tables'][m.group(1)] = {'kind': 'S', 'owner': role, 'privs': {r: {'ALL'} for r in ('anon', 'authenticated', 'service_role')},
                                           'created_in': v, 'seqtype': ctype(m.group(2))}
            touch(v, 'tables', m.group(1))
            continue
        m = re.match(r'CREATE (UNIQUE )?INDEX (?:IF NOT EXISTS )?(\w+) ON public\.(\w+) \((.*?)\)( WHERE .*)?$', s, re.I)
        if m:
            uniq, name, t, icols, where = m.groups()
            icols = ','.join(re.sub(r'\s+(DESC|ASC)$', '', x.strip(), flags=re.I) for x in icols.split(','))
            state['idx'][name] = f'{t} unique={str(bool(uniq)).lower()} ({icols}) partial={str(bool(where)).lower()}'
            IDX_CREATED[name] = v
            touch(v, 'idx', name)
            if t not in state['tables']:
                touch(v, 'pretables', t)
            continue
        m = re.match(r'ALTER TABLE public\.(\w+) (.*)$', s, re.I)
        if m:
            t, rest = m.groups()
            if t not in state['tables']:
                touch(v, 'pretables', t)
            if re.fullmatch(r'ENABLE ROW LEVEL SECURITY', rest, re.I):
                rls_enable(state['tables'], t)
                continue
            md = re.fullmatch(r'DROP CONSTRAINT (?:IF EXISTS )?(\w+)', rest, re.I)
            if md:
                state['cons'].pop(f'{t}.{md.group(1)}', None)
                state['conexpr'].pop(f'{t}.{md.group(1)}', None)
                state['fkdelcols'].pop(f'{t}.{md.group(1)}', None)
                state['fkupd'].pop(f'{t}.{md.group(1)}', None)
                continue
            if re.match(r'ADD CONSTRAINT ', rest, re.I):
                dd, upd = split_on_update(rest[len('ADD '):])
                cname, val, e, delcols = table_constraint(t, dd)
                state['fkupd'].pop(f'{t}.{cname}', None)
                if upd:
                    state['fkupd'][f'{t}.{cname}'] = upd
                state['cons'][f'{t}.{cname}'] = val
                if e is not None:
                    state['conexpr'][f'{t}.{cname}'] = e
                if delcols:
                    state['fkdelcols'][f'{t}.{cname}'] = delcols
                touch(v, 'cons', f'{t}.{cname}')
                continue
            mn = re.fullmatch(r'ALTER COLUMN (\w+) DROP NOT NULL', rest, re.I)
            if mn:
                drop_not_null(state, t, mn.group(1))
                touch(v, 'cols', f'{t}.{mn.group(1)}')
                continue
            mn = re.fullmatch(r'ALTER COLUMN (\w+) SET NOT NULL', rest, re.I)
            if mn:
                set_not_null(state, t, mn.group(1))
                touch(v, 'cols', f'{t}.{mn.group(1)}')
                continue
            if re.match(r'ADD COLUMN', rest, re.I):
                for part in commas(rest):
                    name, typ, cons = add_column(t, part)
                    state['cols'][f'{t}.{name}'] = typ
                    if t in state['tables']:
                        # a column added to a table the lane created is part of that table's column list
                        state['tables'][t]['columns'] += f', {name} {typ}'
                    touch(v, 'cols', f'{t}.{name}')
                    for cname, val, e, _d in cons:
                        state['cons'][f'{t}.{cname}'] = val
                        state['conexpr'][f'{t}.{cname}'] = e
                        touch(v, 'cons', f'{t}.{cname}')
                continue
            raise AssertionError(('unknown ALTER TABLE', s[:120]))
        tr = parse_trigger(s)
        if tr:
            name, t = trg_apply(state['trg'], tr, state['trg_when'])
            touch(v, 'trg', name)
            if tr[0] == 'create' and t not in state['tables']:
                touch(v, 'pretables', t)
            continue
        if re.match(r'LOCK TABLE public\.\w+ IN \w+ MODE$', s, re.I):
            stmt_kinds.setdefault('LOCK', 0)
            stmt_kinds['LOCK'] += 1
            continue
        # BACKLOG-4275 PR-2b (20261221115000): the storage INSERT policy of the attachments bucket is re-created on
        # storage.objects (a table outside the lane). Not modelled as a lane policy; its post-check fact is the DATA_SET row
        # 'storage policy ...' below (the three earlier conjuncts and the upload helper, matched by pattern)
        if v in STORAGE_POLICY_VERSIONS and re.fullmatch(r'(DROP POLICY IF EXISTS|CREATE POLICY) "Cloud deal files: owner uploads registered blob" ON storage\.objects\b.*',
                                                         s, re.I | re.S):
            stmt_kinds.setdefault('STORAGE_POLICY', 0)
            stmt_kinds['STORAGE_POLICY'] += 1
            continue
        pol = parse_policy(s)
        if pol:
            t, name = pol[1], pol[2]
            if pol[0] == 'alter':
                k = f'{t}.{name}'
                if t in state['tables']:
                    state['pol'][k].update(using=pol[3], **({'check': pol[4]} if pol[4] else {}))
                    touch(v, 'tables', t)
                    continue
                # a policy on a table created before the lane: command, roles and kind as the earlier migrations left them
                value = state['altpol'][k]['value'] if k in state['altpol'] else pre_lane_policies(t)[name]
                assert pol[4] or value.startswith('select '), ('ALTER POLICY without WITH CHECK on a policy that may hold one', k)
                state['altpol'][k] = {'value': value, 'using': pol[3], 'check': pol[4]}
                touch(v, 'altpol', k)
                continue
            assert t in state['tables'], ('policy on a table the lane did not create', t)
            if pol[0] == 'create':
                state['pol'][f'{t}.{name}'] = {'value': pol[3], 'using': pol[4], 'check': pol[5]}
            else:
                state['pol'].pop(f'{t}.{name}', None)
            state['tables'][t]['policies'] = ','.join(C(k.split('.', 1)[1] for k in state['pol'] if k.split('.', 1)[0] == t))
            touch(v, 'tables', t)
            continue
        if head.startswith('DO $'):
            body = raw[spans[0][0]:spans[0][1]]
            do_tag(v, s, body)
            assert not re.search(r'CREATE (OR REPLACE )?FUNCTION|CREATE TABLE|CREATE POLICY|GRANT |REVOKE ', body, re.I), (v, s[:60])
            for mc in re.finditer(r"cron\.schedule\('([^']*)', '([^']*)', '([^']*)'\)", body):
                state['cron'][mc.group(1)] = {'schedule': mc.group(2), 'command': mc.group(3), 'username': role}
                touch(v, 'cron', mc.group(1))
            stmt_kinds.setdefault('DO', 0)
            stmt_kinds['DO'] += 1
            continue
        assert not re.match(r'(CREATE|DROP|ALTER|COMMENT|TRUNCATE)\b', s, re.I) or re.match(r'COMMENT ', s, re.I), ('unhandled', v, s[:100])
        assert 'cron.' not in s and 'POLICY' not in s.upper(), s[:100]
        stmt_kinds.setdefault(head.split(' ')[0], 0)
        stmt_kinds[head.split(' ')[0]] += 1
    assert seen_create == n_create, (v, seen_create, n_create)
    for _name, _val in DATA_SET.get(v, []):
        state.setdefault('data', {})[_name] = _val
        touch(v, 'data', _name)
        if _name == FEATURE_TERM_OLD:
            state['data'][FEATURE_TERM_NEW] = FEATURE_TERM_WANT  # the later finals pin this one (final_keys)
    for _k, _x in PRE_LANE_POLICY_PINS.get(v, {}).items():
        state['prepol'][_k] = _x
        touch(v, 'prepol', _k)
    for _t in RELIED_ON_TABLES.get(v, []):
        assert _t in state['tables'], ('relied-on table the lane did not create', v, _t)
        touch(v, 'tables', _t)
    state['ledger'].add(v)
    per[v]['state'] = json.loads(json.dumps(state, default=lambda o: C(o) if isinstance(o, set) else o))

assert set(stmt_kinds) <= {'DO', 'SET', 'INSERT', 'SELECT', 'COMMENT', 'LOCK', 'STORAGE_POLICY'}, stmt_kinds
assert stmt_kinds.get('STORAGE_POLICY', 0) == 2 * len(STORAGE_POLICY_VERSIONS), stmt_kinds
for t, x in state['tables'].items():
    assert not any('ALL' in p for p in x['privs'].values()), ('a created table keeps default grants; the check would rest on default privileges', t, x['privs'])


# ------------------------------------------------------------------------------------------------ labels
# Every assertion is MUST HOLD (a difference fails the post-check) unless its kind is in REPORT_ONLY. A report-only
# difference is returned in the report_only column and does not fail the post-check. Only these kinds may be report-only:
REPORT_ONLY = {
    'grants to other roles': 'EXECUTE or table grants to roles other than the owner and PUBLIC, anon, authenticated, service_role, mcp_reader',
    'check definition text': 'full pg_get_constraintdef text of a CHECK (formatting can differ between PostgreSQL versions; the literal set stays MUST HOLD)',
    'index predicate text': 'pg_get_expr text of a partial-index predicate (the partial flag stays MUST HOLD)',
    'pre-lane table grants to service_role': 'service_role grants on tables created before the lane and altered by it (open finding F-12b; '
                                             'measured on keepr-test: all privileges on every such table)',
}
API_ROLES = ('PUBLIC', 'anon', 'authenticated', 'service_role', 'mcp_reader')
NEVER_REPORT_ROLES = ('PUBLIC', 'anon', 'authenticated', 'service_role', 'mcp_reader')
SERVICE_ROLE_EXCEPTION = 'pre-lane table grants to service_role'


def label(kind):
    return 'REPORT ONLY' if kind in REPORT_ONLY else 'MUST HOLD'


def assert_label(i, kind):
    """No assertion about PUBLIC, anon, authenticated or service_role may be report-only (one named service_role exception)."""
    if label(kind) == 'REPORT ONLY':
        for r in NEVER_REPORT_ROLES:
            if re.search(r'(^| )' + r + r'( |$)', i):
                assert r == 'service_role' and kind == SERVICE_ROLE_EXCEPTION, ('API role assertion labelled report-only', i, kind)


# ------------------------------------------------------------------------------------------------ measured on keepr-test
# Report-only texts are formatted by PostgreSQL, so they are taken from the test project (2026-11-19, read-only
# catalogue query) and, for a CHECK an earlier migration wrote with other literals, rebuilt from that text.
MEASURED_CHECKDEF = {
    'mcp_call_log.mcp_call_log_tool_check': "CHECK (((tool IS NULL) OR (tool = ANY (ARRAY['get_status'::text, 'list_deals'::text, 'get_deal'::text, 'get_deal_checklists'::text, 'list_all_deals'::text, 'update_todo'::text, 'add_todo'::text, 'remove_todo'::text, 'restore_todo'::text, 'find_people'::text, 'list_todos'::text]))))",
    'mcp_call_log.mcp_call_log_outcome_check': "CHECK ((outcome = ANY (ARRAY['pending'::text, 'ok'::text, 'not_connected'::text, 'disabled'::text, 'rate_limited'::text, 'busy'::text, 'not_entitled'::text, 'timeout'::text, 'error'::text, 'invalid_input'::text, 'not_found'::text, 'too_large'::text, 'read_only'::text, 'refused'::text])))",
    'cloud_deals.cloud_deals_removed_kind_ck': "CHECK (((removed_kind IS NULL) OR (removed_kind = ANY (ARRAY['deal'::text, 'install'::text]))))",
    'cloud_deal_checklist_items.cloud_deal_checklist_items_due_ck': "CHECK (((due_date IS NULL) OR ((due_date >= '2000-01-01'::date) AND (due_date <= '2100-12-31'::date))))",
    'mcp_connections.mcp_connections_scope_check': "CHECK ((scope = ANY (ARRAY['mcp:read'::text, 'mcp:todos'::text])))",
    'mcp_authorization_requests.mcp_authorization_requests_scope_check': "CHECK ((scope = ANY (ARRAY['mcp:read'::text, 'mcp:todos'::text])))",
    'mcp_write_settings.mcp_write_settings_id_check': 'CHECK (id)',
    'cloud_todo_history.cloud_todo_history_kind_check': "CHECK ((kind = ANY (ARRAY['change'::text, 'conflict'::text])))",
    'cloud_todo_history.cloud_todo_history_part_check': "CHECK ((part = ANY (ARRAY['created'::text, 'done'::text, 'title'::text, 'note'::text, 'due'::text, 'order'::text, 'removed'::text])))",
    'cloud_todo_history.cloud_todo_history_entity_check': "CHECK ((entity = ANY (ARRAY['deal'::text, 'checklist'::text, 'item'::text])))",
    'cloud_todo_history.cloud_todo_history_outcome_check': "CHECK ((outcome = ANY (ARRAY['applied'::text, 'lost'::text, 'unchanged'::text, 'removed'::text, 'restored'::text, 'applied_to_removed'::text, 'held_locked'::text])))",
    'cloud_todo_history.cloud_todo_history_actor_kind_check': "CHECK ((actor_kind = ANY (ARRAY['desktop'::text, 'cloud_user'::text, 'ai_app'::text])))",
    'ai_app_connect_notices.ai_app_connect_notices_status_check': "CHECK ((status = ANY (ARRAY['due'::text, 'sent'::text, 'queued'::text, 'failed'::text, 'skipped'::text])))",
    'ai_app_connect_notices.ai_app_connect_notices_attempts_check': 'CHECK ((attempts >= 0))',
    'ai_app_connect_notices.ai_app_connect_notices_provider_check': "CHECK ((provider = ANY (ARRAY['anthropic'::text, 'openai'::text])))",
    'ai_app_connect_notices.ai_app_connect_notices_last_error_check': 'CHECK (((last_error IS NULL) OR (char_length(last_error) <= 40)))',
}
MEASURED_PREDICATE = {
    'ai_app_connect_notices_due_idx': "(status = 'due'::text)",
    'cloud_deal_checklists_my_items_uq': "((template_id = 'keepr:my-items'::text) AND (removed_at IS NULL) AND (purged_at IS NULL))",
}
# Constraints and partial-index predicates first written by a migration after the ten: NOT measured. Each is the
# measured text of an identical expression above (ai_app_connect_notices, mcp_write_settings) with the table name changed.
PREDICTED_CHECKDEF = {
    'cloud_release_switches.cloud_release_switches_id_check': MEASURED_CHECKDEF['mcp_write_settings.mcp_write_settings_id_check'],
    'cloud_computer_move_notices.cloud_computer_move_notices_status_check': MEASURED_CHECKDEF['ai_app_connect_notices.ai_app_connect_notices_status_check'],
    'cloud_computer_move_notices.cloud_computer_move_notices_attempts_check': MEASURED_CHECKDEF['ai_app_connect_notices.ai_app_connect_notices_attempts_check'],
    'cloud_computer_move_notices.cloud_computer_move_notices_last_error_check': MEASURED_CHECKDEF['ai_app_connect_notices.ai_app_connect_notices_last_error_check'],
    # 20261123140000 (T-S): the provider CHECK's measured text with the column and literals changed; the part CHECK is
    # written in the same form as the measured last_error CHECK (report only, NOT measured)
    'mcp_message_reads.mcp_message_reads_tool_check': "CHECK ((tool = ANY (ARRAY['list_deal_messages'::text, 'get_message'::text])))",
    'mcp_message_reads.mcp_message_reads_channel_check': "CHECK ((channel = ANY (ARRAY['email'::text, 'text'::text])))",
    'mcp_message_reads.mcp_message_reads_part_check': 'CHECK (((part IS NULL) OR (part >= 1)))',
    # 20261119100000 (todo part app, BACKLOG-4263 PR-11): PostgreSQL's deparsed text, as the write branch's generator
    # pinned it (MEASURED_CHECKDEF_W); the pr11 harness compares each with pg_get_constraintdef after its apply
    'cloud_deal_checklist_items.cloud_deal_checklist_items_done_app_ck': "CHECK (((done_app IS NULL) OR (done_app = ANY (ARRAY['anthropic'::text, 'openai'::text]))))",
    'cloud_deal_checklist_items.cloud_deal_checklist_items_note_app_ck': "CHECK (((note_app IS NULL) OR (note_app = ANY (ARRAY['anthropic'::text, 'openai'::text]))))",
    'submission_checklist_items.submission_checklist_items_attribution_v_ck': 'CHECK (((attribution_v IS NULL) OR (attribution_v = 1)))',
    'submission_checklist_items.submission_checklist_items_note_by_kind_ck': "CHECK (((note_by_kind IS NULL) OR (note_by_kind = ANY (ARRAY['agent'::text, 'ai_app'::text]))))",
    'submission_checklist_items.submission_checklist_items_note_by_app_ck': "CHECK (((note_by_app IS NULL) OR (note_by_app = ANY (ARRAY['anthropic'::text, 'openai'::text]))))",
    'submission_checklist_items.submission_checklist_items_note_by_app_kind_ck': "CHECK (((note_by_app IS NULL) OR ((note_by_kind IS NOT NULL) AND (note_by_kind = 'ai_app'::text))))",
    'submission_checklist_items.submission_checklist_items_note_by_note_ck': "CHECK (((note_by_kind IS NULL) OR (NULLIF(btrim(note), ''::text) IS NOT NULL)))",
    'submission_checklist_items.submission_checklist_items_note_by_v_ck': 'CHECK (((note_by_kind IS NULL) OR ((attribution_v IS NOT NULL) AND (attribution_v = 1))))',
}
# >>> MEASURED_DRYRUN
# (written by the transcription script; do not hand-edit)
# Measured on the dry-run database (PostgreSQL 170006) in one rolled-back call that applied
# 20261203100000 and read the catalogue: call 2026-12-03T11:46:09Z, sent md5 c5bdaddb0e90466343fa84340d936df3 (calls.log, label b2-measure2).
# Policy source / source_deparsed: the USING text as written in the migration and the catalogue deparse of it
# (a scratch policy on the same table): call 2026-12-03T11:56:43Z, sent md5 f30603983194d992146ce1c50011eb3b (calls.log, label b2-proof).
MEASURED_CHECKDEF_DRYRUN = {
    "cloud_autosave_settings.cloud_autosave_settings_message_scope_ck": "CHECK ((message_scope = ANY (ARRAY['deal'::text, 'people'::text, 'all'::text])))",
    "cloud_message_files.cloud_message_files_content_hash_check": "CHECK ((content_hash ~ '^[0-9a-f]{64}$'::text))",
    "cloud_message_files.cloud_message_files_live_name_ck": "CHECK (((removed_at IS NOT NULL) OR (filename IS NOT NULL)))",
    "cloud_message_files.cloud_message_files_local_attachment_id_check": "CHECK (((length(local_attachment_id) >= 1) AND (length(local_attachment_id) <= 200)))",
    "cloud_message_files.cloud_message_files_not_saved_reason_check": "CHECK ((not_saved_reason = ANY (ARRAY['too_large'::text, 'no_local_file'::text, 'quota_exceeded'::text])))",
    "cloud_message_files.cloud_message_files_origin_check": "CHECK ((origin = ANY (ARRAY['desktop'::text, 'cloud_user'::text, 'ai_app'::text])))",
    "cloud_message_links.cloud_message_links_content_hash_check": "CHECK ((content_hash ~ '^[0-9a-f]{64}$'::text))",
    "cloud_message_links.cloud_message_links_link_origin_check": "CHECK ((link_origin = ANY (ARRAY['link'::text, 'review_queue'::text])))",
    "cloud_message_links.cloud_message_links_link_state_check": "CHECK ((link_state = ANY (ARRAY['linked'::text, 'needs_review'::text, 'suggested'::text])))",
    "cloud_message_links.cloud_message_links_origin_check": "CHECK ((origin = ANY (ARRAY['desktop'::text, 'cloud_user'::text, 'ai_app'::text])))",
    "cloud_messages.cloud_messages_body_text_check": "CHECK (((body_text IS NULL) OR (char_length(body_text) <= 1000000)))",
    "cloud_messages.cloud_messages_channel_check": "CHECK ((channel = ANY (ARRAY['email'::text, 'sms'::text, 'imessage'::text])))",
    "cloud_messages.cloud_messages_channel_kind_check": "CHECK ((channel_kind = ANY (ARRAY['email'::text, 'text'::text])))",
    "cloud_messages.cloud_messages_local_message_id_check": "CHECK (((length(local_message_id) >= 1) AND (length(local_message_id) <= 200)))",
    "cloud_messages.cloud_messages_origin_check": "CHECK ((origin = ANY (ARRAY['desktop'::text, 'cloud_user'::text, 'ai_app'::text])))",
    "cloud_messages.cloud_messages_removed_scrubbed_ck": "CHECK (((removed_at IS NULL) OR ((subject IS NULL) AND (body_text IS NULL) AND (participants IS NULL))))",
    "cloud_messages.cloud_messages_scope_reason_check": "CHECK ((scope_reason = ANY (ARRAY['none'::text, 'people'::text, 'all'::text])))",
    "cloud_messages.cloud_messages_text_thread_ck": "CHECK (((channel_kind <> 'text'::text) OR (thread_key IS NOT NULL)))",
}
MEASURED_PREDICATE_DRYRUN = {
    "cloud_message_links_removed_idx": "(removed_at IS NOT NULL)",
    "cloud_messages_removed_idx": "(removed_at IS NOT NULL)",
}
MEASURED_POLICY_DRYRUN = {
    "cloud_message_files.cloud_message_files_select_own": {"cmd": "r", "roles": "mcp_reader", "permissive": True, "qual": "(owner_user_id = ( SELECT auth.uid() AS uid))", "with_check": None, "source": "(owner_user_id = (SELECT auth.uid()))", "source_deparsed": "(owner_user_id = ( SELECT auth.uid() AS uid))"},
    "cloud_message_links.cloud_message_links_select_own": {"cmd": "r", "roles": "mcp_reader", "permissive": True, "qual": "(owner_user_id = ( SELECT auth.uid() AS uid))", "with_check": None, "source": "(owner_user_id = (SELECT auth.uid()))", "source_deparsed": "(owner_user_id = ( SELECT auth.uid() AS uid))"},
    "cloud_messages.cloud_messages_select_own": {"cmd": "r", "roles": "mcp_reader", "permissive": True, "qual": "(owner_user_id = ( SELECT auth.uid() AS uid))", "with_check": None, "source": "(owner_user_id = (SELECT auth.uid()))", "source_deparsed": "(owner_user_id = ( SELECT auth.uid() AS uid))"},
}
# <<< MEASURED_DRYRUN
# BACKLOG-4293: policies pinned by the md5 of the catalogue's text. PostgreSQL prints a name in schema public with or
# without 'public.' depending on the session's search_path, so 'public.' is removed and white space collapsed on both sides
# (the readings of the groups kits' post-checks). qual / check: measured on the test database, 2026-12-25 10:27 UTC (PostgreSQL 17.11), equal to the values
# the kits' post-checks read there after each apply. using / with_check: md5 of the migration's own text (white space
# collapsed) those readings belong to: a changed policy text stops the generator until the policy is measured again.
MEASURED_POLICY_MD5 = {
    'organization_group_members.organization_group_members_select': {'qual': '57f4947068edaf9b1d6d7ab1075ca273', 'check': None,
        'using': '6de4ae52564f489ef2244b59b12d209a', 'with_check': None},
    'organization_groups.organization_groups_select': {'qual': 'b679c045bd0aaccbe58f1f3bf66f3d31', 'check': None,
        'using': '81961f66919291e5a5a8cef81d643aa0', 'with_check': None},
    'submission_attempts.submission_attempts_select': {'qual': '1210bb4a623113db2ca4c22d269b0b16', 'check': None,
        'using': 'f37640d5e4e2573b6a5101ac74aa643c', 'with_check': None},
    'transaction_submissions.transaction_submissions_select_public': {'qual': 'bb8996a21717fccc45413d5fad8895dc', 'check': None,
        'using': '3e53fbde2d48a9e9029a935bed86236d', 'with_check': None},
    'transaction_submissions.transaction_submissions_update_public': {'qual': 'cb01c5d3ced95b6b7e715b3d0049f3af', 'check': '98088610992b3dd855c2bf593b3e2484',
        'using': 'a6ba2434b142251055c63badc460faf6', 'with_check': 'd193a35e279fda4537b407cd47873953'},
}
# CHECKs whose full text is MUST HOLD (scope, privacy after removal, what readers show); every other CHECK text is
# report only. Their texts are the measured ones (MEASURED_CHECKDEF_DRYRUN).
MUST_TEXT_CHECKS = ('cloud_autosave_settings.cloud_autosave_settings_message_scope_ck', 'cloud_messages.cloud_messages_scope_reason_check',
                    'cloud_messages.cloud_messages_removed_scrubbed_ck', 'cloud_message_links.cloud_message_links_link_state_check')
assert all(k in MEASURED_CHECKDEF_DRYRUN for k in MUST_TEXT_CHECKS)
# 20270110100000 (BACKLOG-4305): the six rules of an event row and the twelve events of the log, the texts read out of the kit's own
# post-check, which requires them word for word too. MUST HOLD: a set of words does not tell '<>' from '='
_kit4305 = rd(KIT_POSTCHECKS['20270110100000'])
_m = re.search(r"AND k\.contype = 'c'\) = '((?:[^']|'')*)'", _kit4305)
KIT_CHECKDEF = {f"org_ai_disconnect_events.{x.split(' ', 1)[0]}": x.split(' ', 1)[1] for x in _m.group(1).replace("''", "'").split('; ')}
_m = re.search(r"'the log accepts the twelve events', .*? = '((?:[^']|'')*)'\) FROM ", _kit4305)
KIT_CHECKDEF['mcp_call_log.mcp_call_log_event_check'] = _m.group(1).replace("''", "'")
assert len(KIT_CHECKDEF) == 7 and all(x.startswith('CHECK (') for x in KIT_CHECKDEF.values()), KIT_CHECKDEF
MUST_TEXT_CHECKS += tuple(KIT_CHECKDEF)
PREDICTED_CHECKDEF.update(KIT_CHECKDEF)
# the queue's three column checks are those of ai_app_connect_notices (measured); its fourth is NOT measured, report only
PREDICTED_CHECKDEF.update({f'org_ai_disconnect_notices.org_ai_disconnect_notices_{c}_check': MEASURED_CHECKDEF[f'ai_app_connect_notices.ai_app_connect_notices_{c}_check']
                           for c in ('status', 'attempts', 'last_error')})
PREDICTED_CHECKDEF['org_ai_disconnect_notices.org_ai_disconnect_notices_who'] = 'CHECK ((is_admin OR (lost_apps AND (done_by_email IS NULL) AND (done_by_name IS NULL))))'
# 20261203110000 (BACKLOG-4272): MEASURED on the dry-run database (BACKLOG-4272 K2 cycle 3, pg_get_constraintdef,
# answer c3-opt-checkdef.out): the text below, equal to the earlier prediction (the measured scope CHECK on
# cloud_autosave_settings with the column changed), which the assert keeps. Its label stays report only: the frozen
# finals pin it so; the literal set stays MUST HOLD.
MEASURED_CHECKDEF_SCOPE_MAX = "CHECK ((message_scope_max = ANY (ARRAY['deal'::text, 'people'::text, 'all'::text])))"
assert MEASURED_CHECKDEF_SCOPE_MAX == MEASURED_CHECKDEF_DRYRUN[
    'cloud_autosave_settings.cloud_autosave_settings_message_scope_ck'].replace('(message_scope =', '(message_scope_max =')
PREDICTED_CHECKDEF['mcp_connections.mcp_connections_message_scope_max_ck'] = MEASURED_CHECKDEF_SCOPE_MAX
# 20261209100000 (BACKLOG-4271 S3-A part 1): NOT measured. PostgreSQL's deparsed form of each expression, written as the
# measured texts of the same shapes above (BETWEEN as cloud_messages_local_message_id_check, the OR of an AND list as
# cloud_messages_removed_scrubbed_ck); the notice table's CHECKs are the ai_app_connect_notices ones (report only)
PREDICTED_CHECKDEF.update({
    'cloud_autosave_settings.cloud_autosave_settings_scope_text_days_ck': 'CHECK (((scope_text_days >= 1) AND (scope_text_days <= 366)))',
    'cloud_autosave_settings.cloud_autosave_settings_scope_email_days_ck': 'CHECK (((scope_email_days >= 1) AND (scope_email_days <= 366)))',
    'cloud_autosave_settings.cloud_autosave_settings_scope_generation_ck': 'CHECK ((scope_generation >= 0))',
    'cloud_autosave_settings.cloud_autosave_settings_scope_all_ck': "CHECK (((message_scope <> 'all'::text) OR ((scope_text_days IS NOT NULL) AND (scope_email_days IS NOT NULL) AND (scope_raised_at IS NOT NULL))))",
    'cloud_account_notices.cloud_account_notices_kind_check': "CHECK ((kind = ANY (ARRAY['level_raised'::text, 'level_lowered'::text, 'window_widened'::text])))",
    'cloud_account_notices.cloud_account_notices_status_check': MEASURED_CHECKDEF['ai_app_connect_notices.ai_app_connect_notices_status_check'],
    'cloud_account_notices.cloud_account_notices_attempts_check': MEASURED_CHECKDEF['ai_app_connect_notices.ai_app_connect_notices_attempts_check'],
    'cloud_account_notices.cloud_account_notices_last_error_check': MEASURED_CHECKDEF['ai_app_connect_notices.ai_app_connect_notices_last_error_check'],
    'cloud_off_purges.cloud_off_purges_bytes_check': 'CHECK ((bytes >= 0))',
})
# 20261209110000 (BACKLOG-4271 S3-A part 2): NOT measured. Written as the measured texts of the same shapes (the regex
# as cloud_message_links_content_hash_check, the OR of an AND list as cloud_messages_removed_scrubbed_ck)
PREDICTED_CHECKDEF.update({
    'cloud_messages.cloud_messages_scope_content_hash_ck': "CHECK (((scope_content_hash IS NULL) OR (scope_content_hash ~ '^[0-9a-f]{64}$'::text)))",
    'cloud_messages.cloud_messages_scope_version_ck': 'CHECK ((scope_version >= 0))',
    'cloud_messages.cloud_messages_scope_all_ck': "CHECK (((scope_reason <> 'all'::text) OR ((scope_written_at IS NOT NULL) AND (scope_content_hash IS NOT NULL))))",
})
# 20261220100000 (BACKLOG-4271 S3-B part 1, V_4a): NOT measured. The deparsed forms of the same
# shapes measured above (IN as mcp_connections_message_scope_max_ck, BETWEEN as cloud_autosave_settings_scope_text_days_ck,
# an OR of AND lists as cloud_autosave_settings_scope_all_ck); report only
_V4A_OR3 = ("CHECK ((((message_scope_shown IS NULL) AND (message_text_days_shown IS NULL) AND (message_email_days_shown IS NULL) "
            "AND (message_scope_generation_shown IS NULL)) OR ((message_scope_shown = 'deal'::text) AND (message_text_days_shown IS NULL) "
            "AND (message_email_days_shown IS NULL) AND (message_scope_generation_shown IS NOT NULL)) OR ((message_scope_shown = 'all'::text) "
            "AND (message_text_days_shown IS NOT NULL) AND (message_email_days_shown IS NOT NULL) AND (message_scope_generation_shown IS NOT NULL))))")
_V4A_DAYS = lambda a, b, c: (f"CHECK ((((message_scope_max = 'all'::text) AND ({a} IS NOT NULL) AND ({b} IS NOT NULL)) OR "
                             f"((message_scope_max <> 'all'::text) AND ({a} IS NULL) AND ({b} IS NULL))))")
PREDICTED_CHECKDEF.update({
    'mcp_authorization_requests.mcp_authorization_requests_message_scope_shown_ck': "CHECK ((message_scope_shown = ANY (ARRAY['deal'::text, 'all'::text])))",
    'mcp_authorization_requests.mcp_authorization_requests_message_text_days_shown_ck': 'CHECK (((message_text_days_shown >= 1) AND (message_text_days_shown <= 366)))',
    'mcp_authorization_requests.mcp_authorization_requests_message_email_days_shown_ck': 'CHECK (((message_email_days_shown >= 1) AND (message_email_days_shown <= 366)))',
    'mcp_authorization_requests.mcp_authorization_requests_message_generation_shown_ck': 'CHECK ((message_scope_generation_shown >= 0))',
    'mcp_authorization_requests.mcp_authorization_requests_message_shown_ck': _V4A_OR3,
    'mcp_connections.mcp_connections_message_text_days_max_ck': 'CHECK (((message_text_days_max >= 1) AND (message_text_days_max <= 366)))',
    'mcp_connections.mcp_connections_message_email_days_max_ck': 'CHECK (((message_email_days_max >= 1) AND (message_email_days_max <= 366)))',
    'mcp_connections.mcp_connections_message_days_ck': _V4A_DAYS('message_text_days_max', 'message_email_days_max', None),
    'ai_app_connect_notices.ai_app_connect_notices_message_scope_max_ck': MEASURED_CHECKDEF_SCOPE_MAX,
    'ai_app_connect_notices.ai_app_connect_notices_message_text_days_ck': 'CHECK (((message_text_days >= 1) AND (message_text_days <= 366)))',
    'ai_app_connect_notices.ai_app_connect_notices_message_email_days_ck': 'CHECK (((message_email_days >= 1) AND (message_email_days <= 366)))',
    'ai_app_connect_notices.ai_app_connect_notices_message_days_ck': _V4A_DAYS('message_text_days', 'message_email_days', None),
})
# 20261221100000 (BACKLOG-4275 PR-1): NOT measured. The deparsed forms of the same shapes measured above (char_length as
# cloud_messages_body_text_check, IN as cloud_message_files_not_saved_reason_check, an OR of IS NULL tests as
# cloud_message_files_live_name_ck); report only
PREDICTED_CHECKDEF.update({
    'cloud_message_files.cloud_message_files_text_content_ck': 'CHECK ((char_length(text_content) <= 200000))',
    'cloud_message_files.cloud_message_files_text_state_ck': "CHECK ((text_state = ANY (ARRAY['none'::text, 'extracted'::text, 'empty'::text, 'not_extracted'::text])))",
    'cloud_message_files.cloud_message_files_removed_text_ck': 'CHECK (((removed_at IS NULL) OR (text_content IS NULL)))',
})
# 20261221115000 (BACKLOG-4275 PR-2b): NOT measured. The deparsed form of a column CHECK on a bigint; report only
PREDICTED_CHECKDEF.update({'cloud_file_purges.cloud_file_purges_bytes_check': 'CHECK ((bytes >= 0))'})
# 20261221110000 (BACKLOG-4275 PR-2a): NOT measured. The deparsed form of an OR over an AND of IS NULL tests; report only
PREDICTED_CHECKDEF.update({
    'cloud_message_files.cloud_message_files_removed_meta_ck':
        'CHECK (((removed_at IS NULL) OR ((filename IS NULL) AND (mime_type IS NULL) AND (size_bytes IS NULL) AND (blob_id IS NULL))))',
})
# 20261230100000 (BACKLOG-4293 P1): measured on the test database, 2026-12-25 10:27 UTC (PostgreSQL 17.11); report only
PREDICTED_CHECKDEF.update({
    'organization_groups.organization_groups_name_check': "CHECK (((name = btrim(name)) AND ((char_length(name) >= 1) AND (char_length(name) <= 80)) AND (name !~ '[[:cntrl:]]'::text)))",
    'organization_group_members.organization_group_members_role_check': "CHECK ((group_role = ANY (ARRAY['agent'::text, 'broker'::text, 'admin'::text])))",
})
# 20270106100000 (BACKLOG-4294 phase 1). The outcome text is the kit's own post-check term (compared below), which held on the
# test database on 2026-12-26 (PostgreSQL 17.11); the other two are NOT measured. Report only; the literals are MUST HOLD
PREDICTED_CHECKDEF.update({
    'cloud_deal_history.cloud_deal_history_entity_check': "CHECK ((entity = ANY (ARRAY['deal'::text, 'party'::text])))",
    'cloud_deal_history.cloud_deal_history_part_check': 'CHECK (((length(part) >= 1) AND (length(part) <= 40)))',
    'cloud_deal_history.cloud_deal_history_outcome_check':
        "CHECK ((outcome = ANY (ARRAY['changed'::text, 'removed'::text, 'restored'::text, 'lost'::text, 'held'::text, 'added'::text])))",
})
# 20270109100000 (BACKLOG-4297 switch notices): the same three column checks as ai_app_connect_notices, whose texts are measured
PREDICTED_CHECKDEF.update({f'org_ai_connection_notices.org_ai_connection_notices_{c}_check': MEASURED_CHECKDEF[f'ai_app_connect_notices.ai_app_connect_notices_{c}_check']
                           for c in ('status', 'attempts', 'last_error')})
PREDICTED_PREDICATE = {
    'org_ai_connection_notices_due_idx': MEASURED_PREDICATE['ai_app_connect_notices_due_idx'],
    'org_ai_disconnect_notices_due_idx': MEASURED_PREDICATE['ai_app_connect_notices_due_idx'],
    'organization_groups_live_name_key': '(archived_at IS NULL)', 'organization_groups_org_live_idx': '(archived_at IS NULL)',
    'cloud_computer_move_notices_due_idx': MEASURED_PREDICATE['ai_app_connect_notices_due_idx'],
    'cloud_account_notices_due_idx': MEASURED_PREDICATE['ai_app_connect_notices_due_idx'],
    # 20261209110000: NOT measured; the shape of cloud_deal_checklists_my_items_uq's predicate
    'cloud_messages_scope_owner_idx': "((scope_reason = 'all'::text) AND (removed_at IS NULL))",
    # 20261220130000: NOT measured; the deparse shape of a single IS NULL test
    'cloud_message_links_deal_sort_idx': '(removed_at IS NULL)',
}
# 20261220200000 (BACKLOG-4276 team connect): NOT measured (report only); written as the measured texts of the same shapes
# (a list as cloud_autosave_settings_message_scope_ck, <> with OR as cloud_messages_text_thread_ck)
PREDICTED_CHECKDEF.update({
    'mcp_authorization_requests.mcp_authorization_requests_access_shown_ck': "CHECK ((access_shown = ANY (ARRAY['personal'::text, 'both'::text, 'team'::text])))",
    'mcp_connections.mcp_connections_team_access_ck': "CHECK (((scope <> 'mcp:team'::text) OR team_access))",
    'ai_app_connect_notices.ai_app_connect_notices_access_ck': 'CHECK ((personal OR team))',
})
CHECKDEF_TEXT = {**MEASURED_CHECKDEF, **PREDICTED_CHECKDEF, **MEASURED_CHECKDEF_DRYRUN}
PREDICATE_TEXT = {**MEASURED_PREDICATE, **PREDICTED_PREDICATE, **MEASURED_PREDICATE_DRYRUN}
assert not set(MEASURED_CHECKDEF_DRYRUN) & (set(MEASURED_CHECKDEF) | set(PREDICTED_CHECKDEF))
assert not set(MEASURED_PREDICATE_DRYRUN) & (set(MEASURED_PREDICATE) | set(PREDICTED_PREDICATE))
POLCMD_CATALOG = {'r': 'select', 'a': 'insert', 'w': 'update', 'd': 'delete', '*': 'all'}
AUTH_FINAL_MEASURED = ['mcp_authorize_approve(text,bytea,text,bytea)', 'mcp_authorize_deny(text,bytea,text)', 'mcp_authorize_view(text,bytea)',
                       'mcp_disconnect(uuid)', 'mcp_disconnect_all_mine()', 'mcp_list_my_connections()']
# report_only the final-state check returns on keepr-test (measured): service_role holds every privilege on the six
# pre-lane tables the lane alters.
lits_ordered = lambda e: [m.group(1).replace("''", "'") for m in re.finditer(r"'((?:[^']|'')*)'", e)]


def checkdef(st, k):
    final = CHECKDEF_TEXT[k]
    if k not in FINAL['conexpr'] or st['conexpr'][k] == FINAL['conexpr'][k]:
        return final
    arr = ', '.join("'" + x.replace("'", "''") + "'::text" for x in lits_ordered(st['conexpr'][k]))
    out, n = re.subn(r'ARRAY\[[^\]]*\]', 'ARRAY[' + arr + ']', final)
    assert n == 1, k
    return out


# ------------------------------------------------------------------------------------------------ pre-lane table grants
# pre-lane sequences: no grant statement names them; ACL entries of the API roles other than service_role measured on
# keepr-test (2026-11-24, BACKLOG-4265 catalogue call: owner and service_role entries only)
PRE_LANE_SEQUENCES = {'mcp_call_log_id_seq': {'PUBLIC': '', 'anon': '', 'authenticated': '', 'mcp_reader': ''},
                      # the identity sequence of cloud_deal_history (20270106100000): the default grants, before its REVOKEs
                      'cloud_deal_history_id_seq': {'PUBLIC': '', 'anon': 'ALL', 'authenticated': 'ALL', 'mcp_reader': ''}}


def pre_lane_table_grants(t):
    """Grants of PUBLIC/anon/authenticated/mcp_reader on a pre-lane table, replayed from the pre-lane migrations
    (any run of spaces before TO/FROM: some pre-lane migrations pad them)."""
    if t in PRE_LANE_SEQUENCES:
        return dict(PRE_LANE_SEQUENCES[t])
    g = {'PUBLIC': set(), 'anon': {'ALL'}, 'authenticated': {'ALL'}, 'mcp_reader': set()}
    pat = re.compile(r'^\s*(GRANT|REVOKE) ([A-Z, ]+?) ON (?:TABLE )?public\.' + re.escape(t) + r'\s+(TO|FROM) ([\w, ]+);', re.M)
    seen = False
    for f in PRE_LANE:
        for m in pat.finditer(open(os.path.join(MIGDIR, f), encoding='utf-8').read()):
            seen = True
            privs = {p.strip() for p in m.group(2).split(',')}
            for r in (x.strip() for x in m.group(4).split(',')):
                if r in g:
                    g[r] = (g[r] | privs) if m.group(1) == 'GRANT' else (set() if 'ALL' in privs else g[r] - privs)
    if not seen:
        assert not named_in_grants(t), ('a grant statement on the table that this replay does not read', t, named_in_grants(t))
        default_grants_withheld(t)
        return {'PUBLIC': '', 'mcp_reader': ''}
    for r, p in g.items():
        assert 'ALL' not in p, ('pre-lane table keeps a default grant to an API role', t, r)
    return {r: ','.join(C(p)) for r, p in g.items()}


# ------------------------------------------------------------------------------------------------ facts per stage
def anon_list(st):
    out = set(ANON9)
    for sig in st['dropped']:
        out.discard(sig)
    for sig, x in st['fn'].items():
        if sig.startswith('mcp_'):
            (out.add if ({'anon', 'PUBLIC'} & set(x['execute'])) else out.discard)(sig)
    return C(out)


LANE_NEW = {sig for v in VERSIONS for sig in per[v]['fn'] if not per[v]['state']['fn'][sig]['pre_lane']}
AUTH_PRE = [s for s in AUTH_FINAL_MEASURED if s not in LANE_NEW]


def auth_list(st):
    out = set(AUTH_PRE)
    for sig in st['dropped']:
        out.discard(sig)
    for sig, x in st['fn'].items():
        if sig.startswith('mcp_'):
            (out.add if ({'authenticated', 'PUBLIC'} & set(x['execute'])) else out.discard)(sig)
    return C(out)


def sweep_list(st):
    return C(sig for sig, x in st['fn'].items()
             if re.match(r'(ai_app_|_mcp_|_cloud_)', sig) and {'anon', 'authenticated', 'PUBLIC'} & set(x['execute']))


FN_ATTRS = ('md5', 'owner', 'security_definer', 'volatility', 'language', 'config', 'returns', 'strict', 'leakproof', 'parallel')
ANON_ID, AUTH_ID = 'anon-callable mcp_ functions', 'authenticated-callable mcp_ functions'
SWEEP_ID = 'ai_app_/_mcp_/_cloud_ functions executable by anon or authenticated'


def idx_keys(desc):
    return desc[desc.index(' (') + 2:desc.rindex(') partial=')]


def idx_want(st, k):
    """the index's want text; from IDX_KEYS_FROM on, the keys as pg_get_indexdef prints them"""
    d = st['idx'][k]
    if IDX_CREATED[k] < IDX_KEYS_FROM:
        return d
    keys_ = idx_keys(d).split(',') if '(' not in idx_keys(d) else None
    if keys_ is None:
        assert k in PREDICTED_INDEX_KEYS, ('an expression index key with no deparsed text in PREDICTED_INDEX_KEYS', k)
        return d.replace(f' ({idx_keys(d)}) partial=', f' ({PREDICTED_INDEX_KEYS[k]}) partial=')
    return d


for _k, _v in IDX_CREATED.items():
    assert _v >= IDX_KEYS_FROM or '(' not in idx_keys(state['idx'][_k]), \
        ('an expression index key before IDX_KEYS_FROM: the old reader drops it; move the boundary', _k, _v)


def policy_md5_facts(out, k):
    m = MEASURED_POLICY_MD5[k]
    out[f'policy {k} qual md5'] = ('policy qual md5', m['qual'])
    out[f'policy {k} with check md5'] = ('policy with check md5', m['check'] or '(none)')


def facts(st, keys):
    """id -> (kind, wanted value), for the objects named in keys, at state st."""
    out = {}
    for sig in keys['fn']:
        x = st['fn'].get(sig)
        out[f'function {sig} exists'] = ('function exists', 'true' if x else 'false')
        if x:
            for a in FN_ATTRS:
                out[f'function {sig} {a}'] = (f'function {a}', x[a])
            if x.get('last_def', '') >= RESULT_FROM:
                out[f'function {sig} result'] = ('function result', x['result'])
            for r in API_ROLES:
                out[f'function {sig} execute {r}'] = ('function execute api role', str(r in x['execute']).lower())
            out[f'function {sig} execute other roles'] = ('grants to other roles', ','.join(C(set(x['execute']) - set(API_ROLES) - {x['owner']})))
    for sig in keys['dropped']:
        out[f'function {sig} exists'] = ('function exists', 'true' if sig in st['fn'] else 'false')
    for t in keys['tables']:
        x = st['tables'][t]
        out[f'relation {t} kind'] = ('relation kind', x['kind'])
        out[f'relation {t} owner'] = ('relation owner', x['owner'])
        for r in API_ROLES:
            out[f'relation {t} grants {r}'] = ('relation grants api role', ','.join(C(x['privs'].get(r, ()))))
        out[f'relation {t} grants other roles'] = ('grants to other roles', ','.join(C(f'{r}:{p}' for r, ps in x['privs'].items()
                                                                                   if r not in API_ROLES for p in ps)))
        if x['kind'] == 'r' and t in keys.get('colgrants', ()):
            out[f'relation {t} column grants'] = ('relation column grants', '')
        if x['kind'] == 'r':
            out[f'relation {t} rls'] = ('relation rls', str(x['rls']).lower())
            out[f'relation {t} force_rls'] = ('relation force_rls', 'false')
            out[f'relation {t} triggers'] = ('relation triggers', ','.join(C(n for n, d in st['trg'].items() if d.split(' ')[0] == t)))
            out[f'relation {t} policies'] = ('relation policies', x['policies'])
            for pn in (x['policies'].split(',') if x['policies'] else []):
                out[f'policy {t}.{pn}'] = ('policy', st['pol'][f'{t}.{pn}']['value'])
                # the USING and WITH CHECK texts are MUST HOLD: a policy with the right name, command and roles but
                # another predicate must fail ('(none)' when the policy has none)
                if f'{t}.{pn}' in MEASURED_POLICY_MD5:
                    policy_md5_facts(out, f'{t}.{pn}')
                    continue
                out[f'policy {t}.{pn} qual'] = ('policy qual text', MEASURED_POLICY_DRYRUN[f'{t}.{pn}']['qual'])
                out[f'policy {t}.{pn} with check'] = ('policy with check text', MEASURED_POLICY_DRYRUN[f'{t}.{pn}']['with_check'] or '(none)')
            out[f'relation {t} columns'] = ('relation columns', x['columns'])
        else:
            out[f'relation {t} sequence type'] = ('relation sequence type', x['seqtype'])
    for t in keys['pretables']:
        g = PRE_GRANTS[t]
        for r in API_ROLES:
            if r not in g and 'PUBLIC' in g and 'anon' not in g:
                # default_grants_withheld: what the migrations took away
                for priv in C(set(PRE_WITHHELD[t].get(r, ())) | set(st.get('pre_revoked', {}).get(t, {}).get(r, ()))):
                    out[f'table {t} {priv} {r}'] = ('pre-lane table privilege withheld', 'false')
            elif r == 'service_role':
                out[f'table {t} grants service_role'] = (('pre-lane table grants api role' if t in st['sr_revoked'] else SERVICE_ROLE_EXCEPTION), '')
            else:
                out[f'table {t} grants {r}'] = ('pre-lane table grants api role', pre_grant_after(g[r], st.get('pre_revoked', {}).get(t, {}).get(r, ())))
        out[f'table {t} grants other roles'] = ('grants to other roles', '')
    for k in keys.get('prepol', []):
        # a policy on a table created before the lane, pinned by a lane migration that relies on it (PRE_LANE_POLICY_PINS)
        x = st['prepol'][k]
        out[f'policy {k}'] = ('policy', x['value'])
        out[f'policy {k} qual'] = ('policy qual text', x['qual'])
        out[f'policy {k} with check'] = ('policy with check text', x['with_check'] or '(none)')
    for k in keys.get('altpol', []):
        out[f'policy {k}'] = ('policy', st['altpol'][k]['value'])
        policy_md5_facts(out, k)
    for k in keys['cols']:
        out[f'column {k}'] = ('column', st['cols'][k])
    for k in keys['cons']:
        out[f'constraint {k}'] = ('constraint', st['cons'].get(k, '(absent)'))
        if k in st['cons'] and st['cons'][k].startswith('c '):
            out[f'constraint {k} definition'] = ('check definition text, must hold' if k in MUST_TEXT_CHECKS else 'check definition text', checkdef(st, k))
        if k in st['fkdelcols']:
            out[f'constraint {k} delete columns'] = ('foreign key delete columns', st['fkdelcols'][k])
        if k in st['cons'] and k in st['fkupd']:
            out[f'constraint {k} on update'] = ('foreign key update action', st['fkupd'][k])
    for k in keys['idx']:
        out[f'index {k}'] = ('index', idx_want(st, k))
        if st['idx'][k].endswith('partial=true'):
            out[f'index {k} predicate'] = ('index predicate text', PREDICATE_TEXT[k])
    for k in keys['cron']:
        x = st['cron'][k]
        out[f'cron job {k}'] = ('cron job', f"{x['schedule']} | {x['command']} | {x['username']} | active | this database")
    for v in keys['ledger']:
        out[f'ledger row {v}'] = ('ledger row', 'true')
    for name in keys.get('trg', []):
        out[f'trigger {name}'] = ('trigger', st['trg'].get(name, '(absent)'))
    out.update(full_trigger_facts(st['trg'], st.get('trg_when', {}), keys.get('trg', []), max(st['ledger'])))
    for name in keys.get('data', []):
        out[f'data {name}'] = ('data value', st['data'][name])
    out[ANON_ID] = ('anon-callable list', ', '.join(anon_list(st)))
    out[AUTH_ID] = ('authenticated-callable list', ', '.join(auth_list(st)))
    out[SWEEP_ID] = ('internal-prefix sweep', ', '.join(sweep_list(st)))
    for i, (kind, _) in out.items():
        assert_label(i, kind)
    return out


def keys_of(v):
    p = per[v]
    return {'fn': p['fn'], 'dropped': [d for d in p['dropped'] if d not in p['fn']], 'tables': p['tables'], 'cols': p['cols'],
            'cons': p['cons'], 'idx': p['idx'], 'cron': p['cron'], 'ledger': [v], 'pretables': p['pretables'], 'trg': p['trg'],
            'data': p['data'], 'prepol': p['prepol'], 'altpol': p['altpol'], 'colgrants': colgrant_tables(p['state'], p['tables'], v)}


# column-level grants (pg_attribute.attacl) on created tables: pinned (none, MUST HOLD) in every file of a stage from
# 20261203100000 on; the files before it keep the bytes they were applied with
COLGRANTS_FROM = '20261203100000'
EVENTS_FULL_FROM = '20270109100000'
colgrant_tables = lambda st, tables, last: [t for t in tables if st['tables'][t]['kind'] == 'r'] if last >= COLGRANTS_FROM else []


FINAL = per[LAST]['state']
PRE_GRANTS = {t: pre_lane_table_grants(t) for v in VERSIONS for t in per[v]['pretables']}
PRE_WITHHELD = {t: default_grants_withheld(t) for t, g in PRE_GRANTS.items() if 'anon' not in g}


def final_keys(versions, st):
    keys = {k: [] for k in ('fn', 'dropped', 'tables', 'cols', 'cons', 'idx', 'cron', 'ledger', 'pretables', 'trg', 'data', 'prepol', 'altpol')}
    for v in versions:
        for k, xs in keys_of(v).items():
            if k == 'colgrants':
                continue
            for x in xs:
                if k == 'fn' and x not in st['fn']:
                    k2 = 'dropped'
                elif k == 'dropped' and x in st['fn']:
                    k2 = 'fn'
                else:
                    k2 = k
                if x not in keys[k2]:
                    keys[k2].append(x)
    keys['cons'] = [c for c in keys['cons'] if c in st['cons']]
    keys['colgrants'] = colgrant_tables(st, keys['tables'], max(versions))
    if max(versions) >= FEATURE_TERM_FROM:
        keys['data'] = [FEATURE_TERM_NEW if n == FEATURE_TERM_OLD else n for n in keys['data']]
    return keys


FINAL_KEYS = final_keys(TEN_VERSIONS, FINAL)
# Named finals: postcheck-<name>.sql is the state after every lane version <= its last, in version order. New finals are
# appended, never renamed. The last final covers the highest version; every final below it is FROZEN: its bytes are
# pinned here (and in expected.json) and the generator stops if it would write them differently.
NAMED_FINALS = [('final-249', '20261123180000'), ('final-m1', '20261203100000'), ('final-m2', '20261203110000'),
                ('final-4273r', '20261207100000'), ('final-s3a1', '20261209100000'), ('final-s3a2', '20261209110000'),
                ('final-4268', '20261210100000'), ('final-4284r', '20261217100000'), ('final-4284w', '20261217110000'),
                ('final-4284c', '20261217120000'), ('final-s3b1', '20261220100000'), ('final-4271sw', '20261220120000'), ('final-x3', '20261220130000'),
                ('final-4276t1', '20261220150000'), ('final-4276t2', '20261220160000'), ('final-4276t3', '20261220170000'), ('final-4276t4', '20261220180000'),
                ('final-4276t5', '20261220190000'), ('final-4276tc', '20261220200000'),
                ('final-4275f1', '20261221100000'), ('final-4275f2', '20261221110000'),
                ('final-4275f3', '20261221115000'), ('final-4276t6', '20261229110000'),
                ('final-4295w1', '20261231100000'),
                ('final-4297p1', '20270101100000'), ('final-4293p2b', '20270102100000'),
                ('final-4275trim', '20270103100000'), ('final-4297p2', '20270105100000'),
                ('final-4294p1', '20270106100000'), ('final-4294p2', '20270108100000'),
                ('final-4297n', '20270109100000'), ('final-4305', '20270110100000'), ('final-4306', '20270111100000')]
FROZEN = {'final': '0018705570b43fbb83bd4f3006379436', 'final-249': '009878b2f45895b40c95b8f7524e047f',
          'final-m1': '53e349bb6303df75e7f900291de287b6', 'final-m2': 'a57eb4d59ec1b591e9e79f00b247188f',
          'final-4273r': '56a66fc967dd610b9b32d32f069efddf', 'final-s3a1': '4099e0084fa460f38d8e52c3dc2f5716',
          'final-s3a2': '9df1362dbb368a7626509de6663341b9', 'final-4268': '5d92fe7a58188dc60198d71af9fb3e16',
          'final-4284r': '50ff3f8bb80d3f58691f5a6e9931310f', 'final-4284w': 'c3a31ac91dcfbf3058a15c5816c3f1c0',
          'final-4284c': '8fcb3adee2d2a785b05a5fc7beee9e21', 'final-s3b1': '83285a744430bb50a48410c899978a96',
          'final-4271sw': 'a9f1301c4323db4afd2be9a7b96c4c0a', 'final-x3': '74372cee98ffef51777f0f5c7f2ff64a',
          'final-4276t1': 'a6afccbbe18fbb5c92355c0e40f3c091', 'final-4276t2': '7152fe365578ec1761e32402c23ba796', 'final-4276t3': 'cdb8dc1c4a59f4247ada808611b9d97b',
          'final-4276t4': '02944728f7c6769cdbeca7a64269b60f', 'final-4276t5': 'c9f541d685db2081ae81e29be1526e92',
          'final-4276tc': '6bc4cdb0f60960467ca39383967b2781',
          'final-4275f1': '92e7449c6ce5ceb7a7168121bbc1bf92', 'final-4275f2': '57ae47036ca297fdb8bd9fbbb8fdaa7e',
          'final-4275f3': '6cd4a1863b1915a91ae19bcdbaa76a23', 'final-4276t6': 'a18cf43f75637f9196875ba089fa2339',
          'final-4295w1': 'b7bd455d295f977c04b737151ccf8ae1', 'final-4297p1': 'b65d9afe83ffc0d86ec7964acf72fefc',
          'final-4293p2b': 'c0f8be9fed74b8769393ab2b60e8065e', 'final-4275trim': 'c74a4a8def212ed493885ef489acabd8',
          'final-4297p2': '2720f4b7547fcc6430562a3b34fa5c3f', 'final-4294p1': 'fe5f076ba57edcb955c6f5689d111fa0',
          'final-4294p2': '0f48335510d6f847b3398124ae184411', 'final-4297n': 'f37d79a98821d02be4a845d11754bfc3',
          'final-4305': '7bfcb4de2f9a3b24d1a07ce24c1039b5'}
FINAL_TEXT = {'final-249': 'the 2.49 final.', 'final-m1': 'the named final final-m1.', 'final-m2': 'the named final final-m2.',
              'final-4273r': 'the named final final-4273r.', 'final-s3a1': 'the named final final-s3a1.',
              'final-s3a2': 'the named final final-s3a2.', 'final-4268': 'the named final final-4268.', 'final-s3b1': 'the named final final-s3b1.',
              'final-4284r': 'the named final final-4284r.', 'final-4284w': 'the named final final-4284w.',
              'final-4284c': 'the named final final-4284c.', 'final-4271sw': 'the named final final-4271sw.',
              'final-x3': 'the named final final-x3.',
              'final-4276t1': 'the named final final-4276t1.', 'final-4276t2': 'the named final final-4276t2.',
              'final-4276t3': 'the named final final-4276t3.', 'final-4276t4': 'the named final final-4276t4.',
              'final-4276t5': 'the named final final-4276t5.', 'final-4276tc': 'the named final final-4276tc.',
              'final-4275f1': 'the named final final-4275f1.',
              'final-4275f2': 'the named final final-4275f2.', 'final-4275f3': 'the named final final-4275f3.',
              'final-4276t6': 'the named final final-4276t6.',
              'final-4295w1': 'the named final final-4295w1.',
              'final-4297p1': 'the named final final-4297p1.', 'final-4293p2b': 'the named final final-4293p2b.',
              'final-4275trim': 'the named final final-4275trim.', 'final-4297p2': 'the named final final-4297p2.',
              'final-4294p1': 'the named final final-4294p1.', 'final-4294p2': 'the named final final-4294p2.',
              'final-4297n': 'the named final final-4297n.', 'final-4305': 'the named final final-4305.',
              'final-4306': 'the named final final-4306.'}
assert [n for n, _ in NAMED_FINALS][0] == F249 and [l for _, l in NAMED_FINALS] == sorted({l for _, l in NAMED_FINALS})
assert NAMED_FINALS[-1][1] == VERSIONS[-1], ('the last named final does not cover the highest version; append a final', VERSIONS[-1])
assert set(FROZEN) == {'final'} | {n for n, l in NAMED_FINALS if l < VERSIONS[-1]}, 'every final below the highest version is frozen'
FINAL_LAST = {'final': LAST, **dict(NAMED_FINALS)}
FINALS = {'final': (FINAL, FINAL_KEYS)}
for _n, _l in NAMED_FINALS:
    FINALS[_n] = (per[_l]['state'], final_keys([v for v in VERSIONS if v <= _l], per[_l]['state']))
stage_of = lambda k: FINALS[k][0] if k in FINALS else per[k]['state']
keys_at = lambda k: FINALS[k][1] if k in FINALS else keys_of(k)

WANT = {v: facts(per[v]['state'], keys_of(v)) for v in VERSIONS}
for _k, (_st, _keys) in FINALS.items():
    WANT[_k] = facts(_st, _keys)
ALL_KINDS = sorted({kind for w in WANT.values() for kind, _ in w.values()})
assert set(REPORT_ONLY) <= set(ALL_KINDS), set(REPORT_ONLY) - set(ALL_KINDS)

# consistency with what the lane measured on the test project
assert anon_list(FINAL) == C(FINAL17), (anon_list(FINAL), FINAL17)
assert auth_list(FINAL) == C(AUTH_FINAL_MEASURED), auth_list(FINAL)
assert sweep_list(FINAL) == []
assert set(MEASURED_CHECKDEF) == {k for k in FINAL['cons'] if FINAL['cons'][k].startswith('c ') and k in FINAL_KEYS['cons']}, \
    set(MEASURED_CHECKDEF) ^ {k for k in FINAL['cons'] if FINAL['cons'][k].startswith('c ')}
for k, text in MEASURED_CHECKDEF.items():  # the measured text holds exactly the literal set the migration wrote
    assert C(set(lits_ordered(text))) == check_literals(FINAL['conexpr'][k]), k
for k, text in {**PREDICTED_CHECKDEF, **MEASURED_CHECKDEF_DRYRUN}.items():  # each text holds exactly the literal set the migration wrote
    assert C(set(lits_ordered(text))) == check_literals(stage_of(VERSIONS[-1])['conexpr'][k]), k
assert {k for k in stage_of(VERSIONS[-1])['cons'] if stage_of(VERSIONS[-1])['cons'][k].startswith('c ')
        and k not in FINAL['cons']} == set(PREDICTED_CHECKDEF) | set(MEASURED_CHECKDEF_DRYRUN), 'a later CHECK without a predicted or measured text'
# the measured policies are exactly the lane's policies, with the command and roles the parser read
_LAST_ST = stage_of(VERSIONS[-1])
assert not set(MEASURED_POLICY_MD5) & set(MEASURED_POLICY_DRYRUN)
assert set(MEASURED_POLICY_DRYRUN) | set(MEASURED_POLICY_MD5) == set(_LAST_ST['pol']) | set(_LAST_ST['altpol']), \
    (set(MEASURED_POLICY_DRYRUN) | set(MEASURED_POLICY_MD5)) ^ (set(_LAST_ST['pol']) | set(_LAST_ST['altpol']))
for _v in VERSIONS:
    for k, x in {**per[_v]['state']['pol'], **per[_v]['state']['altpol']}.items():
        if k in MEASURED_POLICY_MD5:
            m = MEASURED_POLICY_MD5[k]
            got = (md5(ws(x['using'])), md5(ws(x['check'])) if x['check'] else None)
            assert got == (m['using'], m['with_check']), ('the policy text is not the one that was measured: measure it again', _v, k, got)
# every body a kit's post-check holds as unchanged is in the finals too: written by a selected migration, or on
# RELIED_BODIES (the first versions of two finals missed one and two of them)
_unchanged = 0
for _v, _p in KIT_POSTCHECKS.items():
    for m in re.finditer(r"\('(?:pinned [^']+|[^'\n]+ unchanged)', [^\n]*?to_regprocedure\('public\.([^']+)'\)[^\n]*?'([0-9a-f]{32})'", rd(_p)):
        _name, _args = m.group(1)[:-1].split('(', 1)
        _sig, _st = sig_of(_name, [ctype(a) for a in commas(_args)]), per[_v]['state']
        _have = _st['fn'][_sig]['md5'] if _sig in _st['fn'] else _st['data'].get(f'body md5 of {_sig}')
        assert _have == m.group(2), ('a body the kit holds as unchanged is not in the finals: add it to RELIED_BODIES', _v, _sig, _have)
        _unchanged += 1
assert _unchanged == 37, ('the unchanged terms of the kit post-checks no longer read as expected', _unchanged)
# BACKLOG-4293: the EXECUTE and table grants of the model against what the groups kits' own post-checks require (their
# answers on the test database were green): a wrong grant replay is red here, before any database sees the file
# a signature as the model spells it (timestamptz -> timestamp with time zone)
nsig = lambda s_: sig_of(s_.split('(', 1)[0], [ctype(a) for a in commas(s_.split('(', 1)[1][:-1])])
_kit = {'exact': 0, 'table': 0, 'mode': 0, 'execute': 0, 'body': 0, 'no privilege': 0, 'other': 0, 'owner': 0, 'settings': 0}
for _v, _p in KIT_POSTCHECKS.items():
    for _l in rd(_p).split('\n'):
        m = re.match(r"\s*\('(\w+) exact grants', pg_catalog\.to_(regprocedure|regclass)\('public\.([^']+)'\) IS NOT NULL .* = ARRAY\[(.*?)\]::text\[\]\)", _l)
        if m:
            want_ = C(re.findall(r"'([^']+)'", m.group(4)))
            if m.group(2) == 'regclass':
                got = C(f'{r}:{p}' for r, ps in _LAST_ST['tables'][m.group(3)]['privs'].items() for p in ps)
                _kit['table'] += 1
            else:
                x = _LAST_ST['fn'][sig_of(m.group(1), [ctype(a) for a in commas(m.group(3).split('(', 1)[1][:-1])])]
                got = C(f'{r}:EXECUTE' for r in set(x['execute']) - {x['owner']})
                _kit['exact'] += 1
            assert got == want_, ("grants of the model differ from the kit's post-check", _v, m.group(1), got, want_)
        m = re.match(r"\s*\('(\w+) mode and grants', .*has_function_privilege\('authenticated', pg_catalog\.to_regprocedure\('public\.([^']+)'\), 'EXECUTE'\) = (true|false)"
                     r" AND NOT has_function_privilege\('anon', ", _l)
        if m:
            x = _LAST_ST['fn'][m.group(2)]
            got = ('PUBLIC' in x['execute'], 'anon' in x['execute'], 'authenticated' in x['execute'])
            assert got == (False, False, m.group(3) == 'true'), ("grants of the model differ from the kit's post-check", _v, m.group(1), got)
            _kit['mode'] += 1
        # the kit of 20270103100000 has one line per function and role; every kit pins the body md5 of each function it writes
        m = re.match(r"\s*\('public\.(\S+\)) execute (\w+)', has_function_privilege\(.*'EXECUTE'\) = (true|false)\)", _l)
        if m:
            got = ('PUBLIC' if m.group(2) == 'public' else m.group(2)) in _LAST_ST['fn'][m.group(1)]['execute']
            assert got == (m.group(3) == 'true'), ("grants of the model differ from the kit's post-check", _v, m.group(1), m.group(2), got)
            _kit['execute'] += 1
        # the kit of 20270108100000: every grantee but the owner; the owner of each function
        m = re.match(r"\s*\('\w+ exact grants', \(SELECT coalesce\(array_agg.*?to_regprocedure\('public\.([^']+)'\).* = ARRAY\[(.*?)\]::text\[\]\)", _l)
        if m:
            x = _LAST_ST['fn'][nsig(m.group(1))]
            got, want_ = C(f'{r}:EXECUTE' for r in set(x['execute']) - {x['owner']}), C(re.findall(r"'([^']+)'", m.group(2)))
            assert got == want_, ("grants of the model differ from the kit's post-check", _v, m.group(1), got, want_)
            _kit['exact'] += 1
        m = re.match(r"\s*\('\w+ owner mode config', .*?pg_get_userbyid\(p\.proowner\) = '(\w+)' .*to_regprocedure\('public\.([^']+)'\)\)", _l)
        if m:
            assert _LAST_ST['fn'][nsig(m.group(2))]['owner'] == m.group(1), ("the owner of the model differs from the kit's post-check", _v, m.group(2))
            _kit['owner'] += 1
        # the kit of 20270109100000: every setting of each function (as a set); the queue closed to every role but its owner, row
        # security on, no policy; the one trigger of the history table (tgtype 5 = after insert, for each row)
        m = re.match(r"\s*\('\w+ owner mode config', .* p\.proconfig (?:<@|=) ARRAY\[(.*?)\] FROM .*to_regprocedure\('public\.([^']+)'\)\)", _l)
        if m:
            got, want_ = _LAST_ST['fn'][nsig(m.group(2))]['config'].split(','), re.findall(r"'([^']+)'", m.group(1))
            assert C(got) == C(want_), ("the settings of the model differ from the kit's post-check", _v, m.group(2), got, want_)
            _kit['settings'] += 1
        if re.match(r"    \('[\w ]+: row security, no policy, no API role', ", _l):
            t_ = re.search(r"to_regclass\('public\.(\w+)'\)", _l).group(1)
            x = _LAST_ST['tables'][t_]
            assert x['rls'] and not any(x['privs'].values()) and not [k for k in _LAST_ST['pol'] if k.startswith(t_ + '.')], \
                ("the queue of the model is not closed as the kit's post-check requires", _v, x)
            _kit['other'] += 1
        if _l.startswith("    ('the trigger: after insert, each row, enabled, the only one', "):
            m = re.search(r"t\.tgname = '(\w+)' AND t\.tgtype = 5 .*to_regprocedure\('public\.(\w+)\(\)'\)\) FROM .*to_regclass\('public\.(\w+)'\)", _l)
            got = {n: d for n, d in _LAST_ST['trg'].items() if d.split(' ')[0] == m.group(3)}
            assert list(got) == [m.group(1)] and 'after insert' in got[m.group(1)] and m.group(2) in got[m.group(1)] and _LAST_ST['trg_when'][m.group(1)] == 'none', \
                ("the trigger of the model differs from the kit's post-check", _v, got)
            _kit['other'] += 1
        # the kit of 20270111100000: each trigger's definition starts and ends as the model's trigger does; the last one after a change; the job
        m = re.match(r"\s*\('the trigger (\w+)', \(SELECT replace\(pg_catalog\.pg_get_triggerdef\(t\.oid\).* AND t\.tgenabled = 'O'\) = '((?:[^']|'')*)'\)", _l)
        if m:
            t_, timing_, *ev_, level_, fn_, on_ = _LAST_ST['trg'][m.group(1)].split(' ')
            assert m.group(2).replace("''", "'") == TRIGGER_DEFS[m.group(1)] == _LAST_ST['data'][f'definition of trigger {m.group(1)}'] and on_ == 'enabled' and re.fullmatch(
                re.escape(f"CREATE TRIGGER {m.group(1)} {timing_.upper()} {' '.join(ev_).upper()} ON {t_} FOR EACH {level_.upper()} ") + r'WHEN \(\(.+\)\) ' + re.escape(f'EXECUTE FUNCTION {fn_}'),
                TRIGGER_DEFS[m.group(1)]) and _LAST_ST['trg_when'][m.group(1)] == 'present', ("the trigger of the model differs from the kit's post-check", _v, m.group(1), _LAST_ST['trg'][m.group(1)])
            _kit['other'] += 1
        m = re.match(r"\s*\('the deactivation trigger is the last one after an update', .*to_regclass\('public\.(\w+)'\).* >= '(\w+)'\)", _l)
        if m:
            _after = [n for n, x in older_table_triggers(m.group(1), _v).items() if x == 'after']
            assert C(_after)[-1] == m.group(2) == _LAST_ST['data'][f'last after trigger of {m.group(1)}'], ('the last trigger after a change', _v, C(_after))
            _kit['other'] += 1
        m = re.match(r"\s*\('the job', .*j\.schedule = '([^']+)' AND j\.command = '([^']+)' AND j\.active\) FROM cron\.job j WHERE j\.jobname = '([\w-]+)'", _l)
        if m:
            x = _LAST_ST['cron'][m.group(3)]
            assert (x['schedule'], x['command']) == m.groups()[:2], ("the job of the model differs from the kit's post-check", _v, m.group(3), x)
            _kit['other'] += 1
        # the kit of 20270106100000: EXECUTE per function and role; no privilege on the table and its sequence; the job; the outcomes
        m = re.match(r"\s*\('\w+ execute (\w+)', has_function_privilege\('\w+', pg_catalog\.to_regprocedure\('public\.([^']+)'\)::oid, 'EXECUTE'\) = (true|false)\)", _l)
        if m:
            got = ('PUBLIC' if m.group(1) == 'public' else m.group(1)) in _LAST_ST['fn'][nsig(m.group(2))]['execute']
            assert got == (m.group(3) == 'true'), ("grants of the model differ from the kit's post-check", _v, m.group(2), m.group(1), got)
            _kit['execute'] += 1
        m = re.match(r"\s*\('(\w+) no privilege (\w+)', NOT (?:has_(table|sequence)_privilege|EXISTS )\(", _l)
        if m:
            t_, r_ = m.group(1), 'PUBLIC' if m.group(2) == 'public' else m.group(2)
            if m.group(3) == 'sequence':
                got = '' if r_ == 'service_role' and t_ in _LAST_ST['sr_revoked'] else pre_grant_after(
                    pre_lane_table_grants(t_).get(r_, 'ALL'), _LAST_ST['pre_revoked'].get(t_, {}).get(r_, ()))
            else:
                got = ','.join(C(_LAST_ST['tables'][t_]['privs'].get(r_, ())))
            assert got == '', ("grants of the model differ from the kit's post-check", _v, t_, r_, got)
            _kit['no privilege'] += 1
        m = re.match(r"\s*\('cron job ([\w-]+)', .*j\.schedule = '([^']+)' AND j\.command = '([^']+)'", _l)
        if m:
            x = _LAST_ST['cron'][m.group(1)]
            assert (x['schedule'], x['command']) == m.groups()[1:], ("the job of the model differs from the kit's post-check", _v, m.group(1), x)
            _kit['other'] += 1
        m = re.match(r"\s*\('cloud_deal_history outcomes', .* = '(CHECK .*)'\),$", _l)
        if m:
            assert m.group(1).replace("''", "'") == checkdef(_LAST_ST, 'cloud_deal_history.cloud_deal_history_outcome_check'), ('the outcome text is not the one the kit reads', _v)
            _kit['other'] += 1
        for _rx in (r"\s*\('claim body', .*to_regprocedure\('public\.(?P<sig>[^']+)'\)\) = '(?P<md5>[0-9a-f]{32})'\)",
                    r"\s*\('\w+ body owner invoker config', .*?'(?P<md5>[0-9a-f]{32})'.*?to_regprocedure\('public\.(?P<sig>[^']+)'\)",
                    r"\s*\('\w+ body', .*to_regprocedure\('public\.(?P<sig>[^']+)'\)\) IS NOT DISTINCT FROM '(?P<md5>[0-9a-f]{32})'\)"):
            m = re.match(_rx, _l)
            if m:
                assert _LAST_ST['fn'][nsig(m.group('sig'))]['md5'] == m.group('md5'), ("a body of the model differs from the kit's post-check", _v, m.group('sig'))
                _kit['body'] += 1
assert _kit == {'exact': 40, 'table': 2, 'mode': 5, 'execute': 52, 'body': 54, 'no privilege': 7, 'other': 11, 'owner': 43, 'settings': 43}, ('the kit post-checks no longer read as expected', _kit)
for k, x in MEASURED_POLICY_DRYRUN.items():
    # the transcription matches the migration: the USING text the parser read is the text the catalogue deparsed, and
    # that deparse is the measured text (whitespace collapsed; both PostgreSQL 17)
    assert ws(x['source']) == ws(stage_of(VERSIONS[-1])['pol'][k]['using']), ('policy USING differs from the migration', k)
    assert ws(x['source_deparsed']) == ws(x['qual']), ('measured policy USING is not the deparse of the migration text', k)
    assert x['with_check'] is None, ('WITH CHECK measured but not parsed', k)
    assert stage_of(VERSIONS[-1])['pol'][k]['value'] == f"{POLCMD_CATALOG[x['cmd']]} to {x['roles']} {'permissive' if x['permissive'] else 'restrictive'}", k
# a pinned pre-lane policy: its command and roles are those of the CREATE POLICY in the pre-lane file it names, and its
# USING (comments out, whitespace ignored) is the same text as a lane policy USING whose measured deparse is the pinned qual
for _v, _pins in PRE_LANE_POLICY_PINS.items():
    for k, x in _pins.items():
        _t, _pn = k.split('.', 1)
        _src = re.sub(r'/\*.*?\*/', '', rd(f"supabase/migrations/{x['source_file']}"), flags=re.S)
        _m = [mm for mm in re.finditer(r'CREATE POLICY (\w+) ON public\.(\w+)\s+FOR (\w+) TO (\w+) USING (\(.*?\));', _src, re.S)
              if mm.group(1) == _pn and mm.group(2) == _t]
        assert len(_m) == 1 and x['value'] == f"{_m[0].group(3).lower()} to {_m[0].group(4)} permissive", ('pre-lane policy command or roles', k)
        assert any(re.sub(r'\s+', '', y['source']) == re.sub(r'\s+', '', _m[0].group(5)) and y['qual'] == x['qual'] and y['with_check'] is None
                   for y in MEASURED_POLICY_DRYRUN.values()), ('pre-lane policy USING is not a measured deparse', k)
        assert x['with_check'] is None and _pn not in _src.split(_m[0].group(0), 1)[1], ('pre-lane policy changed later in its file', k)
        assert not any(re.search(r'POLICY\s+' + _pn + r'\b', rd(f'supabase/migrations/{f}')) for f in MIGS), ('pinned pre-lane policy changed by the lane', k)
assert set(MEASURED_PREDICATE_DRYRUN) == {i for i, d in stage_of(VERSIONS[-1])['idx'].items() if d.endswith('partial=true')} - set(MEASURED_PREDICATE) - set(PREDICTED_PREDICATE)
_apply100 = rd('supabase/tests/backlog-4263/apply-20261118100000.sql').replace("''", "'")
assert checkdef(per[FIRST]['state'], 'mcp_call_log.mcp_call_log_tool_check') in _apply100, 'rebuilt 100000 tool CHECK text differs from the PR-1 apply file'
known = {'_mcp_r_list_all_deals(text,date,date,uuid)': '6ea286c67274464080b19fa439b5d9ac',
         'mcp_list_all_deals(text,bytea,text,text,text,text,text)': '5b12fa79e9f010af2c7c8752f23d3c9c'}
for v, sig, k in (('20261118190000', 'mcp_register_client(text,text,text,text[],bytea)', 'register_md5_after'),
                  ('20261118190000', 'mcp_refresh(text,bytea,text,text,bytea,bytea)', 'refresh_md5_after'),
                  ('20261118190000', '_mcp_prune_unused_clients()', 'cleanup_md5')):
    known[sig + '@' + v] = json.loads(rd('supabase/tests/backlog-4263-bounds/catalog-facts.json'))[k]
for k, want in known.items():
    sig, _, v = k.partition('@')
    got = per[v or FIRST]['state']['fn'][sig]['md5']
    assert got == want, (k, got, want)


def predicted_diffs(k, j, must_only=True):
    """ids of postcheck k whose wanted value differs in the state right after migration j."""
    st = stage_of(j)
    now = facts(st, keys_at(k))
    gone = {i.rsplit(' ', 1)[0] for i in WANT[k] if i.endswith(' exists') and now.get(i, (0, ''))[1] == 'false' and WANT[k][i][1] == 'true'}
    bad = [i for i, (kind, w) in WANT[k].items() if (i not in now or now[i][1] != w) and (label(kind) == 'MUST HOLD') == must_only]
    return [i for i in bad if not (i.startswith('function ') and not i.endswith(' exists')
                                   and any(i.startswith(g + ' ') for g in gone))]


predicted_failures = predicted_diffs
PRED = {k: {j: predicted_diffs(k, j) for j in VERSIONS if j > k} for k in VERSIONS}
# what report_only returns on keepr-test where nothing else differs: the service_role grants on pre-lane tables
# plus, for a file run after later migrations, the report-only pins those migrations changed (the tool CHECK text)
TEST_REPORT = {k: sorted({i for i, (kind, _) in WANT[k].items() if kind == SERVICE_ROLE_EXCEPTION}
                         | set(predicted_diffs(k, 'final', must_only=False) if k != 'final' else [])) for k in ['final'] + TEN_VERSIONS}
LAST_FINAL = NAMED_FINALS[-1][0]
# a later version, or a named final, is compared with the first named final at or after it
final_of = lambda k: k if k in FINAL_LAST and k != 'final' else next(n for n, l in NAMED_FINALS if l >= k)
for k in [v for v in VERSIONS if v not in TEN_VERSIONS] + [n for n, _ in NAMED_FINALS]:
    TEST_REPORT[k] = sorted({i for i, (kind, _) in WANT[k].items() if kind == SERVICE_ROLE_EXCEPTION}
                            | set(predicted_diffs(k, final_of(k), must_only=False) if k != final_of(k) else []))

SUPERSEDED = {}
for k in VERSIONS:
    for i in predicted_diffs(k, LAST_FINAL):
        if i.endswith(' md5'):
            sig = i[len('function '):-len(' md5')]
            later = [j for j in VERSIONS if j > k and sig in per[j]['fn']]
            assert later and WANT[k][i][1] in rd(per[later[0]]['file']), ('superseded body md5 not required by the replacing migration', k, sig)
            SUPERSEDED[f'{k} {sig}'] = {'md5': WANT[k][i][1], 'pre_check_of': later[0]}

PRE_LANE_PREFIXED = {}
for sig, x in FINAL['fn'].items():
    name = sig.split('(')[0]
    if re.match(r'(ai_app_|_mcp_|_cloud_)', name) and x['pre_lane']:
        hits = [f[:14] for f in PRE_LANE if re.search(r'^REVOKE ALL ON FUNCTION public\.' + re.escape(name) + r'\([^)]*\) FROM PUBLIC, anon, authenticated',
                                                       open(os.path.join(MIGDIR, f), encoding='utf-8').read(), re.M)]
        assert hits, ('pre-lane prefixed function with no pre-lane revoke', sig)
        PRE_LANE_PREFIXED[sig] = hits


# ------------------------------------------------------------------------------------------------ SQL
def values(name, cols, rows):
    n = len(cols.split(','))
    if rows:
        return f"{name}({cols}) AS (VALUES\n    " + ',\n    '.join(rows) + ')'
    return f"{name}({cols}) AS (SELECT {', '.join(['NULL::text'] * n)} WHERE false)"


row = lambda *xs: '(' + ', '.join(lit(x) for x in xs) + ')'


def render(k):
    keys = keys_at(k)
    want = {i: w for i, (_, w) in WANT[k].items()}
    st = stage_of(k)
    fn_rows, fx_rows = [], []
    for sig in keys['fn']:
        fn_rows.append(row('public.' + sig, *[want[f'function {sig} {a}'] for a in FN_ATTRS]))
        for r in API_ROLES:
            fx_rows.append(row('public.' + sig, r, want[f'function {sig} execute {r}'], 'function execute api role'))
        fx_rows.append(row('public.' + sig, '*', want[f'function {sig} execute other roles'], 'grants to other roles'))
    gone_rows = [row('public.' + s) for s in keys['dropped']]
    rel_rows, rx_rows = [], []
    for t in keys['tables']:
        x = st['tables'][t]
        rel_rows.append(row(t, x['kind'], x['owner'], str(x.get('rls', False)).lower(), x.get('columns', ''), x.get('seqtype', '')))
        for r in API_ROLES:
            rx_rows.append(row(t, 'relation', r, want[f'relation {t} grants {r}'], 'relation grants api role'))
        rx_rows.append(row(t, 'relation', '*', want[f'relation {t} grants other roles'], 'grants to other roles'))
    for t in keys['pretables']:
        for r in (x for x in API_ROLES if f'table {t} grants {x}' in WANT[k]):
            rx_rows.append(row(t, 'table', r, WANT[k][f'table {t} grants {r}'][1], WANT[k][f'table {t} grants {r}'][0]))
        rx_rows.append(row(t, 'table', '*', '', 'grants to other roles'))
    col_rows = [row(c.split('.')[0], c.split('.')[1], want['column ' + c]) for c in keys['cols']]
    con_rows = [row(c.split('.')[0], c.split('.')[1], want['constraint ' + c]) for c in keys['cons']]
    cdef_rows = [row(c.split('.')[0], c.split('.')[1], want[f'constraint {c} definition']) for c in keys['cons']
                 if f'constraint {c} definition' in want and c not in MUST_TEXT_CHECKS]
    idx_rows = [row(i, want['index ' + i]) for i in keys['idx'] if IDX_CREATED[i] < IDX_KEYS_FROM]
    idxk_rows = [row(i, want['index ' + i]) for i in keys['idx'] if IDX_CREATED[i] >= IDX_KEYS_FROM]
    fres_rows = [row('public.' + sig, want[f'function {sig} result']) for sig in keys['fn'] if f'function {sig} result' in want]
    pred_rows = [row(i, want[f'index {i} predicate']) for i in keys['idx'] if f'index {i} predicate' in want]
    cron_rows = [row(j, want['cron job ' + j]) for j in keys['cron']]
    led_rows = [row(v) for v in keys['ledger']]
    trg_rows = [row(n, want['trigger ' + n].split(' ')[0], want['trigger ' + n]) for n in keys.get('trg', [])]
    dat_rows = [row(n, want['data ' + n]) for n in keys.get('data', [])]
    anon_rows = [row('public.' + s) for s in anon_list(st)]
    auth_rows = [row('public.' + s) for s in auth_list(st)]
    sweep_rows = [row('public.' + s) for s in sweep_list(st)]
    rule_rows = [f"({lit(kind)}, {'false' if kind in REPORT_ONLY else 'true'})" for kind in ALL_KINDS
                 if kind not in NEW_KINDS or any(kd == kind for kd, _ in WANT[k].values())]
    n_must = sum(1 for kind, _ in WANT[k].values() if label(kind) == 'MUST HOLD')
    n_rep = len(WANT[k]) - n_must
    head = f"""-- postcheck-{k}.sql  (generated by {REL}/gen.py; do not hand-edit)
-- """ + (f"""State right after migration {per[k]['file']}
--   (migration file md5 {per[k]['file_md5']}). Run it right after that migration, before the next one.""" if k not in FINALS else
           """State after all ten migrations 20261118100000 .. 20261118190000 (each object at its latest definition).""" if k == 'final' else
           f"""State after every lane migration through {FINAL_LAST[k]} (each object at its latest definition); {FINAL_TEXT[k]}""") + f"""
-- Read-only: one SELECT over pg_catalog, cron.job and supabase_migrations.schema_migrations.
-- Returns one row (postcheck, report_only). postcheck = 'ok' when every MUST HOLD assertion holds; report_only lists the
-- differences of the REPORT ONLY assertions ('' when none). A MUST HOLD difference fails with:
--   invalid input syntax for type integer: "POSTCHECK {k} FAILED: <id>: want <x>, got <y> | ... || REPORT ONLY: ..."
-- Assertions: {n_must} MUST HOLD, {n_rep} REPORT ONLY (labels: the rule CTE; README.md).
"""
    ctes = [values('fn', 'sig, md5, owner, secdef, vol, lang, config, ret, strict, leak, par', fn_rows),
            values('fx', 'sig, role, want, kind', fx_rows),
            values('gone', 'sig', gone_rows),
            values('rel', 'name, kind, owner, rls, cols, seqtype', rel_rows),
            values('rx', 'name, src, role, want, kind', rx_rows),
            values('col', 'tbl, name, want', col_rows),
            values('con', 'tbl, name, want', con_rows),
            values('cdef', 'tbl, name, want', cdef_rows),
            values('idx', 'name, want', idx_rows),
            values('ipred', 'name, want', pred_rows),
            values('job', 'name, want', cron_rows),
            values('led', 'version', led_rows),
            values('anon_want', 'sig', anon_rows),
            values('auth_want', 'sig', auth_rows),
            values('sweep_want', 'sig', sweep_rows),
            'rule(kind, must) AS (VALUES\n    ' + ',\n    '.join(rule_rows) + ')',
            CHECKS]
    # triggers and data values: only in the files that pin one (the other files stay as they were)
    if trg_rows or dat_rows:
        ctes.insert(-2, values('trg', 'name, tbl, want', trg_rows))
        ctes.insert(-2, values('dat', 'name, want', dat_rows))
        names = [n for n in keys.get('data', [])]
        case = 'CASE d.name ' + ' '.join(f'WHEN {lit(n)} THEN {DATA_EXPR[n]}' for n in names) + ' END' if names else 'NULL::text'
        # a file that pins a trigger with several events or UPDATE OF columns reads every event back (EVENTS_FULL);
        # the others keep the single-event reading they were applied with (their bytes are on record)
        full = any(i.startswith('trigger list ') for i in want)
        # one other event than UPDATE needs the full reading too, without the list and WHEN rows; from EVENTS_FULL_FROM on every file
        # has it, also one that pins no trigger (the earlier files keep their bytes)
        full_events = full or k not in FINALS and k >= EVENTS_FULL_FROM or not all(single_reader_reads(want['trigger ' + n]) for n in keys.get('trg', []))
        extra = EXTRA_CHECKS.replace(EVENTS_SINGLE, EVENTS_FULL) if full_events else EXTRA_CHECKS
        if full:
            lists = [(i[len('trigger list '):], w) for i, w in want.items() if i.startswith('trigger list ')]
            whens = [(i[len('trigger when '):], want['trigger ' + i[len('trigger when '):]].split(' ')[0], w)
                     for i, w in want.items() if i.startswith('trigger when ')]
            assert lists and whens, k
            extra += FULL_TRIGGER_CHECKS.replace('@@LISTS@@', ',\n            '.join(row(*x) for x in lists)).replace(
                '@@WHENS@@', ',\n            '.join(row(*x) for x in whens))
        ctes[-1] = CHECKS[:-1] + extra.replace('@@DATA_CASE@@', case) + ')'
    # 20261203100000 on: policies, delete columns, column grants; and the trigger and policy name lists of the created
    # tables read from the rel CTE when one is not empty (the earlier files keep the fixed empty want)
    pols = [i[len('policy '):] for i in want if i.startswith('policy ') and not i.endswith((' qual', ' with check', ' qual md5', ' with check md5'))]
    new = ''
    if pols:
        rows_of = lambda ps, suffix: ',\n            '.join(row(*p.split('.', 1), want[f'policy {p}{suffix}']) for p in ps)
        text_, hashed = [p for p in pols if f'policy {p} qual' in want], [p for p in pols if f'policy {p} qual md5' in want]
        assert C(text_ + hashed) == C(pols), k
        new += POLICY_CHECKS.replace('@@POLS@@', rows_of(pols, ''))
        if text_:
            new += POLICY_TEXT_CHECKS.replace('@@QUALS@@', rows_of(text_, ' qual')).replace('@@WCHKS@@', rows_of(text_, ' with check'))
        if hashed:
            new += POLICY_MD5_CHECKS.replace('@@QUALS@@', rows_of(hashed, ' qual md5')).replace('@@WCHKS@@', rows_of(hashed, ' with check md5'))
    mtc = [c for c in keys['cons'] if c in MUST_TEXT_CHECKS and f'constraint {c} definition' in want]
    if mtc:
        new += MUST_TEXT_CHECKS_SQL.replace('@@MTC@@', ',\n            '.join(row(*c.split('.', 1), want[f'constraint {c} definition']) for c in mtc))
    fkd = [i[len('constraint '):-len(' delete columns')] for i in want if i.startswith('constraint ') and i.endswith(' delete columns')]
    if fkd:
        new += FKDEL_CHECKS.replace('@@FKDEL@@', ',\n            '.join(row(*c.split('.', 1), want[f'constraint {c} delete columns']) for c in fkd))
    fku = [i[len('constraint '):-len(' on update')] for i in want if i.startswith('constraint ') and i.endswith(' on update')]
    if fku:
        new += FKUPD_CHECKS.replace('@@FKUPD@@', ',\n            '.join(row(*c.split('.', 1), want[f'constraint {c} on update']) for c in fku))
    held = [(t, r, i[len(f'table {t} '):-len(' ' + r)], want[i]) for t in keys['pretables'] for r in API_ROLES
            for i, (kind, _) in WANT[k].items() if kind == 'pre-lane table privilege withheld' and i.startswith(f'table {t} ') and i.endswith(' ' + r)]
    if held:
        new += WITHHELD_CHECKS.replace('@@WITHHELD@@', ',\n            '.join(row(*x) for x in held))
    colg = [i[len('relation '):-len(' column grants')] for i in want if i.endswith(' column grants')]
    if colg:
        new += COLGRANT_CHECKS.replace('@@COLG@@', ',\n            '.join(row(t, want[f'relation {t} column grants']) for t in colg))
    lists = [t for t in keys['tables'] if st['tables'][t]['kind'] == 'r' and (want[f'relation {t} triggers'] or want[f'relation {t} policies'])]
    if lists:
        assert colg, ('a created table with triggers or policies in a file before', COLGRANTS_FROM, k)
        ctes[3] = values('rel', 'name, kind, owner, rls, cols, seqtype, trgs, pols',
                         [row(t, x['kind'], x['owner'], str(x.get('rls', False)).lower(), x.get('columns', ''), x.get('seqtype', ''),
                              want.get(f'relation {t} triggers', ''), want.get(f'relation {t} policies', ''))
                          for t, x in ((t, st['tables'][t]) for t in keys['tables'])])
        for a, b in zip(REL_WANT_FIXED, REL_WANT_COLS):
            assert ctes[-1].count(a) == 1
            ctes[-1] = ctes[-1].replace(a, b)
    if idxk_rows:
        new += IDXKEY_CHECKS.replace('@@IDXK@@', ',\n            '.join(idxk_rows))
    if fres_rows:
        new += FRES_CHECKS.replace('@@FRES@@', ',\n            '.join(fres_rows))
    if new:
        ctes[-1] = ctes[-1][:-1] + new + ')'
    # BACKLOG-4276: from QUALIFIED_FROM on, the returns and result rows read types without depending on search_path
    if (FINAL_LAST[k] if k in FINALS else k) >= QUALIFIED_FROM:
        ctes[-1] = qualify_readers(ctes[-1])
    return head + 'WITH\n' + ',\n'.join(ctes) + '\n' + FINAL_SELECT.replace('@@LABEL@@', k)


ROLE_OID = "CASE {r} WHEN 'PUBLIC' THEN 0::oid ELSE pg_catalog.to_regrole({r})::oid END"
API_ARRAY = "ARRAY['anon', 'authenticated', 'service_role', 'mcp_reader']"


def callable_list(want_cte, role, name_re, label_):
    return f"""  SELECT {lit(label_)}, {lit(label_kind[label_])}, 'missing: none; extra: none',
         'missing: ' || coalesce((SELECT string_agg(substr(w.sig, 8), ', ' ORDER BY w.sig COLLATE "C") FROM {want_cte} w
                                   WHERE NOT coalesce(pg_catalog.has_function_privilege('{role}', pg_catalog.to_regprocedure(w.sig), 'EXECUTE'), false)), 'none')
         || '; extra: ' || coalesce((SELECT string_agg(p.oid::regprocedure::text, ', ' ORDER BY p.oid::regprocedure::text COLLATE "C") FROM pg_catalog.pg_proc p
                                      WHERE p.pronamespace = 'public'::regnamespace AND p.proname ~ '{name_re}' AND pg_catalog.has_function_privilege('{role}', p.oid, 'EXECUTE')
                                        AND p.oid NOT IN (SELECT pg_catalog.to_regprocedure(w.sig)::oid FROM {want_cte} w WHERE pg_catalog.to_regprocedure(w.sig) IS NOT NULL)), 'none')"""


label_kind = {ANON_ID: 'anon-callable list', AUTH_ID: 'authenticated-callable list'}
FN_ACL = "pg_catalog.aclexplode(coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner)))"
REL_ACL = "pg_catalog.aclexplode(coalesce(c.relacl, pg_catalog.acldefault(CASE WHEN c.relkind = 'S' THEN 's' ELSE 'r' END::\"char\", c.relowner)))"
CHECKS = """checks(id, kind, want, got) AS (
  SELECT 'function ' || substr(e.sig, 8) || ' ' || x.attr, 'function ' || x.attr, x.want, x.got
    FROM fn e
    LEFT JOIN pg_catalog.pg_proc p ON p.oid = pg_catalog.to_regprocedure(e.sig)
    CROSS JOIN LATERAL (VALUES
      ('exists', 'true', (p.oid IS NOT NULL)::text),
      ('md5', e.md5, md5(p.prosrc)),
      ('owner', e.owner, p.proowner::regrole::text),
      ('security_definer', e.secdef, p.prosecdef::text),
      ('volatility', e.vol, p.provolatile::text),
      ('language', e.lang, (SELECT l.lanname::text FROM pg_catalog.pg_language l WHERE l.oid = p.prolang)),
      ('config', e.config, array_to_string(p.proconfig, ',')),
      ('returns', e.ret, pg_catalog.format_type(p.prorettype, NULL)),
      ('strict', e.strict, p.proisstrict::text),
      ('leakproof', e.leak, p.proleakproof::text),
      ('parallel', e.par, p.proparallel::text)) x(attr, want, got)
   WHERE x.attr = 'exists' OR p.oid IS NOT NULL
  UNION ALL
  SELECT 'function ' || substr(f.sig, 8) || ' execute ' || CASE WHEN f.role = '*' THEN 'other roles' ELSE f.role END, f.kind, f.want,
         CASE WHEN f.role = '*' THEN
           coalesce((SELECT string_agg(z.r, ',' ORDER BY z.r COLLATE "C") FROM (SELECT DISTINCT a.grantee::regrole::text AS r FROM """ + FN_ACL + """ a
                      WHERE a.privilege_type = 'EXECUTE' AND a.grantee <> 0 AND a.grantee <> p.proowner
                        AND a.grantee::regrole::text <> ALL (""" + API_ARRAY + """)) z), '')
         ELSE EXISTS (SELECT 1 FROM """ + FN_ACL + """ a WHERE a.privilege_type = 'EXECUTE' AND a.grantee = """ + ROLE_OID.format(r='f.role') + """)::text END
    FROM fx f JOIN pg_catalog.pg_proc p ON p.oid = pg_catalog.to_regprocedure(f.sig)
  UNION ALL
  SELECT 'function ' || substr(g.sig, 8) || ' exists', 'function exists', 'false', (pg_catalog.to_regprocedure(g.sig) IS NOT NULL)::text FROM gone g
  UNION ALL
  SELECT 'relation ' || r.name || ' ' || x.attr, 'relation ' || x.attr, x.want, x.got
    FROM rel r
    LEFT JOIN pg_catalog.pg_class c ON c.oid = pg_catalog.to_regclass('public.' || r.name)
    CROSS JOIN LATERAL (VALUES
      ('kind', r.kind, c.relkind::text),
      ('owner', r.owner, c.relowner::regrole::text),
      ('rls', CASE WHEN r.kind = 'r' THEN r.rls END, CASE WHEN r.kind = 'r' THEN c.relrowsecurity::text END),
      ('force_rls', CASE WHEN r.kind = 'r' THEN 'false' END, CASE WHEN r.kind = 'r' THEN c.relforcerowsecurity::text END),
      ('triggers', CASE WHEN r.kind = 'r' THEN '' END, CASE WHEN r.kind = 'r' THEN coalesce((SELECT string_agg(t.tgname::text, ',' ORDER BY t.tgname::text COLLATE "C")
                                                                  FROM pg_catalog.pg_trigger t WHERE t.tgrelid = c.oid AND NOT t.tgisinternal), '') END),
      ('policies', CASE WHEN r.kind = 'r' THEN '' END, CASE WHEN r.kind = 'r' THEN coalesce((SELECT string_agg(y.polname::text, ',' ORDER BY y.polname::text COLLATE "C")
                                                                  FROM pg_catalog.pg_policy y WHERE y.polrelid = c.oid), '') END),
      ('columns', CASE WHEN r.kind = 'r' THEN r.cols END, CASE WHEN r.kind = 'r' THEN (SELECT string_agg(a.attname::text || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod)
                                                                  || CASE WHEN a.attnotnull THEN ' not null' ELSE '' END, ', ' ORDER BY a.attnum)
                                                             FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped) END),
      ('sequence type', CASE WHEN r.kind = 'S' THEN r.seqtype END, CASE WHEN r.kind = 'S' THEN (SELECT pg_catalog.format_type(q.seqtypid, NULL)
                                                                  FROM pg_catalog.pg_sequence q WHERE q.seqrelid = c.oid) END)) x(attr, want, got)
   WHERE (x.attr = 'kind' OR c.oid IS NOT NULL) AND (x.want IS NOT NULL OR x.got IS NOT NULL)
  UNION ALL
  SELECT g.src || ' ' || g.name || ' grants ' || CASE WHEN g.role = '*' THEN 'other roles' ELSE g.role END, g.kind, g.want,
         CASE WHEN g.role = '*' THEN
           coalesce((SELECT string_agg(z.s, ',' ORDER BY z.s COLLATE "C") FROM (SELECT a.grantee::regrole::text || ':' || a.privilege_type AS s FROM """ + REL_ACL + """ a
                      WHERE a.grantee <> 0 AND a.grantee <> c.relowner AND a.grantee::regrole::text <> ALL (""" + API_ARRAY + """)) z), '')
         ELSE coalesce((SELECT string_agg(a.privilege_type, ',' ORDER BY a.privilege_type COLLATE "C") FROM """ + REL_ACL + """ a
                         WHERE a.grantee = """ + ROLE_OID.format(r='g.role') + """ AND a.grantee <> c.relowner), '') END
    FROM rx g JOIN pg_catalog.pg_class c ON c.oid = pg_catalog.to_regclass('public.' || g.name)
  UNION ALL
  SELECT 'column ' || o.tbl || '.' || o.name, 'column', o.want,
         (SELECT pg_catalog.format_type(a.atttypid, a.atttypmod) || CASE WHEN a.attnotnull THEN ' not null' ELSE '' END
            FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.' || o.tbl) AND a.attname = o.name AND NOT a.attisdropped)
    FROM col o
  UNION ALL
  SELECT 'constraint ' || o.tbl || '.' || o.name, 'constraint', o.want,
         coalesce((SELECT k.contype::text || ' ('
                  || (SELECT string_agg(a.attname::text, ',' ORDER BY CASE WHEN k.contype = 'c' THEN 0 ELSE u.ord END, a.attname::text COLLATE "C")
                        FROM unnest(k.conkey) WITH ORDINALITY u(n, ord) JOIN pg_catalog.pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.n) || ')'
                  || CASE k.contype
                       WHEN 'f' THEN ' ' || (SELECT n.nspname::text || '.' || t.relname::text FROM pg_catalog.pg_class t JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace
                                             WHERE t.oid = k.confrelid)
                            || '(' || (SELECT string_agg(a.attname::text, ',' ORDER BY u.ord) FROM unnest(k.confkey) WITH ORDINALITY u(n, ord)
                                       JOIN pg_catalog.pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = u.n) || ') on delete ' || k.confdeltype::text
                       WHEN 'c' THEN ' [' || coalesce((SELECT string_agg(DISTINCT m.v, ',' ORDER BY m.v) FROM (
                                       SELECT (regexp_matches(pg_catalog.pg_get_constraintdef(k.oid), '''((?:[^'']|'''')*)''', 'g'))[1] COLLATE "C" AS v) m), '') || ']'
                       ELSE '' END
                FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.' || o.tbl) AND k.conname = o.name), '(absent)')
    FROM con o
  UNION ALL
  SELECT 'constraint ' || o.tbl || '.' || o.name || ' definition', 'check definition text', o.want,
         (SELECT pg_catalog.pg_get_constraintdef(k.oid) FROM pg_catalog.pg_constraint k
           WHERE k.conrelid = pg_catalog.to_regclass('public.' || o.tbl) AND k.conname = o.name)
    FROM cdef o
  UNION ALL
  SELECT 'index ' || i.name, 'index', i.want,
         (SELECT t.relname::text || ' unique=' || x.indisunique::text || ' ('
                 || (SELECT string_agg(a.attname::text, ',' ORDER BY u.ord) FROM unnest(x.indkey::int2[]) WITH ORDINALITY u(n, ord)
                       JOIN pg_catalog.pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = u.n)
                 || ') partial=' || (x.indpred IS NOT NULL)::text
            FROM pg_catalog.pg_index x JOIN pg_catalog.pg_class t ON t.oid = x.indrelid
           WHERE x.indexrelid = pg_catalog.to_regclass('public.' || i.name) AND t.relnamespace = 'public'::regnamespace)
    FROM idx i
  UNION ALL
  SELECT 'index ' || i.name || ' predicate', 'index predicate text', i.want,
         (SELECT pg_catalog.pg_get_expr(x.indpred, x.indrelid) FROM pg_catalog.pg_index x WHERE x.indexrelid = pg_catalog.to_regclass('public.' || i.name))
    FROM ipred i
  UNION ALL
  SELECT 'cron job ' || j.name, 'cron job', j.want,
         (SELECT string_agg(c.schedule || ' | ' || c.command || ' | ' || c.username || ' | ' || CASE WHEN c.active THEN 'active' ELSE 'inactive' END
                            || ' | ' || CASE WHEN c.database = current_database() THEN 'this database' ELSE 'database ' || c.database END, ' & ' ORDER BY c.jobid)
            FROM cron.job c WHERE c.jobname = j.name)
    FROM job j
  UNION ALL
  SELECT 'ledger row ' || l.version, 'ledger row', 'true',
         EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations s WHERE s.version = l.version)::text
    FROM led l
  UNION ALL
""" + callable_list('anon_want', 'anon', '^mcp_', ANON_ID) + """
  UNION ALL
""" + callable_list('auth_want', 'authenticated', '^mcp_', AUTH_ID) + """
  UNION ALL
  SELECT """ + lit(SWEEP_ID) + """, 'internal-prefix sweep', 'missing: none; extra: none',
         'missing: ' || coalesce((SELECT string_agg(substr(w.sig, 8), ', ' ORDER BY w.sig COLLATE "C") FROM sweep_want w
                                   WHERE pg_catalog.to_regprocedure(w.sig) IS NULL), 'none')
         || '; extra: ' || coalesce((SELECT string_agg(p.oid::regprocedure::text, ', ' ORDER BY p.oid::regprocedure::text COLLATE "C") FROM pg_catalog.pg_proc p
                                      WHERE p.pronamespace = 'public'::regnamespace AND p.proname ~ '^(ai_app_|_mcp_|_cloud_)'
                                        AND (pg_catalog.has_function_privilege('anon', p.oid, 'EXECUTE') OR pg_catalog.has_function_privilege('authenticated', p.oid, 'EXECUTE'))
                                        AND p.oid NOT IN (SELECT pg_catalog.to_regprocedure(w.sig)::oid FROM sweep_want w WHERE pg_catalog.to_regprocedure(w.sig) IS NOT NULL)), 'none')
)"""
NEW_KINDS = ('trigger', 'data value', 'trigger list', 'trigger when', 'check definition text, must hold',
             # 20261203100000 on: only in the files that pin one (the earlier files keep their bytes)
             'policy', 'policy qual text', 'policy with check text', 'foreign key delete columns', 'relation column grants',
             # 20261210100000 on (RESULT_FROM): only in the files that pin a function last (re)defined from then on
             'function result',
             # 20261230100000 on (BACKLOG-4293): policies pinned by md5, and a foreign key's ON UPDATE action
             'policy qual md5', 'policy with check md5', 'foreign key update action',
             # 20270111100000 on (BACKLOG-4306): a privilege the migrations took from a role on a table older than the lane
             'pre-lane table privilege withheld')
# the four kinds' readings, appended to the checks of a file that pins one of them
POLICY_CHECKS = """  UNION ALL
  SELECT 'policy ' || x.tbl || '.' || x.name, 'policy', x.want,
         coalesce((SELECT CASE y.polcmd WHEN 'r' THEN 'select' WHEN 'a' THEN 'insert' WHEN 'w' THEN 'update' WHEN 'd' THEN 'delete' WHEN '*' THEN 'all' END
                          || ' to ' || (SELECT string_agg(z.r, ',' ORDER BY z.r COLLATE "C")
                                          FROM (SELECT CASE WHEN o = 0 THEN 'public' ELSE o::regrole::text END AS r FROM unnest(y.polroles) o) z)
                          || CASE WHEN y.polpermissive THEN ' permissive' ELSE ' restrictive' END
                     FROM pg_catalog.pg_policy y WHERE y.polrelid = pg_catalog.to_regclass('public.' || x.tbl) AND y.polname = x.name), '(absent)')
    FROM (VALUES @@POLS@@) x(tbl, name, want)
"""
POLICY_TEXT_CHECKS = """  UNION ALL
  SELECT 'policy ' || x.tbl || '.' || x.name || ' qual', 'policy qual text', x.want,
         (SELECT pg_catalog.pg_get_expr(y.polqual, y.polrelid) FROM pg_catalog.pg_policy y
           WHERE y.polrelid = pg_catalog.to_regclass('public.' || x.tbl) AND y.polname = x.name)
    FROM (VALUES @@QUALS@@) x(tbl, name, want)
  UNION ALL
  SELECT 'policy ' || x.tbl || '.' || x.name || ' with check', 'policy with check text', x.want,
         (SELECT coalesce(pg_catalog.pg_get_expr(y.polwithcheck, y.polrelid), '(none)') FROM pg_catalog.pg_policy y
           WHERE y.polrelid = pg_catalog.to_regclass('public.' || x.tbl) AND y.polname = x.name)
    FROM (VALUES @@WCHKS@@) x(tbl, name, want)
"""
_POLMD5 = lambda col: ("coalesce(md5(regexp_replace(replace(pg_catalog.pg_get_expr(y." + col + ", y.polrelid), 'public.', ''), '[[:space:]]+', ' ', 'g')), '(none)')")
POLICY_MD5_CHECKS = """  UNION ALL
  SELECT 'policy ' || x.tbl || '.' || x.name || ' qual md5', 'policy qual md5', x.want,
         (SELECT """ + _POLMD5('polqual') + """ FROM pg_catalog.pg_policy y
           WHERE y.polrelid = pg_catalog.to_regclass('public.' || x.tbl) AND y.polname = x.name)
    FROM (VALUES @@QUALS@@) x(tbl, name, want)
  UNION ALL
  SELECT 'policy ' || x.tbl || '.' || x.name || ' with check md5', 'policy with check md5', x.want,
         (SELECT """ + _POLMD5('polwithcheck') + """ FROM pg_catalog.pg_policy y
           WHERE y.polrelid = pg_catalog.to_regclass('public.' || x.tbl) AND y.polname = x.name)
    FROM (VALUES @@WCHKS@@) x(tbl, name, want)
"""
WITHHELD_CHECKS = """  UNION ALL
  SELECT 'table ' || x.tbl || ' ' || x.priv || ' ' || x.role, 'pre-lane table privilege withheld', x.want,
         (SELECT EXISTS (SELECT 1 FROM """ + REL_ACL + """ a WHERE a.privilege_type = x.priv AND a.grantee = """ + ROLE_OID.format(r='x.role') + """)::text
            FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('public.' || x.tbl))
    FROM (VALUES @@WITHHELD@@) x(tbl, role, priv, want)
"""
FKUPD_CHECKS = """  UNION ALL
  SELECT 'constraint ' || x.tbl || '.' || x.name || ' on update', 'foreign key update action', x.want,
         coalesce((SELECT k.confupdtype::text FROM pg_catalog.pg_constraint k
                    WHERE k.conrelid = pg_catalog.to_regclass('public.' || x.tbl) AND k.conname = x.name), '(absent)')
    FROM (VALUES @@FKUPD@@) x(tbl, name, want)
"""
MUST_TEXT_CHECKS_SQL = """  UNION ALL
  SELECT 'constraint ' || x.tbl || '.' || x.name || ' definition', 'check definition text, must hold', x.want,
         (SELECT pg_catalog.pg_get_constraintdef(k.oid) FROM pg_catalog.pg_constraint k
           WHERE k.conrelid = pg_catalog.to_regclass('public.' || x.tbl) AND k.conname = x.name)
    FROM (VALUES @@MTC@@) x(tbl, name, want)
"""
FKDEL_CHECKS = """  UNION ALL
  SELECT 'constraint ' || x.tbl || '.' || x.name || ' delete columns', 'foreign key delete columns', x.want,
         coalesce((SELECT string_agg(a.attname::text, ',' ORDER BY u.ord) FROM pg_catalog.pg_constraint k
                     CROSS JOIN LATERAL unnest(k.confdelsetcols) WITH ORDINALITY u(n, ord)
                     JOIN pg_catalog.pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.n
                    WHERE k.conrelid = pg_catalog.to_regclass('public.' || x.tbl) AND k.conname = x.name), '')
    FROM (VALUES @@FKDEL@@) x(tbl, name, want)
"""
# functions last (re)defined from RESULT_FROM on: the result as pg_get_function_result prints it (OUT columns, SETOF)
FRES_CHECKS = """  UNION ALL
  SELECT 'function ' || substr(x.sig, 8) || ' result', 'function result', x.want,
         pg_catalog.pg_get_function_result(pg_catalog.to_regprocedure(x.sig))
    FROM (VALUES @@FRES@@) x(sig, want)
"""
# indexes created from IDX_KEYS_FROM on: each key as pg_get_indexdef prints it (an expression key included)
IDXKEY_CHECKS = """  UNION ALL
  SELECT 'index ' || x.name, 'index', x.want,
         (SELECT t.relname::text || ' unique=' || ix.indisunique::text || ' ('
                 || (SELECT string_agg(pg_catalog.pg_get_indexdef(ix.indexrelid, u.ord::integer, true), ',' ORDER BY u.ord)
                       FROM unnest(ix.indkey::int2[]) WITH ORDINALITY u(n, ord) WHERE u.ord <= ix.indnkeyatts)
                 || ') partial=' || (ix.indpred IS NOT NULL)::text
            FROM pg_catalog.pg_index ix JOIN pg_catalog.pg_class t ON t.oid = ix.indrelid
           WHERE ix.indexrelid = pg_catalog.to_regclass('public.' || x.name) AND t.relnamespace = 'public'::regnamespace)
    FROM (VALUES @@IDXK@@) x(name, want)
"""
COLGRANT_CHECKS = """  UNION ALL
  SELECT 'relation ' || x.tbl || ' column grants', 'relation column grants', x.want,
         coalesce((SELECT string_agg(z.s, ',' ORDER BY z.s COLLATE "C")
                     FROM (SELECT a.attname::text || ':' || CASE WHEN e.grantee = 0 THEN 'PUBLIC' ELSE e.grantee::regrole::text END || ':' || e.privilege_type AS s
                             FROM pg_catalog.pg_attribute a CROSS JOIN LATERAL pg_catalog.aclexplode(a.attacl) e
                            WHERE a.attrelid = pg_catalog.to_regclass('public.' || x.tbl) AND a.attnum > 0 AND NOT a.attisdropped
                              AND a.attacl IS NOT NULL) z), '')
    FROM (VALUES @@COLG@@) x(tbl, want)
"""
REL_WANT_FIXED = ("('triggers', CASE WHEN r.kind = 'r' THEN '' END,", "('policies', CASE WHEN r.kind = 'r' THEN '' END,")
REL_WANT_COLS = ("('triggers', CASE WHEN r.kind = 'r' THEN r.trgs END,", "('policies', CASE WHEN r.kind = 'r' THEN r.pols END,")
EXTRA_CHECKS = """  UNION ALL
  SELECT 'trigger ' || g.name, 'trigger', g.want,
         coalesce((SELECT string_agg(g.tbl || ' '
                                     || CASE WHEN t.tgtype::int & 2 <> 0 THEN 'before' ELSE 'after' END || ' '
                                     || CASE WHEN t.tgtype::int & 28 = 16 THEN 'update' ELSE 'other events' END || ' '
                                     || CASE WHEN t.tgtype::int & 1 <> 0 THEN 'row' ELSE 'statement' END || ' '
                                     || t.tgfoid::regproc::text || '() ' || CASE WHEN t.tgenabled = 'O' THEN 'enabled' ELSE 'not enabled' END, ' & ')
                     FROM pg_catalog.pg_trigger t WHERE t.tgname = g.name AND NOT t.tgisinternal
                      AND t.tgrelid = pg_catalog.to_regclass('public.' || g.tbl)), '(absent)')
    FROM trg g
  UNION ALL
  SELECT 'data ' || d.name, 'data value', d.want,
         @@DATA_CASE@@
    FROM dat d
"""
FULL_TRIGGER_CHECKS = """  UNION ALL
  SELECT 'trigger list ' || x.tbl, 'trigger list', x.want,
         coalesce((SELECT string_agg(t.tgname::text, ',' ORDER BY t.tgname::text COLLATE "C") FROM pg_catalog.pg_trigger t
                    WHERE t.tgrelid = pg_catalog.to_regclass('public.' || x.tbl) AND NOT t.tgisinternal), '')
    FROM (VALUES @@LISTS@@) x(tbl, want)
  UNION ALL
  SELECT 'trigger when ' || x.name, 'trigger when', x.want,
         coalesce((SELECT string_agg(CASE WHEN t.tgqual IS NULL THEN 'none' ELSE 'present' END, ' & ') FROM pg_catalog.pg_trigger t
                    WHERE t.tgname = x.name AND NOT t.tgisinternal AND t.tgrelid = pg_catalog.to_regclass('public.' || x.tbl)), '(absent)')
    FROM (VALUES @@WHENS@@) x(name, tbl, want)
"""
EVENTS_SINGLE = "|| CASE WHEN t.tgtype::int & 28 = 16 THEN 'update' ELSE 'other events' END || ' '"
EVENTS_FULL = ("|| (SELECT string_agg(x.w, ' or ' ORDER BY x.o) FROM (VALUES (1, CASE WHEN t.tgtype::int & 4 <> 0 THEN 'insert' END),\n"
               "                                       (2, CASE WHEN t.tgtype::int & 8 <> 0 THEN 'delete' END),\n"
               "                                       (3, CASE WHEN t.tgtype::int & 16 <> 0 THEN 'update' || coalesce(' of ' || (\n"
               "                                         SELECT string_agg(a.attname::text, ', ' ORDER BY u.n)\n"
               "                                           FROM pg_catalog.unnest(t.tgattr::int2[]) WITH ORDINALITY u(attnum, n)\n"
               "                                           JOIN pg_catalog.pg_attribute a ON a.attrelid = t.tgrelid AND a.attnum = u.attnum), '') END),\n"
               "                                       (4, CASE WHEN t.tgtype::int & 32 <> 0 THEN 'truncate' END)) x(o, w)\n"
               "                                 WHERE x.w IS NOT NULL) || ' '")
assert EXTRA_CHECKS.count(EVENTS_SINGLE) == 1
FINAL_SELECT = """SELECT CASE WHEN f.must IS NULL THEN 'ok'
            ELSE ('POSTCHECK @@LABEL@@ FAILED: ' || f.must || ' || REPORT ONLY: ' || coalesce(f.rep, 'none'))::integer::text END AS postcheck,
       coalesce(f.rep, '') AS report_only
  FROM (SELECT string_agg(d.line, ' | ' ORDER BY d.id COLLATE "C") FILTER (WHERE d.must) AS must,
               string_agg(d.line, ' | ' ORDER BY d.id COLLATE "C") FILTER (WHERE NOT d.must) AS rep
          FROM (SELECT c.id, coalesce(r.must, true) AS must,
                       c.id || ': want ' || coalesce(c.want, '(null)') || ', got ' || coalesce(c.got, '(null)') AS line
                  FROM checks c LEFT JOIN rule r ON r.kind = c.kind
                 WHERE c.got IS DISTINCT FROM c.want) d) f;
"""

RUN_ORDER = ['final'] + VERSIONS + [n for n, _ in NAMED_FINALS]
VERIFY_ORDER = ['final'] + TEN_VERSIONS  # the test-database harness below covers the ten (unchanged)
FILES = {k: render(k) for k in RUN_ORDER}
# BACKLOG-4276: the later finals read the feature's default only, never a plan row; the earlier ones keep the first term
for _n, _l in NAMED_FINALS:
    if _l >= FEATURE_TERM_FROM:
        assert 'plan_features' not in FILES[_n], ('a final from FEATURE_TERM_FROM on reads plan rows', _n)
        assert FILES[_n].count(f"WHEN {lit(FEATURE_TERM_NEW)} THEN {DATA_EXPR[FEATURE_TERM_NEW]}") == 1 and FEATURE_TERM_OLD not in FILES[_n], ('the feature term', _n)
    elif _l >= '20261220150000':
        assert FILES[_n].count(f"WHEN {lit(FEATURE_TERM_OLD)} THEN {DATA_EXPR[FEATURE_TERM_OLD]}") == 1 and f"({lit(FEATURE_TERM_NEW)}," not in FILES[_n], ('the first feature term', _n)
# Every trigger text a file wants must be one that file's OWN reading can answer. The reading is taken out of the finished file and
# run in SQLite over the catalogue row the trigger has: tgtype bits 1 row, 2 before, 4 insert, 8 delete, 16 update, 32 truncate
# (pg_trigger.h). Two things are replaced, each exactly once or the generator stops: the column list of UPDATE OF (tgattr, given
# as text) and the ordered string_agg (an aggregate here). A word the reading never answers, or a reading that cannot say the
# event, is refused.
TGBIT = {'insert': 4, 'delete': 8, 'update': 16, 'truncate': 32}
TRG_READ = re.compile(r"coalesce\(\(SELECT string_agg\((g\.tbl .*?), ' & '\)\n\s+FROM pg_catalog\.pg_trigger t WHERE t\.tgname = g\.name", re.S)
TRG_COLS = re.compile(r"\(\s*SELECT string_agg\(a\.attname::text, ', ' ORDER BY u\.n\)\s+FROM pg_catalog\.unnest\(t\.tgattr::int2\[\]\) WITH ORDINALITY u\(attnum, n\)\s+"
                      r"JOIN pg_catalog\.pg_attribute a ON a\.attrelid = t\.tgrelid AND a\.attnum = u\.attnum\)")


class _OrderedAgg:
    def __init__(self):
        self.rows, self.sep = [], ''

    def step(self, w, sep, o):
        self.rows.append((o, w))
        self.sep = sep

    def finalize(self):
        return self.sep.join(w for _, w in sorted(self.rows)) if self.rows else None


def trigger_reading(sql):
    """the trigger reading of one post-check, as an SQLite expression"""
    m = TRG_READ.findall(sql)
    assert len(m) == 1, ('the trigger reading is not in the file exactly once', len(m))
    e = m[0]
    if 'string_agg' in e:
        e, n = TRG_COLS.subn('t.cols', e)
        assert n == 1, 'the column list of UPDATE OF'
        for a, b in (("string_agg(x.w, ' or ' ORDER BY x.o)", "ordered_agg(x.column2, ' or ', x.column1)"), (') x(o, w)', ') x'), ('x.w IS NOT NULL', 'x.column2 IS NOT NULL')):
            assert e.count(a) == 1, ('the trigger reading', a)
            e = e.replace(a, b)
    e = re.sub(r'::(?:int|text|regproc)\b', '', e)
    assert '::' not in e and 'string_agg' not in e, ('a trigger reading SQLite cannot run', e)
    return e


_TRG_DB = sqlite3.connect(':memory:')
_TRG_DB.create_aggregate('ordered_agg', 3, _OrderedAgg)


def trigger_answer(reading, tbl, tgtype, cols, fn, enabled='O'):
    return _TRG_DB.execute(f'SELECT {reading} FROM (SELECT ? AS tbl) g, (SELECT ? AS tgtype, ? AS cols, ? AS tgfoid, ? AS tgenabled) t',
                           (tbl, tgtype, cols, fn, enabled)).fetchone()[0]


def trigger_row(value):
    """(table, tgtype, UPDATE OF columns or None, function) of a trigger text: what the catalogue holds for it"""
    m = re.fullmatch(r'(\w+) (before|after) (.+) (row|statement) (\w+)\(\) enabled', value)
    assert m, ('a trigger text no reading answers', value)
    bits, cols = (2 if m.group(2) == 'before' else 0) + (1 if m.group(4) == 'row' else 0), None
    for ev in m.group(3).split(' or '):
        mu = re.fullmatch(r'(insert|delete|update|truncate)(?: of (.+))?', ev)
        assert mu, ('a trigger text no reading answers', value)
        bits, cols = bits + TGBIT[mu.group(1)], mu.group(2) or cols
    return m.group(1), bits, cols, m.group(5)


TRG_READ_TEXTS = 0
for _k in RUN_ORDER:
    _texts = [w for i, (kind, w) in WANT[_k].items() if kind == 'trigger' and w != '(absent)']
    for _w in _texts:
        _got = trigger_answer(trigger_reading(FILES[_k]), *trigger_row(_w))
        assert _got == _w, ('a trigger text the reading of its own file does not answer', _k, _w, _got)
        TRG_READ_TEXTS += 1
assert TRG_READ_TEXTS > 0
# the full reading over every kind of trigger: 2 timings x 2 levels x the 15 sets of events, with and without UPDATE OF columns
_full = trigger_reading(EXTRA_CHECKS.replace(EVENTS_SINGLE, EVENTS_FULL))
_n = 0
for _t in range(64):
    _evs = [e for e in TRG_EVENT_ORDER if _t & TGBIT[e]]
    for _c in ((None, 'a, b') if _t & 16 else (None,)) if _evs else ():
        _w = (f"t {'before' if _t & 2 else 'after'} " + ' or '.join(e + (f' of {_c}' if _c and e == 'update' else '') for e in _evs)
              + f" {'row' if _t & 1 else 'statement'} f() enabled")
        assert trigger_answer(_full, 't', _t, _c, 'f') == _w and trigger_row(_w) == ('t', _t, _c, 'f'), ('the full trigger reading', _t, _c, _w)
        _n += 1
assert _n == 92, _n
# the row 20270109100000 left in the catalogue, read from the database on 2026-12-26: tgtype 5, enabled
assert trigger_answer(_full, 'x', 5, None, 'f') == 'x after insert row f() enabled' and trigger_answer(_full, 'x', 5, None, 'f', 'D') == 'x after insert row f() not enabled'
for _n, _m in FROZEN.items():  # a frozen final is never written differently
    assert md5(FILES[_n]) == _m, ('FROZEN FINAL WOULD MOVE', _n, md5(FILES[_n]), _m)
# BACKLOG-4276: every file whose last version is QUALIFIED_FROM or later reads returns and result without the
# search_path-dependent readers; every earlier file keeps the old reader (its bytes ran), and no earlier file pins a
# returns or result value with a schema (the reason the old reader was right there: no lane function before
# QUALIFIED_FROM returns a type outside pg_catalog)
QUALIFIED_FILES = sorted(k for k in RUN_ORDER if (FINAL_LAST[k] if k in FINALS else k) >= QUALIFIED_FROM)
for _k in RUN_ORDER:
    _old = (RET_READER_OLD in FILES[_k], FRES_READER_OLD in FILES[_k], RET_READER_NEW in FILES[_k])
    if _k in QUALIFIED_FILES:
        assert not _old[0] and not _old[1] and _old[2], ('a file from QUALIFIED_FROM on reads a type with the old reader', _k)
    else:
        assert _old[0] and not _old[2], ('a file before QUALIFIED_FROM lost the old returns reader', _k)
        _dotted = [i for i, (kind, w) in WANT[_k].items() if kind in ('function returns', 'function result') and '.' in w]
        assert not _dotted, ('a file before QUALIFIED_FROM pins a schema-qualified result; move the boundary', _k, _dotted)
assert len(QUALIFIED_FILES) == 42, QUALIFIED_FILES


# The two new readings of 20270111100000, taken out of the finished files and run in SQLite over planted rows: a privilege that was taken
# from a role by all-tables REVOKE, and the last trigger after a change. The access list and the catalogue names are stand-ins.
def planted(sql, acl=(), trg=()):
    db = sqlite3.connect(':memory:')
    db.executescript('CREATE TABLE acl (grantee, privilege_type); CREATE TABLE pg_class (oid); CREATE TABLE pg_trigger (tgrelid, tgname, tgisinternal, tgtype); INSERT INTO pg_class VALUES (\'public.organization_members\');')
    db.executemany('INSERT INTO acl VALUES (?, ?)', acl)
    db.executemany("INSERT INTO pg_trigger VALUES ('public.organization_members', ?, ?, ?)", trg)
    for old, new_ in ((REL_ACL, 'acl'), (ROLE_OID.format(r='x.role'), 'x.role'), ('pg_catalog.', ''), ('::text', ''), ('::int', ''), (' COLLATE "C"', '')):
        sql = sql.replace(old, new_)
    return db.execute(re.sub(r"to_regclass\(('[^']+'(?: \|\| x\.tbl)?)\)", r'(\1)', sql)).fetchall()


_LAST_TRG = DATA_EXPR['last after trigger of organization_members']
for _k in ('20270111100000', 'final-4306'):
    _i = FILES[_k].index("  SELECT 'table ' || x.tbl || ' ' || x.priv")
    _j = FILES[_k].index(' x(tbl, role, priv, want)\n', _i)
    _w = FILES[_k][_i:_j]
    _a, _b = _w.split('FROM (VALUES ')
    _w = _a.replace('SELECT ', 'WITH x(tbl, role, priv, want) AS (VALUES ' + _b + ' SELECT ', 1) + 'FROM x'
    _ids = [f'table organization_members TRUNCATE {r}' for r in ('anon', 'authenticated')]
    _full = [(r, p) for r in ('anon', 'authenticated', 'service_role') for p in ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'REFERENCES', 'TRIGGER')]
    assert [(x[0], x[2] == str(bool(x[3])).lower()) for x in planted(_w, _full + [('service_role', 'TRUNCATE')])] == [(i, True) for i in _ids], (_k, 'the withheld reading, right state')
    for _n, _r in enumerate(('anon', 'authenticated')):
        assert [x[2] == str(bool(x[3])).lower() for x in planted(_w, _full + [(_r, 'TRUNCATE')])] == [_n != 0, _n != 1], (_k, 'the withheld reading does not see TRUNCATE for', _r)
    assert FILES[_k].count(_LAST_TRG) == 1, _k
_zz = 'zz_end_ai_apps_of_deactivated_member'
_rows = [('org_member_change_log', 0, 29), ('zzz_before', 0, 19), ('zzz_internal', 1, 17), (_zz, 0, 17)]
for _more, _got in (((), _zz), ((('zzz_after', 0, 17),), 'zzz_after'), ((('zzz_after_insert', 0, 5),), 'zzz_after_insert')):
    assert planted('SELECT ' + _LAST_TRG, trg=_rows + list(_more)) == [(_got,)], ('the last trigger after a change', _more)


# ------------------------------------------------------------------------------------------------ test-project verification files
def strip_sql(s):
    return s.rstrip().rstrip(';')


def dq(s, tag):
    assert tag not in s
    return tag + '\n' + s + '\n' + tag


VREL = 'supabase/tests/backlog-4263-prod-verify'
VDIR = os.path.join(REPO, VREL)
NEVER = 'TEST DATABASE ONLY. This file ends in a rollback and must never be run on production.'
verify_run = f"""-- verify-run.sql (generated by {REL}/gen.py) — {NEVER}
-- It only reads: it EXECUTEs the eleven read-only post-check SELECTs and ends in RAISE (nothing is kept either way).
-- Run with ~/.claude/bin/kt-sql.
-- Runs postcheck-final.sql and the ten postcheck files once each, verbatim, each in its own exception block, and ends in
-- RAISE with {{postcheck, report_only}} or the error text per file.
-- Afterwards: ~/.claude/bin/kt-sql -c "select extensions.pg_stat_statements_reset()".
DO $verify4263prod$
DECLARE r jsonb := '{{}}'; v text; w text;
BEGIN
""" + ''.join(f"""  BEGIN
    EXECUTE {dq(strip_sql(FILES[k]), f'$pc{i}$')} INTO v, w;
    r := r || jsonb_build_object({lit(k)}, jsonb_build_object('postcheck', v, 'report_only', w));
  EXCEPTION WHEN others THEN
    r := r || jsonb_build_object({lit(k)}, jsonb_build_object('error', SQLERRM));
  END;
""" for i, k in enumerate(VERIFY_ORDER)) + """  RAISE EXCEPTION 'POSTCHECK_RUN %', r;
END
$verify4263prod$;
"""


def mig_create(v, name):
    last = None
    for raw, code, spans in split(rd(per[v]['file'])):
        if re.match(r'\s*CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+public\.' + name + r'\s*\(', code, re.I):
            last = raw
    return last.strip()


REG_CREATE = mig_create('20261118190000', 'mcp_register_client')
assert REG_CREATE.count('/*BODY:4263-10.4-register*/') == 1
CLAIM = 'public.ai_app_notice_claim(integer)'
CONTROLS = [  # (id, postcheck, break statements, proof that the break applied, 'error' | 'report', text the result must contain)
    ('B1_body_one_character', '20261118190000', [REG_CREATE.replace('/*BODY:4263-10.4-register*/', '/*BODY:4263-10.4-registeR*/')],
     "(SELECT md5(prosrc) FROM pg_proc WHERE oid = 'public.mcp_register_client(text,text,text,text[],bytea)'::regprocedure) <> "
     + lit(FINAL['fn']['mcp_register_client(text,text,text,text[],bytea)']['md5']), 'error',
     'function mcp_register_client(text,text,text,text[],bytea) md5'),
    ('B2_internal_granted_anon', '20261118190000', ['GRANT EXECUTE ON FUNCTION public._mcp_prune_unused_clients() TO anon'],
     "has_function_privilege('anon', 'public._mcp_prune_unused_clients()'::regprocedure, 'EXECUTE')", 'error',
     'function _mcp_prune_unused_clients() execute anon: want false, got true'),
    ('B3_owner_changed', '20261118180000', ['GRANT CREATE ON SCHEMA public TO mcp_reader',
                                            'ALTER FUNCTION public.ai_app_notice_done(uuid, integer, text, text) OWNER TO mcp_reader'],
     "(SELECT proowner::regrole::text FROM pg_proc WHERE oid = 'public.ai_app_notice_done(uuid,integer,text,text)'::regprocedure) = 'mcp_reader'", 'error',
     'function ai_app_notice_done(uuid,integer,text,text) owner: want postgres, got mcp_reader'),
    ('B4_volatile_to_stable', '20261118150000', ['ALTER FUNCTION public.mcp_find_people(text, bytea, text, text, text, text, text, text, text) STABLE'],
     "(SELECT provolatile FROM pg_proc WHERE oid = 'public.mcp_find_people(text,bytea,text,text,text,text,text,text,text)'::regprocedure) = 's'", 'error',
     'volatility: want v, got s'),
    ('B5_search_path_removed', '20261118150000', ['ALTER FUNCTION public.mcp_list_todos(text, bytea, text, text, text, text, text, boolean, boolean, text) RESET search_path'],
     "(SELECT proconfig IS NULL FROM pg_proc WHERE oid = 'public.mcp_list_todos(text,bytea,text,text,text,text,text,boolean,boolean,text)'::regprocedure)", 'error',
     'function mcp_list_todos(text,bytea,text,text,text,text,text,boolean,boolean,text) config'),
    ('B6_rls_disabled_notice_table', '20261118180000', ['ALTER TABLE public.ai_app_connect_notices DISABLE ROW LEVEL SECURITY'],
     "(SELECT NOT relrowsecurity FROM pg_class WHERE oid = 'public.ai_app_connect_notices'::regclass)", 'error',
     'relation ai_app_connect_notices rls: want true, got false'),
    ('B7_cron_schedule_changed', '20261118190000', ["SELECT cron.schedule('mcp-unused-client-prune', '0 * * * *', 'SELECT public._mcp_prune_unused_clients()')"],
     "EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'mcp-unused-client-prune' AND schedule = '0 * * * *')", 'error', 'cron job mcp-unused-client-prune'),
    ('B8_anon_name_swapped_17_kept', '20261118190000', ['REVOKE EXECUTE ON FUNCTION public.mcp_get_status(text, bytea, text) FROM anon',
                                                        'GRANT EXECUTE ON FUNCTION public.mcp_list_my_connections() TO anon'],
     "(SELECT count(*) FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname ~ '^mcp_' AND has_function_privilege('anon', p.oid, 'EXECUTE')) = 17"
     " AND NOT has_function_privilege('anon', 'public.mcp_get_status(text,bytea,text)'::regprocedure, 'EXECUTE')", 'error',
     'anon-callable mcp_ functions: want missing: none; extra: none, got missing: mcp_get_status(text,bytea,text); extra: mcp_list_my_connections()'),
    ('B9_table_granted_service_role', '20261118180000', ['GRANT SELECT ON public.ai_app_connect_notices TO service_role'],
     "has_table_privilege('service_role', 'public.ai_app_connect_notices'::regclass, 'SELECT')", 'error',
     'relation ai_app_connect_notices grants service_role: want , got SELECT'),
    ('B10_purge_job_schedule_changed', 'final', ["SELECT cron.schedule('cloud-todo-purge', '0 5 * * *', 'SELECT public._cloud_todo_purge()')"],
     "EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'cloud-todo-purge' AND schedule = '0 5 * * *')", 'error', 'cron job cloud-todo-purge'),
    ('R1_strict', '20261118180000', [f'ALTER FUNCTION {CLAIM} STRICT'],
     f"(SELECT proisstrict FROM pg_proc WHERE oid = '{CLAIM}'::regprocedure)", 'error',
     'function ai_app_notice_claim(integer) strict: want false, got true'),
    ('R2_parallel_safe_cost', '20261118180000', [f'ALTER FUNCTION {CLAIM} PARALLEL SAFE COST 1000'],
     f"(SELECT proparallel = 's' AND procost = 1000 FROM pg_proc WHERE oid = '{CLAIM}'::regprocedure)", 'error',
     'function ai_app_notice_claim(integer) parallel: want u, got s'),
    ('R3_force_rls', '20261118180000', ['ALTER TABLE public.ai_app_connect_notices FORCE ROW LEVEL SECURITY'],
     "(SELECT relforcerowsecurity FROM pg_class WHERE oid = 'public.ai_app_connect_notices'::regclass)", 'error',
     'relation ai_app_connect_notices force_rls: want false, got true'),
    ('R4_trigger', '20261118180000', ['CREATE FUNCTION public.x4263_trg() RETURNS trigger LANGUAGE plpgsql AS $t$BEGIN RETURN NEW; END$t$',
                                      'CREATE TRIGGER x4263_t BEFORE INSERT ON public.ai_app_connect_notices FOR EACH ROW EXECUTE FUNCTION public.x4263_trg()'],
     "EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'x4263_t')", 'error', 'relation ai_app_connect_notices triggers: want , got x4263_t'),
    ('R5_index_predicate_changed', '20261118180000', ['DROP INDEX public.ai_app_connect_notices_due_idx',
                                                      "CREATE INDEX ai_app_connect_notices_due_idx ON public.ai_app_connect_notices (connected_at) WHERE status = 'sent'"],
     "(SELECT pg_get_expr(indpred, indrelid) FROM pg_index WHERE indexrelid = 'public.ai_app_connect_notices_due_idx'::regclass) LIKE '%sent%'", 'report',
     'index ai_app_connect_notices_due_idx predicate'),
    ('R6_authenticated_on_mcp_tool', '20261118190000', ['GRANT EXECUTE ON FUNCTION public.mcp_get_deal(text, bytea, text, text) TO authenticated'],
     "has_function_privilege('authenticated', 'public.mcp_get_deal(text,bytea,text,text)'::regprocedure, 'EXECUTE')", 'error',
     'authenticated-callable mcp_ functions: want missing: none; extra: none, got missing: none; extra: mcp_get_deal(text,bytea,text,text)'),
    ('R7_pre_lane_table_granted_anon', '20261118150000', ['GRANT SELECT ON public.mcp_call_log TO anon'],
     "has_table_privilege('anon', 'public.mcp_call_log'::regclass, 'SELECT')", 'error', 'table mcp_call_log grants anon: want , got SELECT'),
    ('L1_report_only_other_role', '20261118180000', ['CREATE ROLE x4263_other NOLOGIN', f'GRANT EXECUTE ON FUNCTION {CLAIM} TO x4263_other'],
     f"has_function_privilege('x4263_other', '{CLAIM}'::regprocedure, 'EXECUTE')", 'report',
     'function ai_app_notice_claim(integer) execute other roles: want , got x4263_other'),
    ('L2_must_table_owner', '20261118180000', ['GRANT CREATE ON SCHEMA public TO mcp_reader', 'ALTER TABLE public.ai_app_connect_notices OWNER TO mcp_reader'],
     "(SELECT relowner::regrole::text FROM pg_class WHERE oid = 'public.ai_app_connect_notices'::regclass) = 'mcp_reader'", 'error',
     'relation ai_app_connect_notices owner: want postgres, got mcp_reader'),
    ('L3_must_anon_grant', '20261118180000', [f'GRANT EXECUTE ON FUNCTION {CLAIM} TO anon'],
     f"has_function_privilege('anon', '{CLAIM}'::regprocedure, 'EXECUTE')", 'error',
     'function ai_app_notice_claim(integer) execute anon: want false, got true'),
]
for _c in CONTROLS:
    assert _c[1] == 'final' or not predicted_diffs(_c[1], 'final'), ('control on a post-check that fails at the final state', _c[0])


USED = sorted({c[1] for c in CONTROLS} | {'final'})
qvar = lambda k: 'q_' + k


def ctl_block(i, cid, pc, breaks, proof, expect, text):
    stm = ''.join(f"    EXECUTE {dq(b, f'$b{i}_{n}$')};\n" for n, b in enumerate(breaks))
    run = lambda var, key: (f"    BEGIN EXECUTE {var} INTO v, w; "
                            f"o := o || jsonb_build_object('{key}', jsonb_build_object('postcheck', v, 'report_only', w)); "
                            f"EXCEPTION WHEN others THEN o := o || jsonb_build_object('{key}', jsonb_build_object('error', SQLERRM)); END;\n")
    return (f"  -- {cid}: postcheck-{pc}\n  BEGIN\n    o := '{{}}';\n" + run(qvar(pc), 'before') + stm
            + f"    EXECUTE 'SELECT (' || {lit(proof)} || ')::text' INTO v; o := o || jsonb_build_object('applied', v);\n"
            + run(qvar(pc), 'after') + run(qvar('final'), 'final_after')
            + f"""    RAISE EXCEPTION 'undo-{cid}';
  EXCEPTION WHEN others THEN
    IF SQLERRM <> 'undo-{cid}' THEN o := o || jsonb_build_object('error', SQLERRM); END IF;
    r := r || jsonb_build_object({lit(cid)}, o || jsonb_build_object('postcheck', {lit(pc)}, 'expect', {lit(expect)}, 'text', {lit(text)}));
  END;
""")


# The first statement refuses any database that is not the test database, before any write:
#  (a) a production-only fact is present: public.pm_backlog_items holds more than 100 rows (the tracker lives on
#      production; on the test database the table exists and is empty). A missing table counts as "not production".
#  (b) a test-database-only fact is absent: the reserved test account in auth.users, compared by md5 of its id (no id
#      literal in the repository; one boolean is read, no row content).
#  (a) also reads pg_stat_user_tables.n_live_tup, which row level security cannot hide from a non-owner runner.
# The same two checks run again as the first statements inside the block that writes, so a client that runs one
# statement at a time and continues past an error still cannot reach a write.
GUARD_A = ("n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s "
           "WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100")
GUARD_B = "md5(u.id::text) = '53a385187695375e2e8695625a20a77a'"
REFUSE = f'verify-controls.sql refuses to run: {NEVER}'


def guard_checks(a=GUARD_A, b=GUARD_B):
    return f"""  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF {a} THEN
    RAISE EXCEPTION '{REFUSE} (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {b}) THEN
    RAISE EXCEPTION '{REFUSE} (test database marker absent)';
  END IF;
"""


def guard(a=GUARD_A, b=GUARD_B):
    return f"""DO $guard4263verify$
DECLARE n bigint := 0;
BEGIN
{guard_checks(a, b)}END
$guard4263verify$;
"""


def controls_block(a=GUARD_A, b=GUARD_B):
    return f"""DO $controls4263prod$
DECLARE n bigint := 0; r jsonb := '{{}}'; o jsonb; v text; w text;
""" + ''.join(f"  {qvar(k)} text := {dq(strip_sql(FILES[k]), f'$v{n}$')};\n" for n, k in enumerate(USED)) + f"""BEGIN
{guard_checks(a, b)}""" + ''.join(ctl_block(i, *c) for i, c in enumerate(CONTROLS)) + """  r := r || jsonb_build_object('guard_probe', current_setting('x4263.guard_probe', true));
  RAISE EXCEPTION 'POSTCHECK_CONTROLS %', r;
END
$controls4263prod$;
"""


verify_controls = f"""-- verify-controls.sql (generated by {REL}/gen.py) — {NEVER}
-- The first statement refuses any database that is not the test database (the guard below), before any write; the
-- same checks are the first statements inside the block that writes.
-- One transaction that ends in RAISE, so nothing is kept. For each break: the post-check runs, the break is made in a
-- subtransaction, a catalogue probe shows it applied, the same post-check and postcheck-final run again, then the
-- subtransaction is undone. A MUST HOLD break must fail the post-check; a REPORT ONLY break must leave postcheck = 'ok'
-- and appear in report_only. Afterwards: ~/.claude/bin/kt-sql -c "select extensions.pg_stat_statements_reset()".
{guard()}SET LOCAL lock_timeout = '5s';
""" + controls_block()


# ------------------------------------------------------------------------------------------------ expected.json, README
def counts(k):
    keys = keys_at(k)
    n_must = sum(1 for kind, _ in WANT[k].values() if label(kind) == 'MUST HOLD')
    return {'functions': len(keys['fn']), 'functions_absent': len(keys['dropped']), 'tables_or_sequences': len(keys['tables']),
            'pre_lane_tables': len(keys['pretables']), 'columns_added': len(keys['cols']), 'constraints': len(keys['cons']),
            'indexes': len(keys['idx']), 'cron_jobs': len(keys['cron']), 'ledger_rows': len(keys['ledger']),
            'must_hold': n_must, 'report_only': len(WANT[k]) - n_must}


stage_st = stage_of
expected = {
    'generated_by': f'{REL}/gen.py',
    'migrations': {v: {'file': per[v]['file'], 'file_md5': per[v]['file_md5']} for v in VERSIONS},
    'labels': {'default': 'MUST HOLD', 'report_only_kinds': REPORT_ONLY,
               'never_report_only_roles': list(NEVER_REPORT_ROLES), 'service_role_exception': SERVICE_ROLE_EXCEPTION,
               'kinds': {kind: label(kind) for kind in ALL_KINDS}},
    'anon_callable_mcp_by_stage': {'before_lane': ANON9, **{v: anon_list(per[v]['state']) for v in VERSIONS}},
    'authenticated_callable_mcp_by_stage': {'before_lane': AUTH_PRE, **{v: auth_list(per[v]['state']) for v in VERSIONS}},
    'postchecks': {k: {'file': f'postcheck-{k}.sql', 'counts': counts(k),
                       'pins': {i: {'label': label(kind), 'kind': kind, 'want': w} for i, (kind, w) in WANT[k].items()}} for k in RUN_ORDER},
    'fails_after': {k: {j: PRED[k][j] for j in PRED[k] if PRED[k][j]} for k in VERSIONS},
    'expected_at_final_state': {k: ('ok' if not predicted_diffs(k, 'final') else predicted_diffs(k, 'final')) for k in TEN_VERSIONS},
    **{f"expected_at_{n.replace('-', '_')}_state": {k: ('ok' if not predicted_diffs(k, n) else predicted_diffs(k, n)) for k in VERSIONS if k <= l}
       for n, l in NAMED_FINALS},
    'named_finals': [{'name': n, 'last': l, 'versions': [v for v in VERSIONS if v <= l], 'frozen_md5': FROZEN.get(n)} for n, l in NAMED_FINALS],
    'frozen_finals': FROZEN,
    'report_only_expected_on_keepr_test': TEST_REPORT,
    'controls': {c[0]: {'postcheck': c[1], 'expect': c[4], 'text': c[5]} for c in CONTROLS},
    'superseded_bodies_required_by_later_pre_checks': SUPERSEDED,
    'pre_lane_prefixed_functions_revoked_before_the_lane': PRE_LANE_PREFIXED,
    'pre_lane_table_grants_from_pre_lane_migrations': PRE_GRANTS,
    'older_tables_with_default_grants_withheld': PRE_WITHHELD,
    'older_tables_triggers_counted': {t: {'number': n, 'after': v} for t, (n, v) in TRIGGERS_COUNTED.items()},
}
assert not predicted_diffs('final', 'final')
for _n, _ in NAMED_FINALS:
    assert not predicted_diffs(_n, _n), _n

rows = []
for k in VERSIONS:
    cells = [f'{j}: ' + ('passes' if not PRED[k][j] else 'FAILS (' + '; '.join(PRED[k][j]) + ')') for j in VERSIONS if j > k]
    rows.append(f'| `postcheck-{k}.sql` | ' + ('<br>'.join(cells) if cells else '(last migration)') + ' |')

OPERATOR = """> Run `postcheck-<version>.sql` right after migration `<version>`.
> - `ok` and `report_only` empty: continue.
> - `ok` and `report_only` not empty: continue; paste the `report_only` text into pm_comments on BACKLOG-4263 with
>   the version.
> - An error: STOP the release run. Do not apply the next migration.
>   - If every listed difference is an owner or a cron username: find the role that applied the migration. If it is
>     not `postgres`, do not waive; fix the owner with a reviewed migration and re-run.
>   - Any difference in md5, security definer, search_path, strict, RLS, FORCE RLS, policies, triggers, the anon or
>     authenticated lists, the sweep, or an EXECUTE or table grant to anon, authenticated, PUBLIC or service_role is
>     never waived."""

LATER_NOTE = ("" if not LATER else f"""
## After the ten: the 2.49 migrations

Later lane migrations ({', '.join(f'`{f[:14]}`' for f in LATER)}) each have their own `postcheck-<version>.sql`, run
right after that migration. `postcheck-final.sql` is unchanged and still describes the state after the ten: production
runs it before the first later migration, and it fails after one (expected; see the table below).
Named finals (`gen.py`, `NAMED_FINALS`): `postcheck-<name>.sql` is the state after every lane migration up to and
including its last version, in version order. """ + '; '.join(f'`postcheck-{n}.sql`: through `{l}`' for n, l in NAMED_FINALS) + f""".
New finals are appended, never renamed. Every final below the highest version is frozen: its md5 is in `expected.json`
(`frozen_finals`) and `gen.py` stops if it would write it differently. A named final run on the test project is
expected to fail while any migration it covers is not yet applied there. The test-database harness in
`../backlog-4263-prod-verify/` covers the ten only.
CHECK texts and partial-index predicates first written after the ten up to `20261123180000` are not measured: each is
the measured text of an identical expression on an earlier table (`gen.py`, `PREDICTED_CHECKDEF`,
`PREDICTED_PREDICATE`; report only). Those of `20261203100000`, and its policy USING texts, were measured on the
dry-run database in one rolled-back call (`gen.py`, `MEASURED_CHECKDEF_DRYRUN`, `MEASURED_PREDICATE_DRYRUN`,
`MEASURED_POLICY_DRYRUN`; report only).
Finals through `{FEATURE_TERM_FROM}` or later pin `{FEATURE_TERM_NEW}` = `{FEATURE_TERM_WANT}` and read no plan row: which plans include
the feature is a setting, not schema. The files before them keep the first term (`{FEATURE_TERM_OLD}`), as they ran.
The term's test-database harness is `../backlog-4276-term/`.
Brokerage groups (`20261230100000`, `20261230110000`, `20270102100000`): their files pin the two tables, their functions, the
five functions and three policies `20261230110000` replaces or alters, and the bodies of four functions they rely on. Policy
texts are pinned as the md5 of the catalogue's text without `public.` and with white space collapsed (`gen.py`,
`MEASURED_POLICY_MD5`). The kits' own post-checks in `../backlog-4293/` and `../backlog-4293-p2b/` stay as they are.
Quota trim (`20270103100000`): it replaces `cloud_blob_erase_claim`, so its files pin the new body and the earlier finals stay as
they are. They also pin the bodies of `_cloud_autosave_license` and `_override_effective`, which the new functions call. The
kit's own post-check is `../backlog-4275-trim/postcheck-20270103100000.sql`.
AI connections switch, phase 2 (`20270105100000`): it replaces six functions (`_mcp_enter` among them), so its files pin the new
bodies and the earlier finals stay as they are. They also pin the plan key `ai_connections_switch` (default and tier, no plan
row) and the bodies of the four functions the new ones call: `_mcp_impersonating`, `_mcp_refuse`, `_org_feature_allowed`,
`member_status_is_deactivated`. The kit's own post-check is
`../backlog-4297-p2/postcheck-20270105100000.sql`.
Deal history, phase 1 (`20270106100000`): it creates `cloud_deal_history` with its purge job and replaces `cloud_upsert_deal`,
`cloud_upsert_parties` and `cloud_tombstone`, so its files pin the new bodies and the earlier finals stay as they are. The table's
identity sequence is pinned as a relation without privileges. The defaults of the three new columns are in the kit's own post-check
only: `../backlog-4294/postcheck-20270106100000.sql`.
A move keeps messages (`20270108100000`): it replaces `_mcp_r_list_deal_messages`, `_mcp_r_get_message` and `cloud_blob_erase_scrub`, so
its files pin the new bodies and the earlier finals stay as they are. They also pin that the readers' role `mcp_reader` is bound by row
security and may not create in `public`, and that `cloud_deals` has row security on. The kit's own post-check is
`../backlog-4294-p2/postcheck-20270108100000.sql`; its list of functions that name the active computer is only there.
Switch-change notices (`20270109100000`): it creates `org_ai_connection_notices` (closed to every API role), six functions and the first
trigger of `org_ai_connection_settings_audit`. The files that pin that table's trigger list as empty (`postcheck-20270101100000.sql` and
the named finals from `final-4297p1` through `final-4294p2`) are right at their own place in the apply order and stay as they are; after
this migration they are red on that line and are not run, unless it is rolled back (then `final-4294p2` is the matching one). `final-4297n` pins the trigger, and that it is the only one there. The
lock wait limit of the trigger's function is in its settings pin. The body of `member_status_grants_access` is pinned too. The kit's own
post-check is `../backlog-4297-notices/postcheck-20270109100000.sql`.
Disconnect everyone (`20270110100000`): it creates `org_ai_disconnect_events` and `org_ai_disconnect_notices` (both closed to every API
role) and six functions, and lets the log take three more events. The words of the seven CHECKs the kit requires word for word (six of
an event row, the log's events) are MUST HOLD here too, as is the default of `kind`. The body of `_mcp_bump` (the counter of the
action's hourly limit) is pinned for the first time. The kit's own post-check is `../backlog-4305/postcheck-20270110100000.sql`; the
foreign keys that point at `mcp_connections` are only there.
A member who left (`20270111100000`): it creates `ai_member_disconnects_due` (closed to every API role), seven functions, the job
`ai-member-disconnects` and two triggers on `organization_members`, a table older than the lane. Its files pin the full name list of that
table's triggers, each new trigger with its whole definition, and that `zz_end_ai_apps_of_deactivated_member` is the last of the triggers after a
change. The body of `_activity_actor` is pinned for the first time. The kit's own post-check is `../backlog-4306/postcheck-20270111100000.sql`.

### Tables older than the lane

- **Triggers.** The name list is replayed from every migration, and the replay must give the number counted on both hosted databases (`gen.py`,
  `TRIGGERS_COUNTED`: """ + '; '.join(f'`{t}`: {n} after `{v}`' for t, (n, v) in TRIGGERS_COUNTED.items()) + f"""). A table that is not there stops the generator.
- **Grants, when a migration names the table:** replayed, every role pinned, as before.
- **Grants, when no migration names it** (`organization_members`): pinned is what the migrations say: `PUBLIC` and `mcp_reader` hold nothing of their
  own; `anon` and `authenticated` do not hold what a `REVOKE ... ON ALL TABLES` took from them (`TRUNCATE`).
""")
readme = f"""# Production post-checks for migrations {FIRST} .. {VERSIONS[-1]} (BACKLOG-4263)

Generated by `gen.py`; do not hand-edit. `python3 gen.py check` fails when any file here is stale.

## Operator instruction

{OPERATOR}

A waiver of an owner or cron-username difference needs the founder's recorded go, naming the role and why it is
harmless.

Before the first apply: confirm `pg_cron` is enabled on the database. 110000 skips scheduling `cloud-todo-purge`
without it (its post-check then fails on `cron job cloud-todo-purge`); 190000 refuses to apply.

Files `postcheck-{FIRST}.sql` .. `postcheck-20261118140000.sql` have never run against a catalogue at their own stage
(on the test project they were only run after all ten migrations, where they fail as listed below). If one fails,
first re-derive the pin from the migration (`gen.py`), then question the database.

Lines 8-20 of `apply-order.txt` (the eight held files and 20261117120000) have their own apply files and post-checks
in `../backlog-4272-held-prod/` (order, what each checks: its README.md) and `../backlog-4257-prod/`; their
`postcheck:` field names them by path relative to `apply-order.txt`. The four lines production already has keep `-`.

20261220130000 (BACKLOG-4271 X3): apply it as ONE transaction with no upload running (it holds ACCESS EXCLUSIVE on
cloud_message_links until commit). After it has committed and its post-check is `ok`, run on its own, outside that
transaction: `ANALYZE public.cloud_message_links;`

## What each file is

`postcheck-<version>.sql` is one read-only `SELECT` describing the database right after migration `<version>`. It
returns one row with two columns:

| Column | Value |
|---|---|
| `postcheck` | `ok` when every MUST HOLD assertion holds |
| `report_only` | `''`, or `<id>: want <x>, got <y> \\| ...` for each REPORT ONLY assertion that differs |

When a MUST HOLD assertion differs, the statement fails with:

```
invalid input syntax for type integer: "POSTCHECK <version> FAILED: <must-hold differences> || REPORT ONLY: <report differences>"
```

Style: one `SELECT` (no `DO` block) that calls no function with a side effect. The error is produced by casting the
list of differences to `integer`, which happens only when there is a difference.

Catalogue views read: `pg_catalog.pg_proc`, `pg_language`, `pg_class`, `pg_attribute`, `pg_constraint`, `pg_index`,
`pg_policy`, `pg_trigger`, `pg_sequence`, `pg_namespace`; functions `to_regprocedure`, `to_regclass`, `to_regrole`,
`aclexplode`, `acldefault`, `format_type`, `pg_get_constraintdef`, `pg_get_expr`, `has_function_privilege`; plus
`cron.job` and `supabase_migrations.schema_migrations`. No temporary table, no setting, no data table.

## Labels

Every assertion is **MUST HOLD** unless its kind is one of these **REPORT ONLY** kinds (the `rule` CTE in each file;
`expected.json` → `labels`):

""" + '\n'.join(f'- `{k}`: {v}' for k, v in REPORT_ONLY.items()) + f"""

No assertion about `PUBLIC`, `anon`, `authenticated` or `service_role` is report-only, with one named exception:
`{SERVICE_ROLE_EXCEPTION}` (service_role on tables created before the lane; open finding F-12b). `gen.py` and the
jest tripwire both enforce this. `procost` is deliberately not pinned: no migration sets it.

MUST HOLD pins that come from the applying role rather than the migration text: function and table owners
(`postgres`, or `mcp_reader` under `SET ROLE`), the cron `username`; and from state before the lane: the owners and
kept grants of replaced pre-lane functions, the nine pre-lane anon-callable and six authenticated-callable names, the
grants on pre-lane tables (replayed from the pre-lane migrations).

## What each file pins

For every function the migration creates or replaces: existence with the exact argument types, `md5(prosrc)`
(computed here from the migration text), owner, security definer, volatility, language, `proconfig`, return type,
strict, leakproof, parallel; whether each of `PUBLIC`, `anon`, `authenticated`, `service_role`, `mcp_reader` holds
`EXECUTE`; and the list of other grantees (report only). For every function it drops: absent.
For every table or sequence it creates: kind, owner, the privileges of each of the five roles (none), other grantees
(report only), row level security, FORCE row level security (off), triggers (none), policies (none), columns with
types and `not null`. For tables created before the lane that it alters (see also "Tables older than the lane"): the privileges of `PUBLIC`, `anon`,
`authenticated`, `mcp_reader` (as the pre-lane migrations left them) and `service_role` (report only).
Added columns; constraints (type, columns, CHECK literal set, foreign key target and delete action) plus the full CHECK
text (report only); indexes (table, unique, columns, partial) plus the predicate text (report only); cron jobs it
schedules (exactly once, schedule, command, username, active, this database); the ledger row of its own version; the
anon-callable and authenticated-callable `mcp_*` lists for that stage; no `ai_app_*`/`_mcp_*`/`_cloud_*` function
executable by `anon` or `authenticated`.

Not pinned: totals of functions or cron jobs, row counts, other versions in the ledger, any id.

| File | MUST HOLD | REPORT ONLY | Functions | Absent | Tables/sequences | Pre-lane tables | Added columns | Constraints | Indexes | Cron jobs | anon `mcp_*` | authenticated `mcp_*` |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
""" + '\n'.join(f"| `postcheck-{k}.sql` | {counts(k)['must_hold']} | {counts(k)['report_only']} | {counts(k)['functions']} | {counts(k)['functions_absent']} | "
                f"{counts(k)['tables_or_sequences']} | {counts(k)['pre_lane_tables']} | {counts(k)['columns_added']} | {counts(k)['constraints']} | "
                f"{counts(k)['indexes']} | {counts(k)['cron_jobs']} | {len(anon_list(stage_st(k)))} | {len(auth_list(stage_st(k)))} |" for k in RUN_ORDER) + """

## Callable `mcp_*` functions at each stage

""" + '\n'.join(f"- {'before the lane' if s == 'before_lane' else 'after ' + s}: anon {len(a)}, authenticated {len(u)}"
                for (s, a), u in zip(expected['anon_callable_mcp_by_stage'].items(), expected['authenticated_callable_mcp_by_stage'].values())) + """

Full lists: `expected.json` → `anon_callable_mcp_by_stage`, `authenticated_callable_mcp_by_stage`.

## On the test project

`report_only` at the final state lists `service_role` privileges on the six pre-lane tables the lane alters; a file
run after later migrations also reports the CHECK text those migrations changed (`expected.json` →
`report_only_expected_on_keepr_test`). Everything else is empty.

## Which earlier post-checks fail after which later migration

Expected; each cell lists the MUST HOLD ids that differ.

| Post-check | Result after each later migration |
|---|---|
""" + '\n'.join(rows) + """
""" + LATER_NOTE + """
## Files

| File | What it is |
|---|---|
| `gen.py` | Generator and `check` / `report` modes |
| `postcheck-<version>.sql` | Read-only post-check per migration |
| `postcheck-final.sql` | Read-only post-check of the state after the ten (frozen: production runs it before the later ones) |""" + ("" if not LATER else f"""
""" + ''.join(f"""
| `postcheck-{n}.sql` | Read-only post-check of the state after every lane migration through `{l}`{' (frozen)' if n in FROZEN else ''} |""" for n, l in NAMED_FINALS)) + """
| `expected.json` | Pinned facts with labels, callable lists per stage, predicted failures |

Every `.sql` file in this folder is read-only. The test-database harness (`verify-run.sql`, `verify-controls.sql`) is
in `../backlog-4263-prod-verify/` and is never run on production.
"""

OUTS = {f'postcheck-{k}.sql': FILES[k] for k in RUN_ORDER}
OUTS['expected.json'] = json.dumps(expected, indent=2, ensure_ascii=False) + '\n'
OUTS['README.md'] = readme


# ------------------------------------------------------------------------------------------------ apply-order.txt
APPLY_ORDER_FROM = '20261112170000'
CREATES = re.compile(r'CREATE (?:OR REPLACE )?(?:UNIQUE )?(TABLE|FUNCTION|INDEX|TRIGGER|POLICY|SEQUENCE|VIEW|TYPE|EXTENSION|SCHEMA)'
                     r'(?: IF NOT EXISTS)? (?:CONCURRENTLY )?((?:public\.|auth\.|extensions\.)?\w+)', re.I)


def apply_order_line(f):
    text = open(os.path.join(MIGDIR, f), encoding='utf-8').read()
    stmts = [ws(code) for _, code, _ in split(text)]
    lock = lock_timeout_first(text)
    made = []
    for x in stmts:
        m = CREATES.match(x)
        if m and f'{m.group(1).lower()} {m.group(2)}' not in made:
            made.append(f'{m.group(1).lower()} {m.group(2)}')
    pc = f'postcheck-{f[:14]}.sql' if f[:14] in VERSIONS else HELD_POSTCHECK.get(f[:14], '-')
    return (f'{f[:14]} | {f} | {md5(text)} | transport_lock_timeout: {str(not lock).lower()} | postcheck: {pc} | '
            f'creates: {", ".join(made) if made else "(none at top level)"}')


# Lines 8-20 (BACKLOG-4272): the pending files' post-checks live in ../backlog-4272-held-prod/ (and, for 20261117120000,
# ../backlog-4257-prod/); the four lines production already has keep '-'
HELD_POSTCHECK = {**{v: f'../backlog-4272-held-prod/postcheck-{v}.sql' for v in ('20261112170000', '20261112180000', '20261112190000', '20261114110000',
                                                                                 '20261114130000', '20261114140000', '20261116100000', '20261116120000')},
                  '20261117120000': '../backlog-4257-prod/postcheck-20261117120000.sql'}
for _v, _p in HELD_POSTCHECK.items():
    assert os.path.exists(os.path.join(HERE, _p)), ('a held-line post-check is missing', _p)
APPLY_FILES = sorted(f for f in os.listdir(MIGDIR) if f.endswith('.sql') and f[:14] >= APPLY_ORDER_FROM)
assert [f for f in APPLY_FILES if f[:14] in VERSIONS] == [f for f in MIGS if f[:14] >= APPLY_ORDER_FROM]
OUTS['apply-order.txt'] = (f"""# apply-order.txt (generated by {REL}/gen.py; do not hand-edit)
# Migration files from {APPLY_ORDER_FROM} in version order, one per line:
#   version | file | file md5 | transport_lock_timeout | postcheck | creates
# transport_lock_timeout: false only when the file's first statement (comments aside) is a top-level SET LOCAL
#   lock_timeout; otherwise true, and the sender puts SET LOCAL lock_timeout = '3s'; in front of it. postcheck: the read-only post-check to run right after it (lane files), '-' for other files.
# creates: the objects its top-level statements create (objects created inside DO blocks are not listed).
# A file is pending only when neither its version nor its name is in the target ledger.
""" + '\n'.join(apply_order_line(f) for f in APPLY_FILES) + '\n')
VERIFY_README = f"""# Test-database harness for the BACKLOG-4263 production post-checks

**TEST DATABASE ONLY. Never run on production.** Generated by `../backlog-4263-prod/gen.py`; do not hand-edit.

| File | What it does |
|---|---|
| `verify-run.sql` | Reads only. Runs `postcheck-final.sql` and the ten post-checks once each and ends in `RAISE`, so nothing is kept. |
| `verify-controls.sql` | Breaks the catalogue on purpose (grants, owners, RLS, a replaced function body, a cron schedule, a role, an index) inside one transaction that ends in `RAISE`, so nothing is kept. Its **first statement refuses** any database that is not the test database, before any write. |

The refusal raises when either holds:

1. `public.pm_backlog_items` has more than 100 rows (the tracker lives on production; on the test database the table
   is empty; a missing table counts as not production).
2. The reserved test account is absent from `auth.users` (compared by the md5 of its id; no id is stored here).

Run with `~/.claude/bin/kt-sql <file>`, then `~/.claude/bin/kt-sql -c "select extensions.pg_stat_statements_reset()"`.
Read the result with `python3 ../backlog-4263-prod/gen.py report <output>`.
The same two checks are the first statements inside the block that writes, so a client that runs one statement at a
time and continues past an error still stops there.
`python3 ../backlog-4263-prod/gen.py guard-control <out>` writes the refusal control: four mutants (each refusal
forced, in the top-level guard and in the writing block) must refuse before the first write, then the unmodified
`verify-controls.sql` runs to its rollback.
"""
# ------------------------------------------------------------------------------------------------ BACKLOG-4276 term harness
# ../backlog-4276-term/ (TEST DATABASE ONLY): both feature terms, copied from the finals that carry them, on four data
# states. Generated here, so `check` fails when the harness and the finals differ.
TREL = 'supabase/tests/backlog-4276-term'
TDIR = os.path.join(REPO, TREL)
TERM_FINALS = {'new': (LAST_FINAL, FEATURE_TERM_NEW, FEATURE_TERM_WANT), 'old': ('final-4276tc', FEATURE_TERM_OLD, 'false/false')}
_K = "'ai_team_tools'"
_DEL = f"DELETE FROM public.plan_features WHERE feature_id = (SELECT f.id FROM public.feature_definitions f WHERE f.key = {_K})"
_INS = ("INSERT INTO public.plan_features (plan_id, feature_id, enabled) SELECT p.id, f.id, true FROM public.plans p CROSS JOIN "
        f"public.feature_definitions f WHERE f.key = {_K} ORDER BY p.id LIMIT 1")
TERM_ARMS = [  # (arm, statements (the last one must write exactly one row), new term, new green, old term, old green)
    ('plan_row_present', [_DEL, _INS], 'false', True, 'false/true', False),
    ('no_plan_row', [_DEL, _INS, _DEL], 'false', True, 'false/false', True),
    ('default_flipped', [_DEL, f"UPDATE public.feature_definitions SET default_value = 'true' WHERE key = {_K}"], 'true', False, 'true/false', False),
    ('key_renamed', [_DEL, f"UPDATE public.feature_definitions SET key = 'x4276_renamed' WHERE key = {_K}"], '(no such feature)', False, None, False)]


def term_expr(which):
    """the expression as the final's own text has it (between its WHEN name THEN and the next WHEN or END)"""
    final, name, want = TERM_FINALS[which]
    text = FILES[final]
    assert text.count(f"({lit(name)}, {lit(want)})") == 1, (final, name, want)
    at = text.index(f'WHEN {lit(name)} THEN ') + len(f'WHEN {lit(name)} THEN ')
    ends = [i for i in (text.find(" WHEN '", at), text.find(' END\n', at)) if i >= 0]
    expr = text[at:min(ends)]
    assert expr == DATA_EXPR[name], ('the harness expression is not the one the final reads', final)
    return expr


def term_arm(arm, stmts, new, new_ok, old, old_ok):
    q = lambda x: 'NULL' if x is None else lit(x)
    return (f"  -- {arm}: new term {'green' if new_ok else 'red'}, old term {'green' if old_ok else 'red'}\n  BEGIN\n"
            + ''.join(f"    x_stmt := {dq1(s)};\n    EXECUTE x_stmt;\n    GET DIAGNOSTICS x_rows = ROW_COUNT;\n" for s in stmts)
            + f"""    EXECUTE x_new_sql INTO x_new;
    EXECUTE x_old_sql INTO x_old;
    EXECUTE x_state_sql INTO x_state;
    x_ok := x_rows = 1 AND x_new IS NOT DISTINCT FROM {q(new)} AND x_old IS NOT DISTINCT FROM {q(old)}
            AND (x_new IS NOT DISTINCT FROM {lit(TERM_FINALS['new'][2])}) = {str(new_ok).lower()} AND (x_old IS NOT DISTINCT FROM {lit(TERM_FINALS['old'][2])}) = {str(old_ok).lower()};
    x_arm := jsonb_build_object('statement', x_stmt, 'rows', x_rows, 'read_back', x_state, 'new_term', x_new, 'new', CASE WHEN x_new IS NOT DISTINCT FROM {lit(TERM_FINALS['new'][2])} THEN 'green' ELSE 'red' END,
                                'old_term', x_old, 'old', CASE WHEN x_old IS NOT DISTINCT FROM {lit(TERM_FINALS['old'][2])} THEN 'green' ELSE 'red' END, 'as_expected', x_ok);
    RAISE EXCEPTION 'undo-4276-term';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM <> 'undo-4276-term' THEN RAISE; END IF;
    x_all := x_all AND coalesce(x_ok, false);
    r := r || jsonb_build_object({lit(arm)}, x_arm);
  END;
""")


def dq1(s):
    assert '$s4276$' not in s and '\n' not in s
    return f'$s4276${s}$s4276$'


TERM_HARNESS = f"""-- harness-4276-term.sql (generated by {REL}/gen.py; do not hand-edit). {NEVER}
-- One DO block: the test-database guard, four arms (each undone in its own subtransaction), then RAISE: nothing is kept.
-- Row writes only (public.plan_features, public.feature_definitions, the ai_team_tools rows); no LOCK, no schema change.
-- Pass: the error text starts with TERM4276 and holds "all_as_expected": true. Run with ~/.claude/bin/kt-sql.
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '20s';
DO $term4276$
DECLARE
  n bigint := 0; r jsonb := '{{}}'; x_arm jsonb; x_state jsonb; x_before jsonb; x_after jsonb;
  x_stmt text; x_rows bigint; x_new text; x_old text; x_ok boolean; x_all boolean := true;
  x_new_sql text := {dq1('SELECT ' + term_expr('new'))};
  x_old_sql text := {dq1('SELECT ' + term_expr('old'))};
  x_state_sql text := $s4276$SELECT jsonb_build_object('features', (SELECT jsonb_agg(jsonb_build_object('key', f.key, 'default_value', f.default_value) ORDER BY f.key) FROM public.feature_definitions f WHERE f.key IN ('ai_team_tools', 'x4276_renamed')), 'plan_rows', (SELECT count(*) FROM public.plan_features pf JOIN public.feature_definitions f ON f.id = pf.feature_id WHERE f.key IN ('ai_team_tools', 'x4276_renamed')))$s4276$;
BEGIN
{guard_checks().replace('verify-controls.sql', 'harness-4276-term.sql')}  EXECUTE x_state_sql INTO x_before;
""" + ''.join(term_arm(*a) for a in TERM_ARMS) + """  EXECUTE x_state_sql INTO x_after;
  x_all := x_all AND x_before = x_after;
  RAISE EXCEPTION 'TERM4276 %', jsonb_build_object('all_as_expected', x_all, 'before', x_before, 'after_equals_before', x_before = x_after, 'arms', r);
END
$term4276$;
"""
TERM_README = f"""# The ai_team_tools term of the cumulative post-checks (BACKLOG-4276)

**TEST DATABASE ONLY. Never run on production.** Generated by `../backlog-4263-prod/gen.py`; do not hand-edit. Its
`check` fails when this harness and the finals differ.

`harness-4276-term.sql` is one `DO` block that ends in `RAISE`, so nothing is kept. It evaluates the term of
`postcheck-{TERM_FINALS['new'][0]}.sql` (new) and of `postcheck-{TERM_FINALS['old'][0]}.sql` (old), copied from those files, on four states:

| Arm | New term | Old term |
|---|---|---|
""" + ''.join(f"| `{a}` | {'green' if no else 'red'} (`{nw}`) | {'green' if oo else 'red'} (`{'NULL' if ol is None else ol}`) |\n" for a, _, nw, no, ol, oo in TERM_ARMS) + """
Each arm prints the statement that changed the state, its row count (must be 1), the state read back, and both values.
Pass: `all_as_expected` is true and `after_equals_before` is true. Run: `~/.claude/bin/kt-sql harness-4276-term.sql`.
"""
TOUTS = {'harness-4276-term.sql': TERM_HARNESS, 'README.md': TERM_README}
VOUTS = {'verify-run.sql': verify_run, 'verify-controls.sql': verify_controls, 'README.md': VERIFY_README}
FIRST_WRITE = CONTROLS[0][2][0]
GUARD_MUTANTS = {'a_production_rows_present': guard(a='n > -1'), 'b_test_marker_absent': guard(b=GUARD_B.replace("'53a3", "'0000")),
                 'c_in_block_production_rows_present': controls_block(a='n > -1'),
                 'd_in_block_test_marker_absent': controls_block(b=GUARD_B.replace("'53a3", "'0000"))}
assert all(m not in (guard(), controls_block()) for m in GUARD_MUTANTS.values())
guard_control = ('-- guard control (generated by gen.py guard-control) — TEST DATABASE ONLY; ends in a rollback.\n'
                 + 'DO $guardctl4263$\nDECLARE e text; res jsonb := \'{}\';\nBEGIN\n'
                 + ''.join(f"""  BEGIN
    EXECUTE {dq(strip_sql(m), f'$m{i}$')};
    EXECUTE {dq(FIRST_WRITE, f'$w{i}$')};
    e := NULL;
  EXCEPTION WHEN others THEN e := SQLERRM;
  END;
  res := res || jsonb_build_object({lit(mid)}, jsonb_build_object('error', e,
           'first_write_absent', (SELECT md5(prosrc) FROM pg_proc WHERE oid = 'public.mcp_register_client(text,text,text,text[],bytea)'::regprocedure)
                                 = {lit(FINAL['fn']['mcp_register_client(text,text,text,text[],bytea)']['md5'])}));
  IF e IS NULL OR e NOT LIKE {lit(REFUSE + '%')} THEN
    RAISE EXCEPTION 'GUARD CONTROL FAILED: %', res;
  END IF;
""" for i, (mid, m) in enumerate(GUARD_MUTANTS.items()))
                 + "  PERFORM set_config('x4263.guard_probe', res::text, true);\nEND\n$guardctl4263$;\n" + verify_controls)


def ids_of(text):
    return sorted(x.strip() for x in re.findall(r'(?:^|\| )([^|]+?): want ', text or ''))


if len(sys.argv) > 2 and sys.argv[1] == 'report':
    raw = open(sys.argv[2]).read()
    try:
        msg = json.loads(raw.splitlines()[0])['message']
    except Exception:
        msg = raw
    if 'POSTCHECK_RUN ' in msg:
        res = json.loads(msg[msg.index('POSTCHECK_RUN ') + 14:].split('\nCONTEXT')[0])
        bad = 0
        for k in VERIFY_ORDER:
            got = res.get(k, {})
            pred = [] if k == 'final' else predicted_diffs(k, 'final')
            rep = TEST_REPORT[k]
            if not pred:
                ok = got.get('postcheck') == 'ok' and ids_of(got.get('report_only')) == sorted(rep)
            else:
                e = got.get('error', '')
                must, _, reptxt = e.partition(' || REPORT ONLY: ')
                ok = 'FAILED: ' in must and ids_of(must.split('FAILED: ', 1)[1]) == sorted(pred) and ids_of(reptxt) == sorted(rep)
            bad += not ok
            print(('MATCH ' if ok else 'DIFF  ') + k + ': ' + json.dumps(got, ensure_ascii=False)[:2500])
            if not ok:
                print('      predicted must: ' + json.dumps(pred) + ' report: ' + json.dumps(rep))
        sys.exit(1 if bad else 0)
    if 'POSTCHECK_CONTROLS ' in msg:
        res = json.loads(msg[msg.index('POSTCHECK_CONTROLS ') + 19:].split('\nCONTEXT')[0])
        bad = 0
        gp = res.pop('guard_probe', None)
        print('guard_probe: ' + str(gp))
        for cid, pc, _, _, expect, text in CONTROLS:
            o = res.get(cid, {})
            base_rep = sorted(TEST_REPORT[pc])
            before_ok = o.get('before', {}).get('postcheck') == 'ok' and ids_of(o.get('before', {}).get('report_only')) == base_rep
            after, fa = o.get('after', {}), o.get('final_after', {})
            if expect == 'error':
                hit = 'FAILED' in after.get('error', '') and text in after.get('error', '').split(' || REPORT ONLY: ')[0] and 'FAILED' in fa.get('error', '')
            else:
                hit = after.get('postcheck') == 'ok' and text in (after.get('report_only') or '') and fa.get('postcheck') == 'ok'
            ok = before_ok and o.get('applied') == 'true' and hit and 'error' not in o
            bad += not ok
            print(('OK  ' if ok else 'BAD ') + cid + ' ' + json.dumps(o, ensure_ascii=False)[:1800])
        sys.exit(1 if bad else 0)
    print(msg[:3000])
    sys.exit(2)
if len(sys.argv) > 2 and sys.argv[1] == 'guard-control':
    open(sys.argv[2], 'w', encoding='utf-8').write(guard_control)
    print('written', sys.argv[2], md5(guard_control))
    sys.exit(0)
ALL_OUTS = {os.path.join(HERE, k): v for k, v in OUTS.items()}
ALL_OUTS.update({os.path.join(VDIR, k): v for k, v in VOUTS.items()})
ALL_OUTS.update({os.path.join(TDIR, k): v for k, v in TOUTS.items()})
if len(sys.argv) > 1 and sys.argv[1] == 'check':
    extra = [f for f in os.listdir(HERE) if f.startswith('verify-')]
    bad = [os.path.relpath(k, REPO) for k, v in ALL_OUTS.items() if not os.path.exists(k) or open(k, encoding='utf-8').read() != v] + extra
    bad += [f'postcheck-{n}.sql (FROZEN, md5 {m})' for n, m in FROZEN.items()
            if not os.path.exists(os.path.join(HERE, f'postcheck-{n}.sql')) or md5(open(os.path.join(HERE, f'postcheck-{n}.sql'), encoding='utf-8').read()) != m]
    print('differs: ' + ', '.join(bad) if bad else 'all generated files match')
    sys.exit(1 if bad else 0)
os.makedirs(VDIR, exist_ok=True)
os.makedirs(TDIR, exist_ok=True)
for k, v in ALL_OUTS.items():
    open(k, 'w', encoding='utf-8').write(v)
for k in RUN_ORDER:
    print(f'postcheck-{k}.sql', md5(OUTS[f"postcheck-{k}.sql"]), counts(k))
print('statement kinds outside the modelled ones:', stmt_kinds)
