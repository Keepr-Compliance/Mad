#!/usr/bin/env python3
"""BACKLOG-4293 P4: the proof that the group rule holds in the report datasets and in the AI team tools' readers, as
rolled-back hosted-test calls (WRITTEN, NOT SENT). For a database that HOLDS phases 1 and 2 (20261230100000, 20261230110000).
It changes no product object: there is no migration here.

Writes (python3 -I gen_p4.py):
  harness-4293p4-s0-pins.sql            read-only: bodies, policies, roles, ledger
  harness-4293p4-controls-{1..4}.sql    the truth tables and the mutation controls
  harness-4293p4-cost.sql               the readers' times at 2,194 deals
  manifest.txt                          the files in send order, their md5 and units

  python3 -I gen_p4.py                  write the files
  python3 -I gen_p4.py check            regenerate in memory; fail if a written file differs or a static rule is red
  python3 -I gen_p4.py footprint        what the calls write and lock, for the send note
  python3 -I gen_p4.py judge <saved file> [call]    verdict on the saved answers (all calls, or one call's file alone)
  python3 -I gen_p4.py selftest [--control-green-ok]

Structure, judge and static rules follow ../backlog-4293/gen_p2.py; helpers, pins and texts are imported from the P1, P2 and
BACKLOG-4276 generators, not retyped. The truth table comes from a model of the owner's rules (sees() below), checked at
generation time against P2's model for every pair both know. It is not evidence until the calls are sent and judged.
"""
import functools
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'backlog-4293'))
sys.path.insert(1, os.path.join(HERE, '..', 'backlog-4276'))
sys.path.insert(2, os.path.join(HERE, '..', 'backlog-4263-sync2-t'))
import gen_p2 as P2  # noqa: E402
import gen_t2 as G2  # noqa: E402
import gen_t5 as G5  # noqa: E402
import harness_t1 as H1  # noqa: E402
import harness_t2 as H2  # noqa: E402
import call_shape  # noqa: E402
G1 = P2.G1

md5, lit, rd, edit, arr = G1.md5, G1.lit, G1.rd, G1.edit, P2.arr
REPO = G1.REPO
REL = 'supabase/tests/backlog-4293-p4'
MD = 'supabase/migrations/'
MARK = 'GROUPS4-ANSWER'
TIMEOUT = '30s'
SKIP_AFTER_S = 22        # a unit does not start after this many seconds of its call
CELL_SKIP_S = 24         # a timed cell of the cost call does not start after this
NEEDS = [G1.Q30, G1.V, P2.V]    # q30, P1, P2: in the ledger


def pick(text, names):
    """the named helper functions of a sibling kit, each verbatim, in that kit's order"""
    out = {}
    for m in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\(.*?\$h\$;\n', text, re.S):
        if m.group(1) in names:
            out[m.group(1)] = m.group(0)
    if set(out) != set(names):
        raise SystemExit(f'helpers not found: {set(names) - set(out)}: STOP')
    return ''.join(out.values())


def last_def(f, name):
    """a function statement as a migration wrote it (through the line that closes its body)"""
    t = rd(MD + f)
    i = t.index(f'CREATE OR REPLACE FUNCTION public.{name}(')
    tag = re.search(r'AS (\$\w*\$)', t[i:]).group(1)
    j = t.index('\n' + tag + ';\n', i)
    return t[i:j + len(tag) + 2] + '\n'


def body_of(stmt):
    tag = re.search(r'AS (\$\w*\$)', stmt).group(1)
    a = stmt.index('AS ' + tag) + 3 + len(tag)
    return stmt[a:stmt.index(tag + ';', a)]


# ================================================================================================ the texts and pins under proof
RM_SIG = G1.RM_SIG
RS_SIG = 'public.broker_report_submissions_rows(uuid,uuid,text,uuid,timestamptz,timestamptz,text,integer,integer)'
F3513 = '20261112200000_backlog_3513_broker_report_definitions.sql'
STMT = {'rows_multi': last_def('20261229100000_backlog_4276_submissions_rows_linear.sql', 'broker_report_submissions_rows_multi'),
        'rows_single': last_def(F3513, 'broker_report_submissions_rows'),
        'report_scope': last_def(F3513, 'broker_report_scope'),
        'org_report_scope': last_def('20261108190000_backlog_3511_broker_report_readers.sql', 'org_report_scope'),
        'visible': last_def('20261220190000_backlog_4276_team_visible_linear.sql', '_mcp_team_visible')}
LEVEL = {n: last_def(F3513, n) for n in ('_broker_report_level', '_broker_report_member_role')}
assert md5(body_of(STMT['rows_multi'])) == G1.PINNED[RM_SIG]
assert md5(body_of(STMT['report_scope'])) == G1.PINNED['public.broker_report_scope(uuid,uuid)']
assert md5(body_of(STMT['org_report_scope'])) == G1.PINNED['public.org_report_scope(uuid)']
assert md5(body_of(STMT['rows_single'])) == '922f977f729dd92cfcea89e51fc412ae'     # the pre-pin of 20261114100000
assert md5(body_of(STMT['visible'])) == 'd0e2e1b659b4f320512a047309d020c6'         # the post-check of 20261220190000

# signature -> (md5 of prosrc, owner, SECURITY DEFINER): every function on the way from a report or a team tool to a row
PINS = {RM_SIG: (G1.PINNED[RM_SIG], 'postgres', False), RS_SIG: (md5(body_of(STMT['rows_single'])), 'postgres', False),
        'public._broker_report_level(uuid)': (md5(body_of(LEVEL['_broker_report_level'])), 'postgres', True),
        'public._broker_report_member_role(uuid,uuid)': (md5(body_of(LEVEL['_broker_report_member_role'])), 'postgres', True)}
PINS.update({k: (v, 'postgres', True) for k, v in G1.PINNED.items() if k != RM_SIG})
PINS.update({P2.SET_SIGS[n]: (v, 'postgres', True) for n, v in P2.SET_PINS.items()})
PINS.update({G1.SIGS[n]: (v, 'postgres', G1.Q.SECDEF[n]) for n, v in G1.PINS.items()})
for _fn, (_sig, _owner, _sec, *_rest) in G2.FACTS.items():
    PINS[_sig] = (md5(body_of(STMT['visible'])) if _fn == '_mcp_team_visible' else G2.POST_PINS[_fn], _owner, _sec)
DEPS = {k: v for k, v in G2.DEP_PINS.items() if k not in PINS}      # what the tools call: body only

# the SELECT and ALL policies of the tables read (permissive policies are ORed: one more would widen every reader)
_ch = lambda t, p, r, s: f'{p}:SELECT:{{{r}}},service_role_full_access_{s}:ALL:{{public}}' if s else f'{p}:SELECT:{{{r}}}'
POLSET = {'transaction_submissions': 'service_role_full_access_submissions:ALL:{public},transaction_submissions_select_public:SELECT:{authenticated}',
          'submission_messages': _ch('', 'message_access_via_submission', 'authenticated', 'messages'),
          'submission_attachments': 'attachment_access_via_submission:SELECT:{authenticated},service_role_full_access_attachments:ALL:{public}',
          'submission_comments': 'comment_access_via_submission:SELECT:{public},service_role_full_access_comments:ALL:{public}',
          'submission_checklists': 'submission_checklists_select:SELECT:{authenticated}',
          'submission_checklist_items': 'submission_checklist_items_select:SELECT:{authenticated}'}
CHILD_POL = {'submission_messages': 'message_access_via_submission', 'submission_attachments': 'attachment_access_via_submission',
             'submission_comments': 'comment_access_via_submission', 'submission_checklists': 'submission_checklists_select',
             'submission_checklist_items': 'submission_checklist_items_select'}
SEL_QUAL_MD5 = 'bb8996a21717fccc45413d5fad8895dc'      # read from the committed apply, pm_comments 305b5dd3 (P2's squeeze)


def polset(t):
    return (f"(SELECT string_agg(p.policyname::text || ':' || p.cmd::text || ':' || p.roles::text, ',' ORDER BY p.policyname::text COLLATE \"C\") FROM pg_catalog.pg_policies p"
            f" WHERE p.schemaname = 'public' AND p.tablename = '{t}' AND p.cmd IN ('SELECT', 'ALL'))")


fn_at = lambda sig, pin: f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {G1.proc(sig)}) IS NOT DISTINCT FROM {lit(pin)}"


def pin_rows():
    rows = [f"    ('ledger {v} present', {G1.ledger(v)})" for v in NEEDS]
    for sig, (pin, owner, sec) in PINS.items():
        n = sig.split('(')[0][7:]
        rows.append(f"    ('{n} body', {fn_at(sig, pin)})")
        rows.append(f"    ('{n} owner and mode', (SELECT pg_catalog.pg_get_userbyid(p.proowner) = '{owner}' AND p.prosecdef = {str(sec).lower()} FROM pg_catalog.pg_proc p WHERE p.oid = {G1.proc(sig)}) IS TRUE)")
    rows += [f"    ('{sig.split('(')[0][7:]} body', {fn_at(sig, pin)})" for sig, pin in DEPS.items()]
    for t, w in POLSET.items():
        rows.append(f"    ('policies on {t}', {polset(t)} IS NOT DISTINCT FROM {lit(w)})")
        rows.append(f"    ('row security on {t}', (SELECT c.relrowsecurity AND pg_catalog.pg_get_userbyid(c.relowner) <> 'mcp_reader' FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('public.{t}')) IS TRUE)")
    rows.append(f"    ('select policy text', {G1.policy_md5('transaction_submissions', 'transaction_submissions_select_public')} IS NOT DISTINCT FROM {lit(SEL_QUAL_MD5)})")
    rows.append(f"    ('select policy reads the sets', {P2.in_form(P2.polq('select'))})")
    for t, n in CHILD_POL.items():
        rows.append(f"    ('{n} asks transaction_submissions', (SELECT p.qual FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = '{t}' AND p.policyname = '{n}') ~ 'transaction_submissions')")
    for t, n in (('transaction_submissions', 'submissions'), ('submission_messages', 'messages'), ('submission_attachments', 'attachments'), ('submission_comments', 'comments')):
        rows.append(f"    ('service policy on {t} asks the service role', (SELECT p.qual FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = '{t}'"
                    f" AND p.policyname = 'service_role_full_access_{n}') ~ 'auth\\.role\\(\\).*service_role')")
    rows += ["    ('mcp_reader does not skip row security', (SELECT NOT r.rolbypassrls AND NOT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader') IS TRUE)",
             "    ('authenticated does not skip row security', (SELECT NOT r.rolbypassrls AND NOT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = 'authenticated') IS TRUE)",
             "    ('mcp_reader has the rights of authenticated, not of postgres', pg_has_role('mcp_reader', 'authenticated', 'USAGE') AND NOT pg_has_role('mcp_reader', 'postgres', 'MEMBER'))"]
    return rows


# ================================================================================================ the fixture's people, groups and deals
ROLE = {('OG', 'AD'): 'admin', ('OG', 'IT'): 'it_admin', ('OG', 'BA'): 'broker', ('OG', 'BB'): 'broker', ('OG', 'BN'): 'broker',
        ('OG', 'SA'): 'agent', ('OG', 'SB'): 'agent', ('OG', 'S2'): 'agent', ('OG', 'SN'): 'agent',
        ('OZ', 'ADZ'): 'admin', ('OZ', 'BZ'): 'broker', ('OZ', 'AZ'): 'agent', ('OX', 'XB'): 'broker', ('OX', 'AX'): 'agent'}
GROUPS = {'GA': ('Group A', {'BA': 'broker', 'SA': 'agent', 'S2': 'agent'}), 'GB': ('Group B', {'BB': 'broker', 'SB': 'agent', 'S2': 'agent'})}   # both in OG
ORGS = ['OG', 'OZ', 'OX']
USERS = [u for _, u in ROLE]
# deal: org, submitter, status, listing, sale, submitted days ago, reviewed days ago, messages, attachments, notes, required items, of them checked
DEALS = {
    'D_SA1': ('OG', 'SA', 'approved', 400000, 510000, 10, 8, 1, 2, 1, 3, 3),
    'D_SA2': ('OG', 'SA', 'submitted', 300000, None, 5, None, 2, 1, 0, 4, 1),
    'D_S21': ('OG', 'S2', 'needs_changes', 350000, None, 6, None, 3, 1, 2, 2, 0),
    'D_SB1': ('OG', 'SB', 'rejected', 600000, None, 9, 4, 4, 3, 1, 2, 2),
    'D_SB2': ('OG', 'SB', 'under_review', 610000, None, 4, None, 5, 0, 0, 5, 1),
    'D_SN1': ('OG', 'SN', 'approved', 700000, None, 12, 11, 6, 1, 1, 1, 0),
    'D_SN2': ('OG', 'SN', 'submitted', 710000, None, 3, None, 7, 2, 0, 3, 2),
    'D_BN1': ('OG', 'BN', 'submitted', 720000, None, 2, None, 8, 1, 1, 2, 1),      # submitted BY a broker in no group
    'D_BA1': ('OG', 'BA', 'submitted', 730000, None, 1, None, 9, 0, 1, 6, 1),      # submitted BY a broker of group A
    'D_UP': ('OG', 'SA', 'uploading', 740000, None, 1, None, 1, 1, 0, 1, 0),
    'E_AZ1': ('OZ', 'AZ', 'approved', 200000, None, 8, 5, 1, 1, 1, 1, 1),
    'E_AZ2': ('OZ', 'AZ', 'submitted', 210000, None, 3, None, 2, 1, 0, 2, 0),
    'E_BZ1': ('OZ', 'BZ', 'submitted', 220000, None, 2, None, 1, 0, 1, 3, 1),
    'X_AX1': ('OX', 'AX', 'submitted', 100000, None, 2, None, 1, 1, 1, 1, 0)}
OPEN = ('submitted', 'resubmitted', 'under_review', 'needs_changes')
KEYS = USERS + ORGS + list(DEALS) + ['H_' + d for d in DEALS] + ['RDEF', 'NX']      # NX: a deal id that names no row
CONN = ['AD', 'IT', 'BA', 'BB', 'BN', 'SA', 'ADZ', 'BZ', 'XB']                         # who holds a team connection (SA became an agent later)
ADMINS = ('admin', 'it_admin')


def sees(v, s, groups=True):
    """may v read a deal of the SAME brokerage submitted by s: the owner's rules (pm_comments 26fee183, 9696b5e1, q40)"""
    org = next(o for o, u in ROLE if u == v)
    role = ROLE[(org, v)]
    if s == v or role in ADMINS:
        return True
    if role != 'broker':
        return False
    if org != 'OG' or not groups:
        return True
    return any(ms.get(v) == 'broker' and s in ms for _, ms in GROUPS.values())


for _v in ('AD', 'IT', 'BA', 'BB', 'BN'):          # P2's model (itself checked against P1's specification) says the same
    for _s in ('SA', 'SB', 'S2', 'SN', 'BN', 'BA'):
        for _g in (True, False):
            assert sees(_v, _s, _g) == P2.pred('OG', _v, _s, _g), (_v, _s, _g)
for _v in ('ADZ', 'BZ'):
    assert sees(_v, 'AZ') and P2.pred('OZ', _v, 'AZ')

org_of = lambda v: next(o for o, u in ROLE if u == v)


def visible(v, groups=True):
    """the deals a reader may give v, in the order of the fixture; an uploading one never"""
    o = org_of(v)
    return [d for d, x in DEALS.items() if x[0] == o and x[2] != 'uploading' and sees(v, x[1], groups)]


# ================================================================================================ expected answers
def want_tool(kind, v, groups=True):
    ds = visible(v, groups)
    if kind == 'TL':
        return {'ids': sorted(ds), 'total': len(ds) or None, 'page': {'returned': len(ds), 'next_cursor': None}}
    if kind == 'TI':
        miss = {d: DEALS[d][10] - DEALS[d][11] for d in ds if DEALS[d][2] in OPEN and DEALS[d][10] > DEALS[d][11]}
        return {'ids': sorted(miss), 'missing': miss, 'page': {'returned': len(miss), 'next_cursor': None}}
    st = {}
    for d in ds:
        st[DEALS[d][2]] = st.get(DEALS[d][2], 0) + 1
    days = sorted(DEALS[d][5] - DEALS[d][6] for d in ds if DEALS[d][2] in ('approved', 'rejected'))
    n = len(days)
    med = None if not n else days[n // 2] if n % 2 else (days[n // 2 - 1] + days[n // 2]) / 2
    vol = [DEALS[d][4] or DEALS[d][3] for d in ds if DEALS[d][2] == 'approved']
    agents = []
    for s in sorted({DEALS[d][1] for d in ds}, key=lambda s: (-sum(DEALS[d][1] == s for d in ds), KEYS.index(s))):
        mine = [DEALS[d][2] for d in ds if DEALS[d][1] == s]
        agents.append([s, len(mine), mine.count('approved'), mine.count('rejected'), mine.count('needs_changes'),
                       sum(x in ('submitted', 'resubmitted', 'under_review') for x in mine)])
    return {'total': len(ds), 'by_status': st, 'volume': sum(vol) if vol else None, 'median': med, 'agents_total': len(agents), 'by_agent': agents}


def want_get(v, d):
    if d not in visible(v):
        return {'error': 'not_found'}
    _, s, st, _, _, _, _, m, a, n, req, ok = DEALS[d]
    notes = n if ROLE[(org_of(v), v)] in ('broker', 'admin') or s == v else 0     # the notes policy names broker and admin only (as today)
    return {'id': d, 'status': st, 'messages': m, 'attachments': a, 'notes': notes, 'notes_shown': notes, 'items': req + 1, 'required': req, 'checked': ok,
            'summary': f'{ok} of {req} required items checked by the brokerage'}


# ================================================================================================ the probes: family -> [(check, SQL of the answer part, wanted)]
js = lambda x: lit(json.dumps(x)) + '::jsonb'
REFUSED = 'ERR P0001 Report not found'
RV = {'RM': ['AD', 'IT', 'BA', 'BB', 'BN', 'SA', 'SB', 'S2', 'SN'], 'RS': ['AD', 'IT', 'BA', 'BB', 'BN', 'SA', 'S2'], 'RD': ['AD', 'IT', 'BA', 'BB', 'BN', 'SA']}
TV = ['AD', 'IT', 'BA', 'BB', 'BN']
ZV = {'RM': ['ADZ', 'BZ', 'AZ'], 'RS': ['ADZ', 'BZ', 'AZ'], 'T': ['ADZ', 'BZ']}
OGD = [d for d, x in DEALS.items() if x[0] == 'OG']
OZD = [d for d, x in DEALS.items() if x[0] == 'OZ']
R_CALL = {'RM': lambda v, o: f"pg_temp.rm('{v}', '{o}', NULL, NULL)", 'RD': lambda v, o: f"pg_temp.rm('{v}', '{o}', 'RDEF', NULL)",
          'RS': lambda v, o: f"pg_temp.rs('{v}', '{o}', NULL)"}
T_CALL = {'TL': lambda v, o: f"pg_temp.tt('mcp_team_list_submissions', 'K_{v}', pg_temp.q('{o}') || ', NULL, NULL, NULL, NULL, NULL, NULL')",
          'TI': lambda v, o: f"pg_temp.tt('mcp_team_list_missing_items', 'K_{v}', pg_temp.q('{o}') || ', NULL, NULL')",
          'TR': lambda v, o: f"pg_temp.tt('mcp_team_report', 'K_{v}', pg_temp.q('{o}') || ', NULL, NULL')"}
TG_CALL = lambda v, o, d: f"pg_temp.tt('mcp_team_get_submission', 'K_{v}', pg_temp.q('{o}') || ', ' || pg_temp.q('{d}'))"
TB_CALL = lambda v: f"pg_temp.tt('mcp_team_list_brokerages', 'K_{v}', '')"
PARTS = {'TL': ('ids', 'total', 'page'), 'TI': ('ids', 'missing', 'page'), 'TR': ('total', 'by_status', 'volume', 'median', 'agents_total', 'by_agent')}


def fam_rows(fam, viewers, o, groups=True, tag=''):
    """[(assignment, [(check, got, wanted)])] of one reader over its viewers"""
    out = []
    for v in viewers:
        if fam in R_CALL:
            ds = visible(v, groups)
            out.append((R_CALL[fam](v, o), [(f'{tag}{fam}_{v}_ids', "pg_temp.ks(a -> 'ids')", sorted(ds)), (f'{tag}{fam}_{v}_total', "a -> 'total'", len(ds) or None)]))
        else:
            w = want_tool(fam, v, groups)
            out.append((T_CALL[fam](v, o), [(f'{tag}{fam}_{v}_{p}', f"pg_temp.n_{fam.lower()}(a) -> '{p}'", w[p]) for p in PARTS[fam]]))
    return out


def fam_get(viewers, deals, o, tag=''):
    return [(TG_CALL(v, o, d), [(f'{tag}TG_{v}_{d}', 'pg_temp.n_tg(a)', want_get(v, d))]) for v in viewers for d in deals]


BASE = {}        # key of a stored answer -> its call


def bkey(c):
    """the name under which a call's answer from before any group is stored"""
    k = '.'.join(re.findall(r'\w+', c.replace('pg_temp.', '')))
    assert BASE.setdefault(k, c) == c, k
    return k


@functools.lru_cache(maxsize=None)
def family(fam):
    """the probes of one family. Zero and Before families need the answers stored before any group exists (baseline())"""
    other = [d for d in visible('BA') if DEALS[d][1] == 'SB']        # what the filter "SB" leaves of BA's deals: nothing
    mine = sorted(visible('BA'), key=lambda d: DEALS[d][5])           # BA's deals, newest first
    if fam in R_CALL:
        out = fam_rows(fam, RV[fam], 'OG')
        if fam == 'RM':      # another group's agent named in the filter: nothing, and no total; his own group's agent: his deals
            out += [("pg_temp.rm('BA', 'OG', NULL, 'SB')", [('RM_BA_filter_other_ids', "pg_temp.ks(a -> 'ids')", sorted(other)), ('RM_BA_filter_other_total', "a -> 'total'", len(other) or None)]),
                    ("pg_temp.rm('BA', 'OG', NULL, 'SA')", [('RM_BA_filter_own_total', "a -> 'total'", 2)])]
        if fam == 'RS':
            out += [("pg_temp.rs('BA', 'OG', 'SB')", [('RS_BA_filter_other_ids', "pg_temp.ks(a -> 'ids')", sorted(other)), ('RS_BA_filter_other_total', "a -> 'total'", len(other) or None)])]
        return out
    if fam in T_CALL:
        out = fam_rows(fam, TV, 'OG')
        if fam == 'TL':
            c = "pg_temp.tt('mcp_team_list_submissions', 'K_BA', pg_temp.q('OG') || ', NULL, ARRAY[' || pg_temp.q('SB') || '], NULL, NULL, NULL, NULL')"
            out += [(c, [('TL_BA_filter_other_ids', "pg_temp.n_tl(a) -> 'ids'", sorted(other)), ('TL_BA_filter_other_total', "pg_temp.n_tl(a) -> 'total'", len(other) or None),
                         ('TL_BA_filter_other_page', "pg_temp.n_tl(a) -> 'page'", {'returned': len(other), 'next_cursor': None})])]
            # a status, a first date and a second page: each narrows or cuts the rows BA may read; and what the call log counts
            for name, arg, ds, n in (('status', "', ARRAY[''approved''], NULL, NULL, NULL, NULL, NULL'", [d for d in mine if DEALS[d][2] == 'approved'], None),
                                     ('from', "', NULL, NULL, now() - interval ''7 days'', NULL, NULL, NULL'", [d for d in mine if DEALS[d][5] < 7], None),
                                     ('page2', "', NULL, NULL, NULL, NULL, NULL, ''2'''", mine[2:], len(mine))):
                out += [(f"pg_temp.tt('mcp_team_list_submissions', 'K_BA', pg_temp.q('OG') || {arg})", [(f'TL_BA_{name}_ids', "pg_temp.n_tl(a) -> 'ids'", sorted(ds)),
                         (f'TL_BA_{name}_total', "pg_temp.n_tl(a) -> 'total'", n or len(ds) or None)])]
            out += [(T_CALL['TL'](v, 'OG'), [(f'TL_{v}_logged', f"pg_temp.logged('K_{v}')", len(visible(v)))]) for v in ('BA', 'BN')]
        if fam == 'TI':
            late = [d for d in mine if d in want_tool('TI', 'BA')['ids']][1:]
            out += [("pg_temp.tt('mcp_team_list_missing_items', 'K_BA', pg_temp.q('OG') || ', NULL, ''1''')", [('TI_BA_page2_ids', "pg_temp.n_ti(a) -> 'ids'", sorted(late)),
                     ('TI_BA_page2_page', "pg_temp.n_ti(a) -> 'page'", {'returned': len(late), 'next_cursor': None})])]
        if fam == 'TR':
            out += [("pg_temp.tt('mcp_team_report', 'K_BA', pg_temp.q('OG') || ', now() - interval ''7 days'', NULL')", [('TR_BA_from_total', "pg_temp.n_tr(a) -> 'total'", sum(DEALS[d][5] < 7 for d in mine))])]
        return out
    if fam == 'TG':      # and another group's deal answers byte for byte as an id that names no deal
        return fam_get(TV, OGD, 'OG') + [(f"to_jsonb({TG_CALL('BA', 'OG', 'D_SB1')}::text = {TG_CALL('BA', 'OG', 'NX')}::text)", [('TG_BA_other_group_like_no_deal', 'a', True)])]
    if fam == 'TX':      # refusals, and the brokerage list (it names no deal: the same for every broker of the brokerage)
        out = []
        for v in ('SA', 'XB'):
            calls = {**{k: T_CALL[k](v, 'OG') for k in T_CALL}, 'TG': TG_CALL(v, 'OG', 'D_SA1')}
            out += [(c, [(f'TX_{v}_{k}', f'pg_temp.n_{k.lower()}(a)', {'error': 'not_entitled'} if k == 'TG' else {'ok': False, 'error': 'not_entitled'})]) for k, c in calls.items()]
        out += [(R_CALL['RM']('XB', 'OG'), [('TX_XB_RM', 'a', REFUSED)]), (R_CALL['RS']('XB', 'OG'), [('TX_XB_RS', 'a', REFUSED)]),
                ("pg_temp.team_connect('K_SB', 'SB')", [('TX_SB_connect_refused', "jsonb_build_array(a -> 'view', a -> 'exchange_ok')", ['not_entitled', None])])]
        out += [(TB_CALL(v), [(f'TX_{v}_brokerages', "pg_temp.ks(jsonb_path_query_array(a, '$.result.brokerages[*].organization_id'))", w)]) for v, w in (('BA', ['OG']), ('BN', ['OG']), ('SA', []))]
        return out
    if fam == 'Z':       # the brokerage without groups: the truth table (today's), and every answer byte for byte as before any group existed
        out = []
        for k in ('RM', 'RS'):
            out += fam_rows(k, ZV[k], 'OZ', tag='Z_')
        for k in T_CALL:
            out += fam_rows(k, ZV['T'], 'OZ', tag='Z_')
        out += fam_get(ZV['T'], OZD, 'OZ', tag='Z_')
        return [(c, cs + [('ZE_' + cs[0][0].split('_', 1)[1], f"to_jsonb(a::text = pg_temp.base('{bkey(c)}'))", True)]) for c, cs in out]
    if fam == 'Q':       # the admins of the brokerage WITH groups: every answer byte for byte as before the groups existed
        cs = [R_CALL[k](v, 'OG') for v in ('AD', 'IT') for k in R_CALL] + [T_CALL[k](v, 'OG') for v in ('AD', 'IT') for k in T_CALL] + [TG_CALL(v, 'OG', d) for v in ('AD', 'IT') for d in OGD]
        names = [f'Q_{v}_{k}' for v in ('AD', 'IT') for k in R_CALL] + [f'Q_{v}_{k}' for v in ('AD', 'IT') for k in T_CALL] + [f'Q_{v}_TG_{d}' for v in ('AD', 'IT') for d in OGD]
        return [(c, [(n, f"to_jsonb(a::text = pg_temp.base('{bkey(c)}'))", True)]) for n, c in zip(names, cs)]
    if fam == 'B':       # before any group the group's broker reads the whole brokerage: the groups do the narrowing, not the fixture
        return [(f"pg_temp.j(pg_temp.base('{bkey(c)}'))", [(n, g, w) for n, g, w in cs])
                for v in ('BA', 'BN') for k in (*R_CALL, *T_CALL) for c, cs in fam_rows(k, [v], 'OG', groups=False, tag='B_')]
    raise KeyError(fam)


READERS = ['RM', 'RS', 'RD', 'TL', 'TG', 'TI', 'TR']
BASE_FAMS = ('Z', 'Q', 'B')


def baseline_calls():
    """{key: call}: every call whose answer before any group exists is compared later"""
    for f in BASE_FAMS:
        family(f)
    return BASE


names_of = lambda fams: [n for f in fams for _, cs in family(f) for n, _, _ in cs]


def fam_sql(fam):
    out = f"  -- {fam}\n"
    for c, cs in family(fam):
        out += f"  a := {c};\n" + ''.join(f"  PERFORM pg_temp.eq('{n}', {g}, {js(w)});\n" for n, g, w in cs)
    return out


# ================================================================================================ mutations
FX = '_fx4293p4_'
TOTAL_FN = (f"CREATE OR REPLACE FUNCTION public.{FX}total(p_org uuid)\nRETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$\n"
            "  SELECT count(*) FROM public.transaction_submissions s WHERE s.organization_id = p_org AND s.status <> 'uploading'\n$fn$;\n")
AGENTS_FN = (f"CREATE OR REPLACE FUNCTION public.{FX}agents(p_org uuid)\nRETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$\n"
             "  SELECT count(DISTINCT s.submitted_by) FROM public.transaction_submissions s WHERE s.organization_id = p_org AND s.status <> 'uploading'\n$fn$;\n")
GRANT_FX = lambda n: f'GRANT EXECUTE ON FUNCTION public.{FX}{n}(uuid) TO authenticated;\n'
FN_END = '\n$fn$;\n'
fn_of = lambda stmt: stmt[:stmt.index(FN_END) + len(FN_END)]
AS_READER = lambda stmt: ['GRANT CREATE ON SCHEMA public TO mcp_reader;\n', 'SET ROLE mcp_reader;\n', stmt, 'RESET ROLE;\n', 'REVOKE CREATE ON SCHEMA public FROM mcp_reader;\n']
READER_SIG = lambda n: f'public.{n}(uuid,jsonb)'


def mutations():
    """name -> {stmts, red (checks that must fail), stay (checks that must stay PASS), fams, live: [(signature, md5, definer)], show, why}; WRONG adds the answers"""
    out = {}

    def add(name, stmts, red, why, live, show, stay=(), fams=None):
        fams = fams or sorted({fam_of(n) for n in [*red, *stay]}, key=ORDER.index)
        out[name] = {'stmts': stmts, 'red': red, 'stay': list(stay), 'fams': fams, 'live': live, 'show': show, 'why': why}

    def fx(stmt, edits, name):
        for o, n in edits:
            stmt = edit(stmt, o, n, name)
        return stmt
    leak = ['RM_BA_ids', 'RM_BA_total', 'RM_BB_ids', 'RM_BN_ids', 'RS_BA_ids', 'RS_BA_total', 'RS_BN_ids', 'RD_BA_ids', 'RD_BA_total', 'RD_BN_ids',
            'TL_BA_ids', 'TL_BA_total', 'TL_BB_ids', 'TL_BN_ids', 'TG_BA_D_SB1', 'TG_BB_D_SA1', 'TG_BN_D_SA1', 'TI_BA_ids', 'TI_BA_missing', 'TI_BN_ids',
            'TR_BA_total', 'TR_BA_by_status', 'TR_BA_volume', 'TR_BA_agents_total', 'TR_BA_by_agent', 'TR_BN_total']
    # what the admin reads never moves: every reader of the unit ran and answered
    admin = ['RM_AD_ids', 'RS_AD_total', 'RD_AD_total', 'TL_AD_total', 'TG_AD_D_SA1', 'TI_AD_ids', 'TR_AD_total']
    F1, F2 = P2.SETF
    everyone = fn_of(P2.SETF[F2])
    a, b = everyone.index('  SELECT r.organization_id'), everyone.index('$fn$;')
    everyone = everyone[:a] + '  SELECT o.organization_id, o.user_id FROM public.organization_members o\n' + everyone[b:]
    add('M_submitters_all', [everyone], leak, 'my_reviewable_submitters() returns every member', [(P2.SET_SIGS[F2], md5(body_of(everyone)), True)],
        'SELECT o.organization_id, o.user_id FROM public.organization_members o', stay=admin, fams=READERS)
    t = fn_of(edit(P2.SETF[F1], "f.role IN ('admin', 'it_admin')", "f.role IN ('admin', 'it_admin', 'broker')", 'M_full_brokers'))
    add('M_full_brokers', [t], leak, 'brokers added to the roles that review the whole brokerage', [(P2.SET_SIGS[F1], md5(body_of(t)), True)], "'broker')", stay=admin, fams=READERS)
    t = fn_of(edit(P2.SETF[F1], "\n          OR NOT EXISTS (SELECT 1 FROM public.organization_groups z\n                          WHERE z.organization_id = f.organization_id AND z.archived_at IS NULL))", ')', 'M_zero_arm_lost'))
    add('M_zero_arm_lost', [t], ['Z_RM_BZ_ids', 'ZE_RM_BZ_ids', 'Z_RS_BZ_total', 'Z_TL_BZ_total', 'ZE_TL_BZ_ids', 'Z_TG_BZ_E_AZ1', 'Z_TI_BZ_ids', 'Z_TR_BZ_total', 'ZE_TR_BZ_total'],
        'the brokerage without groups loses the today arm: its broker reads only his own deals', [(P2.SET_SIGS[F1], md5(body_of(t)), True)], "f.role IN ('admin', 'it_admin')", stay=['Z_RM_ADZ_ids', 'Z_RS_ADZ_total', 'Z_TL_ADZ_total', 'Z_TG_ADZ_E_AZ1', 'Z_TI_ADZ_ids', 'Z_TR_ADZ_total'])
    # --- the SECURITY DEFINER candidates of step 0, each made unsafe
    t = edit(STMT['rows_multi'], 'SECURITY INVOKER', 'SECURITY DEFINER', 'M_rows_definer')
    add('M_rows_definer', [t], ['RM_BA_ids', 'RM_BA_total', 'RM_BN_ids', 'RD_BA_ids', 'TL_BA_ids', 'TL_BA_total', 'RM_BA_filter_other_total'],
        'the report rows run as the table owner', [(RM_SIG, md5(body_of(t)), True)], 'v_eff := public.broker_report_scope', stay=['RM_AD_ids', 'RD_AD_total', 'TL_AD_total'])
    t = edit(STMT['rows_single'], 'SECURITY INVOKER', 'SECURITY DEFINER', 'M_rows_single_definer')
    add('M_rows_single_definer', [t], ['RS_BA_ids', 'RS_BA_total', 'RS_BN_ids'], 'the old single-value report rows run as the table owner', [(RS_SIG, md5(body_of(t)), True)],
        'v_eff := public.broker_report_scope', stay=['RS_AD_ids', 'RS_AD_total'])
    t = edit(STMT['visible'], 'SECURITY INVOKER', 'SECURITY DEFINER', 'M_visible_definer')
    # alone it leaks nothing (each reader's own read stays narrow; get answers "error"), so the report takes its total from the shown set
    v = edit(fn_of(G2.READERS['_mcp_r_team_report']), "'total', (SELECT count(*) FROM s),", "'total', (SELECT count(*) FROM public._mcp_team_visible(p_org)),", 'M_visible_definer')
    add('M_visible_definer', [t, *AS_READER(v)], ['TR_BA_total', 'TR_BB_total', 'TR_BN_total'], 'the shown set runs as the table owner, and the team report takes its total from it',
        [('public._mcp_team_visible(uuid)', md5(body_of(t)), True), (READER_SIG('_mcp_r_team_report'), md5(body_of(v)), True)], 'WITH ok AS MATERIALIZED',
        stay=['TR_BA_by_status', 'TR_BA_by_agent', 'TR_AD_total'])
    stmts, run = [], G2.NEW_STMT['_mcp_team_run']
    for n in ('_mcp_r_team_submissions', '_mcp_r_team_submission', '_mcp_r_team_missing', '_mcp_r_team_report'):
        new = FX + n[5:]
        s = G2.READERS[n].replace(f'public.{n}(', f'public.{new}(')
        assert s.count(f'public.{new}(') == 3, n
        stmts += [fn_of(s)]
        run = edit(run, f'THEN public.{n}(p_org, p_args)', f'THEN public.{new}(p_org, p_args)', 'M_readers_bypass')
    run = fn_of(run)
    add('M_readers_bypass', stmts + [run], ['TL_BA_ids', 'TL_BA_total', 'TL_BN_ids', 'TG_BA_D_SB1', 'TG_BN_D_SA1', 'TG_BA_other_group_like_no_deal', 'TI_BA_ids', 'TI_BA_missing', 'TR_BA_total', 'TR_BA_volume', 'TR_BA_by_agent', 'TR_BN_total'],
        'the four team readers run as postgres (which skips row security) and not as mcp_reader', [(G2.FACTS['_mcp_team_run'][0], md5(body_of(run)), False)], f'THEN public.{FX}', stay=['TL_AD_total', 'TG_AD_D_SA1', 'TI_AD_ids', 'TR_AD_total'])
    t = fx(fn_of(G2.NEW_STMT['_mcp_team_org']), [("m.role IN ('broker', 'admin', 'it_admin') ", "m.role IN ('broker', 'admin', 'it_admin', 'agent') "),
                                                 ("public.org_report_scope(m.organization_id) = 'all' ", 'public.org_report_scope(m.organization_id) IS NOT NULL '),
                                                 ('public.can_review_submission(m.organization_id)),', 'true),')], 'M_team_org_agent')
    add('M_team_org_agent', [t], ['TX_SA_TL', 'TX_SA_TG', 'TX_SA_TI', 'TX_SA_TR', 'TX_SA_brokerages'], 'the brokerage check lets an agent use the team tools',
        [(G2.FACTS['_mcp_team_org'][0], md5(body_of(t)), True)], "'it_admin', 'agent')", stay=['TX_XB_TL', 'TX_BA_brokerages'])
    t = fx(STMT['org_report_scope'], [('     AND m.user_id = (SELECT auth.uid())\n', ''), ('   LIMIT 1;', '   ORDER BY m.role LIMIT 1;')], 'M_scope_any_caller')   # the first member: an admin
    add('M_scope_any_caller', [t], ['TX_XB_RM', 'TX_XB_RS'], 'the report scope no longer asks for the caller: a person of another brokerage is not refused',
        [('public.org_report_scope(uuid)', md5(body_of(t)), True)], 'WHERE m.organization_id = p_org', stay=['RM_AD_ids', 'RS_AD_total'])
    t = edit(STMT['report_scope'], "      WHEN v_off THEN 'own'\n      ELSE 'all' END);", "      WHEN v_off THEN 'own'\n      ELSE 'own' END);", 'M_scope_own')
    add('M_scope_own', [t], ['RM_BA_ids', 'RM_AD_ids', 'RS_BA_ids', 'RD_BA_ids', 'TL_BA_ids', 'TL_AD_ids'], 'the scope label narrows everyone to his own deals: the table must see too little as well as too much',
        [('public.broker_report_scope(uuid,uuid)', md5(body_of(t)), True)], "ELSE 'own'", stay=['RM_BN_ids', 'RS_BN_ids', 'RD_BN_ids', 'TL_BN_ids'])
    # --- the most likely wrong state: the rows are narrowed, a total or "has more" flag is not
    m = edit(STMT['rows_multi'], 'count(*) OVER ()', f'public.{FX}total(p_org)', 'M_rows_total_orgwide')
    s = edit(STMT['rows_single'], 'count(*) OVER ()', f'public.{FX}total(p_org)', 'M_rows_total_orgwide')
    add('M_rows_total_orgwide', [TOTAL_FN, GRANT_FX('total'), m, s], ['RM_BA_total', 'RM_BN_total', 'RD_BA_total', 'RS_BA_total', 'TL_BA_total', 'TL_BA_page', 'TL_BN_total'],
        "right rows, but the report's total and the list's total and next page count the whole brokerage", [(RM_SIG, md5(body_of(m)), False), (RS_SIG, md5(body_of(s)), False)],
        f'public.{FX}total(p_org)', stay=['RM_BA_ids', 'RD_BA_ids', 'RS_BA_ids', 'TL_BA_ids'])
    t = fx(fn_of(G2.READERS['_mcp_r_team_report']), [("'total', (SELECT count(*) FROM s),", f"'total', public.{FX}total(p_org),"),
                                                     ("'agents_total', (SELECT count(*) FROM a),", f"'agents_total', public.{FX}agents(p_org),")], 'M_report_total_orgwide')
    add('M_report_total_orgwide', [TOTAL_FN, GRANT_FX('total'), AGENTS_FN, GRANT_FX('agents'), *AS_READER(t)], ['TR_BA_total', 'TR_BA_agents_total', 'TR_BN_total'],
        "right breakdown, but the team report's totals count the whole brokerage", [(READER_SIG('_mcp_r_team_report'), md5(body_of(t)), True)], f'public.{FX}total(p_org)',
        stay=['TR_BA_by_status', 'TR_BA_by_agent', 'TR_AD_total'])
    t = edit(fn_of(G2.READERS['_mcp_r_team_missing']), 'CASE WHEN (SELECT count(*) FROM k) > (SELECT count(*) FROM pg)',
             f'CASE WHEN public.{FX}total(p_org) > v_off + (SELECT count(*) FROM pg)', 'M_missing_more_orgwide')
    add('M_missing_more_orgwide', [TOTAL_FN, GRANT_FX('total'), *AS_READER(t)], ['TI_BA_page', 'TI_BN_page'], 'right deals, but "has more" is decided on the whole brokerage',
        [(READER_SIG('_mcp_r_team_missing'), md5(body_of(t)), True)], f'public.{FX}total(p_org)', stay=['TI_BA_ids', 'TI_BA_missing'])
    t = edit(fn_of(G2.READERS['_mcp_r_team_submission']), '(SELECT count(*) FROM public.submission_messages m WHERE m.submission_id = s.id)',
             '(SELECT count(*) FROM public.submission_messages m WHERE m.submission_id IN (SELECT x.id FROM public.transaction_submissions x WHERE x.organization_id = p_org))', 'M_get_count_unbound')
    add('M_get_count_unbound', AS_READER(t), ['TG_BA_D_SA1', 'TG_BA_D_BA1', 'TG_BB_D_SB1'], "one deal's message count taken over every deal the person reads", [(READER_SIG('_mcp_r_team_submission'), md5(body_of(t)), True)],
        'SELECT x.id FROM public.transaction_submissions x', stay=['TG_BA_D_SB1', 'TG_BN_D_BN1'])
    return out


ORDER = READERS + ['TX', 'Z', 'Q', 'B']


@functools.lru_cache(maxsize=None)
def _fam_index():
    return {n: f for f in ORDER for n in names_of([f])}


def fam_of(name):
    return _fam_index()[name]


CALLS = {   # call -> (clean units {name: families}, mutation units, file)
    'c1': ({'clean_truth': READERS + ['TX'], 'clean_zero': ['Z', 'Q', 'B']}, ['M_zero_arm_lost'], 'harness-4293p4-controls-1.sql'),
    'c2': (None, ['M_submitters_all', 'M_full_brokers', 'M_visible_definer'], 'harness-4293p4-controls-2.sql'),
    'c3': (None, ['M_readers_bypass', 'M_rows_definer', 'M_rows_single_definer', 'M_rows_total_orgwide'], 'harness-4293p4-controls-3.sql'),
    'c4': (None, ['M_report_total_orgwide', 'M_missing_more_orgwide', 'M_get_count_unbound', 'M_team_org_agent', 'M_scope_any_caller', 'M_scope_own'], 'harness-4293p4-controls-4.sql'),
}
S0_FILE, K_FILE = 'harness-4293p4-s0-pins.sql', 'harness-4293p4-cost.sql'
SEND = [('s0', S0_FILE)] + [(c, x[2]) for c, x in CALLS.items()] + [('k', K_FILE)]
MUTS = mutations()


def wanted(model=None):
    """{check: wanted value} under the owner's rules, or under another rule for who sees whose deal (a model of a mutant)"""
    global sees
    keep = sees
    try:
        sees = model or keep
        family.cache_clear()
        return {n: w for f in READERS + ['Z'] for _, cs in family(f) for n, _, w in cs}
    finally:
        sees = keep
        family.cache_clear()


_own = lambda v, s, groups=True: s == v
_orgwide = lambda v, s, groups=True: s == v or ROLE[(org_of(v), v)] != 'agent'      # an agent's report keeps scope "own"
_no_zero = lambda v, s, groups=True: s == v or ROLE[(org_of(v), v)] in ADMINS or (org_of(v) == 'OG' and _rule(v, s))
_rule = sees
MODELS = {'M_submitters_all': (_orgwide, READERS), 'M_full_brokers': (_orgwide, READERS), 'M_rows_definer': (_orgwide, ['RM', 'RD', 'TL']),
          'M_rows_single_definer': (_orgwide, ['RS']), 'M_readers_bypass': (_orgwide, ['TL', 'TG', 'TI', 'TR']),
          'M_scope_own': (_own, ['RM', 'RS', 'RD', 'TL']), 'M_zero_arm_lost': (_no_zero, ['Z'])}


def wrong_answers(u):
    """{named red check: the very answer the mutant must give}: a red counts only when the reader answered with THIS value"""
    if u in MODELS:
        x = wanted(MODELS[u][0])
        return {n: False if n in LIKE or n.startswith('ZE_') else x[n] for n in MUTS[u]['red']}
    n, ag = len(visible('AD')), len({DEALS[d][1] for d in visible('AD')})
    page = lambda v, k: (lambda c: {'returned': c, 'next_cursor': str(c)})(len(want_tool(k, v)['ids']))
    msgs = lambda v, d: {**want_get(v, d), 'messages': sum(x[7] for x in DEALS.values() if x[0] == org_of(v) and sees(v, x[1]))}      # an uploading deal is readable, so counted
    refused = {**{f'TX_SA_{k}': want_tool(k, 'SA') for k in T_CALL}, 'TX_SA_TG': want_get('SA', 'D_SA1'), 'TX_SA_brokerages': ['OG'],
               'TX_XB_RM': {'ids': [], 'total': None}, 'TX_XB_RS': {'ids': [], 'total': None}}
    f = {'M_get_count_unbound': lambda c: msgs(*c.split('_', 2)[1:]), 'M_missing_more_orgwide': lambda c: page(c.split('_')[1], 'TI'),
         'M_rows_total_orgwide': lambda c: page(c.split('_')[1], 'TL') if c.endswith('_page') else n, 'M_report_total_orgwide': lambda c: ag if c.endswith('agents_total') else n,
         'M_visible_definer': lambda c: n, 'M_team_org_agent': refused.get, 'M_scope_any_caller': refused.get}[u]
    return {c: f(c) for c in MUTS[u]['red']}


LIKE = ('TG_BA_other_group_like_no_deal',)      # and ZE_: "the same text" as another answer; false says nothing alone, see static_problems
for _u in MUTS:
    MUTS[_u]['wrong'] = wrong_answers(_u)
K_UNITS = ['cost_groups', 'cost_zero']


def units_of(call):
    """[(unit, families)] in run order"""
    if call == 'k':
        return [(u, None) for u in K_UNITS]
    clean, muts, _ = CALLS[call]
    clean = clean or {'clean': [f for f in ORDER if any(f in MUTS[u]['fams'] for u in muts)]}
    return list(clean.items()) + [(u, MUTS[u]['fams']) for u in muts]


# ================================================================================================ helpers and fixture
CHAIN = ['tx', 'put_tx', 'secret', 'res', 'redir', 'client', 'hx', 'dg', 'ver', 'bind', 'code', 'ip', 'rg', 'c_begin', 'c_view', 'c_approve', 'c_exchange', 'chain']
HELPERS = (G1.HELPERS
    + "CREATE TEMP TABLE t_base (k text PRIMARY KEY, v text) ON COMMIT DROP;\nCREATE TEMP TABLE t_res (k text PRIMARY KEY, v text NOT NULL) ON COMMIT DROP;\n"
    + pick(P2.HELPERS2, ['rec', 'base', 'setbase'])
    + "-- the approval chain of the BACKLOG-4276 kit (../backlog-4276/harness_t1.py), through the product functions only\n"
      "CREATE TEMP TABLE t_tx (k text PRIMARY KEY, v text) ON COMMIT DROP;\n"
    + pick(H1.HELPERS, CHAIN).replace('p4276t1', 'p4293p4')
    + pick(H2.HELPERS, ['clear', 'tt_raw', 'tt', 'q'])
    + r"""-- THE ONE PLACE THAT MAKES A TEAM CONNECTION: person u gets one under key k (its token and connection id are found by k).
-- The first use also sets this call's portal secret and registers the client. The answer is the chain's: each step's result.
CREATE FUNCTION pg_temp.team_connect(k text, u text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb;
BEGIN
  IF pg_temp.tx('portal') IS NULL THEN
    UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true WHERE id;
    r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.mcp_register_client(%L, %L, %L, ARRAY[%L]::text[], %L::bytea)', pg_temp.secret(), pg_temp.client(),
           'Fixture app', pg_temp.redir(), pg_temp.hx(pg_temp.ip('client'))), 'anon'));
    PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true', r::text);
    PERFORM pg_temp.put_tx('portal', 'ready');
  END IF;
  RETURN pg_temp.chain(k, u, 'mcp:team');
END $h$;
-- P4: a check compares one part of an answer with the wanted value
CREATE FUNCTION pg_temp.eq(name text, got jsonb, want jsonb) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  PERFORM pg_temp.rec(name, got IS NOT DISTINCT FROM want, coalesce(got::text, '(no value)'));
END $h$;
-- ids as fixture keys, sorted; an id the fixture did not write shows as '?', an answer that is no list as '-'
CREATE FUNCTION pg_temp.ks(ids jsonb) RETURNS jsonb LANGUAGE sql STABLE AS $h$
  SELECT coalesce(jsonb_agg(coalesce(t.k, CASE WHEN e.x = '-' THEN '-' ELSE '?' END) ORDER BY coalesce(t.k, '?') COLLATE "C"), '[]'::jsonb)
    FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(ids) = 'array' THEN ids ELSE '["-"]'::jsonb END) e(x) LEFT JOIN pg_temp.t_fx t ON t.v::text = e.x
$h$;
CREATE FUNCTION pg_temp.key(id text) RETURNS text LANGUAGE sql STABLE AS $h$ SELECT coalesce((SELECT t.k FROM pg_temp.t_fx t WHERE t.v::text = id), '?') $h$;
-- the report rows as person v (authenticated): {ids, total} of brokerage o; d: a shared definition's key, ag: an agent's key (NULL: none).
-- The query is finished text before the role changes.
CREATE FUNCTION pg_temp.rm(v text, o text, d text, ag text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.j(pg_temp.call_as(pg_temp.f(v), format('SELECT jsonb_build_object(''ids'', coalesce(jsonb_agg(x.id), ''[]''::jsonb), ''total'', max(x.total_count))'
    ' FROM public.broker_report_submissions_rows_multi(%L::uuid, %L::uuid, NULL::text[], %s, NULL::timestamptz, NULL::timestamptz, ''newest'', 50, 0) x',
    pg_temp.s(o), pg_temp.s(d), CASE WHEN ag IS NULL THEN 'NULL::uuid[]' ELSE format('ARRAY[%L]::uuid[]', pg_temp.s(ag)) END), 'authenticated'));
END $h$;
CREATE FUNCTION pg_temp.rs(v text, o text, ag text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.j(pg_temp.call_as(pg_temp.f(v), format('SELECT jsonb_build_object(''ids'', coalesce(jsonb_agg(x.id), ''[]''::jsonb), ''total'', max(x.total_count))'
    ' FROM public.broker_report_submissions_rows(%L::uuid, NULL::uuid, NULL::text, %L::uuid, NULL::timestamptz, NULL::timestamptz, ''newest'', 50, 0) x', pg_temp.s(o), pg_temp.s(ag)), 'authenticated'));
END $h$;
-- the parts of a tool's answer that are judged (a refusal has none of them, so every part differs from the wanted value)
CREATE FUNCTION pg_temp.n_tl(a jsonb) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  IF a ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN a; END IF;
  RETURN jsonb_build_object('ids', pg_temp.ks(jsonb_path_query_array(a, '$.result.submissions[*].submission_id')), 'total', a #> '{result,total}', 'page', a #> '{result,page}');
END $h$;
CREATE FUNCTION pg_temp.n_ti(a jsonb) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  IF a ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN a; END IF;
  RETURN jsonb_build_object('ids', pg_temp.ks(jsonb_path_query_array(a, '$.result.submissions[*].submission_id')), 'page', a #> '{result,page}',
    'missing', (SELECT coalesce(jsonb_object_agg(pg_temp.key(e ->> 'submission_id'), e -> 'missing_required'), '{}'::jsonb) FROM jsonb_array_elements(a #> '{result,submissions}') e));
END $h$;
CREATE FUNCTION pg_temp.n_tr(a jsonb) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  IF a ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN a; END IF;
  RETURN jsonb_build_object('total', a #> '{result,total}', 'by_status', a #> '{result,by_status}', 'volume', a #> '{result,approved_volume}',
    'median', a #> '{result,median_days_to_decision}', 'agents_total', a #> '{result,agents_total}',
    'by_agent', (SELECT coalesce(jsonb_agg(jsonb_build_array(pg_temp.key(e.x ->> 'agent_id'), e.x -> 'total', e.x -> 'approved', e.x -> 'rejected', e.x -> 'needs_changes', e.x -> 'awaiting_review')
                                           ORDER BY e.n), '[]'::jsonb) FROM jsonb_array_elements(a #> '{result,by_agent}') WITH ORDINALITY e(x, n)));
END $h$;
-- how many rows the call log says the latest call of connection k returned
CREATE FUNCTION pg_temp.logged(k text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN (SELECT to_jsonb(l.rows_returned) FROM public.mcp_call_log l WHERE l.connection_id = pg_temp.f(k) ORDER BY l.id DESC LIMIT 1);
END $h$;
CREATE FUNCTION pg_temp.n_tg(a jsonb) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  IF a ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN jsonb_build_object('error', a -> 'error'); END IF;
  RETURN jsonb_build_object('id', pg_temp.key(a #>> '{result,submission_id}'), 'status', a #> '{result,status}', 'messages', a #> '{result,message_count}',
    'attachments', a #> '{result,attachment_count}', 'notes', a #> '{result,notes_total}', 'notes_shown', jsonb_array_length(a #> '{result,notes}'),
    'items', a #> '{result,checklists,0,items_total}', 'checked', a #> '{result,checklists,0,required_broker_checked}',
    'required', a #> '{result,checklists,0,required_total}', 'summary', a #> '{result,checklists,0,summary}');
END $h$;
""")
sql_s = lambda x: 'NULL' if x is None else str(x) if isinstance(x, int) else lit(x)
days = lambda n: 'NULL' if n is None else f"now() - make_interval(hours => {24 * n})"


def fixtures():
    keys = ', '.join(lit(k) for k in KEYS)
    users, orgs = ', '.join(lit(u) for u in USERS), ', '.join(lit(o) for o in ORGS)
    mem = ', '.join(f"(ARRAY['{o}', '{u}', '{'broker' if u == 'SA' else r}'])" for (o, u), r in ROLE.items())
    subs = ',\n         '.join(f"(pg_temp.f('{d}'), pg_temp.f('{o}'), pg_temp.f('{s}'), 'fx4293p4-{d.lower()}', 'Fx 4293 {d} Lane', 'Fixture City', 'CA', 'purchase', {l}, {sql_s(sale)}, '{st}', 1, {days(rv)}, {days(cr)})"
                                for d, (o, s, st, l, sale, cr, rv, *_r) in DEALS.items())
    n = ', '.join(f"('{d}', {x[7]}, {x[8]}, {x[9]}, {x[10]}, {x[11]}, '{'AD' if x[0] == 'OG' else 'ADZ' if x[0] == 'OZ' else 'XB'}')" for d, x in DEALS.items())
    pins = '\n'.join(f"    AND {fn_at(sig, PINS[sig][0])}" for sig in (RM_SIG, RS_SIG, *P2.SET_SIGS.values(), 'public.can_review_submission(uuid)', 'public._mcp_team_visible(uuid)'))
    conns = ', '.join(lit(u) for u in CONN)
    return f"""DO $fx$
DECLARE r jsonb; ua text;
BEGIN
  -- fixed fixture ids 00000000-0000-4293-8004-<n>, one per key; RUN is random (it only salts this call's secret and tokens)
  PERFORM pg_temp.put(x.k, format('00000000-0000-4293-8004-%s', lpad(to_hex(x.n::int), 12, '0'))::uuid) FROM unnest(ARRAY[{keys}]) WITH ORDINALITY x(k, n);
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.fx_check('{', '.join(NEEDS)} in the ledger, the readers and the rule at their bodies',
    {' AND '.join(G1.ledger(v) for v in NEEDS)}
{pins}
    AND {P2.in_form(P2.polq('select'))}, NULL);
  PERFORM pg_temp.fx_check('fixture ids unused', NOT EXISTS (SELECT 1 FROM auth.users u WHERE u.id IN (SELECT v FROM pg_temp.t_fx))
    AND NOT EXISTS (SELECT 1 FROM public.organizations o WHERE o.id IN (SELECT v FROM pg_temp.t_fx))
    AND NOT EXISTS (SELECT 1 FROM public.transaction_submissions s WHERE s.id IN (SELECT v FROM pg_temp.t_fx)), NULL);
  -- DIRECT (GoTrue, billing and the desktop's submit path write these): triggers off while they are written
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(u), 'fx4293p4-' || lower(u) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now() FROM unnest(ARRAY[{users}]) u;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(u), 'fx4293p4-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4293 ' || u FROM unnest(ARRAY[{users}]) u ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) SELECT pg_temp.f(o), 'Fixture 4293 ' || o, 'fx4293p4-' || lower(o) FROM unnest(ARRAY[{orgs}]) o;
  -- the highest plan tier (no override is above it); team tools, the broker portal and Reports on by override
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  SELECT pg_temp.f(o), (SELECT p.id FROM public.plans p ORDER BY public.tier_rank(p.tier) DESC, p.sort_order, p.name LIMIT 1),
         jsonb_build_object('ai_team_tools', jsonb_build_object('enabled', true), 'broker_portal_access', jsonb_build_object('enabled', true),
                            'broker_reports', jsonb_build_object('enabled', true), 'transaction_checklists', jsonb_build_object('enabled', true))
    FROM unnest(ARRAY[{orgs}]) o;
  -- SA is written as a broker: he connects as one below and is an agent from then on
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)
  SELECT gen_random_uuid(), pg_temp.f(m[1]), pg_temp.f(m[2]), m[3], 'active', now() - interval '20 days' FROM (VALUES {mem}) x(m);
  INSERT INTO public.org_ai_settings (organization_id, team_tools_enabled) SELECT pg_temp.f(o), true FROM unnest(ARRAY[{orgs}]) o;
  INSERT INTO public.transaction_submissions (id, organization_id, submitted_by, local_transaction_id, property_address, property_city,
         property_state, transaction_type, listing_price, sale_price, status, version, reviewed_at, created_at)
  VALUES {subs};
  -- per deal: messages, attachments, notes, one checklist with its required items (the first ones checked by the brokerage)
  CREATE TEMP TABLE t_n ON COMMIT DROP AS SELECT * FROM (VALUES {n}) x(d, msgs, atts, notes, req, ok, author);
  INSERT INTO public.submission_messages (submission_id, channel, direction, subject, body_text, sent_at)
  SELECT pg_temp.f(t.d), 'email', 'inbound', 'Fx subject', 'Fx body', now() FROM pg_temp.t_n t, generate_series(1, t.msgs);
  INSERT INTO public.submission_attachments (submission_id, filename, mime_type, storage_path)
  SELECT pg_temp.f(t.d), 'fx.pdf', 'application/pdf', 'fx4293p4/' || t.d || '-' || i || '.pdf' FROM pg_temp.t_n t, generate_series(1, t.atts) i;
  INSERT INTO public.submission_comments (submission_id, user_id, content, is_internal, created_at)
  SELECT pg_temp.f(t.d), pg_temp.f(t.author), 'Fx note ' || i, false, now() - make_interval(mins => i) FROM pg_temp.t_n t, generate_series(1, t.notes) i;
  INSERT INTO public.submission_checklists (id, submission_id, template_name, sort_order) SELECT pg_temp.f('H_' || t.d), pg_temp.f(t.d), 'Fx checklist', 0 FROM pg_temp.t_n t;
  INSERT INTO public.submission_checklist_items (id, submission_id, submission_checklist_id, title, is_required, is_checked, sort_order, reviewer_checked,
         reviewer_checked_by, reviewer_checked_at)
  SELECT gen_random_uuid(), pg_temp.f(t.d), pg_temp.f('H_' || t.d), 'Fx item ' || i, true, false, i, i <= t.ok,
         CASE WHEN i <= t.ok THEN pg_temp.f(t.author) END, CASE WHEN i <= t.ok THEN now() END FROM pg_temp.t_n t, generate_series(1, t.req) i;
  INSERT INTO public.submission_checklist_items (id, submission_id, submission_checklist_id, title, is_required, is_checked, sort_order, reviewer_checked)
  SELECT gen_random_uuid(), pg_temp.f(t.d), pg_temp.f('H_' || t.d), 'Fx optional item', false, false, 99, false FROM pg_temp.t_n t;
  -- a report the admin saved and opened to the whole brokerage, every row
  INSERT INTO public.broker_report_definitions (id, organization_id, dataset_key, name, owner_user_id, general_access, row_scope)
  VALUES (pg_temp.f('RDEF'), pg_temp.f('OG'), 'submissions', 'Fx shared report', pg_temp.f('AD'), 'organization', 'all');
  SET LOCAL session_replication_role = origin;
  PERFORM pg_temp.fx_check('no group in the fixture brokerages yet', NOT EXISTS (SELECT 1 FROM public.organization_groups g WHERE g.organization_id IN (SELECT v FROM pg_temp.t_fx)), NULL);
  FOREACH ua IN ARRAY ARRAY[{conns}] LOOP
    r := pg_temp.team_connect('K_' || ua, ua);
    PERFORM pg_temp.fx_check(ua || ' team connection', r ->> 'exchange_scope' = 'mcp:team', r::text);
  END LOOP;
  SET LOCAL session_replication_role = replica;
  UPDATE public.organization_members SET role = 'agent' WHERE user_id = pg_temp.f('SA') AND organization_id = pg_temp.f('OG');
  SET LOCAL session_replication_role = origin;
  -- the readers answer, and with every deal: a refusal would look like perfect scoping
  r := pg_temp.rm('AD', 'OG', NULL, NULL);
  PERFORM pg_temp.fx_check('the admin''s report lists {len(visible('AD'))} deals', r -> 'total' = to_jsonb({len(visible('AD'))}), r::text);
  r := {T_CALL['TL']('AD', 'OG')};
  PERFORM pg_temp.fx_check('the admin''s team list has {len(visible('AD'))} deals', r #> '{{result,total}}' = to_jsonb({len(visible('AD'))}), r::text);
END
$fx$;
"""


def group_setup():
    """the groups, through P1's functions as the brokerage's admin; the keys GA and GB name what they created"""
    out = ''
    for g, (nm, ms) in GROUPS.items():
        out += f"  r := pg_temp.w('AD', {G1.cr('OG', nm)});\n  PERFORM pg_temp.fx_check('create {g}', r ->> 'ok' = 'true', r::text);\n  PERFORM pg_temp.put('{g}', (r ->> 'group_id')::uuid);\n"
        out += f"  r := pg_temp.w('AD', {G1.sm(g, ','.join(f'{u}:{x}' for u, x in ms.items()))});\n  PERFORM pg_temp.fx_check('members of {g}', (r ->> 'members')::int = {len(ms)}, r::text);\n"
    return out


# ================================================================================================ the calls
def head(call, units):
    fname = dict(SEND)[call]
    return (f"-- (generated by {REL}/gen_p4.py; do not hand-edit). Many statements sent as one call (one transaction). Ends in RAISE: nothing persists.\n"
            "-- A call that answers HTTP 200 COMMITTED: stop and report.\n"
            f"-- BACKLOG-4293 P4, call {call}, {fname} (send order {', '.join(c for c, _ in SEND)}; the stop conditions are in README.md).\n"
            f"-- Needs {', '.join(NEEDS)} APPLIED. Test database only, never production. Changes no product object.\n"
            f"-- Units: {', '.join(units)}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/gen_p4.py judge <saved file> {call}\n"
            f"SET LOCAL statement_timeout = '{TIMEOUT}';\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "CREATE TEMP TABLE t_probe (k text PRIMARY KEY, v numeric) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_start', extract(epoch FROM clock_timestamp()));\n")


# what every call reports about the database: the ledger's top, and groups that existed before this call (none belongs to the fixture)
META = ("'ledger_max', (SELECT max(m.version) FROM supabase_migrations.schema_migrations m), 'needs', "
        + 'jsonb_build_array(' + ', '.join(G1.ledger(v) for v in NEEDS) + ')'
        + ", 'other_groups', (SELECT count(*) FROM public.organization_groups g WHERE g.archived_at IS NULL), 'n_submissions', (SELECT count(*) FROM public.transaction_submissions)")


def s0_text():
    rows = pin_rows()
    pol = ', '.join(f"{lit(t)}, (SELECT jsonb_object_agg(p.policyname, p.qual) FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = '{t}' AND p.cmd IN ('SELECT', 'ALL'))" for t in POLSET)
    return (head('s0', ['pins']) + "DO $g4293p4s0$\nDECLARE bad jsonb; fin text; started numeric;\nBEGIN\n"
            "  SELECT v INTO started FROM pg_temp.t_probe WHERE k = 't_start';\n"
            "  SELECT coalesce(jsonb_agg(c.k ORDER BY c.k), '[]'::jsonb) INTO bad FROM (VALUES\n" + ',\n'.join(rows) + "\n  ) c(k, ok) WHERE c.ok IS NOT TRUE;\n"
            f"  fin := jsonb_build_object('meta', jsonb_build_object('call', 's0', 'kit', '{KIT}', {META}, 'total_s', round(extract(epoch FROM clock_timestamp()) - started, 3)),\n"
            f"    'n', {len(rows)}, 'bad', bad, 'select_policy_md5', {G1.policy_md5('transaction_submissions', 'transaction_submissions_select_public')}, 'policies', jsonb_build_object({pol}))::text;\n"
            f"  RAISE EXCEPTION '{MARK} %', fin;\nEND\n$g4293p4s0$;\n")


def checks_fn(fams):
    body = ''.join(f"  IF '{f}' = ANY (fams) THEN\n{fam_sql(f)}    t1 := clock_timestamp(); ms := ms || jsonb_build_object('{f}', round(extract(epoch FROM t1 - t0) * 1000, 1)); t0 := t1;\n  END IF;\n" for f in fams)
    return ("CREATE FUNCTION pg_temp.checks(fams text[]) RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE a jsonb; ms jsonb := '{}'; t0 timestamptz := clock_timestamp(); t1 timestamptz;\nBEGIN\n" + body + "  RETURN ms;\nEND $h$;\n")


def live_sql(m):
    """reads the changed function back: {ok, text}: its exact body md5 and mode"""
    p = lambda sig: f"FROM pg_catalog.pg_proc p WHERE p.oid = {G1.proc(sig)}"
    ok = ' AND '.join(f"(SELECT md5(p.prosrc) = {lit(h)} AND p.prosecdef = {str(d).lower()} {p(sig)}) IS TRUE" for sig, h, d in m['live'])
    sig = m['live'][0][0]
    return (f"SELECT jsonb_build_object('ok', {ok}, 'text', (SELECT p.proname || CASE WHEN p.prosecdef THEN ' DEFINER ' ELSE ' INVOKER ' END || md5(p.prosrc) || ' '"
            f" || (SELECT btrim(l) FROM regexp_split_to_table(p.prosrc, E'\\n') l WHERE strpos(l, {lit(m['show'])}) > 0 LIMIT 1) {p(sig)}))")


def unit_fn(u, fams):
    m = MUTS.get(u)
    out = (f"CREATE FUNCTION pg_temp.u_{u.lower()}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
           "DECLARE res jsonb := '{}'; r jsonb; ms jsonb; applied text; shown jsonb; t0 timestamptz := clock_timestamp(); t_mut timestamptz;\nBEGIN\n"
           + group_setup() + "  ms := jsonb_build_object('groups', round(extract(epoch FROM clock_timestamp() - t0) * 1000, 1));\n")
    if m:
        out += (f"  t_mut := clock_timestamp();\n  applied := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = '{u}'));\n"
                "  res := res || jsonb_build_object('T_applied', pg_temp.pass(applied = 'ok', applied));\n"
                "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
                f"  EXECUTE {lit(live_sql(m))} INTO shown;\n"
                "  res := res || jsonb_build_object('T_live', pg_temp.pass((shown ->> 'ok')::boolean, shown ->> 'text'),\n"
                f"    'mutation', 'MUTATION APPLIED {u}: ' || coalesce(left(shown ->> 'text', 400), '-'));\n"
                f"  RAISE NOTICE 'MUTATION APPLIED {u}: %', shown ->> 'text';\n")
    named = P2.qarr([*m['red'], *m['stay']] if m else [])
    out += (f"  ms := ms || pg_temp.checks({P2.qarr(fams)});\n"
            + ("  ms := ms || jsonb_build_object('changed_for', round(extract(epoch FROM clock_timestamp() - t_mut) * 1000, 1));\n" if m else '')
            + "  -- compact answer: the count, the failing checks (up to 200, and counted by reader), the named ones, the phase times\n"
            "  RETURN res || jsonb_build_object('n', (SELECT count(*) FROM pg_temp.t_res), 'nfail', (SELECT count(*) FROM pg_temp.t_res e WHERE e.v <> 'PASS'),\n"
            "    'fail_by', coalesce((SELECT jsonb_object_agg(f.p, f.n) FROM (SELECT split_part(e.k, '_', 1) AS p, count(*) AS n FROM pg_temp.t_res e WHERE e.v <> 'PASS' GROUP BY 1) f), '{}'::jsonb),\n"
            "    'fail', coalesce((SELECT jsonb_object_agg(f.k, f.v) FROM (SELECT e.k, e.v FROM pg_temp.t_res e WHERE e.v <> 'PASS' ORDER BY e.k LIMIT 200) f), '{}'::jsonb),\n"
            f"    'named', coalesce((SELECT jsonb_object_agg(e.k, e.v) FROM pg_temp.t_res e WHERE e.k = ANY ({named})), '{{}}'::jsonb), 'ms', ms);\nEND $h$;\n")
    return out


def main_block(call, units):
    out = [f"DO $g4293p4{call}$",
           "DECLARE res jsonb := '{}'; um jsonb := '{}'; meta jsonb; fin text; started numeric; t0 timestamptz;",
           "BEGIN",
           "  SELECT v INTO started FROM pg_temp.t_probe WHERE k = 't_start';",
           f"  meta := jsonb_build_object('call', '{call}', 'kit', '{KIT}', {META},",
           "    'fixture_ms', round(((SELECT v FROM pg_temp.t_probe WHERE k = 't_fx1') - (SELECT v FROM pg_temp.t_probe WHERE k = 't_fx0')) * 1000, 2),",
           "    'baseline_ms', round(((SELECT v FROM pg_temp.t_probe WHERE k = 't_b1') - (SELECT v FROM pg_temp.t_probe WHERE k = 't_fx1')) * 1000, 2));"]
    for u in units:
        out += [f"  -- unit {u}",
                f"  IF extract(epoch FROM clock_timestamp()) - started > {SKIP_AFTER_S} THEN",
                f"    res := res || jsonb_build_object('{u}', 'SKIPPED: the call has run ' || round(extract(epoch FROM clock_timestamp()) - started, 1) || ' s');",
                "  ELSE", "    t0 := clock_timestamp();", "    BEGIN",
                f"      res := res || jsonb_build_object('{u}', pg_temp.u_{u.lower()}());",
                "      RAISE EXCEPTION 'undo-unit';", "    EXCEPTION WHEN OTHERS THEN",
                f"      IF SQLERRM <> 'undo-unit' THEN res := res || jsonb_build_object('{u}', 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;",
                "    END;",
                f"    um := um || jsonb_build_object('{u}', round(extract(epoch FROM clock_timestamp() - t0) * 1000, 1));", "  END IF;"]
    out += ["  fin := jsonb_build_object('meta', meta || jsonb_build_object('unit_ms', um, 'total_s', round(extract(epoch FROM clock_timestamp()) - started, 3)), 'units', res)::text;",
            f"  RAISE EXCEPTION '{MARK} %', fin;", f"END\n$g4293p4{call}$;\n"]
    return '\n'.join(out)


stamp = lambda k: f"INSERT INTO pg_temp.t_probe (k, v) VALUES ('{k}', extract(epoch FROM clock_timestamp()));\n"


def call_text(call):
    if call == 's0':
        return s0_text()
    units = units_of(call)
    out = head(call, [u for u, _ in units]) + HELPERS
    if call == 'k':
        return out + pick(P2.K_HELPERS, ['k_scan', 'k_explain', 'k_list']) + K_FN + stamp('t_fx0') + fixtures() + stamp('t_fx1') + stamp('t_b1') + ''.join(k_unit(u) for u in K_UNITS) + k_main(K_UNITS)
    rows = [f"('{u}', {arr(MUTS[u]['stmts'], '$m$')})" for u, _ in units if u in MUTS]
    out += "CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\nINSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n"
    out += stamp('t_fx0') + fixtures() + stamp('t_fx1')
    fams = [f for f in ORDER if any(f in fs for _, fs in units)]
    if set(fams) & set(BASE_FAMS):
        out += ("-- before any group exists: the answers the brokerage without groups, and the admins of the other one, must keep byte for byte\nDO $base4293p4$\nBEGIN\n"
                + ''.join(f"  PERFORM pg_temp.setbase('{k}', ({c})::text);\n" for k, c in baseline_calls().items()) + "END\n$base4293p4$;\n")
    return out + stamp('t_b1') + checks_fn(fams) + ''.join(unit_fn(u, fs) for u, fs in units) + main_block(call, [u for u, _ in units])


# ------------------------------------------------------------------ the cost call
KDEALS = 2194                       # P2's size: the non-uploading deals of the brokerage (pm_comments 74a17e03)
K_SETS = {'cost_groups': ('OG', ['BA', 'AD'], ['SA', 'SB', 'SN', 'S2'], 'D_SA1'), 'cost_zero': ('OZ', ['BZ'], ['AZ', 'BZ', 'AZ', 'AZ'], 'E_AZ1')}
K_READERS = ['LIST', 'RM', 'TL', 'TG', 'TI', 'TR']
P2_BASE = {'today': '256 to 259 ms', 'BA': '4.10 ms', 'AD': '2.99 ms'}      # the list read at 2,194 deals, pm_comments 74a17e03
K_EVERY = 5                         # every fifth added deal has a checklist with two unchecked required items
n_bulk = lambda o: KDEALS - sum(1 for x in DEALS.values() if x[0] == o and x[2] != 'uploading')
K_FN = r"""-- P4: one timed cell. A tool: the fastest of reps calls, wall time as the portal's server sees it; a SQL text: EXPLAIN ANALYZE as the person.
CREATE FUNCTION pg_temp.k_late() RETURNS boolean LANGUAGE plpgsql AS $h$
BEGIN RETURN extract(epoch FROM clock_timestamp()) - (SELECT v FROM pg_temp.t_probe WHERE k = 't_start') > """ + str(CELL_SKIP_S) + r"""; END $h$;
CREATE FUNCTION pg_temp.k_tool(fn text, k text, extra text, reps integer) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE a jsonb; t0 timestamptz; ms numeric; best numeric;
BEGIN
  IF pg_temp.k_late() THEN RETURN jsonb_build_object('ok', false, 'err', 'SKIPPED: the call has run too long'); END IF;
  FOR i IN 1 .. reps LOOP
    PERFORM pg_temp.clear();
    t0 := clock_timestamp();
    a := pg_temp.tt_raw(fn, k, extra);
    ms := round(extract(epoch FROM clock_timestamp() - t0) * 1000, 2);
    best := least(best, ms);
  END LOOP;
  RETURN jsonb_build_object('ok', a -> 'ok', 'err', a -> 'error', 'ms', best, 'total', a #> '{result,total}', 'page', a #> '{result,page}');
END $h$;
CREATE FUNCTION pg_temp.k_sql(v text, q text, reps integer) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE e jsonb;
BEGIN
  IF pg_temp.k_late() THEN RETURN jsonb_build_object('ok', false, 'err', 'SKIPPED: the call has run too long'); END IF;
  e := pg_temp.k_explain(pg_temp.f(v), q, reps);
  RETURN jsonb_build_object('ok', e -> 'ok', 'err', e -> 'err', 'ms', e -> 'exec_ms', 'hits', e -> 'hits', 'rows', e -> 'rows');
END $h$;
"""


def k_seen(v, o, subs):
    """deals of brokerage o that v reads at the cost size"""
    n = n_bulk(o)
    return len(visible(v)) + sum(1 for i in range(1, n + 1) if sees(v, subs[i % 4]))


def k_open_missing(v, o, subs):
    n = n_bulk(o)
    return len(want_tool('TI', v)['ids']) + sum(1 for i in range(1, n + 1) if i % K_EVERY == 0 and sees(v, subs[i % 4]))


def k_grow(o, subs):
    """P2's list builder (gen_p2.k_grow), its brokerage, submitters, prefix and count changed"""
    t = '\n'.join(P2.k_grow(None, '100x'))
    for a, b in ((r"pg_temp.f('OG')", f"pg_temp.f('{o}')"), ("ARRAY['SA', 'SB', 'SN', 'S2']", 'ARRAY[' + ', '.join(lit(s) for s in subs) + ']'),
                 ('fx4293p2-bulk-', f'fx4293p4-bulk-{o.lower()}-'), (f'generate_series(1, {P2.size_rows("100x") - len(P2.FX_OG)})', f'generate_series(1, {n_bulk(o)})')):
        t = edit(t, a, b, 'k_grow')
    a = '  SET LOCAL session_replication_role = origin;'
    return edit(t, a, "  INSERT INTO public.submission_checklists (id, submission_id, template_name, sort_order)\n"
                f"  SELECT gen_random_uuid(), s.id, 'Fx bulk', 0 FROM public.transaction_submissions s WHERE s.organization_id = pg_temp.f('{o}') AND s.local_transaction_id LIKE 'fx4293p4-bulk-%' AND s.listing_price::int % {K_EVERY} = 0;\n"
                "  INSERT INTO public.submission_checklist_items (id, submission_id, submission_checklist_id, title, is_required, is_checked, sort_order, reviewer_checked)\n"
                "  SELECT gen_random_uuid(), h.submission_id, h.id, 'Fx bulk item ' || i, true, false, i, false\n"
                f"    FROM public.submission_checklists h JOIN public.transaction_submissions s ON s.id = h.submission_id, generate_series(1, 2) i\n   WHERE s.organization_id = pg_temp.f('{o}') AND h.template_name = 'Fx bulk';\n" + a, 'k_grow') + '\n'


def k_cell(r, v, o, one):
    if r == 'LIST':
        # read 1 of the Submissions page, as P2 measured it
        return f"pg_temp.k_sql('{v}', replace(pg_temp.k_list(), pg_temp.s('OG'), pg_temp.s('{o}')), 3)"
    if r == 'RM':
        return f"pg_temp.k_sql('{v}', format('SELECT * FROM public.broker_report_submissions_rows_multi(%L::uuid, NULL::uuid, NULL::text[], NULL::uuid[], NULL::timestamptz, NULL::timestamptz, ''newest'', 50, 0)', pg_temp.s('{o}')), 3)"
    c = TG_CALL(v, o, one) if r == 'TG' else T_CALL[r](v, o)
    return c.replace('pg_temp.tt(', 'pg_temp.k_tool(', 1)[:-1] + ', 2)'


def k_want(u):
    """{cell: the counts it must return}: a wrong count means the time is of another question"""
    o, vs, subs, _ = K_SETS[u]
    out = {}
    for v in vs:
        n, m = k_seen(v, o, subs), k_open_missing(v, o, subs)
        more = {'returned': 50, 'next_cursor': '50'}
        out.update({f'LIST|{v}': {'rows': n}, f'RM|{v}': {'rows': 50}, f'TL|{v}': {'total': n, 'page': more}, f'TG|{v}': {}, f'TI|{v}': {'page': more}, f'TR|{v}': {'total': n}})
        assert m > 50 and n > 50
    return out


def k_unit(u):
    o, vs, subs, one = K_SETS[u]
    cells = [(r, v) for r in K_READERS for v in vs]
    return (f"CREATE FUNCTION pg_temp.u_{u}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE r jsonb; cost jsonb := '{}';\nBEGIN\n" + (group_setup() if o == 'OG' else '')
            + ''.join(f"  cost := cost || jsonb_build_object('{r}|{v}', {k_cell(r, v, o, one)});\n" for r, v in cells)
            + "  RETURN jsonb_build_object('cost', cost);\nEND $h$;\n")


def k_main(units):
    """as main_block, the brokerage's list grown before each unit in the main block itself (SET LOCAL may not sit in a function here)"""
    t = main_block('k', units)
    for u in units:
        t = edit(t, f"      res := res || jsonb_build_object('{u}', pg_temp.u_{u}());", k_grow(K_SETS[u][0], K_SETS[u][2]) + "      um := um || jsonb_build_object('grow_" + K_SETS[u][0]
                 + f"', round(extract(epoch FROM clock_timestamp() - t0) * 1000, 1));\n      res := res || jsonb_build_object('{u}', pg_temp.u_{u}());", 'k_main')
    return t


# the kit's identity: the md5 of everything a call is judged against. An answer of another build is refused.
KIT = '0' * 32
KIT = md5(json.dumps([[f, [(c, cs) for c, cs in family(f)]] for f in ORDER], sort_keys=True) + json.dumps({u: [m['stmts'], m['red'], m['stay'], m['fams'], m['wrong']] for u, m in MUTS.items()})
          + HELPERS + fixtures() + K_FN + ''.join(pin_rows()) + json.dumps({u: k_want(u) for u in K_UNITS}))


@functools.lru_cache(maxsize=None)
def _files():
    out = {f'{REL}/{f}': call_text(c) for c, f in SEND}
    lines = ['# files in send order (generated by gen_p4.py; do not hand-edit): order, call, file, md5, units']
    lines += [f"{i}  {c}  {f}  {md5(out[f'{REL}/{f}'])}  {', '.join(u for u, _ in units_of(c)) if c != 's0' else 'pins (read-only)'}" for i, (c, f) in enumerate(SEND, 1)]
    out[f'{REL}/manifest.txt'] = '\n'.join(lines) + '\n'
    return out


def all_files():
    return dict(_files())


# ================================================================================================ static rules
ALLOWED_WRITES = {'auth.users', 'public.users', 'public.organizations', 'public.organization_plans', 'public.organization_members', 'public.org_ai_settings', 'public.transaction_submissions',
                  'public.submission_messages', 'public.submission_attachments', 'public.submission_comments', 'public.submission_checklists', 'public.submission_checklist_items',
                  'public.broker_report_definitions', 'public.mcp_settings', 'public.mcp_rate_counters'}
UPDATES = {'public.organization_members', 'public.mcp_settings'}      # the only tables updated: a fixture row, and the settings row (the call's portal secret)
nocomment = lambda t: re.sub(r'--[^\n]*', '', t)


def split_args(s, i):
    """the top-level arguments of the call whose '(' is at i: (count, index past ')'); quotes and nesting aware"""
    depth, n, some, j = 0, 0, False, i
    while j < len(s):
        c = s[j]
        if c == "'":
            j += 1
            while not (s[j] == "'" and s[j + 1:j + 2] != "'"):
                j += 2 if s[j] == "'" else 1
            some = True
        elif c in '([':
            depth += 1
            some = some or depth > 1
        elif c in ')]':
            depth -= 1
            if depth == 0:
                return (n + 1 if some else 0), j + 1
        elif c == ',' and depth == 1:
            n += 1
        elif not c.isspace():
            some = True
        j += 1
    return -1, j


def call_problems(o, call):
    """every pg_temp helper that is called is defined in the same file, with as many arguments"""
    bad, defs = [], {}
    code = nocomment(o)
    for m in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)(?=\()', code):
        defs.setdefault(m.group(1), set()).add(split_args(code, m.end())[0])
    tables = set(re.findall(r'CREATE TEMP TABLE (\w+)', code))
    for m in re.finditer(r'(?<!FUNCTION )pg_temp\.(\w+)(\s*\()?', code):
        n = m.group(1)
        if m.group(2) and n not in tables:
            got = split_args(code, m.end() - 1)[0]
            if n not in defs:
                bad.append(f'{call}: pg_temp.{n} is called and not defined in the file')
            elif got not in defs[n]:
                bad.append(f'{call}: pg_temp.{n} is called with {got} arguments, defined with {sorted(defs[n])}')
        elif n not in tables:
            bad.append(f'{call}: pg_temp.{n} is no table and no call of this file')
    return sorted(set(bad))


def key_problems(o, call):
    """every key a probe looks up is a key the fixture wrote (or a group or connection the kit made under that name)"""
    code = nocomment(o)
    known = set(KEYS) | {'RUN'} | set(GROUPS)
    conn = {'K_' + u for u in CONN}
    bad = [f"{call}: key '{k}' is not a fixture key" for k in re.findall(r"pg_temp\.(?:f|s|q)\('(\w+)'\)", code) if k not in known and k != 'H_']
    bad += [f"{call}: connection '{k}' is not made by the fixture" for k in re.findall(r"pg_temp\.(?:tt|tt_raw|k_tool)\('\w+', '(\w+)'", code) + re.findall(r"pg_temp\.logged\('(\w+)'\)", code) if k not in conn]
    for args in re.findall(r"pg_temp\.r[ms]\(('\w+'(?:, (?:NULL|'\w+'))+)\)", code):
        bad += [f"{call}: key '{k}' is not a fixture key" for k in re.findall(r"'(\w+)'", args) if k not in known]
    return bad


TABLE_LOCKS = [r'\bLOCK\b', r'\bALTER\b', r'\bDROP\b(?! TEMP)', r'\bTRUNCATE\b', r'\bCREATE\s+(?:UNIQUE\s+|CONSTRAINT\s+|OR\s+REPLACE\s+)?(?:POLICY|INDEX|TRIGGER|RULE|VIEW|MATERIALIZED)\b',
               r'\bCREATE\s+(?!TEMP\b)(?:UNLOGGED\s+)?TABLE\b', r'\b(?:GRANT|REVOKE)\b[^;]*\bON\s+(?:TABLE\b|ALL\b|public\.)', r'\b(?:REINDEX|CLUSTER|VACUUM|REFRESH|COMMENT\s+ON)\b']
STORED_OK = re.compile(r'CREATE OR REPLACE FUNCTION public\.\w+\(|GRANT EXECUTE ON FUNCTION public\._fx4293p4_\w+\(uuid\) TO authenticated;|GRANT CREATE ON SCHEMA public TO mcp_reader;'
                       r'|SET ROLE mcp_reader;|RESET ROLE;|REVOKE CREATE ON SCHEMA public FROM mcp_reader;')


def lock_problems(text, call):
    """no statement of the call, stored or not, may take a table-level lock beyond an ordinary read's or write's"""
    code = re.sub(r'ON COMMIT DROP', '', re.sub(r'/\*.*?\*/', '', nocomment(text), flags=re.S))
    bad = [f'{call}: takes a table lock: {m.group(0)[:60]}' for p in TABLE_LOCKS for m in re.finditer(p, code)]
    return bad + [f'{call}: a stored statement that is no function text or its grant: {x.strip()[:60]}' for x in re.findall(r'\$m\$(.*?)\$m\$', text, re.S) if not STORED_OK.match(x)]


@functools.lru_cache(maxsize=None)
def harness_one(text, call):
    bad = []
    o = G1.own(text)
    bad += call_problems(o, call) + key_problems(o, call) + lock_problems(text, call)
    bad += [x for x in P2.role_problems(o, call)] if call != 's0' else []
    bad += [f'{call}: call shape: {p}' for p in call_shape.rolled_back(text)]
    for p in G1.FORBIDDEN + [r'\bLOCK\s+(TABLE|public\.|ONLY)']:
        if re.search(p, nocomment(text), re.I):
            bad.append(f'{call}: forbidden: {p}')
    if re.search(r'\bCOMMIT\b', re.sub(r'ON COMMIT DROP', '', nocomment(o))):
        bad.append(f'{call}: COMMIT')
    if not o.rstrip().endswith(f"  RAISE EXCEPTION '{MARK} %', fin;\nEND\n$g4293p4{call}$;"):
        bad.append(f'{call}: the main block does not end in the unconditional answer RAISE')
    if len(re.findall(r'^DO \$g4293', o, re.M)) != 1:
        bad.append(f'{call}: not exactly one main block')
    first = '\n'.join(o.split('\n')[:12])
    for s in (f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL lock_timeout = '3s';", "SET LOCAL idle_in_transaction_session_timeout = '60s';"):
        if s not in first:
            bad.append(f'{call}: {s} not set first')
    writes = re.findall(r'\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+' + G1.TABLE_RE, o)
    for verb, t in writes:
        if t not in ALLOWED_WRITES or (verb == 'UPDATE' and t not in UPDATES) or (verb.startswith('DELETE') and t != 'public.mcp_rate_counters'):
            bad.append(f'{call}: {verb} {t}, outside the footprint')
    if call == 's0' and writes:
        bad.append('s0: writes a table: it must be read-only')
    if re.search(r'\b(CREATE|ALTER|DROP)\s+(OR\s+REPLACE\s+)?(FUNCTION|TABLE|INDEX|TRIGGER)\s+public\.', o, re.I) or re.search(r'\b(CREATE|ALTER|DROP)\s+POLICY\b', o, re.I):
        bad.append(f'{call}: DDL on a public object in the call text (only a stored mutant may)')
    if call == 'k' and '$m$' in text:
        bad.append('k: the cost call changes no product object')
    if re.search(r"set_config\(\s*'session_replication_role'", o, re.I):
        bad.append(f'{call}: session_replication_role set by set_config()')
    for fm in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\((.*?)\$h\$(.*?)\$h\$;', o, re.S):
        if 'session_replication_role' in fm.group(3):
            bad.append(f'{call}: pg_temp.{fm.group(1)} sets session_replication_role inside a function')
    if call != 's0':
        fx = o[o.index('DO $fx$'):o.index('$fx$;')] if 'DO $fx$' in o else ''
        if not all(G1.ledger(v) in fx and 'NOT ' + G1.ledger(v) not in fx for v in NEEDS) or fn_at(P2.SET_SIGS['my_reviewable_submitters'], P2.SET_PINS['my_reviewable_submitters']) not in fx:
            bad.append(f'{call}: the fixture does not refuse unless {", ".join(NEEDS)} are applied and the rule is at its body')
        if "'the admin''s report lists" not in fx or "'the admin''s team list has" not in fx:
            bad.append(f'{call}: the fixture does not prove that the readers answer at all')
        if text.count('CREATE FUNCTION pg_temp.team_connect(') != 1 or len(re.findall(r'INSERT\s+INTO\s+public\.mcp_|pg_temp\.chain\(', o)) != 2:
            bad.append(f'{call}: a team connection is made outside pg_temp.team_connect')
    if call in CALLS:
        for u, _ in units_of(call):
            if u in MUTS and text.count(f"('{u}', {arr(MUTS[u]['stmts'], '$m$')})") != 1:
                bad.append(f'{call}: the stored {u} is not the declared mutant')
    for u in re.findall(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', o):
        if u != '00000000-0000-0000-0000-000000000000':
            bad.append(f'{call}: a UUID literal other than the all-zero one: {u}')
    if re.search(r'@(?!example\.test)[a-z0-9.-]+\.[a-z]{2,}', o, re.I):
        bad.append(f'{call}: an email address outside example.test')
    return bad


def static_problems(files, muts=None):
    muts = muts or MUTS
    bad = []
    for c, f in SEND:
        bad += harness_one(files[f'{REL}/{f}'], c)
    want = [f'{i}  {c}  {f}  {md5(files[f"{REL}/{f}"])}' for i, (c, f) in enumerate(SEND, 1)]
    got = [l for l in files[f'{REL}/manifest.txt'].split('\n') if l and not l.startswith('#')]
    if [l.rsplit('  ', 1)[0] for l in got] != want:
        bad.append('manifest: not the files in send order with their md5')
    names = names_of(ORDER)
    if len(set(names)) != len(names):
        bad.append('duplicate check names')
    placed = [u for x in CALLS.values() for u in x[1]]
    if sorted(placed) != sorted(muts) or len(set(placed)) != len(placed):
        bad.append('every mutation must be placed in exactly one call')
    for u, m in muts.items():
        run = names_of(m['fams'])
        lost = [n for n in [*m['red'], *m['stay']] if n not in run]
        if lost or not m['red'] or set(m['red']) & set(m['stay']):
            bad.append(f'{u}: its families do not run {lost}, or its lists are empty or overlap')
        want = {n: w for f in m['fams'] for _, cs in family(f) for n, _, w in cs}
        if not [n for n in m['stay'] if not (isinstance(want.get(n), dict) and 'error' in want[n])]:
            bad.append(f'{u}: no answered check that must stay')
        if [n for n in m['red'] if n in want and (same(want[n], m['wrong'][n]) or no_answer(json.dumps(m['wrong'][n])))]:
            bad.append(f'{u}: a named red whose wrong answer is the right one, or no answer')
        if any(len(json.dumps(x)) > 280 for x in m['wrong'].values()):
            bad.append(f'{u}: a wrong answer longer than the 300 characters an answer keeps')
        call_of = {n: c for f in m['fams'] for c, cs in family(f) for n, _, _ in cs}
        exact = {c for n, c in call_of.items() if n in m['red'] and not isinstance(m['wrong'][n], bool)}
        if [n for n in m['red'] if n in call_of and isinstance(m['wrong'][n], bool) and not any(c in call_of[n] for c in exact)]:
            bad.append(f'{u}: a "same text" red without a red that names the answer of the same call')
        if any('pg_temp' in s or re.search(r'\bt_(fx|sql|base|res|probe|tx)\b', s) for s in m['stmts']):
            bad.append(f'{u}: a stored statement names the kit')
        if any(re.search(r'\bLOCK\b|\bCOMMIT\b', nocomment(s)) for s in m['stmts']):
            bad.append(f'{u}: a stored statement locks or commits')
    for f in READERS:      # a reader no control reddens is not proven
        if not any(fam_of(n) == f for m in muts.values() for n in m['red']):
            bad.append(f'{f}: no mutation reddens this reader')
        if not any(fam_of(n) == f for n in muts['M_full_brokers']['red']) or not any(fam_of(n) == f for n in muts['M_submitters_all']['red']):
            bad.append(f'{f}: the group rule removed is not named red on this reader')
    return bad


def dir_problems():
    want = {f for _, f in SEND} | {'manifest.txt', 'README.md', 'gen_p4.py'}
    have = {f for f in os.listdir(HERE) if not f.startswith(('.', '__'))}
    return [f'folder: {sorted(have ^ want)} differ from the manifest'] if have != want else []


# ================================================================================================ judge
def cost_lines(vals):
    out = [f'cost at {KDEALS} deals (no limit is set here); beside it P2\'s list read at the same size: today\'s policy {P2_BASE["today"]}, the group rule BA {P2_BASE["BA"]}, AD {P2_BASE["AD"]}']
    who = {'BA': 'a group broker', 'AD': 'a brokerage admin', 'BZ': 'a broker of the brokerage without groups'}
    for v, w in who.items():
        c = {k.split('|')[0]: x for k, x in vals.items() if k.endswith('|' + v)}
        out.append(f'  {v} ({w}): ' + '; '.join(f"{r} {c[r].get('ms')} ms" + (f" [{c[r]['hits']} hits]" if c[r].get('hits') is not None else '') for r in K_READERS if r in c))
    return out


same = lambda x, y: x == y and isinstance(x, bool) == isinstance(y, bool)


def no_answer(v):
    """is this value of a check a reader that did not answer: nothing, null, an error, or a refusal. "not_found" IS an answer (a deal
    the person may not read); it counts as a red only where the mutant must give exactly that"""
    v = v[6:] if v.startswith('FAIL: ') else v
    return v in ('(no value)', '-', 'null') or v.lstrip('"').startswith('ERR ') or bool(re.search(r'"error": (?!"not_found")|"ok": false', v)) or '["-"]' in v


def red_problem(name, got, wrong):
    """why a named red does not count (None: the reader answered, and with exactly the mutant's wrong answer)"""
    if no_answer(got):
        return f'{name}: the reader did not answer ({got[:80]}): not a proven red'
    try:
        v = json.loads(got[6:])
    except ValueError:
        return f'{name}: unreadable value {got[:80]}'
    return None if same(v, wrong) else f'{name}: answered {got[6:90]}, the mutant gives {json.dumps(wrong)[:90]}'


def judge(text, want=None, green_ok=False):
    got, probs = G1.extract(text, MARK)
    lines = []
    if re.search(r'HTTP 200', text):
        probs.append('HTTP 200: a call COMMITTED: STOP and report')
    if text.count('kt-sql: HTTP 400') < len(got):
        probs.append('an answer without its "kt-sql: HTTP 400" line: the file is not as the sender saved it')
    for c in ([want] if want else [c for c, _ in SEND]):
        a = got.get(c)
        if a is None:
            err = re.findall(r'ERROR:\s+(\w{5}): ([^\\\n]{0,160})', '\n'.join(l for l in text.split('\n') if MARK not in l))
            probs.append(f'{c}: no answer' + (f'; the file holds SQLSTATE {err[-1][0]}: {err[-1][1]}' if err else ''))
            continue
        meta = a.get('meta') or {}
        if meta.get('kit') != KIT:
            probs.append(f'{c}: answered by another build of this kit ({meta.get("kit")}, not {KIT})')
        if meta.get('needs') != [True] * len(NEEDS):
            probs.append(f'{c}: the ledger does not hold {", ".join(NEEDS)}: {meta.get("needs")}')
        lines.append(f"{c}: ledger max {meta.get('ledger_max')}; total_s {meta.get('total_s')}; fixture_ms {meta.get('fixture_ms')}; unit_ms {json.dumps(meta.get('unit_ms'))}")
        if c == 's0':
            if a.get('bad') != [] or a.get('n') != len(pin_rows()):
                probs.append(f's0: {a.get("n")} pins (want {len(pin_rows())}), not as pinned: {a.get("bad")}')
            lines.append(f"s0: select policy md5 {a.get('select_policy_md5')}")
            continue
        if meta.get('other_groups') and c == 'c1':
            lines.append(f"c1: note: {meta['other_groups']} live groups of other brokerages existed: the zero-group baseline is \"no group in the fixture's brokerages\", not \"the tables empty\"")
        units = a.get('units') or {}
        extra = sorted(set(units) - {u for u, _ in units_of(c)})
        if extra:
            probs.append(f'{c}: units this kit does not have: {extra}')
        if c == 'k':
            vals = {}
            for u in K_UNITS:
                r = units.get(u)
                if not isinstance(r, dict):
                    probs.append(f'k/{u}: {r if r is not None else "missing"}')
                    continue
                for cell, w in k_want(u).items():
                    x = (r.get('cost') or {}).get(cell)
                    if not isinstance(x, dict) or x.get('ok') is not True or not isinstance(x.get('ms'), (int, float)):
                        probs.append(f'k/{u}: {cell} not measured: {x and x.get("err")}')
                    elif any(x.get(p) != y for p, y in w.items()):
                        probs.append(f'k/{u}: {cell} answered {[x.get(p) for p in w]}, want {list(w.values())}: the time is of another question')
                    if isinstance(x, dict):
                        vals[cell] = x
            lines += cost_lines(vals)
            continue
        for u, fams in units_of(c):
            r = units.get(u)
            if not isinstance(r, dict):
                probs.append(f'{c}/{u}: {r if r is not None else "missing"}')
                continue
            want_n = len(names_of(fams))
            if u not in MUTS:
                if r.get('n') != want_n or r.get('nfail') != 0:
                    probs.append(f'{c}/{u}: {r.get("n")} checks (want {want_n}), {r.get("nfail")} not PASS ({P2.kinds(r)}): ' + ', '.join(f'{k}={v}' for k, v in list((r.get('fail') or {}).items())[:12]))
                lines.append(f'{c}/{u}: {(r.get("n") or 0) - (r.get("nfail") or 0)}/{want_n} PASS; ms {json.dumps(r.get("ms"))}')
                continue
            m, named = MUTS[u], r.get('named') or {}
            for k in ('T_applied', 'T_live'):
                if r.get(k) != 'PASS':
                    probs.append(f'{c}/{u}: {k} {r.get(k)}')
            if not str(r.get('mutation')).startswith(f'MUTATION APPLIED {u}: ') or m['show'].split('(')[0].split('.')[-1] not in str(r.get('mutation')):
                probs.append(f'{c}/{u}: the changed text was not read back: {r.get("mutation")}')
            if r.get('n') != want_n:
                probs.append(f'{c}/{u}: {r.get("n")} checks (want {want_n})')
            lost = [k for k in [*m['red'], *m['stay']] if k not in named]
            green = [k for k in m['red'] if named.get(k) == 'PASS']
            moved = [k for k in m['stay'] if k in named and named[k] != 'PASS']
            if lost:
                probs.append(f'{c}/{u}: named checks missing: {lost}')
            if green and not green_ok:
                probs.append(f'{c}/{u}: the mutation stays green on {green}')
            for k in m['red']:
                if k in named and named[k] != 'PASS':
                    x = red_problem(k, str(named[k]), m['wrong'][k])
                    if x:
                        probs.append(f'{c}/{u}: {x}')
            fail = r.get('fail') or {}
            if len(fail) != r.get('nfail'):
                probs.append(f'{c}/{u}: {r.get("nfail")} checks failed, {len(fail)} are listed')
            broke = [k for k, v in fail.items() if k not in m['red'] and v != 'FAIL: null' and no_answer(str(v))]      # null is the right total of no rows
            if broke:
                probs.append(f'{c}/{u}: readers that did not answer in the mutant: {broke[:8]}')
            if moved:
                probs.append(f'{c}/{u}: red where the mutant should change nothing: {moved}: it is not the mutant it claims to be')
            lines.append(f"{c}/{u}: red by reader {json.dumps(r.get('fail_by'))} of {len(m['red'])} named; changed for {(r.get('ms') or {}).get('changed_for')} ms")
    return probs, lines


# ================================================================================================ selftest
def planted():
    out = {}
    meta = lambda c: {'call': c, 'kit': KIT, 'needs': [True] * len(NEEDS), 'ledger_max': P2.V, 'other_groups': 0, 'total_s': 5}
    out['s0'] = {'meta': meta('s0'), 'n': len(pin_rows()), 'bad': []}
    for c in CALLS:
        units = {}
        for u, fams in units_of(c):
            n = len(names_of(fams))
            if u in MUTS:
                m = MUTS[u]
                units[u] = {'T_applied': 'PASS', 'T_live': 'PASS', 'mutation': f"MUTATION APPLIED {u}: {m['show']}", 'n': n, 'nfail': len(m['red']), 'fail_by': {}, 'fail': {k: 'FAIL: ' + json.dumps(m['wrong'][k]) for k in m['red']},
                            'named': {**{k: 'FAIL: ' + json.dumps(m['wrong'][k]) for k in m['red']}, **{k: 'PASS' for k in m['stay']}}}
            else:
                units[u] = {'n': n, 'nfail': 0, 'fail': {}, 'fail_by': {}, 'named': {}}
        out[c] = {'meta': meta(c), 'units': units}
    out['k'] = {'meta': meta('k'), 'units': {u: {'cost': {cell: {'ok': True, 'ms': 3.1, 'hits': 90, **w} for cell, w in k_want(u).items()}} for u in K_UNITS}}
    return out


# as kt-sql saves a file: one JSON line with the server's message, then its status line
raw = lambda a: json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {MARK} {json.dumps(a)}\nCONTEXT:  PL/pgSQL function inline_code_block line 9 at RAISE\n'}) + '\nkt-sql: HTTP 400\n'
wrap = lambda answers: ''.join(raw(a) for a in answers.values())
mutate = G1.mutate


def static_plants():
    base = all_files()
    p = lambda c: f'{REL}/{dict(SEND)[c]}'
    sub = lambda c, old, new, n=None: {**base, p(c): edit(base[p(c)], old, new, 'plant') if n is None else base[p(c)].replace(old, new, n)}
    tail = f"  RAISE EXCEPTION '{MARK} %', fin;"
    led = G1.ledger(P2.V)
    return [
        ('a COMMIT', ': COMMIT', sub('c1', tail, '  COMMIT;\n' + tail)),
        ('the answer RAISE made a NOTICE', 'unconditional answer RAISE', sub('c1', tail, tail.replace('EXCEPTION', 'NOTICE'))),
        ('a statement after the main block', 'call shape', {**base, p('c2'): base[p('c2')] + 'SELECT 1;\n'}),
        ('a LOCK TABLE', 'takes a table lock: LOCK', sub('c3', tail, '  LOCK TABLE public.users;\n' + tail)),
        *[(f'{what} in a unit', 'takes a table lock', sub('c3', '  t_mut := clock_timestamp();\n', f"  EXECUTE '{q}';\n  t_mut := clock_timestamp();\n", 1)) for what, q in (
            ('ALTER POLICY', 'ALTER POLICY x ON public.transaction_submissions USING (true)'), ('ALTER TABLE', 'ALTER TABLE public.transaction_submissions ENABLE ROW LEVEL SECURITY'),
            ('CREATE POLICY', 'CREATE POLICY x ON public.transaction_submissions USING (true)'), ('DROP POLICY', 'DROP POLICY x ON public.transaction_submissions'),
            ('CREATE INDEX', 'CREATE INDEX x ON public.transaction_submissions (id)'), ('CREATE TRIGGER', 'CREATE TRIGGER x BEFORE UPDATE ON public.users'),
            ('TRUNCATE', 'TRUNCATE public.users'), ('a table grant', 'GRANT SELECT ON public.users TO anon'))],
        ('ALTER POLICY as a stored mutant', 'takes a table lock', sub('c3', "('M_readers_bypass', ARRAY[", f"('M_x', ARRAY[$m${P2.SEL_OLD}$m$]::text[]),\n('M_readers_bypass', ARRAY[")),
        ('a stored statement of another kind', 'no function text or its grant', sub('c3', "('M_readers_bypass', ARRAY[", "('M_x', ARRAY[$m$DELETE FROM public.users;$m$]::text[]),\n('M_readers_bypass', ARRAY[")),
        ('pg_sleep', 'pg_sleep', sub('c1', tail, '  PERFORM pg_sleep(1);\n' + tail)),
        ('a write outside the footprint', 'outside the footprint', sub('c1', tail, '  INSERT INTO public.org_deals (organization_id) VALUES (NULL);\n' + tail)),
        ('an update of a table that is only inserted into', 'UPDATE public.transaction_submissions, outside', sub('c1', tail, "  UPDATE public.transaction_submissions SET status = 'x';\n" + tail)),
        ('s0 writes', 's0: writes', sub('s0', tail, '  DELETE FROM public.mcp_rate_counters;\n' + tail)),
        ('DDL in the call text', 'DDL on a public object', sub('c4', tail, '  ALTER POLICY x ON public.users USING (true);\n' + tail)),
        ('a mutant in the cost call', 'changes no product object', sub('k', tail, '  PERFORM $m$x$m$;\n' + tail)),
        ('a helper called and not defined', 'not defined in the file', sub('c1', tail, "  PERFORM pg_temp.nosuch('x');\n" + tail)),
        ('a helper called with one argument too few', 'is called with 3 arguments', sub('c1', "a := pg_temp.rm('SA', 'OG', NULL, NULL);", "a := pg_temp.rm('SA', 'OG', NULL);")),
        ('a probe key the fixture did not write', "key 'D_SX1' is not a fixture key", sub('c1', "|| ', ' || pg_temp.q('D_SA2'))", "|| ', ' || pg_temp.q('D_SX1'))", 1)),
        ('a probe through a connection nobody made', "connection 'K_ZZ' is not made", sub('c1', "'mcp_team_report', 'K_BB'", "'mcp_team_report', 'K_ZZ'")),
        ('a report probe of an unknown person', "key 'ZZ' is not a fixture key", sub('c1', "a := pg_temp.rm('SN', 'OG', NULL, NULL);", "a := pg_temp.rm('ZZ', 'OG', NULL, NULL);")),
        ('a query run as the API role calls a kit helper', 'a query text names pg_temp', sub('c1', "a := pg_temp.rm('SN', 'OG', NULL, NULL);", "a := pg_temp.j(pg_temp.call_as(pg_temp.f('SN'), 'SELECT pg_temp.ks(NULL)', 'authenticated'));")),
        ('a helper reads a kit table while it runs as the API role', 'while it runs as an API role', sub('k', "|| q INTO j;", "|| (SELECT v::text FROM pg_temp.t_fx LIMIT 1) INTO j;")),
        ('the P2 precondition turned round', 'does not refuse unless', sub('c2', f' AND {led}\n', f' AND NOT {led}\n')),
        ('the rule pin dropped from the fixture', 'does not refuse unless', sub('c2', f"    AND {fn_at(P2.SET_SIGS['my_reviewable_submitters'], P2.SET_PINS['my_reviewable_submitters'])}\n", '')),
        ('the proof that the readers answer dropped', 'answer at all', sub('c3', "'the admin''s team list has", "'the list has")),
        ('a second way to make a team connection', 'outside pg_temp.team_connect', sub('c1', tail, "  PERFORM pg_temp.chain('K_X', 'BA', 'mcp:team');\n" + tail)),
        ('a stored mutant edited', 'the stored M_zero_arm_lost is not', sub('c1', "AND (f.role IN ('admin', 'it_admin'))\n", "AND true\n")),
        ('session_replication_role by set_config', 'by set_config()', sub('c1', tail, "  PERFORM set_config('session_replication_role', 'replica', true);\n" + tail)),
        ('a real-looking UUID', 'UUID literal', sub('c1', tail, "  PERFORM '12345678-1234-1234-1234-123456789abc'::uuid;\n" + tail)),   # pii-allow-uuid: planted fault, a counting pattern
        ('an email outside example.test', 'email address', sub('c1', tail, "  PERFORM 'someone@keepr.example.com';\n" + tail)),
        ('statement_timeout 120s', 'statement_timeout', sub('c1', f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL statement_timeout = '120s';")),
        ('the manifest in another order', 'manifest', {**base, f'{REL}/manifest.txt': base[f'{REL}/manifest.txt'].replace('1  s0', '9  s0')}),
    ]


def selftest(green_ok=False):
    good = planted()
    J = lambda text, want=None: judge(text, want, green_ok)[0]
    ut = lambda c, u, *p: [c, 'units', u, *p]

    def all_red(c, u, value):
        """the reviewer's faults (pm_comments 02929ac9): every named check of a mutant answers `value`: the reader broke, nothing leaked"""
        vals = {k: value for k in MUTS[u]['red']}
        x = mutate(good, ut(c, u, 'named'), {**good[c]['units'][u]['named'], **vals})
        return wrap(mutate(x, ut(c, u, 'fail'), vals))
    one_val = lambda c, u, k, v: wrap(mutate(mutate(good, ut(c, u, 'named', k), v), ut(c, u, 'fail', k), v))
    cases = [
        ('every answer good', wrap(good), None, False),
        *[(f'{c} alone, judged as {c}', raw(good[c]), c, False) for c, _ in SEND],
        ('s0 alone judged as all calls', raw(good['s0']), None, True),
        ('an HTTP 200 line beside good answers', wrap(good) + 'kt-sql: HTTP 200\n', None, True),
        ('the status line missing', raw(good['c1']).replace('kt-sql: HTTP 400\n', ''), 'c1', True),
        ('a timeout: no marker', json.dumps({'message': 'Failed to run sql query: ERROR:  57014: canceling statement due to statement timeout\n'}) + '\nkt-sql: HTTP 400\n', 'c1', True),
        ('an empty file', '', 'c2', True),
        ('another build of the kit', wrap(mutate(good, ['c2', 'meta', 'kit'], '0' * 32)), None, True),
        ('P2 not in the ledger', wrap(mutate(good, ['c1', 'meta', 'needs'], [True, True, False])), None, True),
        ('s0: a body not at its pin', wrap(mutate(good, ['s0', 'bad'], ['broker_report_scope body'])), 's0', True),
        ('s0: fewer pins than the kit has', wrap(mutate(good, ['s0', 'n'], 3)), 's0', True),
        ('a clean check red', wrap(mutate(good, ut('c1', 'clean_truth', 'nfail'), 1)), 'c1', True),
        ('a clean unit with a check missing', wrap(mutate(good, ut('c1', 'clean_zero', 'n'), 5)), 'c1', True),
        ('a mutation that did not apply', wrap(mutate(good, ut('c2', 'M_full_brokers', 'T_applied'), 'FAIL: ERR')), None, True),
        ('a mutation not live', wrap(mutate(good, ut('c2', 'M_full_brokers', 'T_live'), 'FAIL: x')), None, True),
        ('the changed text not read back', wrap(mutate(good, ut('c3', 'M_rows_definer', 'mutation'), 'MUTATION APPLIED M_rows_definer: -')), None, True),
        ('no read-back at all', wrap(mutate(good, ut('c3', 'M_rows_definer', 'mutation'), KeyError)), None, True),
        ('a mutation that stays green', wrap(mutate(good, ut('c2', 'M_full_brokers', 'named', 'TI_BA_ids'), 'PASS')), None, True),
        ('the wrong-total mutant also moves the rows', wrap(mutate(good, ut('c3', 'M_rows_total_orgwide', 'named', 'TL_BA_ids'), 'FAIL: x')), None, True),
        ('SR fault 1: M_readers_bypass, every named answer "(no value)"', all_red('c3', 'M_readers_bypass', 'FAIL: (no value)'), None, True),
        ('SR fault 2: M_submitters_all, every named answer "(no value)"', all_red('c2', 'M_submitters_all', 'FAIL: (no value)'), None, True),
        ('SR fault 3: M_team_org_agent, every answer an error', all_red('c4', 'M_team_org_agent', 'FAIL: {"error": "error"}'), None, True),
        *[(f'one named red is {what}', one_val('c2', 'M_full_brokers', 'TL_BA_total', 'FAIL: ' + v), None, True) for what, v in
          (('no value', '(no value)'), ('null', 'null'), ('a refusal', '{"ok": false, "error": "rate_limited"}'), ('an SQL error', '"ERR 42501 permission denied"'), ('no list', '["-"]'), ('another number', '5'))],
        ('an unnamed check of a mutant did not answer', wrap(mutate(mutate(good, ut('c2', 'M_full_brokers', 'fail', 'TL_IT_total'), 'FAIL: (no value)'), ut('c2', 'M_full_brokers', 'nfail'),
                                                                 len(MUTS['M_full_brokers']['red']) + 1)), None, True),
        ('failing checks not all listed', wrap(mutate(good, ut('c2', 'M_full_brokers', 'nfail'), 99)), None, True),
        ("the admin's answer moved in M_full_brokers", wrap(mutate(good, ut('c2', 'M_full_brokers', 'named', 'TI_AD_ids'), 'FAIL: (no value)')), None, True),
        ('a unit errored', wrap(mutate(good, ut('c4', 'M_scope_own'), 'ERROR 42501 x')), None, True),
        ('a unit skipped for time', wrap(mutate(good, ut('c4', 'M_scope_own'), 'SKIPPED: the call has run 22.4 s')), None, True),
        ('a unit the kit does not have', wrap(mutate(good, ut('c4', 'M_new'), {})), None, True),
        ('a cost cell not measured', wrap(mutate(good, ut('k', 'cost_groups', 'cost', 'TI|BA'), {'ok': False, 'err': 'timeout'})), 'k', True),
        ('a cost cell missing', wrap(mutate(good, ut('k', 'cost_zero', 'cost', 'TR|BZ'), KeyError)), 'k', True),
        ("a cost cell that counted another group's deals", wrap(mutate(good, ut('k', 'cost_groups', 'cost', 'TR|BA', 'total'), KDEALS)), 'k', True),
        ('a slow cost cell is reported, not judged', wrap(mutate(good, ut('k', 'cost_groups', 'cost', 'TI|BA', 'ms'), 9000.5)), 'k', False),
        ('a missing call', wrap(mutate(good, ['c3'], KeyError)), None, True),
    ]
    wrong = 0

    def say(ok, text):
        nonlocal wrong
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + text)
    for what, text, want, bad in cases:
        got = J(text, want)
        say(bool(got) == bad, what + (f' (found: {got[0][:110]})' if got else ' (clean)'))
    say(any('57014' in x for x in J(next(t for w, t, *_ in cases if w.startswith('a timeout')), 'c1')), 'a call without an answer names its SQLSTATE')
    say(any('live groups of other brokerages' in x for x in judge(wrap(mutate(good, ['c1', 'meta', 'other_groups'], 2)), 'c1')[1]), 'groups of other brokerages are noted beside the zero-group comparison')
    # the reading of a file as the sender really saved it: P2's committed answer, its marker and shape
    a_, errs = G1.extract(G1.real_answer('p2b-cost-2026-12-24.raw', []), P2.MARK)
    say(list(a_) == ['k'] and not errs, "a file kt-sql really saved (P2's) is read by the same reader")
    one = [(c, u, k) for c, x in CALLS.items() for u in x[1] for k in MUTS[u]['red']]
    missed = [f'{u}: only {k} stays green' for c, u, k in one if not J(wrap({c: mutate(good, ut(c, u, 'named', k), 'PASS')[c]}), c)]
    say(not missed, f'each named check alone staying green is caught ({len(one)} plants)' + '; '.join(missed)[:300])
    # the model, not only the SQL: what each viewer sees before and after the groups must differ where a control relies on it
    for v, w in (('BA', ['D_BA1', 'D_S21', 'D_SA1', 'D_SA2']), ('BB', ['D_S21', 'D_SB1', 'D_SB2']), ('BN', ['D_BN1']), ('AD', sorted(d for d in OGD if d != 'D_UP')), ('IT', sorted(d for d in OGD if d != 'D_UP')), ('BZ', sorted(OZD))):
        say(sorted(visible(v)) == w, f'{v} reads {", ".join(w)}')
    # each red list against the model: the named answers under the mutant differ from the wanted ones, the "stay" answers do not
    for u, (model, only) in MODELS.items():
        w, x = wanted(), wanted(model)
        run = [n for n in w if only is None or fam_of(n) in only]
        moved = {n for n in run if w[n] != x[n]}
        m = MUTS[u]
        say(set(m['red']) <= moved | set(LIKE) | {n for n in m['red'] if n.startswith('ZE_')} and not set(m['stay']) & moved,
            f"{u}: the model of it moves {len(moved)} answers, every named one among them" + str(sorted(set(m['red']) - moved))[:200])
    total = len(visible('AD'))
    say(all(total != len(visible(v)) for v in ('BA', 'BB', 'BN')) and all(sum(DEALS[d][7] for d in visible(v)) != DEALS[e][7] for v, e in (('BA', 'D_SA1'), ('BA', 'D_BA1'), ('BB', 'D_SB1'))),
        'a brokerage-wide total, and a message count over every readable deal, differ from the wanted counts of the named checks')
    for u, m in MUTS.items():
        print(f"MUTANT {u}: {m['why']}; red by reader: " + ', '.join(f"{f} {sum(fam_of(n) == f for n in m['red'])}" for f in ORDER if any(fam_of(n) == f for n in m['red']))
              + (f"; must stay: {', '.join(m['stay'])}" if m['stay'] else ''))
        committed = ''.join([P2.MIGRATION, G2.MIGRATION, *STMT.values()])
        say(any(s not in committed and not s.startswith(('GRANT', 'SET', 'RESET', 'REVOKE')) for s in m['stmts']), f'{u} differs from the committed text')
    for what, rule, plant in static_plants():
        got = [p for p in static_problems(plant) if rule in p]
        wrong += 0 if got else 1
        print(('STATIC RED ' if got else 'BAD static rule did not fire: ') + what + (f': {got[0][:120]}' if got else f' (wanted: {rule})'))
    fewer = {u: {**m, 'red': [n for n in m['red'] if fam_of(n) != 'TI']} for u, m in MUTS.items()}
    say(any('TI: no mutation reddens' in p for p in static_problems(all_files(), fewer)), 'a reader that no control reddens is reported')
    print('checks per unit: ' + '; '.join(f'{c} ' + ', '.join(f'{u} {len(names_of(f))}' for u, f in units_of(c)) for c in CALLS))
    print(f'checks in all: {len(names_of(ORDER))}; pins in s0: {len(pin_rows())}; mutation units: {len(MUTS)}; kit {KIT}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def footprint():
    o = G1.own('\n'.join(all_files().values()))
    tabs = lambda verb: ', '.join(sorted({m.group(1) for m in re.finditer(rf'\b{verb}\s+' + G1.TABLE_RE, o)}))
    return '\n'.join([f'calls: {len(SEND)} (' + ', '.join(f'{c} {f}' for c, f in SEND) + '); each ends in RAISE (rolled back); s0 writes nothing',
                      'INSERT: ' + tabs(r'INSERT\s+INTO'), 'UPDATE: ' + tabs('UPDATE'), 'DELETE: ' + tabs(r'DELETE\s+FROM'),
                      'through product functions: organization_groups, organization_group_members; mcp_oauth_clients, mcp_authorization_requests, mcp_authorization_codes, mcp_connections, mcp_tokens,'
                      ' ai_app_connect_notices; per tool call mcp_call_log, mcp_rate_counters, mcp_connections.last_used_at',
                      'locks: README.md, "Locks"'])


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd in ('write', 'check'):
        files, bad = all_files(), []
        for p, t in files.items():
            fp = os.path.join(REPO, p)
            if cmd == 'write':
                with open(fp, 'w', encoding='utf-8') as f:
                    f.write(t)
                print(f'wrote {p} ({md5(t)})')
            elif not os.path.exists(fp) or open(fp, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen_p4.py writes')
        bad += static_problems(files) + (dir_problems() if cmd == 'check' else [])
        print('\n'.join(bad) if bad else f'static rules OK ({len(files)} files' + (', all as generated)' if cmd == 'check' else ')'))
        return 1 if bad else 0
    if cmd == 'footprint':
        print(footprint())
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        want = argv[3] if len(argv) == 4 else None
        probs, lines = judge(open(argv[2], encoding='utf-8').read(), want)
        print('\n'.join(lines))
        print('\n'.join('PROBLEM ' + p for p in probs) if probs else f'P4 {want or "all calls"}: OK')
        return 1 if probs else 0
    if cmd == 'selftest':
        return selftest(green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
