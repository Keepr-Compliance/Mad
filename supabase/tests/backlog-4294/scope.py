"""BACKLOG-4294: PL/pgSQL name collisions, read from the text. Imported by gen.py (part of `check`).

A variable or parameter that is also a table alias (`w record` and `FROM t w`: w.col is read from the variable), or that is also
an unqualified column of a table its statement reads (`k bigint` and `WHERE k = ...`: ambiguous, 42702), fails only when a real
PostgreSQL runs the body. Every DO block and every LANGUAGE plpgsql body is read, also those nested in the quoted statements of a
call file; a body nested in another is judged on its own, with its own names. It reads text, not a parse: table columns come from
the migrations' CREATE TABLE and ADD COLUMN and from the file's own CREATE TEMP TABLE.
"""
import os
import re

TAG = re.compile(r'\$(?:[A-Za-z_]\w*)?\$')
WORD = r'[a-z_]\w*'
NOT_ALIAS = {'where', 'on', 'set', 'using', 'join', 'left', 'right', 'inner', 'cross', 'full', 'order', 'group', 'limit', 'for', 'loop', 'then', 'values',
             'returning', 'union', 'select', 'as', 'with', 'having', 'default', 'is', 'and', 'or', 'into', 'do'}


def spans(text):
    """the outermost dollar-quoted spans: (start of the tag, start of the content, end of the content, end of the closing tag)"""
    i = 0
    while True:
        m = TAG.search(text, i)
        if not m:
            return
        j = text.find(m.group(0), m.end())
        if j < 0:
            return
        yield m.start(), m.end(), j, j + len(m.group(0))
        i = j + len(m.group(0))


def blank(text):
    """comments and string literals blanked, lengths and lines kept"""
    keep = lambda m: re.sub(r'[^\n]', ' ', m.group(0))
    return re.sub(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", keep, text, flags=re.S)


def bodies(text, line=1):
    """(name, line, header, own text) of every PL/pgSQL body at any depth"""
    last = 0
    for a, b, c, d in spans(text):
        head, inner, at = text[last:a], text[b:c], line + text.count('\n', 0, b)
        fn = [m for m in re.finditer(r'(?i)\bCREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+([\w.]+)\s*\(', head)]
        is_do = re.search(r'(?i)\bDO\s+$', head)
        lang = fn and re.search(r'(?i)\bLANGUAGE\s+(\w+)[^;]*\bAS\s+$', head[fn[-1].start():])
        if is_do or lang and lang.group(1).lower() == 'plpgsql':
            own = inner
            for x, _, _, y in reversed(list(spans(inner))):
                own = own[:x] + re.sub(r'[^\n]', ' ', own[x:y]) + own[y:]
            yield ('DO ' + text[a:b] if is_do else fn[-1].group(1)), at, '' if is_do else head[fn[-1].start():], blank(own)
        yield from bodies(inner, at)
        last = d


def names_of(header, own):
    """parameters and declared variables"""
    out = set()
    m = re.match(r'(?is)CREATE.*?FUNCTION\s+[\w.]+\s*\((.*?)\)\s*RETURNS', header)
    for p in re.split(r',(?![^()]*\))', m.group(1)) if m else []:
        w = p.split()
        if w:
            out.add((w[1] if w[0].upper() in ('IN', 'OUT', 'INOUT', 'VARIADIC') else w[0]).lower())
    for dec in re.finditer(r'(?is)\bDECLARE\b(.*?)\bBEGIN\b', own):
        for one in dec.group(1).split(';'):
            w = re.match(r'(?i)\s*(' + WORD + r')\s+\S', one)
            if w:
                out.add(w.group(1).lower())
    return out


def columns(sql, cols=None):
    """table -> column names, from CREATE [TEMP] TABLE and ADD COLUMN"""
    cols = {} if cols is None else cols
    sql = blank(sql)
    for m in re.finditer(r'(?i)\bCREATE\s+(?:TEMP\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:\w+\.)?(\w+)\s*\(', sql):
        depth, i = 1, m.end()
        while depth and i < len(sql):
            depth += {'(': 1, ')': -1}.get(sql[i], 0)
            i += 1
        for part in re.split(r',(?![^(]*\))', sql[m.end():i - 1]):
            w = re.match(r'\s*(\w+)\s+\w', part)
            if w and w.group(1).upper() not in ('CONSTRAINT', 'PRIMARY', 'UNIQUE', 'FOREIGN', 'CHECK', 'EXCLUDE', 'LIKE'):
                cols.setdefault(m.group(1).lower(), set()).add(w.group(1).lower())
    for m in re.finditer(r'(?is)\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:\w+\.)?(\w+)\s+(ADD\s+COLUMN[^;]*)', sql):
        for c in re.findall(r'(?i)ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)', m.group(2)):
            cols.setdefault(m.group(1).lower(), set()).add(c.lower())
    return cols


def migration_columns(folder):
    cols = {}
    for f in sorted(os.listdir(folder)):
        if f.endswith('.sql'):
            columns(open(os.path.join(folder, f), encoding='utf-8').read(), cols)
    return cols


def problems(path, text, base):
    """(problems, number of bodies read)"""
    cols, out, n = {**base}, [], 0
    for t, c in columns(''.join(l + '\n' for l in text.split('\n') if re.match(r'CREATE TEMP TABLE', l))).items():
        cols[t] = c
    for name, line, header, own in bodies(text):
        n += 1
        mine, at = names_of(header, own), lambda i: line + own.count('\n', 0, i)
        for m in re.finditer(r'(?i)\b(?:FROM|JOIN|USING|UPDATE|INTO)\s+(?:ONLY\s+)?[a-z_][\w.]*(?:\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\))?\s+(?:WITH\s+ORDINALITY\s+)?(?:AS\s+)?(' + WORD + r')\b', own):
            if m.group(1).lower() in mine - NOT_ALIAS:
                out.append(f'{path}:{at(m.start(1))}: {name}: {m.group(1)} is a variable and a table alias')
        for m in re.finditer(r'\)\s+(?:AS\s+)?(' + WORD + r')\s*\(', own):
            if m.group(1).lower() in mine:
                out.append(f'{path}:{at(m.start(1))}: {name}: {m.group(1)} is a variable and the alias of a column list')
        pos = 0
        for st in own.split(';'):
            tabs = {t.lower() for t in re.findall(r'(?i)\b(?:FROM|JOIN|UPDATE|USING)\s+(?:ONLY\s+)?(?:\w+\.)?(\w+)', st)}
            seen = set().union(*(cols.get(t, set()) for t in tabs)) if tabs else set()
            for v in sorted(mine & seen):
                # not a read of the bare name: qualified, a field or call of it, or what SELECT ... INTO fills
                fill = [(m.start(), m.end()) for m in re.finditer(r'(?i)\bINTO\s+(?:STRICT\s+)?' + WORD + r'(?:\s*,\s*' + WORD + r')*', st)]
                for m in re.finditer(r'(?i)(?<![\w.])' + v + r'(?![\w.(])', st):
                    if not any(a <= m.start() < b for a, b in fill) and not re.match(r'\s*:=', st[m.end():]) and not re.search(r'(?i)\bFOR(?:EACH)?\s+$', st[:m.start()]):
                        out.append(f'{path}:{at(pos + m.start())}: {name}: {v} is a variable and an unqualified column of {", ".join(sorted(t for t in tabs if v in cols.get(t, ())))}')
            pos += len(st) + 1
    return out, n
