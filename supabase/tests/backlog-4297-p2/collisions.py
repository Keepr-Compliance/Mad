"""BACKLOG-4297 phase 2: names PL/pgSQL would mix up, found in the text. SQLite and model.py cannot see this class.

For every DO block and function body in a file, nested ones ($m$ statements, $fn$ bodies) included, the declared variables, FOR loop
variables and parameters are compared with (1) every table alias of that body: v.col would then read the variable ("record v is not assigned
yet"); (2) every column of a table, or of an alias's column list, in the same statement, where the name stands unqualified ("column reference
is ambiguous"; in a LANGUAGE sql body the column silently wins). Read from text: columns come from the CREATE TABLE and ADD COLUMN lines
of the migrations and of the file itself."""
import os
import re

import migration as M

WORD = re.compile(r'[A-Za-z_]\w*')
NOT_ALIAS = set('where on join left right inner outer full cross natural group order limit offset union except intersect having set values returning using for window as loop '
                'select into then end and or is not tablesample when do'.split())
_COLS = {}
KEEP = {   # collision found by rule 2 that is right as it is: (function, name) -> why
    ('tool', 'k'): 'the counters table has no k and the inner SELECT on t_fx reads v only; ran on PostgreSQL with phase 1',
    ('put', 'v'): 'VALUES sees the parameter, RETURNING the column; ran with phase 1', ('put', 'k'): 'VALUES and the conflict target; ran with phase 1',
    ('put_tx', 'v'): 'as put', ('put_tx', 'k'): 'as put',
}


def blank(t, strings=True):
    """comments, and string contents, replaced by spaces of the same length"""
    pat = r"--[^\n]*|/\*.*?\*/" + (r"|'(?:[^']|'')*'" if strings else '')
    return re.sub(pat, lambda m: re.sub(r'[^\n]', ' ', m.group(0)) if m.group(0)[0] != "'" else "'" + re.sub(r'[^\n]', ' ', m.group(0)[1:-1]) + "'", t, flags=re.S)


def close(t, i):
    d = 0
    for j in range(i, len(t)):
        d += (t[j] == '(') - (t[j] == ')')
        if d == 0:
            return j
    raise SystemExit('collisions: a parenthesis never closes')


def commas(t):
    out, d, a = [], 0, 0
    for i, ch in enumerate(t):
        d += (ch in '([') - (ch in ')]')
        if ch == ',' and d == 0:
            out.append(t[a:i])
            a = i + 1
    return out + [t[a:]]


def _read_columns(text, into):
    t = blank(text)
    for m in re.finditer(r'(?i)CREATE\s+(?:TEMP\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:\w+\.)?"?(\w+)"?\s*\(', t):
        for part in commas(t[m.end():close(t, m.end() - 1)]):
            w = WORD.search(part)
            if w and w.group(0).upper() not in ('CONSTRAINT', 'PRIMARY', 'UNIQUE', 'CHECK', 'FOREIGN', 'EXCLUDE', 'LIKE'):
                into.setdefault(m.group(1), set()).add(w.group(0))
    for m in re.finditer(r'(?i)ALTER\s+TABLE\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?(?:\w+\.)?"?(\w+)"?([^;]*);', t):
        for c in re.findall(r'(?i)ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?"?(\w+)', m.group(2)):
            into.setdefault(m.group(1), set()).add(c)


def columns():
    if not _COLS:
        for f in sorted(os.listdir(M.MIGDIR)):
            if f.endswith('.sql'):
                _read_columns(open(os.path.join(M.MIGDIR, f), encoding='utf-8').read(), _COLS)
    return _COLS


def bodies(text, at=''):
    """(name, header, body) of every DO block and function, nested ones included"""
    i = 0
    t = blank(text, False)
    while True:
        m = re.compile(r'\$\w*\$').search(t, i)
        if not m:
            return
        j = t.find(m.group(0), m.end())
        if j < 0:
            raise SystemExit(f'collisions: {m.group(0)} never closes')
        inner, head = t[m.end():j], t[max(0, m.start() - 1500):m.start()]
        fn = list(re.finditer(r'(?i)CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:\w+\.)?(\w+)\s*\(', head))
        if re.search(r'(?i)\bDO\s*$', head):
            yield m.group(0), '', inner
        elif fn and re.search(r'(?i)\bAS\s*$', head):
            yield fn[-1].group(1), head[fn[-1].end() - 1:], inner
        yield from bodies(inner)
        i = j + len(m.group(0))


def names_of(header, body):
    """parameters, declared variables (records apart), FOR variables"""
    names = {}
    if header:
        for p in commas(header[1:close(header, 0)]):
            w = [x for x in WORD.findall(p) if x.upper() not in ('IN', 'OUT', 'INOUT', 'VARIADIC')]
            if len(w) > 1:
                names[w[0].lower()] = 'parameter'
    d = re.match(r'(?is)\s*DECLARE\b(.*?)\bBEGIN\b', body)
    if d:
        for part in d.group(1).split(';'):
            w = WORD.search(part)
            if w:
                names[w.group(0).lower()] = 'variable'
    for v in re.findall(r'(?i)\bFOR(?:EACH)?\s+(\w+)\s+(?:IN|SLICE)\b', body):
        names.setdefault(v.lower(), 'loop variable')
    return names


def from_items(t):
    """(table or None, alias or None, column list) of every FROM / JOIN / UPDATE / DELETE FROM / USING item"""
    for m in re.finditer(r'(?i)\b(FROM|JOIN|UPDATE|USING|INSERT\s+INTO)\b', t):
        if m.group(1).upper() == 'UPDATE' and re.search(r'(?i)\b(FOR|DO)\s*$', t[:m.start()]) or re.search(r'(?i)\bDISTINCT\s*$|\bRAISE\b[^;]*$', t[:m.start()]):
            continue
        i = m.end()
        while True:
            i += re.match(r'(?i)(\s|\bONLY\b|\bLATERAL\b)*', t[i:]).end()
            table = None
            if t[i:i + 1] == '(':
                i = close(t, i) + 1
            else:
                w = re.match(r'[\w".]+', t[i:])
                if not w:
                    break
                i += w.end()
                table = w.group(0).split('.')[-1]
                if re.match(r'\s*\(', t[i:]):      # a function call, or INSERT's column list
                    i = close(t, t.index('(', i)) + 1
                    table = table if m.group(1)[0] in 'Ii' else None
            a = re.match(r'(?i)\s*(?:AS\s+)?([A-Za-z_]\w*)', t[i:])
            alias, cols = None, []
            if a and a.group(1).lower() not in NOT_ALIAS:
                alias = a.group(1).lower()
                i += a.end()
                c = re.match(r'\s*\(', t[i:])
                if c:
                    e = close(t, i + c.end() - 1)
                    cols = [x.lower() for x in WORD.findall(t[i + c.end():e])]
                    i = e + 1
            yield table, alias, cols
            c = re.match(r'\s*,', t[i:])
            if not c or m.group(1)[0] in 'UuIi':
                break
            i += c.end()


def formats(path, text):
    """format('...', args): as many arguments as placeholders"""
    out = []
    for name, _, raw in bodies(text):
        body = re.sub(r'(?s)(\$\w*\$).*?\1', "''", raw)
        code = blank(body)
        for m in re.finditer(r'\bformat\(', code):
            e = close(code, m.end() - 1)
            args = commas(code[m.end():e])
            lit = body[m.end():m.end() + len(args[0])].strip()
            if lit.startswith("'") and len(re.findall(r'%[LsI]', lit.replace('%%', ''))) != len(args) - 1:
                out.append(f'{path}: {name}: format() has {len(args) - 1} argument(s) for {lit[:90]}')
    return out


def scan(path, text, keep=KEEP, missing=None):
    out = []
    local = dict(columns())
    _read_columns(text, local)
    for name, header, raw in bodies(text):
        body = re.sub(r'(?s)(\$\w*\$).*?\1', "''", raw)
        code = blank(body)
        names = names_of(header, code)
        start = re.match(r'(?is)\s*DECLARE\b.*?\bBEGIN\b', code)
        code = code[start.end():] if start else code
        for stmt in code.split(';'):
            items = list(from_items(stmt))
            for table, alias, cols in items:
                if alias in names:
                    out.append(f'{path}: {name}: {names[alias]} {alias} is also a table alias: {" ".join(stmt.split())[:110]}')
                if table and missing is not None and table not in local and not table.startswith(('pg_', '_rollback')):
                    missing.add(table)
            columns_here = {c for _, _, cols in items for c in cols} | {c.lower() for tab, _, _ in items for c in local.get(tab, ())}
            bare = re.sub(r'(?i)\bINSERT\s+INTO\s+[\w.]+(\s+AS\s+\w+)?\s*\([^)]*\)', ' ', stmt)
            for n in sorted(set(names) & columns_here):
                if (name, n) not in keep and re.search(r'(?i)(?<![\w.:])' + n + r'(?![\w(.]|\s*:?=(?!=)\s*(?:excluded))', bare):
                    out.append(f'{path}: {name}: {names[n]} {n} is also a column in: {" ".join(stmt.split())[:110]}')
    return sorted(set(out))
