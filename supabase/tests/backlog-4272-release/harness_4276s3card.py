"""BACKLOG-4276 sitting 3 card rehearsal: one rolled-back call for the hosted test database, never production. Imported by
gen_4276s3.py, which writes and checks harness-4276s3-card-rehearsal.sql and judges its answer.

The call holds many top-level statements sent as one request (one implicit transaction); its last statement is a DO block that
ends in an unconditional RAISE EXCEPTION '4276S3CARD-ANSWER <json>': nothing persists. It runs the COMMITTED files (rollbacks,
applies, reads, post-checks); the only texts of its own are the named mutations and the counting. The statement reader and the
temporary helper functions are harness_4275card.py's.
"""
import json
import re

from harness_4275card import HELPERS, arr, edit, statements

G = None
MARK = '4276S3CARD-ANSWER'
# the later versions, newest first, by their own committed rollback files; BACKLOG-4275 and BACKLOG-4292 stay
BLOCKING = [('20270102100000', 'supabase/tests/backlog-4293-p2b/rollback-20270102100000.sql'),
            ('20270101100000', 'supabase/tests/backlog-4297/rollback-20270101100000.sql'),
            ('20261231100000', 'supabase/tests/backlog-4295/rollback-20261231100000.sql'),
            ('20261230110000', 'supabase/tests/backlog-4293/rollback-20261230110000.sql'),
            ('20261230100000', 'supabase/tests/backlog-4293/rollback-20261230100000.sql')]
SKIP_AFTER_S = 20
GRANTS_LINE = 'table submission_checklist_items grants service_role: want , got '


def bind(g):
    global G
    G = g


def any_rows(read, n):
    """a read of the card without its ledger row count: that database has other old rows than production"""
    return edit(read, f"{G.LEDGER_ROWS} = {n})", f"{G.LEDGER_ROWS} >= 0)")


def old_function():
    return next(s for s in statements(G.rt(G.ROLLBACK[G.V30])) if s.startswith('CREATE OR REPLACE FUNCTION public.broker_report_submissions_rows_multi('))


def mutations():
    return {
        'body': edit(old_function(), 'least(greatest(coalesce(p_limit, 50), 1), 200)', 'least(greatest(coalesce(p_limit, 50), 1), 201)'),
        'grant': f'GRANT EXECUTE ON FUNCTION {G.ROWS_SIG} TO anon;',
        'old': old_function(),
        'ledger': f"UPDATE {G.LEDGER} SET name = name WHERE version = '{G.V30}';",
        'notice': ("SET LOCAL session_replication_role = replica;\nUPDATE public.mcp_settings SET notice_version = 3 WHERE id;\n"
                   "SET LOCAL session_replication_role = origin;"),
        'job': "SELECT cron.alter_job(j.jobid, active := false) FROM cron.job j WHERE j.jobname = 'mcp-message-reads-prune';",
        'select': 'REVOKE SELECT ON public.transaction_submissions FROM authenticated;'}


def gone():
    """what the five rollbacks remove and change, read from their files: function signatures without the schema"""
    drop = {re.sub(r'\s', '', s) for _, p in BLOCKING for s in re.findall(r'^DROP FUNCTION public\.(\w+\([^)]*\));', G.rt(p), re.M)}
    p2 = G.rt(dict(BLOCKING)['20261230110000'])
    back = {re.sub(r'\s', '', s) for s in re.findall(r"at this migration''s body', \(SELECT md5\(p\.prosrc\) FROM pg_catalog\.pg_proc p WHERE p\.oid = pg_catalog\.to_regprocedure\('public\.([^']+)'\)", p2)} - drop
    assert len(drop) == 18 and len(back) == 5, (sorted(drop), sorted(back))
    return sorted(drop), sorted(back)


def steps():
    """[(kind, ...)]: ('run'|'ask', answer key, stored text); ('sub', name, [steps]) is undone; ('stop', key) ends the call
    unless that answer is ok; ('sql', plpgsql line)"""
    inv = lambda k, a: ('sql', f"res := res || jsonb_build_object('{k}', pg_temp.inv_diff({a}, pg_temp.inventory()));")
    must = lambda kind, k, t: [(kind, k, t), ('stop', k)]
    return [
        ('sql', 'inv0 := pg_temp.inventory();'),
        # 1. the later versions, newest first
        *[x for v, _ in BLOCKING for x in must('run', f'a_rb_{v}', f'rb_{v}')],
        # 2. this card's two, each after its read
        *must('ask', 'b_rbread_q27', 'rbread_q27'), *must('run', 'b_rb_q27', 'rb_q27'), *must('ask', 'b_rbread_q30', 'rbread_q30'), *must('run', 'b_rb_q30', 'rb_q30'),
        ('sql', f"res := res || jsonb_build_object('b_ledger_end', (SELECT max(m.version) FROM {G.LEDGER} m));"),
        ('sql', f"meta := meta || jsonb_build_object('ledger_rows_before_the_card', (SELECT count(*) FROM {G.LEDGER} m));"),
        ('sql', 'inv1 := pg_temp.inventory();'),
        # 3. the card in its order, then its rollbacks
        ('sub', 'card', [('ask', 'c_preread', 'preread'), ('ask', 'c_preread_any_rows', 'preread_any'), ('run', 'c_apply_q30', 'apply_q30'), ('ask', 'c_check_q30', 'check'),
                         ('ask', 'c_check_q30_any_rows', 'check_any'), ('run', 'c_apply_q27', 'apply_q27'), ('ask', 'c_kit_q27', 'kit_q27'), ('ask', 'c_postread', 'postread'),
                         ('ask', 'c_postread_any_rows', 'postread_any'), ('ask', 'c_final', 'final'), inv('c_functions_as_found', 'inv0'),
                         ('ask', 'd_rbread_q27', 'rbread_q27'), ('run', 'd_rb_q27', 'rb_q27'), ('ask', 'd_rbread_q30', 'rbread_q30'), ('run', 'd_rb_q30', 'rb_q30'),
                         ('ask', 'd_preread_again', 'preread_any'), inv('d_functions_as_before', 'inv1')]),
        # 4. mutations, each undone
        ('sub', 'm_body', [('run', 'm_body_set', 'm_body'), ('ask', 'm_body_preread', 'preread_any'), ('run', 'm_body_apply_q30', 'apply_q30')]),
        ('sub', 'm_grant', [('run', 'm_grant_apply_q30', 'apply_q30'), ('run', 'm_grant_set', 'm_grant'), ('ask', 'm_grant_check_q30', 'check_any')]),
        ('sub', 'm_old', [('run', 'm_old_apply_q30', 'apply_q30'), ('run', 'm_old_set', 'm_old'), ('ask', 'm_old_check_q30', 'check_any')]),
        ('sub', 'm_ledger', [('run', 'm_ledger_apply_q30', 'apply_q30'), ('run', 'm_ledger_apply_q27', 'apply_q27'), ('run', 'm_ledger_set', 'm_ledger'), ('ask', 'm_ledger_postread', 'postread_any')]),
        ('sub', 'm_live', [('run', 'm_live_notice_set', 'm_notice'), ('ask', 'm_live_notice_preread', 'preread_any'), ('run', 'm_live_job_set', 'm_job'), ('ask', 'm_live_job_preread', 'preread_any')]),
        ('sub', 'm_select', [('run', 'm_select_set', 'm_select'), ('ask', 'm_select_preread', 'preread_any'), ('run', 'm_select_apply_q30', 'apply_q30'), ('ask', 'm_select_check_q30', 'check_any')]),
    ]


def expected():
    """answer key -> the exact answer, or a pattern (compiled)"""
    ref = lambda label, *terms: f'ERR 22P02 invalid input syntax for type integer: "{label} REFUSED: ' + ' | '.join(sorted(terms))
    rows = lambda n: f'ledger has {n} rows'
    n, tx = G.ROWS_BEFORE, G.same_tx(G.V30)[0]
    live = [k for k, _ in G.live_terms()]
    job = next(k for k in live if k.startswith('cron job mcp-message-reads-prune:'))
    drop, back = gone()
    out = {f'a_rb_{v}': 'ok' for v, _ in BLOCKING}
    out.update({'b_rbread_q27': 'ok', 'b_rb_q27': 'ok', 'b_rbread_q30': 'ok', 'b_rb_q30': 'ok', 'b_ledger_end': G.PREV,
                'c_preread': ref('PREREAD 4276S3', rows(n)), 'c_preread_any_rows': 'ok', 'c_apply_q30': 'ok', 'c_check_q30': ref('POSTCHECK Q30', rows(n + 1)), 'c_check_q30_any_rows': 'ok',
                'c_apply_q27': 'ok', 'c_kit_q27': 'ok', 'c_postread': ref('POSTREAD 4276S3', rows(n + 2)), 'c_postread_any_rows': 'ok',
                'c_final': re.compile(r'^ok( / ' + re.escape(GRANTS_LINE) + r'[A-Z,]+)?$'),
                'c_functions_as_found': {'added': [], 'removed': drop, 'changed': back},
                'd_rbread_q27': 'ok', 'd_rb_q27': 'ok', 'd_rbread_q30': 'ok', 'd_rb_q30': 'ok', 'd_preread_again': 'ok', 'd_functions_as_before': {'added': [], 'removed': [], 'changed': []},
                'm_body_set': 'ok', 'm_body_preread': ref('PREREAD 4276S3', 'rows body'), 'm_body_apply_q30': f'ERR P0001 MIGRATION {G.V30} REFUSED, nothing changed: {{"rows body"}}',
                'm_grant_apply_q30': 'ok', 'm_grant_set': 'ok', 'm_grant_check_q30': ref('POSTCHECK Q30', tx, 'rows execute anon'),
                'm_old_apply_q30': 'ok', 'm_old_set': 'ok', 'm_old_check_q30': ref('POSTCHECK Q30', tx, 'rows body'),
                'm_ledger_apply_q30': 'ok', 'm_ledger_apply_q27': 'ok', 'm_ledger_set': 'ok', 'm_ledger_postread': ref('POSTREAD 4276S3', tx),
                'm_live_notice_set': 'ok', 'm_live_notice_preread': ref('PREREAD 4276S3', live[0]), 'm_live_job_set': 'ok', 'm_live_job_preread': ref('PREREAD 4276S3', live[0], job),
                'm_select_set': 'ok', 'm_select_preread': ref('PREREAD 4276S3', G.can_select('authenticated')[0], G.can_select('mcp_reader')[0]),
                'm_select_apply_q30': 'ok', 'm_select_check_q30': 'ok'})
    return out


def emit(items, pad):
    out = []
    for it in items:
        if it[0] in ('run', 'ask'):
            out += [f'{pad}t0 := clock_timestamp();', f"{pad}a := pg_temp.{it[0]}('{it[2]}');", f"{pad}res := res || jsonb_build_object('{it[1]}', a);",
                    f"{pad}tm := tm || jsonb_build_object('{it[1]}', pg_temp.ms(t0));"]
        elif it[0] == 'sql':
            out.append(pad + it[1])
        elif it[0] == 'stop':
            out.append(f"{pad}IF res ->> '{it[1]}' IS DISTINCT FROM 'ok' THEN\n{pad}  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta || jsonb_build_object('stopped_at', '{it[1]}', 'ms', tm), 'steps', res)::text;\n{pad}END IF;")
        else:
            out += [f"{pad}IF clock_timestamp() - now() > interval '{SKIP_AFTER_S} seconds' THEN", f"{pad}  res := res || jsonb_build_object('skipped_{it[1]}', true);", f'{pad}ELSE', f'{pad}  BEGIN',
                    *emit(it[2], pad + '    '), f"{pad}    RAISE EXCEPTION 'undo-{it[1]}';", f'{pad}  EXCEPTION WHEN OTHERS THEN',
                    f"{pad}    IF SQLERRM <> 'undo-{it[1]}' THEN res := res || jsonb_build_object('error_{it[1]}', SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;", f'{pad}  END;', f'{pad}END IF;']
    return out


ORDER = """-- 1. The later versions, by their own committed rollback files, newest first: 20270102100000, 20270101100000, 20261231100000,
--    20261230110000, 20261230100000.
-- 2. This card's rollbacks, each after its read: 20261229110000, 20261229100000. The ledger ends at 20261222130000, as production's
--    does before the card.
-- 3. In a subtransaction that is undone: the seven entries in their order, the last cumulative post-check included; every function
--    of public equals what the database had at the start, less what step 1 removed or put back; then each rollback after its read,
--    the pre-read again, and every function equals what step 2 left.
-- 4. Mutations, each undone: the pinned body changed; a grant to anon; the old body back after the apply; a ledger row written
--    again; the approval page and a cron job changed; the read of transaction_submissions taken from authenticated.
"""


def store(reads):
    n = G.ROWS_BEFORE
    pre, chk, post = reads[G.PREREAD], reads[G.CHECK30], reads[G.POSTREAD]
    out = {f'rb_{v}': G.rt(p) for v, p in BLOCKING}
    out.update({'rb_q30': G.rt(G.ROLLBACK[G.V30]), 'rb_q27': G.rt(G.ROLLBACK[G.V27]), 'apply_q30': G.rt(G.APPLY[G.V30]), 'apply_q27': G.rt(G.APPLY[G.V27]),
                'rbread_q30': reads[G.RB_PREREAD[G.V30]], 'rbread_q27': reads[G.RB_PREREAD[G.V27]], 'kit_q27': G.rt(G.KIT27), 'final': G.rt(G.FINAL),
                'preread': pre, 'check': chk, 'postread': post, 'preread_any': any_rows(pre, n), 'check_any': any_rows(chk, n + 1), 'postread_any': any_rows(post, n + 2),
                **{f'm_{k}': t for k, t in mutations().items()}})
    return out


def text(reads):
    """the call; reads = the SQL files gen_4276s3.py makes (their text now, not the files on disk)"""
    files = ',\n'.join(f"  ('{k}', '{G.md5(t)}', {arr(t)})" for k, t in store(reads).items())
    known = ', '.join(f"'{x}'" for x in ['20261220200000', *G.NEEDED, *G.VERSIONS, *(v for v, _ in reversed(BLOCKING))])
    tail = f"FROM {G.LEDGER} m WHERE m.version >= '20261220200000'"
    out = ['DO $card$', "DECLARE res jsonb := '{}'; tm jsonb := '{}'; meta jsonb; a text; inv0 jsonb; inv1 jsonb; t0 timestamptz; t1 timestamptz;", 'BEGIN',
           "  meta := jsonb_build_object('files', (SELECT jsonb_object_agg(t.k, t.m) FROM pg_temp.t_sql t), 'server_version_num', current_setting('server_version_num'),",
           "    'transaction_timeout', coalesce(current_setting('transaction_timeout', true), 'not on this server'));",
           f"  IF (SELECT array_agg(m.version::text ORDER BY m.version::text) {tail}) IS DISTINCT FROM ARRAY[{known}] THEN",
           f"    RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta || jsonb_build_object('refused', 'the ledger is not the one this call was written for',",
           f"      'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) {tail})), 'steps', res)::text;", '  END IF;',
           '  t1 := clock_timestamp();', *emit(steps(), '  '),
           "  meta := meta || jsonb_build_object('ms', tm, 'total_ms', pg_temp.ms(now()), 'locks_held_ms_at_most', pg_temp.ms(t1));",
           f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'steps', res)::text;", 'END', '$card$;']
    return (f"-- {G.REHEARSAL.rsplit('/', 1)[1]}  (generated by {G.REL}/gen_4276s3.py; do not hand-edit)\n"
            "-- BACKLOG-4276 sitting 3 card rehearsal. HOSTED TEST DATABASE ONLY, never production; never a list entry. One request, one\n"
            "-- transaction. Ends in RAISE: nothing persists. HTTP 200 as the answer means it COMMITTED: stop and report.\n" + ORDER +
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: gen_4276s3.py judge <saved answer>\n"
            "-- Expected red in it, on purpose: the pre-read, the 20261229100000 check and the post-read as committed refuse on their ledger\n"
            "-- row count only (this database has other old rows than production); each is asked again without that term and must answer ok.\n"
            "-- Not shown here: the row counts, production's timing, the settings as they are on production.\n"
            "-- Locks: from step 1 until the end of the call ACCESS EXCLUSIVE on organizations, auth.users, transaction_submissions,\n"
            "-- submission_attempts and the tables of 20270101100000 and 20261230100000: every sign-in on that database waits.\n"
            "SET LOCAL statement_timeout = '25s';\nSET LOCAL lock_timeout = '3s';\nSET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "DO $cap$\nBEGIN\n  IF current_setting('server_version_num')::integer >= 170000 THEN\n    PERFORM set_config('transaction_timeout', '30s', true);\n  END IF;\nEND\n$cap$;\n"
            + "CREATE TEMP TABLE t_sql (k text PRIMARY KEY, m text, v text[]) ON COMMIT DROP;\n" + HELPERS + "INSERT INTO pg_temp.t_sql (k, m, v) VALUES\n" + files + ';\n' + '\n'.join(out) + '\n')


# ------------------------------------------------------------------------------------------------ the judge
def answer_of(saved):
    """the answer object; a saved line that is the sender's JSON object is read as its message only"""
    texts = []
    for l in saved.replace('\r\n', '\n').split('\n'):
        try:
            b = json.loads(l)
        except ValueError:
            b = None
        texts.append(b['message'] if isinstance(b, dict) and isinstance(b.get('message'), str) else l)
    t = '\n'.join(texts)
    m = re.search(MARK + r'\s+(?=\{)', t)
    return json.JSONDecoder().raw_decode(t, m.end())[0] if m else None


def made_files():
    return dict(re.findall(r"^  \('(\w+)', '([0-9a-f]{32})', ARRAY\[", G.rt(G.REHEARSAL), re.M))


def judge(saved):
    try:
        a = answer_of(saved)
    except ValueError as e:
        return [f'unreadable answer: {e}']
    if a is None:
        return [f'no {MARK} in the file' + (': HTTP 200 means it COMMITTED, stop and report' if 'HTTP 200' in saved else '')]
    meta, got, bad = a.get('meta', {}), a.get('steps', {}), []
    if meta.get('files') != made_files():
        bad.append('the answer is of another version of the call')
    for k in ('refused', 'stopped_at'):
        if k in meta:
            return bad + [f'{k}: {meta[k]} {meta.get("ledger", "")} {str(got.get(meta[k], ""))[:300]}'.rstrip()]
    want = expected()
    for k, w in want.items():
        if k not in got:
            bad.append(f'{k}: no answer')
            continue
        g = got[k]
        if isinstance(g, dict):
            g = {x: sorted(re.sub(r'^public\.', '', s) for s in y) for x, y in g.items()}
        if not (w.search(str(g)) if isinstance(w, re.Pattern) else g == w):
            bad.append(f'{k}: {str(g)[:300]}')
    return bad + [f'{k}: {got[k]} (not expected in the answer)' for k in got if k not in want]


# ------------------------------------------------------------------------------------------------ selftest
def flat(items):
    return [x for i in items for x in (flat(i[2]) if i[0] == 'sub' else [i] if i[0] in ('run', 'ask') else [])]


def static_problems(t):
    bad = []
    code = re.sub(r'--[^\n]*', '', re.sub(r'\$s\$.*?\$s\$', "''", t, flags=re.S))
    if not t.endswith(f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'steps', res)::text;\nEND\n$card$;\n"):
        bad.append('does not end in the unconditional answer RAISE')
    if re.search(r'\bCOMMIT\b', code.replace('ON COMMIT DROP', '')) or re.search(r'pg_sleep|net\.http|dblink', t):
        bad.append('COMMIT, a sleep or an outside call')
    if statements(t)[-1][:9] != 'DO $card$' or t.index("SET LOCAL lock_timeout = '3s';") > t.index('CREATE FUNCTION'):
        bad.append('the main block is not last, or the limits are not first')
    for limit in ("SET LOCAL statement_timeout = '25s';", "set_config('transaction_timeout', '30s', true)", f"> interval '{SKIP_AFTER_S} seconds'"):
        if limit not in t:
            bad.append(f'the limit is not there: {limit}')
    w = re.findall(r'\b(?:INSERT INTO|UPDATE|DELETE FROM)\s+([\w.]+)', code)
    if w != ['pg_temp.t_sql']:
        bad.append(f'writes of its own: {w}')
    for v, p in [*BLOCKING, *G.ROLLBACK.items(), *G.APPLY.items(), ('kit', G.KIT27), ('final', G.FINAL), *((p, p) for p in (*G.MADE, *G.RB_PREREAD.values()))]:
        if t.count(arr(G.rt(p))) != 1:
            bad.append(f'{p} is not in it once, statement for statement')
    main = t[t.index('DO $card$'):]
    calls = re.findall(r"pg_temp\.(?:run|ask)\('(\w+)'\);", main)
    first = [f'rb_{v}' for v, _ in BLOCKING] + ['rbread_q27', 'rb_q27', 'rbread_q30', 'rb_q30', 'preread', 'preread_any', 'apply_q30', 'check', 'check_any', 'apply_q27', 'kit_q27', 'postread', 'postread_any',
                                                'final', 'rbread_q27', 'rb_q27', 'rbread_q30', 'rb_q30', 'preread_any']
    if calls[:len(first)] != first or [v for v, _ in BLOCKING] != sorted((v for v, _ in BLOCKING), reverse=True):
        bad.append('the steps are not in the ruled order')
    keys = [i[1] for i in flat(steps())]
    named = {m for m in re.findall(r"res := res \|\| jsonb_build_object\('(\w+)'", main) if not m.startswith(('error_', 'skipped_'))}
    if named != set(expected()) or len(set(keys)) != len(keys):
        bad.append(f'answers and expectations differ: {sorted(named ^ set(expected()))}')
    if {i[2] for i in flat(steps())} != set(made_files() if t == G.rt(G.REHEARSAL) else re.findall(r"^  \('(\w+)', '[0-9a-f]{32}', ARRAY\[", t, re.M)):
        bad.append('stored and used texts differ')
    return bad


def planted():
    ok = f"ok / {GRANTS_LINE}DELETE,INSERT"
    return {'meta': {'files': made_files()}, 'steps': {k: ok if k == 'c_final' else w for k, w in expected().items()}}


def selftest():
    t = G.rt(G.REHEARSAL)
    good = planted()
    wrap = lambda a: json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {MARK} {json.dumps(a)}\nCONTEXT:  PL/pgSQL function inline_code_block line 9 at RAISE\n'}) + '\nkt-sql: HTTP 400\n'
    wrong = 0

    def say(name, ok, note=''):
        nonlocal wrong
        wrong += not ok
        print('ok   ' if ok else 'WRONG', 'rehearsal:', name, note)
    say('static rules on the written file', not static_problems(t), ' | '.join(static_problems(t))[:300])
    k = t.rindex('RAISE EXCEPTION')
    for name, bad_t in (('the answer RAISE made a NOTICE', t[:k] + 'RAISE NOTICE' + t[k + 15:]), ('a COMMIT at the end', t + 'COMMIT;\n'),
                        ('a write of its own', t.replace('  inv1 := pg_temp.inventory();', '  DELETE FROM public.users;\n  inv1 := pg_temp.inventory();')),
                        ('two later rollbacks swapped', t.replace("run('rb_20270102100000')", '@').replace("run('rb_20270101100000')", "run('rb_20270102100000')").replace('@', "run('rb_20270101100000')")),
                        ('one byte of a stored rollback changed', t.replace('DROP FUNCTION public.web_get_deal(text, text);', 'DROP FUNCTION public.web_get_deal(text,text);')),
                        ('a longer statement_timeout', t.replace("SET LOCAL statement_timeout = '25s';", "SET LOCAL statement_timeout = '60s';")),
                        ('the last cumulative post-check left out', t.replace("a := pg_temp.ask('final');", "a := 'ok';"))):
        assert bad_t != t, name
        say(f'{name} is refused', bool(static_problems(bad_t)))
    say('a good answer, as saved', not judge(wrap(good)), ' | '.join(judge(wrap(good)))[:300])
    say('a good answer, plain', not judge(f'ERROR:  P0001: {MARK} {json.dumps(good)}'))
    say('the final with nothing reported', not judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], 'c_final': 'ok'}})))
    say('the final with another reported line', bool(judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], 'c_final': 'ok / table x grants anon: want , got SELECT'}}))))
    say('no answer', bool(judge('HTTP 200\n[]')))
    say('an answer cut short', bool(judge(wrap(good)[:-200])))
    say('an unknown ledger', bool(judge(wrap({'meta': {**good['meta'], 'refused': 'x', 'ledger': []}, 'steps': {}}))))
    say('a stopped call', bool(judge(wrap({'meta': {**good['meta'], 'stopped_at': 'a_rb_20261230110000'}, 'steps': {'a_rb_20261230110000': 'ERR 55P03 x'}}))))
    say('another version of the call', bool(judge(wrap({'meta': {'files': {}}, 'steps': good['steps']}))))
    say('a skipped mutation', bool(judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], 'skipped_m_body': True}}))))
    missed = [k for k, w in good['steps'].items() if not judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], k: 'ERR XX000 other' if str(w).startswith('ok') else 'ok'}}))]
    lost = [k for k in good['steps'] if not judge(wrap({'meta': good['meta'], 'steps': {x: y for x, y in good['steps'].items() if x != k}}))]
    say(f'each of the {len(good["steps"])} answers turned over, and left out, is caught', not missed and not lost, f'{missed} {lost}' if missed or lost else '')
    return wrong
