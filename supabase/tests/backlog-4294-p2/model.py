"""BACKLOG-4294 phase 2: the offline model. Imported by gen.py. It is NOT PostgreSQL.

What is run is the SQL text of the functions, not a re-telling of it: the deal lookup, the message query, the message-to-deal
query, the row picks of the earlier erase step and the two refusal conditions are cut out of the statements (committed or
mutated) and executed by SQLite on a small copy of the harness's fixture. Around them, a few lines of Python follow the
functions' control flow: the entitlement test, the order of the steps, the web wrapper, the erase job's claim, the
computer rule, row security on the readers' role, and which GRANT takes effect. Those lines are a port written by the author of
the SQL and can share a misunderstanding.

It did, until 2026-12-25: the model had no row security, so a reader stripped of its owner conditions answered another person's
messages here and not on the database; and it counted a GRANT by a role that may not grant. Both are modelled now
(World.guard, harness.expected_state). A red here is a prediction. Only the saved answers of a sitting prove a control.
"""
import copy
import functools
import json
import os
import re
import sqlite3

import harness as H

M = H.M
LIST, GET, SCRUB = M.LIST, M.GET, M.SCRUB
SHOWN = ['MA1', 'MA3R', 'TA2']
# decided only on the database
DB_ONLY = {'T_applied', 'C_rerun_refused', 'C_rb_runs', 'C_job_ran', 'C_delete_copy'}
NOW, DAY = 1000, 25


def sql(text):
    """the PostgreSQL text as SQLite reads it: schema names, casts and PL/pgSQL variables"""
    text = re.sub(r'\bpublic\.', '', text)
    text = re.sub(r"\((r\.counts ->> '\w+')\)::numeric", r'CAST(\1 AS REAL)', text)
    text = text.replace("jsonb_typeof(v_st -> 'active_install_id') = 'string'", ':active_id IS NOT NULL')
    return re.sub(r'(?<![:\w.])(v_uid|v_hide|v_active|v_hidden|v_inst|v_on|p_\w+)\b', r':\1', text)


def cut(stmt, pattern, what):
    m = re.search(pattern, stmt, re.S)
    if not m:
        raise SystemExit(f'model: {what} not found in the statement: STOP')
    return m.group(1)


class World:
    """the fixture after the moves: AG saved DA, DA2, DR from IA and DN from IB; BC saved DB from IA and moved to IC"""

    def __init__(self, st, bound=True):
        self.st, self.bound = st, bound     # bound: row security applies to the readers' role
        self.one_computer, self.active = True, {'AG': 'IB', 'BC': 'IC'}
        self.acc = {u: {'licensed': True, 'enabled': True} for u in ('AG', 'BC')}
        q = self.q = sqlite3.connect(':memory:').execute
        q('CREATE TABLE cloud_deals (id, owner_user_id, source_install_id, is_confirmed, removed_at)')
        q('CREATE TABLE cloud_messages (id, owner_user_id, source_install_id, channel_kind, local_message_id, body_text, scope_reason, removed_at)')
        q('CREATE TABLE cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, link_state, sort_at, removed_at)')
        q('CREATE TABLE cloud_message_files (id, owner_user_id, cloud_message_id, blob_id, filename, removed_at)')
        q('CREATE TABLE cloud_blob_erase_runs (mode, counts)')
        for d, u, i, gone in (('DA', 'AG', 'IA', None), ('DA2', 'AG', 'IA', None), ('DR', 'AG', 'IA', NOW), ('DN', 'AG', 'IB', None), ('DB', 'BC', 'IA', None)):
            q('INSERT INTO cloud_deals VALUES (?, ?, ?, 1, ?)', (d, u, i, gone))
        links = [('MA1', 'DA', None), ('TA2', 'DA', None), ('MA3R', 'DA', None), ('MT', 'DA', NOW), ('MX', 'DA', NOW), ('MX', 'DA2', None), ('MR', 'DR', None),
                 ('MN', 'DN', None), ('MB1', 'DB', None), ('TB2', 'DB', None)]
        own = lambda k: 'BC' if k[1] == 'B' else 'AG'
        for k in dict.fromkeys(x[0] for x in links):
            gone = NOW if k == 'MT' else None
            q('INSERT INTO cloud_messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (k, own(k), 'IB' if k == 'MN' else 'IA', 'text' if k[0] == 'T' else 'email', k, None if gone else f'Body of {k}.', 'none', gone))
        for k, d, gone in links:
            q('INSERT INTO cloud_message_links VALUES (?, ?, ?, ?, ?, ?)', (own(k), k, d, 'needs_review' if k.endswith('R') and k != 'MR' else 'linked', 5, gone))
        for k in ('MA1', 'MB1'):
            q('INSERT INTO cloud_message_files VALUES (?, ?, ?, ?, ?, NULL)', ('F' + k, own(k), k, 'B' + k, f'File of {k}.pdf'))

    # ---- the readers
    def guard(self, text):
        """row security: every table a reader names holds only the caller's rows (20261112190000:337, 20261203100000:179-186)"""
        text = sql(text)
        return re.sub(r'\b(FROM|JOIN) (cloud_\w+) (\w)\b', r'\1 (SELECT * FROM \2 WHERE owner_user_id = :v_uid) \3', text) if self.bound else text

    def entitled(self, stmt, u):
        a = self.acc[u]
        state = {'schema_version': 1, 'licensed': a['licensed'], 'settings.enabled': a['enabled'], 'entitled': a['licensed'] and a['enabled'], 'switches.messages_upload': True}
        tests = re.findall(r"\(v_st((?: -> '\w+')+)\) IS DISTINCT FROM to_jsonb\((\w+)\)", stmt)
        assert len(tests) >= 2
        return all(state['.'.join(re.findall(r"'(\w+)'", path))] == {'1': 1, 'true': True}[v] for path, v in tests)

    def vars(self, stmt, u, **more):
        v = {'v_uid': u, 'active_id': self.active[u], 'p_channel': None, 'p_linked_only': 0, 'p_after_id': None, 'p_after_key': None, 'p_limit': 50, 'p_files': 1, **more}
        if 'v_hide :=' in stmt:
            v['v_hide'] = int(self.one_computer)
            v['v_active'] = self.active[u] if self.one_computer else None
        return v

    def files(self, stmt, v, mid):
        where = cut(stmt, r'(FROM public\.cloud_message_files y\n.*?)\) f', 'the files query').replace('m.id', ':mid')
        return [r[0] for r in self.q('SELECT y.filename ' + self.guard(where), {**v, 'mid': mid})]

    def list(self, u, d):
        s = self.st[LIST]
        if not self.entitled(s, u):
            return {'not_entitled': True}
        v = self.vars(s, u, p_deal_id=d)
        where = cut(s, r'(?:INTO v_inst|PERFORM 1) (FROM public\.cloud_deals d\n.*?);', 'the deal lookup')
        deal = self.q('SELECT d.source_install_id ' + self.guard(where), v).fetchone()
        if deal is None:
            return {'not_found': True}
        v['v_inst'] = deal[0]
        m = re.search(r'v_hidden := (.*?);', s)
        if m:
            v['v_hidden'] = self.q('SELECT ' + sql(m.group(1)), v).fetchone()[0]
        rows = self.q('SELECT x.id, l.link_state ' + self.guard(cut(s, r'(FROM public\.cloud_message_links l\n.*?LIMIT p_limit \+ 1)', 'the message query')), v).fetchall()
        out = {'messages': [{'id': r[0], 'state': r[1], 'files': self.files(s, v, r[0])} for r in rows]}
        m = re.search(r"'messages_hidden', (\w+)", s)
        if m:
            out['messages_hidden'] = {'false': False, 'true': True}.get(m.group(1), bool(v.get(m.group(1))))
        return out

    def get(self, u, k):
        s = self.st[GET]
        if not self.entitled(s, u):
            return {'not_entitled': True}
        v = self.vars(s, u, p_message_id=k)
        deals = [r[0] for r in self.q('SELECT l.cloud_deal_id ' + self.guard(cut(s, r'\) AS n\n\s+(FROM public\.cloud_message_links l\n.*?)\) v;', 'the deals query')) + ' ORDER BY 1', v)]
        row = self.q('SELECT x.body_text ' + self.guard(cut(s, r'INTO m\n\s+(FROM public\.cloud_messages x\n.*?);', 'the message row')), v).fetchone()
        if not deals or row is None:
            return {'not_found': True}
        return {'body': row[0], 'deals': deals, 'files': self.files(s, v, k)}

    def web_list(self, u, d):
        r = self.list(u, d)
        if '_cloud_install_inactive' in self.st['web_list_deal_messages'] and 'messages' in r and self.inactive(u, self.q('SELECT source_install_id FROM cloud_deals WHERE id = ?', (d,)).fetchone()[0]):
            r = {**r, 'messages': []}
        return r

    # ---- which computer may save
    def inactive(self, u, install):
        return 'RETURN false AND' not in self.st['_cloud_install_inactive'] and self.one_computer and self.active[u] != install

    # ---- the erase step and the job
    def scrub(self, u, dry, owner_ok=True):
        s = self.st[SCRUB]
        na = ('not_applicable', 0, False)
        assert re.search(r"RETURN jsonb_build_object\('state', 'not_applicable', 'scrubbed', 0, 'more', false\);", s)
        if 'UPDATE public.' not in s:
            return na
        v = {'v_on': int(self.one_computer), 'v_active': self.active[u], 'p_owner': u, 'p_limit': 1000}
        if self.q('SELECT ' + sql(cut(s, r'\n  IF ([^\n]*?) THEN\s+/\*SCRUB:applies\*/', 'the scope test')), v).fetchone()[0]:
            return na
        if dry:
            return na if 'IF p_dry_run THEN\n    RETURN' in s else ('dry_run', 0, False)
        pick = lambda pat, what: [r[0] for r in self.q(sql(cut(s, pat, what)), v)]
        files = pick(r'(SELECT f\.id, f\.blob_id FROM public\.cloud_message_files f\n.*?LIMIT p_limit)', 'the files pick')
        msgs = [] if 'IF false THEN' in s else pick(r'(SELECT m\.id FROM public\.cloud_messages m\n.*?)\s+ORDER BY m\.source_install_id', 'the messages pick')
        for f in files:
            self.q('UPDATE cloud_message_files SET removed_at = ?, filename = NULL, blob_id = NULL WHERE id = ?', (NOW, f))
        for m in msgs:
            self.q('UPDATE cloud_messages SET removed_at = ?, body_text = NULL WHERE id = ?', (NOW, m))
            self.q('UPDATE cloud_message_links SET removed_at = ? WHERE cloud_message_id = ? AND removed_at IS NULL', (NOW, m))
        return ('scrubbed', len(files) + len(msgs), False)

    def snap(self, live=False):
        w = ' WHERE removed_at IS NULL' if live else ''
        return [sorted(map(repr, self.q(f'SELECT * FROM {t}{w}'))) for t in ('cloud_messages', 'cloud_message_links', 'cloud_message_files')]

    def job(self):
        c = self.st['cloud_blob_erase_claim']
        cut_at = NOW - 24
        if 'DELETE FROM public.cloud_messages m WHERE m.id = ANY (v_msg)' in c:
            for (k,) in self.q('SELECT id FROM cloud_messages WHERE removed_at < ?', (cut_at,)).fetchall():
                for t, col in (('cloud_messages', 'id'), ('cloud_message_links', 'cloud_message_id'), ('cloud_message_files', 'cloud_message_id')):
                    self.q(f'DELETE FROM {t} WHERE {col} = ?', (k,))
        self.q('DELETE FROM cloud_message_links WHERE removed_at < ?', (cut_at,))
        if 'DELETE FROM public.cloud_message_files f WHERE f.id = ANY (r.ids)' in c:
            self.q('DELETE FROM cloud_message_files WHERE removed_at < ?', (cut_at,))
        for u in ('AG', 'BC'):
            self.scrub(u, False)

    def day_passes(self):
        for t in ('cloud_messages', 'cloud_message_links', 'cloud_message_files'):
            self.q(f'UPDATE {t} SET removed_at = removed_at - {DAY} WHERE removed_at IS NOT NULL')


# ------------------------------------------------------------------------------------------------ catalogue facts from the text
def last_definitions():
    """name -> the text of its last definition over every migration in the tree (this one included when it is written)"""
    out, d = {}, os.path.join(M.REPO, 'supabase', 'migrations')
    for f in sorted(os.listdir(d)):
        if not re.match(r'\d{8,14}_.*\.sql$', f) or f[:14] >= M.V:
            continue
        t = M.rd('supabase/migrations/' + f)
        for m in re.finditer(r'(?im)^[ \t]*(DROP FUNCTION (?:IF EXISTS )?|CREATE (?:OR REPLACE )?FUNCTION )(?:public\.)?(\w+)\s*\(', t):
            if m.group(1).upper().startswith('DROP'):
                out.pop(m.group(2), None)
                continue
            q = re.compile(r'\bAS\s+(\$\w*\$)', re.I).search(t, m.end())
            if q:
                out[m.group(2)] = t[m.start():t.find(q.group(1), q.end())]
    return out


DEFS = last_definitions()
WRITERS = ['cloud_upsert_deal', 'cloud_upsert_messages', 'cloud_tombstone', 'cloud_confirm_blob', '_mcp_todo_call']


def names_active(changed):
    return sorted(n for n, b in {**DEFS, **changed}.items() if 'active_install_id' in b)


def refuses(block, mode, counts):
    """does the condition block (IF EXISTS ... THEN) hold with one run of that mode and counts on record"""
    m = re.search(r'IF (EXISTS \(SELECT 1 FROM public\.cloud_blob_erase_runs r.*?\)) THEN', block)
    if not m:
        return False
    w = sqlite3.connect(':memory:').execute
    w('CREATE TABLE cloud_blob_erase_runs (mode, counts)')
    w('INSERT INTO cloud_blob_erase_runs VALUES (?, ?)', (mode, counts))
    return bool(w('SELECT ' + sql(m.group(1))).fetchone()[0])


# ------------------------------------------------------------------------------------------------ the checks
def texts(extra):
    """the last text of each function the model runs, with the mutation's statements on top of the migration"""
    mig = extra.get('mig', M.MIGRATION) if isinstance(extra, dict) else M.MIGRATION
    more = M.statements(extra) if extra and not isinstance(extra, dict) else []
    st = {fn: next(s for s in reversed(M.statements(mig)) if s.startswith(f'CREATE OR REPLACE FUNCTION public.{fn}(')) for fn in M.REPLACED}
    st.update({fn: DEFS[fn] for fn in ('web_list_deal_messages', '_cloud_install_inactive', 'cloud_blob_erase_claim')})
    for s in more:
        m = re.match(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', s)
        if m:
            st[m.group(1)] = s
    return st


def run_model(extra=''):
    """check -> True (passes) or False (red), for every check the model decides"""
    mig, rb, whole = M.MIGRATION, M.ROLLBACK, extra
    if isinstance(extra, dict):
        mig, rb, extra = extra.get('mig', mig), extra.get('rb', rb), ''
    st = {fn: next(s for s in reversed(M.statements(mig)) if s.startswith(f'CREATE OR REPLACE FUNCTION public.{fn}(')) for fn in M.REPLACED}
    st.update({fn: DEFS[fn] for fn in ('web_list_deal_messages', '_cloud_install_inactive', 'cloud_blob_erase_claim')})
    changed = {}
    for s in M.statements(extra) if extra else []:
        m = re.match(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', s)
        if m:
            changed[m.group(1)] = s
    st.update(changed)
    state = H.expected_state(whole)
    W = lambda: World(st, bound=not state['reader_skips_row_security'] and state['fns'][LIST]['owner'] == 'mcp_reader')
    rule_off = 'SET one_computer = false' in extra
    w, res = W(), {}
    w.one_computer = not rule_off
    ids = lambda r: sorted(x['id'] for x in r.get('messages', ['?']) if x != '?') if 'messages' in r else r
    a = w.list('AG', 'DA')
    res['C_list_flag'] = a.get('messages_hidden') is False
    res['C_list_rows'] = ids(a) == SHOWN
    by = {x['id']: x for x in a.get('messages', [])}
    res['C_list_labels_files'] = by.get('MA3R', {}).get('state') == 'needs_review' and by.get('MA1', {}).get('files') == ['File of MA1.pdf']
    res['C_list_other_deals'] = ids(w.list('AG', 'DA2')) == ['MX'] and ids(w.list('AG', 'DN')) == ['MN']
    g = w.get('AG', 'MA1')
    res['C_get_body'] = res['C_ai_get'] = g.get('body') == 'Body of MA1.' and g['deals'] == ['DA'] and g['files'] == ['File of MA1.pdf']
    b = w.web_list('AG', 'DA') if state['fns'][LIST]['owner'] == 'mcp_reader' else {}      # _mcp_reader_ok
    res['C_reader_bound'] = all(state['fns'][f]['owner'] == 'mcp_reader' for f in (LIST, GET)) and not state['reader_skips_row_security']
    res['C_row_security'] = not state['reader_skips_row_security']
    res['C_web_list'] = b.get('messages_hidden') is False and ids(b) == SHOWN
    res['C_web_get'] = w.get('AG', 'TA2').get('body') == 'Body of TA2.'
    res['C_ai_list'] = state['fns'][LIST]['owner'] == 'mcp_reader' and ids(a) == SHOWN
    nf, ne = {'not_found': True}, {'not_entitled': True}
    res['C_owner_list'] = w.list('AG', 'DB') == nf and w.list('BC', 'DA') == nf
    res['C_owner_get'] = w.get('AG', 'MB1') == nf and w.get('BC', 'MA1') == nf
    res['C_owner_own'] = ids(w.list('BC', 'DB')) == ['MB1', 'TB2'] and w.get('BC', 'MB1').get('body') == 'Body of MB1.'
    res['C_removed_deal'] = w.list('AG', 'DR') == nf and w.get('AG', 'MR') == nf
    res['C_removed_link'] = not set(ids(a)) & {'MX', 'MT'} and w.get('AG', 'MT') == nf and w.get('AG', 'MX').get('deals') == ['DA2']
    for name, change in (('C_off', {'enabled': False}), ('C_no_licence', {'licensed': False})):
        x = W()
        x.acc['AG'].update(change)
        res[name] = x.list('AG', 'DA') == ne and x.get('AG', 'MA1') == ne
    for name, comp, act in (('C_no_computer', not rule_off, None), ('C_rule_off', False, 'IB')):
        x = W()
        x.one_computer, x.active['AG'] = comp, act
        r = x.list('AG', 'DA')
        res[name] = ids(r) == SHOWN and r.get('messages_hidden') is False and x.get('AG', 'MA1').get('body') == 'Body of MA1.'
    for name, comp, act in (('C_scrub_rule_on', True, True), ('C_scrub_rule_off', False, True), ('C_scrub_no_computer', True, False)):
        x = W()
        x.one_computer = comp
        if not act:
            x.active = {'AG': None, 'BC': None}
        before = x.snap()
        answers = {x.scrub(u, dry) for u in ('AG', 'BC') for dry in (True, False)}
        res[name] = x.snap() == before and answers == {('not_applicable', 0, False)}
    res['C_scrub_refuses'] = M.SCRUB_CALLER in st[SCRUB] and M.SCRUB_ARGS in st[SCRUB]
    for name, fn in zip(('C_freeze_deal', 'C_freeze_messages', 'C_freeze_remove', 'C_freeze_file', 'C_freeze_ai_todo'), WRITERS):
        res[name] = '_cloud_install_inactive(' in {**DEFS, **changed}[fn] and w.inactive('AG', 'IA')
    res['C_new_computer_other_deal'] = '/*INSTALL:messages*/' in {**DEFS, **changed}['cloud_upsert_messages']
    res['C_names_active'] = names_active({**{fn: st[fn] for fn in M.REPLACED}, **changed}) == M.NAMES_ACTIVE
    res['C_grants'] = all(state['fns'][fn]['execute'] == sorted({M.GRANTEE[fn]} & set(M.API)) for fn in M.REPLACED)
    x = W()
    before = x.snap(live=True)
    x.job()
    x.day_passes()
    x.job()
    res['C_job_keeps'] = x.snap(live=True) == before and ids(x.list('AG', 'DA')) == SHOWN
    has = lambda t, k: x.q(f'SELECT count(*) FROM {t} WHERE id = ?', (k,)).fetchone()[0] == 1
    res['C_job_erases_message'] = not has('cloud_messages', 'MT')
    x.q("UPDATE cloud_message_files SET removed_at = ?, filename = NULL, blob_id = NULL WHERE owner_user_id = 'AG' AND removed_at IS NULL", (NOW,))
    x.day_passes()
    x.job()
    res['C_job_erases_file'] = not has('cloud_message_files', 'FMA1') and has('cloud_messages', 'MA1')
    pre, rbp = mig[mig.index('$pre4294p2$'):mig.rindex('$pre4294p2$')], rb[rb.index('$pre4294p2rb$'):rb.rindex('$pre4294p2rb$')]
    res['C_pre_refuses_scrubbed'] = refuses(pre, 'live', '{"rows_scrubbed": 3}') and not refuses(pre, 'live', '{}')
    res['C_rb_refuses_live'] = refuses(rbp, 'live', '{}') and not refuses(rbp, 'dry_run', '{}')
    return res


@functools.lru_cache(maxsize=None)
def _expected_cross(key):
    extra = json.loads(key)
    st, state = texts(extra), H.expected_state(extra)
    skips = state['reader_skips_row_security']
    w = World(st, bound=not skips and state['fns'][LIST]['owner'] == 'mcp_reader')
    a, g = w.list('AG', 'DB'), World(st, bound=not skips and state['fns'][GET]['owner'] == 'mcp_reader').get('AG', 'MB1')
    tables = {'deals': 'cloud_deals', 'messages': 'cloud_messages', 'links': 'cloud_message_links', 'files': 'cloud_message_files'}
    rows = lambda u: {k: w.q(f'SELECT count(*) FROM {t} WHERE owner_user_id = ?', (u,)).fetchone()[0] for k, t in tables.items()}
    return {'list_reader_messages_of_the_other_person': len(a['messages']) if 'messages' in a else a,
            'get_reader_body_of_the_other_person': g['body'] if 'body' in g else g,
            'other_persons_rows_that_exist': rows('BC'),
            'other_persons_rows_the_reader_role_sees': rows('BC') if skips else dict.fromkeys(tables, 0),
            'own_rows_the_reader_role_sees': rows('AG')}


def expected_cross(extra=''):
    """the _cross answer of a unit, computed from its own statements and the fixture (not copied from a saved answer): what each
    reader gives AG for BC's deal and message, BC's rows that exist, and the rows the readers' role sees"""
    return copy.deepcopy(_expected_cross(json.dumps(extra)))


def single_owner_drops():
    """each owner condition dropped alone with row security taken away: what the model sees (the keys make the owner of message,
    link and deal equal, so most of them back each other up)"""
    out = {}
    for fn, parts in ((LIST, H.OWN_LIST), (GET, H.OWN_GET)):
        for p in parts:
            r = run_model(H.NO_ROW_SECURITY + H.as_reader(H.drop(M.NEW[fn], [p], 'one owner')))
            out[re.search(r'OWN:\w+', p).group(0)] = sorted(c for c, ok in r.items() if not ok and c.startswith('C_owner'))
    return out


def report():
    """(lines, problems): clean all green; each mutation red on every check it names, green on every check it says stays green"""
    names, lines, bad = H.check_names(), [], []
    clean = run_model()
    if set(clean) | DB_ONLY != set(names) or set(clean) & DB_ONLY:
        bad.append(f'model: decides {sorted(set(clean) ^ (set(names) - DB_ONLY))} differently from the list of checks')
    bad += [f'model: the committed migration is red on {c}' for c, ok in clean.items() if not ok]
    lines.append(f'clean: {sum(clean.values())} of {len(clean)} decided checks pass; decided only on the database: {", ".join(sorted(DB_ONLY))}')
    for u, (_, extra, red, stay) in H.mutations().items():
        got = run_model(extra)
        green = [c for c in red if c not in DB_ONLY and got[c]]
        bad += [f'model: {u} leaves {c} green' for c in green] + [f'model: {u} turns {c} red, which must stay green' for c in stay if not got[c]]
        also = sorted(c for c, ok in got.items() if not ok and c not in red)
        lines.append(f"{u}: red: {', '.join(c for c in red if c not in green) or 'nothing, as named'}" + (f"; stays green: {', '.join(stay)}" if stay else '') + (f"; also red: {', '.join(also)}" if also else ''))
    # the functions as they were before this migration
    old = run_model(H.as_reader(M.OLD[LIST] + M.OLD[GET]) + M.OLD[SCRUB])
    lines.append(f"the three earlier bodies: red: {', '.join(sorted(c for c, ok in old.items() if not ok))}")
    for tag, red in single_owner_drops().items():
        lines.append(f"{tag} dropped alone, without row security: {'red: ' + ', '.join(red) if red else 'did not go red'}")
    # the two mistakes of the earlier model
    if not run_model("GRANT EXECUTE ON FUNCTION public._mcp_r_get_message(uuid, integer, boolean) TO authenticated;\n")['C_grants']:
        bad.append('model: a GRANT by postgres on a function of mcp_reader counts as granted')
    return lines, bad
