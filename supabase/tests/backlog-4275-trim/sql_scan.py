"""BACKLOG-4275: a static scan for faults only PostgreSQL would otherwise show, over every DO block and plpgsql function body
of a generated file, stored statement lists and mutants included. Added after the first real send of s0 stopped in the
fixture: the loop variable w was also the alias of a table, and PL/pgSQL reads w.col as the variable.

For each body, with its parameters and declared variables (nested dollar-quoted texts are bodies of their own; string
literals and comments are left out):
  alias     a variable is also a table alias, a CTE name or the alias of a subquery or function in FROM
  column    a variable stands unqualified in a statement that reads or writes a table (or a VALUES list with column names,
            or a subquery with that output name) that has a column of that name: "column reference is ambiguous" at run time
  record    a record variable is read before anything assigns it
  into      SELECT ... INTO a, b with another number of expressions than targets
  format    format() with another number of arguments than %L / %I / %s
A heuristic, not a parser: it knows the tables the migrations create, and those of the call itself."""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
MIGDIR = os.path.join(HERE, '..', '..', 'migrations')
TOK = re.compile(r"\s+|--[^\n]*|/\*.*?\*/|(?P<q>E?'(?:[^']|'')*')|(?P<d>\$(\w*)\$.*?\$\3\$)|(?P<w>[A-Za-z_]\w*|\"[^\"]+\")|(?P<n>\d+(?:\.\d+)?)|(?P<o>::|:=|->>|->|#>>|\|\||<=|>=|<>|\.\.|.)", re.S)
KEY = set('''select from where join left right inner outer cross full on using group order by having limit offset union all except intersect
 window for update of skip locked nowait into values set returning as and or not is null true false then else elsif end if loop when case in exists
 distinct with ordinality lateral only conflict do nothing begin declare exception return returns raise perform execute continue exit while foreach
 array strict language get diagnostics delete insert between like filter over partition rows immediate key no share'''.split())
# tables no migration of this repository creates
OUTSIDE = {'supabase_migrations.schema_migrations': 'version statements name', 'storage.objects': 'id bucket_id name owner created_at updated_at last_accessed_at metadata version owner_id',
           'storage.buckets': 'id name owner created_at updated_at public', 'auth.users': 'id email aud role instance_id raw_app_meta_data raw_user_meta_data created_at updated_at phone'}


def tokens(text):
    out = []
    for m in TOK.finditer(text):
        k = m.lastgroup if m.lastgroup in ('q', 'd', 'w', 'n', 'o') else next((g for g in ('q', 'd', 'w', 'n', 'o') if m.group(g)), None)
        if k:
            out.append((k, m.group(k), m.start()))
    return out


def table_columns():
    """table -> column names, from every CREATE TABLE and ADD COLUMN of the migrations (a dropped column stays: harmless)"""
    cols = {t: set(c.split()) for t, c in OUTSIDE.items()}
    for f in sorted(os.listdir(MIGDIR)):
        if f.endswith('.sql'):
            add_tables(open(os.path.join(MIGDIR, f), encoding='utf-8').read(), cols)
    return cols


def add_tables(text, cols):
    text = re.sub(r'--[^\n]*', '', text)
    for m in re.finditer(r'CREATE\s+(?:TEMP\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.]+)\s*\(', text, re.I):
        i, d = m.end(), 1
        while d and i < len(text):
            d += {'(': 1, ')': -1}.get(text[i], 0)
            i += 1
        name = m.group(1).lower()
        name = name if '.' in name else ('pg_temp.' if 'TEMP' in m.group(0).upper() else 'public.') + name
        for part in split_commas(tokens(text[m.end():i - 1])):
            if part and part[0][0] == 'w' and part[0][1].lower() not in ('constraint', 'primary', 'unique', 'check', 'foreign', 'exclude', 'like'):
                cols.setdefault(name, set()).add(part[0][1].strip('"').lower())
    for m in re.finditer(r'ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?([\w.]+)([^;]*);', text, re.I):
        name = m.group(1).lower()
        for c in re.finditer(r'ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?"?(\w+)', m.group(2), re.I):
            cols.setdefault(name if '.' in name else 'public.' + name, set()).add(c.group(1).lower())


def split_commas(ts):
    out, d = [[]], 0
    for t in ts:
        if t[0] == 'o' and t[1] in '([':
            d += 1
        elif t[0] == 'o' and t[1] in ')]':
            d -= 1
        if t[1] == ',' and d == 0:
            out.append([])
        else:
            out[-1].append(t)
    return out


def bodies(text, base=0, out=None):
    """[(header, body, offset)] of every plpgsql body at any depth: DO blocks and CREATE FUNCTION ... LANGUAGE plpgsql"""
    out = [] if out is None else out
    ts = tokens(text)
    for i, (k, v, at) in enumerate(ts):
        if k != 'd':
            continue
        n = v.index('$', 1) + 1
        j = i
        while j and not (ts[j - 1][0] == 'o' and ts[j - 1][1] == ';'):
            j -= 1
        head = ts[j:i]
        words = [x[1].lower() for x in head if x[0] == 'w']
        inner = v[n:-n]
        after = [x[1].lower() for x in ts[i + 1:i + 6]]
        if words[:1] == ['do'] or ('function' in words[:4] and words[:1] == ['create'] and 'plpgsql' in words + after):
            out.append((head, inner, base + at + n))
        bodies(inner, base + at + n, out)
    return out


def close(ts, i):
    d = 0
    while i < len(ts):
        d += {'(': 1, ')': -1}.get(ts[i][1], 0) if ts[i][0] == 'o' else 0
        if d == 0:
            return i
        i += 1
    return len(ts) - 1


low = lambda t: t[1].strip('"').lower() if t[0] == 'w' else t[1]


def variables(head, ts):
    """name -> type words, of the parameters and of every DECLARE section"""
    out = {}
    if [low(t) for t in head[:1]] == ['create']:
        i = next(k for k, t in enumerate(head) if t[1] == '(')
        for part in split_commas(head[i + 1:close(head, i)]):
            if part:
                out[low(part[0])] = [low(t) for t in part[1:]]
    i = 0
    while i < len(ts):
        if low(ts[i]) == 'declare':
            i += 1
            while i < len(ts) and low(ts[i]) != 'begin':
                j = i
                while ts[j][1] != ';':
                    j += 1
                out[low(ts[i])] = [low(t) for t in ts[i + 1:j]]
                i = j + 1
        i += 1
    return out


def from_items(ts, i):
    """the items of a FROM / JOIN / UPDATE / INSERT INTO / USING list starting at ts[i]: (table or None, alias or None, column names)"""
    out = []
    while i < len(ts):
        while i < len(ts) and low(ts[i]) in ('only', 'lateral'):
            i += 1
        if i >= len(ts):
            break
        name, inner = None, None
        if ts[i][1] == '(':
            inner = i
            i = close(ts, i) + 1
        elif ts[i][0] == 'w' and low(ts[i]) not in KEY:
            name = low(ts[i])
            i += 1
            while i + 1 < len(ts) and ts[i][1] == '.' and ts[i + 1][0] == 'w':
                name += '.' + low(ts[i + 1])
                i += 2
            if i < len(ts) and ts[i][1] == '(':
                i = close(ts, i) + 1
        else:
            break
        if [low(t) for t in ts[i:i + 2]] == ['with', 'ordinality']:
            i += 2
        if i < len(ts) and low(ts[i]) == 'as':
            i += 1
        alias, cols = None, []
        if i < len(ts) and ts[i][0] == 'w' and low(ts[i]) not in KEY:
            alias = low(ts[i])
            i += 1
            if i < len(ts) and ts[i][1] == '(':
                j = close(ts, i)
                cols = [low(p[0]) for p in split_commas(ts[i + 1:j]) if p]
                i = j + 1
        out.append((name, alias, cols))
        if i < len(ts) and ts[i][1] == ',':
            i += 1
            continue
        break
    return out


def problems(text, columns):
    """[(line, rule, message)]"""
    cols = {k: set(v) for k, v in columns.items()}
    add_tables(text, cols)
    out, line = [], lambda at: text.count('\n', 0, at) + 1
    for head, body, off in bodies(text):
        ts = tokens(body)
        var = variables(head, ts)
        say = lambda t, rule, msg: out.append((line(off + t[2]), rule, msg))
        start = next((i for i, t in enumerate(ts) if low(t) == 'begin'), 0)
        code = ts[start:]
        # statements, for the column rule; a FOR ... LOOP head, an IF ... THEN are statements of their own
        st, stmts = [], []
        for t in code:
            st.append(t)
            if t[1] == ';' or low(t) in ('loop', 'begin') or (low(t) == 'then' and not any(low(x) == 'case' for x in st)):
                stmts.append(st)
                st = []
        for st in stmts + [st]:
            here, targets = set(), set()
            for i, t in enumerate(st):
                w, prev = low(t), low(st[i - 1]) if i else ''
                if t[0] == 'w' and (w in ('join', 'using') or (w == 'from' and prev != 'distinct') or (w == 'update' and prev not in ('for', 'do', 'key'))
                                    or (w == 'into' and prev == 'insert')):
                    for name, alias, names in from_items(st, i + 1):
                        here |= cols.get(name or '', set()) | set(names)
                        if alias in var:
                            say(t, 'alias', f'{alias} is a variable of this body and an alias of {name or "a subquery"}')
                if t[0] == 'w' and w in var and i + 2 < len(st) and low(st[i + 1]) == 'as' and st[i + 2][1] == '(' and (prev in ('with', 'recursive') or prev == ','):
                    say(t, 'alias', f'{w} is a variable of this body and a CTE name')
                if w == 'as' and i + 1 < len(st) and st[i + 1][0] == 'w' and any(low(x) == 'from' for x in st):
                    here.add(low(st[i + 1]))   # an output column of a subquery or CTE
                # names that are never read as variables: INSERT INTO t (cols), SET col =
                if w == 'insert':
                    k = next((k for k in range(i, len(st)) if st[k][1] == '(' or low(st[k]) in ('select', 'values')), len(st))
                    if k < len(st) and st[k][1] == '(':
                        targets |= set(range(k, close(st, k)))
                if t[1] == '=' and i > 1 and (low(st[i - 2]) == 'set' or st[i - 2][1] == ','):
                    targets.add(i - 1)
            if here:
                for i, t in enumerate(st):
                    if t[0] == 'w' and low(t) in var and low(t) in here and i not in targets and (not i or st[i - 1][1] not in ('.', '::')) \
                            and not (i + 1 < len(st) and st[i + 1][1] in ('.', ':=', '(')) and not (i and low(st[i - 1]) in ('as', 'into')):
                        say(t, 'column', f'{low(t)} is a variable of this body and a column of a table in this statement')
            for i, t in enumerate(st):
                if low(t) == 'into' and i and low(st[i - 1]) != 'insert':
                    d, k = 0, i - 1
                    while k >= 0:
                        d += {')': 1, '(': -1}.get(st[k][1], 0)
                        if d == 0 and low(st[k]) == 'select':
                            break
                        k -= 1
                    if k < 0:
                        continue
                    e, d = k + 1, 0
                    while e < i and not (d == 0 and low(st[e]) == 'from'):
                        d += {'(': 1, ')': -1}.get(st[e][1], 0)
                        e += 1
                    j = i + 1
                    while j < len(st) and st[j][1] != ';' and not (st[j][0] == 'w' and low(st[j]) in KEY):
                        j += 1
                    want, got = split_commas(st[i + 1:j]), split_commas(st[k + 1:e])
                    rec = len(want) == 1 and want[0] and set(var.get(low(want[0][0]), [])) & {'record', '%'}
                    if not rec and len(got) != len(want) and not any(p and p[-1][1] == '*' for p in got):
                        say(t, 'into', f'{len(got)} expressions into {len(want)} targets')
        for i, t in enumerate(code):
            if low(t) == 'format' and i + 2 < len(code) and code[i + 1][1] == '(' and code[i + 2][0] == 'q' and (not i or code[i - 1][1] != '.'):
                args = split_commas(code[i + 2:close(code, i + 1)])
                n = len(re.findall(r'%[-\d$]*[LIs]', args[0][0][1].replace('%%', '')))
                if len(args[0]) == 1 and n != len(args) - 1:
                    say(t, 'format', f'{n} places, {len(args) - 1} arguments')
        for v, typ in var.items():
            if typ[:1] == ['record']:
                use = [i for i, t in enumerate(code) if low(t) == v and (not i or code[i - 1][1] != '.')]
                if use:
                    i = use[0]
                    if not (low(code[i - 1]) in ('for', 'into') or code[i + 1][1] == ':='):
                        say(code[i], 'record', f'the record {v} is read before it is assigned')
    return sorted(set(out))


if __name__ == '__main__':
    import sys
    c = table_columns()
    n = 0
    for p in sys.argv[1:]:
        for ln, rule, msg in problems(open(p, encoding='utf-8').read(), c):
            print(f'{os.path.basename(p)}:{ln} {rule}: {msg}')
            n += 1
    print(f'{len(sys.argv) - 1} files, {n} problems')
    sys.exit(1 if n else 0)
