#!/usr/bin/env python3
"""Shared stage machinery for the step-1 message harnesses (backlog-4271-m1, backlog-4271-m2, ...): one module, so the
folders cannot drift. A folder's gen.py keeps its model.py (planned ids, stages, locks, declarations), its unit bodies
and its texts, and builds a Kit:

    kit = stagekit.Kit(here=HERE, rel=REL, version=VERSION, label='harness-m1', tag='4271m1', result_marker='M4271_RESULT',
                       file_prefix='harness-m1-', model=M, unit_body=..., what={...}, readme_parts={...})

The Kit writes every stage file (guard, bounds, cut checks, units, rollback part, final RAISE), checks them
(stage_problems, partition_problems), writes the README and catalog-facts, reads call outputs (report, verdict), and
runs the folder's selftest (selftest). Import it by file location (python3 -I does not put a script's folder on
sys.path), as other folders import ../backlog-4263-sync2-t/call_shape.py.

  python3 stagekit.py selftest                       the kit's own selftest on a small built-in model
  python3 stagekit.py selftest --control-green-ok    its control: must exit 1
"""
import hashlib
import importlib.util as _ilu
import json
import os
import re

KIT_HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, path):
    spec = _ilu.spec_from_file_location(name, path)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


call_shape = load('call_shape_stagekit', os.path.join(KIT_HERE, '..', 'backlog-4263-sync2-t', 'call_shape.py'))
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()

# ------------------------------------------------------------------------------------------------ the rules (one place)
HOSTED_MD5 = '53a385187695375e2e8695625a20a77a'   # the hosted test database's marker row (as backlog-4263-sync2-t)
GUARD_B = f"md5(u.id::text) = '{HOSTED_MD5}'"
NAS_MARKER = "md5(u.id::text) = 'bbde4ef0aae0710f8ce0c22454224882'"   # the dry-run database's marker row
CALL_LIMIT_S = 30        # a call ends itself within this, whatever the transport does
GUARD_BOUND_S = 3        # statement_timeout for the guard
STAGE_BOUND_S = 25       # statement_timeout for the stage statement (57014, an ordinary error, if it runs past it)
CUT_AFTER_S = 22         # no unit starts once the call has run this long; the rest are recorded not_run
STAGE_BUDGET_MS = 15000  # the most a stage may be estimated to take on the dry-run database
HOSTED_BODY_MAX = 200000  # characters: the largest literal a hosted-bound stage may carry
COST_MS = {'S': 300, 'M': 800, 'L': 2000}   # UNMEASURED per-unit estimates until the dry-run database records 'ms'
OVERHEAD_MS, APPLY_MS, RACE_HOLD_MS = 1500, 5000, 3000   # UNMEASURED: guard + fixtures + rollback part; in-call apply; hold
SESSION_ENDING = re.compile(r'(?i)\b(transaction_timeout|idle_in_transaction_session_timeout|idle_session_timeout|pg_terminate_backend)\b')
# C1: a handler condition that catches 57014: by name, by its class name (operator_intervention, class 57) or by
# SQLSTATE '57014' / '57000' (a category code matches every error of its class). Checked on each WHEN ... THEN.
TRAP_COND = re.compile(r"(?i)\b(?:query_canceled|operator_intervention)\b|\bSQLSTATE\s*'57(?:000|014)'")
WHEN_THEN = re.compile(r'(?is)\bWHEN\b(.*?)\bTHEN\b')


def traps_cancel(t):
    """the WHEN ... THEN conditions of t (comments skipped) that catch 57014"""
    return [m.group(1).strip()[:80] for m in WHEN_THEN.finditer(code_only(t)) if TRAP_COND.search(m.group(1))]


# Fixture helpers (ruling "Kit: fixture helpers"): ONE tracked, already-run file, read by the kit and pinned here.
HELPERS_REL = 'supabase/tests/backlog-4263-sync2-t/lib/helpers.sql'
HELPERS_MD5 = 'a0cae17c45c61bdcf1198c84f3c4dd61'
HELPERS_TEXT = open(os.path.join(KIT_HERE, '..', 'backlog-4263-sync2-t', 'lib', 'helpers.sql'), encoding='utf-8').read()
# the one sanctioned check primitive (kit text, pinned by its md5)
FX_CHECK = ("CREATE FUNCTION pg_temp.fx_check(name text, ok boolean) RETURNS void LANGUAGE plpgsql AS $k$\n"
            "BEGIN IF ok IS NOT TRUE THEN RAISE EXCEPTION 'FIXTURE_CHECK %', name; END IF; END $k$")
FX_CHECK_MD5 = '8b56898b2bdfb10458fae8e61b4549ba'
# tables the helpers write, derived from the file (asserted against the derivation in the selftest)
HELPER_WRITES = {'pg_temp.conn': ['public.mcp_connections', 'public.mcp_tokens'], 'pg_temp.tool': ['public.mcp_rate_counters']}
UNDO_ANCHOR = "      RAISE EXCEPTION 'undo-unit';\n    EXCEPTION WHEN OTHERS THEN\n"   # K-A: selftest anchor, once per unit
FIXTURE_PLACEHOLDER = "    fx := fx || jsonb_build_object('placeholder', 'PLACEHOLDER');   /*FIXTURE:placeholder*/\n"
RESULT_MAX_BYTES = 65536   # f.4: a final RAISE JSON above this reads NOT OK
# F2: what a fixture body may not hold (a failure must reach the kit's handler; a RETURN would skip the final RAISE)
F2_RE = re.compile(r"(?is)\bEXCEPTION\b|\bRAISE\b|\bRETURN\b|\bCOMMIT\b|\bROLLBACK\b|\bSAVEPOINT\b|set_config\s*\([^;]*?,\s*false\s*\)")
# F3: forbidden anywhere in a stage: effects a unit's undo or the final RAISE cannot reverse
F3_RE = re.compile(r"(?i)\bpg_(?:try_)?advisory_(?:un)?lock(?:_shared)?\s*\(|\bpg_advisory_unlock_all\b|\bdblink\w*\s*\(|\bhttp_\w*\s*\(|\bhttp\s*\(|"
                   r"\bCOPY\b[^;]*\bPROGRAM\b|\blo_export\s*\(|\bpg_cancel_backend\s*\(")
# K-H (m1-sr-review.md "Follow-up: K-G and stage bytes; race pairs" B, "23f309d18" 2): the race handshake. Transaction-level
# advisory locks and pg_locks are allowed only in a race-session stage declared in the model's RACES, only with the derived
# keys; everywhere else they are red. Per race: hold_ms (session 1), lock_timeout (session 2) and the expectation, ruled pairs.
ADV_XACT_RE = re.compile(r"(?i)\bpg_(?:try_)?advisory_xact_lock(?:_shared)?\s*\(")
PG_LOCKS_RE = re.compile(r"(?i)\bpg_locks\b")
RACE_EXPECT = {'proceeds': (1000, '3s', 800), 'times_out': (3000, '1s', None)}   # hold_ms, lock_timeout, minimum waited_ms
RACE_POLL_S, RACE_WAIT_S, RACE_IDLE = '0.05', 15, '30s'
RACE_IDLE_STMT = f"SET LOCAL idle_in_transaction_session_timeout = '{RACE_IDLE}'"
WRITE_RE = re.compile(r"(?i)\b(?:INSERT\s+INTO|DELETE\s+FROM|UPDATE)\s+(?!SET\b)((?:\"?\w+\"?\.)?\"?\w+\"?)")
RETURN_RE = re.compile(r'(?i)\bRETURN\b')
TXN_STMT = re.compile(r'(?is)^(?:COMMIT|END|ROLLBACK|ABORT|BEGIN|START\s+TRANSACTION|SAVEPOINT|RELEASE|PREPARE\s+TRANSACTION)\b')
SET_SESSION = re.compile(r'(?is)^SET\s+(?!LOCAL\b)')
EXEC_TEXT = re.compile(r"(?is)\bEXECUTE\s+(?:(\$[A-Za-z_0-9]*\$)(.*?)\1|'((?:[^']|'')*)')")
TRIGGER_DDL = re.compile(r'(?i)\b(?:DROP\s+TRIGGER|DISABLE\s+TRIGGER)\b')
assert CUT_AFTER_S < STAGE_BOUND_S and GUARD_BOUND_S + STAGE_BOUND_S <= CALL_LIMIT_S
# Coordinator ruling F: through the hosted database's tool connection a call's answer comes back only when its wall time
# there stays under about 6 s. The hosted database is about 2.0 times slower than the dry-run database for a heavy
# stage, so a hosted-bound stage expects its answer when its MEASURED dry-run time is at most 3,000 ms; above that its
# answer is probably lost and its result (carried whole by its final RAISE) is read from the server log.
HOSTED_RATIO = 2.0
ANSWER_EXPECTED_MAX_DRYRUN_MS = 3000   # = 6 s on the hosted database at HOSTED_RATIO

CLASS_TEXT = {
    '1': 'class 1 (reads only)',
    '2': 'class 2 (rolled back; proven on the dry-run database first; row locks only)',
    '3': 'class 3 (before-note and the coordinator\'s answer first)',
    'DRY-RUN ONLY': 'DRY-RUN DATABASE ONLY (its guard refuses the hosted test database)',
    '3-then-2': 'class 3 for its FIRST send to the hosted test database; class 2 for re-sends after one hosted run that showed count 0 and a clean result',
}


def _with(model, **kw):
    """a copy of a model namespace with some attributes replaced"""
    import types
    return types.SimpleNamespace(**{**{k: getattr(model, k) for k in dir(model) if not k.startswith('__')}, **kw})


def is_race(stage):
    return stage.startswith('races-')


def is_mutants(stage):
    return stage.startswith('mutants-')


def bound_values(t):
    """[(statement start, statement_timeout in force, in seconds, or None)] for every top-level statement of t that is
    not a SET of statement_timeout or lock_timeout (call_shape's split skips comments, literals and dollar bodies)"""
    out, cur = [], None
    for st in call_shape.statements(t):
        m = re.match(r"(?is)^SET\s+LOCAL\s+statement_timeout\s*=\s*'(\d+)s'$", st.strip())
        if m:
            cur = int(m.group(1))
            continue
        if re.match(r"(?is)^SET\s+LOCAL\s+lock_timeout\s*=\s*'\d+s'$", st.strip()):
            continue
        if st.strip() == RACE_IDLE_STMT:   # K-H: a declared race file's idle bound (the session-ending rule reads it)
            continue
        out.append((st[:40], cur))
    return out


def dq_lit(text, tag='$rb$'):
    """text as a dollar-quoted literal (the tag must not occur in it)"""
    assert tag not in text, tag
    return tag + text + tag


def top_args(text, i):
    """the top-level comma-separated arguments of a call whose '(' ends just before text[i] (quotes respected)"""
    args, cur, d, j = [], '', 0, i
    while j < len(text):
        c = text[j]
        if c == "'":
            k = j + 1
            while k < len(text):
                if text[k] == "'":
                    if text[k + 1:k + 2] == "'":
                        k += 2
                        continue
                    break
                k += 1
            cur += text[j:k + 1]
            j = k + 1
            continue
        if c == '$':
            m = re.match(r'\$\w*\$', text[j:])
            if m:
                e = text.find(m.group(0), j + len(m.group(0)))
                if e > 0:
                    cur += text[j:e + len(m.group(0))]
                    j = e + len(m.group(0))
                    continue
        if c == '(':
            d += 1
        elif c == ')':
            if d == 0:
                args.append(cur)
                return args
            d -= 1
        elif c == ',' and d == 0:
            args.append(cur)
            cur = ''
            j += 1
            continue
        cur += c
        j += 1
    return args


def exact_statements(text):
    """text split after each top-level ';' (quotes, dollar quotes and comments respected); the parts concatenate to
    text exactly (trailing comment or blank text joins the last part)"""
    parts, i, n, start = [], 0, len(text), 0
    while i < n:
        if text.startswith('--', i):
            j = text.find('\n', i)
            i = n if j < 0 else j
            continue
        if text.startswith('/*', i):
            i = text.index('*/', i) + 2
            continue
        c = text[i]
        if c == "'":
            j = i + 1
            while True:
                j = text.index("'", j)
                if text[j + 1:j + 2] == "'":
                    j += 2
                    continue
                break
            i = j + 1
            continue
        if c == '$' and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == '_')):
            m = re.match(r'\$([A-Za-z_][A-Za-z0-9_]*)?\$', text[i:])
            if m:
                j = text.index(m.group(0), i + len(m.group(0)))
                i = j + len(m.group(0))
                continue
        if c == ';':
            parts.append(text[start:i + 1])
            start = i + 1
        i += 1
    if text[start:]:
        if parts and not code_only(text[start:]).strip():
            parts[-1] += text[start:]
        else:
            parts.append(text[start:])
    return parts


def helper_functions(text):
    """{pg_temp helper name: body} of the helper file"""
    return {m.group(1): m.group(3) for m in re.finditer(r'(?s)CREATE FUNCTION pg_temp\.(\w+)\(.*?AS (\$\w*\$)(.*?)\2', text)}


def derive_helper_writes(text):
    out = {}
    for name, body in helper_functions(text).items():
        w = sorted({m.group(1) for m in WRITE_RE.finditer(body) if m.group(1).startswith('public.')})
        if w:
            out['pg_temp.' + name] = w
    return out


def derive_helper_calls(text, trapping):
    """{pg_temp helper name: [functions that catch the cancel it reaches]}: direct public calls, literal tool names,
    and through other helpers (transitive)"""
    fns = helper_functions(text)
    direct = {}
    for name, body in fns.items():
        got = {n for n in trapping if call_re(n).search(body)} | {m.group(1) for m in re.finditer(r"pg_temp\.tool\(\s*'(\w+)'", body) if m.group(1) in trapping}
        direct[name] = got
    grew = True
    while grew:
        grew = False
        for name, body in fns.items():
            for other in fns:
                if other != name and re.search(r'pg_temp\.' + other + r'\s*\(', body) and not direct[other] <= direct[name]:
                    direct[name] |= direct[other]
                    grew = True
    return {k: sorted(v) for k, v in sorted(direct.items()) if v}


def code_only(t):
    """t with -- and /* */ comments removed; single-quoted literals and dollar bodies kept (they are code or EXECUTEd)"""
    out, i, n = [], 0, len(t)
    while i < n:
        if t.startswith('--', i):
            j = t.find('\n', i)
            i = n if j < 0 else j
        elif t.startswith('/*', i):
            j = t.find('*/', i + 2)
            i = n if j < 0 else j + 2
            out.append(' ')
        elif t[i] == "'":
            j = i + 1
            while j < n:
                if t[j] == "'":
                    if t[j + 1:j + 2] == "'":
                        j += 2
                        continue
                    break
                j += 1
            out.append(t[i:j + 1])
            i = j + 1
        else:
            out.append(t[i])
            i += 1
    return ''.join(out)


def executed_texts_deep(t, depth=4):
    """executed_texts, and the texts those texts EXECUTE in turn (nested EXECUTE inside an EXECUTEd DO block)"""
    out, todo = [], [(t, 0)]
    while todo:
        x, d = todo.pop()
        for y in executed_texts(x):
            out.append(y)
            if d < depth:
                todo.append((y, d + 1))
    return out


def executed_texts(t):
    """every text run by EXECUTE in t (a dollar-quoted or single-quoted literal right after EXECUTE)"""
    return [(m.group(2) if m.group(1) else m.group(3).replace("''", "'")) for m in EXEC_TEXT.finditer(code_only(t))]


MIGRATIONS = os.path.join(KIT_HERE, '..', '..', 'migrations')


_LAST_BODIES = {}


# K-E (ruling 2): a fragment of kind 'eligible' may hold exactly one dated write per table, each exactly this statement
# (after whitespace normalisation), <owner> one PL/pgSQL identifier declared as uuid in the fragment. Everything else
# stays under f.2 (foreign_rows_problems), which is unchanged for a fragment of kind 'foreign'.
ELIGIBLE_TABLES = ('cloud_messages', 'cloud_message_links')
ELIGIBLE_STMT = re.compile(r"(?i)UPDATE public\.(cloud_messages|cloud_message_links) SET removed_at = now\(\) - interval '25 hours' "
                           r"WHERE owner_user_id = ([A-Za-z_][A-Za-z0-9_]*) AND removed_at IS NOT NULL ;")
FRAGMENT_KINDS = ('foreign', 'eligible')
# the fragment composition rule (scaffold-sr-review.md "The fragment composition rule (B4a-c2)", points 2 and 4)
COMPOSED_REFUSAL = re.compile(r"(?is)\bIF\s+coalesce\s*\(\s*current_setting\s*\(\s*'keepr\.composed'\s*,\s*true\s*\)\s*,\s*''\s*\)\s*=\s*''\s+THEN\s+RAISE\s+EXCEPTION\b")
NAS_MD5 = 'bbde4ef0aae0710f8ce0c22454224882'
# what the runner appends to a composed call's output (nasrun.py kind compose): one 'composed:' line and the call's
# NOTICE lines as psql printed them (shape of k1/nas/i-bound-probe-notice.err: 'psql:<stdin>:47: NOTICE:  00000: ...')
COMPOSED_LINE = re.compile(r'^composed: fragment (\S+) ([0-9a-f]{32}) stage (\S+) ([0-9a-f]{32})$')
NOTICE_LINE = re.compile(r'^psql:[^:\n]*:\d+: (?:NOTICE|WARNING|INFO):  ')
TOUCHED = 'FR4263_TOUCHED'
# K-G part 1 (m1-sr-review.md "K1 delta at dc8bc71f9", ruling 1): the unit copy slot. A unit may EXECUTE the folder's OWN
# migration file or its own rollback file, copied whole from a FIXTURE_COPIES entry (or a declared mutant of such a copy),
# in exactly this form. Inside the region only U1, the database-wide call rule, C2 and F2 are skipped.
UCOPY_TAG = '$uc$'
UCOPY_RE = re.compile(r'(?s)/\*UCOPY:(\w+)\*/ EXECUTE \$uc\$(.*?)\$uc\$; /\*UCOPY:end\*/')
UCOPY_MARK = re.compile(r'/\*UCOPY:(\w+)\*/')
UCOPY_BARE = re.compile(r'/\*UCOPY:(?!end\*/)(\w+)\*/(?! EXECUTE \$uc\$)')
# the handler conditions a unit holding a slot may catch around it (besides the kit's own undo handler)
# K-H: a handler clause follows EXCEPTION or the end of a statement; a CASE expression's WHEN follows CASE or an operand
UCOPY_HANDLER_CLAUSE = re.compile(r'(?is)(?:\bEXCEPTION|;)\s+WHEN\s+(.+?)\s+THEN\b')
UCOPY_HANDLER_OK = re.compile(r"(?is)^(?:raise_exception|unique_violation|SQLSTATE\s*'P0001')(?:\s+OR\s+(?:raise_exception|unique_violation|SQLSTATE\s*'P0001'))*$")
# K-G part 2 (ruling 4c, follow-up A.2): the unguarded fp1b line of the rollback part, kept byte for byte where the
# fixture tables always exist; the guarded form where the stage's fixture can lack one
FP1B_OLD = '  fp1b := CASE WHEN fx_ok THEN '
FP1B_GUARDED = '  IF fx_ok THEN fp1b := '


def last_bodies(mig_dir=MIGRATIONS, upto=None):
    """{function name: (version, body)}: the LAST definition of every function, in version order over
    supabase/migrations/*.sql up to and including version upto (all when None; name keyed; quoted identifiers accepted).
    Read once per (folder, its files with size and mtime, upto) in a run; a copy is returned."""
    names = sorted(x for x in os.listdir(mig_dir) if x.endswith('.sql') and (upto is None or x[:14] <= upto))
    key = (os.path.abspath(mig_dir), upto, tuple((x, os.stat(os.path.join(mig_dir, x)).st_size, os.stat(os.path.join(mig_dir, x)).st_mtime_ns) for x in names))
    if key not in _LAST_BODIES:
        _LAST_BODIES[key] = _last_bodies_read(mig_dir, names)
    return dict(_LAST_BODIES[key])


def prev_version(version, mig_dir=MIGRATIONS):
    """the latest migration version in mig_dir below version (None when there is none)"""
    lower = sorted(x[:14] for x in os.listdir(mig_dir) if x.endswith('.sql') and x[:14] < version)
    return lower[-1] if lower else None


def producer_sets(fp):
    """K-F: FIXTURE_PRODUCERS is either flat {signature: body md5} (one set for every stage: today's meaning) or keyed
    by stage {None: {the folder default}, '<stage>': {...}}, like FIXTURE_BODY. Always returned keyed."""
    fp = dict(fp or {})
    if None in fp or any(isinstance(v, dict) for v in fp.values()):
        return {k: dict(v) for k, v in fp.items()}
    return {None: fp}


def _last_bodies_read(mig_dir, names):
    last = {}
    for f in names:
        s = open(os.path.join(mig_dir, f), encoding='utf-8').read()
        for m in re.finditer(r'(?i)CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:"?public"?\s*\.\s*)?"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\(', s):
            b = re.search(r'(?is)\bAS\s+(\$[A-Za-z_0-9]*\$)(.*?)\1', s[m.end():])
            if b:
                last[m.group(1).lower()] = (f[:14], b.group(2))
    return last


def call_re(name):
    """a call of name: schema-qualified or not, identifiers quoted or not, any spacing; not its own CREATE FUNCTION"""
    return re.compile(r'(?i)(?<!FUNCTION )(?<![\w."])(?:"?public"?\s*\.\s*)?"?' + re.escape(name) + r'"?\s*\(')


SIG_CAST = re.compile(r"'(?:[^']|'')*'\s*::\s*regprocedure\b", re.I)
SIG_ARG = re.compile(r"(?i)\b(to_regprocedure|regprocedure)\s*\(\s*'(?:[^']|'')*'\s*\)")


def signatures_blanked(code):
    """K-5(iii): a quoted signature is not a call: a single-quoted literal followed by ::regprocedure, or the sole
    argument of to_regprocedure( / regprocedure(, is replaced by an empty literal. Any other literal (an EXECUTEd
    'SELECT f(...)') stays scanned."""
    return SIG_ARG.sub(lambda m: m.group(1) + "('')", SIG_CAST.sub("''::regprocedure", code))


HELPER_CALLS = {}   # set below, once TRAPPING is known: {helper: [functions that catch the cancel it reaches]}


def calls(names, text):
    """the names in names that text (comments skipped, quoted signatures blanked) calls, directly or through a helper
    (pg_temp.tool('<name>', ...), pg_temp.lst/getm/all_parts/walk/... as derived from the helper file)"""
    code = signatures_blanked(code_only(text))
    got = {n for n in names if call_re(n).search(code)}
    got |= {m.group(1) for m in re.finditer(r"pg_temp\.tool\(\s*'(\w+)'", code) if m.group(1) in names}
    got |= {m.group(1) for m in re.finditer(r"pg_temp\.as_user\(\s*'[^']*'\s*,\s*'(\w+)'", code) if m.group(1) in names}   # K-7a
    for h, reach in HELPER_CALLS.items():
        if h != 'tool' and re.search(r'pg_temp\.' + h + r'\s*\(', code):
            got |= {n for n in reach if n in names}
    return sorted(got)


def all_bodies(mig_dir=MIGRATIONS):
    """md5 of EVERY function body defined in supabase/migrations/*.sql (every definition, not only the last)"""
    out = set()
    for f in sorted(x for x in os.listdir(mig_dir) if x.endswith('.sql')):
        s = open(os.path.join(mig_dir, f), encoding='utf-8').read()
        for m in re.finditer(r'(?i)CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:"?public"?\s*\.\s*)?"?[A-Za-z_][A-Za-z0-9_]*"?\s*\(', s):
            b = re.search(r'(?is)\bAS\s+(\$[A-Za-z_0-9]*\$)(.*?)\1', s[m.end():])
            if b:
                out.add(md5(b.group(2)))
    return out


INSTALL = re.compile(r'(?is)CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:"?public"?\s*\.\s*)?"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\(')


def strip_installed(t, allowed):
    """K-3: (t with the dollar body of every CREATE FUNCTION whose body md5 is in allowed removed, {name: catches 57014})
    for the functions so installed. Only the text between the dollar tags is removed; everything else stays scanned."""
    out, installed, pos = [], {}, 0
    for m in INSTALL.finditer(t):
        if m.start() < pos:
            continue
        b = re.compile(r'(?is)\bAS\s+(\$[A-Za-z_0-9]*\$)(.*?)\1').search(t, m.end())
        if not b:
            continue
        body = b.group(2)
        if md5(body) in allowed:
            out.append(t[pos:b.start(2)])
            pos = b.end(2)
            installed[m.group(1).lower()] = bool(traps_cancel(body))
    out.append(t[pos:])
    return ''.join(out), installed


def derive_trapping(mig_dir=MIGRATIONS, upto=None):
    """{function name: (version of its last definition, None if its own body catches 57014, else the trapping function
    it calls)} for every function whose LAST body catches 57014 or calls (directly or through others) a function that
    does: the transitive closure over the last bodies (C2, D2). Derived from the bodies, not hand-listed. A name built
    at run time (format('%I'), EXECUTE of a composed string) is not seen."""
    last = last_bodies(mig_dir, upto)
    trap = {n: (v, None) for n, (v, body) in last.items() if traps_cancel(body)}
    grew = True
    while grew:
        grew = False
        for n, (v, body) in sorted(last.items()):
            if n not in trap:
                via = calls(trap, body)
                if via:
                    trap[n] = (v, via[0])
                    grew = True
    return dict(sorted(trap.items()))


TRAPPING = derive_trapping()
HELPER_CALLS.update(derive_helper_calls(HELPERS_TEXT, set(TRAPPING)))
ALLOWED_BODIES = all_bodies()
TRAP_PICK = 'mcp_get_message' if 'mcp_get_message' in TRAPPING else next(iter(TRAPPING))
TRAP_VIA = next((n for n, (_v, via) in TRAPPING.items() if via), None)   # a transitive entry, for the selftest
assert TRAPPING, 'C2: the scan found no function that catches 57014 (it must find the MCP wrappers)'


def literal_lengths(t):
    """the length of every single-quoted literal of t, with -- and /* */ comments skipped (an apostrophe in a comment
    does not open a literal). Dollar-quoted bodies are scanned as code, so a literal inside a DO block is measured."""
    out, i, n = [], 0, len(t)
    while i < n:
        if t.startswith('--', i):
            j = t.find('\n', i)
            i = n if j < 0 else j
        elif t.startswith('/*', i):
            j = t.find('*/', i + 2)
            i = n if j < 0 else j + 2
        elif t[i] == "'":
            j, k = i + 1, 0
            while j < n:
                if t[j] == "'":
                    if t[j + 1:j + 2] == "'":
                        j, k = j + 2, k + 1
                        continue
                    break
                j, k = j + 1, k + 1
            out.append(k)
            i = j + 1
        else:
            i += 1
    return out


# ------------------------------------------------------------------------------------------------ transport readers
def stmt_timeout(raw):
    """'ok' when raw is one 'kt-sql: HTTP 400' answer whose message is ERROR 57014 canceling statement due to statement
    timeout (envelope as recorded in ../backlog-4244/results-2026-11-14.txt:7427); else what was found"""
    lines = raw.replace('\r\n', '\n').split('\n')
    http = [l.strip() for l in lines if l.startswith('kt-sql: HTTP')]
    if http != ['kt-sql: HTTP 400']:
        return f'HTTP lines {http or "none"}'
    try:
        msg = json.loads('\n'.join(l for l in lines if not l.startswith('kt-sql: ')).strip())['message']
    except (ValueError, KeyError, TypeError):
        return 'no JSON error envelope'
    return 'ok' if re.match(r'^(?:Failed to run sql query: )?ERROR:  57014: canceling statement due to statement timeout', msg) else 'other'


SERVER_LOG_PREFIX = 'SERVER-LOG EXTRACT\n'


def extract_headers(raw):
    """B1-c3: the two header lines of a server-log extract after its first line: 'source: <project> <log timestamp>
    <log event id>' and 'call: <calls.log line of the send>'. {} when raw is not an extract."""
    if not raw.startswith(SERVER_LOG_PREFIX):
        return {}
    lines = raw[len(SERVER_LOG_PREFIX):].split('\n')
    return {k: (lines[i][len(k) + 2:].strip() if len(lines) > i and lines[i].startswith(k + ': ') else None)
            for i, k in enumerate(('source', 'call'))}


def server_log_extract(raw, marker):
    """R5: a result read from the server log (ruling F). Accepted input: a file whose first line is exactly
    'SERVER-LOG EXTRACT', then 'source: <project> <log timestamp> <log event id>' and 'call: <calls.log line of the
    send>' (B1-c3; the coordinator records the extract's md5 with the run), then the raw message of the call's final
    RAISE as the server logged it:
    '<marker> {json}', optionally preceded by 'ERROR:  P0001: ' or 'ERROR:  ', with nothing after the JSON but
    whitespace. None when raw is not such a file; otherwise (problem or None, result object)."""
    if not raw.startswith(SERVER_LOG_PREFIX):
        return None
    hd = extract_headers(raw)
    for k in ('source', 'call'):
        if not hd.get(k):
            return f'server-log extract: no {k}: header line (line {2 if k == "source" else 3})', None
    if len(hd['source'].split()) < 3:
        return 'server-log extract: source: needs <project> <log timestamp> <log event id>', None
    body = raw[len(SERVER_LOG_PREFIX):].split('\n', 2)[2]
    t = re.sub(r'^(?:ERROR:\s+(?:P0001:\s+)?)', '', body.strip())
    if not t.startswith(marker + ' '):
        return f'server-log extract: the message is not {marker}: ' + t[:120].replace('\n', ' '), None
    try:
        res, end = json.JSONDecoder().raw_decode(t[len(marker) + 1:])
    except ValueError as e:
        return f'server-log extract: {marker} is not complete JSON ({e})', None
    if t[len(marker) + 1 + end:].strip():
        return 'server-log extract: text follows the JSON', None
    return None, res


def transport(raw, marker):
    """(problem or None, result object): exactly one 'kt-sql: HTTP 400' line; the message is
    'ERROR:  P0001: <marker> {...}' with the JSON closing right before CONTEXT"""
    lines = raw.replace('\r\n', '\n').split('\n')
    http = [l.strip() for l in lines if l.startswith('kt-sql: HTTP')]
    extract = server_log_extract(raw, marker) if not http else None
    if extract is not None:
        return extract
    if http != ['kt-sql: HTTP 400']:
        note = ' (HTTP 200: the call COMMITTED, an incident: stop)' if 'kt-sql: HTTP 200' in http else ''
        return f'transport: expected exactly one "kt-sql: HTTP 400" line, got {http or "none"}{note}', None
    try:
        msg = json.loads('\n'.join(l for l in lines if not l.startswith('kt-sql: ')).strip())['message']
    except (ValueError, KeyError, TypeError):
        return 'transport: no JSON error envelope', None
    m = re.match(r'^(?:Failed to run sql query: )?ERROR:  ([0-9A-Z]{5}): ', msg)
    if not m:
        return 'transport: the message does not start with an ERROR and its SQLSTATE', None
    if m.group(1) != 'P0001':
        return f'transport: SQLSTATE {m.group(1)} (only P0001, the stage RAISE, is a result)', None
    rest = msg[m.end():]
    if not rest.startswith(marker + ' '):
        return 'transport: the message is not ' + marker + ': ' + rest[:160].replace('\n', ' '), None
    try:
        res, end = json.JSONDecoder().raw_decode(rest[len(marker) + 1:])
    except ValueError as e:
        return f'transport: {marker} is not complete JSON ({e})', None
    if not rest[len(marker) + 1 + end:].startswith('\nCONTEXT:'):
        return 'transport: the JSON does not close right before CONTEXT', None
    return None, res


# ------------------------------------------------------------------------------------------------ the kit
class Kit:
    def __init__(self, here, rel, version, label, tag, result_marker, file_prefix, model, unit_body, what, readme_parts,
                 static_checks=None, migration_exists=None, dbwide_bodies=None, extra_classes=None, generated_bodies=(),
                 declared_mutants=(), mig_dir=MIGRATIONS, trapping_upto=None):
        self.here, self.rel, self.version, self.label, self.tag = here, rel, version, label, tag
        self.result_marker, self.file_prefix, self.M, self.unit_body = result_marker, file_prefix, model, unit_body
        self.what, self.readme_parts = what, readme_parts
        # C2: units declared as calling a deployed function that catches 57014 ({unit: [function names]})
        self.calls_trapping = dict(getattr(model, 'CALLS_TRAPPING', {}))
        # Q9: units that call a database-wide function, and the count query that must read 0 before the call
        self.dbwide = dict(getattr(model, 'DBWIDE_CALLS', {}))
        self.dbwide_sql = dict(getattr(model, 'DBWIDE_COUNT_SQL', {}))
        # D3: the md5 of the body each count was derived from, and the body the folder will deploy (given by the folder)
        self.dbwide_src_md5 = dict(getattr(model, 'DBWIDE_SOURCE_MD5', {}))
        self.dbwide_bodies = dict(dbwide_bodies or {})
        # C6: the static ids' implementing checks, and whether the migration file exists yet
        self._args = dict(here=here, rel=rel, version=version, label=label, tag=tag, result_marker=result_marker,
                          file_prefix=file_prefix, model=model, unit_body=unit_body, what=what, readme_parts=readme_parts,
                          static_checks=static_checks, migration_exists=migration_exists, dbwide_bodies=dbwide_bodies,
                          extra_classes=extra_classes, generated_bodies=generated_bodies, declared_mutants=declared_mutants,
                          mig_dir=mig_dir, trapping_upto=trapping_upto)
        self.static_checks = dict(static_checks or {})
        self.migration_exists = migration_exists
        self.STAGES = list(model.STAGES)
        # the fixture section, the rollback part, the ledger preconditions (ruling "fixture section, rollback part,
        # scaffold flag"); every input from the model, with the scaffold defaults
        fb = getattr(model, 'FIXTURE_BODY', None)
        self.fixture_body = fb if isinstance(fb, dict) else {None: fb or FIXTURE_PLACEHOLDER}
        self.fixture_body.setdefault(None, FIXTURE_PLACEHOLDER)
        # K-F: one producer set per stage (keyed form) or one for every stage (flat form); fixture_producers is the default
        self.producer_sets = producer_sets(getattr(model, 'FIXTURE_PRODUCERS', {}))
        self.fixture_producers = dict(self.producer_sets.get(None, {}))
        self.direct_tables = dict(getattr(model, 'DIRECT_TABLES', {}))
        self.fixture_copies = dict(getattr(model, 'FIXTURE_COPIES', {}))
        # K-G: declared mutant copies for the unit slot {name: (source copy name, [(old, new), ...], md5 of the mutant text)}
        self.ucopy_mutants = dict(getattr(model, 'UCOPY_MUTANTS', None) or {})
        # K-H: declared race-session stages {stage: {'expect': 'proceeds' | 'times_out', 'hold_ms': ..., 'lock_timeout': ...}}
        # and the committed race setup's fingerprint {'fingerprint_sql': <expression>, 'value': <md5 the setup printed>}
        self.races = dict(getattr(model, 'RACES', None) or {})
        self.race_setup = dict(getattr(model, 'RACE_SETUP', None) or {})
        self.fixture_calls_trapping = dict(getattr(model, 'FIXTURE_CALLS_TRAPPING', {}))
        self.fixture_tables = dict(getattr(model, 'FIXTURE_TABLES', {}))
        self.fingerprint_objects = list(getattr(model, 'FINGERPRINT_OBJECTS', []))
        self.rollback_sql = dict(getattr(model, 'ROLLBACK_SQL', {}))
        self.requires_ledger = dict(getattr(model, 'REQUIRES_LEDGER', {}))
        self.excludes_ledger = dict(getattr(model, 'EXCLUDES_LEDGER', {}))
        self.fixture_cost_ms = dict(getattr(model, 'FIXTURE_COST_MS', {}))
        # K-E: declared fragments {file: {'kind': 'foreign' | 'eligible', 'stages': [...]}}; a fragment file the model does
        # not declare is checked as before (dryrun-foreign-rows.sql, kind 'foreign', f.2 only)
        self.fragments = {f: dict(d) for f, d in dict(getattr(model, 'FRAGMENTS', None) or {}).items()}
        self.mig_dir = mig_dir
        # the fixture helpers come from the kit only (the model may not supply them)
        self.helpers_text = getattr(model, '_KIT_HELPERS_TEXT_FOR_SELFTEST', None) or HELPERS_TEXT
        self.helpers_override = getattr(model, 'HELPERS', None) is not None
        self.helper_calls = derive_helper_calls(HELPERS_TEXT, set(derive_trapping(mig_dir, trapping_upto or version)))
        assert set(model.STAGE_UNITS) == set(self.STAGES) | {'static'}, sorted(set(model.STAGE_UNITS) ^ (set(self.STAGES) | {'static'}))
        self.REFUSE_HOSTED = ("  IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = ('53a38518' || '7695375e2e8695625a20a77a')) THEN   /*REFUSE:hosted*/\n"
                              f"    RAISE EXCEPTION '{label} refuses to run: the hosted test database (its marker is present); this stage is for the dry-run database only';\n"
                              "  END IF;\n")
        self.GUARD_DO, self.STAGE_DO = f'DO $guard{tag}$', f'DO $stage{tag}$'
        self.HARNESSES = self.build()
        self.MODE_OF = {f: m for s in self.STAGES for f, m in self.files_of(s).items()}
        self.STAGE_OF_MODE = {m: s for s in self.STAGES for m in self.files_of(s).values()}
        self.MODES = list(self.STAGE_OF_MODE)
        # K-5(v): the functions that catch the cancel, as of this folder's own version (a later migration does not
        # change an earlier folder's list or README); the allowed bodies stay every body of every migration
        self.trapping = derive_trapping(mig_dir, trapping_upto or version)
        allowed_all = all_bodies(mig_dir)
        # K-3 / K-3b: function bodies a stage may install: every body in the migrations, and every body the folder
        # generates, EXCEPT a generated body that catches the cancel and is neither a migration body nor a declared
        # mutant (source body in the migrations, mutant body) whose source catches it with the same conditions: a
        # mutant may never add a handler
        mut = {md5(b): src for src, b in declared_mutants}
        self.generated_problems = []
        ok_gen = set()
        for b in generated_bodies:
            h = md5(b)
            if h in allowed_all or not traps_cancel(b):
                ok_gen.add(h)
            elif h in mut and md5(mut[h]) in allowed_all and sorted(traps_cancel(mut[h])) == sorted(traps_cancel(b)):
                ok_gen.add(h)
            else:
                self.generated_problems.append(f'K-3b: a generated body ({h}) catches 57014 and is neither a migration body nor a declared '
                                               'mutant whose source catches it the same way')
        self.allowed_bodies = allowed_all | ok_gen
        # K-5(iv): EXECUTEd texts that are a migration file, or this folder's own apply / rollback file, may hold a SET
        # without LOCAL (SET ROLE / RESET ROLE); the statement_timeout and transaction-control checks still apply
        # (compared as executed_texts() returns them: comments removed)
        texts = [open(os.path.join(mig_dir, x), encoding='utf-8').read() for x in os.listdir(mig_dir) if x.endswith('.sql')]
        texts += [open(os.path.join(here, f), encoding='utf-8').read() for f in (extra_classes or {}) if os.path.exists(os.path.join(here, f))]
        # K-G: a UCOPY slot carries a file without its trailing whitespace; that text is the same known file
        self.exec_files = {md5(code_only(x)) for x in texts} | {md5(code_only(x.rstrip())) for x in texts}
        # the folder's other .sql files (apply and rollback files commit by design)
        self.extra_classes = dict(extra_classes or {})
        self.CALL_CLASSES = {**{f: 'rolled_back' for f in self.HARNESSES if '/' not in f}, **self.extra_classes}

    # ---------------------------------------------------------------------------------------- stage data
    def files_of(self, stage):
        """{relative file: mode} of one stage"""
        if is_race(stage):
            return {f'races/{stage}-a.sql': f'{stage}-a', f'races/{stage}-b.sql': f'{stage}-b'}
        return {f'{self.file_prefix}{stage}.sql': stage}

    def units_of(self, stage, stage_units=None):
        su = self.M.STAGE_UNITS if stage_units is None else stage_units
        return list(su[stage]) + ([self.M.NEG] if is_mutants(stage) else [])

    def flags(self, uid):
        return self.M.PLANNED[uid][3] if uid in self.M.PLANNED else ()

    def estimate_ms(self, stage, stage_units=None):
        su = self.M.STAGE_UNITS if stage_units is None else stage_units
        est = OVERHEAD_MS + int(self.fixture_cost_ms.get(stage, 0)) + sum(COST_MS[self.M.PLANNED[u][2]] for u in su[stage] if u in self.M.PLANNED)
        if is_mutants(stage):
            est += COST_MS['S']   # the negative control
        if 'apply' in self.M.STAGE_LOCKS[stage] or any('in_call_apply' in self.flags(u) for u in su[stage]):
            est += APPLY_MS
        if is_race(stage):
            est += RACE_HOLD_MS
        return est

    def answer(self, stage, measured=None):
        """ruling F: whether a hosted call of this stage expects its answer"""
        ms = dict(getattr(self.M, 'MEASURED_MS', {}) if measured is None else measured).get(stage)
        ms = ms[0] if isinstance(ms, (tuple, list)) else ms
        if self.stage_class(stage) == 'DRY-RUN ONLY':
            return 'n/a'
        if ms is None:
            return 'unknown (unmeasured)'
        return 'expected' if ms <= ANSWER_EXPECTED_MAX_DRYRUN_MS else 'read from the server log'

    def answer_problems(self, h=None, measured=None, unsplittable=None):
        """R5: each MEASURED_MS entry is (ms, calls.log line, sent md5); a hosted-bound stage whose text has real units (no
        placeholder) and no measurement fails"""
        h = self.HARNESSES if h is None else h
        meas = dict(getattr(self.M, 'MEASURED_MS', {}) if measured is None else measured)
        p = []
        for s, e in meas.items():
            if not (isinstance(e, (tuple, list)) and len(e) == 3 and isinstance(e[0], int) and isinstance(e[1], str) and e[1].strip()
                    and isinstance(e[2], str) and re.fullmatch(r'[0-9a-f]{32}', e[2])):
                p.append(f'answer: MEASURED_MS[{s!r}] is not (ms, calls.log line, sent md5)')
        unsplit = dict(getattr(self.M, 'UNSPLITTABLE', {}) if unsplittable is None else unsplittable)
        for s in self.STAGES:
            if self.stage_class(s) == 'DRY-RUN ONLY':
                continue
            e = meas.get(s)
            ms = e[0] if isinstance(e, (tuple, list)) and e else e
            fxe = dict(getattr(self.M, 'MEASURED_FIXTURE_MS', {})).get(s)
            fxms = fxe[0] if isinstance(fxe, (tuple, list)) and fxe else fxe
            if (isinstance(ms, int) and ms > ANSWER_EXPECTED_MAX_DRYRUN_MS and isinstance(fxms, int) and fxms >= ANSWER_EXPECTED_MAX_DRYRUN_MS
                    and 'fixture cost' not in str(unsplit.get(s, ''))):
                p.append(f'answer: {s} measured {ms} ms and its fixture alone {fxms} ms: splitting cannot help; declare it UNSPLITTABLE '
                         '("fixture cost") or make the fixture smaller')
            elif isinstance(ms, int) and ms > ANSWER_EXPECTED_MAX_DRYRUN_MS and not str(unsplit.get(s, '')).strip():
                p.append(f'answer: {s} measured {ms} ms on the dry-run database, over {ANSWER_EXPECTED_MAX_DRYRUN_MS} ms: split it, '
                         'or declare it UNSPLITTABLE with a reason')
            texts = [h[f] for f in self.files_of(s) if f in h]
            if texts and not any("'PLACEHOLDER'" in t for t in texts) and s not in meas:
                p.append(f'answer: {s} has real units and no measured dry-run time (ruling F)')
        return p

    def stage_class(self, stage, stage_units=None):
        """the class of the stage's call on the hosted test database (coordinator ruling D)"""
        su = self.M.STAGE_UNITS if stage_units is None else stage_units
        if stage in self.M.DRY_RUN_ONLY_BY_RULING or any('drops_trigger' in self.flags(u) for u in su[stage]):
            return 'DRY-RUN ONLY'
        if is_race(stage):
            return '3'   # two-session race
        if 'apply' in self.M.STAGE_LOCKS[stage] or any('in_call_apply' in self.flags(u) for u in su[stage]):
            return '3'   # an in-call rollback/apply holds table locks to the final RAISE
        if self.M.STAGE_LOCKS[stage] == ['reads']:
            return '1'
        if any(u in self.dbwide for u in su[stage]):
            return '3-then-2'   # a database-wide call behind its zero-count precondition (coordinator ruling)
        return '2'

    # ---------------------------------------------------------------------------------------- the stage text
    def guard(self, dry_run_only):
        lb = self.label
        marker = (self.REFUSE_HOSTED + f"""  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {NAS_MARKER}) THEN
    RAISE EXCEPTION '{lb} refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)';
  END IF;
""") if dry_run_only else f"""  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN
    RAISE EXCEPTION '{lb} refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
"""
        return f"""DO $guard{self.tag}$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION '{lb} refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
{marker}END
$guard{self.tag}$;
"""

    @staticmethod
    def cut_check(label):
        return f"""  IF NOT cut AND clock_timestamp() - now() > interval '{CUT_AFTER_S} seconds' THEN   /*CUT:check*/
    cut := true;
    r := r || jsonb_build_object('cut', jsonb_build_object('before', '{label}', 'elapsed_ms', round(extract(epoch FROM clock_timestamp() - now()) * 1000)::int));
  END IF;
"""

    def unit(self, uid, marker='UNIT', race=None):
        """one unit of work: the cut check, then (unless cut) the unit in its own subtransaction, undone; its record
        carries res and ms. QUERY_CANCELED (57014) is not caught by WHEN OTHERS: the statement bound ends the call.
        A unit declared as calling a 57014-catching function also records that function's outcome (wo); a unit that
        calls a database-wide function first counts other owners' rows it could act on and does not call it unless
        that count is 0 (the record carries the count as a number only)."""
        pre, post = '', ''
        body = self.unit_body.get(uid, self.unit_body[None]) if isinstance(self.unit_body, dict) else self.unit_body
        if '/*UCOPY:' in body:
            body = self.expand_ucopy(body)
        if uid in self.calls_trapping:
            pre += '    wo := NULL;\n'
            post += ", 'wrapper_outcome', wo"
        if uid in self.dbwide:
            fn = self.dbwide[uid]
            body = (f"      n_other := ({self.dbwide_sql[fn]});   /*PRECOND:{fn}*/\n"
                    "      IF n_other > 0 THEN\n"
                    f"        res := 'NOT_CALLED_OTHER_OWNERS_ROWS';\n"
                    "      ELSE\n" + ''.join('  ' + l + '\n' for l in body.splitlines()) + "      END IF;\n")
            pre += '    n_other := NULL;\n'
            post += ", 'other_owners_rows', n_other"
        if race:   # K-H: (stage, 's1' | 's2') of a declared race-session stage
            st, sess = race
            body = self.race_wrap(st, sess, body)
            pre += '    r_ov := false;\n    r_w := NULL;\n    r_st := NULL;\n'
            post += (f", 'race', jsonb_build_object('session', '{sess}', 'overlap', r_ov, "
                     + ("'arrived_ms', r_w, 'hold_ms', " + str(RACE_EXPECT[self.race_spec(st)['expect']][0]) if sess == 's1'
                        else "'waited_ms', r_w, 'sqlstate', r_st, 'expect', '" + self.race_spec(st)['expect'] + "'") + ')')
        return f"""  -- {uid}
{self.cut_check(uid)}  IF cut OR NOT fx_ok THEN
    r := r || jsonb_build_object('unit:{uid}', jsonb_build_object('not_run', true, 'reason',
                CASE WHEN cut THEN 'cut' WHEN na THEN 'not_applicable' ELSE 'fixture_failed' END));
  ELSE
    t_u := clock_timestamp();
    res := NULL;
{pre}    BEGIN   /*{marker}:{uid}*/
{body}      RAISE EXCEPTION 'undo-unit';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM <> 'undo-unit' THEN res := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300); END IF;
    END;
    r := r || jsonb_build_object('unit:{uid}', jsonb_build_object('res', res, 'ms', round(extract(epoch FROM clock_timestamp() - t_u) * 1000)::int{post}));
  END IF;
"""

    def header(self, name, stage, mode, cls, est, what):
        locks = '; '.join(self.M.LOCKS[k] for k in self.M.STAGE_LOCKS[stage])
        return f"""-- {name} (generated by {self.rel}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a rollback and must never be run on production.
-- {self.readme_parts['header_id']} ({self.version}), stage {stage}, call {mode}: {what}
-- SCAFFOLD: each unit below is a placeholder until this stage is built; its report reads NOT OK until then.
-- Hosted test database: {CLASS_TEXT[cls]}.
-- Estimated dry-run time {est} ms (budget {STAGE_BUDGET_MS} ms; UNMEASURED).
-- Bounds (error-level only): statement_timeout {GUARD_BOUND_S}s for the guard and {STAGE_BOUND_S}s for the stage statement
-- (a statement past it is cancelled with 57014: the call rolls back and that error is the answer); no unit starts after
-- {CUT_AFTER_S} s of the call; the rollback part and the final RAISE run after a cut. lock_timeout 3s.
-- Locks until the call ends: {locks}.
-- ONE call that ends in RAISE {self.result_marker}, so nothing persists. Read with: gen.py report <out> {mode}
"""

    # ---------------------------------------------------------------- fixture section, fingerprints, rollback part
    def fp0_sql(self):
        """FP0: a catalogue fingerprint of FINGERPRINT_OBJECTS ('function:<signature>' or 'table:<schema.name>')"""
        parts = []
        for o in self.fingerprint_objects:
            kind, _, name = o.partition(':')
            if kind == 'function':
                parts.append(f"""coalesce((SELECT md5(p.prosrc) || p.proowner::regrole::text || p.prosecdef::text || coalesce(p.proacl::text, '')
                FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{name}')), '(absent {md5(o)})')""")
            else:
                parts.append(f"""coalesce((SELECT coalesce(c.relacl::text, '') || ';' || c.relrowsecurity::text
                || ';' || coalesce((SELECT string_agg(a.attname::text || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod) || ' ' || a.attnotnull::text, ',' ORDER BY a.attnum)
                                    FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), '')
                || ';' || coalesce((SELECT string_agg(k.conname::text || '=' || pg_catalog.pg_get_constraintdef(k.oid), ',' ORDER BY k.conname::text COLLATE "C")
                                    FROM pg_catalog.pg_constraint k WHERE k.conrelid = c.oid), '')
                || ';' || coalesce((SELECT string_agg(y.polname::text || '=' || coalesce(pg_catalog.pg_get_expr(y.polqual, y.polrelid), '') || y.polroles::text, ',' ORDER BY y.polname::text COLLATE "C")
                                    FROM pg_catalog.pg_policy y WHERE y.polrelid = c.oid), '')
                || ';' || coalesce((SELECT string_agg(t.tgname::text || t.tgenabled::text, ',' ORDER BY t.tgname::text COLLATE "C")
                                    FROM pg_catalog.pg_trigger t WHERE t.tgrelid = c.oid AND NOT t.tgisinternal), '')
                FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('{name}')), '(absent {md5(o)})')""")
        return "md5(concat_ws('|',\n      " + ',\n      '.join(parts) + '))' if parts else "'PLACEHOLDER'"

    def fp1_sql(self):
        """FP1: a data fingerprint of the fixture's rows: FIXTURE_TABLES {table: owner column}, rows of fx_owners only"""
        parts = [f"(SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text COLLATE \"C\"), '')) FROM {t} x WHERE x.{col} = ANY (fx_owners))"
                 for t, col in sorted(self.fixture_tables.items())]
        return "md5(concat_ws('|', " + ', '.join(parts) + '))' if parts else "md5('')"

    def copy_text(self, name):
        """FIXTURE_COPIES[name] = (migration file, start anchor, end anchor, md5 of the anchored text, {old: new}): the
        statement taken from the migration by anchor (each anchor once), md5-checked, then the named substitutions (each
        once). Raises ValueError when anything does not match."""
        f, a, b, want, subs = self.fixture_copies[name]
        t = open(self.copy_source_path(f), encoding='utf-8').read()
        if t.count(a) != 1:
            raise ValueError(f'copy {name}: start anchor matches {t.count(a)} times in {f}')
        i = t.index(a)
        j = t.find(b, i + len(a))
        if j < 0 or t.count(b, i) < 1:
            raise ValueError(f'copy {name}: end anchor not found after the start in {f}')
        text = t[i:j + len(b)]
        if md5(text) != want:
            raise ValueError(f'copy {name}: the anchored text in {f} has md5 {md5(text)}, not {want}')
        for old, new in subs.items():
            if text.count(old) != 1:
                raise ValueError(f'copy {name}: substitution {old!r} matches {text.count(old)} times')
            text = text.replace(old, new)
        return text

    # ---------------------------------------------------------------- K-G: the unit copy slot and the fp1b guard
    def own_rollback_file(self):
        return f'rollback-{self.version}.sql'

    # ---------------------------------------------------------------- K-H: the race handshake
    def race_spec(self, stage):
        return self.races.get(stage) if is_race(stage) else None

    @staticmethod
    def race_key(stage, sess):
        """the derived advisory key of one session of a race: hashtextextended('fx4271-race-<race id>-s1|s2', 0)"""
        return f"hashtextextended('fx4271-race-{stage[len('races-'):]}-{sess}', 0)"

    @staticmethod
    def race_probe(key):
        """another backend holds the transaction-level advisory lock key (a bigint key: classid high, objid low, objsubid 1)"""
        return ("EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.granted AND l.pid <> pg_catalog.pg_backend_pid()"
                f" AND l.objsubid = 1 AND ((l.classid::bigint << 32) | l.objid::bigint) = {key})")

    def race_wrap(self, stage, sess, body):
        """session 1 (the hold unit): its row locks (the body), its key, the poll for session 2's key, the hold; session 2:
        its key, session 1's key held by another backend or overlap false, then the racing body under the race's
        lock_timeout, timed, a lock timeout (55P03) recorded"""
        sp = self.race_spec(stage)
        hold, lt, _w = RACE_EXPECT[sp['expect']]
        ind = ''.join('  ' + l + '\n' for l in body.splitlines())
        if sess == 's1':
            return (body + f"      PERFORM pg_advisory_xact_lock({self.race_key(stage, 's1')});   /*RACE:s1*/\n"
                    "      t_h := clock_timestamp();\n      LOOP\n"
                    f"        r_ov := {self.race_probe(self.race_key(stage, 's2'))};\n"
                    f"        EXIT WHEN r_ov OR clock_timestamp() - t_h > interval '{RACE_WAIT_S} seconds';\n"
                    f"        PERFORM pg_sleep({RACE_POLL_S});\n      END LOOP;\n"
                    "      r_w := round(extract(epoch FROM clock_timestamp() - t_h) * 1000)::int;\n"
                    f"      IF r_ov THEN\n        PERFORM pg_sleep({hold / 1000:g});\n      END IF;\n")
        return (f"      PERFORM pg_advisory_xact_lock({self.race_key(stage, 's2')});   /*RACE:s2*/\n"
                f"      r_ov := {self.race_probe(self.race_key(stage, 's1'))};\n"
                "      IF r_ov THEN\n"
                f"        PERFORM set_config('lock_timeout', '{lt}', true);\n        t_h := clock_timestamp();\n        BEGIN\n"
                + ''.join('  ' + l + '\n' for l in ind.splitlines())
                + "          r_st := 'ok';\n        EXCEPTION WHEN lock_not_available THEN\n          r_st := SQLSTATE;\n        END;\n"
                "        r_w := round(extract(epoch FROM clock_timestamp() - t_h) * 1000)::int;\n      END IF;\n")

    def race_setup_check(self, stage):
        """SETUP_CHANGED guard: the pair recomputes the committed setup's fingerprint and stops on a mismatch"""
        if not self.race_spec(stage):
            return ''
        fp, want = self.race_setup.get('fingerprint_sql', 'NULL::text'), self.race_setup.get('value', 'UNRUN')
        return (f"  IF NOT na AND ({fp}) IS DISTINCT FROM '{want}' THEN   /*RACE:setup*/\n    na := true;\n"
                f"    r := r || jsonb_build_object('not_applicable', 'SETUP_CHANGED: the race setup fingerprint is ' || coalesce(({fp}), 'none') || ', not {want}');\n  END IF;\n")

    def race_problems(self, f, stage, t_scan):
        """K-H: advisory transaction locks and pg_locks only in a declared race-session stage, only with the derived keys;
        a declared race file carries its handshake, the idle bound and the setup check"""
        p, c = [], code_only(t_scan)
        sp = self.race_spec(stage)
        if not sp:
            if ADV_XACT_RE.search(c) or PG_LOCKS_RE.search(c):
                p.append(f'{f}: F3: an advisory lock or a pg_locks read outside a declared race-session stage (RACES)')
            return p
        sess = 's1' if f.endswith('-a.sql') else 's2'
        if f'/*RACE:{sess}*/' not in t_scan or '/*RACE:setup*/' not in t_scan or f"SET LOCAL idle_in_transaction_session_timeout = '{RACE_IDLE}';" not in t_scan:
            p.append(f'{f}: K-H: a race file without the handshake ({sess}), the idle bound or the setup check')
        want = f'pg_advisory_xact_lock({self.race_key(stage, sess)})'
        if len(ADV_XACT_RE.findall(c)) != 1 or c.count(want) != 1:
            p.append(f'{f}: K-H: an advisory key that is not the derived one ({want})')
        return p

    def own_apply_file(self):
        """K-H: the folder's own apply file (the migration text plus its ledger row), a third whole-copy source"""
        return f'apply-{self.version}.sql'

    def own_migration_file(self):
        """the folder's own migration file name (in mig_dir), or None"""
        own = sorted(x for x in os.listdir(self.mig_dir) if x.endswith('.sql') and x.startswith(self.version + '_'))
        return own[0] if own else None

    def copy_source_path(self, f):
        """a copy's source: a migration file, or (only) the folder's own rollback or apply file, which live in the folder"""
        if f in (self.own_rollback_file(), self.own_apply_file()) and not os.path.exists(os.path.join(self.mig_dir, f)):
            return os.path.join(self.here, f)
        return os.path.join(self.mig_dir, f)

    def whole_copy_problem(self, name):
        """None when FIXTURE_COPIES[name] is the folder's own migration, rollback or (K-H) apply file copied whole (start
        anchor at offset 0, only trailing whitespace left out, no substitution); else why not"""
        if name not in self.fixture_copies:
            return f'{name} is not a FIXTURE_COPIES entry'
        f, a, _b, _want, subs = self.fixture_copies[name]
        if f not in (self.own_migration_file(), self.own_rollback_file(), self.own_apply_file()):
            return f"copy {name} is taken from {f}, not the folder's own migration, rollback or apply file"
        try:
            text = self.copy_text(name)
        except ValueError as e:
            return str(e)
        whole = open(self.copy_source_path(f), encoding='utf-8').read()
        if subs or not whole.startswith(text) or whole[len(text):].strip():
            return f'copy {name} is not the whole file {f} (start at offset 0, only trailing whitespace left out, no substitution)'
        return None

    def ucopy_text(self, name, _seen=()):
        """the text a slot named name must carry: a whole own copy, or a declared mutant of one (each edit's anchor
        matched exactly once in its source, the result md5-pinned). Raises ValueError."""
        if name in self.ucopy_mutants:
            if name in _seen:
                raise ValueError(f'UCOPY: mutant copy {name} refers to itself')
            src, edits, want = self.ucopy_mutants[name]
            text = self.ucopy_text(src, _seen + (name,))
            if not edits:
                raise ValueError(f'UCOPY: mutant copy {name} declares no edit')
            for old, new in edits:
                if text.count(old) != 1:
                    raise ValueError(f'UCOPY: mutant copy {name}: anchor {old[:60]!r} matches {text.count(old)} times')
                text = text.replace(old, new, 1)
            if md5(text) != want:
                raise ValueError(f'UCOPY: mutant copy {name} has md5 {md5(text)}, not the declared {want}')
        else:
            why = self.whole_copy_problem(name)
            if why:
                raise ValueError(f'UCOPY: {why}')
            text = self.copy_text(name)
        if UCOPY_TAG in text:
            raise ValueError(f'UCOPY: the tag {UCOPY_TAG} occurs in copy {name}')
        return text

    def ucopy_source_file(self, name, _seen=()):
        """the source file of a copy or of the copy a declared mutant is made from"""
        while name in self.ucopy_mutants and name not in _seen:
            _seen += (name,)
            name = self.ucopy_mutants[name][0]
        return self.fixture_copies[name][0] if name in self.fixture_copies else None

    def expand_ucopy(self, body):
        """each bare '/*UCOPY:<name>*/' marker of a unit body becomes the slot statement with its pinned text; a name
        that has no text stays a bare marker (check reads it red)"""
        def rep(m):
            try:
                return f'/*UCOPY:{m.group(1)}*/ EXECUTE {UCOPY_TAG}{self.ucopy_text(m.group(1))}{UCOPY_TAG}; /*UCOPY:end*/'
            except (ValueError, OSError):
                return m.group(0)
        return UCOPY_BARE.sub(rep, body)

    def slot_problems(self, f, t, t_full=None):
        """(problems, t with every well-formed slot region blanked): each slot names a declared copy (an own whole copy or
        a declared mutant), carries exactly its text, and sits inside a unit; no marker outside the form; a unit holding
        a slot catches around it only raise_exception, SQLSTATE 'P0001' or unique_violation (no WHEN OTHERS but the
        kit's undo handler). The slot texts are compared on t_full (the stage text as generated); the structure is read
        and blanked on t (the text with the installed allowed bodies stripped, K-5)"""
        p, spans = [], []
        t_full = t if t_full is None else t_full
        full = [(m.group(1), m.group(2)) for m in UCOPY_RE.finditer(t_full)]
        blocks = self.unit_blocks(t)
        slot_units = {u for u, b in blocks if UCOPY_RE.search(b)}
        inside = lambda i, j: any(b.find(t[i:j]) >= 0 for u, b in blocks if u in slot_units)
        for i, m in enumerate(UCOPY_RE.finditer(t)):
            name, got = (full[i] if i < len(full) and full[i][0] == m.group(1) else (m.group(1), m.group(2)))
            spans.append((m.start(), m.end()))
            try:
                want = self.ucopy_text(name)
            except (ValueError, OSError) as e:
                if name not in self.fixture_copies and name not in self.ucopy_mutants:
                    p.append(f'{f}: UCOPY: slot {name} is not a declared copy (FIXTURE_COPIES or UCOPY_MUTANTS)')
                else:
                    p.append(f'{f}: {e}')
                continue
            if got != want:
                p.append(f'{f}: UCOPY: the text in slot {name} differs from its pinned copy (md5 {md5(got)}, pinned {md5(want)})')
            if not inside(m.start(), m.end()):
                p.append(f'{f}: UCOPY: slot {name} is not inside a unit')
        n_open = len(re.findall(r'/\*UCOPY:(?!end\*/)\w+\*/', t))
        if n_open != len(spans) or t.count('/*UCOPY:end*/') != len(spans) or len(full) != len(spans):
            p.append(f'{f}: UCOPY: a slot marker outside the form /*UCOPY:<name>*/ EXECUTE $uc$<copy>$uc$; /*UCOPY:end*/')
        out, pos = [], 0
        for a, b in spans:
            out.append(t[pos:a] + ' ')
            pos = b
        out.append(t[pos:])
        tb = ''.join(out)
        for u, b in self.unit_blocks(tb):
            if u not in slot_units:
                continue
            cb = code_only(b)
            n_oth = len(re.findall(r'(?i)\bWHEN\s+OTHERS\b', cb))
            if n_oth != 1:
                p.append(f"{f}: C1: unit {u} holds a UCOPY slot and {n_oth - 1} WHEN OTHERS handler(s) besides the kit's undo")
            for m in UCOPY_HANDLER_CLAUSE.finditer(cb):   # K-H: every clause of every handler, not only the first
                cond = ' '.join(m.group(1).split())
                if cond.upper() != 'OTHERS' and not UCOPY_HANDLER_OK.match(cond):
                    p.append(f"{f}: C1: unit {u} holds a UCOPY slot and catches {cond[:60]!r} (only raise_exception, SQLSTATE 'P0001', unique_violation)")
        return p, tb

    def copies_own_migration(self, stage):
        """the stage's fixture (COPY) or one of its units (UCOPY) holds a copy of the folder's own migration file"""
        own = self.own_migration_file()
        if not own:
            return False
        body = self.fixture_body.get(stage, self.fixture_body[None])
        own = {own, self.own_apply_file()}   # K-H: an apply copy holds the migration text too
        if any(f'/*COPY:{n}*/' in body and d[0] in own for n, d in self.fixture_copies.items()):
            return True
        ub = lambda u: self.unit_body.get(u, self.unit_body[None]) if isinstance(self.unit_body, dict) else self.unit_body
        for u in (self.M.STAGE_UNITS.get(stage, []) if hasattr(self.M, 'STAGE_UNITS') else []):
            for m in UCOPY_MARK.finditer(ub(u)):
                if self.ucopy_source_file(m.group(1)) in own:
                    return True
        return False

    def fp1b_guarded(self, stage):
        """K-G part 2: derived, never typed: the stage's fixture can lack a FIXTURE_TABLES table (EXCLUDES_LEDGER
        non-empty, or its fixture or units copy the folder's own migration)"""
        return bool(self.excludes_ledger.get(stage)) or self.copies_own_migration(stage)

    def fixture_text(self, stage):
        body = self.fixture_body.get(stage, self.fixture_body[None])
        for name in self.fixture_copies:
            mk = f'/*COPY:{name}*/'
            if mk in body:
                body = body.replace(mk, f'{mk}\n{self.copy_text(name)}\n/*COPY:end*/', 1)
        return body

    def producers_for(self, stage):
        """K-F: the producer set the fixture of this stage asserts (its own, else the folder default)"""
        return dict(self.producer_sets.get(stage, self.producer_sets.get(None, {})))

    def producer_upto(self, key, excludes=None, version=None):
        """K-F: the migration version a producer set is derived at: the folder's version, or, for a stage whose
        EXCLUDES_LEDGER names the folder's version (it starts from the layout before it), the version just before it"""
        exc = self.excludes_ledger if excludes is None else excludes
        v = self.version if version is None else version
        return prev_version(v, self.mig_dir) if key is not None and v in exc.get(key, []) else v

    def producer_pin_problems(self, sets=None, excludes=None, version=None):
        """K-F: every declared pin equals the derivation from the frozen migration files (last_bodies up to the set's
        version); a stage-keyed set names a stage of the model"""
        if sets is None and excludes is None and version is None and getattr(self, '_pin_problems', None) is not None:
            return list(self._pin_problems)
        ps = self.producer_sets if sets is None else producer_sets(sets)
        p = [f'K-F: FIXTURE_PRODUCERS names a stage that does not exist: {k!r}' for k in ps if k is not None and k not in self.STAGES]
        for k, pins in ps.items():
            if k is not None and k not in self.STAGES:
                continue
            upto = self.producer_upto(k, excludes, version)
            lb = last_bodies(self.mig_dir, upto) if upto else {}
            for sig, want in sorted(pins.items()):
                m = re.match(r'\s*(?:"?public"?\s*\.\s*)?"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\(', sig)
                got = lb.get(m.group(1).lower()) if m else None
                if got is None:
                    p.append(f'K-F: FIXTURE_PRODUCERS[{k!r}] {sig}: no definition in the migrations up to {upto}')
                elif md5(got[1]) != want:
                    p.append(f'K-F: FIXTURE_PRODUCERS[{k!r}] {sig} is pinned at {want}, which differs from the derivation '
                             f'(last_bodies up to {upto}: {md5(got[1])}, defined at {got[0]})')
        if sets is None and excludes is None and version is None:
            self._pin_problems = list(p)
        return p

    def ledger_check(self, stage):
        req, exc = self.requires_ledger.get(stage, []), self.excludes_ledger.get(stage, [])
        if not req and not exc:
            return ''
        conds = [f"NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{v}')" for v in req]
        conds += [f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{v}')" for v in exc]
        why = ', '.join([f'requires {v}' for v in req] + [f'excludes {v}' for v in exc])
        return (f"  IF {' OR '.join(conds)} THEN   /*LEDGER:check*/\n"
                f"    na := true;\n    r := r || jsonb_build_object('not_applicable', 'ledger: {why}');\n  END IF;\n")

    def helpers_region(self):
        """the helper file EXECUTEd statement by statement, then the kit's fx_check primitive"""
        tag = '$hk$'
        assert tag not in self.helpers_text and tag not in FX_CHECK
        parts = ''.join(f"    EXECUTE {tag}{x}{tag};\n" for x in exact_statements(self.helpers_text))
        return (f"    /*HELPERS:begin*/\n{parts}    /*HELPERS:end*/\n"
                f"    EXECUTE {tag}{FX_CHECK}{tag};   /*FXCHECK*/\n")

    def fixture_section(self, stage):
        asserts = ''.join(f"""    IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}')) IS DISTINCT FROM '{m}' THEN
      RAISE EXCEPTION 'fixture producer % is not at body %', '{i}', '{m}';
    END IF;
""" for i, (sig, m) in enumerate(sorted(self.producers_for(stage).items()), 1))
        return f"""{self.ledger_check(stage)}  fp0 := {self.fp0_sql()};
  -- the fixture section: built once, NOT undone here (every unit starts from it; the final RAISE undoes everything)
  t_f := clock_timestamp();
{self.race_setup_check(stage)}  IF NOT na THEN
  BEGIN   /*FIXTURE:section*/
{self.helpers_region()}{asserts}    /*FIXTURE:body*/
{self.fixture_text(stage)}    /*FIXTURE:end*/
    fx_ok := true;
  EXCEPTION WHEN OTHERS THEN
    fx_ok := false;
    r := r || jsonb_build_object('fixture', jsonb_build_object('res', 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)));
  END;
  END IF;
  IF fx_ok THEN
    fp1 := {self.fp1_sql()};
    r := r || jsonb_build_object('fixture', jsonb_build_object('res', 'ok', 'ms', round(extract(epoch FROM clock_timestamp() - t_f) * 1000)::int,
                                 'owners', coalesce(array_length(fx_owners, 1), 0), 'handles', (SELECT count(*) FROM jsonb_object_keys(fx))));
  END IF;
"""

    def rollback_part(self, stage):
        if not self.fingerprint_objects:
            return "  r := r || jsonb_build_object('rollback_part', 'PLACEHOLDER');\n"
        rb = self.rollback_sql.get(stage, '')
        run = (f"""  BEGIN
    EXECUTE {dq_lit(rb)};
  EXCEPTION WHEN OTHERS THEN
    rb_err := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300);
  END;
""" if rb else '')
        # K-6a: the data fingerprint first (a migration rollback may drop the fixture tables), then the rollback text,
        # then the catalogue fingerprint
        fp1b = (f"{FP1B_GUARDED}{self.fp1_sql()}; END IF;\n" if self.fp1b_guarded(stage)
                else f"{FP1B_OLD}{self.fp1_sql()} END;\n")
        return f"""{fp1b}{run}  fp0b := {self.fp0_sql()};
  r := r || jsonb_build_object('rollback_part', CASE
    WHEN rb_err IS NOT NULL THEN rb_err
    WHEN na THEN 'ok'
    WHEN fp0b IS NOT DISTINCT FROM fp0 AND fp1b IS NOT DISTINCT FROM fp1 THEN 'ok'
    ELSE 'MISMATCH' || CASE WHEN fp0b IS DISTINCT FROM fp0 THEN ' fp0' ELSE '' END || CASE WHEN fp1b IS DISTINCT FROM fp1 THEN ' fp1' ELSE '' END END);
"""

    def is_scaffold(self, stage, units):
        """d: derived, never hand-set: any unit body, the fixture body or the rollback part still the placeholder"""
        body = lambda u: self.unit_body.get(u, self.unit_body[None]) if isinstance(self.unit_body, dict) else self.unit_body
        return (any("'PLACEHOLDER'" in body(u) for u in units) or "'PLACEHOLDER'" in self.fixture_body.get(stage, self.fixture_body[None])
                or not self.fingerprint_objects)

    def stage_text(self, stage, name, mode, units, dry_run_only, cls, est, what, hold=False):
        rsp = self.race_spec(stage)
        body = ''.join(self.unit(u, 'HOLD' if hold else 'UNIT', race=(stage, 's1' if hold else 's2') if rsp else None) for u in units)
        extra = ''.join([('  wo text;\n' if any(u in self.calls_trapping for u in units) else ''),
                         ('  n_other bigint;\n' if any(u in self.dbwide for u in units) else ''),
                         "  fx_owners uuid[] := '{}';\n  fx jsonb := '{}';\n  fx_ok boolean := false;\n  na boolean := false;\n  t_f timestamptz;\n"
                         "  fp0 text;\n  fp1 text;\n  fp0b text;\n  fp1b text;\n  rb_err text;\n",
                         ('  r_ov boolean;\n  r_w integer;\n  r_st text;\n  t_h timestamptz;\n' if rsp else '')])
        scaffold = str(self.is_scaffold(stage, units)).lower()
        return (self.header(name, stage, mode, cls, est, what)
                + "SET LOCAL lock_timeout = '3s';\n"
                + (f"SET LOCAL idle_in_transaction_session_timeout = '{RACE_IDLE}';\n" if rsp else '')
                + f"SET LOCAL statement_timeout = '{GUARD_BOUND_S}s';\n"
                + self.guard(dry_run_only)
                + f"SET LOCAL statement_timeout = '{STAGE_BOUND_S}s';\n"
                + f"""DO $stage{self.tag}$
DECLARE
  r jsonb := jsonb_build_object('mode', '{mode}', 'scaffold', {scaffold});
  res text;
  cut boolean := false;
  t_u timestamptz;
{extra}BEGIN
  r := r || jsonb_build_object('t_start', clock_timestamp(),
    'ledger_version', (SELECT count(*) FROM supabase_migrations.schema_migrations WHERE version = '{self.version}'));
{self.fixture_section(stage)}{body}  -- the rollback part: runs after the units whether or not the call was cut   /*ROLLBACK:part*/
{self.rollback_part(stage)}  r := r || jsonb_build_object('t_end', clock_timestamp());
  RAISE EXCEPTION '{self.result_marker} %', r;
END $stage{self.tag}$;
""")

    def build(self, stage_units=None):
        """{relative file: text} for every stage file"""
        out = {}
        for stage in self.STAGES:
            cls, est = self.stage_class(stage, stage_units), self.estimate_ms(stage, stage_units)
            dro = cls == 'DRY-RUN ONLY'
            units = self.units_of(stage, stage_units)
            if is_race(stage):
                (fa, ma), (fb, mb) = self.files_of(stage).items()
                mk = '-m' if stage.endswith('-m') else ''
                out[fa] = self.stage_text(stage, os.path.basename(fa), ma, [f'{stage}-hold'], dro, cls, est, self.what.get(f'races{mk}-a', self.what['races-a']), hold=True)
                out[fb] = self.stage_text(stage, os.path.basename(fb), mb, units, dro, cls, est, self.what.get(f'races{mk}-b', self.what['races-b']))
            else:
                (f, mode), = self.files_of(stage).items()
                what = self.what.get(stage, f'mutants call: {len(units) - 1} mutants and the negative control {self.M.NEG}, each proven installed, every control of the stage under each.')
                out[f] = self.stage_text(stage, os.path.basename(f), mode, units, dro, cls, est, what)
        return out

    # ---------------------------------------------------------------------------------------- the checks
    def stage_problems(self, h, stage_units=None):
        """the stage rules on {relative file: text}"""
        p = list(self.generated_problems) + self.folder_problems()
        GD, SD, RM = self.GUARD_DO, self.STAGE_DO, self.result_marker
        for f, t in sorted(h.items()):
            mode = self.MODE_OF.get(f)
            if mode is None:
                p.append(f'{f}: not a stage file of this folder')
                continue
            stage = self.STAGE_OF_MODE[mode]
            dro = self.stage_class(stage, stage_units) == 'DRY-RUN ONLY'
            # K-5: the installed allowed bodies are stripped ONCE; every rule below runs on the stripped text
            t_scan, installed = strip_installed(t, self.allowed_bodies)
            if not t.startswith(f'-- {os.path.basename(f)} ') or [c for c in t_scan if ord(c) > 126 or (ord(c) < 32 and c != '\n')]:
                p.append(f'{f}: header, or a character outside printable ASCII')
            p += [f'{f}: call shape: {x}' for x in call_shape.rolled_back(t)]
            bv = bound_values(t)
            if not bv or not bv[0][0].startswith(GD) or t.count(GD) != 1:
                p.append(f'{f}: the guard is not the first statement, exactly once')
            if dro:
                if t.count(self.REFUSE_HOSTED) != 1 or t.count('/*REFUSE:hosted*/') != 1 or t.count(NAS_MARKER) != 1 or HOSTED_MD5 in t:
                    p.append(f'{f}: DRY-RUN ONLY stage without the dry-run-only guard (refuse the hosted marker, require the dry-run marker)')
            else:
                if t.count(HOSTED_MD5) != 1 or t.count(GUARD_B) != 1 or 'REFUSE:hosted' in t or NAS_MARKER in t:
                    p.append(f'{f}: hosted-bound stage without exactly one test database marker (one occurrence, so a dry-run substitution is one)')
            t_se = t.replace(RACE_IDLE_STMT + ';\n', '', 1) if self.race_spec(stage) else t   # K-H: the race files' one idle bound
            if SESSION_ENDING.search(t_se):
                p.append(f'{f}: a session-ending limit ({SESSION_ENDING.search(t_se).group(1)}): bounds are error-level only')
            tc = traps_cancel(t_scan)
            if tc:
                p.append(f'{f}: a handler that catches 57014 (the statement bound must end the call): WHEN {tc[0]}')
            # K-G: the slot regions are checked here, then blanked for U1, the database-wide call rule, C2 and F2 only
            sp, t_slot = self.slot_problems(f, t_scan, t)
            p += sp
            p += self.unit_block_problems(f, t_slot, extra_trapping={n for n, c in installed.items() if c})
            p += self.fixture_rule_problems(f, stage, t_scan, {n for n, c in installed.items() if c}, t_slot=t_slot)
            if self.fp1b_guarded(stage) and FP1B_OLD in t:
                p.append(f'{f}: fp1b: the stage\'s fixture can lack a fixture table (EXCLUDES_LEDGER or a copy of the own migration) '
                         'and the rollback part computes fp1b outside IF fx_ok')
            # C4: statement_timeout only in the two top-level SET LOCALs; no transaction control or plain SET in an
            # EXECUTEd text
            code = code_only(t)
            n_st = len(re.findall(r'(?i)statement_timeout', code))
            if n_st != 2:
                p.append(f'{f}: statement_timeout appears {n_st} times outside comments (only the two top-level SET LOCALs may set it)')
            for x in executed_texts_deep(t):
                known = md5(x) in self.exec_files
                for st in call_shape.statements(x):
                    if TXN_STMT.match(st.strip()) or (SET_SESSION.match(st.strip()) and not known):
                        p.append(f'{f}: an EXECUTEd text holds transaction control or a SET without LOCAL: {" ".join(st.split())[:40]!r}')
            if [s for s, v in bv if v is None]:
                p.append(f'{f}: a statement runs without a statement_timeout: {[s for s, v in bv if v is None][0]!r}')
            worst = sum(v or 0 for _s, v in bv)
            if worst > CALL_LIMIT_S:
                p.append(f'{f}: worst case {worst} s over the call limit {CALL_LIMIT_S} s')
            lt = t.find("SET LOCAL lock_timeout = '3s';\n")
            if lt < 0 or lt > t.find(GD):
                p.append(f'{f}: lock_timeout 3s is not set before the guard')
            work = [(s, v) for s, v in bv if not s.startswith(GD)]
            if len(work) != 1 or not work[0][0].startswith(SD) or work[0][1] != STAGE_BOUND_S:
                p.append(f'{f}: after the guard there must be exactly one statement, the stage block, under statement_timeout {STAGE_BOUND_S}s')
            g = [v for s, v in bv if s.startswith(GD)]
            if g and (g[0] or 99) > GUARD_BOUND_S:
                p.append(f'{f}: the guard runs under a statement_timeout above {GUARD_BOUND_S}s')
            n_units = len(re.findall(r'/\*(?:UNIT|HOLD):[\w-]+\*/', t))
            cuts = [int(x) for x in re.findall(r"interval '(\d+) seconds' THEN   /\*CUT:check\*/", t)]
            if t.count('/*CUT:check*/') != n_units or len(cuts) != n_units or not n_units:
                p.append(f'{f}: not every unit is preceded by the cut check ({len(cuts)} checks, {n_units} units)')
            stage_bound = work[0][1] if work and work[0][1] else 0
            if [c for c in cuts if c != CUT_AFTER_S or c >= stage_bound]:
                p.append(f'{f}: a cut threshold that is not {CUT_AFTER_S} s, below the stage bound ({stage_bound} s): {sorted(set(cuts))}')
            rb, last_unit, res = t.find('/*ROLLBACK:part*/'), t.rfind('/*CUT:check*/'), t.find(f"RAISE EXCEPTION '{RM} %'")
            if t.count('/*ROLLBACK:part*/') != 1 or not (last_unit < rb < res):
                p.append(f'{f}: the rollback part is not once, after the last unit and before the final RAISE')
            if t.count(f"RAISE EXCEPTION '{RM} %'") != 1:
                p.append(f'{f}: not exactly one final RAISE {RM}')
            if not dro:
                if TRIGGER_DDL.search(t):
                    p.append(f'{f}: a trigger dropped or disabled in a hosted-bound stage')
                big = [int(x) for x in re.findall(r'repeat\((?:[^()]|\([^()]*\))*?,\s*(\d+)\)', t) if int(x) > HOSTED_BODY_MAX]
                lit = max(literal_lengths(t), default=0)
                if big or lit > HOSTED_BODY_MAX:
                    p.append(f'{f}: a body above {HOSTED_BODY_MAX} characters in a hosted-bound stage')
        return p

    def folder_problems(self):
        """c (iii), e, f.2: what the folder's model and files must hold whatever the stage text"""
        p = []
        if md5(HELPERS_TEXT) != HELPERS_MD5 or md5(self.helpers_text) != HELPERS_MD5:
            p.append(f'helpers md5: {HELPERS_REL} is {md5(self.helpers_text)}, the kit pins {HELPERS_MD5}')
        if self.helpers_override:
            p.append('helpers come from the kit only (the model supplies HELPERS)')
        for s, sp in sorted(self.races.items()):   # K-H: each declared race is a race stage with a ruled expectation
            if not is_race(s) or s not in self.STAGES:
                p.append(f'K-H: RACES names {s}, which is not a race stage of this folder')
            elif not isinstance(sp, dict) or sp.get('expect') not in RACE_EXPECT \
                    or (sp.get('hold_ms'), sp.get('lock_timeout')) != RACE_EXPECT[sp['expect']][:2]:
                p.append(f"K-H: {s}: expect must be 'proceeds' (hold_ms 1000, lock_timeout 3s) or 'times_out' (hold_ms 3000, lock_timeout 1s): {sp!r}")
        if md5(FX_CHECK) != FX_CHECK_MD5:
            p.append('fx_check primitive differs from its pinned md5')
        if not self.fingerprint_objects:
            p.append('rollback part: FINGERPRINT_OBJECTS is empty: nothing proves the rollback part')
        for name in self.fixture_copies:
            try:
                self.copy_text(name)
            except ValueError as e:
                p.append(f'F5: {e}')
        fr = os.path.join(self.here, 'dryrun-foreign-rows.sql')
        if os.path.exists(fr) and 'dryrun-foreign-rows.sql' not in self.fragments:
            p += self.foreign_rows_problems(open(fr, encoding='utf-8').read())
        for name, d in sorted(self.fragments.items()):
            p += self.fragment_decl_problems(name, d)
            path = os.path.join(self.here, name)
            if not os.path.exists(path):
                p.append(f'fragment {name}: declared in FRAGMENTS but the file does not exist')
            else:
                p += [f'fragment {name}: {x}' for x in self.fragment_problems(open(path, encoding='utf-8').read(), d.get('kind', 'foreign'))]
        p += self.producer_pin_problems()
        return p

    @staticmethod
    def foreign_rows_problems(text):
        """f.2: the dry-run foreign rows hold nothing a database-wide function could act on: no removed_at / purged_at
        older than 24 h, no purge_requested_at, no due notice, no client 30 days old"""
        p, c = [], code_only(text)
        for m in re.finditer(r"(?i)interval\s*'\s*(\d+)\s*(day|days|hour|hours|week|weeks|month|months)\s*'", c):
            n, u = int(m.group(1)), m.group(2).lower()
            if (u.startswith('hour') and n >= 24) or not u.startswith('hour'):
                p.append(f'foreign rows: a row dated {n} {u} back (a database-wide function could act on it)')
        if re.search(r'(?i)\bpurge_requested_at\b', c):
            p.append('foreign rows: purge_requested_at set (the erase claim would list it)')
        if re.search(r"(?i)'due'", c):
            p.append("foreign rows: a notice in state 'due' (the notice claim would take it)")
        return p

    def fragment_decl_problems(self, name, d):
        """K-E: a FRAGMENTS entry names a known kind and stages of the model"""
        p = []
        if d.get('kind', 'foreign') not in FRAGMENT_KINDS:
            p.append(f"fragment {name}: kind {d.get('kind')!r} is not one of {', '.join(FRAGMENT_KINDS)}")
        st = list(d.get('stages') or [])
        if not st or [s for s in st if s not in self.STAGES]:
            p.append(f'fragment {name}: its stages {st} are not stages of the model')
        return p

    @staticmethod
    def eligible_rest(text):
        """K-E: (the fragment's code with the allowed dated writes removed, [problems]): at most one allowed statement per
        table, each on an owner that is one identifier declared as uuid in the fragment"""
        c = ' '.join(code_only(text).replace(';', ' ; ').split())
        p, seen = [], set()
        for m in list(ELIGIBLE_STMT.finditer(c)):
            t, owner = m.group(1).lower(), m.group(2)
            if t in seen:
                continue   # a second copy stays in the text, where f.2 reads it
            if owner.lower() == 'owner_user_id' or not re.search(r'(?i)\b' + re.escape(owner) + r'\s+uuid\b', c):
                p.append(f'the dated write on {t} filters on {owner!r}, which is not a uuid declared in the fragment')
                continue
            seen.add(t)
            c = c.replace(m.group(0), ' ', 1)
        return c, p

    def fragment_problems(self, text, kind='foreign'):
        """K-E and the composition rule (point 4) on a declared fragment: claimability (f.2; for kind 'eligible' the one
        allowed dated write per table removed first), no unsplit hosted md5, the keepr.composed refusal, exactly one
        dry-run marker, no transaction control, no result RAISE, no statement_timeout"""
        p, c = [], code_only(text)
        if kind == 'eligible':
            rest, ep = self.eligible_rest(text)
            p += ep + self.foreign_rows_problems(rest)
        else:
            p += self.foreign_rows_problems(text)
        if HOSTED_MD5 in text:
            p.append('the hosted marker written unsplit (write it split, as the kit\'s REFUSE_HOSTED does)')
        if not COMPOSED_REFUSAL.search(c):
            p.append("no keepr.composed refusal (IF coalesce(current_setting('keepr.composed', true), '') = '' THEN RAISE EXCEPTION ...)")
        if text.count(NAS_MD5) != 1:
            p.append(f'the dry-run marker appears {text.count(NAS_MD5)} times (want exactly 1)')
        # ON COMMIT DROP / DELETE ROWS / PRESERVE ROWS is a temp-table option, not transaction control
        if [st for st in call_shape.statements(text) if TXN_STMT.match(st.strip())] or re.search(
                r'(?i)\bCOMMIT\b', re.sub(r'(?i)\bON\s+COMMIT\s+(?:DROP|DELETE\s+ROWS|PRESERVE\s+ROWS)\b', ' ', c)):
            p.append('transaction control (COMMIT, ROLLBACK, BEGIN, SAVEPOINT ...)')
        if re.search(r"(?i)\bRAISE\s+(?:EXCEPTION\s+)?'[A-Z0-9_]*_RESULT\b", c) or self.result_marker in c:
            p.append(f'a RAISE of a result marker ({self.result_marker} or *_RESULT)')
        if re.search(r'(?i)statement_timeout', c):
            p.append('statement_timeout (only the runner sets it for a composed call)')
        return p

    def fixture_rule_problems(self, f, stage, t_scan, extra_trapping=(), t_slot=None):
        """F1-F5 on the fixture body, F3 on the whole stage, U1 on every unit (U1 and F2 read t_slot: the UCOPY slot
        regions blanked, K-G)"""
        p = []
        t_slot = t_scan if t_slot is None else t_slot
        hi, hj = t_scan.find('/*HELPERS:begin*/'), t_scan.find('/*HELPERS:end*/')
        region = t_scan[hi:hj] if 0 <= hi < hj else ''
        lits = ''.join(m.group(1) for m in re.finditer(r'(?s)EXECUTE \$hk\$(.*?)\$hk\$;', region))
        if not region or md5(lits) != HELPERS_MD5:
            p.append(f'{f}: helpers md5: the EXECUTEd helper text is {md5(lits)}, not {HELPERS_MD5}: no exemption')
            m2 = F2_RE.search(code_only(region))
            if m2:
                p.append(f'{f}: F2: the helper region holds {m2.group(0)[:40]!r} and is not the pinned file')
            if RETURN_RE.search(code_only(region)):
                p.append(f'{f}: U1: RETURN in a helper region that is not the pinned file')
        fi, fj = t_scan.find('/*FIXTURE:body*/'), t_scan.find('/*FIXTURE:end*/')
        fxt = t_scan[fi:fj] if 0 <= fi < fj else ''
        si, sj = t_slot.find('/*FIXTURE:body*/'), t_slot.find('/*FIXTURE:end*/')
        fxt_slot = t_slot[si:sj] if 0 <= si < sj else ''
        if not fxt:
            p.append(f'{f}: no fixture section (the kit writes one in every stage)')
        nocopy = re.sub(r'(?s)/\*COPY:\w+\*/.*?/\*COPY:end\*/', '', fxt)
        undeclared = [n for n in calls(set(self.trapping) | set(extra_trapping), fxt) if n not in self.fixture_calls_trapping.get(stage, [])]
        if undeclared:
            p.append(f'{f}: F1: the fixture calls {undeclared[0]}, which catches 57014, without FIXTURE_CALLS_TRAPPING')
        m2 = F2_RE.search(code_only(re.sub(r'(?s)/\*COPY:\w+\*/.*?/\*COPY:end\*/', '', fxt_slot)))
        if m2:
            p.append(f'{f}: F2: the fixture body holds {m2.group(0)[:40]!r} (no handler, RAISE, RETURN, transaction control or session setting)')
        m3 = F3_RE.search(code_only(t_scan))
        if m3:
            p.append(f'{f}: F3: {m3.group(0)[:40]!r} (session advisory lock, dblink, HTTP, COPY PROGRAM, lo_export or pg_cancel_backend)')
        p += self.race_problems(f, stage, t_scan)
        # F4 binds a real fixture; a placeholder fixture leaves the stage a scaffold (its report is NOT OK regardless)
        if (any(u in self.dbwide for u in self.M.STAGE_UNITS.get(stage, [])) and "'PLACEHOLDER'" not in fxt
                and not re.search(r'\bfx_owners\s*:=', code_only(fxt))):
            p.append(f'{f}: F4: a database-wide unit and no fx_owners := in the fixture')
        for m in WRITE_RE.finditer(code_only(nocopy)):
            tb = m.group(1).replace('"', '')
            tb = tb if '.' in tb else 'public.' + tb
            if tb not in self.direct_tables:
                p.append(f'{f}: F5: the fixture writes {tb} directly (not in DIRECT_TABLES; use its producer)')
        for u, b in self.unit_blocks(t_slot):
            if RETURN_RE.search(code_only(b)):
                p.append(f'{f}: U1: unit {u} holds RETURN (it would skip the final RAISE and commit the call)')
        # folder texts: the fixture body and every unit
        texts = [('fixture', nocopy)] + [(f'unit {u}', b) for u, b in self.unit_blocks(t_scan)]
        dro_mut = self.stage_class(stage) == 'DRY-RUN ONLY' and is_mutants(stage)
        for who, x in texts:
            cx = code_only(x)
            if any(not re.match(r'(?is)[^$]*?\bAS\s+(\$[A-Za-z_0-9]*\$)\1', cx[m.end():m.end() + 2000])
                   for m in re.finditer(r'(?i)\bCREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\b', cx)):   # an emptied body = an installed allowed body
                p.append(f'{f}: F6: {who} defines a function (only the installed allowed bodies of K-3 may)')
            if 'pg_temp.as_reader(' in cx and not dro_mut:
                p.append(f'{f}: helpers: {who} calls pg_temp.as_reader( outside a DRY-RUN ONLY mutants stage')
            for h, tables in HELPER_WRITES.items():
                if h + '(' in cx:
                    miss = [tb for tb in tables if tb not in self.direct_tables]
                    if miss:
                        p.append(f'{f}: F5: {who} calls {h}( which writes {", ".join(miss)}: not in DIRECT_TABLES')
            for m in re.finditer(r'pg_temp\.as_user\(', cx):
                a = top_args(cx, m.end())
                if len(a) < 2 or not re.fullmatch(r"\s*'\w+'\s*", a[1]):
                    p.append(f'{f}: K-7a: {who} calls pg_temp.as_user( with a non-literal function name')
            for m in re.finditer(r'pg_temp\.call_as\(', cx):
                a = top_args(cx, m.end())
                if len(a) < 2 or not re.fullmatch(r"(?s)\s*(?:'(?:[^']|'')*'|(\$\w*\$).*\1)\s*", a[1]):
                    p.append(f'{f}: K-7b: {who} calls pg_temp.call_as( with a non-literal query')
            for m in re.finditer(r'pg_temp\.tool\(\s*([^,]*)', cx):
                if not re.fullmatch(r"\s*'\w+'\s*", m.group(1)):
                    p.append(f'{f}: C2: {who} calls pg_temp.tool( with a non-literal tool name ({m.group(1).strip()[:30]})')
        return p

    def pr_problems(self):
        """d: `check --pr` fails while any stage is a scaffold"""
        return [f'scaffold: {s} still has a placeholder (unit, fixture or rollback part)' for s in self.STAGES
                if self.is_scaffold(s, self.units_of(s))]

    def unit_blocks(self, t):
        """[(unit id, its text from its cut check to the next unit or the rollback part)]"""
        marks = [(m.start(), m.group(1)) for m in re.finditer(r'/\*(?:UNIT|HOLD):([\w-]+)\*/', t)]
        starts = [t.rfind('IF NOT cut AND', 0, pos) for pos, _u in marks]
        end_all = t.find('/*ROLLBACK:part*/')
        return [(u, t[st:(starts[i + 1] if i + 1 < len(marks) else end_all)]) for i, ((_pos, u), st) in enumerate(zip(marks, starts))]

    def unit_block_problems(self, f, t, extra_trapping=()):
        p = []
        blocks = self.unit_blocks(t)
        # C3: each unit is undone by exactly one RAISE 'undo-unit' (else its writes leak into the next units)
        for u, b in blocks:
            n = b.count("RAISE EXCEPTION 'undo-unit';")
            if n != 1:
                p.append(f"{f}: unit {u} has {n} RAISE EXCEPTION 'undo-unit' (want exactly 1)")
            # D1: and it is the statement right before the unit's handler (inside the handler it never runs)
            h = b.find('EXCEPTION WHEN OTHERS THEN')
            if h < 0 or not code_only(b[:h]).rstrip().endswith("RAISE EXCEPTION 'undo-unit';") \
                    or "RAISE EXCEPTION 'undo-unit';" in b[h:]:
                p.append(f"{f}: unit {u}: RAISE EXCEPTION 'undo-unit' is not the statement right before its EXCEPTION WHEN OTHERS")
        if t.count("RAISE EXCEPTION 'undo-unit';") != len(blocks):
            p.append(f"{f}: RAISE EXCEPTION 'undo-unit' outside a unit")
        # C2: a call to a deployed function that catches 57014 only from a unit declared as calling it
        call = calls
        inside = ''.join(b for _u, b in blocks)
        rest = t.replace(inside, '') if inside else t
        fi, fj = rest.find('/*FIXTURE:body*/'), rest.find('/*FIXTURE:end*/')
        if 0 <= fi < fj:
            rest = rest[:fi] + rest[fj:]   # the fixture body: rule F1
        hi, hj = rest.find('/*HELPERS:begin*/'), rest.find('/*HELPERS:end*/')
        if 0 <= hi < hj and md5(''.join(m.group(1) for m in re.finditer(r'(?s)EXECUTE \$hk\$(.*?)\$hk\$;', rest[hi:hj]))) == HELPERS_MD5:
            rest = rest[:hi] + rest[hj:]   # the pinned helper file: its bodies are not calls of this stage
        trapping = set(self.trapping) | set(extra_trapping)
        outside = call(trapping, rest)
        if outside:
            p.append(f'{f}: a call to {outside[0]} (it catches 57014) outside any unit')
        for u, b in blocks:
            got = call(trapping, b)
            undeclared = [n for n in got if n not in self.calls_trapping.get(u, [])]
            if undeclared:
                p.append(f'{f}: unit {u} calls {undeclared[0]}, which catches 57014, without being declared in CALLS_TRAPPING')
            if u in self.calls_trapping and "'wrapper_outcome', wo" not in b:
                p.append(f'{f}: unit {u} is declared as calling a 57014-catching function but does not record its outcome')
            # Q9: a database-wide function only from a declared unit, behind its count precondition
            for fn in call(self.dbwide_sql, b):
                if self.dbwide.get(u) != fn:
                    p.append(f'{f}: unit {u} calls the database-wide {fn} without being declared in DBWIDE_CALLS')
            if u in self.dbwide:
                fn = self.dbwide[u]
                pre = b.find(f'/*PRECOND:{fn}*/')
                first_call = min([m.start() for m in re.finditer(r'(?i)(?:public\.)?' + re.escape(fn) + r'\s*\(', b)] or [len(b)])
                if b.count(f'/*PRECOND:{fn}*/') != 1 or "IF n_other > 0 THEN" not in b or not (0 <= pre < first_call):
                    p.append(f'{f}: unit {u} calls the database-wide {fn} without its zero-count precondition first')
        return p

    def dbwide_problems(self, src_md5=None, bodies=None):
        """D3: each database-wide count must have been derived from the body that will be deployed: the recorded md5
        equals the md5 of that body"""
        src = self.dbwide_src_md5 if src_md5 is None else src_md5
        bod = self.dbwide_bodies if bodies is None else bodies
        p = []
        for fn in self.dbwide_sql:
            if fn not in bod:
                p.append(f'dbwide: no body given for {fn}: its count cannot be checked against it')
            elif src.get(fn) != md5(bod[fn]):
                p.append(f'dbwide: the count for {fn} was derived from body md5 {src.get(fn)}, but the body to deploy is '
                         f'{md5(bod[fn])}: re-derive the count and its pin together')
        return p

    def body_problems(self, unit_body=None):
        """K-2: a per-unit body dict names only units of the model and has a default (key None)"""
        ub = self.unit_body if unit_body is None else unit_body
        if not isinstance(ub, dict):
            return []
        units = {u for s in self.STAGES for u in self.units_of(s)} | {f'{s}-hold' for s in self.STAGES if is_race(s)}
        p = [f'unit_body: {k!r} is not a unit of the model' for k in ub if k is not None and k not in units]
        if None not in ub:
            p.append('unit_body: no default body (key None)')
        return p

    def static_problems(self, migration_exists=None, checks=None):
        """C6: once the migration file exists, every static id must have an implementing check"""
        ex = self.migration_exists if migration_exists is None else migration_exists
        checks = self.static_checks if checks is None else checks
        if not ex:
            return []
        return [f'static: {u} has no implementing check now that the migration exists' for u in self.M.STAGE_UNITS['static']
                if u not in checks]

    def text_units(self, h):
        """{stage: [unit ids read out of the generated text]} (HOLD units of race session A are not planned ids)"""
        out = {}
        for f, t in h.items():
            if f in self.MODE_OF:
                out.setdefault(self.STAGE_OF_MODE[self.MODE_OF[f]], []).extend(re.findall(r'/\*UNIT:([\w-]+)\*/', t))
        return out

    def partition_problems(self, planned=None, stage_units=None, h=None):
        """every planned id in exactly one stage (data), no stage naming anything else, every stage's text holding
        exactly its units (plus the negative control in a mutants stage), and every estimate within the budget"""
        planned = self.M.PLANNED if planned is None else planned
        su = self.M.STAGE_UNITS if stage_units is None else stage_units
        h = self.HARNESSES if h is None else h
        p = []
        seen = [u for s in su for u in su[s]]
        for u in planned:
            n = seen.count(u)
            if n != 1:
                p.append(f'partition: {u} is in {n} stages (want 1)')
        for u in sorted(set(seen) - set(planned)):
            p.append(f'partition: {u} is not a planned id')
        for s in su:
            for u in su[s]:
                if u in planned and planned[u][0] == 'static' and s != 'static':
                    p.append(f'partition: the static check {u} is in database stage {s}')
                if u in planned and planned[u][0] != 'static' and s == 'static':
                    p.append(f'partition: {u} is a database unit listed as static')
                if u in planned and planned[u][0] == 'mutant' and not (is_mutants(s) or is_race(s)):
                    p.append(f'partition: the mutant {u} is in {s}, not a mutants or races stage')
                if u in planned and planned[u][0] == 'mutant' and s in self.STAGES and self.stage_class(s, su) != 'DRY-RUN ONLY':
                    p.append(f'partition: the mutant {u} is in {s}, which is not DRY-RUN ONLY')
        tu = self.text_units(h)
        for s in self.STAGES:
            want = sorted(self.units_of(s, su)) if s in su else []
            got = sorted(tu.get(s, []))
            if got != want:
                p.append(f'partition: the text of {s} holds {sorted(set(got) ^ set(want))} differently from its stage list')
            if s in su and self.estimate_ms(s, su) > STAGE_BUDGET_MS:
                p.append(f'partition: {s} is estimated at {self.estimate_ms(s, su)} ms (budget {STAGE_BUDGET_MS} ms): split it')
        return p

    # ---------------------------------------------------------------------------------------- README and facts
    def readme(self):
        M, rp = self.M, self.readme_parts
        rows = []
        for s in self.STAGES:
            cls = self.stage_class(s)
            units = ', '.join(f'`{u}`' for u in self.units_of(s))
            ms = getattr(M, 'MEASURED_MS', {}).get(s)
            rows.append(f"| {s} | {', '.join(f'`{f}`' for f in self.files_of(s))} | {CLASS_TEXT[cls]} | {self.estimate_ms(s)} | "
                        f"{ms if ms is not None else 'unmeasured'} | {self.answer(s)} | "
                        f"{'; '.join(M.LOCKS[k] for k in M.STAGE_LOCKS[s])} | {units} |")
        static = ', '.join(f'`{u}`' for u in M.STAGE_UNITS['static'])
        sent = {'rolled_back': 'one call; ends in its result RAISE, so nothing persists',
                'commits': 'one call that commits by design (the migration text and its ledger row, or the rollback)',
                'fragment': 'never alone: put in front of a dry-run call (its rows are undone by that call\'s final RAISE)'}
        classes = '\n'.join(f'| `{f}` | {c} | {sent[c]} |' for f, c in sorted(self.CALL_CLASSES.items()))
        races = '\n'.join(f'| `{f}` | rolled_back | one call (one session of a race); ends in its result RAISE |' for f in sorted(self.HARNESSES) if '/' in f)
        races = ('\nRace sessions (`races/`, one call each; the two sessions of a race run at the same time):\n\n'
                 '| File | Class | Sent as |\n|---|---|---|\n' + races + '\n') if races else ''
        trapping = '\n'.join(f'   - `{n}` (last defined in {v}; ' + ('its own handler' if via is None else f'calls `{via}`') + ')'
                              for n, (v, via) in self.trapping.items())
        return f"""# {rp['title']}

**SCAFFOLD.** Every stage file below has its real guard, its bounds, its cut checks, its rolled-back call shape and its
final RAISE. Each unit of work is a placeholder (`lib/unit-placeholder.sql`) until its stage is built, and `gen.py
report` reads every placeholder as `NOT OK`. {rp['not_yet']}

**Generated by `gen.py`; do not hand-edit** this README, the stage files or `catalog-facts.json`. `model.py` (the
planned ids and their stages) and `lib/` are its sources.

- `python3 gen.py check`: fails when a generated file is stale, a stage rule is red, the partition is red, or the call
  classes differ (through `../backlog-4263-sync2-t/call_shape.py`).
- `python3 gen.py selftest`: mutates the generated texts and the stage data; each mutation must turn a check red; then
  the reporter and the verdict on canned outputs. `python3 gen.py selftest --control-green-ok` must exit 1.
- `python3 gen.py report <out> <mode>`: one call's output. The last line is `OK <mode> ...` (exit 0), `CUT <mode> ...`
  (exit 2: the call stopped starting units at its {CUT_AFTER_S} s check, or was cancelled at its {STAGE_BOUND_S} s statement bound
  with 57014; not judged; never re-sent: a finer split is a new commit) or `NOT OK <mode> ...` (exit 1).
- `python3 gen.py verdict <out>...`: several outputs. Every stage of each family given (fixtures, structure,
  controls, mutants, races) must be present exactly once; `OK verdict` only when every one reads OK; any CUT and no
  NOT OK reads `CUT verdict`.

## Rules every stage file follows (checked by `gen.py check`)

1. `SET LOCAL lock_timeout = '3s'` and `SET LOCAL statement_timeout = '{GUARD_BOUND_S}s'`, then the guard as the first statement
   that does anything. The guard reads only: it refuses when the production tracker has rows; a hosted-bound stage
   requires the test database's marker row (one occurrence in the file, so a dry run substitutes it once); a DRY-RUN ONLY
   stage refuses the hosted test database by its marker (written split, so no substitution reaches it) and requires the
   dry-run database's marker.
2. `SET LOCAL statement_timeout = '{STAGE_BOUND_S}s'`, then exactly one statement: the stage block. Bounds are error-level only: a
   statement past its bound is cancelled with 57014, an ordinary error (the call rolls back and the error is the
   answer). Worst case {GUARD_BOUND_S} s + {STAGE_BOUND_S} s, within {CALL_LIMIT_S} s. No file sets a session-ending limit
   (`transaction_timeout`, `idle_in_transaction_session_timeout`, `idle_session_timeout`), and no handler catches 57014
   (`WHEN query_canceled`, `WHEN operator_intervention`, `WHEN SQLSTATE '57014'` or `'57000'`, alone or in an `OR` list).
   `statement_timeout` appears nowhere else (not in a unit, not in an EXECUTEd text, not through `set_config`), and no
   EXECUTEd text holds transaction control (`BEGIN`, `COMMIT`, `ROLLBACK`, `SAVEPOINT`, `RELEASE`, ...) or a `SET` without
   `LOCAL`.
3. Each unit is preceded by a check that starts no unit once the call has run {CUT_AFTER_S} s (the rest are recorded
   `not_run` and the result carries `cut`); each unit runs in its own subtransaction and is undone by exactly one
   `RAISE EXCEPTION 'undo-unit'`; it records `res` and `ms`.
4. The rollback part runs after the units whether or not the call was cut; then the final `RAISE {self.result_marker}`, so
   nothing persists.
5. A hosted-bound stage drops or disables no trigger and carries no literal above {HOSTED_BODY_MAX} characters.
6. Every planned id (`model.PLANNED`) is in exactly one stage (`model.STAGE_UNITS`), and each stage file holds exactly
   its units; each stage is estimated at most {STAGE_BUDGET_MS} ms on the dry-run database; every mutant is in a DRY-RUN
   ONLY stage.
7. Deployed functions that catch 57014 (their own `WHEN query_canceled` handler): if the stage bound fires inside one,
   it answers `timeout` and the rest of the call runs unbounded. A unit may call one only when `model.CALLS_TRAPPING`
   declares it; the unit then records the function's outcome, and the reporter never reads `timeout` (or no outcome) as
   good. The list is derived from the last body of every function in `supabase/migrations/*.sql`, transitively (a
   function that calls a listed function is listed); a call is matched schema-qualified or not, with quoted
   identifiers or not. A function name built at run time (`format('%I', ...)`, an EXECUTE of a composed string) is
   invisible to this rule. {len(self.trapping)} today ({sum(1 for v in self.trapping.values() if v[1] is None)} with their own handler):
{trapping}
8. A unit that calls a database-wide function (`model.DBWIDE_CALLS`) first counts other owners' rows that function could
   act on (`model.DBWIDE_COUNT_SQL`; the result carries the count as a number only) and calls it only when the count is
   0; a count above 0 reads NOT OK. Each count is pinned to the md5 of the function body it mirrors
   (`model.DBWIDE_SOURCE_MD5`); `check` fails when the body to be deployed has another md5.
9. Once `supabase/migrations/{self.version}_*.sql` exists, every static id must have an implementing check.

## Stages

Class on the hosted test database (coordinator ruling D): **1** read-only; **2** rolled back, proven on the dry-run
database first, row locks only; **3** needs a before-note and the coordinator's answer; **class 3, then 2**: class 3 for
its first send to the hosted test database, class 2 for re-sends after one hosted run that showed count 0 and a clean
result; **DRY-RUN ONLY**: its guard refuses the hosted test database. Estimates are in ms on the dry-run database.

{self.class_sentences()}

Answer (coordinator ruling F): a hosted-bound stage **expects** its answer when its measured dry-run time is at most
{ANSWER_EXPECTED_MAX_DRYRUN_MS} ms (about {ANSWER_EXPECTED_MAX_DRYRUN_MS * HOSTED_RATIO / 1000:g} s on the hosted database at a ratio of {HOSTED_RATIO:g}); above that, "answer probably lost; result
read from the server log by the coordinator" (the final RAISE carries the whole result); **n/a** for a DRY-RUN ONLY stage;
**unknown (unmeasured)** until the stage has been measured on the dry-run database.
A result read from the server log is given to `gen.py report` as a server-log extract: first line `SERVER-LOG EXTRACT`,
then `source: <project> <log timestamp> <log event id>`, then `call: <calls.log line of the send>`, then the final RAISE
as logged. The reporter requires both header lines and that the call line names the requested stage file. The
coordinator records each extract's md5 in the tracker with the run.

Fixture and units: each stage builds its fixture once, inside the stage statement and before the first unit; the
fixture is not undone on its own (every unit starts from it), and the stage's final RAISE undoes everything. Each unit
runs in its own subtransaction ended by its undo RAISE, which restores: table rows (all DML); `SET LOCAL` and
`set_config(..., true)` made inside it; transaction-level advisory locks taken inside it; temp tables, `pg_temp`
functions and other DDL created inside it; `NOTIFY` queued inside it; pg_net queue rows (a table). It does NOT
restore sequence values (`nextval`): no unit may assert a sequence value or a gap. Forbidden anywhere in a stage
(rule F3), because no undo reverses them: session-level advisory locks (`pg_advisory_lock`, `pg_advisory_unlock`),
`dblink`, synchronous HTTP extensions, `COPY ... PROGRAM`, `lo_export`, `pg_cancel_backend`.

| Stage | Files | Class | Estimate (ms, budget {STAGE_BUDGET_MS}) | Measured dry-run (ms) | Answer | May lock until its RAISE | Units |
|---|---|---|---|---|---|---|---|
{chr(10).join(rows)}

Static checks (no database; `gen.py check` and `{rp['jest']}`, once the
migration is written): {static}.

{rp['fixture_users']}

## The runner

- Hosted test database: the coordinator's send caps apply (per UTC day); the class above says what each send needs.
- Dry-run database: no daily number, but one call at a time, sequential, and small.
- Before sending, check the file's kind: a DRY-RUN ONLY file holds no hosted md5 and exactly one dry-run marker and is
  sent unchanged; a hosted-bound file holds exactly one hosted md5, substituted once for a dry run. Anything else: stop.

## Call classes

What each `.sql` file in this folder is when it is sent. `gen.py check` compares this table with its own list.

| File | Class | Sent as |
|---|---|---|
{classes}

{races}"""

    def dry_run_reason(self, s):
        r = getattr(self.M, 'DRY_RUN_REASONS', {}).get(s)
        if r:
            return r
        if is_mutants(s) or (is_race(s) and s.endswith('-m')):
            return 'it installs mutants'
        if any('drops_trigger' in self.flags(u) for u in self.M.STAGE_UNITS[s]):
            return 'a unit drops a trigger'
        return 'by ruling'

    def class_sentences(self):
        """K-4: the README sentences that name stages, generated from the stage table and the model"""
        by = {}
        for s in self.STAGES:
            by.setdefault(self.stage_class(s), []).append(s)
        apply_ = [s for s in self.STAGES if 'apply' in self.M.STAGE_LOCKS[s] or any('in_call_apply' in self.flags(u) for u in self.M.STAGE_UNITS[s])]
        dro = by.get('DRY-RUN ONLY', [])
        return ('DRY-RUN ONLY stages: ' + (', '.join(f'`{s}` ({self.dry_run_reason(s)})' for s in dro) or 'none') + '.\n'
                + 'Class 3, then 2: ' + (', '.join(f'`{s}`' for s in by.get('3-then-2', [])) or 'none') + '.\n'
                + 'Stages with an in-call rollback or apply (table locks held to the final RAISE): '
                + (', '.join(f'`{s}`' for s in apply_) or 'none') + '.')

    def readme_problems(self, text=None):
        """K-4: the README's DRY-RUN ONLY sentence names exactly the stages the table marks DRY-RUN ONLY"""
        text = self.readme() if text is None else text
        m = re.search(r'^DRY-RUN ONLY stages: (.*)$', text, re.M)
        named = set(re.findall(r'`([\w-]+)`', m.group(1))) if m else None
        want = {s for s in self.STAGES if self.stage_class(s) == 'DRY-RUN ONLY'}
        return [] if named == want else [f'README: the DRY-RUN ONLY sentence names {sorted(named or [])}, the table {sorted(want)}']

    def facts(self):
        M = self.M
        f = {'version': self.version, 'scaffold': True,
             'rules': {'call_limit_s': CALL_LIMIT_S, 'guard_bound_s': GUARD_BOUND_S, 'stage_bound_s': STAGE_BOUND_S,
                       'cut_after_s': CUT_AFTER_S, 'stage_budget_ms': STAGE_BUDGET_MS, 'hosted_body_max': HOSTED_BODY_MAX},
             'planned': {u: {'kind': v[0], 'plan': v[1], 'cost': v[2], 'flags': list(v[3])} for u, v in M.PLANNED.items()},
             'stages': {s: {'class': self.stage_class(s), 'estimate_ms': self.estimate_ms(s), 'units': self.units_of(s), 'files': list(self.files_of(s))}
                        for s in self.STAGES},
             'static': M.STAGE_UNITS['static'],
             'files': {f'{self.rel}/{k}': md5(v) for k, v in sorted(self.HARNESSES.items())}}
        return json.dumps(f, indent=2) + '\n'

    def outs(self):
        o = {**{f'{self.rel}/{k}': v for k, v in self.HARNESSES.items()}, f'{self.rel}/README.md': self.readme()}
        o[f'{self.rel}/catalog-facts.json'] = self.facts()
        return o

    # ---------------------------------------------------------------------------------------- reporter
    def expected_units(self, mode):
        stage = self.STAGE_OF_MODE[mode]
        return [f'{stage}-hold'] if mode.endswith('-a') and is_race(stage) else self.units_of(stage)

    def unit_good(self, uid, rec):
        res = str(rec.get('res'))
        if uid == self.M.NEG:
            return res == 'NOT_APPLIED'
        kind = self.M.PLANNED[uid][0] if uid in self.M.PLANNED else 'hold'
        if kind == 'mutant':
            return res == 'CAUGHT'
        if kind == 'hold':
            return res.startswith('HELD')
        return res.startswith('PASS')

    def report(self, raw, mode):
        """(lines, verdict) for one call; verdict is 'OK', 'CUT' or 'NOT OK'"""
        if mode not in self.MODES:
            return [f'NOT OK {mode}: unknown mode (one of {", ".join(self.MODES)})'], 'NOT OK'
        # K-E: the runner's composed line and the call's NOTICE lines are read here and taken out before the transport
        lines0 = raw.replace('\r\n', '\n').split('\n')
        touched = [l.strip() for l in lines0 if TOUCHED in l]
        comp = [l for l in lines0 if l.startswith('composed: ')]
        raw = '\n'.join(l for l in lines0 if not l.startswith('composed: ') and not NOTICE_LINE.match(l))
        eligible, comp_bad = False, []
        if comp:
            mc = COMPOSED_LINE.match(comp[0].strip())
            fd = self.fragments.get(mc.group(1)) if mc else None
            if len(comp) != 1 or not mc:
                comp_bad.append(f'composed: {len(comp)} line(s), not one "composed: fragment <file> <md5> stage <file> <md5>"')
            elif fd is None:
                comp_bad.append(f'composed with {mc.group(1)}, which is not a fragment declared in FRAGMENTS')
            elif self.STAGE_OF_MODE[mode] not in fd.get('stages', []) or mc.group(3) not in [os.path.basename(f) for f, m in self.MODE_OF.items() if m == mode]:
                comp_bad.append(f'composed: {mc.group(1)} is not declared for this call ({mc.group(3)}, stage {self.STAGE_OF_MODE[mode]})')
            else:
                eligible = fd.get('kind') == 'eligible'
        if 'kt-sql: HTTP 200' in raw:
            return [f'NOT OK {mode}: HTTP 200: the call COMMITTED, an incident: stop'], 'NOT OK'
        if touched and stmt_timeout(raw) == 'ok':
            return [f"NOT OK {mode}: cancelled at a statement bound, and a stage touched another user's rows: {touched[0][:200]}"], 'NOT OK'
        if stmt_timeout(raw) == 'ok':
            return [f'CUT {mode}: cancelled at a statement bound (57014; the {GUARD_BOUND_S} s guard bound or the {STAGE_BOUND_S} s stage '
                    'bound); everything rolled back; no result; not judged; do not re-send (a finer split is a new commit)'], 'CUT'
        if '25P04' in raw or 'terminating connection' in raw:
            return [f'NOT OK {mode}: ended by a session-ending limit, which these files do not set: stop and report'], 'NOT OK'
        prob, res = transport(raw, self.result_marker)
        if prob:
            return [f'NOT OK {mode}: {prob}'], 'NOT OK'
        if not isinstance(res, dict) or res.get('mode') != mode:
            return [f'NOT OK {mode}: the result is from another call ({res.get("mode") if isinstance(res, dict) else None})'], 'NOT OK'
        hd = extract_headers(raw)
        if hd:
            mine = [os.path.basename(f) for f, m in self.MODE_OF.items() if m == mode]
            if not any(x in hd['call'] for x in mine):
                return [f'NOT OK {mode}: the extract\'s call: line names another file than {mine[0]}: {hd["call"][:120]}'], 'NOT OK'
        if len(json.dumps(res)) > RESULT_MAX_BYTES:
            return [f'NOT OK {mode}: result too large ({len(json.dumps(res))} bytes, at most {RESULT_MAX_BYTES})'], 'NOT OK'
        if str(res.get('not_applicable') or '').startswith('SETUP_CHANGED'):
            return [f"SETUP_CHANGED {mode}: {str(res.get('not_applicable'))[:200]}; no result: stop"], 'SETUP_CHANGED'
        if res.get('not_applicable'):
            return [f"NOT OK {mode}: not applicable ({str(res.get('not_applicable'))[:200]}); nothing ran"], 'NOT OK'
        fxr = res.get('fixture')
        if not isinstance(fxr, dict):
            return [f'NOT OK {mode}: fixture missing; units not judged'], 'NOT OK'
        if fxr.get('res') != 'ok':
            return [f"NOT OK {mode}: fixture failed ({str(fxr.get('res'))[:300]}); units not judged"], 'NOT OK'
        out = [f'mode: {mode}', f'answer: {self.answer(self.STAGE_OF_MODE[mode])} (ruling F)',
               'source: ' + ('server-log extract' if hd else 'the call\'s answer'), f"fixture: ok ms={fxr.get('ms')}"]
        out += [f'extract source: {hd["source"]}', f'extract call: {hd["call"]}'] if hd else []
        bad, not_run = 0, 0
        if comp:
            out.append('composed: ' + (comp[0].strip()[len('composed: '):] if not comp_bad else 'see below') + (' (eligible: database-wide units must not be called)' if eligible else ''))
        for x in comp_bad:
            out.append(f'BAD  {x}')
            bad += 1
        for x in touched:
            out.append(f"BAD  a stage touched another user's rows: {x[:200]}")
            bad += 1
        if res.get('scaffold') is not False:
            out.append('PLACEHOLDER the stage is a scaffold: its units are placeholders, so there is no result')
            bad += 1
        exp = self.expected_units(mode)
        rsp = self.race_spec(self.STAGE_OF_MODE[mode])
        if rsp:   # K-H: a pair without proven overlap is no result: never green, never red
            rr = [(u, (res.get('unit:' + u) or {}).get('race')) for u in exp]
            nov = [u for u, x in rr if not isinstance(x, dict) or x.get('overlap') is not True]
            if nov:
                out.append(f'NO RESULT {mode}: overlap not proven for {nov} (one re-send of the pair; a second NO RESULT: stop and report)')
                return out, 'NO RESULT'
        for uid in exp:
            rec = res.get('unit:' + uid)
            rce = rec.get('race') if isinstance(rec, dict) and rsp else None
            if isinstance(rce, dict) and rce.get('session') == 's2':
                e = rsp['expect']
                met = (rce.get('sqlstate') == 'ok' and isinstance(rce.get('waited_ms'), int) and rce['waited_ms'] >= RACE_EXPECT['proceeds'][2]
                       if e == 'proceeds' else rce.get('sqlstate') == '55P03')
                kind = self.M.PLANNED[uid][0] if uid in self.M.PLANNED else 'race'
                if kind == 'mutant':   # a twin's mutant is judged by its own unit (res CAUGHT from its declared symptom), never by the expectation
                    out.append(f"race {uid}: {json.dumps(rce)}")
                elif not met:
                    out.append(f"BAD  {uid} race expectation {e} not met: {json.dumps(rce)} res {str(rec.get('res'))[:200]}")
                    bad += 1
                    continue
                elif e == 'times_out':
                    out.append(f"GOOD {uid} timed out as expected (55P03) waited_ms={rce.get('waited_ms')}")
                    continue
            if not isinstance(rec, dict):
                out.append(f'MISSING {uid}')
                bad += 1
            elif rec.get('not_run') is True and rec.get('reason', 'cut') != 'cut':
                out.append(f"BAD  {uid} not run ({rec.get('reason')}) while the fixture says ok")
                bad += 1
            elif rec.get('not_run') is True:
                out.append(f'NOT_RUN {uid} (after the cut)')
                not_run += 1
            elif str(rec.get('res')) == 'PLACEHOLDER':
                out.append(f'PLACEHOLDER {uid}')
                bad += 1
            elif uid in self.calls_trapping and rec.get('wrapper_outcome') in (None, 'timeout'):
                out.append(f"BAD  {uid} wrapper outcome {rec.get('wrapper_outcome')!r} (a timeout or none is never green)")
                bad += 1
            elif uid in self.dbwide and eligible:
                n_o = rec.get('other_owners_rows')
                if str(rec.get('res')) == 'NOT_CALLED_OTHER_OWNERS_ROWS' and isinstance(n_o, int) and not isinstance(n_o, bool) and n_o >= 1:
                    out.append(f"GOOD {uid} not called: other owners' rows {n_o} (eligible fragment) ms={rec.get('ms')}")
                else:
                    out.append(f"BAD  {uid} in an eligible run: {self.dbwide[uid]} must answer NOT_CALLED_OTHER_OWNERS_ROWS with a count >= 1; "
                               f"got {str(rec.get('res'))[:120]!r}, other owners' rows {n_o!r}")
                    bad += 1
            elif uid in self.dbwide and not (isinstance(rec.get('other_owners_rows'), int) and rec.get('other_owners_rows') == 0):
                out.append(f"BAD  {uid} other owners' rows {rec.get('other_owners_rows')!r}: {self.dbwide[uid]} not called")
                bad += 1
            elif self.unit_good(uid, rec):
                out.append(f"GOOD {uid} {str(rec.get('res'))[:120]} ms={rec.get('ms')}")
            else:
                out.append(f"BAD  {uid} {str(rec.get('res'))[:300]} ms={rec.get('ms')}")
                bad += 1
        extra = sorted(k for k in res if k.startswith('unit:') and k[5:] not in exp)
        if extra:
            out.append(f'BAD  units not of this call: {extra}')
            bad += 1
        if res.get('rollback_part') != 'ok':
            out.append(f"BAD  rollback part {res.get('rollback_part')!r}")
            bad += 1
        if res.get('cut') is not None and not not_run:
            out.append('BAD  a cut record but no unit recorded not_run')
            bad += 1
        if not_run and res.get('cut') is None:
            out.append('BAD  units recorded not_run without a cut record')
            bad += 1
        n = len(exp)
        if bad:
            out.append(f'NOT OK {mode}: units={n} problems={bad} not_run={not_run}')
            return out, 'NOT OK'
        if res.get('cut') is not None:
            out.append(f"CUT {mode}: no unit started after {CUT_AFTER_S} s ({json.dumps(res.get('cut'))}); units={n} not_run={not_run}; "
                       'not judged; do not re-send (a finer split is a new commit)')
            return out, 'CUT'
        out.append(f'OK {mode}: units={n} problems=0')
        return out, 'OK'

    def family(self, mode):
        s = self.STAGE_OF_MODE.get(mode, '')
        return (s.split('-')[0] + ('-m' if is_race(s) and s.endswith('-m') else '')) if '-' in s else s

    def verdict(self, raws):
        """(lines, verdict) over several outputs: for each family given, every call of it present exactly once"""
        out, by_mode, bad = [], {}, 0
        for i, raw in enumerate(raws, 1):
            mode = None
            if stmt_timeout(raw) != 'ok':
                _p, res = transport(raw, self.result_marker)
                mode = res.get('mode') if isinstance(res, dict) else None
            if mode not in self.MODES:
                out.append(f'output {i}: no stage result to place (cancelled, refused or not a result): give it to `report` with its mode')
                bad += 1
                continue
            by_mode.setdefault(mode, []).append(raw)
        fams = sorted({self.family(m) for m in by_mode})
        if not raws:
            out.append('no output given')
            bad += 1
        cut = 0
        for fam in fams:
            for mode in [m for m in self.MODES if self.family(m) == fam]:
                got = by_mode.get(mode, [])
                if len(got) != 1:
                    out.append(f'{mode}: {"MISSING" if not got else f"given {len(got)} times"}')
                    bad += 1
                    continue
                lines, v = self.report(got[0], mode)
                out.append(lines[-1])
                bad += v == 'NOT OK'
                cut += v == 'CUT'
        if bad:
            out.append(f'NOT OK verdict: families={",".join(fams) or "-"} problems={bad}')
            return out, 'NOT OK'
        if cut:
            out.append(f'CUT verdict: families={",".join(fams)} cut={cut}; not judged')
            return out, 'CUT'
        out.append(f'OK verdict: families={",".join(fams)} calls={len(by_mode)}')
        return out, 'OK'

    # ---------------------------------------------------------------------------------------- selftest
    def picks(self):
        """the stages and units the selftest mutates, derived from the folder's own stages"""
        hosted = [s for s in self.STAGES if not is_race(s) and self.stage_class(s) != 'DRY-RUN ONLY' and self.units_of(s)]
        two = next(s for s in hosted if len(self.units_of(s)) >= 2)
        other = next(s for s in hosted if s != two)
        dro = [s for s in self.STAGES if not is_race(s) and self.stage_class(s) == 'DRY-RUN ONLY']
        muts = [s for s in self.STAGES if is_mutants(s)]
        mstage = next(s for s in muts if len([u for u in self.M.STAGE_UNITS[s] if self.M.PLANNED[u][0] == 'mutant']) >= 2)
        race = next((s for s in self.STAGES if is_race(s) and self.M.STAGE_UNITS[s]), None)
        f1 = lambda s: next(iter(self.files_of(s)))
        dbw = [(u, next(f for s in self.STAGES if u in self.M.STAGE_UNITS[s] for f in self.files_of(s) if f'/*UNIT:{u}*/' in self.HARNESSES[f]))
               for u in self.dbwide]
        return {'dbw': dbw, 'two': two, 'other': other, 'f_two': f1(two), 'f_other': f1(other), 'f_first': f1(hosted[0]),
                'dro': dro, 'f_dro': [f1(s) for s in dro], 'mstage': mstage, 'race': race,
                'race_b': list(self.files_of(race))[1] if race else None}

    def report_selftest(self, green_ok=False):
        M, P = self.M, self.picks()
        RM = self.result_marker
        env = lambda obj, code='P0001', http='kt-sql: HTTP 400', marker=RM: (
            json.dumps({'message': f'Failed to run sql query: ERROR:  {code}: {marker} ' + json.dumps(obj) + '\nCONTEXT:  x'}) + f'\n{http}\n')
        # 57014 as the transport returns it (shape transcribed from ../backlog-4244/results-2026-11-14.txt:7427)
        t57 = json.dumps({'message': 'Failed to run sql query: ERROR:  57014: canceling statement due to statement timeout\nCONTEXT:  PL/pgSQL function inline_code_block line 9 at PERFORM\n'}) + '\nkt-sql: HTTP 400\n'
        t25 = json.dumps({'message': 'transport failure: FATAL:  25P04: terminating connection due to transaction timeout'}) + '\nkt-sql: HTTP 599\n'

        def good(mode):
            r = {'mode': mode, 'scaffold': False, 'rollback_part': 'ok', 't_start': 'x', 't_end': 'y', 'fixture': {'res': 'ok', 'ms': 3}}
            for uid in self.expected_units(mode):
                kind = 'neg' if uid == M.NEG else (M.PLANNED[uid][0] if uid in M.PLANNED else 'hold')
                r['unit:' + uid] = {'res': {'neg': 'NOT_APPLIED', 'mutant': 'CAUGHT', 'hold': 'HELD 3000 ms'}.get(kind, 'PASS'), 'ms': 5}
                if uid in self.calls_trapping:
                    r['unit:' + uid]['wrapper_outcome'] = 'ok'
                if uid in self.dbwide:
                    r['unit:' + uid]['other_owners_rows'] = 0
            return r
        two, other, ms = P['two'], P['other'], P['mstage']
        u2, uo = self.units_of(two), self.units_of(other)
        mut = next(u for u in M.STAGE_UNITS[ms] if M.PLANNED[u][0] == 'mutant')
        cp = lambda d: json.loads(json.dumps(d))
        cases = [(f'{m}: all good', m, env(good(m)), 'OK') for m in self.MODES]
        m = good(ms); m['unit:' + mut]['res'] = 'MISSED'
        cases.append((f'{ms}: a mutant not caught', ms, env(m), 'OK' if green_ok else 'NOT OK'))
        m = good(ms); m['unit:' + M.NEG]['res'] = 'APPLIED'
        cases.append((f'{ms}: the negative control applied', ms, env(m), 'NOT OK'))
        c = good(two); c['unit:' + u2[0]]['res'] = 'FAIL: x'
        cases.append((f'{two}: a control fails', two, env(c), 'NOT OK'))
        c = good(two); c['unit:' + u2[0]]['res'] = 'PLACEHOLDER'
        cases.append((f'{two}: a placeholder unit', two, env(c), 'NOT OK'))
        c = good(two); c['scaffold'] = True
        cases.append((f'{two}: the scaffold flag set', two, env(c), 'NOT OK'))
        c = good(two); del c['unit:' + u2[1]]
        cases.append((f'{two}: a unit missing', two, env(c), 'NOT OK'))
        c = good(two); c['unit:' + uo[0]] = {'res': 'PASS'}
        cases.append((f'{two}: a unit of another stage', two, env(c), 'NOT OK'))
        c = good(two); c['rollback_part'] = 'ERROR 42501'
        cases.append((f'{two}: the rollback part failed', two, env(c), 'NOT OK'))
        c = good(two); c['cut'] = {'before': u2[1], 'elapsed_ms': 22050}
        for uid in u2[1:]:
            c['unit:' + uid] = {'not_run': True}
        cases.append((f'{two}: cut before its second unit (the rest not run)', two, env(c), 'CUT'))
        c2 = cp(c); c2['unit:' + uo[0]] = {'res': 'PASS'}
        cases.append((f'{two}: cut, and a unit of another stage', two, env(c2), 'NOT OK'))
        c3 = cp(c); del c3['cut']
        cases.append((f'{two}: not_run without a cut record', two, env(c3), 'NOT OK'))
        cases.append((f'{two}: cancelled at a statement bound (57014)', two, t57, 'CUT'))
        cases.append((f'{two}: ended by a session-ending limit (25P04)', two, t25, 'NOT OK'))
        cases.append((f'{two}: HTTP 200 (committed)', two, env(good(two), http='kt-sql: HTTP 200'), 'NOT OK'))
        cases.append((f'{two}: another SQLSTATE', two, env(good(two), code='42501'), 'NOT OK'))
        cases.append((f'{two}: the {other} output given', two, env(good(other)), 'NOT OK'))
        cases.append(('fixtures: the guard refused', self.MODES[0], env({}, marker=f'{self.label} refuses to run: TEST DATABASE ONLY (test database marker absent)'), 'NOT OK'))
        rb = None
        if P['race']:
            ra, rb = list(self.files_of(P['race']).values())
            cases.append((f'{ra}: the session B output given', ra, env(good(rb)), 'NOT OK'))
            self.n_race_cases += 1
        cases.append(('an unknown mode', 'mutants', env(good(ms)), 'NOT OK'))
        cl = lambda m: f"call: 2026-12-03T00:00:00Z\t1.0s\tMad/{self.rel}/{[os.path.basename(f) for f, x in self.MODE_OF.items() if x == m][0]}\trepo {'0' * 32}\tsent {'0' * 32}\tkt-sql: HTTP 599\t{m}\n"
        SRC = 'source: test-project 2026-12-03T00:00:01Z 0a1b2c3d\n'
        ext = lambda obj, pre='ERROR:  P0001: ', hdr=None: SERVER_LOG_PREFIX + (SRC + cl(two) if hdr is None else hdr) + pre + RM + ' ' + json.dumps(obj) + '\n'
        cases.append((f'{two}: a server-log extract of a good result', two, ext(good(two)), 'OK'))
        cases.append((f'{two}: a server-log extract without the ERROR prefix', two, ext(good(two), ''), 'OK'))
        c = good(two); c['unit:' + u2[0]]['res'] = 'FAIL: x'
        cases.append((f'{two}: a server-log extract with a failed unit', two, ext(c), 'NOT OK'))
        cases.append((f'{two}: a server-log extract cut inside its JSON', two, ext(good(two))[:-20], 'NOT OK'))
        cases.append((f'{two}: a server-log extract of another message', two, SERVER_LOG_PREFIX + 'ERROR:  P0001: OTHER {}\n', 'NOT OK'))
        cases.append((f'{two}: a raw RAISE text without the SERVER-LOG EXTRACT line', two, RM + ' ' + json.dumps(good(two)), 'NOT OK'))
        c = good(two); c['fixture'] = {'res': 'ERROR P0001 FIXTURE_CHECK reader answered'}
        cases.append((f'{two}: the fixture failed by fx_check (FIXTURE_CHECK)', two, env(c), 'NOT OK'))
        c = good(two); c['fixture'] = {'res': 'ERROR 23505 duplicate key'}
        cases.append((f'{two}: the fixture failed', two, env(c), 'NOT OK'))
        c = good(two); del c['fixture']
        cases.append((f'{two}: the fixture record missing', two, env(c), 'NOT OK'))
        c = good(two); c['unit:' + u2[0]] = {'not_run': True, 'reason': 'fixture_failed'}
        cases.append((f'{two}: a unit not run (fixture_failed) while the fixture says ok', two, env(c), 'NOT OK'))
        c = good(two); c['not_applicable'] = 'ledger: requires 20261203100000'
        cases.append((f'{two}: not applicable (ledger)', two, env(c), 'NOT OK'))
        c = good(two); c['unit:' + u2[0]]['res'] = 'PASS ' + 'x' * 70000
        cases.append((f'{two}: a result above 64 KB', two, env(c), 'NOT OK'))
        # B1-c3: the source and call header lines are required, and the call must be this mode's file
        cases.append((f'{two}: a server-log extract without its source: line', two, ext(good(two), hdr=cl(two)), 'NOT OK'))
        cases.append((f'{two}: a server-log extract without its call: line', two, ext(good(two), hdr=SRC), 'NOT OK'))
        cases.append((f'{two}: a server-log extract whose call: line is another stage file (wrong mode)', two, ext(good(two), hdr=SRC + cl(other)), 'NOT OK'))
        for u, f in P['dbw'][:1]:
            md = self.MODE_OF[f]
            c = good(md); c['unit:' + u]['other_owners_rows'] = 3
            cases.append((f"{md}: {u} found other owners' rows (count 3)", md, env(c), 'NOT OK'))
            c = good(md); del c['unit:' + u]['other_owners_rows']
            cases.append((f"{md}: {u} without its count", md, env(c), 'NOT OK'))
        for u in list(self.calls_trapping)[:1]:
            md = next(m for m in self.MODES if u in self.expected_units(m))
            c = good(md); c['unit:' + u]['wrapper_outcome'] = 'timeout'
            cases.append((f'{md}: {u} wrapper answered timeout', md, env(c), 'NOT OK'))
        fails = 0
        for name, mode, raw, want in cases:
            _l, got = self.report(raw, mode)
            fails += got != want
            print(('ok   ' if got == want else 'FAIL ') + f'report {name}: {got}, expected {want}')
        mmodes = [m for m in self.MODES if self.family(m) == 'mutants']
        rmodes = [m for m in self.MODES if self.family(m) == 'races']
        allm, allr = [env(good(m)) for m in mmodes], [env(good(m)) for m in rmodes]
        m = good(ms); m['unit:' + mut]['res'] = 'MISSED'
        missed = [env(m) if mm == ms else r for mm, r in zip(mmodes, allm)]
        last = mmodes[-1]
        cutm = good(last)
        lu = self.units_of(self.STAGE_OF_MODE[last])
        cutm['cut'] = {'before': lu[-1]}; cutm['unit:' + lu[-1]] = {'not_run': True}
        vcases = [('mutants: all good', allm, 'OK'), ('mutants: all, reverse order', allm[::-1], 'OK'),
                  (f'mutants: {last} missing', allm[:-1], 'NOT OK'), (f'mutants: {mmodes[0]} given twice', allm + allm[:1], 'NOT OK'),
                  (f'mutants: a mutant not caught in {ms}', missed, 'OK' if green_ok else 'NOT OK'),
                  ('mutants: one cancelled at a statement bound (57014)', allm[:-1] + [t57], 'NOT OK'),
                  ('mutants: one cut by its check', allm[:-1] + [env(cutm)], 'CUT'),
                  ('no output', [], 'NOT OK')]
        if rb:
            vcases += [('races: all sessions good', allr, 'OK'),
                       (f'races: session {rb} missing', [r for r, mm in zip(allr, rmodes) if mm != rb], 'NOT OK')]
            self.n_race_cases += 2
        for name, raws, want in vcases:
            _l, got = self.verdict(raws)
            fails += got != want
            print(('ok   ' if got == want else 'FAIL ') + f'verdict {name}: {got}, expected {want}')
        return fails

    def text_cases(self):
        """[(name, file, old, new, the rule it must trip)] on the generated texts"""
        P = self.P = self.picks()
        ht, two, other = P['f_two'], P['two'], P['other']
        u2 = self.M.STAGE_UNITS[two]
        stage_line = f"SET LOCAL statement_timeout = '{STAGE_BOUND_S}s';\n"
        one_cut = f"interval '{CUT_AFTER_S} seconds' THEN   /*CUT:check*/"
        ph = UNDO_ANCHOR
        lb = self.label
        cases = [
            ('the guard removed (hosted-bound stage)', ht, f"  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN\n    RAISE EXCEPTION '{lb} refuses to run: TEST DATABASE ONLY (test database marker absent)';\n  END IF;\n", '', 'test database marker'),
            ('the guard moved after the stage block', P['f_first'], self.guard(False), None, 'the guard is not the first statement'),
            ('the statement-level bound removed', ht, stage_line, '', 'under statement_timeout'),
            ('the stage bound raised to 29 s (worst case over 30 s)', ht, stage_line, "SET LOCAL statement_timeout = '29s';\n", 'worst case'),
            ('the stage bound lowered below the cut threshold (20 s)', ht, stage_line, "SET LOCAL statement_timeout = '20s';\n", 'below the stage bound (20 s)'),
            ('the guard bound removed', P['f_first'], f"SET LOCAL statement_timeout = '{GUARD_BOUND_S}s';\n", '', 'without a statement_timeout'),
            ('lock_timeout removed', P['f_first'], "SET LOCAL lock_timeout = '3s';\n", '', 'lock_timeout 3s is not set'),
            ('the cut threshold moved past the bound (26 s)', ht, one_cut, one_cut.replace(f"'{CUT_AFTER_S} seconds'", "'26 seconds'"), 'below the stage bound'),
            ('the cut check before one unit removed', ht, f"  IF NOT cut AND clock_timestamp() - now() > {one_cut}\n", "  IF false THEN\n", 'preceded by the cut check'),
            ('a session-ending limit added to a hosted-bound stage', ht, stage_line, stage_line + "SET LOCAL transaction_timeout = '30s';\n", 'session-ending limit (transaction_timeout)'),
            ('an idle-session limit added to a hosted-bound stage', P['f_first'], stage_line, stage_line + "SET LOCAL idle_in_transaction_session_timeout = '30s';\n", 'session-ending limit (idle_in_transaction_session_timeout)'),
            ('a handler that catches 57014 by name', ht, "    EXCEPTION WHEN OTHERS THEN\n", "    EXCEPTION WHEN query_canceled THEN res := 'x';\n    WHEN OTHERS THEN\n", 'catches 57014'),
            *[(f'a DRY-RUN ONLY stage without the refusal ({f})', f, self.REFUSE_HOSTED, '', 'without the dry-run-only guard') for f in P['f_dro'][:2]],
            ('a DRY-RUN ONLY stage given the hosted guard', P['f_dro'][-1], self.REFUSE_HOSTED, f"  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN RAISE EXCEPTION 'x'; END IF;\n", 'without the dry-run-only guard'),
            ('two marker occurrences in a hosted-bound stage', P['f_first'], '-- ONE call that ends', f'-- marker {HOSTED_MD5}\n-- ONE call that ends', 'exactly one test database marker'),
            ('a trigger dropped in a hosted-bound stage', ht, ph, "      DROP TRIGGER x ON public.cloud_messages;\n" + ph, 'trigger dropped or disabled'),
            ('a body of 250,000 characters (repeat) in a hosted-bound stage', ht, ph, "      res := repeat('a', 250000);\n" + ph, 'a body above'),
            (f'a plain 250,000-character literal in the second unit of {two}', ht, self.unit(u2[1]),
             self.unit(u2[1]).replace(ph, "      res := '" + 'a' * 250000 + "';\n" + ph), 'a body above'),
            (f'a plain 250,000-character literal in the first unit of {other}', P['f_other'], self.unit(self.M.STAGE_UNITS[other][0]),
             self.unit(self.M.STAGE_UNITS[other][0]).replace(ph, "      res := '" + 'a' * 250000 + "';\n" + ph), 'a body above'),
            ('a second statement after the stage block', ht, f'END $stage{self.tag}$;\n', f'END $stage{self.tag}$;\nSELECT 1;\n', 'is not the last statement'),
            ('the final RAISE removed (the call would commit)', ht, f"  RAISE EXCEPTION '{self.result_marker} %', r;\n", '', '0 result blocks'),
            ('the rollback part removed', ht, '   /*ROLLBACK:part*/', '', 'the rollback part is not once'),
            ('a unit in two stages (text)', P['f_other'], '  -- the rollback part', self.unit(u2[0]) + '  -- the rollback part', f"{other} holds ['{u2[0]}']"),
            ('a unit in no stage (text)', ht, self.unit(u2[1]), '', f"{two} holds ['{u2[1]}']"),
            # C1: the class forms of the timeout error
            ('a handler WHEN operator_intervention', ht, "    EXCEPTION WHEN OTHERS THEN\n", "    EXCEPTION WHEN operator_intervention THEN res := 'x';\n    WHEN OTHERS THEN\n", 'catches 57014'),
            ("a handler WHEN SQLSTATE '57000'", ht, "    EXCEPTION WHEN OTHERS THEN\n", "    EXCEPTION WHEN SQLSTATE '57000' THEN res := 'x';\n    WHEN OTHERS THEN\n", 'catches 57014'),
            ('a handler WHEN unique_violation OR query_canceled', ht, "    EXCEPTION WHEN OTHERS THEN\n", "    EXCEPTION WHEN unique_violation OR query_canceled THEN res := 'x';\n    WHEN OTHERS THEN\n", 'catches 57014'),
            # C3: the undo
            ("a unit's RAISE 'undo-unit' removed", ht, "      RAISE EXCEPTION 'undo-unit';\n", '', "has 0 RAISE EXCEPTION 'undo-unit'"),
            ("a unit's RAISE 'undo-unit' doubled", ht, "      RAISE EXCEPTION 'undo-unit';\n", "      RAISE EXCEPTION 'undo-unit';\n      RAISE EXCEPTION 'undo-unit';\n", "has 2 RAISE EXCEPTION 'undo-unit'"),
            # C4: statement_timeout only at top level; no transaction control or plain SET in an EXECUTEd text
            ('set_config of statement_timeout inside a unit', ht, ph, "      PERFORM set_config('statement_timeout', '0', true);\n" + ph, 'statement_timeout appears 3 times'),
            ('SET LOCAL statement_timeout by EXECUTE inside a unit', ht, ph, "      EXECUTE $q$SET LOCAL statement_timeout = '0'$q$;\n" + ph, 'statement_timeout appears 3 times'),
            ('COMMIT by EXECUTE inside a unit', ht, ph, "      EXECUTE 'COMMIT';\n" + ph, 'transaction control or a SET without LOCAL'),
            ('SAVEPOINT in an EXECUTEd dollar text', ht, ph, "      EXECUTE $x$SELECT 1; SAVEPOINT a$x$;\n" + ph, 'transaction control or a SET without LOCAL'),
            ('a SET without LOCAL by EXECUTE', ht, ph, "      EXECUTE 'SET search_path = public';\n" + ph, 'transaction control or a SET without LOCAL'),
            # C2: a deployed function that catches 57014, called from an undeclared unit or outside the units
            (f'an undeclared unit calls {TRAP_PICK}', ht, ph, f"      PERFORM public.{TRAP_PICK}('x', NULL, 'x', 'x', 1);\n" + ph, f'calls {TRAP_PICK}, which catches 57014'),
            (f'{TRAP_PICK} called with quoted identifiers', ht, ph, f'      PERFORM "public"."{TRAP_PICK}"(1);\n' + ph, f'calls {TRAP_PICK}, which catches 57014'),
            (f'{TRAP_VIA} (a transitive entry) called from an undeclared unit', ht, ph, f'      PERFORM {TRAP_VIA}(1);\n' + ph, f'calls {TRAP_VIA}, which catches 57014'),
            ("the undo RAISE moved into the handler", ht, "      RAISE EXCEPTION 'undo-unit';\n    EXCEPTION WHEN OTHERS THEN\n",
             "      NULL;\n    EXCEPTION WHEN OTHERS THEN\n      RAISE EXCEPTION 'undo-unit';\n", "is not the statement right before its EXCEPTION WHEN OTHERS"),
            (f'{TRAP_PICK} called in the rollback part', ht, "  r := r || jsonb_build_object('rollback_part'", f"  PERFORM public.{TRAP_PICK}('x', NULL, 'x', 'x', 1);\n  r := r || jsonb_build_object('rollback_part'", 'outside any unit'),
        ]
        for u, f in P['dbw'][:1]:
            fn = self.dbwide[u]
            pre = f"      n_other := ({self.dbwide_sql[fn]});   /*PRECOND:{fn}*/\n"
            cases += [
                (f'the precondition of {u} removed', f, pre, '', 'without its zero-count precondition first'),
                (f'{fn} called from an undeclared unit', ht, ph, f"      PERFORM public.{fn}(false, 1, 1);\n" + ph, 'without being declared in DBWIDE_CALLS'),
            ]
        if P['race_b']:
            cases.append(('the guard block removed whole (race session)', P['race_b'], self.guard(False), '', 'the guard is not the first statement'))
            self.n_race_cases += 1
        # K-3: installed function bodies
        cases += self.install_cases()
        return cases

    def install_cases(self):
        """K-3 mutations on a unit that EXECUTEs a function definition taken from the migrations"""
        P = self.P
        ht, two = P['f_two'], P['two']
        u2 = self.M.STAGE_UNITS[two]
        ph = UNDO_ANCHOR
        src = open(os.path.join(MIGRATIONS, '20261123140000_backlog_4263_mcp_message_tools.sql'), encoding='utf-8').read()
        m = re.search(r'CREATE OR REPLACE FUNCTION public\.mcp_get_message\(.*?AS (\$\w*\$)(.*?)\1;', src, re.S)
        stmt, body = m.group(0), m.group(2)
        assert '$inst$' not in stmt and traps_cancel(body), 'the 140000 mcp_get_message text'
        inst = lambda text: "      EXECUTE $inst$" + text + "$inst$;\n"
        changed = stmt.replace(body, body.replace('BEGIN', 'BEGIN ', 1), 1)
        self.install_green = (ht, self.HARNESSES[ht].replace(self.unit(u2[0]), self.unit(u2[0]).replace(ph, inst(stmt) + ph), 1))
        return [
            ('an installed body catching 57014 with one character changed (md5 not allowed)', ht, ph, inst(changed) + ph, 'catches 57014'),
            ('an allowed body followed in its EXECUTE string by a DO block with WHEN operator_intervention', ht, ph,
             inst(stmt + "\nDO $d$ BEGIN PERFORM 1; EXCEPTION WHEN operator_intervention THEN NULL; END $d$;") + ph, 'catches 57014'),
            ('an allowed installed body called from an undeclared unit', ht, ph,
             inst(stmt) + "      PERFORM public.mcp_get_message('x', NULL, 'x', 'x', 1);\n" + ph, 'which catches 57014, without being declared'),
        ]

    def data_cases(self):
        """[(name, stage_units, rebuild?, the rule it must trip)] on the stage data"""
        P, M = self.picks(), self.M
        two, other, ms = P['two'], P['other'], P['mstage']
        victim = M.STAGE_UNITS[two][-1]
        su = lambda **kw: {**M.STAGE_UNITS, **kw}
        mut = next(u for u in M.STAGE_UNITS[ms] if M.PLANNED[u][0] == 'mutant')
        st = M.STAGE_UNITS['static'][0]
        merge = [s for s in self.STAGES if not is_race(s) and not is_mutants(s) and s != two]
        cases = [
            ('a unit in two stages (data)', su(**{other: M.STAGE_UNITS[other] + [victim]}), False, 'is in 2 stages'),
            ('a unit in no stage (data)', su(**{two: [u for u in M.STAGE_UNITS[two] if u != victim]}), False, 'is in 0 stages'),
            ('a unit in no stage (data and text)', su(**{two: [u for u in M.STAGE_UNITS[two] if u != victim]}), True, 'is in 0 stages'),
            ('an id that is not planned', su(**{two: M.STAGE_UNITS[two] + ['ZZ_unplanned']}), False, 'is not a planned id'),
            (f'a mutant in {two}', su(**{two: M.STAGE_UNITS[two] + [mut], ms: [u for u in M.STAGE_UNITS[ms] if u != mut]}), True, 'not a mutants or races stage'),
            ('a static check in a database stage', su(**{two: M.STAGE_UNITS[two] + [st], 'static': [u for u in M.STAGE_UNITS['static'] if u != st]}), True, 'the static check'),
            (f'every non-race, non-mutants stage merged into {two} (over the budget)',
             su(**{two: M.STAGE_UNITS[two] + [u for s in merge for u in M.STAGE_UNITS[s]], **{s: [] for s in merge}}), True, f'{two} is estimated at'),
        ]
        hosted_race = next((s for s in self.STAGES if is_race(s) and self.stage_class(s) != 'DRY-RUN ONLY'), None)
        race_mut = next((u for s in self.STAGES if is_race(s) and self.stage_class(s) == 'DRY-RUN ONLY' for u in M.STAGE_UNITS[s]
                         if M.PLANNED[u][0] == 'mutant'), None)
        if hosted_race and race_mut:
            src = next(s for s in self.STAGES if race_mut in M.STAGE_UNITS[s])
            cases.append((f'a race mutant in the hosted {hosted_race}',
                          su(**{hosted_race: M.STAGE_UNITS[hosted_race] + [race_mut], src: [u for u in M.STAGE_UNITS[src] if u != race_mut]}),
                          True, 'which is not DRY-RUN ONLY'))
        trig = [u for u, v in M.PLANNED.items() if 'drops_trigger' in v[3]]
        if trig:
            src = next(s for s in self.STAGES if trig[0] in M.STAGE_UNITS[s])
            cases.append((f'a trigger-dropping mutant in {two} with the hosted guard kept',
                          su(**{two: M.STAGE_UNITS[two] + [trig[0]], src: [u for u in M.STAGE_UNITS[src] if u != trig[0]]}), False,
                          f'{P["f_two"]}: DRY-RUN ONLY stage without the dry-run-only guard'))
        return cases

    def k5_selftest(self, verdict_line):
        """K-5 (i)-(v) and K-3b: red and green cases on the generated texts and on kits built with other inputs"""
        fails = 0
        P = self.P
        ht, two = P['f_two'], P['two']
        u0 = self.M.STAGE_UNITS[two][0]
        ph = UNDO_ANCHOR
        blk = self.unit(u0)
        if self.HARNESSES[ht].count(blk) != 1 or blk.count(ph) != 1:
            print(f'FAIL MUTATION NOT APPLIED k5: the unit {u0} or its undo line is not exactly once in {ht}')
            return 1
        inst = lambda text: "      EXECUTE $inst$" + text + "$inst$;\n"
        src = open(os.path.join(MIGRATIONS, '20261123140000_backlog_4263_mcp_message_tools.sql'), encoding='utf-8').read()
        m = re.search(r'CREATE OR REPLACE FUNCTION public\.mcp_get_message\(.*?AS (\$\w*\$)(.*?)\1;', src, re.S)
        stmt, body = m.group(0), m.group(2)

        def run(name, kit, new_blk, want=None):
            h = {**kit.HARNESSES, ht: kit.HARNESSES[ht].replace(blk, new_blk, 1)}
            if h[ht] == kit.HARNESSES[ht] or kit.HARNESSES[ht].count(blk) != 1:
                print(f'FAIL MUTATION NOT APPLIED {name}')
                return 1
            print(f'MUTATION APPLIED {name}')
            pr = kit.stage_problems(h)
            if want is None:   # a green case: no problem at all in the mutated file
                bad = [x for x in pr if x.startswith(ht)]
                print(('ok   green: ' if not bad else 'FAIL not green: ') + name + (f' -> {bad[0]}' if bad else ''))
                return bool(bad)
            return verdict_line(name, pr, want)
        ell = '\u2026'
        # (i) non-ASCII: allowed only inside an allowed installed body, never escaped
        fails += run('K-5(i): U+2026 in a unit comment outside any body', self, blk.replace(ph, f'      -- see{ell}\n' + ph), 'outside printable ASCII')
        b_ell = body.replace('BEGIN', '-- note' + ell + '\nBEGIN', 1)
        k_ell = Kit(**{**self._args, 'generated_bodies': tuple(self._args.get('generated_bodies') or ()) + (b_ell,),
                       'declared_mutants': ((body, b_ell),)})
        st_ell = stmt.replace(body, b_ell, 1)
        fails += run('K-5(i): U+2026 inside an allowed installed body (green)', k_ell, blk.replace(ph, inst(st_ell) + ph))
        fails += run('K-5(i): U+2026 inside an installed body with one other character changed', k_ell,
                     blk.replace(ph, inst(st_ell.replace('BEGIN', 'BEGIN ', 1)) + ph), 'outside printable ASCII')
        # (ii) D1 on the stripped text: an allowed body's own handler is not seen; the unit's misplaced undo still is
        undo = "      RAISE EXCEPTION 'undo-unit';\n    EXCEPTION WHEN OTHERS THEN\n"
        moved = "      NULL;\n    EXCEPTION WHEN OTHERS THEN\n      RAISE EXCEPTION 'undo-unit';\n"
        assert blk.count(undo) == 1
        fails += run('K-5(ii): an allowed body installed in a unit (green: its handlers are not the unit\'s)', self, blk.replace(ph, inst(stmt) + ph))
        fails += run('K-5(ii): the undo RAISE moved into the handler of a unit that installs an allowed body', self,
                     blk.replace(ph, inst(stmt) + ph).replace(undo, moved), 'is not the statement right before its EXCEPTION WHEN OTHERS')
        # (iii) a quoted signature is not a call; a call (also inside an EXECUTEd literal) is
        t2 = 'public._mcp_todo_call(text,bytea,text,text,jsonb)'
        if '_mcp_todo_call' in self.trapping:
            fails += run('K-5(iii): PERFORM public._mcp_todo_call(...) from an undeclared unit', self,
                         blk.replace(ph, "      PERFORM public._mcp_todo_call('a', NULL, 'b', 'c', '{}'::jsonb);\n" + ph), 'calls _mcp_todo_call, which catches 57014')
        fails += run(f"K-5(iii): EXECUTE 'SELECT public.{TRAP_PICK}(...)' from an undeclared unit", self,
                     blk.replace(ph, f"      EXECUTE 'SELECT public.{TRAP_PICK}(NULL, NULL, NULL, NULL, 1)';\n" + ph), f'calls {TRAP_PICK}, which catches 57014')
        fails += run('K-5(iii): regprocedure literals in a unit (green)', self,
                     blk.replace(ph, f"      PERFORM '{t2}'::regprocedure;\n      PERFORM to_regprocedure('public.{TRAP_PICK}(text,bytea,text,text,integer)');\n"
                                     f"      PERFORM pg_catalog.regprocedure('{t2}');\n" + ph))
        # (iv) SET without LOCAL: skipped only for an EXECUTEd text that is a migration file or the folder's apply/rollback
        mf = '20261112170000_backlog_4238_mcp_oauth_server.sql'
        mt = open(os.path.join(MIGRATIONS, mf), encoding='utf-8').read()
        assert re.search(r'(?m)^SET ROLE ', mt) and '$mx$' not in mt
        fails += run(f'K-5(iv): the migration text {mf[:14]} EXECUTEd in a unit (green; it holds SET ROLE)', self,
                     blk.replace(ph, '      EXECUTE $mx$' + mt + '$mx$;\n' + ph))
        fails += run('K-5(iv): EXECUTE \'SET ROLE postgres\' on its own', self, blk.replace(ph, "      EXECUTE 'SET ROLE postgres';\n" + ph),
                     'a SET without LOCAL')
        fails += run(f'K-5(iv): the migration text {mf[:14]} with one byte changed', self,
                     blk.replace(ph, '      EXECUTE $mx$' + mt.replace('SET ROLE', 'SET  ROLE', 1) + '$mx$;\n' + ph), 'a SET without LOCAL')
        fails += run(f'K-5(iv): the migration text {mf[:14]} followed by SET LOCAL statement_timeout (still checked)', self,
                     blk.replace(ph, '      EXECUTE $mx$' + mt + "$mx$;\n      EXECUTE $q$SET LOCAL statement_timeout = '0'$q$;\n" + ph), 'statement_timeout appears 3 times')
        # (v) the trapping list and README as of the folder's own version: a later migration changes neither
        import tempfile
        last_v = max(x[:14] for x in os.listdir(MIGRATIONS) if x.endswith('.sql'))
        with tempfile.TemporaryDirectory() as tmp:
            for x in os.listdir(MIGRATIONS):
                if x.endswith('.sql'):
                    os.symlink(os.path.join(os.path.abspath(MIGRATIONS), x), os.path.join(tmp, x))
            later = ('CREATE OR REPLACE FUNCTION public.mcp_get_message(p text) RETURNS text LANGUAGE plpgsql AS $f$ BEGIN RETURN p; END $f$;\n'
                     'CREATE OR REPLACE FUNCTION public.zz_later_trap() RETURNS void LANGUAGE plpgsql AS $f$ BEGIN PERFORM 1; '
                     'EXCEPTION WHEN query_canceled THEN NULL; END $f$;\n')
            open(os.path.join(tmp, '99991231000000_synthetic_later.sql'), 'w').write(later)
            moved_all = derive_trapping(tmp) != derive_trapping(MIGRATIONS)
            a = Kit(**{**self._args, 'trapping_upto': last_v})
            b = Kit(**{**self._args, 'trapping_upto': last_v, 'mig_dir': tmp})
            same = a.trapping == b.trapping and a.readme() == b.readme()
        print(('ok   ' if moved_all and same else 'FAIL ') + f'K-5(v): a synthetic later migration changes neither the list nor the README '
              f'(it would change the unbounded list: {moved_all}; list and README equal at {last_v}: {same})')
        fails += not (moved_all and same)
        # K-3b: a generated body that catches the cancel must be a migration body or a declared mutant catching it the same way
        junk = "\nBEGIN\n  PERFORM 1;\nEXCEPTION WHEN query_canceled THEN\n  NULL;\nEND\n"
        kj = Kit(**{**self._args, 'generated_bodies': tuple(self._args.get('generated_bodies') or ()) + (junk,)})
        junk_stmt = 'CREATE OR REPLACE FUNCTION public.junk4271() RETURNS void LANGUAGE plpgsql AS $j$' + junk + '$j$'
        fails += run('K-3b: a generated body with a handler no migration has, installed as public.junk4271', kj,
                     blk.replace(ph, inst(junk_stmt) + ph), 'catches 57014')
        print('MUTATION APPLIED K-3b: the same body only listed in generated_bodies')
        fails += verdict_line('K-3b: the same body only listed in generated_bodies', kj.stage_problems(kj.HARNESSES), 'K-3b: a generated body')
        mutant = body.replace('BEGIN', 'BEGIN\n  PERFORM 1;', 1)
        assert traps_cancel(mutant) == traps_cancel(body)
        km = Kit(**{**self._args, 'generated_bodies': tuple(self._args.get('generated_bodies') or ()) + (mutant,), 'declared_mutants': ((body, mutant),)})
        fails += run('K-3b: a declared mutant whose source catches the cancel the same way (green)', km, blk.replace(ph, inst(stmt.replace(body, mutant, 1)) + ph))
        plain = next(b.group(2) for b in re.finditer(r'(?is)\bAS\s+(\$[A-Za-z_0-9]*\$)(.*?)\1', src) if not traps_cancel(b.group(2)) and 'BEGIN' in b.group(2))
        added = plain.replace('BEGIN', 'BEGIN\n  BEGIN PERFORM 1; EXCEPTION WHEN query_canceled THEN NULL; END;', 1)
        assert added != plain and traps_cancel(added)
        ka = Kit(**{**self._args, 'generated_bodies': tuple(self._args.get('generated_bodies') or ()) + (added,), 'declared_mutants': ((plain, added),)})
        print('MUTATION APPLIED K-3b: a declared mutant that ADDS a handler its source does not have')
        fails += verdict_line('K-3b: a declared mutant that ADDS a handler its source does not have', ka.stage_problems(ka.HARNESSES), 'K-3b: a generated body')
        return fails

    def k7_kb_selftest(self, verdict_line):
        """K-B (no signature in the producer assert's message) and K-7a / K-7b (literal helper arguments)"""
        fails = 0
        P = self.P
        two, ht = P['f_two'] and P['two'], P['f_two']
        # K-B: a pinned producer whose name is also a function that catches the cancel
        sig = 'public.mcp_add_todo(text,bytea,text,text,text)'
        kb = Kit(**{**self._args, 'model': _with(self.M, FIXTURE_PRODUCERS={k: {**v, sig: '0' * 32} for k, v in {None: {}, **self.producer_sets}.items()})})
        pr = [x for x in kb.stage_problems(kb.HARNESSES) if x.startswith(ht) and 'outside any unit' in x]
        print(('ok   green: ' if not pr else 'FAIL not green: ') + 'K-B: mcp_add_todo pinned as a fixture producer: no call read outside any unit' + (f' -> {pr[0]}' if pr else ''))
        fails += bool(pr)
        add = "  PERFORM public.mcp_add_todo('x', NULL, 'x', 'x', 'x');\n"
        anchor = '    /*FIXTURE:body*/\n'
        t = kb.HARNESSES[ht]
        if t.count(anchor) != 1:
            print('FAIL MUTATION NOT APPLIED K-B: the fixture body marker is not exactly once')
            fails += 1
        else:
            h = {**kb.HARNESSES, ht: t.replace(anchor, add + anchor, 1)}
            print('MUTATION APPLIED K-B: PERFORM public.mcp_add_todo(...) in the fixture section, outside the body markers')
            fails += verdict_line('K-B: a real call outside the body markers', kb.stage_problems(h), 'outside any unit')
        # K-7a / K-7b: in a unit
        u0 = self.M.STAGE_UNITS[two][0]
        blk = self.unit(u0)
        for name, add, want in (
                ("K-7a: pg_temp.as_user('A', 'mcp_get_message', ...) undeclared", "      res := pg_temp.as_user('A', 'mcp_get_message', '%L', 'x')::text;\n", 'which catches 57014'),
                ('K-7a: pg_temp.as_user with a non-literal function name', "      res := pg_temp.as_user('A', v_fn, '%L', 'x')::text;\n", 'K-7a:'),
                ('K-7b (a): pg_temp.call_as with a format()-built query', "      res := pg_temp.call_as(NULL, format('SELECT public.assign_member_addon(%L::uuid, %L::uuid, %L, true, NULL::timestamptz)', 1, 2, 'x'), 'service_role');\n", 'K-7b:'),
                (f'K-7b (c): a literal call_as query naming {TRAP_PICK} from an undeclared unit', f"      res := pg_temp.call_as(NULL, 'SELECT public.{TRAP_PICK}(NULL, NULL, NULL, NULL, 1)::text', 'postgres');\n", 'which catches 57014')):
            h = {**self.HARNESSES, ht: self.HARNESSES[ht].replace(blk, blk.replace(UNDO_ANCHOR, add + UNDO_ANCHOR), 1)}
            if h[ht] == self.HARNESSES[ht] or blk.count(UNDO_ANCHOR) != 1:
                print(f'FAIL MUTATION NOT APPLIED {name}')
                fails += 1
                continue
            print(f'MUTATION APPLIED {name}')
            fails += verdict_line(name, self.stage_problems(h), want)
        # K-7b (b): the settings route: values reach a literal query through fx.* transaction-local settings
        add = ("      PERFORM set_config('fx.o', gen_random_uuid()::text, true);\n"
               "      res := pg_temp.call_as(NULL, 'SELECT public.assign_member_addon(current_setting(''fx.o'')::uuid, current_setting(''fx.o'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)::text', 'service_role');\n")
        h = {**self.HARNESSES, ht: self.HARNESSES[ht].replace(blk, blk.replace(UNDO_ANCHOR, add + UNDO_ANCHOR), 1)}
        pr = [x for x in self.stage_problems(h) if x.startswith(ht) and 'K-7' in x]
        print(('ok   green: ' if not pr and h[ht] != self.HARNESSES[ht] else 'FAIL not green: ') + 'K-7b (b): a literal call_as query reading fx.* settings' + (f' -> {pr[0]}' if pr else ''))
        fails += bool(pr) or h[ht] == self.HARNESSES[ht]
        return fails

    def ke_selftest(self, verdict_line):
        """K-E (ruling 2): the fragment kind, the one allowed dated write pair, the composition rule's static checks and the
        eligible reporter. The fragment text is the folder's declared eligible fragment when it has one, else a minimal
        built-in one; every mutation is an exact replace proven applied."""
        fails = 0
        real = [(n, d) for n, d in sorted(self.fragments.items()) if d.get('kind') == 'eligible' and os.path.exists(os.path.join(self.here, n))]
        base = open(os.path.join(self.here, real[0][0]), encoding='utf-8').read() if real else (
            "DO $keg$\nBEGIN\n  IF coalesce(current_setting('keepr.composed', true), '') = '' THEN\n    RAISE EXCEPTION 'refuses: never sent alone';\n  END IF;\n"
            f"  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '{NAS_MD5}') THEN\n    RAISE EXCEPTION 'refuses: dry-run database only';\n  END IF;\n"
            "END\n$keg$;\nDO $kef$\nDECLARE f2 uuid := gen_random_uuid();\nBEGIN\n"
            "  UPDATE public.cloud_messages SET removed_at = now() - interval '25 hours' WHERE owner_user_id = f2 AND removed_at IS NOT NULL;\n"
            "  UPDATE public.cloud_message_links SET removed_at = now() - interval '25 hours' WHERE owner_user_id = f2 AND removed_at IS NOT NULL;\n"
            "END\n$kef$;\n")
        print(f"K-E cases on {'the folder fragment ' + real[0][0] if real else 'the built-in eligible fragment'}")
        m = re.search(r"UPDATE public\.cloud_messages SET removed_at = now\(\) - interval '25 hours' WHERE owner_user_id = (\w+) AND removed_at IS NOT NULL;", base)
        if not m:
            print('FAIL MUTATION NOT APPLIED K-E: the allowed statement on cloud_messages is not in the fragment')
            return 1
        stmt, owner = m.group(0), m.group(1)
        g = self.fragment_problems(base, 'eligible')
        print('MUTATION APPLIED K-E: the exact allowed pair in a fragment of kind eligible (the base text)')
        print(('ok   green: ' if not g else 'FAIL not green: ') + 'K-E: the exact allowed pair, eligible' + (f' -> {g[0]}' if g else ''))
        fails += bool(g)

        def case(name, old, new, kind, want, append=False):
            t = base + new if append else base.replace(old, new, 1)
            if t == base or (not append and base.count(old) < 1):
                print(f'FAIL MUTATION NOT APPLIED {name}')
                return 1
            print(f'MUTATION APPLIED {name}')
            return verdict_line(name, self.fragment_problems(t, kind), want)
        fails += case("K-E: interval '24 hours' instead of 25 (eligible)", stmt, stmt.replace("'25 hours'", "'24 hours'"), 'eligible', 'dated 24 hours back')
        fails += case('K-E: the 25 h UPDATE without its owner_user_id filter (eligible)', stmt, stmt.replace(f'owner_user_id = {owner} AND ', ''), 'eligible', 'dated 25 hours back')
        print('MUTATION APPLIED K-E: the exact allowed pair read as a fragment of kind foreign')
        fails += verdict_line('K-E: the exact allowed statement in a fragment of kind foreign (f.2 unchanged)', self.fragment_problems(base, 'foreign'), 'dated 25 hours back')
        fails += case('K-E: UPDATE public.cloud_blobs SET purge_requested_at = now() (eligible)', None,
                      f"DO $kep$\nDECLARE {owner} uuid;\nBEGIN\n  UPDATE public.cloud_blobs SET purge_requested_at = now() WHERE owner_user_id = {owner};\nEND\n$kep$;\n",
                      'eligible', 'purge_requested_at', append=True)
        fails += case('K-E: the allowed statement on another table (cloud_message_files)', stmt, stmt.replace('public.cloud_messages', 'public.cloud_message_files'),
                      'eligible', 'dated 25 hours back')
        fails += case('K-E: the allowed statement on an owner that is not a declared uuid', stmt, stmt.replace(f'= {owner} AND', '= owner_user_id AND'),
                      'eligible', 'not a uuid declared in the fragment')
        # the composition rule's static checks (point 4), each by its own message
        ref = re.search(r"current_setting\('keepr\.composed', true\)", base)
        fails += case('composition: the hosted marker written unsplit', None, f"-- {HOSTED_MD5}\n", 'eligible', 'hosted marker written unsplit', append=True)
        fails += case('composition: the keepr.composed refusal removed', ref.group(0) if ref else '\x00', "current_setting('keepr.other', true)", 'eligible', 'no keepr.composed refusal')
        fails += case('composition: a second dry-run marker', None, f"-- {NAS_MD5}\n", 'eligible', 'the dry-run marker appears 2 times', append=True)
        fails += case('composition: COMMIT', None, 'COMMIT;\n', 'eligible', 'transaction control', append=True)
        t = base + 'CREATE TEMP TABLE ke_ids (k text PRIMARY KEY, v uuid) ON COMMIT DROP;\n'
        print('MUTATION APPLIED composition: a temp table ON COMMIT DROP (a table option, green)')
        g = [x for x in self.fragment_problems(t, 'eligible') if 'transaction control' in x]
        print(('ok   green: ' if not g else 'FAIL not green: ') + 'composition: a temp table ON COMMIT DROP is not transaction control')
        fails += bool(g)
        fails += case('composition: statement_timeout', None, "SET LOCAL statement_timeout = '30s';\n", 'eligible', 'statement_timeout', append=True)
        fails += case('composition: a RAISE of the result marker', None, f"DO $ker$ BEGIN RAISE EXCEPTION '{self.result_marker} %', 1; END $ker$;\n", 'eligible', 'result marker', append=True)
        # the reporter on a composed eligible run, on the stage of the first database-wide unit
        if not self.P['dbw']:
            print('FAIL MUTATION NOT APPLIED K-E reporter: the model has no database-wide unit')
            return fails + 1
        du, dfile = self.P['dbw'][0]
        mode = self.MODE_OF[dfile]
        dstage = self.STAGE_OF_MODE[mode]
        ke = Kit(**{**self._args, 'model': _with(self.M, FRAGMENTS={'ke-eligible.sql': {'kind': 'eligible', 'stages': [dstage]},
                                                                    'ke-foreign.sql': {'kind': 'foreign', 'stages': [dstage]}})})
        RM = self.result_marker
        env = lambda obj: json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {RM} ' + json.dumps(obj) + '\nCONTEXT:  x'}) + '\nkt-sql: HTTP 400\n'
        comp = lambda fr: f"composed: fragment {fr} {'1' * 32} stage {os.path.basename(dfile)} {'2' * 32}\n"
        note = lambda txt: f'psql:<stdin>:2650: NOTICE:  00000: {txt}\n'   # shape of k1/nas/i-bound-probe-notice.err

        def res(called=None, n=1):
            r = {'mode': mode, 'scaffold': False, 'rollback_part': 'ok', 't_start': 'x', 't_end': 'y', 'fixture': {'res': 'ok', 'ms': 3}}
            for uid in self.expected_units(mode):
                kind = 'neg' if uid == self.M.NEG else (self.M.PLANNED[uid][0] if uid in self.M.PLANNED else 'hold')
                r['unit:' + uid] = {'res': {'neg': 'NOT_APPLIED', 'mutant': 'CAUGHT', 'hold': 'HELD 3000 ms'}.get(kind, 'PASS'), 'ms': 5}
                if uid in self.calls_trapping:
                    r['unit:' + uid]['wrapper_outcome'] = 'ok'
                if uid in self.dbwide:
                    r['unit:' + uid].update({'res': 'NOT_CALLED_OTHER_OWNERS_ROWS', 'other_owners_rows': n} if uid != called else {'res': 'PASS', 'other_owners_rows': 0})
            return r
        plain = lambda: dict(res(), **{'unit:' + u: {'res': 'PASS', 'ms': 5, 'other_owners_rows': 0} for u in self.dbwide if u in self.expected_units(mode)})
        others = [u for u in self.expected_units(mode) if u not in self.dbwide]
        rcases = [(f'{mode}: eligible run, every database-wide unit NOT_CALLED with count 1, the others PASS ({", ".join(others[:3])}...)', env(res()) + comp('ke-eligible.sql'), 'OK'),
                  (f'{mode}: eligible run in which {du} was CALLED', env(res(called=du)) + comp('ke-eligible.sql'), 'NOT OK'),
                  (f'{mode}: eligible run, {du} NOT_CALLED with count 0', env(res(n=0)) + comp('ke-eligible.sql'), 'NOT OK'),
                  (f'{mode}: eligible run with an FR4263_TOUCHED notice', env(res()) + comp('ke-eligible.sql') + note(f'{TOUCHED} public.cloud_messages DELETE '), 'NOT OK'),
                  (f'{mode}: eligible run with another NOTICE line (read and removed)', env(res()) + comp('ke-eligible.sql') + note('BACKLOG-4272 M1 conversion: nothing to convert'), 'OK'),
                  (f'{mode}: plain run with an FR4263_TOUCHED notice', env(plain()) + note(f'{TOUCHED} public.cloud_blobs UPDATE purge_requested_at'), 'NOT OK'),
                  (f'{mode}: composed with a fragment not declared', env(res()) + comp('ke-undeclared.sql'), 'NOT OK'),
                  (f'{mode}: composed with a fragment of kind foreign: the count-0 rule unchanged', env(plain()) + comp('ke-foreign.sql'), 'OK')]
        for name, raw, want in rcases:
            print(f'MUTATION APPLIED reporter: {name}')
            _l, got = ke.report(raw, mode)
            ok = got == want
            print(('ok   ' if ok else 'FAIL ') + f'reporter: {name}: {got}, expected {want}' + ('' if ok else ' | ' + ' / '.join(x for x in _l if x.startswith(('BAD', 'NOT OK')))[:300]))
            fails += not ok
        return fails

    def kh_race_selftest(self, verdict_line):
        """K-H (c): the race handshake rules and the race reporter (seven ruled cases), plus the setup check, the ruled
        expectation pairs and the green generation. Every mutation is an exact replace proven applied."""
        fails = 0
        race = next((s for s in self.STAGES if is_race(s) and not s.endswith('-m') and self.M.STAGE_UNITS.get(s)), None)
        plain = next((s for s in self.STAGES if not is_race(s) and self.M.STAGE_UNITS.get(s) and s in self.P['dro']), None)
        if not race:
            print('ok   K-H race: no race stage in this model (the race cases run on a model with one)')
            return 0
        if not plain:
            print('FAIL MUTATION NOT APPLIED K-H race: no DRY-RUN ONLY stage with units in this model')
            return 1
        spec = {'expect': 'proceeds', 'hold_ms': 1000, 'lock_timeout': '3s'}
        kr = Kit(**{**self._args, 'model': _with(self.M, RACES={race: spec}, RACE_SETUP={'fingerprint_sql': "md5('kh')", 'value': md5('kh')})})
        fa, fb = list(kr.files_of(race))
        mine = lambda pr, fs: [x for x in pr if x.startswith(tuple(fs)) and ('K-H' in x or 'F3' in x)] + [x for x in pr if x.startswith('K-H')]
        bad = mine(kr.stage_problems({fa: kr.HARNESSES[fa], fb: kr.HARNESSES[fb]}), (fa, fb))
        print(('ok   green: ' if not bad else 'FAIL not green: ') + f'K-H: the declared race {race}: both session files carry the handshake' + (f' -> {bad[0]}' if bad else ''))
        fails += bool(bad)
        ok = all(x in kr.HARNESSES[fa] for x in ("/*RACE:s1*/", kr.race_key(race, 's1'), 'pg_sleep(1)', "idle_in_transaction_session_timeout = '30s'", '/*RACE:setup*/')) \
            and all(x in kr.HARNESSES[fb] for x in ("/*RACE:s2*/", kr.race_key(race, 's2'), "set_config('lock_timeout', '3s', true)", 'WHEN lock_not_available'))
        print(('ok   ' if ok else 'FAIL ') + f'K-H: {race}: session 1 holds 1000 ms after the poll; session 2 races under lock_timeout 3s')
        fails += not ok
        ok = all(kr.HARNESSES[f] == self.HARNESSES[f] for f in self.HARNESSES if f not in (fa, fb) and f in kr.HARNESSES) \
            and (kr.HARNESSES[fa] != self.HARNESSES[fa] or bool(self.races))
        print(('ok   ' if ok else 'FAIL ') + f'K-H: declaring {race} in RACES changes its two session files and no other stage byte')
        fails += not ok

        def run(name, h, want, k=kr):
            f0 = next(iter(h))
            base = k.HARNESSES[f0]
            if h[f0] == base:
                print(f'FAIL MUTATION NOT APPLIED {name}')
                return 1
            print(f'MUTATION APPLIED {name}')
            return verdict_line(name, k.stage_problems(h), want)
        fp = next(iter(self.files_of(plain)))
        u0 = self.M.STAGE_UNITS[plain][0]
        blk = kr.unit(u0)
        fails += run(f'K-H: an advisory lock in a non-race stage ({plain})',
                     {fp: kr.HARNESSES[fp].replace(blk, blk.replace(UNDO_ANCHOR, '      PERFORM pg_advisory_xact_lock(1);\n' + UNDO_ANCHOR, 1), 1)},
                     'F3: an advisory lock or a pg_locks read outside')
        fails += run(f'K-H: a pg_locks read in a non-race stage ({plain})',
                     {fp: kr.HARNESSES[fp].replace(blk, blk.replace(UNDO_ANCHOR, '      PERFORM count(*) FROM pg_catalog.pg_locks;\n' + UNDO_ANCHOR, 1), 1)},
                     'F3: an advisory lock or a pg_locks read outside')
        line = next(x for x in kr.HARNESSES[fb].split('\n') if '/*RACE:s2*/' in x)
        fails += run(f'K-H: a race file without the handshake ({fb})', {fb: kr.HARNESSES[fb].replace(line + '\n', '', 1)}, 'K-H: a race file without the handshake')
        k1 = f"hashtextextended('fx4271-race-{race[len('races-'):]}-s2', 0)"
        fails += run(f'K-H: a key that is not the derived one ({fb})',
                     {fb: kr.HARNESSES[fb].replace(f'pg_advisory_xact_lock({k1})', f"pg_advisory_xact_lock(hashtextextended('fx4271-race-9-s2', 0))", 1)},
                     'K-H: an advisory key that is not the derived one')
        print(f"MUTATION APPLIED K-H: RACES declares {race} with times_out and hold_ms 1000 (not a ruled pair)")
        kx = Kit(**{**self._args, 'model': _with(self.M, RACES={race: {**spec, 'expect': 'times_out'}})})
        fails += verdict_line('K-H: an expectation that is not a ruled pair', kx.folder_problems(), "K-H: " + race)
        # the reporter
        RM = self.result_marker
        env = lambda obj: json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {RM} ' + json.dumps(obj) + '\nCONTEXT:  x'}) + '\nkt-sql: HTTP 400\n'

        def ans(mode, **race_kw):
            r = {'mode': mode, 'scaffold': False, 'rollback_part': 'ok', 't_start': 'x', 't_end': 'y', 'fixture': {'res': 'ok', 'ms': 3}}
            for uid in kr.expected_units(mode):
                s1 = uid.endswith('-hold')
                rc = ({'session': 's1', 'overlap': True, 'arrived_ms': 400, 'hold_ms': 1000} if s1
                      else {'session': 's2', 'overlap': True, 'waited_ms': 950, 'sqlstate': 'ok', 'expect': 'proceeds'})
                rc.update({kk: v for kk, v in race_kw.items() if kk in rc})
                r['unit:' + uid] = {'res': 'HELD rows locked' if s1 else 'PASS', 'ms': 5, 'race': rc}
                if uid in kr.dbwide:
                    r['unit:' + uid]['other_owners_rows'] = 0
                if uid in kr.calls_trapping:
                    r['unit:' + uid]['wrapper_outcome'] = 'ok'
            return r
        ma, mb = kr.MODE_OF[fa], kr.MODE_OF[fb]
        kt = Kit(**{**self._args, 'model': _with(self.M, RACES={race: {'expect': 'times_out', 'hold_ms': 3000, 'lock_timeout': '1s'}})})
        sx = {'mode': mb, 'not_applicable': 'SETUP_CHANGED: the race setup fingerprint is x, not y'}
        rcases = [('a well-formed pair answer, session 1', kr, ma, env(ans(ma)), 'OK'),
                  ('a well-formed pair answer, session 2', kr, mb, env(ans(mb)), 'OK'),
                  ('overlap = false (session 2)', kr, mb, env(ans(mb, overlap=False)), 'NO RESULT'),
                  ('overlap = false (session 1)', kr, ma, env(ans(ma, overlap=False)), 'NO RESULT'),
                  ('expect = proceeds with waited_ms 10', kr, mb, env(ans(mb, waited_ms=10)), 'NOT OK'),
                  ('expect = times_out with no 55P03', kt, mb, env(ans(mb, waited_ms=1000)), 'NOT OK'),
                  ('expect = times_out with 55P03 (green)', kt, mb, env(ans(mb, waited_ms=1000, sqlstate='55P03')), 'OK'),
                  ('the setup fingerprint changed', kr, mb, env(sx), 'SETUP_CHANGED')]
        for name, kk, mode, raw, want in rcases:
            print(f'MUTATION APPLIED K-H reporter: {name}')
            _l, got = kk.report(raw, mode)
            ok = got == want
            print(('ok   ' if ok else 'FAIL ') + f'K-H reporter: {name}: {got}, expected {want}' + ('' if ok else ' | ' + ' / '.join(_l)[:300]))
            fails += not ok
        return fails

    def kg_selftest(self, verdict_line):
        """K-G: the unit copy slot (nine ruled cases and one green twin) and the scoped fp1b guard (four ruled cases).
        On a folder with its own migration and rollback file the slot cases use them; on the kit's demo model (no own
        migration) a temporary migrations folder adds a small synthetic own migration and rollback file. Every mutation
        is an exact replace proven applied."""
        import shutil
        import tempfile
        fails = 0
        tmp = tempfile.mkdtemp(prefix='kg4271')
        try:
            own_mig = self.own_migration_file()
            own_rb = self.own_rollback_file()
            args = dict(self._args)
            own_ap = self.own_apply_file()
            if own_mig and os.path.exists(os.path.join(self.here, own_rb)) and os.path.exists(os.path.join(self.here, own_ap)):
                mig_dir, here = self.mig_dir, self.here
                other = next(x for x in sorted(os.listdir(mig_dir)) if x.endswith('.sql') and x != own_mig)
            else:
                mig_dir, here = os.path.join(tmp, 'migrations'), os.path.join(tmp, 'folder')
                os.makedirs(mig_dir)
                os.makedirs(here)
                for x in os.listdir(self.mig_dir):
                    if x.endswith('.sql'):
                        os.symlink(os.path.join(os.path.abspath(self.mig_dir), x), os.path.join(mig_dir, x))
                own_mig = f'{self.version}_kg_selftest_own.sql'
                open(os.path.join(mig_dir, own_mig), 'w').write(
                    "-- kg selftest: the folder's own migration (synthetic)\n-- its body returns early (a RETURN the slot exempts from U1)\n"
                    "-- and it switches role, as a migration may (a SET without LOCAL in a known file)\nSET ROLE postgres;\nRESET ROLE;\nDO $kgm$\nBEGIN\n  IF true THEN\n    RETURN;\n  END IF;\nEND\n$kgm$;\n")
                open(os.path.join(here, own_rb), 'w').write("-- kg selftest: the folder's own rollback (synthetic)\nDO $kgr$\nBEGIN\n  PERFORM 1;\nEND\n$kgr$;\n\n")
                open(os.path.join(here, own_ap), 'w').write("-- kh selftest: the folder's own apply file (synthetic): the migration plus its ledger row\nSET ROLE postgres;\nRESET ROLE;\n"
                                                            "DO $kga$\nBEGIN\n  PERFORM 1;\nEND\n$kga$;\nINSERT INTO supabase_migrations.schema_migrations (version) VALUES ('" + self.version + "');\n")
                other = f'{self.version[:8]}000001_kg_selftest_other.sql'
                open(os.path.join(mig_dir, other), 'w').write("-- kg selftest: another folder's migration (synthetic)\nDO $kgo$\nBEGIN\n  PERFORM 1;\nEND\n$kgo$;\n")

            def whole(f, base):
                """a FIXTURE_COPIES entry that copies file f whole: start anchor at offset 0 (grown until unique), end anchor
                the file's last characters (grown until its first match after the start is the end)"""
                t = open(os.path.join(base, f), encoding='utf-8').read()
                body = t.rstrip()
                k = 40
                while t.count(body[:k]) != 1:
                    k += 40
                e = 12
                while body.find(body[-e:], k) != len(body) - e:
                    e += 12
                return (f, body[:k], body[-e:], md5(body), {})
            # K-H: another folder's apply file: a synthetic copy of the own apply file under another version's name, in a
            # temporary migrations folder that links every real migration (the real folders are never written)
            mig2 = os.path.join(tmp, 'migrations-kh')
            os.makedirs(mig2)
            for x in os.listdir(mig_dir):
                if x.endswith('.sql'):
                    os.symlink(os.path.join(os.path.abspath(mig_dir), x), os.path.join(mig2, x))
            other_ap = f'apply-{int(self.version) + 1}.sql'
            open(os.path.join(mig2, other_ap), 'w').write(open(os.path.join(here, own_ap), encoding='utf-8').read())
            mig_dir = mig2
            copies = {**self.fixture_copies, 'kg_mig': whole(own_mig, mig_dir), 'kg_rb': whole(own_rb, here), 'kg_other': whole(other, mig_dir),
                      'kh_apply': whole(own_ap, here), 'kh_other_apply': whole(other_ap, mig_dir)}
            mig_text = open(os.path.join(mig_dir, own_mig), encoding='utf-8').read().rstrip()
            line = next(x for x in mig_text.split('\n')[1:] if x.startswith('--') and mig_text.count(x) == 1)
            mut_text = mig_text.replace(line, line + ' (kg mutant)', 1)
            muts = {'kg_mut': ('kg_mig', [(line, line + ' (kg mutant)')], md5(mut_text))}
            dro = (self.P['dro'] or [None])[0]
            if not dro or not self.M.STAGE_UNITS.get(dro):
                print('FAIL MUTATION NOT APPLIED K-G: no DRY-RUN ONLY stage with a unit to hold a slot')
                return 1
            u0 = self.M.STAGE_UNITS[dro][0]
            f0 = next(iter(self.files_of(dro)))
            kg = Kit(**{**args, 'mig_dir': mig_dir, 'here': here, 'model': _with(self.M, FIXTURE_COPIES=copies, UCOPY_MUTANTS=muts)})
            blk = kg.unit(u0)
            ph = UNDO_ANCHOR
            if kg.HARNESSES[f0].count(blk) != 1 or blk.count(ph) != 1:
                print(f'FAIL MUTATION NOT APPLIED K-G: the unit {u0} or its undo line is not exactly once in {f0}')
                return 1
            slot = lambda name, text=None: f'      /*UCOPY:{name}*/ EXECUTE {UCOPY_TAG}{kg.ucopy_text(name) if text is None else text}{UCOPY_TAG}; /*UCOPY:end*/\n'

            def run(name, new_blk, want=None, k=kg):
                h = {**k.HARNESSES, f0: k.HARNESSES[f0].replace(blk, new_blk, 1)}
                if h[f0] == k.HARNESSES[f0]:
                    print(f'FAIL MUTATION NOT APPLIED {name}')
                    return 1
                print(f'MUTATION APPLIED {name}')
                pr = k.stage_problems(h)
                if want is None:
                    bad = [x for x in pr if x.startswith(f0) or not x.startswith(('harness', 'races'))]
                    print(('ok   green: ' if not bad else 'FAIL not green: ') + name + (f' -> {bad[0]}' if bad else ''))
                    return bool(bad)
                return verdict_line(name, pr, want)
            fails += run(f'K-G: a unit of {dro} with the exact own migration copy in the slot (green)', blk.replace(ph, slot('kg_mig') + ph))
            fails += run('K-G: the same with the own rollback copy (green)', blk.replace(ph, slot('kg_rb') + ph))
            changed = mig_text.replace(line, line[:-1] + ('x' if line[-1] != 'x' else 'y'), 1)
            fails += run('K-G: the migration copy in the slot with one character changed (md5)', blk.replace(ph, slot('kg_mig', changed) + ph),
                         'UCOPY: the text in slot kg_mig differs from its pinned copy')
            fails += run("K-G: a slot naming a copy whose source is another folder's file", blk.replace(ph, slot('kg_mig').replace('UCOPY:kg_mig', 'UCOPY:kg_other') + ph),
                         "not the folder's own migration, rollback or apply file")
            fails += run('K-G: RETURN added outside the region in the same unit (U1)', blk.replace(ph, slot('kg_mig') + '      RETURN;\n' + ph), 'U1:')
            inl = f'      /*UCOPY:kg_mig*/\n{mig_text}\n      /*UCOPY:end*/\n'
            fails += run('K-G: the copy inlined as code instead of EXECUTE $uc$...$uc$;', blk.replace(ph, inl + ph), 'UCOPY: a slot marker outside the form')
            wrap = lambda cond: f"      BEGIN\n  {slot('kg_mig')}        res := 'applied';\n      EXCEPTION WHEN {cond} THEN\n        res := 'refused';\n      END;\n"
            fails += run('K-G: a WHEN OTHERS handler around the slot (C1)', blk.replace(ph, wrap('OTHERS') + ph), 'C1: unit')
            fails += run('K-G: a WHEN raise_exception handler around the slot (green twin)', blk.replace(ph, wrap('raise_exception') + ph))
            # K-H: every clause of the handler is read
            wrap2 = lambda c1, c2: (f"      BEGIN\n  {slot('kg_mig')}        res := 'applied';\n      EXCEPTION WHEN {c1} THEN\n        res := 'refused';\n"
                                    f"      WHEN {c2} THEN\n        res := 'refused';\n      END;\n")
            fails += run('K-H: an allowed clause followed by WHEN undefined_table', blk.replace(ph, wrap2('raise_exception', 'undefined_table') + ph),
                         "catches 'undefined_table'")
            fails += run('K-H: an allowed clause followed by WHEN OTHERS', blk.replace(ph, wrap2('raise_exception', 'OTHERS') + ph), 'C1: unit')
            fails += run('K-H: two allowed clauses (green)', blk.replace(ph, wrap2('raise_exception', 'unique_violation') + ph))
            fails += run('K-H: a CASE WHEN ... THEN ... END expression in the same slot unit (green)',
                         blk.replace(ph, wrap('raise_exception') + "        res := CASE WHEN res = 'refused' THEN 'refused' ELSE res END;\n" + ph))
            # K-H (b): the folder's own apply file as a third whole-copy source
            ap_text = open(os.path.join(here, own_ap), encoding='utf-8').read().rstrip()
            ap_line = next(x for x in ap_text.split('\n') if ap_text.count(x) == 1 and len(x) > 3)
            fails += run('K-H: the own apply copy in a slot (green)', blk.replace(ph, slot('kh_apply') + ph))
            fails += run('K-H: the apply copy in the slot with one character changed (md5)',
                         blk.replace(ph, slot('kh_apply', ap_text.replace(ap_line, ap_line[:-1] + ('x' if ap_line[-1] != 'x' else 'y'), 1)) + ph),
                         'UCOPY: the text in slot kh_apply differs from its pinned copy')
            fails += run("K-H: a slot naming another folder's apply file", blk.replace(ph, slot('kh_apply').replace('UCOPY:kh_apply', 'UCOPY:kh_other_apply') + ph),
                         "not the folder's own migration, rollback or apply file")
            send2 = (f"      BEGIN\n  {slot('kh_apply')}        res := 'first applied';\n      END;\n"
                     f"      BEGIN\n  {slot('kh_apply')}        res := 'second applied';\n      EXCEPTION WHEN unique_violation THEN\n"
                     "        res := CASE WHEN SQLSTATE = '23505' THEN 'refused 23505' ELSE 'other' END;\n      END;\n")
            fails += run('K-H: a SEND2-shaped unit: two apply slots, one unique_violation clause (green)', blk.replace(ph, send2 + ph))
            fails += run('K-G: a declared mutant copy in the slot (green)', blk.replace(ph, slot('kg_mut') + ph))
            fails += run('K-G: an undeclared mutant copy in the slot', blk.replace(ph, slot('kg_undeclared', mut_text) + ph),
                         'UCOPY: slot kg_undeclared is not a declared copy')
            # part 2: the scoped fp1b guard
            old_line = f'{FP1B_OLD}{self.fp1_sql()} END;\n'
            guarded_line = f'{FP1B_GUARDED}{self.fp1_sql()}; END IF;\n'
            plain = next((s for s in self.STAGES if not self.fp1b_guarded(s) and not is_race(s)), None)
            if not plain or not self.fingerprint_objects:
                print('FAIL MUTATION NOT APPLIED K-G fp1b: no stage without the guard, or no fingerprint objects')
                return fails + 1
            fpl = next(iter(self.files_of(plain)))
            ok = self.HARNESSES[fpl].count(old_line) == 1 and FP1B_GUARDED not in self.HARNESSES[fpl]
            print(('ok   ' if ok else 'FAIL ') + f'K-G fp1b: the committed-layout stage {plain} keeps the old line byte for byte (green)')
            fails += not ok
            ke = Kit(**{**args, 'model': _with(self.M, EXCLUDES_LEDGER={**self.excludes_ledger, plain: ['20991231000000']})})
            print(f'MUTATION APPLIED K-G fp1b: {plain} given EXCLUDES_LEDGER (a phase-A stage)')
            ok = ke.HARNESSES[fpl].count(guarded_line) == 1 and FP1B_OLD not in ke.HARNESSES[fpl] \
                and not [x for x in ke.stage_problems({fpl: ke.HARNESSES[fpl]}) if 'fp1b:' in x]
            print(('ok   green: ' if ok else 'FAIL not green: ') + f'K-G fp1b: the phase-A stage {plain} gets the guarded form')
            fails += not ok
            h = {fpl: ke.HARNESSES[fpl].replace(guarded_line, old_line, 1)}
            print(('MUTATION APPLIED ' if h[fpl] != ke.HARNESSES[fpl] else 'FAIL MUTATION NOT APPLIED ') + 'K-G fp1b: EXCLUDES_LEDGER non-empty, the old line written')
            fails += h[fpl] == ke.HARNESSES[fpl] or verdict_line('K-G fp1b: EXCLUDES_LEDGER non-empty and the old line', ke.stage_problems(h), 'fp1b:')
            fb = {**{k: v for k, v in self.fixture_body.items() if k is not None}, None: self.fixture_body[None],
                  plain: self.fixture_body.get(plain, self.fixture_body[None]) + '    /*COPY:kg_mig*/\n'}
            kc = Kit(**{**args, 'mig_dir': mig_dir, 'here': here, 'model': _with(self.M, FIXTURE_COPIES=copies, FIXTURE_BODY=fb)})
            ok = kc.fp1b_guarded(plain) and kc.HARNESSES[fpl].count(guarded_line) == 1
            print(('ok   ' if ok else 'FAIL ') + f'K-G fp1b: {plain} whose fixture copies the own migration gets the guarded form (derived)')
            fails += not ok
            h = {fpl: kc.HARNESSES[fpl].replace(guarded_line, old_line, 1)}
            print(('MUTATION APPLIED ' if h[fpl] != kc.HARNESSES[fpl] else 'FAIL MUTATION NOT APPLIED ') + 'K-G fp1b: the old line in a stage whose fixture copies the own migration')
            fails += h[fpl] == kc.HARNESSES[fpl] or verdict_line('K-G fp1b: the old unguarded line in a stage whose fixture copies the own migration',
                                                                 kc.stage_problems(h), 'fp1b:')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return fails

    def kf_selftest(self, verdict_line):
        """K-F (ruling 3): per-stage producer pins, derived from the frozen migration files. The function and versions are
        derived from the migrations folder (the last version that redefines a function), so the cases apply on any model."""
        fails = 0
        P = self.P
        stg, two = (P['dro'] or [None])[0], P['two']
        pick = None
        for v in sorted({x[:14] for x in os.listdir(self.mig_dir) if x.endswith('.sql')}, reverse=True):
            pv = prev_version(v, self.mig_dir)
            if not pv:
                break
            a, b = last_bodies(self.mig_dir, pv), last_bodies(self.mig_dir, v)
            diff = sorted(n for n in b if n in a and b[n][0] == v and md5(a[n][1]) != md5(b[n][1]))
            if diff:
                pick = (v, pv, diff[0], md5(a[diff[0]][1]), md5(b[diff[0]][1]))
                break
        if not pick or not stg:
            print(f'FAIL MUTATION NOT APPLIED K-F: no redefined function in the migrations or no DRY-RUN ONLY stage ({pick}, {stg})')
            return 1
        V, pv, fn, pre, post = pick
        sig = f'public.{fn}(uuid)'
        print(f'K-F cases on {fn}: pinned {pre} up to {pv}, {post} up to {V}; pre-layout stage {stg}, folder-default stage {two}')
        print(f'MUTATION APPLIED K-F: the pre-layout stage {stg} (EXCLUDES_LEDGER {V}) pinned at the post-layout md5 {post}')
        fails += verdict_line(f'K-F: {stg} pinned at the post-layout md5',
                              self.producer_pin_problems(sets={None: {sig: post}, stg: {sig: post}}, excludes={stg: [V]}, version=V),
                              f'FIXTURE_PRODUCERS[{stg!r}] {sig} is pinned at {post}, which differs from the derivation')
        print('MUTATION APPLIED K-F: a stage-keyed set naming a stage that does not exist')
        fails += verdict_line('K-F: a set for a stage that does not exist',
                              self.producer_pin_problems(sets={None: {sig: post}, 'no-such-stage-4271': {sig: post}}, excludes={}, version=V),
                              "names a stage that does not exist: 'no-such-stage-4271'")
        print(f'MUTATION APPLIED K-F: both sets present ({stg} at {pre}, the default at {post})')
        pr = self.producer_pin_problems(sets={None: {sig: post}, stg: {sig: pre}}, excludes={stg: [V]}, version=V)
        print(('ok   green: ' if not pr else 'FAIL not green: ') + 'K-F: both sets present, each equal to its derivation' + (f' -> {pr[0]}' if pr else ''))
        fails += bool(pr)
        asserted = lambda t: set(re.findall(r"RAISE EXCEPTION 'fixture producer % is not at body %', '\d+', '([0-9a-f]{32})'", t))
        kk = Kit(**{**self._args, 'model': _with(self.M, FIXTURE_PRODUCERS={None: {sig: post}, stg: {sig: pre}})})
        f_stg, f_two = next(iter(self.files_of(stg))), P['f_two']
        print(f'MUTATION APPLIED K-F: the generated texts with both sets ({f_stg}, {f_two})')
        a_stg, a_two = asserted(kk.HARNESSES[f_stg]), asserted(kk.HARNESSES[f_two])
        ok = a_stg == {pre} and a_two == {post}
        print(('ok   ' if ok else 'FAIL ') + f'K-F: the producer asserts of {stg} name exactly its own set ({sorted(a_stg)}) and {two} the default ({sorted(a_two)})')
        fails += not ok
        kf = Kit(**{**self._args, 'model': _with(self.M, FIXTURE_PRODUCERS={sig: post})})
        print(f'MUTATION APPLIED K-F: the flat form {{{sig}: {post}}}')
        sets = {f: asserted(t) for f, t in kf.HARNESSES.items()}
        flat_pr = self.producer_pin_problems(sets={sig: post}, excludes={stg: [V]}, version=V)
        ok = all(x == {post} for x in sets.values()) and not flat_pr
        print(('ok   ' if ok else 'FAIL ') + f'K-F: the flat form asserts the one set in every stage file ({len(sets)}) and is derived at the folder version'
              + (f' -> {flat_pr[0]}' if flat_pr else ''))
        fails += not ok
        return fails

    def helpers_selftest(self, verdict_line):
        """the fixture-helpers ruling: ten red mutations, two green cases"""
        fails = 0
        P = self.P
        two, ht = P['two'], P['f_two']
        ok = derive_helper_writes(HELPERS_TEXT) == HELPER_WRITES
        print(('ok   ' if ok else 'FAIL ') + f'helpers: HELPER_WRITES equals the derivation from the file ({HELPER_WRITES})')
        fails += not ok
        real = "    PERFORM pg_temp.fx_check('fixture ran', true);\n"
        fb = lambda body: {**{k: v for k, v in self.fixture_body.items() if k is not None}, None: self.fixture_body[None], two: body}

        def kcase(name, want, **model_kw):
            k = Kit(**{**self._args, 'model': _with(self.M, **model_kw)})
            print(f'MUTATION APPLIED {name}')
            pr = [x for x in k.stage_problems(k.HARNESSES) if x.startswith(ht) or not x.startswith('harness')]
            if want is None:
                print(('ok   green: ' if not pr else 'FAIL not green: ') + name + (f' -> {pr[0]}' if pr else ''))
                return bool(pr)
            return verdict_line(name, pr, want)
        bad1 = HELPERS_TEXT.replace('-- ', '--  ', 1)
        assert bad1 != HELPERS_TEXT
        fails += kcase('helpers: one byte changed in the embedded helper text', 'helpers md5', _KIT_HELPERS_TEXT_FOR_SELFTEST=bad1)
        fails += kcase('helpers: one byte changed -> the region loses its exemption (F2)', 'F2: the helper region', _KIT_HELPERS_TEXT_FOR_SELFTEST=bad1)
        fails += kcase('helpers: a model supplies its own HELPERS copy', 'helpers come from the kit only', HELPERS='x')
        fails += kcase('helpers: WHEN query_canceled added to the helper text', 'catches 57014',
                       _KIT_HELPERS_TEXT_FOR_SELFTEST=HELPERS_TEXT + 'DO $x$ BEGIN PERFORM 1; EXCEPTION WHEN query_canceled THEN NULL; END $x$;\n')
        fails += kcase("helpers: EXECUTE 'COMMIT' added to the helper text", 'transaction control',
                       _KIT_HELPERS_TEXT_FOR_SELFTEST=HELPERS_TEXT + "DO $x$ BEGIN EXECUTE 'COMMIT'; END $x$;\n")
        fails += kcase('F6: CREATE FUNCTION pg_temp.extra() in the fixture body', 'F6:',
                       FIXTURE_BODY=fb("    EXECUTE $q$CREATE FUNCTION pg_temp.extra() RETURNS int LANGUAGE sql AS 'SELECT 1'$q$;\n" + real))
        fails += kcase('F5: the fixture calls pg_temp.conn( without its tables in DIRECT_TABLES', 'F5:',
                       FIXTURE_BODY=fb("    PERFORM pg_temp.conn('K', gen_random_uuid(), 1);\n" + real))
        fails += kcase('helpers: pg_temp.as_reader( in a hosted-bound stage', 'as_reader',
                       FIXTURE_BODY=fb("    PERFORM pg_temp.as_reader('SELECT 1');\n" + real))
        fails += kcase('helpers: a minimal real fixture with fx_check passing (green)', None, FIXTURE_BODY=fb(real))
        ph = UNDO_ANCHOR
        u0 = self.M.STAGE_UNITS[two][0]
        blk = self.unit(u0)
        for name, add, want in (('C2: a unit calls pg_temp.getm( undeclared', "      res := pg_temp.pass(pg_temp.getm('K', 'm', 1) IS NOT NULL, 'x');\n", 'which catches 57014'),
                                ('C2: pg_temp.tool( with a non-literal tool name', "      res := pg_temp.tool(v_name, 'K', '');\n", 'non-literal tool name')):
            h = {**self.HARNESSES, ht: self.HARNESSES[ht].replace(blk, blk.replace(ph, add + ph), 1)}
            if h[ht] == self.HARNESSES[ht] or blk.count(ph) != 1:
                print(f'FAIL MUTATION NOT APPLIED {name}')
                fails += 1
                continue
            print(f'MUTATION APPLIED {name}')
            fails += verdict_line(name, self.stage_problems(h), want)
        dk = Kit(**{**self._args, 'model': _with(self.M, CALLS_TRAPPING={**self.calls_trapping, u0: ['mcp_list_deal_messages']})})
        b2 = dk.unit(u0)
        h = {**dk.HARNESSES, ht: dk.HARNESSES[ht].replace(b2, b2.replace(ph, "      wo := pg_temp.lst('K', 'd', NULL, NULL, 5, NULL) ->> 'error';\n" + ph), 1)}
        print('MUTATION APPLIED helpers: a declared unit calls pg_temp.lst( (green)')
        pr = [x for x in dk.stage_problems(h) if x.startswith(ht)]
        print(('ok   green: ' if not pr else 'FAIL not green: ') + 'helpers: a declared unit calls pg_temp.lst(' + (f' -> {pr[0]}' if pr else ''))
        fails += bool(pr)
        return fails

    def fixture_selftest(self, verdict_line):
        """the fixture section, rollback part, scaffold flag and ledger rules: red and green cases (no database)"""
        fails = 0
        P = self.P
        two, ht = P['two'], P['f_two']
        base = self.fixture_body.get(two, self.fixture_body[None])
        real = "    fx := fx || jsonb_build_object('n', 1);\n"

        def fxk(body, **kw):
            return Kit(**{**self._args, 'model': _with(self.M, FIXTURE_BODY={**{k: v for k, v in self.fixture_body.items() if k is not None},
                                                                            None: self.fixture_body[None], two: body}, **kw)})

        def fx_case(name, body, want, **kw):
            k = fxk(body, **kw)
            if k.HARNESSES[ht] == self.HARNESSES[ht]:
                print(f'FAIL MUTATION NOT APPLIED {name}')
                return 1
            print(f'MUTATION APPLIED {name}')
            pr = [x for x in k.stage_problems(k.HARNESSES) if x.startswith(ht) or not x.startswith('harness')]
            if want is None:
                print(('ok   green: ' if not pr else 'FAIL not green: ') + name + (f' -> {pr[0]}' if pr else ''))
                return bool(pr)
            return verdict_line(name, pr, want)
        fails += fx_case('fixture: a real body (green)', real, None)
        fails += fx_case("fixture: EXECUTE 'COMMIT'", "    EXECUTE 'COMMIT';\n", 'transaction control')
        fails += fx_case("fixture: set_config(..., false)", "    PERFORM set_config('search_path', 'public', false);\n", 'F2:')
        # K-C 1: a 57014-catching function the folder has NOT declared for this stage
        und = sorted(set(self.trapping) - set(self.fixture_calls_trapping.get(two, [])))
        if not und:
            print(f'FAIL MUTATION NOT APPLIED fixture: no undeclared 57014-catching function for {two}')
            fails += 1
        else:
            fn1 = und[0]
            fails += fx_case(f'fixture: {fn1} called undeclared', f"    PERFORM public.{fn1}('x', NULL, 'x', 'x', 1);\n", 'F1:')
            fails += fx_case(f'fixture: {fn1} called and declared (green)', f"    PERFORM public.{fn1}('x', NULL, 'x', 'x', 1);\n", None,
                             FIXTURE_CALLS_TRAPPING={**self.fixture_calls_trapping, two: [*self.fixture_calls_trapping.get(two, []), fn1]})
        fails += fx_case('fixture: an inner EXCEPTION WHEN OTHERS THEN NULL', "    BEGIN PERFORM 1; EXCEPTION WHEN OTHERS THEN NULL; END;\n", 'F2:')
        fails += fx_case('fixture: RETURN', "    RETURN;\n", 'F2:')
        # K-C 2: a table the folder owns rows in that is not in its DIRECT_TABLES
        cand = sorted((set(self.fixture_tables) | {'public.cloud_messages', 'public.cloud_message_links', 'public.cloud_deals'})
                      - set(self.direct_tables))
        if not cand:
            print('FAIL MUTATION NOT APPLIED fixture: every candidate table is in DIRECT_TABLES')
            fails += 1
        else:
            tb2 = cand[0]
            fails += fx_case(f'fixture: a direct INSERT into {tb2} (not in DIRECT_TABLES)', f"    INSERT INTO {tb2} DEFAULT VALUES;\n", 'F5:')
            fails += fx_case(f'fixture: a direct INSERT into {tb2} once it is in DIRECT_TABLES (green)', f"    INSERT INTO {tb2} DEFAULT VALUES;\n", None,
                             DIRECT_TABLES={**self.direct_tables, tb2: 'selftest green twin'})
        fails += fx_case('fixture: pg_advisory_lock', "    PERFORM pg_advisory_lock(1);\n", 'F3:')
        # F4: the stage with the database-wide unit, its fixture without fx_owners :=
        dbs = next((st for st in self.STAGES if any(u in self.dbwide for u in self.M.STAGE_UNITS.get(st, []))), None)
        if dbs:
            k = Kit(**{**self._args, 'model': _with(self.M, FIXTURE_BODY={**{k: v for k, v in self.fixture_body.items() if k is not None},
                                                                             None: self.fixture_body[None], dbs: real})})
            print(f'MUTATION APPLIED fixture of {dbs} (database-wide unit) without fx_owners :=')
            fails += verdict_line(f'fixture of {dbs} without fx_owners :=', k.stage_problems(k.HARNESSES), 'F4:')
        # U1 and F3 in a unit
        ph = UNDO_ANCHOR
        blk = self.unit(self.M.STAGE_UNITS[two][0])
        for name, add, want in (('U1: RETURN in a unit', '      RETURN;\n', 'U1:'), ('F3: pg_advisory_lock in a unit', '      PERFORM pg_advisory_lock(1);\n', 'F3:')):
            h = {**self.HARNESSES, ht: self.HARNESSES[ht].replace(blk, blk.replace(ph, add + ph), 1)}
            if h[ht] == self.HARNESSES[ht] or blk.count(ph) != 1:
                print(f'FAIL MUTATION NOT APPLIED {name}')
                fails += 1
                continue
            print(f'MUTATION APPLIED {name}')
            fails += verdict_line(name, self.stage_problems(h), want)
        # c (iii): nothing proves the rollback part
        k = Kit(**{**self._args, 'model': _with(self.M, FINGERPRINT_OBJECTS=[])})
        print('MUTATION APPLIED FINGERPRINT_OBJECTS empty')
        fails += verdict_line('FINGERPRINT_OBJECTS empty', k.stage_problems(k.HARNESSES), 'nothing proves the rollback part')
        # d: the scaffold flag is derived
        u0, u1 = (self.M.STAGE_UNITS[two] + [None])[:2]
        if u1:
            dflt = self.unit_body[None] if isinstance(self.unit_body, dict) else self.unit_body
            k = Kit(**{**self._args, 'unit_body': {u0: "      res := 'PASS real';\n", None: dflt},
                       'model': _with(self.M, FIXTURE_BODY={**{k2: v for k2, v in self.fixture_body.items() if k2 is not None}, None: self.fixture_body[None], two: real})})
            t = k.HARNESSES[ht]
            ok = "'scaffold', true)" in t
            print(('ok   ' if ok else 'FAIL ') + f'scaffold derived: one real unit and one placeholder in {two} -> the text says scaffold true')
            fails += not ok
            k2 = Kit(**{**self._args, 'unit_body': {u: "      res := 'PASS real';\n" for u in [None] + self.M.STAGE_UNITS[two]},
                        'model': _with(self.M, FIXTURE_BODY={**{k3: v for k3, v in self.fixture_body.items() if k3 is not None}, None: self.fixture_body[None], two: real})})
            ok = "'scaffold', false)" in k2.HARNESSES[ht] and not [x for x in k2.pr_problems() if two in x]
            print(('ok   ' if ok else 'FAIL ') + f'scaffold derived: every unit, the fixture and the rollback part real in {two} -> false; check --pr does not list it')
            fails += not ok
        # the derived flag hand-edited the other way, in a stage that is a scaffold (or, if none is left, a real one)
        fs = next((f for f, t in self.HARNESSES.items() if "'scaffold', true)" in t), None)
        old, new = ("'scaffold', true)", "'scaffold', false)") if fs else ("'scaffold', false)", "'scaffold', true)")
        fs = fs or next((f for f, t in self.HARNESSES.items() if old in t), None)
        hand = {**self.HARNESSES, fs: self.HARNESSES[fs].replace(old, new, 1)} if fs else dict(self.HARNESSES)
        ok = bool(fs) and hand[fs] != self.HARNESSES[fs]
        print(('ok   red: ' if ok else 'FAIL MUTATION NOT APPLIED ') + f"scaffold: {new[:-1]} hand-edited in {fs} -> differs from the generated text (check red)")
        fails += not ok
        # K-C 3: check --pr on the real folder: (a) it lists exactly the stages whose derived flag is true; (b) one real unit
        # turned back into a placeholder adds exactly its stage (or, with no real unit, one scaffold stage made real drops out)
        def pr_set(k):
            return {x.split()[1] for x in k.pr_problems() if x.startswith('scaffold: ')}
        flagged = {s for s in self.STAGES if any("'scaffold', true)" in self.HARNESSES[f] for f in self.files_of(s) if f in self.HARNESSES)}
        got = pr_set(self)
        print(('ok   ' if got == flagged else 'FAIL ') + f'check --pr lists exactly the stages flagged scaffold ({len(flagged)}): '
              + (', '.join(sorted(got)) or 'none') + ('' if got == flagged else f' (flagged: {", ".join(sorted(flagged)) or "none"})'))
        fails += got != flagged
        ubody = lambda u: self.unit_body.get(u, self.unit_body[None]) if isinstance(self.unit_body, dict) else self.unit_body
        real_pick = next(((s, u) for s in self.STAGES if s not in flagged for u in self.units_of(s) if "'PLACEHOLDER'" not in ubody(u)), None)
        if real_pick:
            s3, u3 = real_pick
            ub = dict(self.unit_body) if isinstance(self.unit_body, dict) else {None: self.unit_body}
            k3 = Kit(**{**self._args, 'unit_body': {**ub, u3: "      res := 'PLACEHOLDER';\n"}})
            print(f'MUTATION APPLIED check --pr: the real unit {u3} of {s3} turned back into a placeholder')
            ok = pr_set(k3) == got | {s3}
            print(('ok   ' if ok else 'FAIL ') + f'check --pr then lists exactly the previous set plus {s3}')
            fails += not ok
        elif flagged:
            s3 = sorted(flagged)[0]
            k3 = Kit(**{**self._args, 'unit_body': {**({None: self.unit_body} if not isinstance(self.unit_body, dict) else self.unit_body),
                                                    **{u: "      res := 'PASS real';\n" for u in self.units_of(s3)}},
                        'model': _with(self.M, FIXTURE_BODY={**{k: v for k, v in self.fixture_body.items() if k is not None}, None: self.fixture_body[None],
                                                             s3: "    fx := fx || jsonb_build_object('n', 1);\n"})})
            print(f'MUTATION APPLIED check --pr: every unit and the fixture of {s3} made real')
            ok = pr_set(k3) == got - {s3}
            print(('ok   ' if ok else 'FAIL ') + f'check --pr then lists exactly the previous set without {s3}')
            fails += not ok
        else:
            print('FAIL MUTATION NOT APPLIED check --pr: no real unit and no scaffold stage')
            fails += 1
        # f.1: ledger preconditions in the text
        k = Kit(**{**self._args, 'model': _with(self.M, REQUIRES_LEDGER={two: ['20991231000000']}, EXCLUDES_LEDGER={two: ['20261203100000']})})
        t = k.HARNESSES[ht]
        ok = "/*LEDGER:check*/" in t and "version = '20991231000000'" in t and t.index('/*LEDGER:check*/') < t.index('/*FIXTURE:section*/')
        print(('ok   ' if ok else 'FAIL ') + 'ledger: REQUIRES/EXCLUDES checked before the fixture')
        fails += not ok
        # f.2: foreign rows
        print('MUTATION APPLIED foreign rows: removed_at two days back')
        fails += verdict_line('foreign rows: removed_at two days back', self.foreign_rows_problems("INSERT INTO x (removed_at) VALUES (now() - interval '2 days');"), 'dated 2 days')
        ok = not self.foreign_rows_problems("INSERT INTO x (removed_at) VALUES (now() - interval '1 hour');")
        print(('ok   ' if ok else 'FAIL ') + 'foreign rows: removed_at one hour back (green)')
        fails += not ok
        # e: copies by anchor
        mf = '20261123140000_backlog_4263_mcp_message_tools.sql'
        mt = open(os.path.join(MIGRATIONS, mf), encoding='utf-8').read()
        a, b = 'CREATE OR REPLACE FUNCTION public.mcp_get_message(', '$fn$;'
        good_md5 = md5(mt[mt.index(a):mt.index(b, mt.index(a)) + len(b)])
        kc = Kit(**{**self._args, 'model': _with(self.M, FIXTURE_COPIES={'c1': (mf, a, b, good_md5, {})})})
        ok = bool(kc.copy_text('c1')) and not [x for x in kc.folder_problems() if 'copy' in x]
        print(('ok   ' if ok else 'FAIL ') + 'copy by anchor: the anchored text and its md5 (green)')
        fails += not ok
        kc = Kit(**{**self._args, 'model': _with(self.M, FIXTURE_COPIES={'c1': (mf, a, b, '0' * 32, {})})})
        print('MUTATION APPLIED copy by anchor: a recorded md5 that the anchored text does not have')
        fails += verdict_line('copy by anchor: md5 differs', kc.folder_problems(), 'has md5')
        kc = Kit(**{**self._args, 'model': _with(self.M, FIXTURE_COPIES={'c1': (mf, a, b, good_md5, {'no such text': 'x'})})})
        print('MUTATION APPLIED copy by anchor: a substitution that matches nothing')
        fails += verdict_line('copy by anchor: substitution matches nothing', kc.folder_problems(), 'matches 0 times')
        # f.5: independence: the unit blocks do not depend on their order
        su = {**self.M.STAGE_UNITS, two: list(reversed(self.M.STAGE_UNITS[two]))}
        hr = self.build(su)
        same = all(hr[ht].count(self.unit(u)) == 1 and self.HARNESSES[ht].count(self.unit(u)) == 1 for u in self.M.STAGE_UNITS[two]) \
            and len(hr[ht]) == len(self.HARNESSES[ht])
        print(('ok   ' if same else 'FAIL ') + f'independence: {two} units reversed give the same unit texts')
        fails += not same
        # b: fixture cost split refinement
        h0 = next(st for st in self.STAGES if self.stage_class(st) != 'DRY-RUN ONLY')
        src = lambda ms: (ms, '2026-12-03T00:00:00Z\t1.0s\tfile\trepo x\tsent y\tkt-sql: HTTP 400\tlabel', '0' * 32)
        kf = Kit(**{**self._args, 'model': _with(self.M, MEASURED_FIXTURE_MS={h0: src(3200)})})
        print(f'MUTATION APPLIED {h0}: 3,500 ms with a 3,200 ms fixture, UNSPLITTABLE without "fixture cost"')
        fails += verdict_line(f'{h0}: fixture cost', kf.answer_problems(measured={h0: src(3500)}, unsplittable={h0: 'one race'}), 'splitting cannot help')
        ok = not [x for x in kf.answer_problems(measured={h0: src(3500)}, unsplittable={h0: 'fixture cost: the faithful fixture'}) if h0 in x]
        print(('ok   ' if ok else 'FAIL ') + f'{h0}: the same, UNSPLITTABLE "fixture cost" (green)')
        fails += not ok
        return fails

    def selftest(self, green_ok=False):
        fails = 0
        self.n_race_cases = 0
        base = self.stage_problems(self.HARNESSES) + self.partition_problems()
        print(('ok   ' if not base else 'FAIL ') + f'unmutated texts green ({len(base)} problems)')
        fails += bool(base)

        def verdict_line(name, pr, want):
            hit = [x for x in pr if want in x]
            print(('ok   red: ' if hit else 'FAIL not red by its rule: ') + name + (f' -> {hit[0]}' if hit else f' ({len(pr)} other problems)'))
            return 0 if hit else 1
        for name, f, o_, n_, want in self.text_cases():
            h = dict(self.HARNESSES)
            if h[f].count(o_) < 1:
                print(f'FAIL MUTATION NOT APPLIED {name}')
                fails += 1
                continue
            h[f] = h[f].replace(o_, '', 1) + o_ if n_ is None else h[f].replace(o_, n_, 1)
            print(f'MUTATION APPLIED {name}')
            fails += verdict_line(name, self.stage_problems(h) + self.partition_problems(h=h), want)
        for name, sux, rebuild, want in self.data_cases():
            h = self.build(sux) if rebuild else self.HARNESSES
            print(f'MUTATION APPLIED {name}')
            fails += verdict_line(name, self.partition_problems(stage_units=sux, h=h) + self.stage_problems(h, sux), want)
        # K-3: the 140000 mcp_get_message definition EXECUTEd in a unit is accepted
        f_g, t_g = self.install_green
        pr = [x for x in self.stage_problems({**self.HARNESSES, f_g: t_g}) if 'catches 57014' in x or 'statement_timeout' in x or 'EXECUTEd' in x]
        print(('ok   ' if not pr else 'FAIL ') + f'K-3: a unit EXECUTEs the 20261123140000 mcp_get_message definition: accepted ({len(pr)} problems)')
        fails += bool(pr)
        fails += self.k5_selftest(verdict_line)
        fails += self.fixture_selftest(verdict_line)
        fails += self.helpers_selftest(verdict_line)
        fails += self.k7_kb_selftest(verdict_line)
        fails += self.kf_selftest(verdict_line)
        fails += self.ke_selftest(verdict_line)
        fails += self.kg_selftest(verdict_line)
        fails += self.kh_race_selftest(verdict_line)
        pp = self.producer_pin_problems()
        print(('ok   ' if not pp else 'FAIL ') + f'K-F: the folder\'s producer pins equal their derivation ({len(pp)} problems)' + (f' -> {pp[0]}' if pp else ''))
        fails += bool(pp)
        # K-2: a body per unit
        u0 = self.M.STAGE_UNITS[self.P['two']][0]
        dflt = self.unit_body[None] if isinstance(self.unit_body, dict) else self.unit_body
        custom = "      res := 'PASS custom body 4271';\n"
        dk = Kit(**{**self._args, 'unit_body': {u0: custom, None: dflt}})
        n_custom = sum(t.count(custom) for t in dk.HARNESSES.values())
        ok = n_custom == 1 and custom in dk.unit(u0) and not dk.body_problems()
        print(('ok   ' if ok else 'FAIL ') + f'K-2: a dict body appears in its unit only ({n_custom} occurrence)')
        fails += not ok
        print('MUTATION APPLIED K-2: a body for an unknown unit id')
        fails += verdict_line('K-2: a body for an unknown unit id', self.body_problems({'ZZ_unknown': custom, None: dflt}), 'is not a unit of the model')
        print('MUTATION APPLIED K-2: no default body')
        fails += verdict_line('K-2: no default body', self.body_problems({u0: custom}), 'no default body')
        dk2 = Kit(**{**self._args, 'unit_body': {u0: f"      PERFORM public.{TRAP_PICK}('x', NULL, 'x', 'x', 1);\n" + dflt, None: dflt}})
        print(f'MUTATION APPLIED K-2: a dict body of an undeclared unit calls {TRAP_PICK}')
        fails += verdict_line(f'K-2: a dict body of an undeclared unit calls {TRAP_PICK}', dk2.stage_problems(dk2.HARNESSES), 'without being declared in CALLS_TRAPPING')
        # K-4: the README's DRY-RUN ONLY sentence
        rd0 = self.readme_problems()
        print(('ok   ' if not rd0 else 'FAIL ') + f'K-4: README stage sentences agree with the table ({len(rd0)} problems)')
        fails += bool(rd0)
        hosted0 = next(s for s in self.STAGES if self.stage_class(s) != 'DRY-RUN ONLY')
        txt = self.readme().replace('DRY-RUN ONLY stages: ', f'DRY-RUN ONLY stages: `{hosted0}` (wrong), ', 1)
        print(f'MUTATION APPLIED K-4: the README names {hosted0} as DRY-RUN ONLY')
        fails += verdict_line(f'K-4: the README names {hosted0} as DRY-RUN ONLY', self.readme_problems(txt), 'the DRY-RUN ONLY sentence names')
        # split rule (ruling F, (i)): a hosted-bound stage measured over the line must be split or declared unsplittable
        src = lambda ms: (ms, '2026-12-03T00:00:00Z\t1.0s\tfile\trepo x\tsent y\tkt-sql: HTTP 400\tlabel', '0' * 32)
        print(f'MUTATION APPLIED split rule: {hosted0} measured at 3,001 ms')
        fails += verdict_line(f'split rule: {hosted0} measured at 3,001 ms', self.answer_problems(measured={hosted0: src(3001)}), 'split it')
        ok2 = not [x for x in self.answer_problems(measured={hosted0: src(3001)}, unsplittable={hosted0: 'one race needs both rows'}) if 'split it' in x]
        print(('ok   ' if ok2 else 'FAIL ') + f'split rule: {hosted0} at 3,001 ms declared UNSPLITTABLE with a reason: accepted')
        fails += not ok2
        # K-1: a model with a race runs its race cases
        if any(is_race(s) and self.M.STAGE_UNITS[s] for s in self.STAGES):
            print(('ok   ' if self.n_race_cases > 0 else 'FAIL ') + f'K-1: race cases run for a model with a race: {self.n_race_cases}')
            fails += self.n_race_cases == 0
        # C6: with the migration file present, every static id needs an implementing check
        print('MUTATION APPLIED the migration file exists and the static ids have no checks')
        fails += verdict_line('the migration file exists and the static ids have no checks', self.static_problems(migration_exists=True, checks={}),
                              'has no implementing check now that the migration exists')
        sp0 = self.static_problems(migration_exists=False)
        print(('ok   ' if not sp0 else 'FAIL ') + f'no migration file yet: static ids not required ({len(sp0)} problems)')
        fails += bool(sp0)
        # D3: the count pinned to the body it mirrors
        if self.dbwide_sql:
            fn = next(iter(self.dbwide_sql))
            base = self.dbwide_problems()
            print(('ok   ' if not base else 'FAIL ') + f'dbwide count pins as given ({len(base)} problems)')
            fails += bool(base)
            print(f'MUTATION APPLIED the recorded body md5 of {fn} changed')
            fails += verdict_line(f'the recorded body md5 of {fn} changed', self.dbwide_problems(src_md5={**self.dbwide_src_md5, fn: '0' * 32}),
                                  'was derived from body md5')
            b0 = self.dbwide_bodies.get(fn, '')
            m = re.search(r'[A-Za-z]{4,}', b0)
            if not m:
                print(f'FAIL MUTATION NOT APPLIED one word of the {fn} body')
                fails += 1
            else:
                print(f'MUTATION APPLIED one word of the {fn} body changed')
                fails += verdict_line(f'one word of the {fn} body changed',
                                      self.dbwide_problems(bodies={**self.dbwide_bodies, fn: b0[:m.start()] + m.group(0) + 'x' + b0[m.end():]}),
                                      'was derived from body md5')
        # C2 positive control: the same call from a unit DECLARED as calling it is accepted
        u0 = self.M.STAGE_UNITS[self.P['two']][0]
        dk = Kit(**{**self._args, 'model': _with(self.M, CALLS_TRAPPING={**self.calls_trapping, u0: [TRAP_PICK]})})
        h = dict(dk.HARNESSES)
        f0 = self.P['f_two']
        blk = dk.unit(u0)
        call = f"      PERFORM public.{TRAP_PICK}('x', NULL, 'x', 'x', 1);\n"
        h[f0] = h[f0].replace(blk, blk.replace(UNDO_ANCHOR, call + UNDO_ANCHOR), 1)
        if h[f0] == dk.HARNESSES[f0] or blk.count(UNDO_ANCHOR) != 1 or call not in h[f0]:
            print(f'FAIL MUTATION NOT APPLIED declared unit {u0} calling {TRAP_PICK}')
            fails += 1
        else:
            pr = [x for x in dk.stage_problems(h) if TRAP_PICK in x or 'outcome' in x]
            print(('ok   ' if not pr else 'FAIL ') + f'declared unit {u0} calling {TRAP_PICK} is accepted ({len(pr)} problems)')
            fails += bool(pr)
        def verdict_line_a(name, pr, want):
            hit = [x for x in pr if want in x]
            print(('ok   red: ' if hit else 'FAIL not red by its rule: ') + name + (f' -> {hit[0]}' if hit else f' ({len(pr)} other problems)'))
            return 0 if hit else 1
        # ruling F: the answer field on measured times
        h0 = next(s for s in self.STAGES if self.stage_class(s) not in ('DRY-RUN ONLY',))
        d0 = next(s for s in self.STAGES if self.stage_class(s) == 'DRY-RUN ONLY')
        src = lambda ms: (ms, '2026-12-03T00:00:00Z\t1.0s\tfile\trepo x\tsent y\tkt-sql: HTTP 400\tlabel', '0' * 32)
        for name, meas, st, want in [('a hosted-bound stage measured at 3,001 ms', {h0: src(3001)}, h0, 'read from the server log'),
                                     ('a hosted-bound stage measured at 3,000 ms', {h0: src(3000)}, h0, 'expected'),
                                     ('a hosted-bound stage not measured', {}, h0, 'unknown (unmeasured)'),
                                     ('a DRY-RUN ONLY stage measured at 100 ms', {d0: 100}, d0, 'n/a')]:
            got = self.answer(st, meas)
            fails += got != want
            print(('ok   ' if got == want else 'FAIL ') + f'answer: {name} ({st}): {got!r}, expected {want!r}')
        # K-C 4: the expected set derived independently of answer_problems(), then three mutations that must move it exactly
        meas0 = dict(getattr(self.M, 'MEASURED_MS', {}))
        unsplit0 = dict(getattr(self.M, 'UNSPLITTABLE', {}))
        hosted = [s for s in self.STAGES if self.stage_class(s) != 'DRY-RUN ONLY']
        real_st = lambda s: bool([f for f in self.files_of(s) if f in self.HARNESSES]) and not any(
            "'PLACEHOLDER'" in self.HARNESSES[f] for f in self.files_of(s) if f in self.HARNESSES)

        def expect(meas):
            e = set()
            for s in hosted:
                if real_st(s) and s not in meas:
                    e.add(f'answer: {s} has real units and no measured dry-run time (ruling F)')
                v = meas.get(s)
                ms = v[0] if isinstance(v, (tuple, list)) and v else v
                if isinstance(ms, int) and ms > ANSWER_EXPECTED_MAX_DRYRUN_MS and not str(unsplit0.get(s, '')).strip():
                    e.add(f'split:{s}')
            return e

        def norm(pr):
            return {(f"split:{x.split()[1]}" if 'split it' in x or 'splitting cannot help' in x else x) for x in pr}
        base_a = self.answer_problems()
        ok = norm(base_a) == expect(meas0) and len(base_a) == len(expect(meas0))
        print(('ok   ' if ok else 'FAIL ') + f'answer rules exactly as expected ({len(base_a)} lines): '
              + ('; '.join(sorted(norm(base_a))) or 'none') + ('' if ok else f' (expected: {"; ".join(sorted(expect(meas0))) or "none"})'))
        fails += not ok
        srcd = lambda ms: (ms, '2026-12-03T00:00:00Z\t1.0s\tfile\trepo x\tsent y\tkt-sql: HTTP 400\tlabel', '0' * 32)
        n_app = 0
        rm = next((s for s in hosted if s in meas0 and real_st(s)), None)   # (i) one measurement removed
        if rm:
            m = {k: v for k, v in meas0.items() if k != rm}
            got = norm(self.answer_problems(measured=m))
            ok = got == expect(meas0) | {f'answer: {rm} has real units and no measured dry-run time (ruling F)'} and got == expect(m)
            print(f'MUTATION APPLIED answer (i): the measurement of {rm} removed')
            print(('ok   ' if ok else 'FAIL ') + f'answer (i): {rm} added, nothing else moved')
            fails += not ok
            n_app += 1
        ad = next((s for s in hosted if s not in meas0 and real_st(s)), None)   # (ii) a sourced 2,000 ms for an unmeasured real stage
        if ad:
            m = {**meas0, ad: srcd(2000)}
            got = norm(self.answer_problems(measured=m))
            ok = got == expect(meas0) - {f'answer: {ad} has real units and no measured dry-run time (ruling F)'} and got == expect(m)
            print(f'MUTATION APPLIED answer (ii): {ad} given a sourced 2,000 ms')
            print(('ok   ' if ok else 'FAIL ') + f'answer (ii): {ad} removed, nothing else moved')
            fails += not ok
            n_app += 1
        if not rm and not ad:
            print('FAIL MUTATION NOT APPLIED answer (i)/(ii): no measured real stage and no unmeasured real stage')
            fails += 1
        sp = next((s for s in hosted if s not in unsplit0), None)   # (iii) 3,001 ms, no UNSPLITTABLE entry
        if sp:
            m = {**meas0, sp: srcd(3001)}
            got = norm(self.answer_problems(measured=m))
            ok = got == expect(m) and f'split:{sp}' in got and f'split:{sp}' not in norm(base_a)
            print(f'MUTATION APPLIED answer (iii): {sp} measured at 3,001 ms')
            print(('ok   ' if ok else 'FAIL ') + f'answer (iii): one split line added for {sp}')
            fails += not ok
            n_app += 1
        if n_app < 2:
            print(f'FAIL MUTATION NOT APPLIED answer: only {n_app} of the three mutations apply')
            fails += 1
        h0 = rm or ad or h0   # the "real units, no measurement" case below points at the same derived stage
        f_h0 = next(iter(self.files_of(h0)))
        h = dict(self.HARNESSES); h[f_h0] = h[f_h0].replace("'PLACEHOLDER'", "'PASS real unit'")
        no_meas = {k: v for k, v in dict(getattr(self.M, 'MEASURED_MS', {})).items() if k != h0}
        if "'PLACEHOLDER'" in h[f_h0]:
            print(f'FAIL MUTATION NOT APPLIED {h0}: its units made real')
            fails += 1
        else:   # made real here, or already real: either way real units, and its measurement taken away
            print(f'MUTATION APPLIED {h0}: its units real, no measurement')
            fails += verdict_line_a(f'{h0}: real units, no measurement', self.answer_problems(h=h, measured=no_meas), 'has real units and no measured dry-run time')
        print(f'MUTATION APPLIED {h0}: a measurement without its source')
        fails += verdict_line_a(f'{h0}: a measurement without its source', self.answer_problems(h=h, measured={h0: 2000}), 'is not (ms, calls.log line, sent md5)')
        ok_meas = self.answer_problems(h=h, measured={h0: src(2000)})
        print(('ok   ' if not [x for x in ok_meas if h0 in x] else 'FAIL ') + f'{h0}: real units with a sourced measurement accepted')
        fails += bool([x for x in ok_meas if h0 in x])
        fails += self.report_selftest(green_ok)
        if any(is_race(s) and self.M.STAGE_UNITS[s] for s in self.STAGES):
            print(('ok   ' if self.n_race_cases >= 4 else 'FAIL ') + f'K-1: race cases run in all for a model with a race: {self.n_race_cases}')
            fails += self.n_race_cases < 4
        print('selftest: OK' if fails == 0 else f'selftest: {fails} FAILED')
        return 1 if fails else 0


# ------------------------------------------------------------------------------------------------ the kit's own selftest
def demo_model(no_race=False):
    """a small built-in model with every kind of stage, for the kit's own selftest (no file is written); no_race: the
    same without race stages"""
    import types
    planned = {
        'FX1_fixture': ('fixture', 'demo', 'M', ()),
        'ST1_reads': ('control', 'demo', 'S', ()),
        'C1_first': ('control', 'demo', 'M', ()),
        'C2_second': ('control', 'demo', 'M', ()),
        'C3_other': ('control', 'demo', 'L', ()),
        'C5_big': ('control', 'demo', 'L', ()),
        'C4_apply': ('control', 'demo', 'L', ('in_call_apply',)),
        'M1_mutant': ('mutant', 'demo', 'M', ()),
        'M2_mutant': ('mutant', 'demo', 'M', ()),
        'M3_trigger': ('mutant', 'demo', 'M', ('drops_trigger',)),
        'R1_race': ('race', 'demo', 'M', ()),
        'R1m_race_mutant': ('mutant', 'demo', 'M', ()),
        'C6_dbwide': ('control', 'demo', 'S', ()),
        'S1_static': ('static', 'demo', 'S', ()),
    }
    stages = ['fixtures', 'structure', 'controls-1', 'controls-2', 'controls-3', 'controls-4', 'mutants-1', 'mutants-2',
              'races-1', 'races-1-m']
    su = {'fixtures': ['FX1_fixture'], 'structure': ['ST1_reads'], 'controls-1': ['C1_first', 'C2_second'],
          'controls-2': ['C3_other', 'C5_big'], 'controls-3': ['C4_apply'], 'mutants-1': ['M1_mutant', 'M2_mutant'],
          'controls-4': ['C6_dbwide'], 'mutants-2': ['M3_trigger'], 'races-1': ['R1_race'], 'races-1-m': ['R1m_race_mutant'],
          'static': ['S1_static']}
    locks = {'reads': 'reads', 'rows': 'fixture rows', 'apply': 'apply locks'}
    stage_locks = {s: ['reads', 'rows'] for s in stages}
    stage_locks['structure'] = ['reads']
    stage_locks['controls-3'] = ['reads', 'rows', 'apply']
    if no_race:
        planned = {k: v for k, v in planned.items() if k not in ('R1_race', 'R1m_race_mutant')}
        stages = [s for s in stages if not is_race(s)]
        su = {k: v for k, v in su.items() if not is_race(k)}
    return types.SimpleNamespace(PLANNED=planned, NEG='N0_noop', STAGES=stages, STAGE_UNITS=su,
                                 DRY_RUN_ONLY_BY_RULING={'mutants-1', 'mutants-2', 'controls-3', 'races-1-m'}, LOCKS=locks, STAGE_LOCKS=stage_locks,
                                 DBWIDE_CALLS={'C6_dbwide': 'demo_dbwide_fn'}, DBWIDE_COUNT_SQL={'demo_dbwide_fn': 'SELECT 0'},
                                 DBWIDE_SOURCE_MD5={'demo_dbwide_fn': md5(DEMO_BODY)},
                                 CALLS_TRAPPING={'C3_other': [TRAP_PICK]},
                                 FINGERPRINT_OBJECTS=['function:public.mcp_get_message(text,bytea,text,text,integer)', 'table:public.mcp_message_reads'],
                                 FIXTURE_TABLES={'public.mcp_message_reads': 'owner_user_id'},
                                 DIRECT_TABLES={'auth.users': 'GoTrue writes it; no SQL producer'},
                                 FIXTURE_BODY={'controls-4': "    fx_owners := ARRAY[gen_random_uuid()];\n" + FIXTURE_PLACEHOLDER,
                                               # K-C: one real hosted-bound stage, measured, so the answer-rule cases have a stage to move
                                               'fixtures': "    fx := fx || jsonb_build_object('n', 1);\n"},
                                 MEASURED_MS={'fixtures': (100, '2000-01-01T00:00:00Z\t1.0s\tdemo\trepo x\tsent y\tkt-sql: HTTP 400\tdemo', '0' * 32)},
                                 MEASURED_FIXTURE_MS={'fixtures': (50, '2000-01-01T00:00:00Z\t1.0s\tdemo\trepo x\tsent y\tkt-sql: HTTP 400\tdemo', '0' * 32)})


DEMO_BODY = '\nBEGIN\n  PERFORM 1;\nEND\n'


def demo_kit(no_race=False):
    # K-C: the demo's one real stage (fixtures) has a real unit; every other unit is the placeholder
    body = {None: "      res := 'PLACEHOLDER';\n", 'FX1_fixture': "      res := pg_temp.pass(true, 'demo real unit');\n"}
    what = {'races-a': 'session A.', 'races-b': 'session B.'}
    parts = {'title': 'demo', 'header_id': 'DEMO', 'not_yet': 'demo.', 'jest': 'demo.test.ts', 'fixture_users': 'demo.'}
    return Kit(here=KIT_HERE, rel='supabase/tests/backlog-4271-common/demo', version='20000101000000', label='harness-demo',
               tag='demo0', result_marker='DEMO_RESULT', file_prefix='harness-demo-', model=demo_model(no_race),
               unit_body=body, what=what, readme_parts=parts, dbwide_bodies={'demo_dbwide_fn': DEMO_BODY},
               trapping_upto='99999999999999')


if __name__ == '__main__':
    import sys
    a = sys.argv[1:]
    if a[:1] == ['selftest']:
        g = a[1:2] == ['--control-green-ok']
        print('== demo model with races')
        r1 = demo_kit().selftest(green_ok=g)
        print('== demo model without races (K-1)')
        r2 = demo_kit(no_race=True).selftest(green_ok=g)
        # the control must turn BOTH red; the plain run passes only when both pass
        sys.exit((1 if (r1 and r2) else 3) if g else (1 if (r1 or r2) else 0))
    raise SystemExit('usage: stagekit.py selftest [--control-green-ok]')
