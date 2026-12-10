#!/usr/bin/env python3
"""BACKLOG-4265 / BACKLOG-4263 result-detail rule, run by call_shape.gen_check for every harness folder.

Lane rule: results carry types, keys, counts and SQLSTATEs only.

Checked in the SQL text of a harness folder (comments and single-quoted literals blanked, dollar-quoted bodies read):
  R1  an error handler records SQLSTATE, not the message: SQLERRM appears only as the left operand of a comparison
      with a literal (=, <>, !=, LIKE, NOT LIKE, ILIKE, NOT ILIKE).
  R2  in a result detail -- the second argument of pg_temp.pass(...), the second argument of pg_temp.rec(...), and the
      expression after RETURN 'FAIL -- there is no:
      (a) <variable>::text where the variable is declared jsonb, json or record (or %ROWTYPE) in the same body;
      (b) <call>(...)::text where <call> is not in SAFE_CALLS, or (...)::text after a bare parenthesis;
      (c) a jsonb, json or record variable passed whole to one of WRAPPERS;
      (d) SQLERRM other than in such a comparison.
  R1 and R2 are on where ENABLED says so (backlog-4265 only). In the other folders an error handler records
  'ERROR ' || SQLSTATE || left(SQLERRM, n): the message names a constraint or a refusal; the row values of a
  violation are in its DETAIL, which R3 keeps out of every result.
  R3  (every folder in SHARED) no GET STACKED DIAGNOSTICS read of PG_EXCEPTION_DETAIL, PG_EXCEPTION_CONTEXT,
      PG_EXCEPTION_HINT or MESSAGE_TEXT, outside comments (inside string literals too).
  R4  (every folder in SHARED) a database-wide answer -- a call of a function in the folder's DBWIDE list, directly or
      through a query literal run by an EXECUTOR or EXECUTE, and every variable assigned from it (in text order) --
      reaches nothing but: a length or count (SAFE_FUNCS, the folder's SAFE_EXTRA), a comparison or membership test,
      a cast to a number or boolean, a field in SAFE_KEYS or under 'counts', a set-returning call inside a counting or
      EXISTS subquery, an argument of a query run by an executor whose own answer is then judged, or a PERFORM that
      discards it. Anything else is red, whatever the route: pg_temp.rec / pass, ||, ::text, ::jsonb::text, CAST,
      format, to_jsonb, left, RAISE, RETURN, a text variable that carries it on, ->> or #>> of another field.
What R4 cannot see: a value carried around a loop's back edge (taint is followed in text order); a value written to a
table and read back later; SQL assembled at run time from text it cannot read; a database-wide function missing from
DBWIDE; a mutant that widens a caller-scoped function (drops its owner filter), whose answer is database-wide only under
that mutant; and a SAFE_EXTRA helper's own body (each is listed with where it was read). set_config(name, <answer>) is
red, so a set_config / current_setting round trip of an answer is caught where the value is set. R3 reads statements
outside comments, string literals included (an EXECUTE or format text). What R1/R2 cannot see: a text
variable that holds text of another row; a field taken out with ->> or #>>; a value that reaches the output another
way; SQL assembled at run time; and the composed texts a folder lists in COMPOSED (each is checked in its own folder).

EXEMPT   a recorded exemption (BACKLOG-4272 K6c) for seven R4 findings in the backlog-4271-m1 stage files that are
recorded as sent. An entry holds folder, file, the file's md5, line, a prefix of the finding's rule text, a reason class
and a pointer to the send record. It applies only in backlog-4271-m1 and only while the file's md5 is the recorded one:
a different md5 voids the file's entries (its findings are red). An entry that matches no finding is red. Every run
prints the exemptions it applied. The list is to be removed when those stage files are regenerated.

`python3 result_detail.py all`   every folder, as gen.py check runs it (exit 1 on any finding)
`python3 result_detail.py dry <folder>...`   R1/R2 findings for folders, whether enabled or not (exit 0)
`python3 result_detail.py selftest [--control-green-ok]`   the rules against their own cases
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.abspath(os.path.join(HERE, '..'))

# Switched on per folder. Each folder below is enabled by its own PR, after that folder's sweep; until then its
# findings are reported by `dry` only and its generated files stay as they are.
ENABLED = {
    'backlog-4265': True,
    'backlog-4263-sync2-s1': False,
    'backlog-4263-sync2-s2': False,
    'backlog-4263-sync2-t': False,
    'backlog-4263-sync2-n': False,
    'backlog-4263-sync2-erase': False,
    'backlog-4266': False,
    'backlog-4263-sync2-w': False,
}
# texts a folder composes from another folder, removed (exact text) before its own files are read
COMPOSED = {'backlog-4265': ['backlog-4263-sync2-t/lib/helpers.sql', 'backlog-4263-sync2-t/lib/fixtures.sql']}
SAFE_CALLS = {'jsonb_build_object', 'json_build_object', 'count', 'cardinality', 'length', 'char_length', 'octet_length',
              'array_length', 'jsonb_array_length', 'json_array_length', 'has_table_privilege', 'has_sequence_privilege',
              'has_function_privilege', 'has_any_column_privilege', 'has_schema_privilege', 'pg_has_role', 'md5',
              'jsonb_typeof', 'json_typeof'}
WRAPPERS = {'jsonb_build_object', 'json_build_object', 'jsonb_build_array', 'json_build_array', 'to_jsonb', 'to_json',
            'row_to_json', 'concat', 'concat_ws', 'format', 'left', 'right', 'substr', 'substring'}


def blank(sql):
    """comments and the inside of single-quoted literals replaced by spaces (newlines kept); dollar bodies kept"""
    out, i, n = [], 0, len(sql)
    while i < n:
        if sql.startswith('--', i):
            j = sql.find('\n', i)
            j = n if j < 0 else j
            out.append(' ' * (j - i))
            i = j
            continue
        if sql.startswith('/*', i):
            depth, j = 0, i
            while j < n:
                if sql.startswith('/*', j):
                    depth += 1
                    j += 2
                elif sql.startswith('*/', j):
                    depth -= 1
                    j += 2
                    if depth == 0:
                        break
                else:
                    j += 1
            out.append(re.sub(r'[^\n]', ' ', sql[i:j]))
            i = j
            continue
        if sql[i] == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'" and sql[j + 1:j + 2] == "'":
                    j += 2
                    continue
                if sql[j] == "'":
                    break
                j += 1
            out.append("'" + re.sub(r'[^\n]', ' ', sql[i + 1:j]) + "'")
            i = j + 1
            continue
        out.append(sql[i])
        i += 1
    return ''.join(out)


def blank_comments(sql):
    """comments replaced by spaces (newlines kept); string literals and dollar bodies kept"""
    out, i, n = [], 0, len(sql)
    while i < n:
        if sql[i] == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'" and sql[j + 1:j + 2] == "'":
                    j += 2
                    continue
                if sql[j] == "'":
                    break
                j += 1
            out.append(sql[i:j + 1])
            i = j + 1
            continue
        if sql.startswith('--', i) or sql.startswith('/*', i):
            if sql.startswith('--', i):
                j = sql.find('\n', i)
                j = n if j < 0 else j
                out.append(' ' * (j - i))
            else:
                depth, j = 0, i
                while j < n:
                    if sql.startswith('/*', j):
                        depth += 1
                        j += 2
                    elif sql.startswith('*/', j):
                        depth -= 1
                        j += 2
                        if depth == 0:
                            break
                    else:
                        j += 1
                out.append(re.sub(r'[^\n]', ' ', sql[i:j]))
            i = j
            continue
        out.append(sql[i])
        i += 1
    return ''.join(out)


def close_paren(t, i):
    """index of the ')' matching the '(' at i"""
    depth = 0
    for j in range(i, len(t)):
        if t[j] == '(':
            depth += 1
        elif t[j] == ')':
            depth -= 1
            if depth == 0:
                return j
    return len(t) - 1


def open_paren(t, j):
    """index of the '(' matching the ')' at j"""
    depth = 0
    for i in range(j, -1, -1):
        if t[i] == ')':
            depth += 1
        elif t[i] == '(':
            depth -= 1
            if depth == 0:
                return i
    return 0


def args(t, i):
    """top-level arguments of the call whose '(' is at i, as (start, end) spans"""
    j = close_paren(t, i)
    out, depth, s = [], 0, i + 1
    for k in range(i + 1, j):
        c = t[k]
        if c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
        elif c == ',' and depth == 0:
            out.append((s, k))
            s = k + 1
    out.append((s, j))
    return out


def bodies(t):
    """(start, end) of every dollar-quoted body, and of the whole text as the outer body"""
    out = [(0, len(t))]
    for m in re.finditer(r'\$([A-Za-z_][A-Za-z_0-9]*)?\$', t):
        tag = m.group(0)
        e = t.find(tag, m.end())
        if e > 0:
            out.append((m.end(), e))
    return out


def declared(body):
    """{variable: type} from the DECLARE sections of one body"""
    out = {}
    for d in re.finditer(r'\bDECLARE\b(.*?)\bBEGIN\b', body, re.I | re.S):
        for item in d.group(1).split(';'):
            m = re.match(r'\s*([a-z_][a-z_0-9]*)\s+([a-z_][a-z_0-9.%]*(\s*\[\])?)', item, re.I)
            if m:
                out[m.group(1).lower()] = m.group(2).lower()
    return out


def is_row(ty):
    return ty in ('jsonb', 'json', 'record') or ty.endswith('%rowtype')


def details(t, raw):
    """(start, end) spans of every result-detail expression; raw is the unblanked text at the same offsets"""
    out = []
    for m in re.finditer(r'pg_temp\.(pass|rec)\s*\(', t, re.I):
        a = args(t, m.end() - 1)
        if len(a) >= 2:
            out.append(a[1])
    for m in re.finditer(r"\bRETURN\s+'FAIL", raw, re.I):
        depth, k = 0, m.start()
        while k < len(t):
            if t[k] == '(':
                depth += 1
            elif t[k] == ')':
                depth -= 1
            elif t[k] == ';' and depth <= 0:
                break
            k += 1
        out.append((m.start(), k))
    return out


def findings(sql):
    """[(line, rule, text)] for one SQL text"""
    t = blank(sql)
    line = lambda i: t.count('\n', 0, i) + 1
    snip = lambda a, b: re.sub(r'\s+', ' ', sql[a:b]).strip()[:140]
    out = []
    for m in re.finditer(r'\bSQLERRM\b', t, re.I):
        if not re.match(r"\s*(=|<>|!=|(NOT\s+)?I?LIKE)\s*'", t[m.end():], re.I):
            out.append((line(m.start()), 'R1 SQLERRM recorded', snip(m.start(), m.end() + 60)))
    for b0, b1 in bodies(t):
        body = t[b0:b1]
        dec = declared(body)
        rows = {v for v, ty in dec.items() if is_row(ty)}
        for d0, d1 in details(body, sql[b0:b1]):
            d = body[d0:d1]
            at = b0 + d0
            for m in re.finditer(r'\b([a-z_][a-z_0-9]*)\s*::\s*text\b', d, re.I):
                if m.group(1).lower() in rows and (m.start() == 0 or d[m.start() - 1] != '.'):
                    out.append((line(at + m.start()), 'R2a row or JSON variable cast to text', snip(at + m.start(), at + m.end())))
            for m in re.finditer(r'\)\s*::\s*text\b', d, re.I):
                o = open_paren(d, m.start())
                name = re.search(r'([a-z_][a-z_0-9.]*)\s*$', d[:o], re.I)
                fn = name.group(1).lower().split('.')[-1] if name else ''
                if fn not in SAFE_CALLS:
                    out.append((line(at + m.start()), 'R2b function result cast to text', snip(at + max(o - 30, 0), at + m.end())))
            for m in re.finditer(r'\b([a-z_][a-z_0-9]*)\s*\(', d, re.I):
                if m.group(1).lower() not in WRAPPERS:
                    continue
                for a0, a1 in args(d, m.end() - 1):
                    if d[a0:a1].strip().lower() in rows:
                        out.append((line(at + a0), 'R2c row or JSON variable passed whole', snip(at + m.start(), at + a1)))
            for m in re.finditer(r'\bSQLERRM\b', d, re.I):
                if re.match(r"\s*(=|<>|!=|(NOT\s+)?I?LIKE)\s*'", d[m.end():], re.I):
                    continue
                out.append((line(at + m.start()), 'R2d SQLERRM in a detail', snip(at + m.start(), at + m.end() + 40)))
    return sorted(set(out))


def folder_files(here):
    out = []
    for dp, _, fs in os.walk(here):
        out += [os.path.join(dp, f) for f in fs if f.endswith('.sql')]
    return sorted(out)


def folder_findings(here):
    name = os.path.basename(os.path.normpath(here))
    removed = [open(os.path.join(TESTS, p), encoding='utf-8').read() for p in COMPOSED.get(name, [])]
    out = []
    for p in folder_files(here):
        text = open(p, encoding='utf-8').read()
        for r in removed:
            # keep the line count: the composed text becomes blank lines
            text = text.replace(r, '\n' * r.count('\n'))
        out += [(os.path.relpath(p, here), *f) for f in findings(text)]
    return out


def check(here):
    """problems for call_shape.gen_check: R1/R2 where ENABLED is True, and R3/R4 for every folder in SHARED"""
    name = os.path.basename(os.path.normpath(here))
    out = folder_findings(here) if ENABLED.get(name, False) else []
    if name in SHARED:
        out += folder_shared(here)
    out = sorted(set(out))
    problems = []
    if name == EXEMPT_FOLDER:
        out, problems = apply_exempt(here, out)
    return problems + ['RESULT DETAIL %s:%d %s: %s' % f for f in out]


def folder_shared(here):
    name = os.path.basename(os.path.normpath(here))
    removed = [open(os.path.join(TESTS, p), encoding='utf-8').read() for p in COMPOSED.get(name, [])]
    out = []
    for p in folder_files(here):
        text = open(p, encoding='utf-8').read()
        for r in removed:
            text = text.replace(r, '\n' * r.count('\n'))
        out += [(os.path.relpath(p, here), *f) for f in shared_findings(text, name)]
    return out


# ---------------------------------------------------------------------------------------------------- shared rules (all folders)
# R3 and R4 are on for every folder in SHARED. R1 and R2 above stay on only where ENABLED says so: in the other folders
# an error handler records 'ERROR ' || SQLSTATE || left(SQLERRM, n), and a constraint violation carries the row values
# in its DETAIL, which no folder reads (R3 keeps it that way).
SHARED = ('backlog-4265', 'backlog-4263-sync2-s1', 'backlog-4263-sync2-s2', 'backlog-4263-sync2-t', 'backlog-4263-sync2-n',
          'backlog-4263-sync2-erase', 'backlog-4266', 'backlog-4263-sync2-w', 'backlog-4271-m1', 'backlog-4271-m2', 'backlog-4271-w', 'backlog-4273-req',
          'backlog-4271-s3a', 'backlog-4271-s3a-vol', 'backlog-4268')
# backlog-4271-m1 is listed with EXEMPT (below): seven of its findings are recorded, not fixed (BACKLOG-4272 K6c).
# ---------------------------------------------------------------------------------------------------- recorded exemption
# A recorded exemption, not a rule change: seven R4 findings in three backlog-4271-m1 stage files whose md5s are records
# of sends that already happened (the reason classes are defined on the BACKLOG-4272 tracker item). It applies to
# EXEMPT_FOLDER only, and to a file only while the file's md5 is the one recorded here; remove the whole list when those
# stage files are regenerated (carry the answers in variables, not set_config).
# Entry: (folder, file, file md5, line, prefix of the finding's rule text, reason class, send-record pointer)
EXEMPT_FOLDER = 'backlog-4271-m1'
EXEMPT = (
    ('backlog-4271-m1', 'harness-m1-controls-3.sql', '6028f974928eaaa0f15f9b9b64a5de35', 547,
     'R4 database-wide answer passed to set_config', 'latent-fallback',
     'backlog-4271-m1/model.py:221,243 (dry-run D1-4), :351-371 (composed run), :410 (window D2); hosted test database window, recorded on the tracker'),
    ('backlog-4271-m1', 'harness-m1-controls-3.sql', '6028f974928eaaa0f15f9b9b64a5de35', 582,
     'R4 database-wide answer passed to set_config', 'real-pattern-guarded',
     'backlog-4271-m1/model.py:221,243 (dry-run D1-4), :351-371 (composed run), :410 (window D2); hosted test database window, recorded on the tracker'),
    ('backlog-4271-m1', 'harness-m1-controls-3.sql', '6028f974928eaaa0f15f9b9b64a5de35', 586,
     'R4 database-wide answer passed to set_config', 'rule-conservative',
     'backlog-4271-m1/model.py:221,243 (dry-run D1-4), :351-371 (composed run), :410 (window D2); hosted test database window, recorded on the tracker'),
    ('backlog-4271-m1', 'harness-m1-controls-3.sql', '6028f974928eaaa0f15f9b9b64a5de35', 615,
     'R4 database-wide answer passed to set_config', 'rule-conservative',
     'backlog-4271-m1/model.py:221,243 (dry-run D1-4), :351-371 (composed run), :410 (window D2); hosted test database window, recorded on the tracker'),
    ('backlog-4271-m1', 'harness-m1-mutants-2.sql', 'c57c665f484afdc469d717635812b699', 567,
     'R4 database-wide answer passed to set_config', 'rule-conservative',
     'backlog-4271-m1/model.py:224,246 (dry-run D1-10)'),
    ('backlog-4271-m1', 'harness-m1-mutants-2.sql', 'c57c665f484afdc469d717635812b699', 571,
     'R4 database-wide answer passed to set_config', 'rule-conservative',
     'backlog-4271-m1/model.py:224,246 (dry-run D1-10)'),
    ('backlog-4271-m1', 'harness-m1-mutants-3.sql', '0353485c256d4252b67f4588f321b26e', 633,
     'R4 database-wide answer passed to set_config', 'rule-conservative',
     'backlog-4271-m1/model.py:225,247 (dry-run D1-11)'),
)


def apply_exempt(here, found):
    """(findings left, problems) for the folder at `here`, read as EXEMPT_FOLDER. found = [(file, line, rule, text)].
    Prints the exemptions applied (count and sites) on every run."""
    problems, used, applied = [], set(), []
    md5 = {}
    for e in EXEMPT:
        folder, file, want, line, rule, reason, record = e
        if folder != EXEMPT_FOLDER:
            problems.append('RESULT DETAIL EXEMPT entry %s:%d names folder %s; only %s may be exempted (entry not applied)'
                            % (file, line, folder, EXEMPT_FOLDER))
            continue
        path = os.path.join(here, file)
        if file not in md5:
            md5[file] = hashlib.md5(open(path, 'rb').read()).hexdigest() if os.path.isfile(path) else None
        if md5[file] != want:
            problems.append('RESULT DETAIL EXEMPT entry %s:%d VOID: file md5 is %s, recorded %s (regenerated stage file: '
                            'rewrite it and remove its entries)' % (file, line, md5[file], want))
            continue
        hit = [i for i, f in enumerate(found) if i not in used and f[0] == file and f[1] == line and f[2].startswith(rule)]
        if not hit:
            problems.append('RESULT DETAIL EXEMPT entry %s:%d matches no finding (stale or mistyped entry)' % (file, line))
            continue
        used.add(hit[0])
        applied.append('%s:%d [%s]' % (file, line, reason))
    print('result-detail: %d exemption(s) applied in %s (recorded exemption, BACKLOG-4272 K6c): %s'
          % (len(applied), EXEMPT_FOLDER, '; '.join(applied) if applied else 'none'))
    return [f for i, f in enumerate(found) if i not in used], problems

# Product functions whose answer covers more than the caller's own rows, per folder (read from what each folder's
# texts call), and the folder's own pg_temp wrappers that return such an answer.
#   erase: the claim lists every fenced blob, rowless object and scrub owner; scrub, finish and note answer for a run;
#          the secret is the webhook secret; invoke posts.  s1: the move-notice claim lists every due notice.
#   4266: the connect-notice claim lists every due notice.  4265: it calls the erase claim and scrub.
#   t, n and w: none. w's readers answer for the fixture caller only. t's database-wide job _mcp_prune_message_reads answers an integer count, and every other call of t, n
#   and s2 answers for the fixture caller only. The erase invoke answers a pg_net request number.
#   4271-m2 and 4271-w: the connect-notice claim (named in their texts); m2's _mcp_prune_unused_clients answers an integer
#   count, as t's prune does; every other call answers for the fixture caller only. 4273-req: none (todo writes and
#   reads for the fixture caller). 4271-s3a: the turn-off purge (takes the oldest owed owner, answers counts and a state
#   word) and the account-notice claim (lists every due notice); every other call answers for the fixture caller only. 4271-s3a-vol: the turn-off purge (one
#   call in the volume measurement; counts and a state word).
DBWIDE = {
    'backlog-4263-sync2-erase': ['cloud_blob_erase_claim', 'cloud_blob_erase_scrub', 'cloud_blob_erase_finish',
                                 'cloud_blob_erase_note', 'cloud_blob_erase_secret',
                                 'pg_temp.claim', 'pg_temp.scrub', 'pg_temp.finish'],
    'backlog-4263-sync2-s1': ['cloud_computer_move_notice_claim'],
    'backlog-4266': ['ai_app_notice_claim'],
    'backlog-4265': ['cloud_blob_erase_claim', 'cloud_blob_erase_scrub'],
    'backlog-4263-sync2-t': [],
    'backlog-4263-sync2-s2': [],
    'backlog-4263-sync2-n': [],
    'backlog-4263-sync2-w': [],
    'backlog-4271-m1': ['cloud_blob_erase_claim', 'cloud_blob_erase_finish', 'cloud_blob_erase_scrub'],
    'backlog-4271-m2': ['ai_app_notice_claim'],
    'backlog-4271-w': ['ai_app_notice_claim'],
    'backlog-4273-req': [],
    'backlog-4271-s3a': ['cloud_off_purge', 'cloud_account_notice_claim', 'pg_temp.purge', 'cloud_scope_erase_owners', 'pg_temp.own'],
    'backlog-4271-s3a-vol': ['cloud_off_purge'],
    # BACKLOG-4268: the three claims and the give-up list answer for every user; pg_temp.nclaim / glist call them
    'backlog-4268': ['ai_app_notice_claim', 'cloud_computer_move_notice_claim', 'cloud_account_notice_claim',
                     'security_notice_gave_up_list', 'pg_temp.nclaim', 'pg_temp.glist'],
}
# fields of those answers that hold a count, a boolean or a fixed state word, never a row value (read from the
# functions' RETURN statements: erase claim counts/dry_run, scrub, finish, note)
SAFE_KEYS = {'state', 'more', 'scrubbed', 'would_scrub', 'files', 'messages', 'blob_rows_deleted', 'blob_rows_kept',
             'noted', 'keys_added', 'dry_run', 'counts', 'listing_capped', 'rows', 'owners_left', 'aged', 'lowered', 'fenced'}
# consumers whose result cannot carry another row's value
SAFE_FUNCS = {'jsonb_array_length', 'json_array_length', 'jsonb_typeof', 'json_typeof', 'count', 'cardinality',
              'array_length', 'length', 'char_length', 'octet_length', 'md5', 'bool_or', 'bool_and', 'exists'}
# a folder's own helpers that return only a boolean, a key list, a SQLSTATE or a number (read from their definitions)
SAFE_EXTRA = {'backlog-4263-sync2-erase': {'has_text'}, 'backlog-4265': {'keys65', 'state65', 'short65'},
              'backlog-4271-s3a': {'own_is'},
              # BACKLOG-4268 (backlog-4268/gen.py FX68): listed, listed_some, ckeys and lshape return boolean only
              'backlog-4268': {'listed', 'listed_some', 'ckeys', 'lshape'}}
# calls that run a query text: a database-wide name inside a literal counts only as an argument of one of these
EXECUTORS = {'call_as', 'svc', 'call', 'j'}
SRF = {'jsonb_array_elements', 'jsonb_array_elements_text', 'json_array_elements', 'json_array_elements_text',
       'jsonb_each', 'jsonb_each_text', 'jsonb_object_keys', 'unnest'}
CMP = re.compile(r'\s*(=|<>|!=|<=|>=|<|>|\?\||\?&|\?|@>|<@|~|!~|IS\b|IN\b|NOT\s+IN\b|(NOT\s+)?I?LIKE\b|BETWEEN\b)', re.I)
CMP_BEFORE = re.compile(r'((?<![:<>!])=|<>|!=|<=|>=|(?<![-#])<|(?<![-#=])>|@>|<@|\bIN|\bLIKE|\bILIKE)\s*[(\s]*$', re.I)
NUMCAST = re.compile(r'\s*(\)\s*)*::\s*(int|integer|bigint|smallint|numeric|boolean|bool|real|float8|double\s+precision)\b', re.I)


def _dollar_blank(t):
    """t with every dollar-quoted segment's inside blanked (the tags kept), so a body is read one level at a time"""
    out, i = list(t), 0
    for m in re.finditer(r'\$([A-Za-z_][A-Za-z_0-9]*)?\$', t):
        pass
    i = 0
    while True:
        m = re.compile(r'\$([A-Za-z_][A-Za-z_0-9]*)?\$').search(t, i)
        if not m:
            break
        e = t.find(m.group(0), m.end())
        if e < 0:
            break
        for k in range(m.end(), e):
            if out[k] != '\n':
                out[k] = ' '
        i = e + len(m.group(0))
    return ''.join(out)


def _statements(t):
    """(start, end) of each statement of one body level: split on ';' at parenthesis depth 0"""
    out, depth, s = [], 0, 0
    for k, c in enumerate(t):
        if c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
        elif c == ';' and depth <= 0:
            out.append((s, k))
            s, depth = k + 1, 0
    out.append((s, len(t)))
    return out


def _enclosing_call(t, s):
    """(name, '(' index, ')' index) of the innermost call or parenthesis enclosing position s, or None"""
    depth = 0
    for i in range(s - 1, -1, -1):
        if t[i] == ')':
            depth += 1
        elif t[i] == '(':
            if depth == 0:
                m = re.search(r'([A-Za-z_][A-Za-z_0-9.]*)\s*$', t[:i])
                return (m.group(1).lower().split('.')[-1] if m else ''), i, close_paren(t, i)
            depth -= 1
    return None


def _route(t, s, e):
    """why an occurrence at [s, e) is unsafe (the route it takes), or None when its use cannot carry a row value"""
    raw_after = t[e:]
    # a JSON path chain after the value
    keys, extracted, k = [], False, e
    while True:
        m = re.match(r"\s*(->>|->|#>>|#>)\s*('[^']*'|\d+)", t[k:])
        if not m:
            break
        keys.append(m.group(2))
        extracted = extracted or m.group(1) in ('->>', '#>>')
        k += m.end()
    after = t[k:]
    before = t[:s]
    if keys and any(x.strip("'").strip() in ('counts',) for x in keys[:-1] + keys[-1:]):
        return None                                  # under the counts object: numbers only
    if keys and KEYNAMES.get((s, e)) and KEYNAMES[(s, e)][-1] in SAFE_KEYS:
        return None
    if CMP.match(re.sub(r'^\s*(\)\s*)*', '', re.sub(r'^\s*::\s*(text|jsonb|json)\b', '', after))) or CMP_BEFORE.search(before):
        return None                                  # compared: the use is a boolean
    if NUMCAST.match(after):
        return None                                  # cast to a number or boolean
    enc = _enclosing_call(t, s)
    if enc:
        name, o, c = enc
        if name in SAFE_FUNCS or name in CUR_SAFE:
            return None
        if name in ('any', 'all'):
            if CMP_BEFORE.search(re.sub(r'(ANY|ALL)\s*$', '', t[:o], flags=re.I).rstrip()):
                return None
        if name in SRF:
            sub = _enclosing_call(t, o)
            sel = t[sub[1] + 1:sub[2]] if sub else t
            if re.match(r'\s*SELECT\s+(count|bool_or|bool_and|1\b)', sel, re.I) or (sub and re.search(r'\bEXISTS\s*$', t[:sub[1]], re.I)):
                return None
            return 'expanded by %s' % name
        if name == 'format':
            ex = _enclosing_call(t, o)
            if ex and ex[0] in EXECUTORS:
                a = re.search(r'([A-Za-z_][A-Za-z_0-9.]*)\s*$', t[:ex[1]])
                return _route(t, a.start(1) if a else ex[1], ex[2] + 1)   # a query argument: follow the executor's answer
        if name in SINKS:
            return ('->>/#>> of a field that is not a count, ' if extracted else '') + 'passed to %s' % name
        # any other call or a bare parenthesis: the value is carried into it; judge where that expression goes
        a = re.search(r'([A-Za-z_][A-Za-z_0-9.]*)\s*$', t[:o])
        start = a.start(1) if (a and name) else o
        if DEPTH[0] > 12:
            return 'passed to %s' % (name or 'an expression')
        DEPTH[0] += 1
        try:
            return _route(t, start, c + 1)
        finally:
            DEPTH[0] -= 1
    if re.search(r'\bPERFORM\s*$', before, re.I) and re.match(r'\s*;', after):
        return None                                  # PERFORM <expression>: the answer is discarded
    if extracted:
        return '->>/#>> of a field that is not a count'
    if re.match(r'\s*::\s*text', after, re.I):
        return 'cast to text'
    if re.match(r'\s*\|\|', after) or re.search(r'\|\|\s*$', before):
        return 'concatenated'
    return 'used whole'


KEYNAMES = {}
CUR_SAFE = set()
DEPTH = [0]
# calls that put a value into text or into a recorded result
# (JSON builders are not sinks: the value they build is followed to where it is used, like any other expression)
SINKS = {'rec', 'pass', 'set_config', 'concat', 'concat_ws', 'format', 'left', 'right', 'substr', 'substring', 'string_agg', 'quote_literal',
         'quote_nullable', 'quote_ident', 'encode', 'replace', 'lower', 'upper', 'btrim', 'trim', 'ltrim', 'rtrim', 'to_char'}


def shared_findings(sql, folder_name):
    """[(line, rule, text)]: R3 (an error's DETAIL, CONTEXT, HINT or MESSAGE_TEXT read) and R4 (a database-wide
    answer, or a variable holding it, reaching anything but a count, a length, a type, an md5 or a comparison)"""
    t = blank(sql)
    line = lambda i: t.count('\n', 0, i) + 1
    snip = lambda a, b: re.sub(r'\s+', ' ', sql[a:b]).strip()[:140]
    out = []
    # R3 reads string literals too (a statement run by EXECUTE or built by format); only comments are left out
    tc = blank_comments(sql)
    for m in re.finditer(r'\bGET\s+STACKED\s+DIAGNOSTICS\b[^;]*?\b(PG_EXCEPTION_DETAIL|PG_EXCEPTION_CONTEXT|PG_EXCEPTION_HINT|MESSAGE_TEXT)\b', tc, re.I):
        out.append((line(m.start()), 'R3 error detail read: ' + m.group(1).upper(), snip(m.start(), m.end())))
    names = DBWIDE.get(folder_name, [])
    if not names:
        return sorted(set(out))
    CUR_SAFE.clear()
    CUR_SAFE.update(SAFE_EXTRA.get(folder_name, set()))
    src = re.compile(r'(?<![A-Za-z_0-9.])(?:public\.)?(%s)\s*\(' % '|'.join(re.escape(n) for n in names), re.I)
    defn = re.compile(r'FUNCTION\s+(public\.|pg_temp\.)?(%s)\s*\([^$]*$' % '|'.join(re.escape(n.split('.')[-1]) for n in names), re.I | re.S)
    for b0, b1 in bodies(t):
        if (b0, b1) != (0, len(t)) and defn.search(re.sub(r'\$[A-Za-z_0-9]*\$$', '', t[max(0, b0 - 800):b0])):
            continue                                         # the body of a database-wide function or wrapper itself
        flat = _dollar_blank(t[b0:b1]) if (b0, b1) != (0, len(t)) else _dollar_blank(t)
        rawb = sql[b0:b1]
        tainted = set()                      # flow-sensitive, in text order (a loop's back edge is not followed)
        for s0, s1 in _statements(flat):
            st = flat[s0:s1]
            targets, rhs0 = _targets(st)
            in_exec = st.lstrip().upper().startswith('EXECUTE')
            hits = []
            for v in tainted:
                for mv in re.finditer(r'(?<![A-Za-z_0-9.$])%s(?![A-Za-z_0-9])' % re.escape(v), st):
                    if re.match(r'\s*:=', st[mv.end():]) or re.search(r'\b(INTO|FOR|FOREACH)\s+(STRICT\s+)?$', st[:mv.start()], re.I):
                        continue
                    hits.append((s0 + mv.start(), s0 + mv.end()))
            for ms in src.finditer(rawb[s0:s1]):
                p = s0 + ms.start()
                if not _source_ok(t, flat, rawb, b0, p, in_exec):
                    continue
                if flat[p] == ' ' and rawb[p] != ' ':      # inside a query literal: the executor call is the value
                    enc = _enclosing_call(flat, p)
                    while enc and enc[0] == 'format':
                        enc = _enclosing_call(flat, enc[1])
                    if not enc:
                        if in_exec and targets:
                            hits.append((s0, s1))           # EXECUTE '<query>' INTO target
                        continue
                    a = re.search(r'([A-Za-z_][A-Za-z_0-9.]*)\s*$', flat[:enc[1]])
                    hits.append(((a.start(1) if a else enc[1]), enc[2] + 1))
                else:
                    o = flat.find('(', p)
                    hits.append((p, close_paren(flat, o) + 1))
            hot = False
            for h0, h1 in hits:
                r = (_route_keys(flat, rawb, h0, h1) if (h0, h1) != (s0, s1) else 'run by EXECUTE')
                if r is None:
                    continue
                if targets and h0 >= s0 + (rhs0 or 0):
                    hot = True                              # carried into the target, checked where the target is used
                    continue
                if re.match(r'\s*PERFORM\s*$', flat[s0:h0], re.I) and re.match(r'\s*$', flat[h1:s1]):
                    continue                                # PERFORM <call>: the answer is discarded
                out.append((line(b0 + h0), 'R4 database-wide answer %s' % r, snip(b0 + h0, b0 + min(h1 + 30, s1))))
            for v in targets:
                (tainted.add if hot else tainted.discard)(v)
    return sorted(set(out))


def _targets(st):
    """(targets, offset of the right-hand side in st) of an assignment statement, or ([], None)"""
    ms = list(re.finditer(r'(?:^|\bTHEN|\bELSE|\bLOOP|\bBEGIN|>>)\s*([a-z_][a-z_0-9]*)\s*:=', st, re.I))
    if ms:
        return [ms[-1].group(1).lower()], ms[-1].end()
    mi = re.search(r'\bINTO\s+(STRICT\s+)?([a-z_][a-z_0-9]*(\s*,\s*[a-z_][a-z_0-9]*)*)', st, re.I)
    if mi and re.match(r'\s*(SELECT|EXECUTE|WITH)\b', st, re.I):
        return [x.strip().lower() for x in mi.group(2).split(',')], 0
    mf = re.search(r'\bFOR(EACH)?\s+([a-z_][a-z_0-9]*)\s+IN\b', st, re.I)
    if mf:
        return [mf.group(2).lower()], mf.end()
    return [], None


def _source_ok(t, flat, rawb, b0, p, in_execute):
    """is the name at p (body offset) a CALL whose answer is used, not a definition, grant or signature literal"""
    if re.search(r'\bFUNCTION\s+(IF\s+EXISTS\s+)?$', flat[:p][-40:], re.I):
        return False                                         # CREATE / ALTER / REVOKE / GRANT / COMMENT ON FUNCTION
    if flat[p] != ' ' or rawb[p] == ' ':
        return True                                          # code
    if t[b0 + p] != ' ':
        return False                                         # inside a nested dollar body: read as its own body
    # inside a single-quoted literal: a query text run by an executor (or by EXECUTE), not a signature or a schedule
    q = rawb.rfind("'", 0, p)
    if not re.search(r'\bSELECT\b', rawb[q:p], re.I):
        return False
    if in_execute:
        return True
    enc = _enclosing_call(flat, p)
    while enc and enc[0] == 'format':
        enc = _enclosing_call(flat, enc[1])
    return bool(enc) and enc[0] in EXECUTORS


def _route_keys(flat, raw, s, e):
    """_route with the key names of a JSON path chain read from the raw text (literals are blank in flat)"""
    keys, k = [], e
    while True:
        m = re.match(r"\s*(->>|->|#>>|#>)\s*('[^']*'|\d+)", flat[k:])
        if not m:
            break
        a = k + m.start(2)
        keys.append(raw[a:k + m.end(2)].strip("'").strip('{}').split(',')[-1].strip())
        k += m.end()
    KEYNAMES[(s, e)] = keys
    if 'counts' in keys:
        return None
    return _route(flat, s, e)


CASES = [  # (sql, expected rule prefixes)
    ("DO $x$ BEGIN NULL; EXCEPTION WHEN OTHERS THEN res := 'E ' || SQLSTATE; END $x$;", []),
    ("DO $x$ BEGIN NULL; EXCEPTION WHEN OTHERS THEN res := 'E ' || SQLERRM; END $x$;", ['R1']),
    ("DO $x$ BEGIN NULL; EXCEPTION WHEN OTHERS THEN IF SQLERRM <> 'undo' THEN res := SQLSTATE; END IF; END $x$;", []),
    ("DO $x$ BEGIN NULL; EXCEPTION WHEN OTHERS THEN IF SQLERRM NOT LIKE 'u%' THEN res := SQLSTATE; END IF; END $x$;", []),
    ("DO $x$ BEGIN RAISE NOTICE '%', left(SQLERRM, 10); END $x$;", ['R1']),
    ("SELECT 'SQLERRM in a literal';", []),
    ("-- SQLERRM in a comment\nSELECT 1;", []),
    ("CREATE FUNCTION pg_temp.c() RETURNS text LANGUAGE plpgsql AS $c$ DECLARE cl jsonb; BEGIN\n"
     "RETURN pg_temp.pass(true, jsonb_build_object('claim', left(cl::text, 200))::text); END $c$;", ['R2a']),
    ("CREATE FUNCTION pg_temp.c() RETURNS text LANGUAGE plpgsql AS $c$ DECLARE cl jsonb; BEGIN\n"
     "RETURN pg_temp.pass(true, jsonb_build_object('claim', cl)::text); END $c$;", ['R2c']),
    ("CREATE FUNCTION pg_temp.c() RETURNS text LANGUAGE plpgsql AS $c$ DECLARE cl jsonb; BEGIN\n"
     "RETURN pg_temp.pass(true, jsonb_build_object('type', jsonb_typeof(cl), 'ok', cl ->> 'ok')::text); END $c$;", []),
    ("CREATE FUNCTION pg_temp.c() RETURNS text LANGUAGE plpgsql AS $c$ BEGIN\n"
     "RETURN pg_temp.pass(true, public.some_answer()::text); END $c$;", ['R2b']),
    ("CREATE FUNCTION pg_temp.c() RETURNS text LANGUAGE plpgsql AS $c$ BEGIN\n"
     "RETURN pg_temp.pass(true, (1 = 1)::text); END $c$;", ['R2b']),
    ("CREATE FUNCTION pg_temp.c() RETURNS text LANGUAGE plpgsql AS $c$ DECLARE m record; BEGIN\n"
     "RETURN 'FAIL: ' || m::text; END $c$;", ['R2a']),
    ("CREATE FUNCTION pg_temp.c() RETURNS text LANGUAGE plpgsql AS $c$ DECLARE m record; BEGIN\n"
     "RETURN 'FAIL: ' || m.id::text; END $c$;", []),
    ("CREATE FUNCTION pg_temp.c() RETURNS text LANGUAGE plpgsql AS $c$ BEGIN\n"
     "RETURN 'FAIL: ' || count(*)::text; END $c$;", []),
    ("DO $x$ DECLARE r jsonb; BEGIN PERFORM pg_temp.rec('k', to_jsonb(r)); END $x$;", ['R2c']),
    ("DO $x$ DECLARE r jsonb; BEGIN PERFORM pg_temp.rec('k', to_jsonb(r ->> 'state')); END $x$;", []),
]


SHARED_CASES = [  # (name, sql, red?): read as folder backlog-4263-sync2-erase
    ('rec(k, var)',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM pg_temp.rec('k', c);\nEND $p$;", True),
    ('pass(..., var::text)',
     'CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN pg_temp.pass(true, c::text);\nEND $p$;', True),
    ('concatenation, no cast',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || c;\nEND $p$;", True),
    ('::text',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || c::text;\nEND $p$;", True),
    ('::jsonb::text',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || c::jsonb::text;\nEND $p$;", True),
    ('CAST(... AS text)',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || CAST(c AS text);\nEND $p$;", True),
    ('format',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN format('FAIL %s', c);\nEND $p$;", True),
    ('to_jsonb, then recorded',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM pg_temp.rec('k', to_jsonb(c));\nEND $p$;", True),
    ('left',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || left(c::text, 300);\nEND $p$;", True),
    ('a text variable assigned from it, then recorded',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  t := c::text;\n  PERFORM pg_temp.rec('k', to_jsonb(t));\nEND $p$;", True),
    ('->> of a field that is not a count',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || (c -> 'blobs' -> 0 ->> 'path');\nEND $p$;", True),
    ('#>> of a field that is not a count',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || (c #>> '{scrub_owners,0}');\nEND $p$;", True),
    ('RAISE NOTICE',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RAISE NOTICE '%', c;\nEND $p$;", True),
    ('RAISE EXCEPTION with left',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RAISE EXCEPTION 'x %', left(c::text, 100);\nEND $p$;", True),
    ("RETURN 'ERROR ...'",
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'ERROR ' || c::text;\nEND $p$;", True),
    ('a whole object built from it, recorded',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM pg_temp.rec('k', jsonb_build_object('claim', c));\nEND $p$;", True),
    ('the answer called inline',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM pg_temp.rec('k', public.cloud_blob_erase_claim(false)::text);\nEND $p$;", True),
    ('a query literal run by an executor, recorded',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM pg_temp.rec('k', pg_temp.svc('SELECT public.cloud_blob_erase_claim(true)::text'));\nEND $p$;", True),
    ('GET STACKED DIAGNOSTICS DETAIL',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM 1;\n  EXCEPTION WHEN OTHERS THEN GET STACKED DIAGNOSTICS t = PG_EXCEPTION_DETAIL; PERFORM pg_temp.rec('k', to_jsonb(t));\nEND $p$;", True),
    ('GET STACKED DIAGNOSTICS CONTEXT',
     'CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM 1;\n  EXCEPTION WHEN OTHERS THEN GET STACKED DIAGNOSTICS t = PG_EXCEPTION_CONTEXT;\nEND $p$;', True),
    ('GET STACKED DIAGNOSTICS HINT',
     'CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM 1;\n  EXCEPTION WHEN OTHERS THEN GET STACKED DIAGNOSTICS t = PG_EXCEPTION_HINT;\nEND $p$;', True),
    ('GET STACKED DIAGNOSTICS MESSAGE_TEXT',
     'CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM 1;\n  EXCEPTION WHEN OTHERS THEN GET STACKED DIAGNOSTICS t = MESSAGE_TEXT;\nEND $p$;', True),
    ('array lengths and membership',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || jsonb_build_object('blobs', jsonb_array_length(c -> 'blobs'), 'own', b = ANY (pg_temp.ids(c)))::text;\nEND $p$;", False),
    ("a count of the fixture's rows",
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  n := (SELECT count(*) FROM jsonb_array_elements(c -> 'blobs') e WHERE e ->> 'id' = b::text);\n  RETURN 'FAIL ' || n;\nEND $p$;", False),
    ('a field that is a count',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || (c -> 'counts' ->> 'blobs_listed');\nEND $p$;", False),
    ('a field cast to a number',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  IF (c ->> 'listing_capped')::int < 1 THEN RETURN 'FAIL'; END IF;\nEND $p$;", False),
    ('a state word',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || (c ->> 'state');\nEND $p$;", False),
    ('a comparison',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  IF c ->> 'run_id' = b::text THEN RETURN 'FAIL'; END IF;\nEND $p$;", False),
    ('the type',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || jsonb_typeof(c);\nEND $p$;", False),
    ('an md5',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  RETURN 'FAIL ' || md5(c::text);\nEND $p$;", False),
    ('PERFORM discards it',
     'CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM pg_temp.claim(true);\nEND $p$;', False),
    ('a reassigned variable is clean again',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  c := '{}'::jsonb;\n  RETURN 'FAIL ' || c::text;\nEND $p$;", False),
    ('an id used as an argument of the next call',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM pg_temp.finish((c ->> 'run_id')::uuid, ARRAY[b]);\nEND $p$;", False),
    ('an error recorded as SQLSTATE',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM 1;\n  EXCEPTION WHEN OTHERS THEN t := SQLSTATE; PERFORM pg_temp.rec('k', to_jsonb(t));\nEND $p$;", False),
    ('set_config of the answer, read back',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  PERFORM set_config('x.c', c::text, true);\n  RETURN 'FAIL ' || current_setting('x.c');\nEND $p$;", True),
    ('GET STACKED DIAGNOSTICS inside an EXECUTE string',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  EXECUTE 'DO $d$ DECLARE t text; BEGIN PERFORM 1/0; EXCEPTION WHEN OTHERS THEN GET STACKED DIAGNOSTICS t = PG_EXCEPTION_DETAIL; END $d$';\nEND $p$;", True),
    ('GET STACKED DIAGNOSTICS inside a format text',
     "CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  EXECUTE format('DO $d$ DECLARE t text; BEGIN NULL; EXCEPTION WHEN OTHERS THEN GET STACKED DIAGNOSTICS t = MESSAGE_TEXT; END $d$');\nEND $p$;", True),
    ('GET STACKED DIAGNOSTICS named in a comment only',
     'CREATE FUNCTION pg_temp.p() RETURNS text LANGUAGE plpgsql AS $p$ DECLARE c jsonb; t text; b uuid; n int; BEGIN\n  c := pg_temp.claim(false);\n  -- GET STACKED DIAGNOSTICS t = PG_EXCEPTION_DETAIL is never used\n  PERFORM 1;\nEND $p$;', False),
]


def selftest(green_ok=False):
    fails = 0
    for name, sql, red in SHARED_CASES:
        got = bool(shared_findings(sql, 'backlog-4263-sync2-erase'))
        want = red and not green_ok
        ok = got == want
        fails += 0 if ok else 1
        print(('ok   ' if ok else 'FAIL ') + 'shared case %s: want %s got %s' % (name, 'red' if want else 'green', 'red' if got else 'green'))
    for i, (sql, want) in enumerate(CASES):
        got = sorted({f[1][:3].strip() for f in findings(sql)})
        if green_ok and want:
            want = []  # the selftest's own control: a red case expected green must make the selftest fail
        ok = got == sorted(want)
        fails += 0 if ok else 1
        print(('ok   ' if ok else 'FAIL ') + f'case {i}: want {want} got {got}')
    print('result-detail selftest: OK' if fails == 0 else f'result-detail selftest: {fails} FAILED')
    return 1 if fails else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['selftest']:
        sys.exit(selftest(green_ok='--control-green-ok' in a))
    if a[:1] == ['all']:
        # the rule for every folder, as each folder's gen.py check runs it (R1/R2 where ENABLED; R3/R4 everywhere)
        bad = 0
        # a listed folder that does not exist would be read as empty and report 0 findings: refuse it
        missing = [f for f in SHARED if not os.path.isdir(os.path.join(TESTS, f))]
        if missing:
            print('listed folder(s) do not exist: ' + ', '.join(missing))
            sys.exit(1)
        for f in SHARED:
            ps = check(os.path.join(TESTS, f))
            for x in ps:
                print('%s: %s' % (f, x))
            bad += len(ps)
            print('%s: %d finding(s) (R1/R2 %s, R3/R4 on)' % (f, len(ps), 'on' if ENABLED.get(f) else 'off'))
        sys.exit(1 if bad else 0)
    if a[:1] == ['dry']:
        for f in a[1:]:
            here = os.path.join(TESTS, f)
            fs = folder_findings(here)
            print(f'{f}: {len(fs)} finding(s), enabled={ENABLED.get(f, False)}')
            for x in fs:
                print('  %s:%d %s' % x[:3])
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
