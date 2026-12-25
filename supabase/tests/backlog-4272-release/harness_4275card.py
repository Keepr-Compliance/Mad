"""BACKLOG-4275 card rehearsal: one rolled-back call for the hosted test database, never production. Imported by gen_4275.py,
which writes and checks harness-4275-card-rehearsal.sql and judges its answer. WRITTEN, NOT SENT.

The call holds many top-level statements sent as one request (one implicit transaction); its last statement is a DO block that
ends in an unconditional RAISE EXCEPTION '4275CARD-ANSWER <json>': nothing persists. It runs the COMMITTED files (rollbacks, applies,
reads, post-checks); the only texts of its own are the named mutations, the DELETE of the later ledger rows and the counting.
"""
import json
import re

G = None
MARK = '4275CARD-ANSWER'
LATER = ['20261222100000', '20261222110000', '20261222120000', '20261222130000', '20261229100000', '20261229110000', '20261230100000', '20261230110000',
         '20261231100000', '20270101100000', '20270102100000']
# what stands in the way of the 4275 rollbacks once the guard is in: the web wrappers' version, and the two later ones its rollback refuses on
BLOCKING = [('20270102100000', 'supabase/tests/backlog-4293-p2b/rollback-20270102100000.sql'),
            ('20270101100000', 'supabase/tests/backlog-4297/rollback-20270101100000.sql'),
            ('20261231100000', 'supabase/tests/backlog-4295/rollback-20261231100000.sql')]
GONE = ['ai_connections_allowed(uuid)', 'get_org_ai_connections(uuid)', 'group_review_scope_for(uuid,uuid)', 'set_org_ai_connections(uuid,boolean)', 'web_get_deal(text,text)',
        'web_get_message(text,integer)', 'web_list_deal_messages(text,text,text,integer,text)', 'web_list_deals(text,text,integer,text)']
SKIP_AFTER_S = 20


def bind(g):
    global G
    G = g


def statements(sql):
    """the top-level statements of an SQL text; quotes, dollar quotes and comments are read, comments before a statement dropped"""
    out, i, start, n = [], 0, None, len(sql)
    while i < n:
        if start is None:
            if sql[i].isspace():
                i += 1
                continue
            if sql.startswith('--', i):
                i = sql.index('\n', i) + 1
                continue
            start = i
        c = sql[i]
        if sql.startswith('--', i):
            i = sql.index('\n', i)
        elif sql.startswith('/*', i):
            i = sql.index('*/', i) + 2
        elif c in '\'"':
            i = sql.index(c, i + 1) + 1            # a doubled quote reads as two adjacent strings
        elif c == '$' and re.match(r'\$\w*\$', sql[i:]):
            tag = re.match(r'\$\w*\$', sql[i:]).group(0)
            i = sql.index(tag, i + len(tag)) + len(tag)
        elif c == ';':
            out.append(sql[start:i + 1])
            start, i = None, i + 1
        else:
            i += 1
    assert start is None, 'text after the last statement'
    return out


def arr(sql):
    st = statements(sql)
    assert st and all('$s$' not in s for s in st)
    return 'ARRAY[' + ', '.join(f'$s${s}$s$' for s in st) + ']::text[]'


def edit(text, old, new):
    assert text.count(old) == 1, (text.count(old), old[:80])
    return text.replace(old, new)


def any_rows(read, n):
    """a read of the card without its ledger row count: that database has other old rows than production"""
    return edit(read, f"{G.LEDGER_ROWS} = {n})", f"{G.LEDGER_ROWS} >= 0)")


def unguarded():
    t = G.rt(G.ROLLBACK[G.V1])
    a = t.index('  IF EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace')
    return t[:a] + t[t.index('  END IF;\n', a) + 10:]


def mutations():
    rb3 = G.rt(G.ROLLBACK[G.V3])
    confirm = next(s for s in statements(rb3) if s.startswith('CREATE OR REPLACE FUNCTION public.cloud_confirm_blob('))
    policy = next(s for s in statements(rb3) if s.startswith('CREATE POLICY'))
    return {
        'body': edit(confirm, '/*CONFIRM:fence*/', '/*CONFIRM:other*/'),
        'row': ("SET LOCAL session_replication_role = replica;\n"
                "INSERT INTO public.cloud_message_files (owner_user_id, cloud_message_id, local_attachment_id, filename, content_hash, removed_at)\n"
                "VALUES (gen_random_uuid(), gen_random_uuid(), 'fx4275card', 'fx.pdf', repeat('0', 64), now());\nSET LOCAL session_replication_role = origin;"),
        'policy': f'DROP POLICY "{G.POLICY}" ON storage.objects;\n' + edit(policy, 'b.uploaded_at IS NULL', 'true'),
        'grant': 'GRANT EXECUTE ON FUNCTION public._mcp_files_open(uuid) TO anon;',
        'ledger': f"UPDATE {G.LEDGER} SET name = name WHERE version = '{G.V2}';"}


HELPERS = r"""CREATE FUNCTION pg_temp.st(n text) RETURNS text[] LANGUAGE sql STABLE AS $h$ SELECT t.v FROM pg_temp.t_sql t WHERE t.k = n $h$;
CREATE FUNCTION pg_temp.ms(a timestamptz) RETURNS numeric LANGUAGE sql VOLATILE AS $h$ SELECT round((extract(epoch FROM (clock_timestamp() - a)) * 1000)::numeric, 1) $h$;
-- a stored file, statement by statement in one subtransaction: 'ok' or the error; an error undoes all of it
CREATE FUNCTION pg_temp.run(n text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE s text; a text[] := pg_temp.st(n);
BEGIN
  IF a IS NULL THEN RETURN 'ERR no such text ' || n; END IF;
  BEGIN
    FOREACH s IN ARRAY a LOOP EXECUTE s; END LOOP;
    RETURN 'ok';
  EXCEPTION WHEN OTHERS THEN
    RETURN 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 900);
  END;
END $h$;
-- a stored read: its answer, or its refusal without the reported values
CREATE FUNCTION pg_temp.ask(n text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE r record; j jsonb; a text[] := pg_temp.st(n);
BEGIN
  IF a IS NULL OR cardinality(a) <> 1 THEN RETURN 'ERR not one statement: ' || n; END IF;
  BEGIN
    EXECUTE a[1] INTO r;
    j := to_jsonb(r);
    RETURN coalesce(j ->> 'answer', j ->> 'postcheck', 'ERR no answer column') || CASE WHEN coalesce(j ->> 'report_only', '') <> '' THEN ' / ' || left(j ->> 'report_only', 300) ELSE '' END;
  EXCEPTION WHEN OTHERS THEN
    RETURN 'ERR ' || SQLSTATE || ' ' || left(split_part(split_part(SQLERRM, ' || VALUES: ', 1), ' || REPORT ONLY: ', 1), 900);
  END;
END $h$;
-- every function of public: signature -> body md5 and the rest of its catalogue facts
CREATE FUNCTION pg_temp.inventory() RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_object_agg(p.oid::regprocedure::text, md5(concat_ws('|', md5(p.prosrc), pg_catalog.pg_get_userbyid(p.proowner), p.prosecdef, p.provolatile::text, p.proconfig::text,
           (SELECT string_agg(x::text, ',' ORDER BY x::text COLLATE "C") FROM unnest(p.proacl) x), pg_catalog.pg_get_function_result(p.oid))))
    FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.prokind = 'f'
$h$;
-- from inventory a to inventory b: signatures added, removed, changed
CREATE FUNCTION pg_temp.inv_diff(a jsonb, b jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $h$
  SELECT jsonb_build_object('added', (SELECT coalesce(jsonb_agg(k ORDER BY k COLLATE "C"), '[]') FROM jsonb_object_keys(b) k WHERE NOT a ? k),
    'removed', (SELECT coalesce(jsonb_agg(k ORDER BY k COLLATE "C"), '[]') FROM jsonb_object_keys(a) k WHERE NOT b ? k),
    'changed', (SELECT coalesce(jsonb_agg(e.key ORDER BY e.key COLLATE "C"), '[]') FROM jsonb_each(a) e WHERE b ? e.key AND b -> e.key <> e.value))
$h$;
"""


def steps():
    """[(kind, ...)]: ('run'|'ask', answer key, stored text, what it shows); ('sub', name, [steps]) is undone; ('stop', key) ends the call
    unless that answer is ok; ('sql', plpgsql line)"""
    v1, v2, v3 = G.VERSIONS
    inv = lambda k, a: ('sql', f"res := res || jsonb_build_object('{k}', pg_temp.inv_diff({a}, pg_temp.inventory()));")
    apply3 = lambda p: [('run', f'{p}_apply_f1', 'apply_f1'), ('run', f'{p}_apply_f2', 'apply_f2'), ('run', f'{p}_apply_f3', 'apply_f3')]
    return [
        ('sql', 'inv0 := pg_temp.inventory();'),
        # 1. the guarded rollback refuses while the web wrappers exist (undone)
        ('sub', 'guard', [('run', 'a_guarded_as_found', 'rb_f1'), ('run', 'a_rb_f3', 'rb_f3'), ('run', 'a_rb_f2', 'rb_f2'), ('run', 'a_guarded', 'rb_f1'),
                          ('run', 'a_unguarded', 'rb_f1_unguarded'),
                          ('sql', "res := res || jsonb_build_object('a_wrapper_left_broken', pg_catalog.to_regprocedure('public.web_get_message(text,integer)') IS NOT NULL"
                                  " AND pg_catalog.to_regprocedure('public._mcp_r_get_message(uuid,integer,boolean)') IS NULL);")]),
        ('stop', 'a_rb_f3'),
        # 2. the later versions in the way, by their own committed rollback files, newest first
        *[x for v, _ in BLOCKING for x in (('run', f'b_rb_{v}', f'rb_{v}'), ('stop', f'b_rb_{v}'))],
        # 3. the three 4275 rollbacks, newest first
        *[x for t in ('f3', 'f2', 'f1') for x in (('run', f'c_rb_{t}', f'rb_{t}'), ('stop', f'c_rb_{t}'))],
        # 4. the later ledger rows
        ('sql', f"DELETE FROM {G.LEDGER} m WHERE m.version > '{G.PREV}';"), ('sql', 'GET DIAGNOSTICS n = ROW_COUNT;'),
        ('sql', f"res := res || jsonb_build_object('d_ledger', n || ' removed, ends at ' || (SELECT max(m.version) FROM {G.LEDGER} m));"),
        ('sql', f"meta := meta || jsonb_build_object('ledger_rows_before_the_card', (SELECT count(*) FROM {G.LEDGER} m));"),
        ('sql', 'inv1 := pg_temp.inventory();'),
        # 5. the card, then the rollback of the card
        ('sub', 'card', [('ask', 'e_preread', 'preread'), ('ask', 'e_preread_any_rows', 'preread_any'), ('run', 'e_apply_f1', 'apply_f1'), ('ask', 'e_kit_f1', 'kit_f1'),
                         ('run', 'e_apply_f2', 'apply_f2'), ('ask', 'e_kit_f2', 'kit_f2'), ('ask', 'e_midread', 'midread'), ('ask', 'e_midread_any_rows', 'midread_any'),
                         ('run', 'e_apply_f3', 'apply_f3'), ('ask', 'e_kit_f3', 'kit_f3'), ('ask', 'e_postread', 'postread'), ('ask', 'e_postread_any_rows', 'postread_any'),
                         inv('e_functions_as_found', 'inv0'),
                         *[x for t in ('f3', 'f2', 'f1') for x in (('ask', f'f_rbread_{t}', f'rbread_{t}'), ('run', f'f_rb_{t}', f'rb_{t}'))],
                         ('ask', 'f_preread_again', 'preread_any'), inv('f_functions_as_before', 'inv1')]),
        # 6. mutations, each undone
        ('sub', 'm_body', [('run', 'm_body_set', 'm_body'), ('ask', 'm_body_preread', 'preread_any'), *apply3('m_body')]),
        ('sub', 'm_row', [('run', 'm_row_set', 'm_row'), ('ask', 'm_row_preread', 'preread_any'), *apply3('m_row')[:2]]),
        ('sub', 'm_policy', [('run', 'm_policy_set', 'm_policy'), ('ask', 'm_policy_preread', 'preread_any'), *apply3('m_policy')[:2], ('ask', 'm_policy_midread', 'midread_any'), *apply3('m_policy')[2:]]),
        ('sub', 'm_grant', [('run', 'm_grant_apply_f1', 'apply_f1'), ('run', 'm_grant_set', 'm_grant'), ('ask', 'm_grant_kit_f1', 'kit_f1')]),
        ('sub', 'm_ledger', [*apply3('m_ledger'), ('run', 'm_ledger_set', 'm_ledger'), ('ask', 'm_ledger_postread', 'postread_any')]),
    ]


def expected():
    """answer key -> the exact answer, or a pattern (compiled)"""
    v1, v2, v3 = G.VERSIONS
    ref = lambda label, *terms: f'ERR 22P02 invalid input syntax for type integer: "{label} REFUSED: ' + ' | '.join(sorted(terms))
    confirm = next(w for s, w in G.pins(v3) if 'cloud_confirm_blob' in s)
    m = re.escape
    out = {'a_guarded_as_found': re.compile(rf'ERR P0001 ROLLBACK {v1} REFUSED, nothing changed: .*web message wrappers of 20261231100000 call the readers'), 'a_rb_f3': 'ok', 'a_rb_f2': 'ok',
           'a_guarded': f'ERR P0001 ROLLBACK {v1} REFUSED, nothing changed: {{"the web message wrappers of 20261231100000 call the readers this drops: roll that version back first"}}',
           'a_unguarded': 'ok', 'a_wrapper_left_broken': True}
    out.update({f'b_rb_{v}': 'ok' for v, _ in BLOCKING})
    out.update({f'c_rb_{t}': 'ok' for t in ('f3', 'f2', 'f1')})
    out['d_ledger'] = f'{len(LATER) - len(BLOCKING)} removed, ends at {G.PREV}'
    rows = lambda n: f'ledger has {n} rows'
    out.update({'e_preread': ref('PREREAD 4275', rows(G.ROWS_BEFORE)), 'e_preread_any_rows': 'ok', 'e_apply_f1': 'ok', 'e_kit_f1': 'ok', 'e_apply_f2': 'ok', 'e_kit_f2': 'ok',
                'e_midread': ref('MIDREAD 4275', rows(G.ROWS_BEFORE + 2)), 'e_midread_any_rows': 'ok', 'e_apply_f3': 'ok', 'e_kit_f3': 'ok',
                'e_postread': ref('POSTREAD 4275', rows(G.ROWS_BEFORE + 3)), 'e_postread_any_rows': 'ok',
                'e_functions_as_found': {'added': [], 'removed': GONE, 'changed': []}})
    for t in ('f3', 'f2', 'f1'):
        out.update({f'f_rbread_{t}': 'ok', f'f_rb_{t}': 'ok'})
    out.update({'f_preread_again': 'ok', 'f_functions_as_before': {'added': [], 'removed': [], 'changed': []}})
    body = re.compile(r'ERR 22P02 [^"]*"PREREAD 4275 REFUSED: body public\.cloud_confirm_blob\(uuid,uuid,uuid\) is [0-9a-f]{32} postgres definer v search_path="", expected ' + m(confirm) + r'$')
    out.update({'m_body_set': 'ok', 'm_body_preread': body, 'm_body_apply_f1': 'ok', 'm_body_apply_f2': 'ok',
                'm_body_apply_f3': re.compile(rf'ERR P0001 MIGRATION {v3} REFUSED, nothing changed: .*cloud_confirm_blob'),
                'm_row_set': 'ok', 'm_row_preread': ref('PREREAD 4275', G.REMOVED_ROWS[0]), 'm_row_apply_f1': 'ok',
                'm_row_apply_f2': re.compile(rf'ERR P0001 MIGRATION {v2} REFUSED, nothing changed: .*a removed file row still holds'),
                'm_policy_set': 'ok', 'm_policy_preread': ref('PREREAD 4275', G.POLICY_TERM[0]), 'm_policy_apply_f1': 'ok', 'm_policy_apply_f2': 'ok',
                'm_policy_midread': ref('MIDREAD 4275', G.POLICY_TERM[0]), 'm_policy_apply_f3': re.compile(rf'ERR P0001 MIGRATION {v3} REFUSED, nothing changed: .*storage policy'),
                'm_grant_apply_f1': 'ok', 'm_grant_set': 'ok', 'm_grant_kit_f1': re.compile(rf'ERR 22P02 .*POSTCHECK {v1} FAILED: .*_mcp_files_open'),
                'm_ledger_apply_f1': 'ok', 'm_ledger_apply_f2': 'ok', 'm_ledger_apply_f3': 'ok', 'm_ledger_set': 'ok', 'm_ledger_postread': ref('POSTREAD 4275', G.same_tx(v2)[0])})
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


ORDER = """-- 1. In a subtransaction that is undone: the guarded 20261221100000 rollback refuses as the database is found; the 115000 and 110000
--    rollbacks run; the guarded 100000 rollback refuses with the web wrappers as its only reason; the same file without the guard
--    runs and leaves the wrappers without their reader (the control).
-- 2. The later versions that block the 4275 rollbacks, by their own committed rollback files, newest first: 20270102100000,
--    20270101100000, 20261231100000.
-- 3. The three 4275 rollbacks, newest first: 115000, 110000, 100000.
-- 4. The later ledger rows are deleted: the ledger ends at 20261220200000, as production's does.
-- 5. In a subtransaction that is undone: pre-read, apply 100000 and its post-check, apply 110000 and its post-check, mid-read, apply
--    115000 and its post-check, post-read; every function of public equals what the database had at the start, less the eight of
--    step 2; then each rollback after its read, and the pre-read again.
-- 6. Mutations, each undone: a pinned body changed; a removed file row that keeps its name; the storage policy changed; a grant to
--    anon; a ledger row written again.
"""


def text(reads):
    """the call; reads = the SQL files gen_4275.py makes (their text now, not the files on disk)"""
    v = G.VERSIONS
    pre, mid, post = reads[G.PREREAD], reads[G.MIDREAD], reads[G.POSTREAD]
    store = {f'rb_{x}': G.rt(p) for x, p in BLOCKING}
    for x in v:
        store.update({f'rb_{G.TAG[x]}': G.rt(G.ROLLBACK[x]), f'apply_{G.TAG[x]}': G.rt(G.APPLY[x]), f'kit_{G.TAG[x]}': G.rt(G.KIT_POST[x]), f'rbread_{G.TAG[x]}': reads[G.RB_PREREAD[x]]})
    store.update({'rb_f1_unguarded': unguarded(), 'preread': pre, 'midread': mid, 'postread': post, 'preread_any': any_rows(pre, G.ROWS_BEFORE), 'midread_any': any_rows(mid, G.ROWS_BEFORE + 2),
                  'postread_any': any_rows(post, G.ROWS_BEFORE + 3), **{f'm_{k}': t for k, t in mutations().items()}})
    files = ',\n'.join(f"  ('{k}', '{G.md5(t)}', {arr(t)})" for k, t in store.items())
    known = ', '.join(f"'{x}'" for x in [*v, *LATER])
    out = ['DO $card$', "DECLARE res jsonb := '{}'; tm jsonb := '{}'; meta jsonb; a text; n bigint; inv0 jsonb; inv1 jsonb; t0 timestamptz; t1 timestamptz;", 'BEGIN',
           f"  meta := jsonb_build_object('files', (SELECT jsonb_object_agg(t.k, t.m) FROM pg_temp.t_sql t), 'server_version_num', current_setting('server_version_num'),",
           "    'transaction_timeout', coalesce(current_setting('transaction_timeout', true), 'not on this server'));",
           f"  IF (SELECT array_agg(m.version::text ORDER BY m.version::text) FROM {G.LEDGER} m WHERE m.version >= '{G.PREV}') IS DISTINCT FROM ARRAY['{G.PREV}', {known}] THEN",
           f"    RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta || jsonb_build_object('refused', 'the ledger is not the one this call was written for',",
           f"      'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) FROM {G.LEDGER} m WHERE m.version >= '{G.PREV}')), 'steps', res)::text;", '  END IF;',
           '  t1 := clock_timestamp();', *emit(steps(), '  '),
           "  meta := meta || jsonb_build_object('ms', tm, 'total_ms', pg_temp.ms(now()), 'locks_held_ms_at_most', pg_temp.ms(t1));",
           f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'steps', res)::text;", 'END', '$card$;']
    return (f"-- {G.REHEARSAL.rsplit('/', 1)[1]}  (generated by {G.REL}/gen_4275.py; do not hand-edit)\n"
            "-- BACKLOG-4275 card rehearsal. HOSTED TEST DATABASE ONLY, never production; never a list entry. One request, one transaction.\n"
            "-- Ends in RAISE: nothing persists. HTTP 200 as the answer means it COMMITTED: stop and report.\n" + ORDER +
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: gen_4275.py judge <saved answer>\n"
            "-- Expected red in it, on purpose: the three reads as committed refuse on their ledger row count only (this database has other old\n"
            "-- rows than production); each is asked again without that term and must answer ok.\n"
            "-- Not shown here: the cumulative post-checks, the row counts, production's timing, supautils on production.\n"
            "-- Locks: from step 1 or 2 until the end of the call ACCESS EXCLUSIVE on storage.objects, auth.users, organizations, the three\n"
            "-- cloud_ tables and the tables of 20270101100000: every sign-in and Storage call on that database waits.\n"
            "SET LOCAL statement_timeout = '25s';\nSET LOCAL lock_timeout = '3s';\nSET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "DO $cap$\nBEGIN\n  IF current_setting('server_version_num')::integer >= 170000 THEN\n    PERFORM set_config('transaction_timeout', '30s', true);\n  END IF;\nEND\n$cap$;\n"
            + "CREATE TEMP TABLE t_sql (k text PRIMARY KEY, m text, v text[]) ON COMMIT DROP;\n" + HELPERS + "INSERT INTO pg_temp.t_sql (k, m, v) VALUES\n" + files + ';\n' + '\n'.join(out) + '\n')


# ------------------------------------------------------------------------------------------------ the judge
def answer_of(saved):
    texts = []
    for l in saved.replace('\r\n', '\n').split('\n'):
        try:
            b = json.loads(l)
        except ValueError:
            b = None
        texts.append(b['message'] if isinstance(b, dict) and isinstance(b.get('message'), str) else l)
    t = '\n'.join(texts)
    at = [m.end() for m in re.finditer(MARK + r'\s+(?=\{)', t)]
    if not at:
        return None
    return json.JSONDecoder().raw_decode(t, at[0])[0]


def judge(saved):
    try:
        a = answer_of(saved)
    except ValueError as e:
        return [f'unreadable answer: {e}']
    if a is None:
        return [f'no {MARK} in the file' + (': HTTP 200 means it COMMITTED, stop and report' if 'HTTP 200' in saved else '')]
    meta, got, bad = a.get('meta', {}), a.get('steps', {}), []
    made = dict(re.findall(r"^  \('(\w+)', '([0-9a-f]{32})', ARRAY\[", G.rt(G.REHEARSAL), re.M))
    if meta.get('files') != made:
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
def static_problems(t):
    bad = []
    own = re.sub(r'\$s\$.*?\$s\$', "''", t, flags=re.S)
    code = re.sub(r'--[^\n]*', '', own)
    if not t.endswith(f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'steps', res)::text;\nEND\n$card$;\n"):
        bad.append('does not end in the unconditional answer RAISE')
    if re.search(r'\bCOMMIT\b', code.replace('ON COMMIT DROP', '')) or re.search(r'pg_sleep|net\.http|dblink', t):
        bad.append('COMMIT, a sleep or an outside call')
    if statements(t)[-1][:9] != 'DO $card$' or t.index("SET LOCAL lock_timeout = '3s';") > t.index('CREATE FUNCTION'):
        bad.append('the main block is not last, or the limits are not first')
    w = re.findall(r'\b(?:INSERT INTO|UPDATE|DELETE FROM)\s+([\w.]+)', code)
    if w != ['pg_temp.t_sql', G.LEDGER]:
        bad.append(f'writes of its own: {w}')
    for v, p in [*BLOCKING, *G.ROLLBACK.items(), *G.APPLY.items(), *G.KIT_POST.items()]:
        if t.count(arr(G.rt(p))) != 1:
            bad.append(f'{p} is not in it once, statement for statement')
    order = [t.index(f"('{x}');") for x in ('rb_f1', *(f'rb_{v}' for v, _ in BLOCKING))]
    main = t[t.index("RAISE EXCEPTION 'undo-guard'"):]
    order2 = [main.index(x) for x in (*(f"run('rb_{v}')" for v, _ in BLOCKING), "run('rb_f3')", "run('rb_f2')", "run('rb_f1')", f'DELETE FROM {G.LEDGER}', "ask('preread')", "run('apply_f1')", "run('m_body')")]
    if order != sorted(order) or order2 != sorted(order2):
        bad.append('the steps are not in the ruled order')
    keys = [i[1] for i in flat(steps())]
    named = {m for m in re.findall(r"res := res \|\| jsonb_build_object\('(\w+)'", main + t[t.index('DO $card$'):t.index("RAISE EXCEPTION 'undo-guard'")]) if not m.startswith(('error_', 'skipped_'))}
    if named != set(expected()) or len(set(keys)) != len(keys):
        bad.append(f'answers and expectations differ: {sorted(named ^ set(expected()))}')
    stored = set(re.findall(r"^  \('(\w+)', '[0-9a-f]{32}', ARRAY\[", t, re.M))
    used = {i[2] for i in flat(steps())}
    if used != stored:
        bad.append(f'stored and used texts differ: {sorted(used ^ stored)}')
    return bad


def flat(items):
    return [x for i in items for x in (flat(i[2]) if i[0] == 'sub' else [i] if i[0] in ('run', 'ask') else [])]


def planted():
    ex = {'a_guarded_as_found': f'ERR P0001 ROLLBACK {G.V1} REFUSED, nothing changed: {{"x","the web message wrappers of 20261231100000 call the readers this drops"}}',
          'm_body_preread': 'ERR 22P02 invalid input syntax for type integer: "PREREAD 4275 REFUSED: body public.cloud_confirm_blob(uuid,uuid,uuid) is ' + 'a' * 32
                            + ' postgres definer v search_path="", expected ' + next(w for s, w in G.pins(G.V3) if 'cloud_confirm_blob' in s),
          'm_body_apply_f3': f'ERR P0001 MIGRATION {G.V3} REFUSED, nothing changed: {{"public.cloud_confirm_blob(uuid,uuid,uuid) is"}}',
          'm_row_apply_f2': f'ERR P0001 MIGRATION {G.V2} REFUSED, nothing changed: {{"a removed file row still holds a name, type, size, blob or text"}}',
          'm_policy_apply_f3': f'ERR P0001 MIGRATION {G.V3} REFUSED, nothing changed: {{"storage policy x is"}}',
          'm_grant_kit_f1': f'ERR 22P02 invalid input syntax for type integer: "POSTCHECK {G.V1} FAILED: function _mcp_files_open(uuid) execute anon'}
    steps_ = {k: ex.get(k, w) for k, w in expected().items()}
    made = dict(re.findall(r"^  \('(\w+)', '([0-9a-f]{32})', ARRAY\[", G.rt(G.REHEARSAL), re.M))
    return {'meta': {'files': made}, 'steps': steps_}


def selftest():
    t = G.rt(G.REHEARSAL)
    good = planted()
    wrap = lambda a: json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {MARK} {json.dumps(a)}\nCONTEXT:  PL/pgSQL function inline_code_block'}) + '\n'
    wrong = 0

    def say(name, ok, note=''):
        nonlocal wrong
        wrong += not ok
        print('ok   ' if ok else 'WRONG', 'rehearsal:', name, note)
    say('static rules on the written file', not static_problems(t), ' | '.join(static_problems(t))[:300])
    for name, bad_t in (('the answer RAISE made a NOTICE', t[:t.rindex('RAISE EXCEPTION')] + t[t.rindex('RAISE EXCEPTION'):].replace('RAISE EXCEPTION', 'RAISE NOTICE')),
                        ('a COMMIT at the end', t + 'COMMIT;\n'), ('a write of its own', t.replace("  inv1 := pg_temp.inventory();", "  DELETE FROM public.users;\n  inv1 := pg_temp.inventory();")),
                        ('two later rollbacks swapped', t.replace("run('rb_20270102100000')", '@').replace("run('rb_20270101100000')", "run('rb_20270102100000')").replace('@', "run('rb_20270101100000')")),
                        ('one byte of a stored rollback changed', t.replace('DROP FUNCTION public.web_get_deal(text, text);', 'DROP FUNCTION public.web_get_deal(text,text);'))):
        assert bad_t != t, name
        say(f'{name} is refused', bool(static_problems(bad_t)))
    say('a good answer, as the sender saves it', not judge(wrap(good)), ' | '.join(judge(wrap(good)))[:300])
    say('a good answer, plain', not judge(f'ERROR:  P0001: {MARK} {json.dumps(good)}'))
    say('no answer', bool(judge('HTTP 200\n[]')))
    say('an unknown ledger', bool(judge(wrap({'meta': {**good['meta'], 'refused': 'x', 'ledger': []}, 'steps': {}}))))
    say('a stopped call', bool(judge(wrap({'meta': {**good['meta'], 'stopped_at': 'c_rb_f3'}, 'steps': {'c_rb_f3': 'ERR 55P03 x'}}))))
    say('another version of the call', bool(judge(wrap({'meta': {'files': {}}, 'steps': good['steps']}))))
    say('a skipped mutation', bool(judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], 'skipped_m_body': True}}))))
    missed = [k for k, w in good['steps'].items() if not judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], k: 'ERR XX000 other' if w == 'ok' else 'ok'}}))]
    gone = [k for k in good['steps'] if not judge(wrap({'meta': good['meta'], 'steps': {x: y for x, y in good['steps'].items() if x != k}}))]
    say(f'each of the {len(good["steps"])} answers turned over, and left out, is caught', not missed and not gone, f'{missed} {gone}' if missed or gone else '')
    return wrong
