"""BACKLOG-4292 card rehearsal: one rolled-back call for the hosted test database, never production. Imported by gen_4292.py,
which writes and checks harness-4292-card-rehearsal.sql and judges its answer. Sent once on 2026-12-25 and judged OK
(pm_comments row 4c77a7d7); gen_4292.py pins the bytes that were sent.

The call has the shape of harness-4275-card-rehearsal.sql and uses that file's helpers and judge (a private copy of the module
harness_4275card, with this card's marker and expectations). It runs the COMMITTED files; the only texts of its own are the
clearing of that database's decision rows, the DELETE of the later ledger rows, the named mutations and the counting."""
import importlib.util
import os
import re

_spec = importlib.util.spec_from_file_location('harness_4275card_for_4292', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'harness_4275card.py'))
H = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(H)
H.MARK = MARK = '4292CARD-ANSWER'
G = None
LATER = ['20261229100000', '20261229110000', '20261230100000', '20261230110000', '20261231100000', '20270101100000', '20270102100000']
CLEAR = """ALTER TABLE public.pm_decision_item_holds DISABLE TRIGGER USER;
ALTER TABLE public.pm_decision_comments DISABLE TRIGGER USER;
ALTER TABLE public.pm_decision_events DISABLE TRIGGER USER;
ALTER TABLE public.pm_decisions DISABLE TRIGGER USER;
DELETE FROM public.pm_decision_item_holds;
DELETE FROM public.pm_decision_comments;
DELETE FROM public.pm_decision_events;
DELETE FROM public.pm_decisions;"""


def bind(g):
    global G
    G = H.G = g
    H.expected = expected


def relaxed(text, owners=False, roles=False):
    """a read without the values that database cannot have: its ledger row count, its number of listed owners, its internal accounts"""
    text = re.sub(re.escape(G.LEDGER_ROWS) + r' = \d+\)', lambda m: G.LEDGER_ROWS + ' >= 0)', text, count=1)
    if owners:
        text = H.edit(text, G.OWNER_ROWS[1] + ')', G.OWNER_ROWS[1].replace(f'= {G.OWNERS}', '>= 1') + ')')
    if roles:
        text = H.edit(text, G.ROLE_COUNTS[1] + ')', G.ROLE_COUNTS[1].replace("= '2/2/1/2/0'", 'IS NOT NULL') + ')')
    return text


def mutations():
    json_fn = next(s for s in H.statements(G.rt(G.g76.mig_path(G.V2))) if s.startswith('CREATE FUNCTION public.pm_decision_json('))
    body = H.edit(json_fn, 'CREATE FUNCTION', 'CREATE OR REPLACE FUNCTION')
    i = body.index('$fn$') + 4
    return {'check': "ALTER TABLE public.pm_backlog_items ADD CONSTRAINT fx4292card_status_ck CHECK (status <> 'fx4292card') NOT VALID;",
            'table': 'CREATE TABLE public.pm_decisions (id uuid);',
            'body': body[:i] + '\n  -- fx4292card' + body[i:],
            'grant': 'GRANT EXECUTE ON FUNCTION public.pm_create_decision(uuid, text, text, jsonb, text, text) TO anon;',
            'trigger': 'ALTER TABLE public.pm_decisions ENABLE TRIGGER pm_decisions_guard;',
            'older': 'ALTER FUNCTION public.sync_item_number_seq() COST 99;',
            'ledger': f"UPDATE {G.LEDGER} SET name = name WHERE version = '{G.V2}';",
            'decision': ("INSERT INTO public.pm_decisions (item_id, title, options) SELECT i.id, 'fx4292card', '[{\"key\": \"a\", \"label\": \"A\"}, {\"key\": \"b\", \"label\": \"B\"}]'::jsonb\n"
                         "  FROM public.pm_backlog_items i WHERE i.deleted_at IS NULL ORDER BY i.item_number DESC LIMIT 1;")}


def steps():
    run, ask = (lambda k, t: ('run', k, t)), (lambda k, t: ('ask', k, t))
    inv = lambda k, a: ('sql', f"res := res || jsonb_build_object('{k}', pg_temp.inv_diff({a}, pg_temp.inventory()));")
    ok = lambda k, t: [run(k, t), ('stop', k)]
    apply_ = lambda p, n: [run(f'{p}_apply_d{i}', f'apply_d{i}') for i in range(1, n + 1)]
    rb = [x for i in (4, 3, 2, 1) for x in (ask(f'f_rbread_d{i}', f'rbread_d{i}'), run(f'f_rb_d{i}', f'rb_d{i}'))]
    card = [ask('e_preread', 'preread'), ask('e_preread_relaxed', 'preread_any')]
    for i in range(1, 5):
        card += [run(f'e_apply_d{i}', f'apply_d{i}'), ask(f'e_check_d{i}', f'check_d{i}'), ask(f'e_check_d{i}_relaxed', f'check_d{i}_any')]
    card += [ask('e_postread', 'postread'), ask('e_postread_relaxed', 'postread_any'), inv('e_functions_as_found', 'inv0'), *rb, ask('f_preread_again', 'preread_any'), inv('f_functions_as_before', 'inv1')]
    return [
        ('sql', 'inv0 := pg_temp.inventory();'),
        ('sub', 'rows', [run('a_rb_d4', 'rb_d4'), run('a_rb_d3_with_rows', 'rb_d3')]),
        ('stop', 'a_rb_d4'),
        *ok('b_clear', 'clear'),
        *[x for i in (4, 3, 2, 1) for x in ok(f'c_rb_d{i}', f'rb_d{i}')],
        ('sql', f"DELETE FROM {G.LEDGER} m WHERE m.version > '{G.PREV}';"), ('sql', 'GET DIAGNOSTICS n = ROW_COUNT;'),
        ('sql', f"res := res || jsonb_build_object('d_ledger', n || ' removed, ends at ' || (SELECT max(m.version) FROM {G.LEDGER} m));"),
        ('sql', f"meta := meta || jsonb_build_object('ledger_rows_before_the_card', (SELECT count(*) FROM {G.LEDGER} m));"),
        ('sql', 'inv1 := pg_temp.inventory();'),
        ('sub', 'card', card),
        ('sub', 'm_check', [run('m_check_set', 'm_check'), ask('m_check_preread', 'preread_any'), *apply_('m_check', 1)]),
        ('sub', 'm_table', [run('m_table_set', 'm_table'), ask('m_table_preread', 'preread_any'), *apply_('m_table', 1)]),
        ('sub', 'm_older', [*apply_('m_older', 1), run('m_older_set', 'm_older'), ask('m_older_check_d1', 'check_d1_any')]),
        ('sub', 'm_trigger', [*apply_('m_trigger', 1), run('m_trigger_set', 'm_trigger'), ask('m_trigger_check_d1', 'check_d1_any')]),
        ('sub', 'm_grant', [*apply_('m_grant', 2), run('m_grant_set', 'm_grant'), ask('m_grant_check_d2', 'check_d2_any')]),
        ('sub', 'm_body', [*apply_('m_body', 2), run('m_body_set', 'm_body'), ask('m_body_check_d2', 'check_d2_any'), run('m_body_apply_d3', 'apply_d3')]),
        ('sub', 'm_ledger', [*apply_('m_ledger', 4), run('m_ledger_set', 'm_ledger'), ask('m_ledger_postread', 'postread_any')]),
        ('sub', 'm_decision', [*apply_('m_decision', 4), run('m_decision_set', 'm_decision'), ask('m_decision_rbread_d4', 'rbread_d4'), run('m_decision_rb_d4', 'rb_d4'), run('m_decision_rb_d3', 'rb_d3')]),
    ]


def expected():
    """answer key -> the exact answer, or a pattern (compiled)"""
    ref = lambda label, *terms: f'ERR 22P02 invalid input syntax for type integer: "{label} REFUSED: ' + ' | '.join(sorted(terms))
    one = lambda label, text: re.compile(r'ERR 22P02 [^"]*"' + re.escape(f'{label} REFUSED: {text}') + r'[^|]*$')
    rows = lambda n: f'ledger has {n} rows'
    n0, same = G.ROWS_BEFORE, {'added': [], 'removed': [], 'changed': []}
    out = {'a_rb_d4': 'ok', 'a_rb_d3_with_rows': 'ERR P0001 rollback 20261222120000: {"rows hold revisions or caller ids"}', 'b_clear': 'ok', **{f'c_rb_d{i}': 'ok' for i in (4, 3, 2, 1)},
           'd_ledger': f'{len(LATER)} removed, ends at {G.PREV}', 'e_preread': ref('PREREAD 4292', rows(n0), G.ROLE_COUNTS[0]), 'e_preread_relaxed': 'ok'}
    for i in range(1, 5):
        out.update({f'e_apply_d{i}': 'ok', f'e_check_d{i}': ref(f'POSTCHECK 4292D{i}', rows(n0 + i), G.OWNER_ROWS[0]), f'e_check_d{i}_relaxed': 'ok', f'f_rbread_d{i}': 'ok', f'f_rb_d{i}': 'ok'})
    out.update({'e_postread': ref('POSTREAD 4292', rows(n0 + 4), G.OWNER_ROWS[0]), 'e_postread_relaxed': 'ok', 'e_functions_as_found': same, 'f_preread_again': 'ok', 'f_functions_as_before': same,
                'm_check_set': 'ok', 'm_check_preread': ref('PREREAD 4292', G.STATUS_CHECK[0]), 'm_check_apply_d1': re.compile(r'ERR P0001 4292 pre-check: CHECK fx4292card_status_ck on pm_backlog_items does not admit waiting_for_user'),
                'm_table_set': 'ok', 'm_table_preread': ref('PREREAD 4292', G.NO_REL[0]), 'm_table_apply_d1': 'ERR P0001 4292 pre-check: a pm_decision* table already exists',
                'm_older_apply_d1': 'ok', 'm_older_set': 'ok', 'm_older_check_d1': ref('POSTCHECK 4292D1', G.UNTOUCHED[0]),
                'm_trigger_apply_d1': 'ok', 'm_trigger_set': 'ok', 'm_trigger_check_d1': one('POSTCHECK 4292D1', 'trigger pm_decisions.pm_decisions_guard is pm_decisions_guard() O, expected pm_decisions_guard() A'),
                'm_grant_apply_d1': 'ok', 'm_grant_apply_d2': 'ok', 'm_grant_set': 'ok',
                'm_grant_check_d2': re.compile(r'ERR 22P02 [^"]*"POSTCHECK 4292D2 REFUSED: function pm_create_decision\([^|]* execute: anon,authenticated,service_role, expected [^|]* execute: authenticated,service_role$'),
                'm_body_apply_d1': 'ok', 'm_body_apply_d2': 'ok', 'm_body_set': 'ok', 'm_body_check_d2': one('POSTCHECK 4292D2', 'function pm_decision_json(uuid) is '),
                'm_body_apply_d3': re.compile(r'ERR P0001 4292 pre-check 20261222120000: \{"pm_decision_json\(uuid\) is [0-9a-f]{32}"\}$'),
                **{f'm_ledger_apply_d{i}': 'ok' for i in range(1, 5)}, 'm_ledger_set': 'ok', 'm_ledger_postread': ref('POSTREAD 4292', G.same_tx(G.V2)[0]),
                **{f'm_decision_apply_d{i}': 'ok' for i in range(1, 5)}, 'm_decision_set': 'ok', 'm_decision_rbread_d4': ref('ROLLBACK PREREAD 4292D4', G.NO_ROWS[0]), 'm_decision_rb_d4': 'ok',
                'm_decision_rb_d3': 'ERR P0001 rollback 20261222120000: {"rows hold revisions or caller ids"}'})
    return out


ORDER = """-- 1. In a subtransaction that is undone: the 130000 rollback runs, and the 120000 rollback refuses because that database holds decision rows.
-- 2. That database's decision, comment, event and hold rows are deleted, their guard triggers switched off first. Only here: the rows
--    are test rows, and production has none.
-- 3. The four 4292 rollbacks, newest first: 130000, 120000, 110000, 100000. No later version stands in their way: none of the seven
--    names a decision object, and no 4292 rollback looks at other items' versions. The seven stay.
-- 4. The seven later ledger rows are deleted: the ledger ends at 20261221115000, as production's will.
-- 5. In a subtransaction that is undone: pre-read; each apply followed by its post-check; post-read; every function of public equals
--    what the database had at the start; then each rollback after its read, and the pre-read again.
-- 6. Mutations, each undone: a status CHECK without waiting_for_user; a decision table that exists; an older tracker function written
--    after the first apply; a guard trigger no longer ALWAYS; a grant to anon; a body changed; a ledger row written again; a decision made.
"""


def text(reads):
    """the call; reads = the SQL files gen_4292.py makes (their text now, not the files on disk)"""
    store = {'clear': CLEAR, 'preread': reads[G.PREREAD], 'preread_any': relaxed(reads[G.PREREAD], roles=True), 'postread': reads[G.POSTREAD], 'postread_any': relaxed(reads[G.POSTREAD], owners=True)}
    for i, v in enumerate(G.VERSIONS, 1):
        store.update({f'apply_d{i}': G.rt(G.APPLY[v]), f'rb_d{i}': G.rt(G.ROLLBACK[v]), f'check_d{i}': reads[G.POSTCHECK[v]], f'check_d{i}_any': relaxed(reads[G.POSTCHECK[v]], owners=True), f'rbread_d{i}': reads[G.RB_PREREAD[v]]})
    store.update({f'm_{k}': t for k, t in mutations().items()})
    files = ',\n'.join(f"  ('{k}', '{G.md5(t)}', {H.arr(t)})" for k, t in store.items())
    known = ', '.join(f"'{x}'" for x in [G.PREV, *G.VERSIONS, *LATER])
    out = ['DO $card$', "DECLARE res jsonb := '{}'; tm jsonb := '{}'; meta jsonb; a text; n bigint; inv0 jsonb; inv1 jsonb; t0 timestamptz; t1 timestamptz;", 'BEGIN',
           "  meta := jsonb_build_object('files', (SELECT jsonb_object_agg(t.k, t.m) FROM pg_temp.t_sql t), 'server_version_num', current_setting('server_version_num'),",
           "    'transaction_timeout', coalesce(current_setting('transaction_timeout', true), 'not on this server'));",
           f"  IF (SELECT array_agg(m.version::text ORDER BY m.version::text) FROM {G.LEDGER} m WHERE m.version >= '{G.PREV}') IS DISTINCT FROM ARRAY[{known}] THEN",
           f"    RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta || jsonb_build_object('refused', 'the ledger is not the one this call was written for',",
           f"      'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) FROM {G.LEDGER} m WHERE m.version >= '{G.PREV}')), 'steps', res)::text;", '  END IF;',
           '  t1 := clock_timestamp();', *H.emit(steps(), '  '),
           "  meta := meta || jsonb_build_object('ms', tm, 'total_ms', pg_temp.ms(now()), 'locks_held_ms_at_most', pg_temp.ms(t1));",
           f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'steps', res)::text;", 'END', '$card$;']
    return (f"-- {G.REHEARSAL.rsplit('/', 1)[1]}  (generated by {G.REL}/gen_4292.py; do not hand-edit)\n"
            "-- BACKLOG-4292 card rehearsal. HOSTED TEST DATABASE ONLY, never production; never a list entry. One request, one transaction.\n"
            "-- Ends in RAISE: nothing persists. HTTP 200 as the answer means it COMMITTED: stop and report.\n" + ORDER +
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: gen_4292.py judge <saved answer>\n"
            "-- Expected red in it, on purpose: the reads as committed refuse on the values that database cannot have (its ledger row count, its\n"
            "-- internal accounts, its number of listed owners) and on nothing else; each is asked again without them and must answer ok.\n"
            "-- Not shown here: those values, the closing cumulative post-check, production's timing. Sequence numbers used are not given back.\n"
            "-- Locks: from step 1 or 2 until the end of the call ACCESS EXCLUSIVE on pm_backlog_items and the five decision tables of that\n"
            "-- database: its tracker pages wait. No lock on auth.users, on storage or on any customer table.\n"
            "SET LOCAL statement_timeout = '25s';\nSET LOCAL lock_timeout = '3s';\nSET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "DO $cap$\nBEGIN\n  IF current_setting('server_version_num')::integer >= 170000 THEN\n    PERFORM set_config('transaction_timeout', '30s', true);\n  END IF;\nEND\n$cap$;\n"
            "CREATE TEMP TABLE t_sql (k text PRIMARY KEY, m text, v text[]) ON COMMIT DROP;\n" + H.HELPERS + "INSERT INTO pg_temp.t_sql (k, m, v) VALUES\n" + files + ';\n' + '\n'.join(out) + '\n')


judge = lambda saved: H.judge(saved)


# ------------------------------------------------------------------------------------------------ selftest
def static_problems(t):
    bad = []
    own = re.sub(r'\$s\$.*?\$s\$', "''", t, flags=re.S)
    code = re.sub(r'--[^\n]*', '', own)
    if not t.endswith(f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'steps', res)::text;\nEND\n$card$;\n"):
        bad.append('does not end in the unconditional answer RAISE')
    if re.search(r'\bCOMMIT\b', code.replace('ON COMMIT DROP', '')) or re.search(r'pg_sleep|net\.http|dblink', t):
        bad.append('COMMIT, a sleep or an outside call')
    if H.statements(t)[-1][:9] != 'DO $card$' or t.index("SET LOCAL lock_timeout = '3s';") > t.index('CREATE FUNCTION'):
        bad.append('the main block is not last, or the limits are not first')
    if [re.findall(p, t) for p in (r"SET LOCAL statement_timeout = '(\w+)'", r"'transaction_timeout', '(\w+)'")] != [['25s'], ['30s']] or set(re.findall(r"now\(\) > interval '(\d+) seconds'", t)) != {'20'}:
        bad.append('the time limits are not 25 s, 30 s and 20 s')
    if re.findall(r'\b(?:INSERT INTO|UPDATE|DELETE FROM)\s+([\w.]+)', code) != ['pg_temp.t_sql', G.LEDGER]:
        bad.append('writes of its own beside the ledger rows')
    for p in (*G.ROLLBACK.values(), *G.APPLY.values()):
        if t.count(H.arr(G.rt(p))) != 1:
            bad.append(f'{p} is not in it once, statement for statement')
    main = t[t.index("RAISE EXCEPTION 'undo-rows'"):]
    order = [main.index(x) for x in ("run('clear')", "run('rb_d4')", "run('rb_d3')", "run('rb_d2')", "run('rb_d1')", f'DELETE FROM {G.LEDGER}', "ask('preread')", "run('apply_d1')", "ask('check_d1')", "run('apply_d2')", "run('m_check')")]
    if order != sorted(order):
        bad.append('the steps are not in their order')
    keys = [i[1] for i in H.flat(steps())]
    named = {m for m in re.findall(r"res := res \|\| jsonb_build_object\('(\w+)'", t[t.index('DO $card$'):]) if not m.startswith(('error_', 'skipped_'))}
    if named != set(expected()) or len(set(keys)) != len(keys):
        bad.append(f'answers and expectations differ: {sorted(named ^ set(expected()))}')
    stored, used = set(re.findall(r"^  \('(\w+)', '[0-9a-f]{32}', ARRAY\[", t, re.M)), {i[2] for i in H.flat(steps())}
    if used != stored:
        bad.append(f'stored and used texts differ: {sorted(used ^ stored)}')
    return bad


def planted():
    ex = {'m_check_apply_d1': "ERR P0001 4292 pre-check: CHECK fx4292card_status_ck on pm_backlog_items does not admit waiting_for_user: CHECK ((status <> 'fx4292card'::text)) NOT VALID",
          'm_trigger_check_d1': 'ERR 22P02 invalid input syntax for type integer: "POSTCHECK 4292D1 REFUSED: trigger pm_decisions.pm_decisions_guard is pm_decisions_guard() O, expected pm_decisions_guard() A',
          'm_grant_check_d2': 'ERR 22P02 invalid input syntax for type integer: "POSTCHECK 4292D2 REFUSED: function pm_create_decision(uuid,text,text,jsonb,text,text) is x execute: anon,authenticated,service_role, expected x execute: authenticated,service_role',
          'm_body_check_d2': 'ERR 22P02 invalid input syntax for type integer: "POSTCHECK 4292D2 REFUSED: function pm_decision_json(uuid) is x, expected y',
          'm_body_apply_d3': 'ERR P0001 4292 pre-check 20261222120000: {"pm_decision_json(uuid) is ' + 'a' * 32 + '"}'}
    made = dict(re.findall(r"^  \('(\w+)', '([0-9a-f]{32})', ARRAY\[", G.rt(G.REHEARSAL), re.M))
    return {'meta': {'files': made}, 'steps': {k: ex.get(k, w) for k, w in expected().items()}}


def selftest():
    import json
    t, good, wrong = G.rt(G.REHEARSAL), planted(), 0
    wrap = lambda a: json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {MARK} {json.dumps(a)}\nCONTEXT:  PL/pgSQL function inline_code_block'}) + '\n'

    def say(name, ok, note=''):
        nonlocal wrong
        wrong += not ok
        print('ok   ' if ok else 'WRONG', 'rehearsal:', name, note)
    say('static rules on the written file', not static_problems(t), ' | '.join(static_problems(t))[:400])
    for name, bad_t in (('the answer RAISE made a NOTICE', t[:t.rindex('RAISE EXCEPTION')] + t[t.rindex('RAISE EXCEPTION'):].replace('RAISE EXCEPTION', 'RAISE NOTICE')),
                        ('a COMMIT at the end', t + 'COMMIT;\n'), ('a write of its own', t.replace('  inv1 := pg_temp.inventory();', '  DELETE FROM public.users;\n  inv1 := pg_temp.inventory();')),
                        ('a longer statement limit', t.replace("statement_timeout = '25s'", "statement_timeout = '45s'")),
                        ('one byte of a stored rollback changed', t.replace('DROP FUNCTION public.pm_reopen_decision(uuid);', 'DROP FUNCTION public.pm_reopen_decision( uuid);'))):
        assert bad_t != t, name
        say(f'{name} is refused', bool(static_problems(bad_t)))
    say('a good answer, as the sender saves it', not judge(wrap(good)), ' | '.join(judge(wrap(good)))[:400])
    say('no answer', bool(judge('HTTP 200\n[]')))
    say('an unknown ledger', bool(judge(wrap({'meta': {**good['meta'], 'refused': 'x', 'ledger': []}, 'steps': {}}))))
    say('a stopped call', bool(judge(wrap({'meta': {**good['meta'], 'stopped_at': 'c_rb_d3'}, 'steps': {'c_rb_d3': 'ERR 55P03 x'}}))))
    say('another version of the call', bool(judge(wrap({'meta': {'files': {}}, 'steps': good['steps']}))))
    say('a skipped mutation', bool(judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], 'skipped_m_body': True}}))))
    missed = [k for k, w in good['steps'].items() if not judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], k: 'ERR XX000 other' if w == 'ok' else 'ok'}}))]
    gone = [k for k in good['steps'] if not judge(wrap({'meta': good['meta'], 'steps': {x: y for x, y in good['steps'].items() if x != k}}))]
    say(f'each of the {len(good["steps"])} answers turned over, and left out, is caught', not missed and not gone, f'{missed} {gone}' if missed or gone else '')
    return wrong
