"""BACKLOG-4294 phase 2: a name that is both a PL/pgSQL variable and something in an SQL statement of the same body.
Imported by gen.py, which runs it over every file it writes.

PL/pgSQL replaces names in its SQL statements by its own variables. With a variable w, `SELECT w.id FROM t w` reads the
variable (55000 "record w is not assigned yet") or stops as ambiguous (42702). Only a database notices: the text parses.

For every DO block and every LANGUAGE plpgsql function, at any depth (a migration stored as an array of quoted statements is
opened too), the names are the parameters, the declared variables and the loop variables. A finding is
  - a name also used as a table alias, a CTE name or an unaliased table of a statement of that body; or
  - a name used without a qualifier in a statement that reads or writes a table with a column of that name.
Comments and quoted strings are not code: SQL assembled for EXECUTE is not searched (variables are not replaced in it).
Not judged: LANGUAGE sql bodies (there the column wins, without an error), and columns of views, functions and subqueries.
"""
import os
import re

TOKEN = re.compile(r"""--[^\n]*|/\*.*?\*/|(?P<dollar>\$(?P<tag>\w*)\$(?P<body>.*?)\$(?P=tag)\$)|(?P<str>[eE]?'(?:[^']|'')*')
    |(?P<id>"[^"]+"|[A-Za-z_][\w$]*)|(?P<num>\d[\w.]*)|(?P<op>:=|::|\S)""", re.S | re.X)
NOT_ALIAS = set('''where on using set join inner left right full cross natural order group having limit offset union intersect except for returning
    values select from into and or not as loop then do when window fetch with if else end is in by lateral only tablesample default overriding'''.split())
ARG_FROM = {'extract', 'substring', 'trim', 'overlay', 'position'}


class Tok:
    __slots__ = ('kind', 'text', 'low', 'pos', 'body')

    def __init__(self, kind, text, pos, body=None):
        self.kind, self.text, self.pos, self.body = kind, text, pos, body
        self.low = text.strip('"').lower() if kind == 'id' else text


def tokens(text, base=0):
    out = []
    for m in TOKEN.finditer(text):
        if m.lastgroup is None and m.group('dollar') is None:
            continue
        if m.group('dollar') is not None:
            out.append(Tok('dollar', '$$', base + m.start(), (m.group('body'), base + m.start('body'))))
        else:
            k = next(k for k in ('str', 'id', 'num', 'op') if m.group(k) is not None)
            out.append(Tok(k, m.group(k), base + m.start()))
    return out


def close(ts, i):
    """the index of the bracket that closes ts[i]"""
    d = 0
    for j in range(i, len(ts)):
        d += (ts[j].text == '(') - (ts[j].text == ')')
        if d == 0:
            return j
    return len(ts) - 1


def bodies(text, base=0):
    """(what it is, its parameter names, tokens of the body) for every PL/pgSQL body in text, nested ones too"""
    ts, out = tokens(text, base), []
    for i, t in enumerate(ts):
        if t.kind != 'dollar':
            continue
        prev, name, params, plpgsql = ts[i - 1].low if i else '', '', set(), False
        if prev == 'do':
            name, plpgsql = 'DO block', True
        elif prev == 'as':
            s = max((j for j in range(i) if ts[j].low in ('function', 'procedure') and ts[j - 1].low in ('create', 'replace')), default=None)
            if s is not None:
                p = next(j for j in range(s, i) if ts[j].text == '(')
                name = ''.join(x.text for x in ts[s + 1:p])
                q = close(ts, p)
                lists = [(p, q)]
                r = next((j for j in range(q, i) if ts[j].low == 'table' and ts[j - 1].low == 'returns'), None)
                if r:
                    lists.append((r + 1, close(ts, r + 1)))
                for a, b in lists:
                    depth, start = 0, True
                    for x in ts[a + 1:b]:
                        depth += (x.text in '([') - (x.text in ')]')
                        if start and x.kind == 'id' and x.low not in ('in', 'out', 'inout', 'variadic'):
                            params.add(x.low)
                            start = False
                        if depth == 0 and x.text == ',':
                            start = True
                end = next((j for j in range(i, len(ts)) if ts[j].text == ';'), len(ts))
                plpgsql = any(ts[j].low == 'language' and ts[j + 1].low == 'plpgsql' for j in range(s, end - 1))
        if plpgsql:
            out.append((name, params, tokens(*t.body)))
        out += bodies(*t.body)
    return out


def variables(ts, params):
    names, i = set(params), 0
    while i < len(ts):
        if ts[i].low == 'declare':
            start, i = True, i + 1
            while i < len(ts) and ts[i].low != 'begin':
                if start and ts[i].kind == 'id':
                    names.add(ts[i].low)
                    start = False
                if ts[i].text == ';':
                    start = True
                i += 1
        elif ts[i].low == 'for' and i + 2 < len(ts) and ts[i + 1].kind == 'id' and ts[i + 2].low == 'in':
            names.add(ts[i + 1].low)
        i += 1
    return names


def from_item(ts, i, insert=False):
    """one FROM / JOIN / UPDATE / INSERT INTO item at ts[i]: (table or None, alias token or None, the index after it)"""
    n, table, last = len(ts), None, None
    while i < n and ts[i].low in ('only', 'lateral'):
        i += 1
    if i < n and ts[i].text == '(':
        i = close(ts, i) + 1
    elif i < n and ts[i].kind == 'id':
        last = ts[i]
        while i + 2 < n and ts[i + 1].text == '.' and ts[i + 2].kind == 'id':
            i += 2
            last = ts[i]
        i += 1
        if i < n and ts[i].text == '(' and not insert:
            i = close(ts, i) + 1
        else:
            table = last.low
    else:
        return None, None, i
    if i + 1 < n and ts[i].low == 'with' and ts[i + 1].low == 'ordinality':
        i += 2
    if i < n and ts[i].low == 'as':
        i += 1
    if i < n and ts[i].kind == 'id' and ts[i].low not in NOT_ALIAS:
        alias = ts[i]
        i += 1
        if i < n and ts[i].text == '(':
            i = close(ts, i) + 1
        return table, alias, i
    return table, last if table else None, i


def sources(ts):
    """(tables, alias tokens) of a statement: FROM lists, JOINs, UPDATE, INSERT INTO, CTE names. A table comes with the first
    and last token of the brackets it stands in: its columns are seen there and deeper, not outside"""
    tables, aliases, stack = set(), [], []
    add = lambda table: tables.add((table, *((stack[-1][1], close(ts, stack[-1][1])) if stack else (0, len(ts)))))
    for i, t in enumerate(ts):
        if t.text == '(':
            stack.append((ts[i - 1].low if i else '', i))
        elif t.text == ')' and stack:
            stack.pop()
        prev, nxt = ts[i - 1].low if i else '', ts[i + 1] if i + 1 < len(ts) else None
        j = None
        if t.low == 'from' and not (prev == 'distinct' and i > 1 and ts[i - 2].low in ('is', 'not')) and not (stack and stack[-1][0] in ARG_FROM):
            j = i + 1
        elif t.low == 'join' or (t.low == 'using' and not any(x.low == 'raise' for x in ts[:i]) and nxt and nxt.text != '('):
            j = i + 1
        elif t.low == 'update' and prev not in ('for', 'key', 'do') and nxt and nxt.kind == 'id' and nxt.low not in ('of', 'nowait', 'skip'):
            j = i + 1
        elif t.low == 'into' and prev == 'insert':
            j = i + 1
        elif t.kind == 'id' and nxt and nxt.low == 'as' and prev in ('with', 'recursive', ',') and i + 2 < len(ts) and (
                ts[i + 2].text == '(' or ts[i + 2].low == 'materialized') and any(x.low == 'with' for x in ts[:i]):
            aliases.append(t)
        while j is not None:
            table, alias, k = from_item(ts, j, t.low == 'into')
            add(table)
            if alias:
                aliases.append(alias)
            j = k + 1 if t.low == 'from' and k < len(ts) and ts[k].text == ',' else None
    return {x for x in tables if x[0]}, aliases


def split(ts):
    out, cur = [], []
    for t in ts:
        if t.text == ';':
            out.append(cur)
            cur = []
        else:
            cur.append(t)
    return out + [cur]


def bare_uses(ts, names, a, z):
    """between tokens a and z: identifiers of names used without a qualifier as a value: not a call, a label, a target or a type"""
    out, skip = [], set()
    for i, t in enumerate(ts):
        if t.text == '(' and i > 1 and (any(ts[j].low == 'into' and ts[j - 1].low == 'insert' for j in range(max(1, i - 6), i)) and ts[i - 1].kind == 'id'
                                        or ts[i - 1].low == 'conflict'):
            skip.update(range(i, close(ts, i) + 1))
    for i, t in enumerate(ts):
        if not a <= i <= z or t.kind != 'id' or t.low not in names or i in skip:
            continue
        prev, nxt = ts[i - 1] if i else None, ts[i + 1].text if i + 1 < len(ts) else ''
        if (prev and (prev.text in ('.', '::') or prev.low == 'as')) or nxt in ('.', '(', ':='):
            continue
        if nxt == '=' and prev and (prev.low == 'set' or prev.text == ',') and any(x.low == 'set' for x in ts[:i]) and not any(x.low == 'where' for x in ts[:i]):
            continue
        out.append(t)
    return out


def columns(texts):
    """table -> its columns, from every CREATE TABLE and ADD COLUMN in texts"""
    out = {}
    for text in texts:
        ts = tokens(text)
        for i, t in enumerate(ts):
            if t.low != 'table' or ts[i - 1].low not in ('create', 'alter', 'temp', 'temporary', 'unlogged'):
                continue
            j = i + 1
            while ts[j].low in ('if', 'not', 'exists', 'only'):
                j += 1
            while ts[j + 1].text == '.':
                j += 2
            cols = out.setdefault(ts[j].low, set())
            if ts[j + 1].text == '(':
                depth, start = 0, True
                for x in ts[j + 2:close(ts, j + 1)]:
                    depth += (x.text == '(') - (x.text == ')')
                    if start and x.kind == 'id' and x.low not in ('constraint', 'check', 'unique', 'primary', 'foreign', 'exclude', 'like'):
                        cols.add(x.low)
                    start = depth == 0 and x.text == ','
            else:
                for k in range(j, next((k for k in range(j, len(ts)) if ts[k].text == ';'), len(ts))):
                    if ts[k].low == 'add' and ts[k + 1].low == 'column':
                        k += 2
                        while ts[k].low in ('if', 'not', 'exists'):
                            k += 1
                        cols.add(ts[k].low)
    return out


def findings(text, cols):
    """(line, body, name, what) of every collision in text"""
    out = []
    for name, params, ts in bodies(text):
        names = variables(ts, params)
        begin = next((i for i, t in enumerate(ts) if t.low == 'begin'), 0)
        for st in split(ts[begin:]):
            tables, aliases = sources(st)
            hits = [(a, 'an alias or table name') for a in aliases if a.low in names]
            hits += [(u, f'a column of {tb}') for tb, a, z in sorted(tables) for u in bare_uses(st, names & cols.get(tb, set()), a, z)]
            out += [(text.count('\n', 0, t.pos) + 1, name, t.low, what) for t, what in hits]
    return out


def migration_columns(repo):
    d = os.path.join(repo, 'supabase', 'migrations')
    return columns(open(os.path.join(d, f), encoding='utf-8').read() for f in sorted(os.listdir(d)) if f.endswith('.sql'))
