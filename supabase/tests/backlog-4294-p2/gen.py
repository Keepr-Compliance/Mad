#!/usr/bin/env python3
"""BACKLOG-4294 phase 2: writes and checks migration 20270108100000 (moving Keepr Cloud to another computer keeps the
messages), its apply file, rollback, read-only post-check and the rolled-back controls.

  migration.py   the texts of the migration, rollback and post-check
  harness.py     the hosted-test calls and the mutations
  model.py       the offline model: the functions' own SQL run by SQLite, plus a small port
  collide.py     finds a PL/pgSQL variable that is also a table alias or a bare column in the same body

  python3 -I gen.py                         write the files
  python3 -I gen.py check                   regenerate in memory; fail if a written file differs or a static rule is red
  python3 -I gen.py bodies                  every body md5
  python3 -I gen.py diff                    what changes in each replaced function
  python3 -I gen.py sends                   the call files in send order, with md5, size and lock class
  python3 -I gen.py footprint               the tables a call file writes
  python3 -I gen.py model                   the offline model: every mutation, and which named checks go red
  python3 -I gen.py judge <answers> [s0]    verdict on the saved answers (all calls, or s0 alone)
  python3 -I gen.py selftest [--control-green-ok]   planted answers, static plants, every mutation proven to apply and, where
                                                    the model can decide it, proven to turn its checks red
                                                    (--control-green-ok: the negative control, exits 1)
"""
import difflib
import json
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import collide as COLLIDE  # noqa: E402
import harness as H  # noqa: E402
import model as MODEL  # noqa: E402

M, H1 = H.M, H.H1
G97 = H._load('gen_4297_for_4294p2', os.path.join(HERE, '..', 'backlog-4297', 'gen.py'))   # pg_temp_problems, unwrap
V, REL, MARK = M.V, M.REL, H.MARK
README = f'{REL}/README.md'
SECTION = '## Locks and tables written'
# checks no mutation names, and why (README, "Checks without their own mutation")
UNMUTATED = {'T_applied', 'C_rerun_refused', 'C_rb_runs', 'C_job_ran', 'C_delete_copy'}


def all_files():
    return {**M.FILES, **H.harness_files()}


# ------------------------------------------------------------------------------------------------ static rules
TAGS = r'/\*((?:OWN|LIVE|CONF|STATE|ENT|FILE|FILES|ARG|KEY|ORDER|CAP|BOUND|EXISTS|SNIPPET|BODY:strip|BODY:squeeze_email|FLAG|PART):?[\w:]*)\*/'
COMPUTER = r'v_hide|v_active|v_inst\b|v_hidden|active_install_id|source_install_id|one_computer|_cloud_install_inactive'
# the only lines a reader may lose or gain
LOST_OK = COMPUTER + r"|/\*BODY:4275-f1\*/|'about', |/\*CONF:gm_deal\*/"
GAINED_OK = r"/\*BODY:4294-p2\*/|^  PERFORM 1 FROM public\.cloud_deals d$|'messages_hidden', false,|'about', |/\*CONF:gm_deal\*/\) v;$"


def frame_keys(body):
    return re.findall(r"'([a-z_]+)', ", body[body.index("jsonb_build_object(\n"):])


def balanced(body):
    t = re.sub(r"--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'", '', body, flags=re.S)
    return t.count('(') == t.count(')') and t.count('[') == t.count(']') and t.count("'") == 0


def body_problems(new):
    """new: fn -> statement. The readers differ from what they replace only in the computer conditions; the scrub touches no table"""
    bad = []
    for fn in (M.LIST, M.GET):
        old, now = M.prosrc(M.OLD[fn]), M.prosrc(new[fn])
        if sorted(re.findall(TAGS, old)) != sorted(re.findall(TAGS, now)):
            bad.append(f'{fn}: a marked condition was lost or added: {sorted(set(re.findall(TAGS, old)) ^ set(re.findall(TAGS, now)))}')
        for l in difflib.ndiff(old.split('\n'), now.split('\n')):
            if l[0] == '-' and not re.search(LOST_OK, l[2:]):
                bad.append(f'{fn}: loses a line that is not about the computer: {l[2:].strip()[:90]}')
            if l[0] == '+' and not re.search(GAINED_OK, l[2:]):
                bad.append(f'{fn}: gains a line: {l[2:].strip()[:90]}')
        if re.search(COMPUTER, now):
            bad.append(f'{fn}: still names a computer')
        if frame_keys(old) != frame_keys(now):
            bad.append(f'{fn}: the keys of the answer differ')
        if len(now) > len(old):
            bad.append(f'{fn}: longer than the body it replaces (the answer has a size limit)')
        # every read of a person's table is tied to the person in the same condition
        for m in re.finditer(r'FROM public\.(cloud_\w+) (\w)\b(.*?)(?=\bFROM public\.|\Z)', now, re.S):
            if f'{m.group(2)}.owner_user_id = v_uid' not in m.group(3):
                bad.append(f'{fn}: {m.group(1)} read without its owner')
    if now := M.prosrc(new[M.LIST]):
        if now.count("'messages_hidden', false,") != 1 or now.count('messages_hidden') != 1:
            bad.append('messages_hidden is not in the answer once, always false')
    s = re.sub(r'--[^\n]*', '', M.prosrc(new[M.SCRUB]))
    if re.search(r'\b(UPDATE|DELETE|INSERT|SELECT|PERFORM|FROM public|EXECUTE|LOCK|FOR SHARE)\b|public\.', re.sub(r'IS DISTINCT FROM', '', s)):
        bad.append('the erase step reads or writes something')
    if len(re.findall(r'\bRETURN\b', s)) != 1 or s.count(M.SCRUB_ANSWER) != 1:
        bad.append('the erase step has another answer')
    for fn in M.REPLACED:
        head = lambda t: t[:t.index(M.dollar(t))]
        if head(M.OLD[fn]) != head(new[fn]):
            bad.append(f'{fn}: signature, mode or settings differ from the function it replaces')
        if not balanced(M.prosrc(new[fn])):
            bad.append(f'{fn}: brackets or quotes do not balance')
    return bad


def handler_problems():
    """the deployed job treats not_applicable as done with this person: only 'scrubbed' with more true comes back"""
    t = M.rd('supabase/functions/cloud-blob-erase/handler.ts')
    line = 'if (live && res?.state === "scrubbed" && res?.more === true) next.push(owner);'
    return [] if t.count(line) == 1 and t.count('next.push(owner)') == 2 else ['the erase job no longer ends a person on not_applicable: re-read handler.ts']


def written_tables(files):
    out = set()
    for p, t in files.items():
        if '/harness-4294p2-' in p:
            t = re.sub(r'--[^\n]*', '', t)
            out |= {m.group(1) for m in re.finditer(r'(?:\bINSERT\s+INTO|(?<!DO )(?<!KEY )\bUPDATE|\bDELETE\s+FROM|\bLOCK\s+TABLE)\s+' + H1.TABLE, t)}
    return out


COLUMNS = COLLIDE.migration_columns(M.REPO)


def collision_problems(files):
    """no variable or parameter of a PL/pgSQL body is also a table alias or a bare column of a statement in that body"""
    return [f'{p}:{line}: {body}: the variable {name} is also {what}' for p, t in files.items()
            for line, body, name, what in COLLIDE.findings(t, {**COLUMNS, **COLLIDE.columns([t])})]


def mutation_problems(muts):
    """each mutation names checks of its call and a reason, and changes something its unit reports. The md5 of the statements a unit
    ran does not count as a change (it differs for any text, also for one without effect), except for the two mutations whose
    subject is the migration's or the rollback's own text"""
    bad, effect = [], lambda s, *own: {k: v for k, v in s.items() if not k.endswith('_statements') or k in own}
    for u, (call, extra, red, stay) in muts.items():
        here = H.check_names(H.CALLS[call][0])
        bad += [f'{u}: names a check its call does not make: {c}' for c in [*red, *stay] if c not in here]
        own = [{'mig': 'migration_statements', 'rb': 'rollback_statements'}[k] for k in extra] if isinstance(extra, dict) else []
        if effect(H.expected_state(extra), *own) == effect(H.expected_state(), *own):
            bad.append(f'{u}: changes nothing that a unit reports, so its answer could not prove that it applied')
        if not red and not stay or set(red) & set(stay) or not all(red.values()):
            bad.append(f'{u}: proves nothing, contradicts itself, or gives no reason for a red')
    return bad


def static_problems(files, readme=None):
    bad = handler_problems() + collision_problems(files)
    mig, rb, pc = files[M.MIG], files[f'{REL}/rollback-{V}.sql'], files[f'{REL}/postcheck-{V}.sql']
    readme = M.rd(README) if readme is None else readme
    try:
        new = {fn: next(s for s in M.statements(mig) if s.startswith(f'CREATE OR REPLACE FUNCTION public.{fn}(')) + '\n' for fn in M.REPLACED}
        bad += body_problems(new)
    except StopIteration:
        bad.append('migration: a function is missing')
    for fn in M.REPLACED:
        for what, text, want in (('migration', mig, M.NEW[fn]), ('rollback', rb, M.OLD[fn])):
            if text.count(want) != 1:
                bad.append(f'{what}: {fn} is not the generated statement, once')
            acl = [l for l in text.split('\n') if re.match(r'(REVOKE|GRANT) ', l) and f'FUNCTION public.{fn}(' in l]
            if len(acl) != 2 or not acl[0].endswith('FROM PUBLIC, anon, authenticated, service_role;') or not acl[1].endswith(f' TO {M.GRANTEE[fn]};'):
                bad.append(f'{what}: grants of {fn}: {acl}')
    top = [s for s in M.statements(mig)]
    kinds = [re.match(r'(CREATE OR REPLACE FUNCTION|DO|SET LOCAL lock_timeout|SET ROLE mcp_reader|RESET ROLE|(?:GRANT|REVOKE) \w+ ON (?:SCHEMA|FUNCTION)|\w+)', s).group(1) for s in top]
    if kinds != ['SET LOCAL lock_timeout', 'DO', 'GRANT CREATE ON SCHEMA', 'SET ROLE mcp_reader'] + ['CREATE OR REPLACE FUNCTION', 'REVOKE ALL ON FUNCTION', 'GRANT EXECUTE ON FUNCTION'] * 2 \
            + ['RESET ROLE', 'REVOKE CREATE ON SCHEMA', 'CREATE OR REPLACE FUNCTION', 'REVOKE ALL ON FUNCTION', 'GRANT EXECUTE ON FUNCTION', 'DO']:
        bad.append(f'migration: its statements are {kinds}')
    if M.RB_LIVE not in rb or M.PRE_SCRUBBED not in mig:
        bad.append('a refusal about erase runs is missing')
    if M.RB_LOCK not in rb or rb.index(M.RB_LOCK) > rb.index('DO $pre4294p2rb$'):
        bad.append('rollback: the erase runs are not locked before they are read')
    if any((H.JOB_PREFLIGHT in files[f'{REL}/{f}']) != (k == 'job') for k, f in H.CALLS.values()):
        bad.append('the job call does not check the claim and the row counts before its first claim')
    if 'cloud_blob_erase_claim(' in mig or 'scope_step_at' in mig or 'ALTER ' in mig or 'DROP ' in re.sub(r'--[^\n]*', '', mig):
        bad.append('migration: touches the claim, scope_step_at or a table, or drops something')
    act = MODEL.names_active(M.NEW)
    if act != M.NAMES_ACTIVE:
        bad.append(f'functions naming the active computer after the migration: {act}')
    # one version
    disk = [f for f in os.listdir(os.path.join(M.REPO, 'supabase', 'migrations')) if f.endswith(f'_{M.NAME}.sql')]
    if disk not in ([], [f'{V}_{M.NAME}.sql']):
        bad.append(f'version: the migrations folder holds {disk}')
    if set(re.findall(r"m\.version (?:>=|=|>|<=) '(\d+)'", mig + rb + pc)) != {V, M.PREV}:
        bad.append('version: a ledger check names another version')
    code = '\n'.join(l for l in pc.split('\n') if not l.startswith('--'))
    bare = re.sub(r"'(?:[^']|'')*'", "''", code)
    if bare.count(';') != 1 or not bare.startswith('SELECT ') or re.search(r'\b(INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|GRANT|REVOKE|DO|SET|INTO|LOCK)\b', bare):
        bad.append('post-check: not one read-only SELECT')
    # the calls
    committed = f"('mig', {H.arr(M.statements(M.MIGRATION), '$m$')})"
    for p, t in files.items():
        if '/harness-4294p2-' not in p:
            continue
        if any(t.count(f"SET LOCAL {k} = '{v}s';") < 1 for k, v in (('statement_timeout', 25), ('transaction_timeout', 30), ('lock_timeout', 3))) or H.GUARD not in t:
            bad.append(f'{p}: a time limit or the test-database guard is missing')
        own = H1.harness_own(t)
        if re.search(r'\bCOMMIT\b', re.sub(r'ON COMMIT DROP', '', own)) or not t.rstrip().endswith('$;') or 'ANSWER %' not in t:
            bad.append(f'{p}: a COMMIT, or it does not end in the answer RAISE')
        bad += G97.pg_temp_problems(p, t)
        if t.count(committed) != 1 or t.count('applied := pg_temp.run((SELECT') != t.count('CREATE FUNCTION pg_temp.u_'):
            bad.append(f'{p}: a unit does not apply the committed migration first')
        for m in re.finditer(r'\b(UPDATE|DELETE FROM)\s+' + H1.TABLE + r'([^;]*);', own):
            w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
            cond = w.group(1) if w else ''
            if not (re.fullmatch(r"\s*(id|mode = 'live')\s*", cond) or 'pg_temp.' in cond):
                bad.append(f'{p}: not keyed to a switch row or to rows of this call: {m.group(0)[:110]!r}')
    names = H.check_names()
    if any(len(set(x)) != len(x) for x in [re.findall(r"jsonb_build_object\('([A-Z]\w+)', pg_temp\.pass", b) for b in H.CHECK_BODY.values()]):
        bad.append('duplicate check names')
    bad += mutation_problems(H.mutations())
    bad += [f'no mutation turns {c} red' for c in names if c not in UNMUTATED and not any(c in x[2] for x in H.mutations().values())]
    bad += [f'README: {c} is not listed under the checks without a mutation' for c in UNMUTATED if f'`{c}`' not in readme]
    sec = readme.split(SECTION, 1)[1].split('\n## ', 1)[0] if SECTION in readme else ''
    bad += [f'README: the section "{SECTION}" does not name {t}' for t in sorted(written_tables(files)) if t.replace('public.', '') not in sec]
    return bad


# ------------------------------------------------------------------------------------------------ judge
def answers(text):
    text, out, bad = G97.unwrap(text), {}, []
    for m in re.finditer(MARK + r'\s+(?=\{)', text):
        try:
            a = json.JSONDecoder().raw_decode(text, m.end())[0]
        except ValueError as e:
            bad.append(f'unreadable answer: {e}')
            continue
        meta = a.get('meta', {})
        if meta.get('migration_md5') != M.MIG_MD5:
            bad.append(f"migration md5 {meta.get('migration_md5')} is not {M.MIG_MD5}")
        if meta.get('call') in out:
            bad.append(f"{meta.get('call')}: answered more than once")
        out[meta.get('call')] = a
    return out, bad


def state_diff(have, want):
    flat = lambda s: {**{k: v for k, v in s.items() if k != 'fns'}, **{f'{f}.{k}': v for f, x in (s.get('fns') or {}).items() for k, v in x.items()}}
    a, b = flat(have), flat(want)
    return ', '.join(f'{k} is {a.get(k)}, expected {b.get(k)}' for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k))[:400]


def judge(text, only=None):
    muts = H.mutations()
    calls, bad = answers(text)
    if any(re.search(r'\bHTTP 200\b', l) and MARK not in l for l in text.split('\n')):
        bad.append('HTTP 200 in the saved answers: a call COMMITTED. Stop and report')
    for call in [only] if only else list(H.CALLS):
        names, units = H.check_names(H.CALLS[call][0]), calls.get(call, {}).get('units')
        if not isinstance(units, dict):
            bad.append(f'{call}: no answer')
            continue
        for u in ['clean'] + H.group(call):
            got = units.get(u)
            if not isinstance(got, dict):
                bad.append(f'{call} {u}: {str(got)[:200]}')
            elif u == 'clean':
                bad += [f'{call} clean: {c} {str(got.get(c, "missing"))[:200]}' for c in names if got.get(c) != 'PASS']
            else:
                if got.get('T_applied') != 'PASS':
                    bad.append(f'{call} {u}: the variant did not apply ({str(got.get("T_applied"))[:120]})')
                for c, why in muts[u][2].items():
                    if got.get(c) in ('PASS', None):
                        bad.append(f'{call} {u}: {c} ' + ('stayed green (not a control)' if got.get(c) == 'PASS' else 'missing'))
                    elif why not in str(got[c]):
                        bad.append(f'{call} {u}: {c} went red for another reason than {why!r}: {str(got[c])[:200]}')
                bad += [f'{call} {u}: {c} must stay green: {str(got.get(c, "missing"))[:200]}' for c in muts[u][3] if got.get(c) != 'PASS']
            if isinstance(got, dict):
                want = H.expected_state('' if u == 'clean' else muts[u][1])
                have = got.get('_state')
                if have != want:
                    bad.append(f'{call} {u}: ' + ('says nothing about what was installed' if not isinstance(have, dict) else 'THE MUTATION DID NOT APPLY: the unit found what the clean unit finds' if have == H.expected_state()
                                                  else f'found something else installed than its texts say: {state_diff(have, want)}'))
                if H.CALLS[call][0] == 'reads':
                    want, have = MODEL.expected_cross('' if u == 'clean' else muts[u][1]), got.get('_cross')
                    if not isinstance(have, dict):
                        bad.append(f'{call} {u}: does not say what the readers gave for the other person (_cross)')
                    else:
                        bad += [f'{call} {u}: _cross.{k} is {json.dumps(have.get(k))[:120]}, expected {json.dumps(want.get(k))}' for k in sorted(set(want) | set(have)) if have.get(k) != want.get(k)]
    return bad


def static_plants():
    base = all_files()
    rk, s0 = f'{REL}/rollback-{V}.sql', f"{REL}/{H.CALLS['s0'][1]}"
    sub = lambda k, old, new: {**base, k: M.edit(base[k], old, new, 'plant')}
    drops = [(f"the migration loses {re.search(r'OWN:[a-z_]+', p).group(0)} alone", sub(M.MIG, p, ''), None, 'marked condition') for p in H.OWN_LIST + H.OWN_GET]
    live = "         AND x.removed_at IS NULL /*LIVE:lm_msg*/\n"
    return drops + [
        ('the migration loses LIVE:lm_msg alone', sub(M.MIG, live, ''), None, 'marked condition'),
        ('messages_hidden true', sub(M.MIG, "'messages_hidden', false,", "'messages_hidden', true,"), None, 'always false'),
        ('messages_hidden gone', sub(M.MIG, M.EDITS[M.LIST][-1][2], ''), None, 'keys of the answer'),
        ('a computer condition left in get_message', sub(M.MIG, "/*CONF:gm_deal*/) v;", "/*CONF:gm_deal*/\n AND d.source_install_id = '00000000-0000-0000-0000-000000000000') v;"), None, 'still names a computer'),
        ('the closing bracket lost with the last filter', sub(M.MIG, "/*CONF:gm_deal*/) v;", "/*CONF:gm_deal*/ v;"), None, 'do not balance'),
        ('the erase step writes', sub(M.MIG, M.SCRUB_ANSWER, "  UPDATE public.cloud_messages SET removed_at = now() WHERE false;\n" + M.SCRUB_ANSWER), None, 'reads or writes'),
        ('the erase step loses its caller check', sub(M.MIG, M.SCRUB_CALLER, ''), None, 'not the generated statement'),
        ('a reader granted to signed-in users', sub(M.MIG, 'integer, timestamptz, uuid, boolean) TO postgres;', 'integer, timestamptz, uuid, boolean) TO postgres, authenticated;'), None, 'grants of _mcp_r_list'),
        ('a table change', sub(M.MIG, 'RESET ROLE;\n', 'RESET ROLE;\nALTER TABLE public.cloud_deals ADD COLUMN x integer;\n'), None, 'its statements are'),
        ('the rollback forgets the erase step', sub(rk, M.OLD[M.SCRUB], ''), None, 'rollback: cloud_blob_erase_scrub'),
        ('the rollback without its live-run refusal', sub(rk, M.RB_LIVE, ''), None, 'refusal about erase runs'),
        ('the job call without its row counts', sub(f"{REL}/{H.CALLS['c3'][1]}", H.JOB_PREFLIGHT, ''), None, 'before its first claim'),
        ('a call with a COMMIT', sub(s0, H.GUARD, H.GUARD + 'COMMIT;\n'), None, 'COMMIT'),
        ('a call without the test-database guard', sub(s0, H.GUARD, ''), None, 'guard'),
        ('a pg_temp function called with too many arguments', {**base, s0: base[s0].replace("pg_temp.get_m('AG', 'MT')", "pg_temp.get_m('AG', 'MT', 1)", 1)}, None, 'pg_temp.get_m'),
        ('an update of other people\'s rows', sub(s0, "UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;", "UPDATE public.cloud_autosave_settings SET enabled = true WHERE enabled IS NULL;"), None, 'not keyed'),
        ('a README that leaves out a table', base, M.rd(README).replace('cloud_message_files', 'x'), 'does not name')]


def collision_plants():
    """(what, file, text before, text after, the variable the finding must name)"""
    s0, rb = f"{REL}/{H.CALLS['s0'][1]}", f'{REL}/rollback-{V}.sql'
    base = all_files()
    decl = 'DECLARE r jsonb; u text; k text;\nBEGIN\n  PERFORM pg_temp.fx_check('
    old = "(SELECT to_jsonb(count(*)) FROM public.cloud_blob_erase_runs x WHERE x.mode = 'live')"
    fixture = M.edit(base[s0], old, old.replace(' x WHERE x.', ' w WHERE w.'), 'plant')
    fixture = M.edit(fixture, decl, decl.replace('DECLARE', 'DECLARE w record;'), 'plant')
    pre = "DECLARE bad text[] := '{}'; meta jsonb := '{}'; f jsonb;\nBEGIN\n  IF NOT EXISTS ("
    undo = "DECLARE bad text[] := '{}'; meta jsonb := '{}'; f jsonb;\nBEGIN\n  IF EXISTS ("
    keep = "    INSERT INTO public.cloud_blob_erase_runs (mode, outcome, counts) VALUES (m, 'ok', c);\n"
    return [('a record variable named like the alias of the fixture (the fault a sibling kit met)', s0, fixture, 'w'),
            ('a variable of the pre-check named like its alias', M.MIG, M.edit(base[M.MIG], pre, pre.replace('f jsonb;', 'f jsonb; r record;'), 'plant'), 'r'),
            ('the same inside the migration a call stores as quoted statements', s0, M.edit(base[s0], pre, pre.replace('f jsonb;', 'f jsonb; r record;'), 'plant'), 'r'),
            ('a variable of the rollback named like its alias', rb, M.edit(base[rb], undo, undo.replace('f jsonb;', 'f jsonb; p record;'), 'plant'), 'p'),
            ('a parameter named like a column that is used bare', s0, M.edit(base[s0], keep, keep + "    PERFORM 1 FROM public.cloud_blob_erase_runs x WHERE outcome = 'ok';\n", 'plant')
             .replace('with_run(stmts text[], m text,', 'with_run(stmts text[], outcome text,', 1), 'outcome')]


def selftest(green_ok=False):
    muts, wrong = H.mutations(), 0
    names = {c: H.check_names(k) for c, (k, _) in H.CALLS.items()}

    def say(ok, what):
        nonlocal wrong
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what)
    good = {c: {'clean': {**{n: 'PASS' for n in names[c]}, '_state': H.expected_state()},
                **{u: {**{n: 'FAIL: x ' + muts[u][2][n] if n in muts[u][2] else 'PASS' for n in names[c]}, '_state': H.expected_state(muts[u][1])} for u in H.group(c)}} for c in H.CALLS}
    for c, units in good.items():
        if H.CALLS[c][0] == 'reads':
            for u, r in units.items():
                r['_cross'] = MODEL.expected_cross('' if u == 'clean' else muts[u][1])
    wrap = lambda calls, m=M.MIG_MD5: ''.join(json.dumps({'message': f'ERROR: P0001: {MARK} ' + json.dumps({'meta': {'call': c, 'migration_md5': m}, 'units': u})}) + '\nHTTP 400\n' for c, u in calls.items())
    c1, u1 = 'c1', H.group('c1')[0]
    but = lambda c, u, v: {**good, c: {**good[c], u: v}}
    for what, text, only, red in [
            ('a good answer', wrap(good), None, False), ('s0 alone, as s0', wrap({'s0': good['s0']}), 's0', False), ('s0 alone, as every call', wrap({'s0': good['s0']}), None, True),
            ('another migration md5', wrap(good, '0' * 32), None, True), ('a clean check red', wrap(but('c2', 'clean', {**good['c2']['clean'], 'C_owner_list': 'FAIL: x'})), None, True),
            ('a mutation that stays green', wrap(but(c1, u1, {**good[c1][u1], **{n: 'PASS' for n in names[c1]}})), None, not green_ok),
            ('a variant that did not apply', wrap(but(c1, u1, {**good[c1][u1], 'T_applied': 'FAIL: ERR'})), None, True), ('a unit errored', wrap(but(c1, u1, 'ERROR 42601 x')), None, True),
            ('a mutation that did not apply', wrap(but(c1, u1, {**good[c1][u1], '_state': H.expected_state()})), None, True),
            ('a unit that does not say what was installed', wrap(but(c1, u1, {k: v for k, v in good[c1][u1].items() if k != '_state'})), None, True),
            ('a clean unit that found another body', wrap(but(c1, 'clean', {**good[c1]['clean'], '_state': H.expected_state(muts[u1][1])})), None, True),
            ('a red for another reason', wrap(but(c1, u1, {**good[c1][u1], 'C_list_rows': 'FAIL: ERR 42501'})), None, True),
            ('a check that must stay green went red', wrap(but('c2', 'M_owner_list', {**good['c2']['M_owner_list'], 'C_owner_list': 'FAIL: x'})), None, True),
            ('a unit skipped', wrap(but(c1, u1, 'SKIPPED: the call had run 20 s')), None, True),
            ('a check missing', wrap(but(c1, 'clean', {**{n: 'PASS' for n in names[c1][1:]}, '_state': H.expected_state()})), None, True), ('HTTP 200', wrap(good) + 'HTTP 200\n', None, True), ('no answer', 'HTTP 400', None, True),
            ('the same call twice', wrap(good) + wrap({'s0': good['s0']}), None, True)]:
        say(bool(judge(text, only)) == red, f'judge: {what}')
    # what the readers gave for the other person: each plant is one changed field of a good answer, and _cross alone must catch it
    leak = 'list_reader_messages_of_the_other_person'
    for what, c, u, change in [
            ('a clean unit in which the other person\'s 2 messages came back', 'c2', 'clean', {leak: 2}),
            ('a clean unit in which the body came back', 's0', 'clean', {'get_reader_body_of_the_other_person': 'Body of MB1.'}),
            ('the readers\' role sees the other person\'s rows in a clean unit', 'c1', 'clean', {'other_persons_rows_the_reader_role_sees': MODEL.expected_cross()['other_persons_rows_that_exist']}),
            ('the other person has no rows, so nothing could have come back', 'c2', 'M_owner_list', {'other_persons_rows_that_exist': MODEL.expected_cross()['other_persons_rows_the_reader_role_sees']}),
            ('both barriers off and still nothing came back', 'c2', 'M_owner_list_both', {leak: {'not_found': True}}),
            ('no _cross at all', 'c4', 'clean', None)]:
        before = good[c][u]['_cross']
        r = {k: v for k, v in good[c][u].items() if k != '_cross'} | ({'_cross': {**before, **change}} if change else {})
        got = judge(wrap(but(c, u, r)))
        say(r.get('_cross') != before and len(got) == 1 and '_cross' in got[0], f'MUTATION APPLIED _cross: {what}: {json.dumps(change)[:90]} -> {got[:1]}'[:260])
    # a mutation without effect: the GRANT of the first sitting, run as postgres
    old = "GRANT EXECUTE ON FUNCTION public._mcp_r_get_message(uuid, integer, boolean) TO authenticated;\n"
    got = mutation_problems({**muts, 'M_reader_callable': ('c4', old, *muts['M_reader_callable'][2:])})
    say(not mutation_problems(muts) and len(got) == 1 and 'M_reader_callable: changes nothing' in got[0], f'MUTATION APPLIED rule: {old.strip()[:80]} (as postgres) -> {got[:1]}')
    one = [(c, u, n) for c in H.CALLS for u in H.group(c) for n in muts[u][2]]
    say(all(judge(wrap(but(c, u, {**good[c][u], n: 'PASS'}))) for c, u, n in one), f'judge: each named check alone staying green is caught ({len(one)} plants)')
    # every mutation applied: the first line it puts there, or the first line it takes away
    for u, (_, extra, _, _) in muts.items():
        if isinstance(extra, dict):
            (key, text), = extra.items()
            ref = M.MIGRATION if key == 'mig' else M.ROLLBACK
        else:
            fn = re.search(r'CREATE OR REPLACE FUNCTION public\.(\w+)', extra)
            text, ref = extra, (M.NEW.get(fn.group(1)) or M.last_statement(fn.group(1))[1]) if fn else ''
        d = [l for l in difflib.ndiff(ref.split('\n'), text.split('\n')) if l[0] in '+-' and l[2:].strip() and not re.search(r'SCHEMA public|SET ROLE|RESET ROLE|BODY:', l)]
        say(text != ref and bool(d), f'MUTATION APPLIED {u}: ' + (f'{d[0][0]} {d[0][2:].strip()[:100]}' if d else '(nothing)'))
    lines, bad = MODEL.report()
    print('\n'.join('model  ' + l for l in lines))
    say(not bad, 'model: clean green, every named check red under its mutation' + ''.join(f'\n    {b}' for b in bad))
    say(not static_problems(all_files()), 'static: the committed files are clean')
    clean = all_files()
    for what, path, text, name in collision_plants():
        d = [l for l in difflib.ndiff(clean[path].split('\n'), text.split('\n')) if l[0] == '+']
        got = collision_problems({**clean, path: text})
        say(bool(d) and bool(got) and all(f'the variable {name} is' in g for g in got), f'MUTATION APPLIED collision: {what}: + {d[0][2:].strip()[:90]} -> {got[:1]}')
    for what, files, readme, words in static_plants():
        got = static_problems(files, readme)
        say(any(words in g for g in got), f'static: {what}: {[g for g in got if words in g][:1] or got[:1]}'[:190])
    print(f'checks: {len(H.check_names())}; mutations: {len(muts)}; calls: {len(H.CALLS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


LOCKS = {'harness': 'rolled back; SHARE on cloud_blob_erase_runs (the rollback under test), row locks',
         'job': 'rolled back; NO table-level lock; row locks and deletes on EVERY owner\'s removed message, link and file rows (stops itself above 2,000 of a kind, or when anyone else has a stored file)',
         'apply': 'COMMITS; no table-level lock (pg_proc rows, pg_namespace row of public)', 'postcheck': 'read-only', 'rollback': 'COMMITS; SHARE on cloud_blob_erase_runs'}


def main(argv):
    for k, want in H.H1_PINS.items():
        if M.md5(getattr(H1, k)) != want:
            print(f'backlog-4276/harness_t1.py {k} changed: STOP, re-read and re-pin')
            return 1
    cmd = argv[1] if len(argv) > 1 else 'write'
    files = all_files()
    if cmd in ('write', 'check'):
        bad = []
        for p, t in files.items():
            fp = os.path.join(M.REPO, p)
            if cmd == 'write':
                with open(fp, 'w', encoding='utf-8') as f:
                    f.write(t)
                print(f'wrote {p} ({M.md5(t)})')
            elif not os.path.exists(fp) or open(fp, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen.py writes')
        bad += [f'{f} is not written by gen.py' for f in os.listdir(HERE) if f.endswith('.sql') and f'{REL}/{f}' not in files]
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'{len(files)} generated files match; static rules OK')
        return 1 if bad else 0
    if cmd == 'bodies':
        for fn in M.REPLACED:
            print(f'{fn:28} {M.OLD_MD5[fn]} -> {M.NEW_MD5[fn]}  owner {M.OWNER[fn]}, EXECUTE {M.GRANTEE[fn]}')
        print(f'migration file {M.MIG_MD5}; rollback {M.md5(M.ROLLBACK)}')
        return 0
    if cmd == 'diff':
        for fn in M.REPLACED:
            print(''.join(difflib.unified_diff(M.OLD[fn].splitlines(True), M.NEW[fn].splitlines(True), fn, fn, n=1)))
        return 0
    if cmd == 'sends':
        rows = [(f'{REL}/{f}', LOCKS['job' if k == 'job' else 'harness']) for k, f in H.CALLS.values()]
        rows += [(f'{REL}/{k}-{V}.sql', LOCKS[k]) for k in ('apply', 'postcheck', 'rollback')]
        for p, lock in rows:
            print(f'{M.md5(files[p])}  {len(files[p].encode()):7}  {p}  [{lock}]')
        return 0
    if cmd == 'footprint':
        print('\n'.join(sorted(written_tables(files))))
        return 0
    if cmd == 'model':
        lines, bad = MODEL.report()
        print('\n'.join(lines + bad))
        return 1 if bad else 0
    if cmd == 'judge' and len(argv) in (3, 4) and (len(argv) == 3 or argv[3] in H.CALLS):
        only = argv[3] if len(argv) == 4 else None
        text = open(argv[2], encoding='utf-8').read()
        for c, a in answers(text)[0].items():
            print(f"{c}: total_s {a['meta'].get('total_s')}; unit_ms {json.dumps(a['meta'].get('unit_ms'))}; live runs on record {a['meta'].get('live_runs')}, of which scrubbed rows {a['meta'].get('live_runs_that_scrubbed')}")
        bad = judge(text, only)
        print('\n'.join([f"{only or 'BACKLOG-4294 phase 2 controls'}: RED, {len(bad)} problem(s)"] + bad) if bad else 's0: structure OK' if only == 's0' else 'BACKLOG-4294 phase 2 controls: OK')
        return 1 if bad else 0
    if cmd == 'selftest':
        return selftest('--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
