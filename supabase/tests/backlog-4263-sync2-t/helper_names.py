#!/usr/bin/env python3
"""Shared harness gate (BACKLOG-4276): no statement in a test call names an object before the call has created it.

PostgreSQL resolves the names in a LANGUAGE sql function body when the function is CREATEd (check_function_bodies is
on), and resolves the names in a plain top-level statement when that statement runs. A plpgsql body (a DO block or a
LANGUAGE plpgsql function) is only syntax-checked at CREATE and resolved when it runs. A call that creates its helpers
first and applies a migration later (often inside a subtransaction that undoes itself) therefore stops at the CREATE of
any LANGUAGE sql helper that names something the migration adds: 42P01 / 42703 / 42883, before any check runs.

The rule, for every .sql file under supabase/tests:
  1. the migrations the file applies in-call: those of supabase/migrations whose creating statements (CREATE TABLE /
     VIEW / TYPE / SEQUENCE / FUNCTION / PROCEDURE, ALTER TABLE ... ADD [COLUMN]) appear in the file's text, verbatim up
     to whitespace and comments, as top-level text or inside a quoted string (a statement array stored for EXECUTE);
  2. the WATCHED names: what those migrations add (tables, views, types, sequences, functions, procedures, columns) and
     no earlier migration already created (a CREATE OR REPLACE of an existing function, a column an earlier migration
     added to the same table: these exist before the call and resolve);
  3. the file's top-level statements in order. A name becomes available when a top-level statement creates it: a plain
     statement or a DO block whose own text (dollar-quoted strings inside it removed) creates it. Text stored as data
     and run later by EXECUTE never makes a name available: in the kits that apply migrations in subtransactions that
     undo themselves, those names never exist at top level;
  4. a FINDING is a watched name, not yet available, named by
       - the body of a LANGUAGE sql function (comments, string literals and nested dollar-quoted strings removed), or
       - a plain top-level statement (not DO, not CREATE FUNCTION; comments, literals and dollar-quoted strings
         removed; the names the statement itself creates excluded), or
       - the argument / return types of any CREATE FUNCTION (tables, views and types only).

LIMITS (what it cannot see): it is a text check, not a database. Names are matched as bare identifiers, so a watched
column name used for a column of another table is refused too (fail-safe), and an unqualified name the search_path
resolves elsewhere is not distinguished. Names built at run time (format(), EXECUTE of a string) are never checked: a
plpgsql or dynamic reference is correct by construction here and wrong only at run time. A migration applied by
reading its file at run time, or by text that differs from the committed file beyond whitespace and comments in every
creating statement, is not detected as applied in-call. A DO block that creates a name inside an inner block that it
then rolls back is still counted as creating it. Types, overloads and signatures are not resolved. Only the migrations
the file applies in-call are watched: a name from a LATER migration that the call never applies is not seen, and the
code a DO block runs before the apply (a fixtures block) is not checked (plpgsql). A file with no detected in-call
migration is trivially green; `all` prints how many files have one, and the selftest asserts that each 4276 call is
detected as applying its own migration. A CREATE OR REPLACE of a function a later migration replaces identifies its
migration only together with one of that migration's DO blocks (a later rollback restores the function, never the
checks); a migration that only replaces functions is detected and watches nothing (see _build()).

`python3 helper_names.py all`                          every .sql under supabase/tests; exit 1 on a finding not in ALLOW
`python3 helper_names.py files <path>...`              the same rule on the given files (any path)
`python3 helper_names.py explain <path>...`            per file: migrations applied in-call, every LANGUAGE sql helper,
                                                       its watched names and their verdicts
`python3 helper_names.py selftest [--control-green-ok]`  the rule against its own cases and a planted 4276 mutant
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
TESTS = os.path.join(REPO, 'supabase', 'tests')
MIGS = os.path.join(REPO, 'supabase', 'migrations')
sys.path.insert(0, HERE)
from call_shape import statements  # noqa: E402  (the top-level split, quote, dollar and comment aware)

# Frozen files with a finding the rule cannot avoid, each with its reason. Keep this small; a new entry needs one.
ALLOW = {
    # These calls run where 20261123140000 is applied (header line 3), so 20261118180000 is committed before them. They
    # carry its text and EXECUTE it once, in c_reruns, as a re-run its own pre-check must refuse. The rule cannot tell a
    # refused re-run from an apply, so it reads the call as applying it. Their sql helpers name ai_app_connect_notices,
    # which therefore exists before the call. Frozen kit files.
    'supabase/tests/backlog-4266/harness-4266.sql': 'carries 20261118180000 only for a refused re-run; runs where it is committed',
    'supabase/tests/backlog-4266/harness-4266-fixtures.sql': 'as harness-4266.sql (same helpers, same precondition)',
    'supabase/tests/backlog-4266/harness-4266-structure.sql': 'as harness-4266.sql (same helpers, same precondition)',
}

_IDENT = r'(?:"[^"]+"|[A-Za-z_][\w$]*)'
_QNAME = _IDENT + r'(?:\s*\.\s*' + _IDENT + r')?'
_LEX = re.compile(r"(?s)(--[^\n]*)|(/\*.*?\*/)|((?:[EeBbXxUu]&?)?'(?:[^']|'')*')|(\"(?:[^\"]|\"\")*\")")
_DOLLAR = re.compile(r'\$([A-Za-z_][A-Za-z0-9_]*)?\$')
KINDS_HEADER = ('table', 'view', 'materialized view', 'type')


def _last(q):
    return re.split(r'\s*\.\s*', q.strip())[-1].strip('"').lower()


def strip_code(t, dollar=True):
    """comments to a space, string literals to '' (quoted identifiers kept); with dollar=True every dollar-quoted string
    is removed too (in a plain statement or inside a function body, a dollar-quoted string is data)"""
    out, i, n = [], 0, len(t)
    while i < n:
        m = _DOLLAR.match(t, i) if t[i] == '$' and (i == 0 or not (t[i - 1].isalnum() or t[i - 1] == '_')) else None
        if m:
            j = t.find(m.group(0), m.end())
            j = n if j < 0 else j
            out.append(" '' " if dollar else t[i:j + len(m.group(0))])
            i = j + len(m.group(0))
            continue
        lm = _LEX.match(t, i)
        if lm:
            out.append(lm.group(4) if lm.group(4) else (" '' " if lm.group(3) else ' '))
            i = lm.end()
            continue
        out.append(t[i])
        i += 1
    return ''.join(out)


def created(text, dollar=True):
    """(kind, name, table) of every object a text creates (table is set for a column); comments and literals removed"""
    t = strip_code(text, dollar)
    out = set()
    for m in re.finditer(r'(?is)\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(' + _QNAME + r')\s+(.*?)(?:;|$)', t):
        for c in re.finditer(r'(?is)(?:^|,)\s*ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(' + _IDENT + r')', m.group(2)):
            if c.group(1).lower() not in ('constraint', 'primary', 'unique', 'check', 'foreign', 'exclude'):
                out.add(('column', c.group(1).strip('"').lower(), _last(m.group(1))))
    for m in re.finditer(r'(?is)\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:(?:GLOBAL|LOCAL)\s+)?(?:TEMP(?:ORARY)?\s+|UNLOGGED\s+)?'
                         r'(TABLE|VIEW|MATERIALIZED\s+VIEW|TYPE|SEQUENCE|FUNCTION|PROCEDURE)\s+(?:IF\s+NOT\s+EXISTS\s+)?(' + _QNAME + ')', t):
        kind = re.sub(r'\s+', ' ', m.group(1).lower())
        out.add((kind, _last(m.group(2)), ''))
        if kind == 'table':   # the columns a CREATE TABLE defines
            out |= {('column', c, _last(m.group(2))) for c in _table_cols(t, m.end())}
    return out


_NOT_COL = ('constraint', 'primary', 'unique', 'check', 'foreign', 'exclude', 'like')


def _table_cols(t, i):
    """the column names of the CREATE TABLE column list starting at the first '(' after i (no list: none)"""
    m = re.compile(r'\s*\(').match(t, i)
    if not m:
        return set()
    depth, start, items, j = 0, m.end(), [], m.end() - 1
    while j < len(t):
        c = t[j]
        if c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
            if depth == 0:
                items.append(t[start:j])
                break
        elif c == ',' and depth == 1:
            items.append(t[start:j])
            start = j + 1
        j += 1
    out = set()
    for it in items:
        w = re.match(r'\s*(' + _IDENT + ')', it)
        if w and w.group(1).lower() not in _NOT_COL:
            out.add(w.group(1).strip('"').lower())
    return out


def _norm(t):
    return re.sub(r'\s+', ' ', t).strip()


def _creating(stmt):
    return bool(re.match(r'(?is)\s*(CREATE\s|ALTER\s+TABLE\s)', stmt)) and bool(created(stmt))


_MIGS = None


def migrations():
    """[(version, path, watched names, creating statements normalized)] for every migration, in version order"""
    global _MIGS
    if _MIGS is not None:
        return _MIGS
    files = []
    for f in sorted(os.listdir(MIGS)):
        v = f.split('_', 1)[0]
        if f.endswith('.sql') and v.isdigit():
            files.append((v, f, open(os.path.join(MIGS, f), encoding='utf-8').read()))
    _MIGS = _build(files)
    return _MIGS


def _build(files):
    """migrations() from [(version, file, text)] in version order. An identifying statement is a normalized string, or
    (statement, this migration's other statements): a CREATE OR REPLACE of a function that a LATER migration replaces
    identifies this migration only in a text that also holds one of this migration's DO blocks (its pre-check or
    post-check): a later migration's rollback restores the function text verbatim, never this
    migration's checks. A migration that adds no name (it only replaces functions) is identified by its own replacing
    statements and watches nothing."""
    seen = set()   # (kind, name, table) created by an earlier migration
    out = []
    # the functions each migration (re)creates, to know which ones a LATER migration replaces
    fns_of = [{n for k, n, _ in created(text, dollar=False) if k in ('function', 'procedure')} for _, _, text in files]
    later_fns = [set().union(*fns_of[i + 1:]) if i + 1 < len(fns_of) else set() for i in range(len(fns_of))]
    for idx, (v, f, text) in enumerate(files):
        mine = created(text, dollar=False)
        keyed = {(k, n, tb) for k, n, tb in mine}
        watched = {n for k, n, tb in keyed if (k, n, tb) not in seen}
        objs = {n for k, n, tb in keyed if k != 'column' and (k, n, tb) not in seen}
        coltabs = {}
        for k, n, tb in keyed:
            if k == 'column' and n in watched and n not in objs and (k, n, tb) not in seen:
                coltabs.setdefault(n, set()).add(tb)
        # a statement counts only when it creates a name this migration adds (a CREATE OR REPLACE of an older
        # function, which a later rollback may restore verbatim, does not identify this migration)
        # A CREATE OR REPLACE FUNCTION of a function a later migration replaces does not count either: a rollback of
        # that later migration restores this text verbatim, on a database where this migration is long committed.
        # BACKLOG-4276 q27: such a statement is kept, paired with this migration's DO blocks (its checks), so the
        # migration's own call (which holds its checks too) is still detected and a later rollback (which does not) is not.
        others = tuple(x for x in (_norm(strip_comments(s)) for s in statements(text) if re.match(r'(?is)\s*DO\s', s)) if len(x) >= 40)
        stmts = []
        for s in statements(text):
            if not _creating(s):
                continue
            made = {(k, n) for k, n, _ in created(s, dollar=False) if n in watched}
            if any(k not in ('function', 'procedure') or n not in later_fns[idx] for k, n in made):
                stmts.append(_norm(strip_comments(s)))
            elif made:
                if others:
                    stmts.append((_norm(strip_comments(s)), others))
            elif not watched and fns_of[idx]:
                stmts.append(_norm(strip_comments(s)))
        stmts = [s for s in stmts if len(s if isinstance(s, str) else s[0]) >= 40]
        out.append((v, f, watched, stmts, coltabs))
        seen |= keyed
    return out


def applied_in_call(text):
    """[(version, file, watched names, column tables)] of the migrations applied in-call: the version string is in the
    text and a statement creating a name the migration adds appears in it"""
    plain = _norm(strip_comments(text))
    undoubled = plain.replace("''", "'")
    idents = {x.lower() for x in re.findall(r'[A-Za-z_][\w$]*', text)}
    out = []
    has = lambda s: s in plain or s in undoubled
    for v, f, watched, stmts, coltabs in migrations():
        if not stmts or (watched and not (watched & idents)) or v not in text:
            continue
        if any(has(s) if isinstance(s, str) else (has(s[0]) and any(has(x) for x in s[1])) for s in stmts):
            out.append((v, f, watched, coltabs))
    return out


def strip_comments(t):
    """comments removed; literals, quoted identifiers and dollar-quoted text kept"""
    return _LEX.sub(lambda m: m.group(0) if (m.group(3) or m.group(4)) else ' ', t)


def _fn_parts(stmt):
    """(name, language, header text, body text) of a CREATE FUNCTION/PROCEDURE statement, or None. The header is the
    text after the name outside the body (arguments, RETURNS, options), comments and literals removed."""
    m = re.match(r'(?is)\s*CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\s+(' + _QNAME + r')\s*\(', stmt)
    if not m:
        return None
    start, body, head = m.end() - 1, '', stmt[m.end() - 1:]
    d = re.compile(r'(?is)\bAS\s+(\$[A-Za-z_0-9]*\$)').search(stmt, m.end())
    a = re.compile(r'(?is)\bBEGIN\s+ATOMIC\b').search(stmt, m.end())
    q = re.compile(r"(?is)\bAS\s+'").search(stmt, m.end())
    if d:
        close = stmt.find(d.group(1), d.end())
        close = len(stmt) if close < 0 else close
        body = stmt[d.end():close]
        head = stmt[start:d.start()] + ' ' + stmt[close + len(d.group(1)):]
    elif a:
        body, head = stmt[a.end():], stmt[start:a.start()]
    elif q:
        lm = _LEX.match(stmt, q.end() - 1)
        body = lm.group(3)[1:-1].replace("''", "'") if lm and lm.group(3) else ''
        head = stmt[start:q.start()] + ' ' + (stmt[lm.end():] if lm else '')
    hdr = strip_code(head)
    lg = re.search(r"(?is)\bLANGUAGE\s+(\w+)", hdr) or re.search(r"(?is)\bLANGUAGE\s+'(\w+)'", head)
    lang = lg.group(1).lower() if lg else None
    # RETURNS TABLE / OUT column names are output names, not references
    hdr = re.sub(r'(?is)\bRETURNS\s+TABLE\s*\((.*?)\)\s*(?=LANGUAGE|AS|STABLE|VOLATILE|IMMUTABLE|SECURITY|SET|STRICT|$)',
                 lambda x: ' RETURNS TABLE (' + ','.join(re.sub(r'^\s*' + _IDENT, '', c) for c in x.group(1).split(',')) + ') ', hdr)
    hdr = re.sub(r'(?is)\b(LANGUAGE|SET)\s+\w+', ' ', hdr)
    return _last(m.group(1)), lang, hdr, body


def _idents(t):
    return {x.strip('"').lower() for x in re.findall(_IDENT, t)}


def findings(text, kinds_of=None):
    """[(statement number, function or '(statement)', names)] for one file's text"""
    apps = applied_in_call(text)
    if not apps:
        return [], apps
    watched = set().union(*[w for _, _, w, _ in apps])
    coltabs = {}
    for _, _, _, ct in apps:
        for n, tbs in ct.items():
            coltabs.setdefault(n, set()).update(tbs)
    kinds = kinds_of or kinds_by_name(apps)

    def named(code, pending):
        ids = _idents(code)
        # a name added only as a column counts when the text also names a table it was added to
        return {n for n in ids & pending if n not in coltabs or coltabs[n] & ids}
    avail, out = set(), []
    for i, s in enumerate(statements(text), 1):
        fp = _fn_parts(s)
        if fp:
            name, lang, hdr, body = fp
            hit = set()
            if lang == 'sql':
                hit |= named(strip_code(body), watched - avail)
            hit |= {n for n in _idents(hdr) & (watched - avail) if kinds.get(n, set()) & set(KINDS_HEADER)}
            if hit:
                out.append((i, name + ' (' + str(lang) + ')', sorted(hit)))
            avail.add(name)
            continue
        if re.match(r'(?is)\s*DO\b', s):
            avail |= {n for _, n, _ in created(_do_body(s), dollar=True)}
            continue
        if re.match(r'(?is)\s*DROP\s+(?:\w+\s+){1,2}IF\s+EXISTS\b', s):
            continue   # DROP ... IF EXISTS resolves nothing it names (the object may be absent)
        own = {n for _, n, _ in created(s, dollar=True)}
        hit = named(strip_code(s), watched - avail) - own
        if hit:
            out.append((i, '(statement) ' + _norm(s)[:60], sorted(hit)))
        avail |= own
    return out, apps


def _do_body(s):
    """the code of a DO block (its dollar-quoted body, unquoted)"""
    m = re.search(r'(\$[A-Za-z_0-9]*\$)', s)
    if not m:
        return ''
    close = s.find(m.group(1), m.end())
    return s[m.end():close if close >= 0 else len(s)]


def kinds_by_name(apps):
    want = {v for v, _, _, _ in apps}
    out = {}
    for v, f, watched, _, _ in migrations():
        if v in want:
            for k, n, _ in created(open(os.path.join(MIGS, f), encoding='utf-8').read(), dollar=False):
                if n in watched:
                    out.setdefault(n, set()).add(k)
    return out


def all_files():
    out = []
    for root, dirs, files in os.walk(TESTS):
        dirs.sort()
        for f in sorted(files):
            if f.endswith('.sql'):
                out.append(os.path.join(root, f))
    return out


def scan(paths, stale_check=False):
    """the rule on each path, printed; the number of findings not in ALLOW (with stale_check, an ALLOW entry that is
    missing or has no finding counts as one too)"""
    bad = allowed = detected = 0
    hit_allowed = set()
    for p in paths:
        rel = os.path.relpath(os.path.abspath(p), REPO)
        try:
            text = open(p, encoding='utf-8').read()
        except UnicodeDecodeError:
            text = open(p, encoding='utf-8', errors='replace').read()
        got, apps = findings(text)
        detected += 1 if apps else 0
        for i, fn, names in got:
            if rel in ALLOW:
                allowed += 1
                hit_allowed.add(rel)
                tag = 'ALLOWED'
            else:
                bad += 1
                tag = 'HELPER NAMES'
            print(f'{tag} {rel}: statement {i}: {fn} names {", ".join(names)} before the call creates it')
    if stale_check:
        for rel in sorted(set(ALLOW) - hit_allowed):
            bad += 1
            print(f'HELPER NAMES stale ALLOW entry (no finding, or no such file): {rel}')
    print(f'helper names: {len(paths)} file(s) scanned, {detected} with a migration applied in-call, {bad} finding(s), {allowed} allowed')
    return bad


def explain(paths):
    for p in paths:
        text = open(p, encoding='utf-8').read()
        got, apps = findings(text)
        rel = os.path.relpath(os.path.abspath(p), REPO)
        print(f'== {rel}: applied in-call: {", ".join(v for v, _, _, _ in apps) or "none"}')
        watched = set().union(*[w for _, _, w, _ in apps]) if apps else set()
        for s in statements(text):
            fp = _fn_parts(s)
            if fp and fp[1] == 'sql':
                print(f'   sql helper {fp[0]}: watched names named: {", ".join(sorted(_idents(strip_code(fp[3])) & watched)) or "-"}')
        for i, fn, names in got:
            print(f'   FINDING statement {i}: {fn}: {", ".join(names)}')


# ---------------------------------------------------------------- selftest
AUDIT_SQL = ("CREATE FUNCTION pg_temp.audit_n(o text) RETURNS bigint LANGUAGE sql VOLATILE AS $h$\n"
             "  SELECT count(*) FROM public.org_ai_settings_audit a WHERE a.organization_id = pg_temp.f(o)\n$h$;\n")
AUDIT_PL = ("CREATE FUNCTION pg_temp.audit_n(o text) RETURNS bigint LANGUAGE plpgsql VOLATILE AS $h$\n"
            "DECLARE n bigint;\nBEGIN\n"
            "  SELECT count(*) INTO n FROM public.org_ai_settings_audit a WHERE a.organization_id = pg_temp.f(o);\n"
            "  RETURN n;\nEND $h$;\n")
T1 = os.path.join(TESTS, 'backlog-4276', 'harness-4276t1-controls-1.sql')
STORE = 'CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n'
UNITS = 'DO $units1$'


def _mutant(text, old, new, what):
    assert text.count(old) == 1, f'selftest: the {what} anchor is not once in the 4276 T1 call ({text.count(old)})'
    out = text.replace(old, new, 1)
    assert out != text
    print(f'MUTATION APPLIED {what}')
    return out


def cases():
    t1 = open(T1, encoding='utf-8').read()
    mig = 'CREATE TABLE public.zz_t4276_added (id uuid PRIMARY KEY, organization_id uuid);'
    addc = 'ALTER TABLE public.zz_t4276_old ADD COLUMN zz_col uuid NULL REFERENCES public.organizations (id);'
    fake = [('99999999999999', 'x', {'zz_t4276_added', 'zz_col'}, [_norm(mig), _norm(addc)], {'zz_col': {'zz_t4276_old'}})]
    mk = {'zz_t4276_added': {'table'}}
    VER = '-- migration 99999999999999\n'
    store = "INSERT INTO pg_temp.t_sql VALUES ('99999999999999', ARRAY[$m$" + mig + "$m$, $m$" + addc + "$m$]);\n"
    return [
        # the 4276 call, as generated: clean
        ('4276 T1 call 1 as generated', lambda: findings(t1)[0], False),
        # the original LANGUAGE sql audit_n back in place (where it was)
        ('4276 T1 call 1 with audit_n back in LANGUAGE sql', lambda: findings(_mutant(t1, AUDIT_PL, AUDIT_SQL, 'audit_n sql'))[0], True),
        # the same sql helper after the migration store and before the units: the store does not apply anything
        ('4276 T1 call 1, sql audit_n after the store', lambda: findings(_mutant(t1, UNITS, AUDIT_SQL + UNITS, 'audit_n after store'))[0], True),
        # a plain top-level statement naming the added table before the units
        ('4276 T1 call 1, plain SELECT before the units', lambda: findings(_mutant(
            t1, UNITS, 'SELECT count(*) FROM public.org_ai_settings_audit;\n' + UNITS, 'plain select'))[0], True),
        # the same helper in plpgsql after the store: lazy, green
        ('4276 T1 call 1, plpgsql helper after the store', lambda: findings(_mutant(
            t1, UNITS, AUDIT_PL.replace('audit_n', 'audit_m') + UNITS, 'plpgsql after store'))[0], False),
        # synthetic, with a planted migration list
        ('sql helper before a stored migration', lambda: _with(fake, mk, store +
            'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(*) FROM public.zz_t4276_added $x$;\n'), True),
        ('sql helper, the name only in a string literal', lambda: _with(fake, mk, store +
            "CREATE FUNCTION pg_temp.x() RETURNS text LANGUAGE sql AS $x$ SELECT 'zz_t4276_added' -- zz_t4276_added\n $x$;\n"), False),
        ('sql helper, the name only in a nested dollar string', lambda: _with(fake, mk, store +
            'CREATE FUNCTION pg_temp.x() RETURNS text LANGUAGE sql AS $x$ SELECT $q$zz_t4276_added$q$ $x$;\n'), False),
        ('sql helper with LANGUAGE after the body', lambda: _with(fake, mk, store +
            'CREATE OR REPLACE FUNCTION pg_temp.x() RETURNS bigint AS $$ SELECT count(*) FROM zz_t4276_added $$ LANGUAGE sql;\n'), True),
        ('sql helper, BEGIN ATOMIC', lambda: _with(fake, mk, store +
            'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql BEGIN ATOMIC SELECT count(*) FROM public.zz_t4276_added; END;\n'), True),
        ('plpgsql function returning the added table type', lambda: _with(fake, mk, store +
            'CREATE FUNCTION pg_temp.x() RETURNS SETOF public.zz_t4276_added LANGUAGE plpgsql AS $x$ BEGIN END $x$;\n'), True),
        ('migration inlined at top level, then the sql helper', lambda: _with(fake, mk, VER + mig + '\n' +
            'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(*) FROM public.zz_t4276_added $x$;\n'), False),
        ('sql helper, then the migration inlined', lambda: _with(fake, mk,
            VER + 'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(*) FROM public.zz_t4276_added $x$;\n' + mig + '\n'), True),
        ('migration applied by a DO block (direct DDL), then the sql helper', lambda: _with(fake, mk,
            VER + 'DO $d$ BEGIN ' + mig + ' END $d$;\n' +
            'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(*) FROM public.zz_t4276_added $x$;\n'), False),
        ('migration EXECUTEd from a string in a DO block, then the sql helper', lambda: _with(fake, mk,
            VER + 'DO $d$ BEGIN EXECUTE $m$' + mig + '$m$; END $d$;\n' +
            'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(*) FROM public.zz_t4276_added $x$;\n'), True),
        ('sql helper naming the added column and its table', lambda: _with(fake, mk, store +
            'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(o.zz_col) FROM public.zz_t4276_old o $x$;\n'), True),
        ('sql helper naming a same-named column of another table only', lambda: _with(fake, mk, store +
            'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(o.zz_col) FROM public.zz_other o $x$;\n'), False),
        ('the version string absent: not applied in-call', lambda: _with(fake, mk, store.replace('99999999999999', 'mig') +
            'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(*) FROM public.zz_t4276_added $x$;\n'), False),
        ('no migration applied in the call: names are not watched', lambda: _with(fake, mk,
            'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(*) FROM public.zz_t4276_added $x$;\n'), False),
    ]


def _with(fake, kinds, text):
    global _MIGS
    keep = _MIGS
    _MIGS = fake
    try:
        return findings(text, kinds)[0]
    finally:
        _MIGS = keep


def selftest(green_ok=False):
    fails = 0
    cs = cases()
    for name, fn, red in cs:
        got = bool(fn())
        want = red and not green_ok
        ok = got == want
        fails += 0 if ok else 1
        print(('ok   ' if ok else 'FAIL ') + 'case %s: want %s got %s' % (name, 'red' if want else 'green', 'red' if got else 'green'))
    # each 4276 call is detected as applying its own migration (and only that one). T6 controls-1 also re-creates
    # 20261220150000's setter verbatim (its M_set_it_admin unit puts it back), so it applies that one too.
    for f, v in (('harness-4276t1-controls-1.sql', ['20261220150000']), ('harness-4276t2-controls-1.sql', ['20261220160000']),
                 ('harness-4276t3-controls-1.sql', ['20261220170000']), ('harness-4276t4-controls-1.sql', ['20261220180000']),
                 ('harness-4276t6-s0-structure.sql', ['20261229110000']),
                 ('harness-4276t6-controls-1.sql', ['20261220150000', '20261229110000'])):
        got = [a[0] for a in applied_in_call(open(os.path.join(TESTS, 'backlog-4276', f), encoding='utf-8').read())]
        ok = got == v and not green_ok
        fails += 0 if ok else 1
        print(('ok   ' if ok else 'FAIL ') + f'{f} is detected as applying {v} (got {got})')
    # BACKLOG-4276 q27 shape: migration A adds one function and has a pre-check; a later B replaces that function. A's
    # own call (A's pre-check and function) is detected as A; B's rollback (A's function text restored, no A check) is
    # not; B's call is detected as B, which adds no name and so watches nothing.
    va, vb = '90000000000001', '90000000000002'
    fa = 'CREATE OR REPLACE FUNCTION public.zz_q27_only() RETURNS integer LANGUAGE sql AS $fn$ SELECT 1 $fn$;'
    fb = 'CREATE OR REPLACE FUNCTION public.zz_q27_only() RETURNS integer LANGUAGE sql AS $fn$ SELECT 2 $fn$;'
    pre = "DO $prezzq27$ BEGIN RAISE NOTICE 'pre-check of the planted migration A, nothing created'; END $prezzq27$;"
    planted = _build([(va, va + '_a.sql', pre + '\n' + fa + '\n'), (vb, vb + '_b.sql', fb + '\n')])
    keep, globals()['_MIGS'] = _MIGS, planted
    try:
        shape = [('A applied in-call', f'-- {va}\n{pre}\n{fa}\n', [va]),
                 ("B's rollback restoring A's function", f'-- rollback {vb}, restores {va}\n{fa}\n', []),
                 ('B applied in-call (then rolled back to A)', f'-- {vb}, rollback to {va}\n{fb}\n{fa}\n', [vb])]
        for what, text, want in shape:
            got = [a[0] for a in applied_in_call(text)]
            ok = got == want and not green_ok
            fails += 0 if ok else 1
            print(('ok   ' if ok else 'FAIL ') + f'later replacement of the only function: {what} detected as {want} (got {got})')
    finally:
        globals()['_MIGS'] = keep
    # the migration list parses: the 4276 T1 migration's added audit table is watched
    w = {n for v, _, ws, _, _ in migrations() if v == '20261220150000' for n in ws}
    ok = 'org_ai_settings_audit' in w and 'org_ai_settings' in w
    fails += 0 if ok else 1
    print(('ok   ' if ok else 'FAIL ') + 'the migration list watches what 20261220150000 adds')
    print('helper-names selftest: OK (%d cases)' % (len(cs) + 10) if fails == 0 else f'helper-names selftest: {fails} FAILED')
    return 1 if fails else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['selftest']:
        sys.exit(selftest(green_ok='--control-green-ok' in a))
    if a[:1] == ['all']:
        sys.exit(1 if scan(all_files(), stale_check=True) else 0)
    if a[:1] == ['files']:
        sys.exit(1 if scan(a[1:]) else 0)
    if a[:1] == ['explain']:
        explain(a[1:])
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
