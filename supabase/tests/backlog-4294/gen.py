#!/usr/bin/env python3
"""BACKLOG-4294 phase 1: writes and checks migration 20270106100000 (history of deal details and people in Keepr Cloud, off
by default), its apply file, rollback, read-only post-check, the rolled-back controls and the two-session files.

  migration.py   the texts of the migration, rollback and post-check
  harness.py     the hosted-test calls and the mutations
  scope.py       variables that collide with a table alias or a column (read by check)
  payloads.json  what the desktop's projection sends (written by cloudSyncDealParts-4294.test.ts)

  python3 -I gen.py                         write the files
  python3 -I gen.py check                   regenerate in memory; fail if a written file differs or a static rule is red
  python3 -I gen.py bodies                  every body md5
  python3 -I gen.py sends                   the call files in send order, with md5 and size
  python3 -I gen.py footprint               the tables a call file writes
  python3 -I gen.py model                   the offline model: every mutation, and which named checks it can decide
  python3 -I gen.py judge <answers> [s0]    verdict on the saved answers (all calls, or s0 alone)
  python3 -I gen.py race <answers>          verdict on the ten answers of the two-session sitting, in send order
  python3 -I gen.py selftest [--control-green-ok]   planted answers, static plants, every mutation proven to apply and, where
                                                    the model can decide it, proven to turn its checks red
                                                    (--control-green-ok: the negative control, exits 1)
"""
import copy
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


H = _load('harness_4294', os.path.join(HERE, 'harness.py'))
M, H1 = H.M, H.H1
S = _load('scope_4294', os.path.join(HERE, 'scope.py'))
G97 = _load('gen_4297_for_4294', os.path.join(HERE, '..', 'backlog-4297', 'gen.py'))   # pg_temp_problems, unwrap
RC = _load('race_4294', os.path.join(HERE, 'race.py'))
R = RC.Race(M, H)
V, REL, MARK = M.V, M.REL, H.MARK
README = f'{REL}/README.md'
SECTION = '## Locks and tables written'


def all_files():
    return {**M.FILES, **H.harness_files(), **H.race_files(), **R.files()}


# ------------------------------------------------------------------------------------------------ the offline model
# A line-by-line port of the three replaced functions, _cloud_deal_history_add and _cloud_deal_history_purge that takes its
# behaviour from the SQL TEXT it is given: a mutated statement gives a mutated model. It knows nothing of PostgreSQL itself:
# privileges, foreign keys, exceptions, locks and the rollback are decided only on the database.
DB_ONLY = {'C_outcomes', 'T_applied', 'T_script_ran', 'C_no_api_role', 'C_turn_off_erases', 'C_delete_for_good_erases', 'C_rerun_refused',
           'C_rb_refuses_on', 'C_rb_refuses_rows', 'C_rb_runs'}
NOW, DAY = 1000, 1


class Model:
    def __init__(self, stmts):
        g = lambda fn, pat: re.search(pat, stmts[fn], re.S)
        d, y, t, a, p = (stmts[f] for f in M.REPLACED + M.ADDED)
        on = g('cloud_upsert_deal', r'v_hist := ([^;]*);').group(1)
        self.d_first, self.d_switch, self.d_extra = 'd.version > 0' not in on, M.SWITCH in on, "'part_meta', d.part_meta)" in d
        self.d_added, self.p_added = "'added'" in d, "'added'" in y
        self.d_always = "IF v_status = 'applied' THEN" not in d
        self.p_switch = M.SWITCH in g('cloud_upsert_parties', r'v_on := ([^;]*);').group(1)
        self.p_first = 'cur.version > 0' not in g('cloud_upsert_parties', r'v_hist := ([^;]*);').group(1)
        names = lambda pat: set(re.findall(r"'(\w+)'", (re.search(pat, y) or [''])[0]))
        self.erase = names(r"x\.part = ANY \(ARRAY\[[^\]]*\]") if 'IF v_withheld' in y and 'DELETE FROM public.cloud_deal_history' in y else set()
        self.d_fresh = "SET part_meta = jsonb_set(part_meta, '{_row,version}'" in d
        self.erase_on = 'IF v_withheld AND v_on THEN' in y
        self.erase_copy = names(r"SET old_value = h\.old_value - ARRAY\[[^\]]*\]")
        cut = [i for i in (y.find('DELETE FROM public.cloud_deal_history'), y.find('UPDATE public.cloud_deal_history h')) if i > 0] + [len(y)]
        dele, upd = (y[cut[0]:cut[1]], y[cut[1]:]) if len(cut) == 3 else (y[cut[0]:], '')
        self.rows_contact, self.copies_contact = M.CONTACT_ROWS in dele or 'p.local_contact_id' in dele, 'p.local_contact_id' in upd
        self.any_owner, self.elsewhere = 'x.owner_user_id = v_uid' not in y, "p_outcome = 'removed' AND EXISTS" in a
        self.live_only, self.lifts, self.lift_removed = 'w.removed_at IS NULL' in a, 'q.updated_at > w.updated_at' in a, M.ADD_LIVE not in a
        self.null_mask, self.null_erase, self.clock_now = 'w.local_contact_id IS NOT DISTINCT' in a, 'IS NOT DISTINCT FROM cur' in upd, 0
        self.restore_copy = 'SET display_name = (SELECT x.old_value' in y
        begin = '-- REMOVED-PERSON:begin'
        arm = t.index("UPDATE public.cloud_deal_parties SET removed_at = now()")
        spots = [m.start() for m in re.finditer(re.escape(begin), t)]
        gate = t.index("IF p_kind = 'party' THEN")
        self.copy_before = any(gate < s < arm for s in spots)
        self.copy_after = any(s > arm for s in spots)
        self.copy_repeat = any(s < gate for s in spots)
        self.t_switch = all(M.SWITCH in t[s:t.index('-- REMOVED-PERSON:end', s)] for s in spots)
        self.cleared = re.findall(r'(\w+) = NULL', t[arm:t.index('WHERE id = v_row_id', arm)])
        self.parts = {'deal': {}, 'party': {}}
        for e, part, fields in re.findall(r"\('(deal|party)', '(\w+)', ARRAY\[([^\]]*)\]\)", a):
            self.parts[e][part] = [f.strip()[1:-1] for f in fields.split(',')]
        self.guard, self.compare, self.hide = M.ADD_OWNER in a, 'v_diff := o IS DISTINCT FROM n;' in a, M.ADD_WITHHELD in a
        self.hidden = set(M.IDENTITY) if self.hide else set()
        self.gap, self.plus = M.ADD_GAP in a, M.ADD_PLUS in a
        self.counted, self.counted_if = M.ADD_ROWMETA in a or "jsonb_build_object('_row'" in a, 'IF v_meta IS DISTINCT FROM' in a
        self.clock = set(re.findall(r"'rev', v_rev, '(\w+)', v_at", a))
        self.row_if = g('_cloud_deal_history_add', r"IF v_diff AND p_outcome (= 'changed'|<> 'removed') THEN").group(1)
        rule = lambda pat: re.search(pat, p, re.S)
        self.r_copy, self.r_copy_age = bool(rule(r"WHERE x\.part = 'removed'")), bool(rule(r"WHERE x\.part = 'removed' AND x\.received_at < v_cut"))
        self.r_gone = 'p.removed_at < v_cut' in p
        self.r_50 = 'k.rn > 50 AND' in p
        self.on, self.deals, self.people, self.hist, self.uid = False, {}, {}, [], None

    def at(self, row, f):
        x = row
        for k in f.split('.'):
            x = (x or {}).get(k)
        return x

    def add(self, owner, who, old, new, outcome):
        if self.guard and owner != self.uid:
            raise PermissionError
        meta, snap = copy.deepcopy(old.get('part_meta') or {}), {}
        was, seen = copy.deepcopy(meta), meta.get('_row')
        floor = (seen or {}).get('floor', 1)
        if self.gap and seen is not None and seen['version'] != old.get('version'):
            floor = 1 + max([floor] + [v['rev'] for v in meta.values() if 'rev' in v])

        def bump(k):
            meta[k] = {'rev': max(meta.get(k, {}).get('rev', 1), floor) + 1, **{c: NOW for c in (self.clock if k != 'removed' else ())}}
            return meta[k]['rev']
        ins = lambda part, rev, o, n, how: self.hist.append(dict(owner=owner, who=who, part=part, rev=rev, old=copy.deepcopy(o), new=copy.deepcopy(n), outcome=how, at=NOW))
        hide = who != 'deal' and (new.get('details_withheld') is True or outcome == 'removed' and self.elsewhere and self.withheld_for(owner, new.get('local_contact_id')))
        for part, fields in self.parts['deal' if who == 'deal' else 'party'].items():
            o, n = {f: self.at(old, f) for f in fields}, {f: self.at(new, f) for f in fields}
            diff = o != n if self.compare else True
            if part in self.hidden and hide:
                o = n = {'details_withheld': True}
            snap[part] = o
            rev = bump(part) if diff else None
            if diff and (outcome == 'changed' if self.row_if.startswith('=') else outcome != 'removed'):
                ins(part, rev, o, n, 'changed')
        if outcome != 'changed':
            ins('removed', bump('removed'), snap if outcome == 'removed' else None, None, outcome)
        if self.counted and not (self.counted_if and meta == was):
            meta['_row'] = {'floor': floor, 'version': (new.get('version') or 0) + (1 if self.plus and outcome == 'removed' else 0)}
        return meta

    def revs(self, u, who):
        """the current revision of every part, by the rule in the migration's header"""
        row = self.deals[u] if who == 'deal' else self.people[(u, who)]
        meta, parts = row['part_meta'], [*M.PARTS['deal']] if who == 'deal' else [*M.PARTS['party'], 'removed']
        ok = '_row' in meta and meta['_row']['version'] == row['version']
        return {p: max(meta.get(p, {}).get('rev', 1), meta['_row']['floor']) if ok else None for p in parts}

    def withheld_for(self, owner, contact):
        """is the contact withheld for the owner, as the EXISTS in _cloud_deal_history_add reads the people's rows"""
        same = lambda a, b: a == b and (a is not None or self.null_mask)
        mine = [r for k, r in self.people.items() if k[0] == owner]
        return any(r.get('details_withheld') and same(r.get('local_contact_id'), contact) and not (self.live_only and r['removed_at'] is not None)
                   and not (self.lifts and any(same(q.get('local_contact_id'), r.get('local_contact_id')) and q.get('local_contact_id') is not None and not q.get('details_withheld')
                                               and (q['removed_at'] is None or self.lift_removed) and q['updated_at'] > r['updated_at'] for q in mine)) for r in mine)

    def tick(self):
        self.clock_now += 1
        return self.clock_now

    def save(self, table, key, payload, h, owner, who, first, switch):
        row = table.setdefault(key, {'version': 0, 'removed_at': None, 'part_meta': {}, 'content_hash': None})
        status = 'unchanged' if row['version'] > 0 and row['removed_at'] is None and row['content_hash'] == h else 'applied'
        if status == 'unchanged' and not (who == 'deal' and self.d_always):
            return status
        before = copy.deepcopy(row)
        row.update({k: copy.deepcopy(v) for k, v in payload.items() if k not in ('content_hash', 'local_id', 'source_install_id')})
        row.update(content_hash=h, version=row['version'] + 1, removed_at=None, updated_at=self.tick())
        if who != 'deal' and self.restore_copy and before['removed_at'] is not None:
            copies = [x['old'] for x in self.hist if x['owner'] == owner and x['who'] == who and x['outcome'] == 'removed']
            row['display_name'] = (copies[-1].get('name') or {}).get('display_name') if copies else None
        if who != 'deal' and row.get('details_withheld') and self.erase and (self.on and self.p_switch or not self.erase_on):
            rel = lambda nulls: {k for k, r in self.people.items() if r.get('local_contact_id') == row.get('local_contact_id') and (nulls or row.get('local_contact_id') is not None)
                                 and (self.any_owner or k[0] == owner)}
            rows, copies = {(owner, who)} | (rel(False) if self.rows_contact else set()), {(owner, who)} | (rel(self.null_erase) if self.copies_contact else set())
            self.hist = [x for x in self.hist if not ((x['owner'], x['who']) in rows and x['part'] in self.erase)]
            for x in self.hist:
                if (x['owner'], x['who']) in copies and x['part'] == 'removed' and x['old']:
                    x['old'] = {k: v for k, v in x['old'].items() if k not in self.erase_copy}
        if (self.on or not switch) and (before['version'] > 0 or first):
            row['part_meta'] = self.add(owner, who, before, row, 'restored' if before['removed_at'] is not None else 'changed')
        if self.on and row['version'] == 1 and (self.d_added if who == 'deal' else self.p_added):
            self.hist.append(dict(owner=owner, who=who, part='created', rev=1, old=None, new=None, outcome='added', at=NOW))
        if who == 'deal' and not (self.on or not switch) and self.d_fresh and '_row' in row['part_meta']:
            row['part_meta']['_row']['version'] = row['version']
        return status

    def up(self, u, k, h=None):
        self.uid = u
        s = self.save(self.deals, u, H.PAY[k], h or H.PAY[k]['content_hash'], u, 'deal', self.d_first, self.d_switch)
        r = {'status': s, 'version': self.deals[u]['version']}
        return {**r, 'part_meta': copy.deepcopy(self.deals[u]['part_meta'])} if self.d_extra else r

    def ppl(self, u, k, lid=None):
        self.uid = u
        return [self.save(self.people, (u, r['local_id']), r, r['content_hash'], u, r['local_id'], self.p_first, self.p_switch)
                for r in H.PAY[k] if lid in (None, r['local_id'])]

    def rmp(self, u, lid):
        self.uid, row = u, self.people[(u, lid)]
        keep = lambda: row.update(part_meta=self.add(u, lid, row, row, 'removed')) if self.on or not self.t_switch else None
        if row['removed_at'] is not None:
            if self.copy_repeat:
                keep()
            return 'unchanged'
        if self.copy_before:
            keep()
        row.update({'removed_at': NOW, 'updated_at': self.tick(), 'version': row['version'] + 1, **{c: None for c in self.cleared}})
        if self.copy_after:
            keep()
        return 'removed'

    def purge(self, now=NOW):
        cut = now - 30 * DAY
        if self.r_copy:
            self.hist = [x for x in self.hist if not (x['part'] == 'removed' and (x['at'] < cut or not self.r_copy_age))]
        gone = {k for k, r in self.people.items() if self.r_gone and r['removed_at'] is not None and r['removed_at'] < cut}
        self.hist = [x for x in self.hist if (x['owner'], x['who']) not in gone]
        seen, keep = {}, []
        for x in reversed(self.hist):
            n = seen[(x['owner'], x['who'])] = seen.get((x['owner'], x['who']), 0) + 1
            if not ((n > 50 or not self.r_50) and x['at'] < cut):
                keep.insert(0, x)
        self.hist = keep

    def stored(self, u):
        drop = lambda r: {k: v for k, v in r.items() if k not in ('part_meta', 'updated_at')}
        return copy.deepcopy([drop(self.deals[u]), sorted((k[1], json.dumps(drop(r), sort_keys=True)) for k, r in self.people.items() if k[0] == u)])

    def script(self):
        m = copy.deepcopy(self)
        out = [m.up('AG', 'deal_first'), m.ppl('AG', 'people_first'), m.stored('AG'), m.up('AG', 'deal_first'), m.up('AG', 'deal_price'), m.up('AG', 'deal_address'),
               m.stored('AG'), m.ppl('AG', 'people_notes_role'), m.ppl('AG', 'people_notes_role'), m.stored('AG'), m.rmp('AG', 'pt-4294-1'), m.rmp('AG', 'pt-4294-1'),
               m.stored('AG'), m.ppl('AG', 'people_identity'), m.ppl('AG', 'people_withheld'), m.stored('AG')]
        return out, len(m.hist), [r['part_meta'] for r in [*m.deals.values(), *m.people.values()]]


def reference_script():
    """the script on the functions as they were: the new texts with every history step taken out"""
    s = {**M.NEW, 'cloud_upsert_deal': M.NEW_DEAL.replace(M.DEAL_ON, "    v_hist := d.version > 0 AND " + M.SWITCH + ";\n")}
    m = Model(s)
    m.add = None                    # the switch is off: a call of the history step would fail here
    return m.script()[0]


def run_model(extra):
    """check -> True (passes) or False (red), for every check the model decides"""
    stmts = dict(M.NEW)
    for fn in stmts:
        for s in M.statements(extra) if extra else []:
            if s.startswith(f'CREATE OR REPLACE FUNCTION public.{fn}('):
                stmts[fn] = s
    m, res, base = Model(stmts), {}, reference_script()
    a, n, metas = m.script()
    res['C_off_same'], res['C_off_no_history'] = a == base, n == 0 and not any(metas)
    m.on = True
    a, n, _ = m.script()
    res['C_on_same'] = a == base and n > 0

    def step(f, *args):
        k = len(m.hist)
        return f(*args), m.hist[k:]
    val = H.part_value
    a, w = step(m.up, 'AG', 'deal_first')
    res['C_deal_first_none'] = w == [] and m.deals['AG']['part_meta'] == {}
    a, w = step(m.up, 'AG', 'deal_price')
    res['C_deal_price_one_row'] = [(x['part'], x['old'], x['new'], x['rev'], x['outcome']) for x in w] == [('sale_price', val('deal', 'sale_price', H.D1), val('deal', 'sale_price', H.D2), 2, 'changed')]
    res['C_deal_meta'] = m.deals['AG']['part_meta'] == {'sale_price': {'rev': 2, 'received_at': NOW}, '_row': {'floor': 1, 'version': 2}}
    a, w = step(m.up, 'AG', 'deal_price')
    res['C_deal_repeat_none'] = a['status'] == 'unchanged' and w == []
    a, w = step(m.up, 'AG', 'deal_price', 'b' * 64)
    res['C_deal_same_values_none'] = a['status'] == 'applied' and w == []
    a, w = step(m.up, 'AG', 'deal_address')
    res['C_deal_address_one_part'] = [(x['part'], x['old'], x['new']) for x in w] == [('address', val('deal', 'address', H.D1), val('deal', 'address', H.D3))]
    res['C_no_false_gap'] = m.revs('AG', 'deal') == {**{p: 1 for p in M.PARTS['deal']}, 'sale_price': 2, 'address': 2}
    a, w = step(m.ppl, 'AG', 'people_first')
    res['C_people_first_none'] = w == []
    a, w = step(m.ppl, 'AG', 'people_notes_role')
    res['C_people_parts'] = a == ['applied', 'unchanged'] and sorted((x['who'], x['part'], str(x['old']), str(x['new'])) for x in w) == sorted(
        ('pt-4294-1', p, str(val('party', p, H.P1)), str(val('party', p, H.N1))) for p in ('role', 'notes'))
    a, w = step(m.ppl, 'AG', 'people_identity')
    res['C_people_company'] = len(w) == 2 and any(x['who'] == 'pt-4294-2' and x['part'] == 'company' and x['old'] == val('party', 'company', H.P2) for x in w)
    a, w = step(m.ppl, 'AG', 'people_phone', 'pt-4294-1')
    res['C_phone_alone'] = [(x['who'], x['part'], x['old'], x['new'], x['rev']) for x in w] == [('pt-4294-1', 'phones', val('party', 'phones', H.I1), val('party', 'phones', H.F1), 2)] \
        and m.revs('AG', 'pt-4294-1') == {**{p: 1 for p in [*M.PARTS['party'], 'removed']}, 'role': 2, 'notes': 2, 'company': 2, 'phones': 2}

    def gap(removed):
        x = copy.deepcopy(m)
        both = lambda: (x.revs('AG', 'deal').values(), x.revs('AG', 'pt-4294-1').values())
        r0, n, x.on = both(), len(x.hist), False
        x.up('AG', 'deal_first')
        x.rmp('AG', 'pt-4294-1') if removed else x.ppl('AG', 'people_first', 'pt-4294-1')
        n, x.on = len(x.hist) - n, True
        r1 = both()
        x.up('AG', 'deal_first', 'c' * 64)
        x.ppl('AG', 'people_notes_role', 'pt-4294-1')
        r2 = both()
        above = [min(v or 0 for v in b) > max(a) for a, b in zip(r0, r2)]
        return n == 0 and all(v is None for r in r1 for v in r), above, all(v is None for v in r1[1])
    unknown, above, _ = gap(False)
    res['C_gap_unknown'], res['C_gap_rebased'] = unknown, all(above)
    _, above, person = gap(True)
    res['C_gap_removed'] = person and above[1]
    a, w = step(m.rmp, 'AG', 'pt-4294-1')
    res['C_removed_copy'] = len(w) == 1 and w[0]['outcome'] == 'removed' and w[0]['old'] == {p: val('party', p, H.F1) for p in M.PARTS['party']}
    r = m.people[('AG', 'pt-4294-1')]
    res['C_removed_row_cleared'] = r['removed_at'] is not None and all(r[c] is None for c in ('display_name', 'company', 'emails', 'phones', 'notes'))
    a, w = step(m.rmp, 'AG', 'pt-4294-1')
    res['C_removed_repeat_none'] = a == 'unchanged' and w == []

    def purged(which):
        x = copy.deepcopy(m)
        for h in x.hist:
            if which == 'copy' and h['part'] == 'removed':
                h['at'] = NOW - 31
        if which == 'gone':
            x.people[('AG', 'pt-4294-1')]['removed_at'] = NOW - 31
        if which == 'old':
            x.hist += [dict(owner='AG', who='deal', part='stage', rev=g, old=None, new=None, outcome='changed', at=NOW - 40, old_row=True) for g in range(60)]
        x.purge()
        f = lambda c: sum(1 for h in x.hist if c(h))
        return dict(copies=f(lambda h: h['part'] == 'removed'), one=f(lambda h: h['who'] == 'pt-4294-1'), old=f(lambda h: h.get('old_row')),
                    rest=f(lambda h: not h.get('old_row') and h['part'] != 'removed' and h['who'] != 'pt-4294-1'))
    k, hn = sum(1 for h in m.hist if h['who'] != 'pt-4294-1'), len(m.hist)
    b = purged('none')
    res['C_purge_keeps_fresh'] = b['copies'] == 1 and b['one'] == hn - k and b['rest'] == k and k > 0
    b = purged('copy')
    res['C_purge_copy'] = b['copies'] == 0 and b['one'] == hn - k - 1 and b['rest'] == k
    b = purged('gone')
    res['C_purge_removed_person'] = b['one'] == 0 and b['rest'] == k
    b = purged('old')
    res['C_purge_old_keeps_50'] = b['old'] == 50 and b['rest'] == k
    a, w = step(m.ppl, 'AG', 'people_identity', 'pt-4294-1')
    res['C_restored_one_row'] = [(x['part'], x['outcome'], x['rev']) for x in w] == [('removed', 'restored', 3)]
    m.rmp('AG', 'pt-4294-2')
    m.ppl('AG', 'people_identity', 'pt-4294-2')
    for name, on in (('C_withheld_on', True), ('C_withheld_off', False)):
        x = copy.deepcopy(m)
        rows = lambda: json.dumps([h for h in x.hist if h['who'] == 'pt-4294-2']).lower()
        before, x.on = 'gina' in rows(), on
        a = x.ppl('AG', 'people_withheld', 'pt-4294-2')
        res[name] = before and 'gina' not in rows() and a == ['applied'] and (not on or rows() != '[]')
    m.up('BC', 'deal_first')
    m.up('BC', 'deal_price')
    m.ppl('BC', 'people_first')
    m.ppl('BC', 'people_identity', 'pt-4294-2')

    def contact(which):
        """pg_temp.contact: the contact of pt-4294-2 (deal A) on deals B and C, through the steps of which"""
        x, nul, before, saved = copy.deepcopy(m), False, None, []
        rows = lambda u: json.dumps([h for h in x.hist if h['owner'] == u]).lower()
        other = rows('BC')
        for st in which.split(' '):
            if st == 'N':
                nul = True
                continue
            deal, what = st
            lid = 'pt-4294-2' + ('' if deal == 'A' else deal.lower())
            before = rows('AG') if what == 'W' and before is None else before
            if what == 'R':
                saved.append(x.rmp('AG', lid))
                continue
            row = H.PAY['people_withheld' if what == 'W' else 'people_identity'][1] if deal == 'A' else H.PAY['b_people_withheld' if what == 'W' else 'b_people'][0]
            row = {**row, 'local_id': lid, **({'local_contact_id': None, 'content_hash': 'n' + st} if nul else {})}
            x.uid = 'AG'
            saved.append(x.save(x.people, ('AG', lid), row, row['content_hash'], 'AG', lid, x.p_first, x.p_switch))
        copies = [h for h in x.hist if h['owner'] == 'AG' and h['who'] == 'pt-4294-2' and h['outcome'] == 'removed']
        return dict(hidden='gina' in before and 'gina' not in rows('AG'), other='gina' in other and rows('BC') == other, last=[h for h in x.hist if h['owner'] == 'AG'][-1]['outcome'],
                    row=x.people[('AG', 'pt-4294-2')], copy=bool(copies) and 'gina' in json.dumps(copies[-1]['old']).lower(), saved=saved)
    c = contact('BS AR BW')
    res['C_withheld_other_deal'], res['C_withheld_other_owner'] = c['hidden'] and c['saved'] == ['applied', 'removed', 'applied'], c['other']
    c = contact('BS BW AR')
    res['C_withheld_then_removed'] = c['hidden'] and c['last'] == 'removed' and c['row']['removed_at'] is not None
    res['C_withheld_gone'] = contact('BS BW BR AR')['hidden']
    res['C_withheld_third_deal'] = contact('BS CS BW AR CR')['hidden']
    res['C_withheld_lifted'] = contact('BS CS BW CW BS AR')['copy']
    res['C_null_contact'] = contact('N AS BS BW AR')['copy'] and contact('N AS BS AR BW')['copy']
    c = contact('AR AW')
    row = c['row']
    res['C_restore_withheld'] = c['hidden'] and c['last'] == 'restored' and row['removed_at'] is None and row['details_withheld'] is True and not any(row[f] for f in ('display_name', 'company', 'emails', 'phones'))
    res['C_never_added'] = len(m.deals) == 2 and not any(h['outcome'] == 'added' for h in m.hist)

    def add_as(who, owner):
        x = copy.deepcopy(m)
        x.uid = who
        try:
            x.add(owner, 'deal', {'status': 'active'}, {'status': 'closed'}, 'changed')
        except PermissionError:
            return '42501'
        return 'ok'
    res['C_owner_guard'] = sum(1 for h in m.hist if h['owner'] == 'BC') == 2 and (add_as('BC', 'BC'), add_as('AG', 'BC')) == ('ok', '42501')
    return res


def model_report():
    """(lines, problems): clean all green; each mutation red on every named check the model decides"""
    names, lines, bad = H.check_names(), [], []
    clean = run_model('')
    if set(clean) | DB_ONLY != set(names) or set(clean) & DB_ONLY:
        bad.append(f'model: decides {sorted(set(clean) ^ (set(names) - DB_ONLY))} differently from the list of checks')
    bad += [f'model: the committed migration is red on {c}' for c, ok in clean.items() if not ok]
    lines.append(f'clean: {sum(clean.values())} of {len(clean)} decided checks pass; decided only on the database: {", ".join(sorted(DB_ONLY))}')
    for u, (extra, _, red) in H.mutations().items():
        decided = [c for c in red if c not in DB_ONLY]
        got = run_model(extra) if decided else {}
        green = [c for c in decided if got[c]]
        bad += [f'model: {u} leaves {c} green' for c in green]
        also = sorted(c for c, ok in got.items() if not ok and c not in red)
        rest = [c for c in red if c in DB_ONLY]
        lines.append(f"{u}: " + '; '.join(filter(None, [f"offline red: {', '.join(c for c in decided if c not in green)}" if decided else '',
                     f"decided only on the database: {', '.join(rest)}" if rest else '', f"also red: {', '.join(also)}" if also else ''])))
    return lines, bad


# ------------------------------------------------------------------------------------------------ static rules
def written_tables(files):
    out = set()
    for p, t in files.items():
        if '/harness-4294-' in p or '/race-4294-' in p:
            t = re.sub(r'--[^\n]*', '', t)
            out |= {m.group(1) for m in re.finditer(r'(?:\bINSERT\s+INTO|(?<!DO )(?<!KEY )\bUPDATE|\bDELETE\s+FROM|\bDROP\s+TABLE|\bALTER\s+TABLE)\s+' + H1.TABLE, t)}
    return out


# pg_temp.tool (T1's helper, pinned by H1_PINS, has run on the test database): k is read outside the subquery that reads t_fx
SCOPE_OK = ('pg_temp.tool: k is a variable and an unqualified column of t_fx',)
BASE_COLUMNS = S.migration_columns(os.path.join(M.REPO, 'supabase', 'migrations'))


def static_problems(files, readme=None):
    bad = []
    for p, t in files.items():
        if p.endswith('.sql'):
            got, n = S.problems(p, t, BASE_COLUMNS)
            got = [g for g in got if not any(x in g for x in SCOPE_OK)]
            bad += got + ([f'{p}: the collision scan read no body'] if n == 0 and '/postcheck-' not in p else [])
    mig, rb = files[M.MIG], files[f'{REL}/rollback-{V}.sql']
    readme = M.rd(README) if readme is None else readme
    for fn, s in M.NEW.items():
        if mig.count(s) != 1:
            bad.append(f'migration: {fn} is not the generated statement, once')
        head = f'FUNCTION public.{fn}('
        acl = [l for l in mig.split('\n') if re.match(r'(REVOKE|GRANT) ', l) and head in l]
        want = ['FROM PUBLIC, anon, authenticated, service_role;'] + (['TO authenticated;'] if fn in M.REPLACED else [])
        if len(acl) != len(want) or not all(a.endswith(w) for a, w in zip(acl, want)):
            bad.append(f'migration: grants of {fn}: {acl}')
    made = re.findall(r'(?m)^CREATE (?:OR REPLACE )?(FUNCTION|TABLE|INDEX|TRIGGER|POLICY|VIEW) (?:public\.)?(\w+)', mig)
    if sorted(n for k, n in made if k == 'FUNCTION') != sorted(M.NEW) or [n for k, n in made if k == 'TABLE'] != ['cloud_deal_history'] or {k for k, _ in made} - {'FUNCTION', 'TABLE', 'INDEX'}:
        bad.append(f'migration: creates {made}')
    if [l for l in mig.split('\n') if re.match(r'\s*GRANT .* ON (TABLE )?public\.cloud_deal_history', l)] or M.TABLES not in mig:
        bad.append('migration: the history table is not as generated, or is granted')
    # what must not change: the lock order (no feed head in the people functions), and what the desktop is answered
    for fn in ('cloud_upsert_parties', 'cloud_tombstone', '_cloud_deal_history_add'):
        i = mig.find(f'FUNCTION public.{fn}(')
        if '_cloud_todo_take_seq' in mig[i:mig.find('\nREVOKE ALL ON FUNCTION', i)]:
            bad.append(f'{fn}: takes the todo feed head after the deal (lock order)')
    for fn in M.REPLACED:
        ret = lambda s: re.findall(r"RETURN [^;]*;|out := out \|\| [^;]*;", s)
        if ret(M.OLD[fn]) != ret(M.NEW[fn]):
            bad.append(f'{fn}: an answer differs from the body it replaces')
        if M.OLD[fn] not in rb:
            bad.append(f'rollback: does not put {fn} back byte for byte')
    if mig.count('REMOVED-PERSON:begin') != 2 or mig.count('REMOVED-PERSON:end') != 2 or 'REMOVED-PERSON' not in readme:
        bad.append('the removed-person piece is not marked twice in the migration and named in the README')
    # the parts of a person: every part but role, primary and notes is hidden when withheld; each identity field alone
    if set(M.PARTS['party']) - set(M.IDENTITY) != {'role', 'is_primary', 'notes'} or any(M.PARTS['party'][p] != [f] for p, f in (('name', 'display_name'), ('company', 'company'), ('emails', 'emails'), ('phones', 'phones'))):
        bad.append('parts: a part of a person is neither hidden when withheld nor known to be harmless, or an identity field is not alone in its part')
    if mig.count(M.IDENTITY_SQL) != 3 or re.search(r"v_meta[^;]*'at', v_at", mig):
        bad.append('migration: the withheld list is not used three times, or part_meta names a clock "at"')
    if 'must require deal_history' not in mig or 'must require `deal_history`' not in readme or 'DOES NOT ARBITRATE' not in mig or 'does not arbitrate' not in readme:
        bad.append('the two written rules (deal_edits requires deal_history; records, does not arbitrate) are not in the migration and the README')
    bad += [f'{fn}: writes the outcome {o}, which is for later phases' for fn, s in M.NEW.items() for o in ('added', 'lost', 'held') if f"'{o}'" in s]
    # the deleting statements: the purge takes rows in id order and skips held ones; the withheld erase takes them in id order and waits
    purge = M.NEW['_cloud_deal_history_purge'] if M.NEW['_cloud_deal_history_purge'] in mig else mig[mig.index('FUNCTION public._cloud_deal_history_purge()'):]
    purge = purge[:purge.index('$fn$;')]
    if purge.count('DELETE FROM') != 3 or purge.count(M.PURGE_ORDER) != 3:
        bad.append('purge: a DELETE does not take its rows in id order with SKIP LOCKED')
    if M.PARTY_ERASE.count('ORDER BY x.id FOR UPDATE)') != 2 or 'SKIP LOCKED' in M.PARTY_ERASE:
        bad.append('withheld erase: rows are not taken in id order, or held rows are left')
    # one version
    disk = [f for f in os.listdir(os.path.join(M.REPO, 'supabase', 'migrations')) if f.endswith(f'_{M.NAME}.sql')]
    if disk not in ([], [f'{V}_{M.NAME}.sql']):
        bad.append(f'version: the migrations folder holds {disk}')
    if set(re.findall(r"m\.version (?:>=|=|>|<=) '(\d+)'", mig + rb + files[f'{REL}/postcheck-{V}.sql'])) != {V, M.RANGE_END}:
        bad.append('version: a ledger check names another version')
    pc = '\n'.join(l for l in files[f'{REL}/postcheck-{V}.sql'].split('\n') if not l.startswith('--'))
    bare = re.sub(r"'(?:[^']|'')*'", "''", pc)
    if bare.count(';') != 1 or not bare.startswith('SELECT ') or re.search(r'\b(INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|GRANT|REVOKE|DO|SET|INTO|LOCK)\b', bare):
        bad.append('post-check: not one read-only SELECT')
    # the calls
    committed = f"('mig', {H.arr(M.statements(M.MIGRATION), '$m$')})"
    for p, t in files.items():
        if ('/harness-4294-' in p or '/race-4294-' in p) and 'COMMITS' not in p:
            if t.count(f"SET LOCAL statement_timeout = '{H.TIMEOUT_S}s';") != 1 or H.GUARD not in t or 'COMMIT' in re.sub(r'ON COMMIT DROP|COMMITTED', '', H1.harness_own(t)):
                bad.append(f'{p}: no {H.TIMEOUT_S} s limit, no test-database guard, or a COMMIT')
            if not t.rstrip().endswith('$;') or 'ANSWER %' not in t:
                bad.append(f'{p}: does not end in the answer RAISE')
        if '/harness-4294-' in p:
            bad += G97.pg_temp_problems(p, t)
            if t.count(committed) != 1 or t.count('applied := pg_temp.run((SELECT') != t.count('CREATE FUNCTION pg_temp.u_'):
                bad.append(f'{p}: a unit does not apply the committed migration first')
            for m in re.finditer(r'(?s)CREATE FUNCTION (pg_temp\.\w+)\([^)]*\)[^$]*?LANGUAGE sql[^$]*?\$h\$(.*?)\$h\$', H1.harness_own(t)):
                if re.search(r'cloud_deal_history|deal_history|[^\']part_meta', m.group(2)):
                    bad.append(f'{p}: LANGUAGE sql helper {m.group(1)} names an object the migration adds')
    # the committed fixture: its two files end in one SELECT, hold every refusal once per place, and no transaction statement
    marks = {'setup': ['minute', 'hour', 'ledger', 'switch', 'other', 'deals', 'slow', 'unread', 'exists'] + ['call'] * 5 + ['made', 'pick'],
             'down': ['found', 'off', 'left_by_off'] + ['one'] * len(RC.DELETES) + ['empty'], 'a2': ['fixture', 'late'], 'a3': ['fixture', 'late'], 'state': []}
    for k, f in RC.FILES.items():
        t = files[f'{REL}/{f}']
        if re.findall(r'/\*RACE:(\w+)\*/', t) != marks[k]:
            bad.append(f'{f}: its refusals are not {marks[k]}')
        code = re.sub(r"'(?:[^']|'')*'|--[^\n]*", '', t)
        if H.GUARD not in t or re.search(r'(?im)^\s*(BEGIN|COMMIT|ROLLBACK|END)\s*;', re.sub(r'(?s)\$(\w*)\$.*?\$\1\$', '', t)) or re.search(r'\bnow\(\)\s*[-<>]|\bORDER BY (gen_random|\w+\.id\b)', code.replace(M.NEW['cloud_upsert_parties'], '').replace('ORDER BY d.id, p.id LIMIT 1', '')) and k != 'a3':
            bad.append(f'{f}: no test-database guard, a transaction statement, or a check that rests on now() moving or on the order of random ids')
        if k in ('setup', 'down') and not re.search(r"\$race\$;\nSELECT jsonb_build_object\('race', '\w+ done'.*\) AS answer;\n$", t):
            bad.append(f'{f}: does not end in its one answer row')
    if M.md5(files[f'{REL}/race-4294-a-people.sql']) != '713f09c1aa12cf149a5eee19bf8b0b49' or M.md5(files[f'{REL}/race-4294-b-todo.sql']) != 'ba74fd6ff3491ac0a0ef38b266979583':
        bad.append('the reviewed files race a and b moved')
    if M.MIG_MD5 != '5e61c14004f18e3808b4b19a33ed813f':
        bad.append('the migration moved: it is applied and frozen')
    names = H.check_names()
    if len(set(names)) != len(names):
        bad.append('duplicate check names')
    bad += [f'{u}: names a check that does not exist: {c}' for u, (_, _, red) in H.mutations().items() for c in red if c not in names]
    bad += [f'no mutation turns {c} red' for c in names if c not in UNMUTATED and not any(c in r for _, _, r in H.mutations().values())]
    sec = readme.split(SECTION, 1)[1].split('\n## ', 1)[0] if SECTION in readme else ''
    bad += [f'README: the section "{SECTION}" does not name {t}' for t in sorted(written_tables(files)) if t.replace('public.', '') not in sec]
    return bad


# checks no mutation names, and why (README, "Checks without their own mutation")
UNMUTATED = {'T_applied', 'T_script_ran', 'C_rerun_refused', 'C_rb_runs'}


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


def judge(text, only=None, live=True):
    """live=False: without the comparison of what was in effect (only for the selftest, which shows what that would accept)"""
    names, muts = H.check_names(), H.mutations()
    calls, bad = answers(text)
    if any(re.search(r'\bHTTP 200\b', l) and MARK not in l for l in text.split('\n')):
        bad.append('HTTP 200 in the saved answers: a call COMMITTED. Stop and report')
    for call in [only] if only else list(H.CALLS):
        units = calls.get(call, {}).get('units')
        if not isinstance(units, dict):
            bad.append(f'{call}: no answer')
            continue
        for u in ['clean'] + H.CALLS[call][0]:
            got = units.get(u)
            if not isinstance(got, dict):
                bad.append(f'{call} {u}: {str(got)[:200]}')
                continue
            if live and got.get('T_applied') == 'PASS':
                want = H.LIVE_CLEAN if u == 'clean' else H.expected_live(*muts[u][:2])
                have = got.get('live') if isinstance(got.get('live'), dict) else {}
                for k in sorted(set(want) | set(have)):
                    if k not in have or have[k] != want.get(k):
                        note = ' = the committed one: THE MUTATION IS NOT IN EFFECT' if u != 'clean' and k in have and have[k] == H.LIVE_CLEAN.get(k) else ''
                        bad.append(f'{call} {u}: live {k} is {str(have.get(k, "missing"))[:120]}{note}, expected {str(want.get(k))[:120]}')
            if u == 'clean':
                bad += [f'{call} clean: {c} {str(got.get(c, "missing"))[:200]}' for c in names if got.get(c) != 'PASS']
            else:
                if got.get('T_applied') != 'PASS':
                    bad.append(f'{call} {u}: the variant did not apply ({str(got.get("T_applied"))[:120]})')
                bad += [f'{call} {u}: {c} ' + ('stayed green (not a control)' if got.get(c) == 'PASS' else 'missing') for c in muts[u][2] if got.get(c) in ('PASS', None)]
    return bad


def collision_plants():
    """(name, file, old, new, words): the faults as a real PostgreSQL meets them, put into the generated text"""
    s0 = f"{REL}/{H.CALLS['s0'][1]}"
    dec = 'v_hist boolean; v_before jsonb; v_meta jsonb;'
    return [('M_scope_column: the variable k beside the column k of t_sql', s0, [('SELECT q.v FROM pg_temp.t_sql q WHERE q.k =', 'SELECT v FROM pg_temp.t_sql WHERE k ='), ('kept bigint;', 'k bigint;')], 'k is a variable and an unqualified column of t_sql'),
            ('M_scope_alias: a record w beside the alias w', M.MIG, [('        ' + dec, '        w record; ' + dec)], 'public.cloud_upsert_deal: w is a variable and a table alias'),
            ('M_scope_nested: the same inside the quoted statements of a call', s0, [('        ' + dec, '        w record; ' + dec)], 'public.cloud_upsert_deal: w is a variable and a table alias')]


def static_plants():
    base = all_files()
    rk = f'{REL}/rollback-{V}.sql'
    s0 = f"{REL}/{H.CALLS['s0'][1]}"
    sub = lambda k, old, new: {**base, k: M.edit(base[k], old, new, 'plant')}
    take = "      PERFORM public._cloud_todo_take_seq(v_uid, 0);\n"
    return [('the people function takes the feed head', sub(M.MIG, "      v_hist := v_on AND cur.version > 0;\n", take + "      v_hist := v_on AND cur.version > 0;\n"), None, 'lock order'),
            ('a new function executable by signed-in users', sub(M.MIG, 'GRANT EXECUTE ON FUNCTION public.cloud_upsert_deal(uuid, jsonb) TO authenticated;\n',
             'GRANT EXECUTE ON FUNCTION public.cloud_upsert_deal(uuid, jsonb) TO authenticated;\nGRANT EXECUTE ON FUNCTION public._cloud_deal_history_purge() TO authenticated;\n'), None, 'grants of _cloud_deal_history_purge'),
            ('the history table granted', sub(M.MIG, M.CRON, 'GRANT SELECT ON TABLE public.cloud_deal_history TO authenticated;\n' + M.CRON), None, 'is granted'),
            ('the rollback forgets a function', sub(rk, M.OLD['cloud_tombstone'], ''), None, 'put cloud_tombstone back'),
            ('a call with a COMMIT', sub(s0, H.GUARD, H.GUARD + 'COMMIT;\n'), None, 'COMMIT'),
            ('a call without the test-database guard', sub(s0, H.GUARD, ''), None, 'guard'),
            ('a pg_temp function called with too many arguments', sub(s0, "s0 := pg_temp.script('AG', false);\n  -- the migration", "s0 := pg_temp.script('AG', false, 1);\n  -- the migration")
             if base[s0].count("s0 := pg_temp.script('AG', false);\n  -- the migration") == 1 else {**base, s0: base[s0].replace("pg_temp.script('AG', false)", "pg_temp.script('AG', false, 1)", 1)}, None, 'pg_temp.script'),
            ('part_meta names a clock "at"', sub(M.MIG, "jsonb_build_object(r.part, " + M.PART_META, "jsonb_build_object(r.part, " + M.PART_META.replace("'received_at', v_at", "'at', v_at")), None, 'names a clock'),
            ('the withheld list used twice only', sub(M.MIG, f"    IF v_hide AND r.part = ANY ({M.IDENTITY_SQL})", "    IF v_hide AND r.part = 'name'"), None, 'not used three times'),
            ('a README without the rule for deal_edits', base, M.rd(README).replace('must require `deal_history`', 'x'), 'two written rules'),
            ('a purge DELETE without its order', sub(M.MIG, "AND x.received_at < v_cut       /*PURGE:copy*/\n     " + M.PURGE_ORDER, "AND x.received_at < v_cut       /*PURGE:copy*/);"), None, 'in id order with SKIP LOCKED'),
            ('the setup without its check for the other kit', {**base, f"{REL}/{RC.FILES['setup']}": base[f"{REL}/{RC.FILES['setup']}"].replace('/*RACE:other*/', '')}, None, 'its refusals are not'),
            ('the teardown with one count less', {**base, f"{REL}/{RC.FILES['down']}": base[f"{REL}/{RC.FILES['down']}"].replace('/*RACE:one*/', '', 1)}, None, 'its refusals are not'),
            ('a race file with a COMMIT', {**base, f"{REL}/{RC.FILES['setup']}": base[f"{REL}/{RC.FILES['setup']}"] + 'COMMIT;\n'}, None, 'transaction statement'),
            ('a README that leaves out a table', base, M.rd(README).replace('cloud_removed_installs', 'x').replace('cloud_deal_parties', 'x'), 'does not name')]


def selftest(green_ok=False):
    names, muts, wrong = H.check_names(), H.mutations(), 0

    def say(ok, what):
        nonlocal wrong
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what)
    lv = lambda u: H.LIVE_CLEAN if u == 'clean' else H.expected_live(*muts[u][:2])
    good = {c: {'clean': {**{n: 'PASS' for n in names}, 'live': lv('clean')}, **{u: {**{n: 'FAIL: x' if n in muts[u][2] else 'PASS' for n in names}, 'live': lv(u)} for u in g}} for c, (g, _) in H.CALLS.items()}
    wrap = lambda calls, m=M.MIG_MD5: ''.join(json.dumps({'message': f'ERROR: P0001: {MARK} ' + json.dumps({'meta': {'call': c, 'migration_md5': m}, 'units': u})}) + '\nHTTP 400\n' for c, u in calls.items())
    c1, u1 = 'c1', H.CALLS['c1'][0][0]
    but = lambda c, u, v: {**good, c: {**good[c], u: v}}
    for what, text, only, red in [
            ('a good answer', wrap(good), None, False), ('s0 alone, as s0', wrap({'s0': good['s0']}), 's0', False), ('s0 alone, as every call', wrap({'s0': good['s0']}), None, True),
            ('another migration md5', wrap(good, '0' * 32), None, True), ('a clean check red', wrap(but('c2', 'clean', {**good['c2']['clean'], 'C_removed_copy': 'FAIL: x'})), None, True),
            ('a mutation that stays green', wrap(but(c1, u1, {**{n: 'PASS' for n in names}, 'live': lv(u1)})), None, not green_ok),
            ('a variant that did not apply', wrap(but(c1, u1, {**good[c1][u1], 'T_applied': 'FAIL: ERR'})), None, True), ('a unit errored', wrap(but(c1, u1, 'ERROR 42601 x')), None, True),
            ('a check missing', wrap(but(c1, 'clean', {**{n: 'PASS' for n in names[1:]}, 'live': lv('clean')})), None, True), ('HTTP 200', wrap(good) + 'HTTP 200\n', None, True), ('no answer', 'HTTP 400', None, True),
            ('the same call twice', wrap(good) + wrap({'s0': good['s0']}), None, True)]:
        say(bool(judge(text, only)) == red, f'judge: {what}')
    one = [(c, u, n) for c, (g, _) in H.CALLS.items() for u in g for n in muts[u][2]]
    say(all(judge(wrap(but(c, u, {**good[c][u], n: 'PASS'}))) for c, u, n in one), f'judge: each named check alone staying green is caught ({len(one)} plants)')
    # a mutation that silently does not apply: the named checks are red for some other reason, what is live is the committed state
    every = [(c, u) for c, (g, _) in H.CALLS.items() for u in g]
    silent = {(c, u): wrap(but(c, u, {**good[c][u], 'live': lv('clean')})) for c, u in every}
    say(all('THE MUTATION IS NOT IN EFFECT' in ' '.join(judge(t)) for t in silent.values()), f'MUTATION APPLIED J_not_in_effect: + units.<name>.live = the committed state, each of the {len(every)} units: the judge refuses all')
    say(not any(judge(t, live=False) for t in silent.values()), 'judge: without that comparison every one of these answers would pass (what the kit could not see before)')
    other = {k: '0' * 32 for k in M.NEW}
    say(all(judge(wrap(but(c, u, {**good[c][u], 'live': {**lv(u), **{k: '0' * 32 for k in M.NEW if lv(u)[k] != H.LIVE_CLEAN[k]}}}))) for c, u in every if any(lv(u)[k] != H.LIVE_CLEAN[k] for k in M.NEW)),
        'judge: a body that differs, but not into the expected one, is refused')
    say(bool(judge(wrap(but('c2', 'clean', {**good['c2']['clean'], 'live': {**lv('clean'), **other}})))) and bool(judge(wrap(but(c1, u1, {k: v for k, v in good[c1][u1].items() if k != 'live'})))),
        'judge: a clean unit with other bodies, and a unit without the live values, are refused')
    # every mutation applied: the line it puts there, or the line it takes away
    base = set((M.MIGRATION + M.ROLLBACK).replace('\nCREATE FUNCTION', '\nCREATE OR REPLACE FUNCTION').split('\n'))
    for u, (extra, rb, _) in muts.items():
        text = extra or rb
        fn = re.search(r'CREATE OR REPLACE FUNCTION public\.(\w+)', extra)
        ref = M.or_replace(M.NEW[fn.group(1)]) if fn else M.ROLLBACK
        new = [l for l in text.split('\n') if l.strip() and l not in base]
        lost = [l for l in ref.split('\n') if l.strip() and l not in text.split('\n')] if fn or not extra else []
        say(text != ref and bool(new or lost or text.split('\n') != ref.split('\n')), f"MUTATION APPLIED {u}: " + (f'+ {new[0].strip()[:90]}' if new else f'- {lost[0].strip()[:90]}' if lost else '(lines moved)'))
    lines, bad = model_report()
    print('\n'.join('model  ' + l for l in lines))
    say(not bad, 'model: clean green, every decided mutation red' + ''.join(f'\n    {b}' for b in bad))
    for what, files, readme, words in static_plants():
        got = static_problems(files, readme)
        say(any(words in g for g in got), f'static: {what}: {got[:1]}'[:190])
    # the two-session sitting: the ten answers a local PostgreSQL 18 gave (race-answers-sample.txt), then each fault planted in them
    sample = M.rd(f'{REL}/race-answers-sample.txt')
    say(not R.judge(sample), 'race judge: the sample passes')
    a = R.answers(sample)
    join = lambda xs: '\n'.join(('' if ' ' in n else f'RACE-{n}-ANSWER ') + json.dumps(x) for n, x in xs)
    put = lambda i, **k: join([(n, {**x, **k} if j == i else x) for j, (n, x) in enumerate(a)])
    more = lambda i, t, d: put(i, counts={**a[i][1]['counts'], t: a[i][1]['counts'][t] + d})
    # the same answers as the sender and the SQL tool write them: a body per call, compact, indented or wrapped
    http = lambda dump, box: '\n'.join('kt-sql: sent\n' + dump(box([{'answer': x}]) if ' ' in n else {'message': f'Failed to run sql query: ERROR:  P0001: RACE-{n}-ANSWER {json.dumps(x)}\nCONTEXT:  PL/pgSQL function inline_code_block line 9 at RAISE\n'}) for n, x in a)
    tight = lambda v: json.dumps(v, separators=(',', ':'))
    for what, t in [('compact bodies', http(tight, lambda v: v)), ('indented bodies', http(lambda v: json.dumps(v, indent=2), lambda v: v)),
                    ('rows inside a result text', http(tight, lambda v: {'result': 'Below is the result.\n<data>\n' + tight(v) + '\n</data>'}))]:
        say(not R.judge(t), f'race judge: {what}: passes')
        say(bool(R.judge(t.replace('40P01', 'ok'))), f'MUTATION APPLIED J_race: {what}, no deadlock in 3a: refused')
    for what, t in [('first state read: a count of 3.1 s', put(0, census_s=3.1)), ('first state read: no census time', put(0, census_s=None)),
                    ('3a: b went on with another status', put(7, status='applied')), ('3a: b went on without waiting', put(7, waited_s=0.0)), ('3a: the stopped side reports a save', put(6, saved='applied'))]:
        say(bool(R.judge(t)), f'MUTATION APPLIED J_race: {what}: refused')
    say(not R.judge(put(0, census_s=3)), 'race judge: a first count of 3 s passes')
    for what, t in [('an account of a two-session fixture left', put(9, race_accounts=['race-x@example.test'])), ('a table that could not be read', put(0, unread=['auth.x'])), ('first state read not clean', put(0, clean=False)), ('last state read not clean', put(9, clean=False, rows={'public.users.id': 1})), ('the switch left on', put(9, deal_history=True)),
                    ('a row too many after the teardown', more(9, 'auth.users', 1)), ('the setup added two rows somewhere', more(1, 'public.cloud_deals', 1)), ('a deadlocked', put(2, t='40P01')),
                    ('a kept no history', put(2, history_rows=0)), ('b did not wait', put(3, waited_s=0.0)), ('2a deadlocked: the real order is wrong', put(4, t='40P01', saved=None)),
                    ('2a: nobody waited', put(4, someone_waited=False)), ('2a ran on another body', put(4, body='0' * 32)), ('3a: no deadlock, the pair is blind', put(6, t='ok', saved='applied')),
                    ('3a: the wrong order not in effect', put(6, body=M.NEW_MD5['cloud_upsert_parties'])), ('3a: both sides stopped', put(7, t='40P01')), ('an answer missing', join(a[:8])),
                    ('the teardown before the last pair', join(a[:6] + [a[8]] + a[6:8] + [a[9]]))]:
        say(bool(R.judge(t)), f'MUTATION APPLIED J_race: {what}: refused')
    say(not R.judge(join([*a[:6], ('3A', {**a[6][1], 't': 'ok', 'saved': 'applied'}), ('B', {**a[7][1], 't': '40P01', 'status': None}), *a[8:]])), 'race judge: PostgreSQL stopping b instead of 3a passes')
    for what, p, subs, words in collision_plants():
        t = files0 = all_files()[p]
        for old, new in subs:
            if old not in t:
                raise SystemExit(f'{what}: the mutation did not apply')
            t = t.replace(old, new)
        line = next(l for l, o in zip(t.split('\n'), files0.split('\n')) if l != o)
        got = static_problems({**all_files(), p: t})
        say(any(words in g for g in got), f'MUTATION APPLIED {what}: + {line.strip()[:80]}; red: ' + next((g.split("/")[-1] for g in got if words in g), 'NOTHING'))
    print(f'checks per unit: {len(names)}; mutations: {len(muts)}; calls: {len(H.CALLS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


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
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'{len(files)} generated files match; static rules OK')
        return 1 if bad else 0
    if cmd == 'bodies':
        for fn in M.NEW:
            print(f"{fn:28} {M.OLD_MD5.get(fn, 'new'):33} -> {M.NEW_MD5[fn]}")
        print(f'migration file {M.MIG_MD5}; rollback {M.md5(M.ROLLBACK)}')
        return 0
    if cmd == 'sends':
        for p in [f'{REL}/{f}' for _, f in H.CALLS.values()] + list(H.race_files()) + list(R.files()) + [f'{REL}/apply-{V}.sql', f'{REL}/postcheck-{V}.sql', f'{REL}/rollback-{V}.sql']:
            print(f'{M.md5(files[p])}  {len(files[p].encode()):7}  {p}')
        return 0
    if cmd == 'footprint':
        print('\n'.join(sorted(written_tables(files))))
        return 0
    if cmd == 'model':
        lines, bad = model_report()
        print('\n'.join(lines + bad))
        return 1 if bad else 0
    if cmd == 'judge' and len(argv) in (3, 4) and (len(argv) == 3 or argv[3] in H.CALLS):
        only = argv[3] if len(argv) == 4 else None
        text = open(argv[2], encoding='utf-8').read()
        for c, a in answers(text)[0].items():
            print(f"{c}: total_s {a['meta'].get('total_s')}; unit_ms {json.dumps(a['meta'].get('unit_ms'))}")
        bad = judge(text, only)
        print('\n'.join([f"{only or 'BACKLOG-4294 phase 1 controls'}: RED, {len(bad)} problem(s)"] + bad) if bad else 's0: structure OK' if only == 's0' else 'BACKLOG-4294 phase 1 controls: OK')
        return 1 if bad else 0
    if cmd == 'race' and len(argv) == 3:
        bad = R.judge(open(argv[2], encoding='utf-8').read())
        print('\n'.join(['BACKLOG-4294 two sessions: RED'] + bad) if bad else 'BACKLOG-4294 two sessions: OK')
        return 1 if bad else 0
    if cmd == 'selftest':
        return selftest('--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    sys.exit(main(sys.argv))
