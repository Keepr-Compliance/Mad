#!/usr/bin/env python3
"""BACKLOG-4263 cast check: a pg_catalog column whose type is not text, used as an operand of `||` or as a direct
argument of a concatenating function (concat, concat_ws, string_agg, format) without an explicit cast, is a finding.

PostgreSQL resolves `text || "char"` (and `|| boolean`, `|| oid`, `|| name`, `|| aclitem[]`) only when the database
plans the statement, so a parser cannot see the error; this check sees the part of that class the text shows. It reads
the SQL with comments and single-quoted literals blanked (dollar-quoted bodies are read: function bodies live there).

`python3 casts.py <file>...`  prints findings; exit 1 when there is one.
`python3 casts.py check`      the shared gate (BACKLOG-4271 X3, 2026-12-20): every migration from SCOPE_FROM on and every
                              .sql under supabase/tests; a finding outside ALLOW fails (exit 1). Prints the file count.
`python3 casts.py selftest [--control-green-ok]`   planted lines must be found or not found as stated (with the
                              control flag one case expects the wrong verdict: exit 1).

Also a finding: a value cast to a reg* type (regclass, regprocedure, regrole, ...) or pg_get_userbyid(...) (type name)
used as an operand of `||` without a further cast.

Common-type rule (BACKLOG-4271 review, measured on the test database 2026-12-20: 42804 / 42725). A "char" catalog
column that must share one type with other values fails when another of them is text (or any type other than "char"):
  - a direct element of ARRAY[...];
  - a direct argument of coalesce / greatest / least / nullif;
  - a CASE result (the value after THEN or ELSE);
  - a select-list column of a UNION / INTERSECT / EXCEPT branch (compared with the same position of the other branches).
It is a finding unless every other value there is an untyped literal ('x', which takes the type "char"), NULL, another
uncast "char" column, or a value cast ::"char". Anything it cannot read as one of those is a finding (fail-safe).

Alias rule: a listed column given a name with `AS name` (in a subquery, a CTE or a select list) is followed: `name` and
`x.name` in the SAME statement (the text between two semicolons) are judged as the column itself, by every rule above;
an alias of an alias is followed too.

What it still cannot see: a column renamed without AS (`p.provolatile v`) or through a CTE / alias column list
(`WITH x(v) AS (...)`, `AS x(v)`); an alias used in a different statement (a value SELECTed INTO a variable, then used:
any value carried in a variable); a "char" value that is not a bare column (an expression yielding "char", e.g. a CASE
whose results are all "char", then used with ||); the common-type shapes for boolean / oid / aclitem[] columns (they
fail the same way next to text, but only "char" is judged there); the other places that need one common type and
are not judged: VALUES rows, IN lists, and array or row comparisons; a UNION branch whose select list it cannot split (a
`SELECT *`); SQL assembled at run time from literals (literals are blanked); and any catalog column not listed. The
column lists come from the PostgreSQL catalog documentation, not from a database. A listed name used for a user table
column (e.g. a table with its own `relname`) is reported too (fail-safe). Known false positive, kept fail-safe: a
"char" column passed to format() resolves (format takes "any") but is reported.

Stop that made this a shared gate: on 2026-12-20 the X3 migration's pre-check `... || p.provolatile || ...` raised
42725 "operator is not unique: text || "char"" on the test database; every offline check had passed it.
"""
import bisect
import os
import re
import sys

# pg_catalog columns that are not text (PostgreSQL catalog documentation; types from memory, not queried):
# "char", boolean, oid, name, aclitem[], int2[] ...
NON_TEXT = {
    'pg_proc': {'provolatile': '"char"', 'prosecdef': 'boolean', 'proowner': 'oid', 'proacl': 'aclitem[]', 'prokind': '"char"',
                'proparallel': '"char"', 'proleakproof': 'boolean', 'proisstrict': 'boolean', 'proretset': 'boolean',
                'pronamespace': 'oid', 'prorettype': 'oid', 'proname': 'name', 'proconfig': 'text[]'},
    'pg_class': {'relowner': 'oid', 'relacl': 'aclitem[]', 'relkind': '"char"', 'relpersistence': '"char"',
                 'relrowsecurity': 'boolean', 'relname': 'name', 'relnamespace': 'oid'},
    'pg_constraint': {'contype': '"char"', 'conname': 'name', 'confdeltype': '"char"', 'convalidated': 'boolean',
                      'conrelid': 'oid', 'confrelid': 'oid', 'conkey': 'int2[]'},
    'pg_roles': {'rolsuper': 'boolean', 'rolinherit': 'boolean', 'rolname': 'name'},
    'pg_auth_members': {'inherit_option': 'boolean', 'set_option': 'boolean', 'admin_option': 'boolean',
                        'roleid': 'oid', 'member': 'oid'},
    'pg_namespace': {'nspacl': 'aclitem[]', 'nspname': 'name', 'nspowner': 'oid'},
    'pg_attribute': {'attnum': 'int2', 'attname': 'name', 'attcompression': '"char"', 'attstorage': '"char"'},
    'pg_policy': {'polrelid': 'oid', 'polname': 'name', 'polcmd': '"char"'},
    # BACKLOG-4271 X3: the remaining "char" columns of the catalogs the lane reads, and their name / oid columns
    'pg_trigger': {'tgenabled': '"char"', 'tgname': 'name', 'tgrelid': 'oid', 'tgfoid': 'oid'},
    'pg_type': {'typtype': '"char"', 'typcategory': '"char"', 'typalign': '"char"', 'typstorage': '"char"', 'typname': 'name'},
    'pg_attribute+': {'attidentity': '"char"', 'attgenerated': '"char"', 'attalign': '"char"'},
    'pg_constraint+': {'confupdtype': '"char"', 'confmatchtype': '"char"'},
    'pg_class+': {'relreplident': '"char"'},
    'pg_depend': {'deptype': '"char"'},
    'pg_am': {'amtype': '"char"'},
    'pg_cast': {'castcontext': '"char"', 'castmethod': '"char"'},
    'pg_aggregate': {'aggkind': '"char"'},
    'pg_operator': {'oprkind': '"char"'},
    'pg_default_acl': {'defaclobjtype': '"char"'},
    'pg_event_trigger': {'evtenabled': '"char"'},
    'pg_index': {'indexrelid': 'oid', 'indrelid': 'oid'},
    'pg_database': {'datname': 'name'},
}
COLS = {c: (t, ty) for t, cs in NON_TEXT.items() for c, ty in cs.items()}
CONCAT_FNS = ('concat', 'concat_ws', 'string_agg', 'format')


_BLANK = re.compile(r"--[^\n]*|'(?:[^']|'')*'?")


def blank(sql):
    """Comments and single-quoted literals replaced by spaces (same length, so offsets and line numbers hold). One
    left-to-right regex pass: a '--' inside a literal and a quote inside a comment are read as before."""
    return _BLANK.sub(lambda m: ' ' * len(m.group(0)), sql)


def _depth0(s):
    """s with every parenthesised part removed (the text at the outer level)"""
    out, d = [], 0
    for c in s:
        if c == '(':
            d += 1
        elif c == ')':
            d -= 1
        elif d == 0:
            out.append(c)
    return ''.join(out)


def enclosing_call(t, pos):
    """Name of the function whose argument list directly contains pos (no other parenthesis between), else None."""
    depth = 0
    i = pos - 1
    stop = max(0, pos - 4000)   # a direct argument sits within 4000 characters of its function name
    while i >= stop:
        c = t[i]
        if c == ')':
            depth += 1
        elif c == '(':
            if depth == 0:
                # an aggregate's ORDER BY (string_agg(x, ',' ORDER BY col)) holds sort keys, not arguments
                if re.search(r'(?i)\bORDER\s+BY\b', _depth0(t[i + 1:pos])):
                    return None
                m = re.search(r'([A-Za-z_][A-Za-z0-9_.]*)\s*$', t[max(0, i - 200):i])
                return m.group(1).split('.')[-1].lower() if m else None
            depth -= 1
        elif c == ';' and depth == 0:
            return None
        i -= 1
    return None


def _with_lines(sql, hits):
    """(offset, ...) -> (line, ..., the line's text)"""
    starts = [0] + [m.end() for m in re.finditer('\n', sql)]
    lines = sql.split('\n')
    out = []
    for h in hits:
        ln = bisect.bisect_right(starts, h[0])
        out.append((ln,) + tuple(h[1:]) + (lines[ln - 1].strip()[:160],))
    return out


def findings(sql):
    return _with_lines(sql, _hits(sql))


_WS = ' \t\r\n'
_COL_RE = re.compile(r'(?<![A-Za-z0-9_$])(?:[A-Za-z_][A-Za-z0-9_]*\.)?(' + '|'.join(COLS) + r')(?![A-Za-z0-9_$])')
_ALIAS_DEF = re.compile(r'\s+AS\s+([A-Za-z_][A-Za-z0-9_$]*)(?![A-Za-z0-9_$(])', re.I)
_COMMON_FNS = ('coalesce', 'greatest', 'least', 'nullif')
_KW = re.compile(r'(?i)(?<![A-Za-z0-9_$.])(CASE|WHEN|THEN|ELSE|END)(?![A-Za-z0-9_$])')
_NOT_ALIAS = {'from', 'where', 'and', 'or', 'not', 'on', 'join', 'then', 'else', 'end', 'when', 'is', 'in'}


def _judge(t, raw, s, e, ty, char_names):
    """why the uncast column token t[s:e] is a finding, else None"""
    after = t[e:e + 200]
    k0 = s - 1
    while k0 >= 0 and t[k0] in _WS:
        k0 -= 1
    if (k0 >= 1 and t[k0 - 1:k0 + 1] == '||') or re.match(r'\s*\|\|', after):
        return 'operand of ||'
    fn = enclosing_call(t, s)
    # a direct argument: the text between the argument's start and the column is only whitespace/commas
    if fn in CONCAT_FNS and k0 >= 0 and t[k0] in '(,':
        return f'direct argument of {fn}()'
    if ty == '"char"':
        return _common_type(t, raw, s, e, char_names)
    return None


def _opener(t, s):
    """index of the nearest unclosed ( or [ before s within the statement, else -1"""
    d = 0
    i = s - 1
    stop = max(0, s - 6000)
    while i >= stop:
        c = t[i]
        if c in ')]':
            d += 1
        elif c in '([':
            if d == 0:
                return i
            d -= 1
        elif c == ';' and d == 0:
            return -1
        i -= 1
    return -1


def _closer(t, i):
    """index of the ) or ] that closes the opener t[i] (or of the statement's end)"""
    d = 0
    for j in range(i, len(t)):
        c = t[j]
        if c in '([':
            d += 1
        elif c in ')]':
            d -= 1
            if d == 0:
                return j
        elif c == ';' and d <= 1:
            return j
    return len(t)


def _depth0_marks(t, a, b):
    """a bytearray over t[a:b]: 1 where the character is at parenthesis / bracket depth 0"""
    out, d = bytearray(b - a), 0
    for j in range(a, b):
        c = t[j]
        if c in ')]':
            d -= 1
        if d == 0 and c not in '([)]':
            out[j - a] = 1
        if c in '([':
            d += 1
    return out


def _split0(t, a, b):
    """[(start, end)] of the parts of t[a:b] split at depth-0 commas"""
    parts, d, st = [], 0, a
    for j in range(a, b):
        c = t[j]
        if c in '([':
            d += 1
        elif c in ')]':
            d -= 1
        elif c == ',' and d == 0:
            parts.append((st, j))
            st = j + 1
    parts.append((st, b))
    return parts


def _sib_ok(raw, a, b, char_names):
    """raw[a:b] is a value a "char" column can share a type with: an untyped literal, NULL, another uncast "char" column,
    or a value cast ::"char". Anything else, including what cannot be read, is not."""
    r = raw[a:b].strip()
    if re.fullmatch(r"(?s)'(?:[^']|'')*'", r) or re.fullmatch(r'(?i)null', r):
        return True
    if re.search(r'(?i)::\s*(?:pg_catalog\.)?"char"\s*$', r):
        return True
    m = re.fullmatch(r'(?:[A-Za-z_][A-Za-z0-9_]*\.)?([A-Za-z_][A-Za-z0-9_$]*)', r)
    return bool(m and m.group(1) in char_names)


def _common_type(t, raw, s, e, char_names):
    k0 = s - 1
    while k0 >= 0 and t[k0] in _WS:
        k0 -= 1
    k1 = e
    while k1 < len(t) and t[k1] in _WS:
        k1 += 1
    # a direct ARRAY[...] element or coalesce / greatest / least / nullif argument
    o = _opener(t, s)
    if o >= 0 and k0 >= 0 and t[k0] in '([,' and k1 < len(t) and t[k1] in ',)]':
        where = None
        if t[o] == '[' and re.search(r'(?i)\bARRAY\s*$', t[max(0, o - 20):o]):
            where = 'ARRAY[]'
        elif t[o] == '(':
            m = re.search(r'([A-Za-z_][A-Za-z0-9_.]*)\s*$', t[max(0, o - 200):o])
            fn = m.group(1).split('.')[-1].lower() if m else None
            where = f'{fn}()' if fn in _COMMON_FNS else None
        if where:
            sibs = [p for p in _split0(t, o + 1, _closer(t, o)) if not (p[0] <= s and e <= p[1])]
            return None if all(_sib_ok(raw, a, b, char_names) for a, b in sibs) else f'element of {where} next to a value that is not "char"'
    # a CASE result: right after THEN or ELSE, right before WHEN / ELSE / END
    if re.search(r'(?i)(?<![A-Za-z0-9_$])(THEN|ELSE)\s*$', t[max(0, s - 40):s]) and \
            re.match(r'(?i)\s*(WHEN|ELSE|END)(?![A-Za-z0-9_$])', t[e:e + 40]):
        res = _case_results(t, s)
        if res is None:
            return 'CASE result (the CASE could not be read)'
        ok = all(_sib_ok(raw, a, b, char_names) for a, b in res if not (a <= s and e <= b))
        return None if ok else 'CASE result next to a value that is not "char"'
    return _union(t, raw, s, e, char_names)


def _region(t, s, e):
    """(lo, hi) of the parenthesised part (or statement) directly holding s"""
    o = _opener(t, s)
    if o >= 0:
        return o + 1, _closer(t, o)
    nx = t.find(';', e)
    return t.rfind(';', 0, s) + 1, (len(t) if nx < 0 else nx)


def _case_results(t, s):
    """[(start, end)] of the THEN / ELSE results of the CASE that has s as a direct result, else None"""
    lo, hi = _region(t, s, s)
    z = _depth0_marks(t, lo, hi)
    toks = [(m.start(), m.end(), m.group(1).upper()) for m in _KW.finditer(t, lo, hi) if z[m.start() - lo]]
    n, start = 0, None
    for p, q, w in reversed([x for x in toks if x[0] < s]):
        if w == 'END':
            n += 1
        elif w == 'CASE':
            if n == 0:
                start = p
                break
            n -= 1
    if start is None:
        return None
    out, n, cur = [], 0, None
    for p, q, w in toks:
        if p <= start:
            continue
        if w == 'CASE':
            n += 1
            continue
        if n > 0:
            if w == 'END':
                n -= 1
            continue
        if w in ('WHEN', 'ELSE', 'END') and cur is not None:
            out.append((cur, p))
            cur = None
        if w in ('THEN', 'ELSE'):
            cur = q
        if w == 'END':
            return out
    return None


_SETOP = re.compile(r'(?i)(?<![A-Za-z0-9_$])(?:UNION|INTERSECT|EXCEPT)(?:\s+(?:ALL|DISTINCT))?(?![A-Za-z0-9_$])')
_SELECT = re.compile(r'(?i)(?<![A-Za-z0-9_$.])SELECT(?:\s+DISTINCT)?(?![A-Za-z0-9_$])')
_LIST_END = re.compile(r'(?i)(?<![A-Za-z0-9_$.])(?:FROM|WHERE|GROUP|ORDER|LIMIT|INTO|HAVING|WINDOW)(?![A-Za-z0-9_$])')


def _union(t, raw, s, e, char_names):
    """a select-list column of a UNION / INTERSECT / EXCEPT branch, judged against the same position of every other branch"""
    lo, hi = _region(t, s, e)
    if not _SETOP.search(t, lo, hi):
        return None
    z = _depth0_marks(t, lo, hi)
    sets = [m for m in _SETOP.finditer(t, lo, hi) if z[m.start() - lo]]
    if not sets:
        return None
    cuts = [lo] + [x for m in sets for x in (m.start(), m.end())] + [hi]
    branches = [(cuts[i], cuts[i + 1]) for i in range(0, len(cuts), 2)]

    def items(a, b):
        sel = [m for m in _SELECT.finditer(t, a, b) if z[m.start() - lo]]
        if not sel:
            return None
        st = sel[0].end()
        fr = [m for m in _LIST_END.finditer(t, st, b) if z[m.start() - lo]]
        en = fr[0].start() if fr else b
        out = []
        for p, q in _split0(t, st, en):
            m = re.search(r'(?is)\s+(?:AS\s+)?[A-Za-z_][A-Za-z0-9_$]*\s*$', t[p:q])
            out.append((p, p + m.start()) if m and t[p:p + m.start()].strip() else (p, q))
        return out
    mine = [br for br in branches if br[0] <= s < br[1]]
    its = items(*mine[0]) if mine else None
    if not its:
        return None
    idx = [i for i, (p, q) in enumerate(its) if p <= s and e <= q and t[p:q].strip() == t[s:e]]
    if not idx:
        return None   # not a bare select-list column of its branch
    for br in branches:
        if br == mine[0]:
            continue
        o = items(*br)
        if o is None or len(o) <= idx[0] or not _sib_ok(raw, *o[idx[0]], char_names):
            return 'UNION column next to a value that is not "char"'
    return None


def _hits(sql):
    t = blank(sql)
    out = []
    char_base = {c for c, (_, ty) in COLS.items() if ty == '"char"'}
    defs = []
    for m in _COL_RE.finditer(t):
        col = m.group(1)
        if _ALIAS_DEF.match(t, m.end()):
            defs.append(m.start())
        if re.match(r'\s*::', t[m.end():m.end() + 200]):
            continue  # explicit cast
        why = _judge(t, sql, m.start(), m.end(), COLS[col][1], char_base)
        if why:
            out.append((m.start(), col, COLS[col][1], why))
    # alias rule: `<listed column> AS name` in a statement; `name` / `x.name` in that statement are judged as the column
    semis = [m.end() for m in re.finditer(';', t)] + [len(t)]
    import bisect
    spans = sorted({bisect.bisect_left(semis, x + 1) for x in defs})
    for si in spans:
        a, b = (semis[si - 1] if si else 0), semis[si]
        alias = {}
        for _ in range(4):   # an alias of an alias, a few levels deep
            rx_def = re.compile(
                r'(?<![A-Za-z0-9_$])(?:[A-Za-z_][A-Za-z0-9_]*\.)?(' + '|'.join(re.escape(x) for x in list(COLS) + list(alias))
                + r')(?![A-Za-z0-9_$])(?i:\s+AS\s+)([A-Za-z_][A-Za-z0-9_$]*)(?![A-Za-z0-9_$(])')
            new = False
            for m in rx_def.finditer(t, a, b):
                src, nm = m.group(1), m.group(2)
                ty, origin = (COLS[src][1], src) if src in COLS else alias[src][:2][::-1]
                if nm not in COLS and nm not in alias and nm.lower() not in _NOT_ALIAS:
                    alias[nm] = (origin, ty, m.start(2))
                    new = True
            if not new:
                break
        if not alias:
            continue
        char_names = char_base | {n for n, (_, ty, _) in alias.items() if ty == '"char"'}
        rx = re.compile(r'(?<![A-Za-z0-9_$])(?:[A-Za-z_][A-Za-z0-9_]*\.)?(' + '|'.join(re.escape(x) for x in alias) + r')(?![A-Za-z0-9_$(])')
        for m in rx.finditer(t, a, b):
            nm = m.group(1)
            origin, ty, defpos = alias[nm]
            if m.start() <= defpos < m.end() or re.match(r'\s*::', t[m.end():m.end() + 200]):
                continue  # the AS name itself, or cast
            why = _judge(t, sql, m.start(), m.end(), ty, char_names)
            if why:
                out.append((m.start(), f'{nm} (alias of {origin})', ty, why))
    return sorted(set(out))

_REG = re.compile(r'::\s*(?:pg_catalog\.)?(reg(?:class|proc|procedure|role|type|namespace|oper|operator|config|dictionary|collation))\b(?!\s*::)')
_USERBYID = re.compile(r'\bpg_get_userbyid\s*\(')


def _close(t, i):
    """index just after the parenthesis that closes the one opened at t[i]"""
    d = 0
    for j in range(i, len(t)):
        if t[j] == '(':
            d += 1
        elif t[j] == ')':
            d -= 1
            if d == 0:
                return j + 1
    return len(t)


def findings_extra(sql):
    """reg* values and pg_get_userbyid() results used as an operand of || without a further cast"""
    t = blank(sql)
    out = []
    for m in _REG.finditer(t):
        if re.match(r'\s*\|\|', t[m.end():m.end() + 200]):
            out.append((m.start(), m.group(1), m.group(1), 'operand of ||'))
    for m in _USERBYID.finditer(t):
        e = _close(t, m.end() - 1)
        if re.match(r'\s*::', t[e:]):
            continue
        if re.match(r'\s*\|\|', t[e:e + 200]) or re.search(r'\|\|\s*(?:pg_catalog\.)?$', t[max(0, m.start() - 200):m.start()]):
            out.append((m.start(), 'pg_get_userbyid()', 'name', 'operand of ||'))
    return _with_lines(sql, out)


def all_findings(sql):
    return sorted(findings(sql) + findings_extra(sql))


HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
SCOPE_FROM = '20261220130000'   # migrations from this version on (earlier ones are applied; their sweeps were by sitting)
# Severity. A "char" operand fails everywhere: "char" has an implicit cast to text but is not in the string category, so
# `text || "char"` has two candidates and Postgres raises 42725 (measured 2026-12-20). name (string category; text is the
# preferred type), boolean, oid, reg* and smallint have one candidate each (no implicit cast to text, so only
# text || anynonarray applies, or textcat for name) and resolve: outside STRICT they are reported as notes, not failures.
# In STRICT files (the migrations from SCOPE_FROM on and the files X3 generates) every finding fails: new code casts.
STRICT_PREFIXES = ('supabase/tests/backlog-4271-sw/harness-x3-', 'supabase/tests/backlog-4271-sw/rollback-20261220130000',
                   'supabase/tests/backlog-4271-sw/apply-20261220130000')
# path (relative to the repo) -> reason. A "char" finding in a listed file is reported, not failed. Every entry is a file
# that was already sent; it is never edited here. Empty: the four backlog-4265 lines first found (d.defaclobjtype in the
# ORDER BY of string_agg) were a false positive of the rule and the rule now reads an aggregate's ORDER BY as sort keys.
ALLOW = {}


def scope_files():
    mig = os.path.join(REPO, 'supabase', 'migrations')
    out = [os.path.join(mig, f) for f in sorted(os.listdir(mig)) if f.endswith('.sql') and f[:14] >= SCOPE_FROM]
    for d, _, fs in sorted(os.walk(os.path.join(REPO, 'supabase', 'tests'))):
        out += [os.path.join(d, f) for f in sorted(fs) if f.endswith('.sql')]
    return out


def check():
    files = scope_files()
    red, allowed, notes = [], [], []
    for f in files:
        rel = os.path.relpath(f, REPO)
        strict = '/migrations/' in f or rel.startswith(STRICT_PREFIXES)
        for line, col, ty, why, text in all_findings(open(f, encoding='utf-8', errors='replace').read()):
            msg = f'CAST {rel}:{line} {col} ({ty}) {why} without an explicit cast: {text}'
            if strict:
                red.append(msg)
            elif ty == '"char"':
                (allowed if rel in ALLOW else red).append(msg)
            else:
                notes.append(msg)
    for x in notes:
        print('note ' + x)
    for x in allowed:
        print('allowed ' + x)
    for x in red:
        print(x)
    print(f'cast check: {len(files)} files scanned ({sum(1 for f in files if "/migrations/" in f)} migrations from {SCOPE_FROM}); '
          f'{len(red)} failing, {len(allowed)} "char" in allow-listed files ({len(ALLOW)} entries), '
          f'{len(notes)} notes (name/boolean/oid/reg* outside the strict files: they resolve)')
    return 1 if red else 0


def selftest(green_ok=False):
    line61 = ("  IF (SELECT md5(p.prosrc) || ':' || p.prosecdef::text || ':' || p.provolatile || ':' || "
              "pg_catalog.pg_get_userbyid(p.proowner)\n")
    cases = [('the X3 pre-check line that stopped the 2026-12-20 sitting', line61, True),
             ('the same line with ::text on every operand', line61.replace('p.provolatile ||', 'p.provolatile::text ||')
              .replace('pg_get_userbyid(p.proowner)', 'pg_get_userbyid(p.proowner)::text').replace('p.prosecdef::text', 'p.prosecdef::text'), False),
             ('a "char" column first, then ||', "SELECT t.tgenabled || 'x' FROM pg_catalog.pg_trigger t;\n", True),
             ('a name column concatenated', "SELECT a.attname || ':' || 1 FROM pg_catalog.pg_attribute a;\n", True),
             ('a name column cast', "SELECT a.attname::text || ':' || o.opt::text FROM x;\n", False),
             ('a reg* value concatenated', "SELECT p.oid::regprocedure || 'x' FROM pg_catalog.pg_proc p;\n", True),
             ('a reg* value cast on to text', "SELECT p.oid::regprocedure::text || 'x' FROM pg_catalog.pg_proc p;\n", False),
             ('a "char" column as a format() argument', "SELECT format('%s', p.provolatile) FROM pg_catalog.pg_proc p;\n", True),
             ('a "char" column compared with a literal', "SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgenabled = 'O';\n", False),
             ('a "char" column in jsonb_build_object', "SELECT jsonb_build_object('v', p.provolatile) FROM pg_catalog.pg_proc p;\n", False),
             ('a concatenation only in a comment', "-- x || p.provolatile\nSELECT 1;\n", False),
             ('a "char" column in an aggregate ORDER BY (the backlog-4265 line)',
              "SELECT string_agg(d.defaclrole::regrole::text, '|' ORDER BY d.defaclnamespace, d.defaclobjtype) FROM pg_catalog.pg_default_acl d;\n", False),
             ('a "char" column as a string_agg argument', "SELECT string_agg(d.defaclobjtype, '|') FROM pg_catalog.pg_default_acl d;\n", True),
             ('a concatenation only in a string literal', "SELECT 'x || p.provolatile';\n", False),
             ('a "char" column fully qualified, then ||', "SELECT pg_catalog.pg_class.relkind || 'x' FROM pg_catalog.pg_class;\n", True),
             ('a "char" column of a quoted alias, then ||', 'SELECT "c".relkind || \'x\' FROM pg_catalog.pg_class "c";\n', True),
             ('a "char" field of a composite, then ||', "SELECT (c).relkind || 'x' FROM t;\n", True),
             # common-type shapes (42804 / 42725 on the test database, 2026-12-20): red on the bad form, green with ::text
             ('(a) a "char" column in ARRAY[] next to text', "SELECT ARRAY['x'::text, p.provolatile] FROM pg_catalog.pg_proc p;\n", True),
             ('(a) the same with ::text', "SELECT ARRAY['x'::text, p.provolatile::text] FROM pg_catalog.pg_proc p;\n", False),
             ('(a) a "char" column in ARRAY[] next to untyped literals only', "SELECT ARRAY['v', p.provolatile, NULL] FROM pg_catalog.pg_proc p;\n", False),
             ('(b) coalesce of a "char" column and text', "SELECT coalesce(p.provolatile, 'x'::text) FROM pg_catalog.pg_proc p;\n", True),
             ('(b) the same with ::text', "SELECT coalesce(p.provolatile::text, 'x'::text) FROM pg_catalog.pg_proc p;\n", False),
             ('(b) coalesce of a "char" column and an untyped literal', "SELECT coalesce(p.provolatile, 'v') FROM pg_catalog.pg_proc p;\n", False),
             ('(b) greatest of a "char" column and text', "SELECT greatest(p.provolatile, v_t) FROM pg_catalog.pg_proc p;\n", True),
             ('(b) greatest with ::text', "SELECT greatest(p.provolatile::text, v_t) FROM pg_catalog.pg_proc p;\n", False),
             ('(b) least of a "char" column and text', "SELECT least(p.provolatile, 'x'::text) FROM pg_catalog.pg_proc p;\n", True),
             ('(b) least with ::text', "SELECT least(p.provolatile::text, v_t) FROM pg_catalog.pg_proc p;\n", False),
             ('(b) nullif of a "char" column and text', "SELECT nullif(c.relkind, 'r'::text) FROM pg_catalog.pg_class c;\n", True),
             ('(b) nullif with ::text', "SELECT nullif(c.relkind::text, 'r'::text) FROM pg_catalog.pg_class c;\n", False),
             ('(b) a CASE branch "char" next to text', "SELECT CASE WHEN p.prosecdef THEN p.provolatile ELSE 'x'::text END FROM pg_catalog.pg_proc p;\n", True),
             ('(b) the CASE with ::text', "SELECT CASE WHEN p.prosecdef THEN p.provolatile::text ELSE 'x'::text END FROM pg_catalog.pg_proc p;\n", False),
             ('(b) a CASE whose results are all "char" or untyped', "SELECT CASE WHEN p.prosecdef THEN p.provolatile WHEN true THEN 'v' ELSE p.prokind END FROM pg_catalog.pg_proc p;\n", False),
             ('(b) a "char" column as the CASE subject, not a result', "SELECT CASE p.provolatile WHEN 'v' THEN 'x'::text ELSE 'y'::text END FROM pg_catalog.pg_proc p;\n", False),
             ('(b) a UNION column "char" next to text', "SELECT p.provolatile, p.oid FROM pg_catalog.pg_proc p UNION ALL SELECT 'x'::text, 0::oid;\n", True),
             ('(b) the UNION with ::text', "SELECT p.provolatile::text, p.oid FROM pg_catalog.pg_proc p UNION ALL SELECT 'x'::text, 0::oid;\n", False),
             ('(b) a UNION column "char" next to an untyped literal', "SELECT p.provolatile AS k FROM pg_catalog.pg_proc p UNION SELECT 'v';\n", False),
             ('(c) a "char" column through a subquery alias, then ||',
              "SELECT x.v || 'a' FROM (SELECT p.provolatile AS v FROM pg_catalog.pg_proc p) x;\n", True),
             ('(c) the same with ::text in the subquery', "SELECT x.v || 'a' FROM (SELECT p.provolatile::text AS v FROM pg_catalog.pg_proc p) x;\n", False),
             ('(c) a "char" column through a CTE alias, then ||',
              "WITH c AS (SELECT p.provolatile AS v FROM pg_catalog.pg_proc p) SELECT 'a' || v FROM c;\n", True),
             ('(c) the CTE alias cast where used', "WITH c AS (SELECT p.provolatile AS v FROM pg_catalog.pg_proc p) SELECT 'a' || v::text FROM c;\n", False),
             ('(c) an alias of an alias, then into coalesce with text',
              "SELECT coalesce(y.w, 'x'::text) FROM (SELECT x.v AS w FROM (SELECT p.provolatile AS v FROM pg_catalog.pg_proc p) x) y;\n", True),
             ('(c) an alias used only in a later statement (not followed)',
              "SELECT p.provolatile AS v FROM pg_catalog.pg_proc p;\nSELECT v || 'a' FROM t;\n", False)]
    if green_ok:
        cases[0] = cases[0][:2] + (False,)
    wrong = 0
    for name, sql, want in cases:
        got = bool(all_findings(sql))
        ok = got == want
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'} {name}: {'found' if got else 'not found'}")
    print('cast selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def main(files):
    bad = 0
    for f in files:
        for line, col, ty, why, text in all_findings(open(f, encoding='utf-8').read()):
            bad += 1
            print(f'CAST {f}:{line} {col} ({ty}) {why} without an explicit cast: {text}')
    print(f'cast check: {len(files)} files, {bad} findings')
    return 1 if bad else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['check']:
        sys.exit(check())
    if a[:1] == ['selftest']:
        sys.exit(selftest('--control-green-ok' in a))
    sys.exit(main(a))
