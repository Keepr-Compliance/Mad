"""Sitting 4 card rehearsal: rolled-back calls for the hosted test database, never production. Imported by gen_4293s4.py, which writes
and checks harness-4293s4-card-rehearsal.sql (one call) and its -a and -b files (the same in two calls), and judges their answers.

A call holds many top-level statements sent as one request (one implicit transaction); its last statement is a DO block that ends in an
unconditional RAISE EXCEPTION '4293S4CARD-ANSWER <json>': nothing persists. It runs the COMMITTED files. The files share most of their
lines, so each distinct line is in the call once; a file is put together from them inside the call and used only when its md5 is the
file's, then run statement by statement. The only texts of its own are the named mutations and the counting.
"""
import json
import re

from harness_4275card import HELPERS, edit, statements

G = None
MARK = '4293S4CARD-ANSWER'
SKIP_AFTER_S = 20
GRANTS_LINE = 'table submission_checklist_items grants service_role: want , got '
CALLS = {'one': ('card', 'mutations'), 'a': ('card',), 'b': ('mutations',)}


def bind(g):
    global G
    G = g


T = lambda v: G.TAG[v]


def any_rows(read, n):
    """a read of the card without its ledger row count: that database has other old rows than production"""
    return edit(read, f"{G.LEDGER_ROWS} = {n})", f"{G.LEDGER_ROWS} >= 0)")


def find(v, start):
    s = [x for x in statements(G.rt(G.g76.mig_path(v))) if x.startswith(start)]
    assert len(s) == 1, (start, len(s))
    return s[0]


def mutations():
    sel = find(G.G2, 'ALTER POLICY transaction_submissions_select_public')
    assert sel.endswith(')));'), sel[-20:]
    refuse = find('20261112170000', 'CREATE OR REPLACE FUNCTION public._mcp_refuse(')
    tag = re.search(r'\bAS (\$\w*\$)', refuse).group(1)
    assert refuse.count(tag) == 2
    i = refuse.rindex(tag)
    return {
        'oldpol': ("ALTER POLICY transaction_submissions_select_public ON public.transaction_submissions\n"
                   "  USING (submitted_by = (SELECT auth.uid()) OR public.can_review_submission(organization_id) OR false);"),
        'newpol': sel[:-2] + ' OR false);',
        'tied': edit(sel, '(SELECT public.my_fully_reviewed_organizations())', "(SELECT public.my_fully_reviewed_organizations() WHERE organization_id::text <> '')"),
        'srv': 'REVOKE EXECUTE ON FUNCTION public.remove_submission_checklist_at_review(uuid) FROM service_role;',
        'dep': refuse[:i] + '\n-- fx\n' + refuse[i:],
        'default': 'ALTER TABLE public.organization_groups ALTER COLUMN created_at DROP DEFAULT;',
        'group': "INSERT INTO public.organization_groups (organization_id, name) SELECT o.id, 'fx s4' FROM public.organizations o ORDER BY o.id LIMIT 1;",
        'archive': 'UPDATE public.organization_groups SET archived_at = now();',
        'off': 'INSERT INTO public.org_ai_connection_settings (organization_id, connections_enabled) SELECT o.id, false FROM public.organizations o ORDER BY o.id LIMIT 1;',
        'on': 'DELETE FROM public.org_ai_connection_settings;',
        'ledger': f"UPDATE {G.LEDGER} SET name = name WHERE version = '{G.W1}';",
        'notice': ("SET LOCAL session_replication_role = replica;\nUPDATE public.mcp_settings SET notice_version = 3 WHERE id;\n"
                   "SET LOCAL session_replication_role = origin;"),
        'job': "SELECT cron.alter_job(j.jobid, active := false) FROM cron.job j WHERE j.jobname = 'mcp-message-reads-prune';"}


BOTH = {'preread': 0, 'check1': 1, 'check2': 2, 'checkw': 3, 'postread': 5}          # the reads that hold a row count: rows after n applies


def store():
    """key -> the text run under it"""
    out = {}
    for v in G.VERSIONS:
        out |= {f'rb_{T(v)}': G.rt(G.ROLLBACK[v]), f'apply_{T(v)}': G.rt(G.APPLY[v]), f'per_{T(v)}': G.rt(G.PER[v]), f'rbread_{T(v)}': G.reads()[G.RB_PREREAD[v]]}
    out |= {f'fin_{T(v)}': G.rt(p) for v, p in G.FIN.items()}
    r = G.reads()
    for k, p in (('preread', G.PREREAD), ('check1', G.CHECK1), ('check2', G.CHECK2), ('checkw', G.CHECKW), ('postread', G.POSTREAD)):
        out |= {k: r[p], f'{k}_any': any_rows(r[p], G.ROWS_BEFORE + BOTH[k])}
    out |= {'plan1': r[G.PLAN1], 'plan2': r[G.PLAN2], 'ack': r[G.ACK]}
    out |= {f'm_{k}': t + '\n' for k, t in mutations().items()}
    return out


def steps(which):
    """[(kind, ...)]: ('run'|'ask', answer key, stored text); ('sub', name, [steps]) is undone; ('stop', key) ends the call
    unless that answer is ok; ('sql', plpgsql line)"""
    down = list(reversed(G.VERSIONS))
    must = lambda kind, k, t: [(kind, k, t), ('stop', k)]
    diff = lambda k, a: [('sql', f"res := res || jsonb_build_object('{k}_functions', pg_temp.inv_diff({a}, pg_temp.inventory()), '{k}_policies', pg_temp.inv_diff({a.replace('inv', 'pol')}, pg_temp.policies()));")]
    both = lambda p, k: [('ask', f'{p}_{k}', k), ('ask', f'{p}_{k}_any_rows', f'{k}_any')]
    ups = lambda m, *tags: [('run', f'm_{m}_apply_{t}', f'apply_{t}') for t in tags]
    after = {G.G3: 'fin_p1', G.P1: 'fin_w1', G.W1: 'per_g2', G.G2: 'per_g1', G.G1: 'preread_any'}
    out = [('sql', 'inv0 := pg_temp.inventory(); pol0 := pg_temp.policies();')]
    for v in down:
        out += must('run', f'a_rb_{T(v)}', f'rb_{T(v)}')
    out += [('sql', f"res := res || jsonb_build_object('a_ledger_end', (SELECT max(m.version) FROM {G.LEDGER} m));"),
            ('sql', f"meta := meta || jsonb_build_object('ledger_rows_before_the_card', (SELECT count(*) FROM {G.LEDGER} m));"),
            ('sql', 'inv1 := pg_temp.inventory(); pol1 := pg_temp.policies();')]
    if 'card' in CALLS[which]:
        out.append(('sub', 'card', [
            *both('c', 'preread'), ('ask', 'c_plan1', 'plan1'), ('run', 'c_apply_g1', 'apply_g1'), *both('c', 'check1'), ('ask', 'c_per_g1', 'per_g1'),
            ('run', 'c_apply_g2', 'apply_g2'), *both('c', 'check2'), ('ask', 'c_per_g2', 'per_g2'), ('ask', 'c_plan2', 'plan2'),
            ('run', 'c_apply_w1', 'apply_w1'), *both('c', 'checkw'), ('ask', 'c_per_w1', 'per_w1'), ('ask', 'c_fin_w1', 'fin_w1'),
            ('run', 'c_apply_p1', 'apply_p1'), ('ask', 'c_per_p1', 'per_p1'), ('ask', 'c_fin_p1', 'fin_p1'),
            ('run', 'c_apply_g3', 'apply_g3'), ('ask', 'c_per_g3', 'per_g3'), *both('c', 'postread'), ('ask', 'c_fin_g3', 'fin_g3'), *diff('c_as_found', 'inv0'),
            *[x for v in down for x in (('ask', f'd_rbread_{T(v)}', f'rbread_{T(v)}'), ('run', f'd_rb_{T(v)}', f'rb_{T(v)}'), ('ask', f'd_after_{T(v)}', after[v]))],
            *diff('d_as_before', 'inv1')]))
    if 'mutations' in CALLS[which]:
        S = lambda m, *x: ('sub', f'm_{m}', [i for y in x for i in (y if isinstance(y, list) else [y])])
        setm = lambda m, n=None: ('run', f'm_{m}_set' if n is None else f'm_{m}_set_{n}', f'm_{n or m}')
        out += [
            S('oldpol', setm('oldpol'), ('ask', 'm_oldpol_preread', 'preread_any'), ups('oldpol', 'g1'), ('ask', 'm_oldpol_check1', 'check1_any'), ups('oldpol', 'g2')),
            S('newpol', ups('newpol', 'g1', 'g2'), setm('newpol'), ('ask', 'm_newpol_check2', 'check2_any'), ('ask', 'm_newpol_per_g2', 'per_g2')),
            S('tied', ups('tied', 'g1', 'g2'), setm('tied'), ('ask', 'm_tied_plan2', 'plan2')),
            S('srv', setm('srv'), ('ask', 'm_srv_preread', 'preread_any'), ups('srv', 'g1', 'g2'), ('ask', 'm_srv_check2', 'check2_any')),
            S('dep', setm('dep'), ('ask', 'm_dep_preread', 'preread_any'), ups('dep', 'g1', 'g2', 'w1')),
            S('default', ups('default', 'g1'), setm('default'), ('ask', 'm_default_check1', 'check1_any')),
            S('group', ups('group', 'g1'), setm('group'), ('ask', 'm_group_check1', 'check1_any'), ups('group', 'g2', 'w1', 'p1', 'g3'), ('ask', 'm_group_rbread_g3', 'rbread_g3'),
              [('run', f'm_group_rb_{t}', f'rb_{t}') for t in ('g3', 'p1', 'w1')], ('ask', 'm_group_rbread_g2', 'rbread_g2'), setm('group', 'archive'), ('ask', 'm_group_rbread_g2_archived', 'rbread_g2'),
              ('run', 'm_group_rb_g2', 'rb_g2'), ('ask', 'm_group_rbread_g1', 'rbread_g1')),
            S('off', ups('off', 'g1', 'g2', 'w1', 'p1'), setm('off'), ('ask', 'm_off_rbread_p1', 'rbread_p1'), ('run', 'm_off_rb_p1', 'rb_p1'), ('run', 'm_off_ack', 'ack'), setm('off', 'on'), ('run', 'm_off_ack_none_off', 'ack')),
            S('ledger', ups('ledger', 'g1', 'g2', 'w1', 'p1', 'g3'), setm('ledger'), ('ask', 'm_ledger_postread', 'postread_any')),
            S('live', setm('live', 'notice'), ('ask', 'm_live_notice_preread', 'preread_any'), setm('live', 'job'), ('ask', 'm_live_job_preread', 'preread_any'))]
    return out


def flat(items):
    return [x for i in items for x in (flat(i[2]) if i[0] == 'sub' else [i] if i[0] in ('run', 'ask') else [])]


def expected(which):
    """answer key -> the exact answer, or a pattern (compiled)"""
    esc = re.escape
    ref = lambda label, *terms: f'ERR 22P02 invalid input syntax for type integer: "{label} REFUSED: ' + ' | '.join(sorted(terms))
    pol = lambda label, before, name, part, want: re.compile('^' + esc(f'ERR 22P02 invalid input syntax for type integer: "{label} REFUSED: {before}policy {name} {part} is ') + '[0-9a-f]{32}' + esc(f', expected {want}, its text: ') + r'[^|]+$')
    SEL = 'transaction_submissions_select_public'
    want = {n: w for _, n, p, w in G.NEW_POL if p == 'using'}
    old = {n: w for _, n, p, w in G.OLD_POL if p == 'using'}
    final = re.compile(r'^ok( / ' + esc(GRANTS_LINE) + r'[A-Z,]+)?$')
    same = {'added': [], 'removed': [], 'changed': []}
    live = [k for k, _ in G.live_terms()]
    job = next(k for k in live if k.startswith('cron job mcp-message-reads-prune:'))
    srv = 'remove_submission_checklist_at_review execute service_role'
    LAB = {'preread': 'PREREAD 4293S4', 'check1': 'CHECK G1', 'check2': 'CHECK G2', 'checkw': 'CHECK W1', 'postread': 'POSTREAD 4293S4'}
    out = {k: 'ok' for _, k, _ in flat(steps(which))}
    out['a_ledger_end'] = G.PREV
    if 'card' in CALLS[which]:
        out |= {f'c_{k}': ref(LAB[k], f'ledger has {G.ROWS_BEFORE + n} rows') for k, n in BOTH.items()}
        out |= {k: final for k in ('c_fin_w1', 'c_fin_p1', 'c_fin_g3', 'd_after_g3', 'd_after_p1')}
        out |= {f'{k}_{x}': same for k in ('c_as_found', 'd_as_before') for x in ('functions', 'policies')}
    if 'mutations' in CALLS[which]:
        out |= {'m_oldpol_preread': pol(LAB['preread'], '', SEL, 'using', old[SEL]), 'm_oldpol_check1': pol(LAB['check1'], '', SEL, 'using', old[SEL]),
                'm_newpol_check2': pol(LAB['check2'], G.same_tx(G.G2)[0] + ' | ', SEL, 'using', want[SEL]), 'm_newpol_per_g2': re.compile(f'^ERR 22P02 .*POSTCHECK {G.G2} FAILED: .*{want[SEL]}'),
                'm_tied_plan2': re.compile(r'^ERR P0001 PLAN AFTER 4293S4 REFUSED: '),
                'm_srv_preread': ref(LAB['preread'], srv), 'm_srv_check2': ref(LAB['check2'], srv),
                'm_dep_preread': re.compile('^' + esc(f'ERR 22P02 invalid input syntax for type integer: "{LAB["preread"]} REFUSED: body public._mcp_refuse(text) is ') + '[0-9a-f]{32}, expected 7405e2d7da7678ee28bf5fc298ec407d$'),
                'm_dep_apply_w1': re.compile(f'^ERR P0001 MIGRATION {G.W1} REFUSED, nothing changed: .*_mcp_refuse'),
                'm_default_check1': ref(LAB['check1'], 'organization_groups column defaults'),
                'm_group_check1': ref(LAB['check1'], G.NO_GROUPS[0][0]), 'm_group_rbread_g3': ref('ROLLBACK PREREAD G3', G.NO_LIVE_GROUP[0][0]), 'm_group_rbread_g2': ref('ROLLBACK PREREAD G2', G.NO_LIVE_GROUP[0][0]),
                'm_group_rbread_g1': ref('ROLLBACK PREREAD G1', G.NO_GROUPS[0][0]),
                'm_off_rbread_p1': ref('ROLLBACK PREREAD P1', f'brokerages with AI app connections off: {G.ACK_OFF}, as acknowledged'),
                'm_off_rb_p1': re.compile(f'^ERR P0001 ROLLBACK {G.P1} REFUSED, nothing changed: .*none acknowledged'), 'm_off_ack': re.compile(f'^ERR P0001 ROLLBACK {G.P1} REFUSED, nothing changed: .*acknowledged {G.ACK_OFF} brokerage'),
                'm_ledger_postread': ref(LAB['postread'], G.same_tx(G.W1)[0]),
                'm_live_notice_preread': ref(LAB['preread'], live[0]), 'm_live_job_preread': ref(LAB['preread'], live[0], job)}
    return out


# ------------------------------------------------------------------------------------------------ the text of a call
ASK_OLD = "  IF a IS NULL OR cardinality(a) <> 1 THEN RETURN 'ERR not one statement: ' || n; END IF;\n  BEGIN\n    EXECUTE a[1] INTO r;\n"
ASK_NEW = "  IF a IS NULL THEN RETURN 'ERR no such text ' || n; END IF;\n  BEGIN\n    FOR i IN 1 .. cardinality(a) - 1 LOOP EXECUTE a[i]; END LOOP;\n    EXECUTE a[cardinality(a)] INTO r;\n"
POLICIES = r"""-- every policy of the four tables: name and part -> md5 of its text
CREATE FUNCTION pg_temp.policies() RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT coalesce(jsonb_object_agg(p.tablename || '.' || p.policyname, md5(concat_ws('|', p.cmd, p.roles::text, p.permissive, p.qual, p.with_check))), '{}')
    FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename IN ('transaction_submissions', 'submission_attempts', 'organization_groups', 'organization_group_members')
$h$;
"""
BUILD = r"""CREATE TEMP TABLE t_line (n integer PRIMARY KEY, l text NOT NULL) ON COMMIT DROP;
-- a stored file: its md5, the runs of line numbers it is made of (first, last, first, last, ...), and where each statement starts and how long it is
CREATE TEMP TABLE t_file (k text PRIMARY KEY, m text NOT NULL, r integer[] NOT NULL, b integer[] NOT NULL, z integer[] NOT NULL) ON COMMIT DROP;
CREATE TEMP TABLE t_sql (k text PRIMARY KEY, m text, v text[]) ON COMMIT DROP;
"""
FILL = r"""-- a file whose lines do not give its md5 gets no statements, and the call refuses
INSERT INTO pg_temp.t_sql (k, m, v)
SELECT f.k, f.m, CASE WHEN md5(f.t) = f.m THEN ARRAY(SELECT substr(f.t, f.b[i], f.z[i]) FROM generate_subscripts(f.b, 1) i ORDER BY i) END
  FROM (SELECT w.k, w.m, w.b, w.z, (SELECT string_agg(l.l, E'\n' ORDER BY s.i, l.n) FROM generate_series(1, cardinality(w.r) / 2) s(i)
          JOIN pg_temp.t_line l ON l.n BETWEEN w.r[2 * s.i - 1] AND w.r[2 * s.i]) AS t FROM pg_temp.t_file w) f;
"""


def pack(files):
    """(distinct lines, {key: (md5, runs, starts, lengths)})"""
    no, lines, out = {}, [], {}
    for k, t in files.items():
        ids = []
        for l in t.split('\n'):
            if l not in no:
                lines.append(l)
                no[l] = len(lines)
            ids.append(no[l])
        runs = []
        for i in ids:
            if runs and runs[-1] == i - 1:
                runs[-1] = i
            else:
                runs += [i, i]
        starts, lens, at_ = [], [], 0
        for s in statements(t):
            at_ = t.index(s, at_)
            starts.append(at_ + 1)
            lens.append(len(s))
            at_ += len(s)
        out[k] = (G.md5(t), runs, starts, lens)
    return lines, out


def unpack(lines, packed):
    """the inverse, as the call does it"""
    out = {}
    for k, (m, runs, b, z) in packed.items():
        t = '\n'.join(lines[n - 1] for i in range(0, len(runs), 2) for n in range(runs[i], runs[i + 1] + 1))
        out[k] = (t, [t[s - 1:s - 1 + n] for s, n in zip(b, z)])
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


ORDER = {'down': """-- 1. The five migrations go back by their own committed rollback files, newest first. The ledger ends at 20261229110000, as
--    production's does before the card.
""", 'card': """-- 2. In a subtransaction that is undone: the twenty entries in their order, both plan reads and the three cumulative finals included; every
--    function of public and every policy of the four tables equals what the database had at the start; then the five rollbacks,
--    each after its read and with the read that describes the state after it; everything equals what step 1 left.
""", 'mutations': """-- 3. Mutations, each undone: a policy the second migration replaces with another text (the pre-read sees it, the migration does
--    not); a new policy changed; one set tied to the row; EXECUTE of service_role gone; a function the web wrappers use changed; a
--    column default lost; a group made through the whole card and its rollbacks, live and archived; a brokerage switched off, with the
--    acknowledgement file too; a ledger row written again; the approval page and a cron job changed.
"""}


def text(which, reads=None):
    """one call; the texts are those gen_4293s4.py makes now, not the files on disk"""
    st = steps(which)
    used = {t for _, _, t in flat(st)}
    lines, packed = pack({k: t for k, t in store().items() if k in used})
    assert set(packed) == used, sorted(used ^ set(packed))
    blob = '\n'.join(lines)
    assert '$l$' not in blob and '\r' not in blob and lines[-1] != ''
    ints = lambda x: "'{" + ','.join(map(str, x)) + "}'"
    files = ',\n'.join(f"  ('{k}', '{m}', {ints(r)}, {ints(b)}, {ints(z)})" for k, (m, r, b, z) in packed.items())
    known = ', '.join(f"'{x}'" for x in [*G.NEEDED[1:], *G.VERSIONS])
    tail = f"FROM {G.LEDGER} m WHERE m.version >= '{G.NEEDED[1]}'"
    main = ['DO $card$', "DECLARE res jsonb := '{}'; tm jsonb := '{}'; meta jsonb; a text; inv0 jsonb; inv1 jsonb; pol0 jsonb; pol1 jsonb; t0 timestamptz; t1 timestamptz;", 'BEGIN',
            "  meta := jsonb_build_object('files', (SELECT jsonb_object_agg(t.k, t.m) FROM pg_temp.t_sql t), 'server_version_num', current_setting('server_version_num'),",
            "    'transaction_timeout', coalesce(current_setting('transaction_timeout', true), 'not on this server'), 'build_ms', pg_temp.ms(now()));",
            "  IF EXISTS (SELECT 1 FROM pg_temp.t_sql t WHERE t.v IS NULL) THEN",
            f"    RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta || jsonb_build_object('refused', 'a stored text is not the file it stands for',",
            "      'texts', (SELECT jsonb_agg(t.k) FROM pg_temp.t_sql t WHERE t.v IS NULL)), 'steps', res)::text;", '  END IF;',
            f"  IF (SELECT array_agg(m.version::text ORDER BY m.version::text) {tail}) IS DISTINCT FROM ARRAY[{known}] THEN",
            f"    RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta || jsonb_build_object('refused', 'the ledger is not the one this call was written for',",
            f"      'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) {tail})), 'steps', res)::text;", '  END IF;',
            '  t1 := clock_timestamp();', *emit(st, '  '),
            "  meta := meta || jsonb_build_object('ms', tm, 'total_ms', pg_temp.ms(now()), 'locks_held_ms_at_most', pg_temp.ms(t1));",
            f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'steps', res)::text;", 'END', '$card$;']
    what = {'one': 'the whole in one call', 'a': 'call a of two: the card, its finals and its rollbacks', 'b': 'call b of two: the mutations'}[which]
    head = (f"-- {G.REHEARSAL[which].rsplit('/', 1)[1]}  (generated by {G.REL}/gen_4293s4.py; do not hand-edit)\n"
            f"-- Sitting 4 card rehearsal, {what}. HOSTED TEST DATABASE ONLY, never production; never a list entry. One\n"
            "-- request, one transaction. Ends in RAISE: nothing persists. HTTP 200 as the answer means it COMMITTED: stop and report.\n"
            + ORDER['down'] + ''.join(ORDER[x] for x in CALLS[which])
            + f"-- Answer: ERROR P0001 {MARK} <json>; read it with: gen_4293s4.py judge <saved answer> {which}\n"
            + ("-- Expected red in it, on purpose: the five reads that hold a ledger row count refuse on it only (this database has other old\n"
               "-- rows than production); each is asked again without that term and must answer ok.\n" if 'card' in CALLS[which] else '')
            + "-- Not shown here: production's row counts, its timing, its settings, and how PostgreSQL 17.6 prints the policy texts.\n"
            "-- Refuses, changing nothing, when the ledger is not the one it was written for: any version later than 20270102100000 included.\n"
            "-- Locks: from step 1 until the end of the call ACCESS EXCLUSIVE on organizations, auth.users, transaction_submissions,\n"
            "-- submission_attempts and the tables of the five migrations: every sign-in on that database waits.\n")
    return (head + "SET LOCAL statement_timeout = '25s';\nSET LOCAL lock_timeout = '3s';\nSET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "DO $cap$\nBEGIN\n  IF current_setting('server_version_num')::integer >= 170000 THEN\n    PERFORM set_config('transaction_timeout', '30s', true);\n  END IF;\nEND\n$cap$;\n"
            + BUILD + edit(HELPERS, ASK_OLD, ASK_NEW) + POLICIES
            + "INSERT INTO pg_temp.t_line (n, l) SELECT u.n, u.l FROM unnest(string_to_array($l$" + blob + "$l$, E'\\n')) WITH ORDINALITY u(l, n);\n"
            + 'INSERT INTO pg_temp.t_file (k, m, r, b, z) VALUES\n' + files + ';\n' + FILL + '\n'.join(main) + '\n')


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


FILE_ROW = re.compile(r"^  \('(\w+)', '([0-9a-f]{32})', '\{([\d,]+)\}', '\{([\d,]+)\}', '\{([\d,]+)\}'\)[,;]$", re.M)


def made_files(which):
    return {m[0]: m[1] for m in FILE_ROW.findall(G.rt(G.REHEARSAL[which]))}


def judge(saved, which):
    try:
        a = answer_of(saved)
    except ValueError as e:
        return [f'unreadable answer: {e}']
    if a is None:
        return [f'no {MARK} in the file' + (': HTTP 200 means it COMMITTED, stop and report' if 'HTTP 200' in saved else '')]
    meta, got, bad = a.get('meta', {}), a.get('steps', {}), []
    if meta.get('files') != made_files(which):
        bad.append(f'the answer is not of the file {G.REHEARSAL[which]}')
    for k in ('refused', 'stopped_at'):
        if k in meta:
            return bad + [f'{k}: {meta[k]} {meta.get("ledger", meta.get("texts", ""))} {str(got.get(meta[k], ""))[:300]}'.rstrip()]
    want = expected(which)
    for k, w in want.items():
        if k not in got:
            bad.append(f'{k}: no answer')
        elif not (w.search(str(got[k])) if isinstance(w, re.Pattern) else got[k] == w):
            bad.append(f'{k}: {str(got[k])[:900]}')
    return bad + [f'{k}: {got[k]} (not expected in the answer)' for k in got if k not in want]


# ------------------------------------------------------------------------------------------------ selftest
def static_problems(t, which):
    bad = []
    blob = t[t.index('string_to_array($l$') + len('string_to_array($l$'):t.index("$l$, E'")]
    code = re.sub(r'--[^\n]*', '', t.replace(blob, ''))
    if not t.endswith(f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'steps', res)::text;\nEND\n$card$;\n"):
        bad.append('does not end in the unconditional answer RAISE')
    if re.search(r'\bCOMMIT\b', code.replace('ON COMMIT DROP', '')) or re.search(r'pg_sleep|net\.http|dblink', t):
        bad.append('COMMIT, a sleep or an outside call')
    if t.index("SET LOCAL lock_timeout = '3s';") > t.index('CREATE TEMP TABLE') or t.rindex('\nDO $') != t.index('\nDO $card$'):
        bad.append('the main block is not last, or the limits are not first')
    for limit in ("SET LOCAL statement_timeout = '25s';", "set_config('transaction_timeout', '30s', true)", f"> interval '{SKIP_AFTER_S} seconds'"):
        if limit not in t:
            bad.append(f'the limit is not there: {limit}')
    w = re.findall(r'\b(?:INSERT INTO|UPDATE|DELETE FROM)\s+([\w.]+)', code)
    if w != ['pg_temp.t_line', 'pg_temp.t_file', 'pg_temp.t_sql']:
        bad.append(f'writes of its own: {w}')
    ints = lambda x: [int(i) for i in x.split(',')]
    files = {k: (m, ints(r), ints(b), ints(z)) for k, m, r, b, z in FILE_ROW.findall(t)}
    src = store()
    lines = blob.split('\n')
    if len(set(lines)) != len(lines):
        bad.append('a line is stored twice')
    for k, (txt, sts) in unpack(lines, files).items():
        if G.md5(txt) != files[k][0] or txt != src[k] or sts != statements(src[k]):
            bad.append(f'the stored text {k} is not its file, statement for statement')
    calls = re.findall(r"pg_temp\.(?:run|ask)\('(\w+)'\);", t[t.index('\nDO $card$'):])
    if calls != [x for _, _, x in flat(steps(which))] or set(calls) != set(files):
        bad.append('the steps are not the ruled ones in the ruled order')
    if calls[:5] != ['rb_g3', 'rb_p1', 'rb_w1', 'rb_g2', 'rb_g1']:
        bad.append('the rollbacks are not first, newest first')
    if set(k for _, k, _ in flat(steps(which))) - set(expected(which)):
        bad.append('an answer has no expectation')
    return bad


def planted(which):
    sample = {}
    for k, w in expected(which).items():
        if isinstance(w, re.Pattern):
            p = w.pattern
            sample[k] = (f'ok / {GRANTS_LINE}DELETE,INSERT' if p.startswith('^ok') else None)
            if sample[k] is None:
                s = re.sub(r'\\(.)', r'\1', p.replace('[0-9a-f]{32}', 'a' * 32).replace(r'[^|]+$', 'x').replace('.*', ' ').strip('^$'))
                sample[k] = s
        else:
            sample[k] = w
    return {'meta': {'files': made_files(which)}, 'steps': sample}


def selftest():
    wrong = 0

    def say(name, ok, note=''):
        nonlocal wrong
        wrong += not ok
        print('ok   ' if ok else 'WRONG', 'rehearsal:', name, note)
    for which in CALLS:
        t = G.rt(G.REHEARSAL[which])
        say(f'{which}: static rules on the written file', not static_problems(t, which), ' | '.join(static_problems(t, which))[:300])
        good = planted(which)
        wrap = lambda a: json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {MARK} {json.dumps(a)}\nCONTEXT:  PL/pgSQL function inline_code_block line 9 at RAISE\n'}) + '\nkt-sql: HTTP 400\n'
        say(f'{which}: a good answer, as saved', not judge(wrap(good), which), ' | '.join(judge(wrap(good), which))[:300])
        say(f'{which}: no answer', bool(judge('HTTP 200\n[]', which)))
        say(f'{which}: an answer cut short', bool(judge(wrap(good)[:-200], which)))
        say(f'{which}: an unknown ledger', bool(judge(wrap({'meta': {**good['meta'], 'refused': 'x', 'ledger': []}, 'steps': {}}), which)))
        say(f'{which}: a stopped call', bool(judge(wrap({'meta': {**good['meta'], 'stopped_at': 'a_rb_g2'}, 'steps': {'a_rb_g2': 'ERR 55P03 x'}}), which)))
        say(f'{which}: another version of the call', bool(judge(wrap({'meta': {'files': {}}, 'steps': good['steps']}), which)))
        say(f'{which}: a skipped part', bool(judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], 'skipped_card': True}}), which)))
        missed = [k for k, w in good['steps'].items() if not judge(wrap({'meta': good['meta'], 'steps': {**good['steps'], k: 'ERR XX000 other' if str(w).startswith('ok') else 'ok'}}), which)]
        lost = [k for k in good['steps'] if not judge(wrap({'meta': good['meta'], 'steps': {x: y for x, y in good['steps'].items() if x != k}}), which)]
        say(f'{which}: each of the {len(good["steps"])} answers turned over, and left out, is caught', not missed and not lost, f'{missed} {lost}' if missed or lost else '')
    t = G.rt(G.REHEARSAL['one'])
    k = t.rindex('RAISE EXCEPTION')
    for name, bad_t in (('the answer RAISE made a NOTICE', t[:k] + 'RAISE NOTICE' + t[k + 15:]), ('a COMMIT at the end', t + 'COMMIT;\n'),
                        ('a write of its own', t.replace("  inv0 := pg_temp.inventory();", "  DELETE FROM public.users;\n  inv0 := pg_temp.inventory();", 1)),
                        ('two rollbacks swapped', t.replace("run('rb_g3')", '@', 1).replace("run('rb_p1')", "run('rb_g3')", 1).replace('@', "run('rb_p1')", 1)),
                        ('one byte of a stored line changed', t.replace('DROP FUNCTION public.web_get_deal(text, text);', 'DROP FUNCTION public.web_get_deal(text,text);')),
                        ('a longer statement_timeout', t.replace("SET LOCAL statement_timeout = '25s';", "SET LOCAL statement_timeout = '60s';")),
                        ('a final left out', t.replace("a := pg_temp.ask('fin_g3');", "a := 'ok';"))):
        assert bad_t != t, name
        say(f'{name} is refused', bool(static_problems(bad_t, 'one')))
    return wrong
