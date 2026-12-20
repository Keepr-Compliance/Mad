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

What it cannot see: a column reached through an alias it cannot type (a CTE or subquery output name that is not one
of the catalog column names below), a value carried in a variable, SQL assembled at run time from literals (literals
are blanked), and any catalog column not listed. The column lists come from the PostgreSQL catalog documentation, not
from a database. A listed name used for a user table column (e.g. a table with its own `relname`) is reported too
(fail-safe).

Stop that made this a shared gate: on 2026-12-20 the X3 migration's pre-check `... || p.provolatile || ...` raised
42725 "operator is not unique: text || "char"" on the test database; every offline check had passed it.
"""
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
    import bisect
    starts = [0] + [m.end() for m in re.finditer('\n', sql)]
    lines = sql.split('\n')
    out = []
    for h in hits:
        ln = bisect.bisect_right(starts, h[0])
        out.append((ln,) + tuple(h[1:]) + (lines[ln - 1].strip()[:160],))
    return out


def findings(sql):
    return _with_lines(sql, _hits(sql))


def _hits(sql):
    t = blank(sql)
    out = []
    for m in re.finditer(r'(?<![A-Za-z0-9_$])(?:[A-Za-z_][A-Za-z0-9_]*\.)?(' + '|'.join(COLS) + r')(?![A-Za-z0-9_])', t):
        col = m.group(1)
        after = t[m.end():m.end() + 200]
        if re.match(r'\s*::', after):
            continue  # explicit cast
        k0 = m.start() - 1
        while k0 >= 0 and t[k0] in ' \t\r\n':
            k0 -= 1
        why = None
        if (k0 >= 1 and t[k0 - 1:k0 + 1] == '||') or re.match(r'\s*\|\|', after):
            why = 'operand of ||'
        else:
            fn = enclosing_call(t, m.start())
            # a direct argument: the text between the argument's start and the column is only whitespace/commas
            if fn in CONCAT_FNS:
                k = m.start() - 1
                while k >= 0 and t[k] in ' \t\n':
                    k -= 1
                if k >= 0 and t[k] in '(,':
                    why = f'direct argument of {fn}()'
        if why:
            out.append((m.start(), col, COLS[col][1], why))
    return out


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
             ('a concatenation only in a string literal', "SELECT 'x || p.provolatile';\n", False)]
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
