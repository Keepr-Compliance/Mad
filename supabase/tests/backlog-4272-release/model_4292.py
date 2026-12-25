"""BACKLOG-4292 production list: what the four migrations leave in the catalogue, read from their text. Imported by gen_4292.py.

state(k) replays the statements of the first k migrations and gives {fact name: value} for every decision object: functions
(body md5, owner, mode, volatility, settings, who may execute), tables (row security, privileges, columns, constraint counts),
policies, triggers, sequences, indexes. FACTS_SQL is the query that reads the same facts from a database, name for name.
A statement of a kind it does not know stops the generator."""
import hashlib
import re

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
TABLES = ['pm_decisions', 'pm_decision_comments', 'pm_decision_events', 'pm_decision_item_holds', 'pm_decision_owners']
SEQUENCES = ['pm_decision_thread_seq', 'pm_decisions_decision_number_seq']
RPCS = ['pm_list_decisions', 'pm_get_decision_detail', 'pm_list_item_decisions', 'pm_create_decision', 'pm_add_decision_comment', 'pm_withdraw_decision', 'pm_answer_decision', 'pm_reopen_decision']
ROLES = ['anon', 'authenticated', 'service_role']
TYPES = {'timestamptz': 'timestamp with time zone'}


def split_top(s):
    out, depth, cur, q = [], 0, '', False
    for ch in s:
        if ch == "'":
            q = not q
        if not q and ch in '([':
            depth += 1
        if not q and ch in ')]':
            depth -= 1
        if ch == ',' and depth == 0 and not q:
            out.append(cur.strip())
            cur = ''
        else:
            cur += ch
    return out + ([cur.strip()] if cur.strip() else [])


def sig(name, args, named):
    """name(type,type): from a CREATE (named arguments, defaults) or from a DROP / GRANT (types only)"""
    ts = []
    for a in split_top(args):
        a = re.split(r'\s+DEFAULT\s+', a)[0].strip()
        t = a.split(None, 1)[1] if named else a
        ts.append(TYPES.get(t, t))
    return f"{name}({','.join(ts)})"


def close(s, i):
    """the index after the parenthesis that closes s[i]"""
    depth, q = 0, False
    for j in range(i, len(s)):
        if s[j] == "'":
            q = not q
        elif not q and s[j] == '(':
            depth += 1
        elif not q and s[j] == ')':
            depth -= 1
            if depth == 0:
                return j + 1
    raise SystemExit('a parenthesis never closes')


def replay(statements_of, texts):
    st = {'fn': {}, 'grant': {}, 'table': {}, 'trigger': {}, 'policy': {}, 'priv': {t: {r: set() for r in ROLES} for t in TABLES}, 'index': set(), 'rls': set(), 'seq_revoked': set()}
    for text in texts:
        for s in statements_of(text):
            c = re.sub(r'\s+', ' ', re.sub(r'--[^\n]*', '', s)).strip()
            m = re.match(r'CREATE (OR REPLACE )?FUNCTION public\.(\w+)\(', c)
            if m:
                body = re.search(r'\bAS (\$\w*\$)(.*?)\1;', s, re.S)
                head = re.sub(r'\s+', ' ', s[:body.start()])
                i = head.index('(')
                args = head[i + 1:close(head, i) - 1]
                f = sig(m.group(2), args, True)
                if not m.group(1) and f in st['fn']:
                    raise SystemExit(f'{f} created twice')
                rest = head[close(head, i):]
                assert "SET search_path = ''" in rest, f
                vol = 'i' if ' IMMUTABLE' in rest else 's' if ' STABLE' in rest else 'v'
                st['fn'][f] = f"{md5(body.group(2))} postgres {'definer' if 'SECURITY DEFINER' in rest else 'invoker'} {vol} search_path=\"\""
                st['grant'].setdefault(f, None)
                continue
            m = re.match(r'DROP FUNCTION public\.(\w+)\((.*)\);$', c)
            if m:
                f = sig(m.group(1), m.group(2), False)
                del st['fn'][f], st['grant'][f]
                continue
            m = re.match(r'(REVOKE ALL|GRANT EXECUTE) ON FUNCTION public\.(\w+)\(', c)
            if m:
                i = c.index('(')
                j = close(c, i)
                f = sig(m.group(2), c[i + 1:j - 1], False)
                assert f in st['fn'], f
                if m.group(1) == 'REVOKE ALL':
                    assert c[j:] == ' FROM PUBLIC, anon, authenticated, service_role;', c
                    st['grant'][f] = set()
                else:
                    st['grant'][f] |= {x.strip() for x in re.match(r' TO (.*);$', c[j:]).group(1).split(',')}
                continue
            m = re.match(r'CREATE TABLE public\.(\w+) \((.*)\);$', c)
            if m:
                cols, k = [], {'c': 0, 'p': 0, 'f': 0, 'u': 0}
                for d in split_top(m.group(2)):
                    k['c'] += len(re.findall(r'\bCHECK \(', d))
                    k['p'] += d.count('PRIMARY KEY')
                    k['f'] += d.count(' REFERENCES ')
                    k['u'] += len(re.findall(r'\bUNIQUE\b', d))
                    if not d.startswith('CONSTRAINT '):
                        n, t = d.split(' ')[:2]
                        cols.append((n, TYPES.get(t, t), 'NOT NULL' in d or 'PRIMARY KEY' in d or 'AS IDENTITY' in d))
                st['table'][m.group(1)] = (cols, k)
                continue
            m = re.match(r'ALTER TABLE public\.(\w+) (ADD COLUMN .*);$', c)
            if m:
                for d in split_top(m.group(2)):
                    n, t = re.match(r'ADD COLUMN (\w+) (\w+)', d).groups()
                    assert 'CHECK' not in d and 'REFERENCES' not in d
                    st['table'][m.group(1)][0].append((n, TYPES.get(t, t), 'NOT NULL' in d))
                continue
            m = re.match(r'ALTER TABLE public\.(\w+) ENABLE (ROW LEVEL SECURITY|ALWAYS TRIGGER (\w+));$', c)
            if m:
                if m.group(3):
                    st['trigger'][(m.group(1), m.group(3))][1] = 'A'
                else:
                    st['rls'].add(m.group(1))
                continue
            m = re.match(r'CREATE TRIGGER (\w+) (.*) ON public\.(\w+) FOR EACH (?:ROW|STATEMENT) EXECUTE FUNCTION public\.(\w+)\(\);$', c)
            if m:
                st['trigger'][(m.group(3), m.group(1))] = [m.group(4), 'O']
                continue
            m = re.match(r'CREATE POLICY "([^"]+)" ON public\.(\w+) FOR SELECT TO authenticated USING \(', c)
            if m:
                st['policy'][(m.group(2), m.group(1))] = 'SELECT {authenticated}'
                continue
            m = re.match(r'(REVOKE ALL|REVOKE TRUNCATE|GRANT SELECT) ON TABLE (.*) (?:FROM|TO) (.*);$', c)
            if m:
                for t in m.group(2).split(','):
                    for r in m.group(3).split(','):
                        p = st['priv'][t.strip().replace('public.', '')].get(r.strip())
                        if p is not None:
                            p.clear() if m.group(1) == 'REVOKE ALL' else p.discard('TRUNCATE') if 'TRUNCATE' in m.group(1) else p.add('SELECT')
                continue
            m = re.match(r'REVOKE ALL ON SEQUENCE public\.(\w+) FROM PUBLIC, anon, authenticated, service_role;$', c)
            if m:
                st['seq_revoked'].add(m.group(1))
                continue
            m = re.match(r'CREATE INDEX (\w+) ON public\.(\w+) ', c)
            if m:
                st['index'].add((m.group(2), m.group(1)))
                continue
            if re.match(r'DO \$|SET LOCAL lock_timeout|CREATE SEQUENCE public\.pm_decision_thread_seq;$|INSERT INTO public\.pm_decision_owners \(user_id\) SELECT DISTINCT r\.user_id FROM public\.internal_roles', c):
                continue
            raise SystemExit(f'model_4292: a statement it does not know: {c[:140]}')
    return st


def facts(st):
    out = {}
    for f, v in st['fn'].items():
        assert st['grant'][f] is not None, f'{f}: never revoked'
        out[f'function {f}'] = f"{v} execute: {','.join(r for r in ROLES if r in st['grant'][f]) or 'none'}"
    for t, (cols, k) in st['table'].items():
        priv = ' '.join(f"{r}={','.join(sorted(st['priv'][t][r])) or 'none'}" for r in ROLES)
        out[f'table {t}'] = f"row security {'on' if t in st['rls'] else 'off'} {priv}"
        out[f'columns {t}'] = ', '.join(f"{n} {ty}{' not null' if nn else ''}" for n, ty, nn in cols)
        out[f'constraints {t}'] = ' '.join(f'{x}={k[x]}' for x in 'cpfu')
    for (t, n), v in st['policy'].items():
        out[f'policy {t}.{n}'] = v
    for (t, n), (f, e) in st['trigger'].items():
        out[f'trigger {t}.{n}'] = f'{f}() {e}'
    for t, n in st['index']:
        out[f'index {t}.{n}'] = 'valid'
    if st['table']:
        assert st['seq_revoked'] == set(SEQUENCES)
        for s in SEQUENCES:
            out[f'sequence {s}'] = 'none'
    return out


_t = ', '.join(f"pg_catalog.to_regclass('public.{t}')" for t in TABLES)
IS_DECISION = "(left(p.proname::text, 11) = 'pm_decision' OR p.proname::text IN (" + ', '.join(f"'{r}'" for r in RPCS) + '))'
_roles = lambda test: "concat_ws(','" + ''.join(f", CASE WHEN {test.replace('@R', r)} THEN '{r}' END" for r in ROLES) + ')'
_privs = lambda r: ("coalesce(nullif(concat_ws(','" + ''.join(f", CASE WHEN has_table_privilege('{r}', c.oid, '{p}') THEN '{p}' END" for p in ('DELETE', 'INSERT', 'REFERENCES', 'SELECT', 'TRIGGER', 'TRUNCATE', 'UPDATE'))
                    + "), ''), 'none')")
FACTS_SQL = f"""  SELECT 'function ' || p.proname::text || '(' || (SELECT coalesce(string_agg(pg_catalog.format_type(a.t, NULL), ',' ORDER BY a.n), '') FROM unnest(p.proargtypes::oid[]) WITH ORDINALITY a(t, n)) || ')',
         pg_catalog.md5(p.prosrc) || ' ' || pg_catalog.pg_get_userbyid(p.proowner)::text || CASE WHEN p.prosecdef THEN ' definer ' ELSE ' invoker ' END || p.provolatile::text || ' '
         || coalesce(pg_catalog.array_to_string(p.proconfig, ','), '-') || ' execute: ' || coalesce(nullif({_roles("has_function_privilege('@R', p.oid, 'EXECUTE')")}, ''), 'none')
         || CASE WHEN EXISTS (SELECT 1 FROM pg_catalog.aclexplode(coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))) x WHERE x.grantee = 0) THEN ' and PUBLIC' ELSE '' END
    FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND {IS_DECISION}
  UNION ALL
  SELECT 'table ' || c.relname::text, 'row security ' || CASE WHEN c.relrowsecurity THEN 'on' ELSE 'off' END || {" || ".join(f"' {r}=' || {_privs(r)}" for r in ROLES)}
    FROM pg_catalog.pg_class c WHERE c.oid IN ({_t})
  UNION ALL
  SELECT 'columns ' || c.relname::text, (SELECT string_agg(a.attname::text || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod) || CASE WHEN a.attnotnull THEN ' not null' ELSE '' END, ', ' ORDER BY a.attnum)
           FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped)
    FROM pg_catalog.pg_class c WHERE c.oid IN ({_t})
  UNION ALL
  SELECT 'constraints ' || c.relname::text, (SELECT 'c=' || count(*) FILTER (WHERE k.contype = 'c') || ' p=' || count(*) FILTER (WHERE k.contype = 'p') || ' f=' || count(*) FILTER (WHERE k.contype = 'f')
           || ' u=' || count(*) FILTER (WHERE k.contype = 'u') || CASE WHEN count(*) FILTER (WHERE NOT k.convalidated) > 0 THEN ' not validated' ELSE '' END FROM pg_catalog.pg_constraint k WHERE k.conrelid = c.oid)
    FROM pg_catalog.pg_class c WHERE c.oid IN ({_t})
  UNION ALL
  SELECT 'policy ' || c.relname::text || '.' || y.polname::text, CASE y.polcmd::text WHEN 'r' THEN 'SELECT' ELSE y.polcmd::text END || ' {{' || (SELECT string_agg(coalesce(r.rolname::text, 'PUBLIC'), ',') FROM unnest(y.polroles) o(id) LEFT JOIN pg_catalog.pg_roles r ON r.oid = o.id) || '}}'
    FROM pg_catalog.pg_policy y JOIN pg_catalog.pg_class c ON c.oid = y.polrelid WHERE c.oid IN ({_t})
  UNION ALL
  SELECT 'trigger ' || c.relname::text || '.' || t.tgname::text, (SELECT q.proname::text FROM pg_catalog.pg_proc q WHERE q.oid = t.tgfoid) || '() ' || t.tgenabled::text
    FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid WHERE c.oid IN ({_t}) AND NOT t.tgisinternal
  UNION ALL
  SELECT 'index ' || c.relname::text || '.' || i.relname::text, CASE WHEN x.indisvalid THEN 'valid' ELSE 'not valid' END
    FROM pg_catalog.pg_index x JOIN pg_catalog.pg_class c ON c.oid = x.indrelid JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid
   WHERE c.oid IN ({_t}) AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conindid = x.indexrelid AND k.contype IN ('p', 'u'))
  UNION ALL
  SELECT 'sequence ' || c.relname::text, coalesce(nullif({_roles("has_sequence_privilege('@R', c.oid, 'USAGE') OR has_sequence_privilege('@R', c.oid, 'SELECT') OR has_sequence_privilege('@R', c.oid, 'UPDATE')")}, ''), 'none')
    FROM pg_catalog.pg_class c WHERE c.relkind = 'S' AND c.oid IN ({', '.join(f"pg_catalog.to_regclass('public.{s}')" for s in SEQUENCES)})"""
