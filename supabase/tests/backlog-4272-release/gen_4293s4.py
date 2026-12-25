#!/usr/bin/env python3
"""Production release list, sitting 4: migrations 20261230100000, 20261230110000 (BACKLOG-4293), 20261231100000 (BACKLOG-4295),
20270101100000 (BACKLOG-4297), 20270102100000 (BACKLOG-4293). No database access.

Writes and checks, in this folder:
  preread-4293s4.sql        read, raises: every pre-check term of the five migrations that can be asked before the first apply, the
                            old policy texts, and the settings the last cumulative post-check pins (cut from that file).
  plan-before-4293s4.sql, plan-after-4293s4.sql   reads: the two list queries under EXPLAIN ANALYZE; the second raises on its plan.
  check-g1-, check-g2-, check-w1-4293s4.sql       reads, raise: the kits' post-check terms and what no other listed read covers.
  postread-4293s4.sql       read, raises.
  rollback-preread-4293s4-*.sql, rollback-ack-20270101100000.sql, marker-read-4293s4.sql   never listed.
  harness-4293s4-card-rehearsal.sql, -a.sql, -b.sql   never listed: rolled-back calls for the hosted test database
                            (harness_4293s4card.py): the whole in one call, or the same in two.
  DRAFT-ROLLBACK-LIST-<version>.txt in each kit's folder: one per stop point (never armed).
  README.md, RELEASE-LIST.txt   the section and the entries, only by write-list and only once FIRST and BASE_MD5 are set.
Until then the entries are named S4-1 to S4-20 and nothing of this card may be in RELEASE-LIST.txt.
The applies, rollbacks and post-checks are other generators' files, pinned here by md5.

Usage: gen_4293s4.py [write | write-list | check | section | selftest [--control-green-ok] | judge <saved answer> [one|a|b] | expected-red]
"""
import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_4276 as g76                                                                                  # noqa: E402

REPO, REL, PROD, rd, rt, md5, sql_lit = g76.REPO, g76.REL, g76.PROD, g76.rd, g76.rt, g76.md5, g76.sql_lit
LIST_PATH, README_PATH = g76.LIST_PATH, g76.README_PATH
# ---- set when this card goes behind the one of sitting 3
FIRST = 484                                        # the entry after the last one of that card
BASE_MD5 = 'a3b7f214ef20267aff2905c5aeebba02'                                    # md5 of RELEASE-LIST.txt through the entry before FIRST
ROWS_BEFORE = 384                                  # ledger rows once 20261229110000 is applied
ACK_OFF = 0                                        # brokerages off that a rollback of 20270101100000 acknowledges; changed only on the owner's answer
# ----
JOINED = FIRST is not None and BASE_MD5 is not None
T = 'supabase/tests'
G1, G2, W1, P1, G3 = VERSIONS = ('20261230100000', '20261230110000', '20261231100000', '20270101100000', '20270102100000')
TAG = {G1: 'g1', G2: 'g2', W1: 'w1', P1: 'p1', G3: 'g3'}
KIT = {G1: f'{T}/backlog-4293', G2: f'{T}/backlog-4293', W1: f'{T}/backlog-4295', P1: f'{T}/backlog-4297', G3: f'{T}/backlog-4293-p2b'}
MARKER = {G1: ('pre4293', 'g1'), G2: ('pre4293', 'g2'), W1: ('pre4295', 'w1'), P1: ('pre4297', 'p1'), G3: ('pre4293', 'g3')}
PREV = '20261229110000'
NEEDED = ['20261220190000', '20261220200000', '20261221100000', '20261221110000', '20261221115000', '20261222100000', '20261222110000',
          '20261222120000', '20261222130000', '20261229100000', '20261229110000']
APPLY = {v: f'{KIT[v]}/apply-{v}.sql' for v in VERSIONS}
ROLLBACK = {v: f'{KIT[v]}/rollback-{v}.sql' for v in VERSIONS}
KITPOST = {v: f'{KIT[v]}/postcheck-{v}.sql' for v in VERSIONS}
PER = {v: f'{PROD}/postcheck-{v}.sql' for v in VERSIONS}
DRAFT = {v: f'{KIT[v]}/DRAFT-ROLLBACK-LIST-{v}.txt' for v in VERSIONS}
FIN = {W1: f'{PROD}/postcheck-final-4295w1.sql', P1: f'{PROD}/postcheck-final-4297p1.sql', G3: f'{PROD}/postcheck-final-4293p2b.sql'}
FINAL = FIN[G3]
PREREAD, PLAN1, CHECK1, CHECK2, PLAN2, CHECKW, POSTREAD = MADE = [f'{REL}/{n}-4293s4.sql' for n in ('preread', 'plan-before', 'check-g1', 'check-g2', 'plan-after', 'check-w1', 'postread')]
PLANS = (PLAN1, PLAN2)
RB_PREREAD = {v: f'{REL}/rollback-preread-4293s4-{TAG[v]}.sql' for v in VERSIONS}
ACK, MARKER_READ = f'{REL}/rollback-ack-{P1}.sql', f'{REL}/marker-read-4293s4.sql'
REHEARSAL = {'one': f'{REL}/harness-4293s4-card-rehearsal.sql', 'a': f'{REL}/harness-4293s4-card-rehearsal-a.sql', 'b': f'{REL}/harness-4293s4-card-rehearsal-b.sql'}
# the bytes applied on the hosted test database (tracker rows f72b10d7, 305b5dd3, 23dad3a2, 94c22e38, fc8b2795): the applies are pinned
# as they were sent, without the marker at the end of line 1
SENT = {APPLY[G1]: '869c43a18c426a744c41946b5836bae9', APPLY[G2]: '3d7ffb2afa6eb664c0958ca47e1be50d', APPLY[W1]: '1126a2af14a4c53aa88054bb0437cb05',
        APPLY[P1]: '918379bd3cf52a664b1cadba952943b7', APPLY[G3]: '1dd3ce3b895a0ed807d2192e82680c41'}
PIN = {g76.mig_path(G1): '8346b93290d0f8e0a7e05dd117980f0b', g76.mig_path(G2): '4e79edda9fb45a768c56247d8a8a974d', g76.mig_path(W1): '5eb1b40c0d3b9d4a8ad7bde0153bfb14',
       g76.mig_path(P1): '6773ac7fc7e00cc8fa8b0daff880c300', g76.mig_path(G3): '51c91656acbee8f614c2ec64ff17c1ff',
       ROLLBACK[G1]: 'c5b4b850c666930beaf8458a179a26c6', ROLLBACK[G2]: '95716a466204c77c9472b7a42102606b', ROLLBACK[W1]: '7ac6072ed5b56a5cd7d50d4beb4ed0f4',
       ROLLBACK[P1]: 'f109d1db0e41138a81f1f1ee95b7073c', ROLLBACK[G3]: 'c2e9f7af48671ed46291193c96e33531',
       KITPOST[G1]: 'e9f4b8eb306a249cf592b98bcbe75beb', KITPOST[G2]: 'e64d6dd383d59f656d5fcdb755534323', KITPOST[W1]: '867c6fba9d2370eb181637129d297601',
       KITPOST[P1]: '62aec4402d600c47fa74a7ee7a6a82c3', KITPOST[G3]: 'bd45a16c21d1f0201f50b58dc9bf0b6e',
       PER[G1]: '520ba94117c0e59093b435215a8472db', PER[G2]: '328a50480ba5eb6001dac65a46fde1ac', PER[W1]: '4123dc47ec4c40d5445688467109eb61',
       PER[P1]: '15c1fb3c9966b3664cbb00826ed6cd98', PER[G3]: 'e080e946610fb11186abf0694bcf9fbb',
       FIN[W1]: 'b7bd455d295f977c04b737151ccf8ae1', FIN[P1]: 'b65d9afe83ffc0d86ec7964acf72fefc', FIN[G3]: 'c0f8be9fed74b8769393ab2b60e8065e'}
# calls a and b as sent on 2026-12-25 and judged OK (tracker row 0efcb487); the one-call file holds the same texts and was not sent
REHEARSAL_PIN = {'a': '2b4f7c103579a9039d424713aff69893', 'b': 'bf2eae95da3d9cb26f61e2ac1a74fb3f', 'one': '3d0136aaa659eeab62ec20ffd67150db'}
ENTRIES = [('read', PREREAD, 'pre-read: raises unless the database is in the state the five migrations need'),
           ('read', PLAN1, 'the two list queries under EXPLAIN ANALYZE, before: the baseline; raises when nothing could be measured'),
           ('apply', APPLY[G1], f'migration {G1} unchanged and its ledger row (marker `pre4293g1`)'),
           ('read', CHECK1, f'card check of {G1}, and the read before {G2}; raises'),
           ('read', PER[G1], f'cumulative post-check of {G1}; raises'),
           ('apply', APPLY[G2], f'migration {G2} unchanged and its ledger row (marker `pre4293g2`)'),
           ('read', CHECK2, f'card check of {G2}; raises'),
           ('read', PER[G2], f'cumulative post-check of {G2}; raises'),
           ('read', PLAN2, 'the two list queries again; raises unless both sets are read once per statement'),
           ('apply', APPLY[W1], f'migration {W1} unchanged and its ledger row (marker `pre4295w1`)'),
           ('read', CHECKW, f'card check of {W1}, and the read before {P1}; raises'),
           ('read', PER[W1], f'cumulative post-check of {W1}; raises'),
           ('read', FIN[W1], f'cumulative post-check, state through {W1}; raises'),
           ('apply', APPLY[P1], f'migration {P1} unchanged and its ledger row (marker `pre4297p1`)'),
           ('read', PER[P1], f'cumulative post-check of {P1}; raises'),
           ('read', FIN[P1], f'cumulative post-check, state through {P1}; raises'),
           ('apply', APPLY[G3], f'migration {G3} unchanged and its ledger row (marker `pre4293g3`)'),
           ('read', PER[G3], f'cumulative post-check of {G3}; raises'),
           ('read', POSTREAD, 'post-read: ledger, one transaction per migration, the last two kits\' terms; raises'),
           ('read', FIN[G3], f'cumulative post-check, state through {G3}; raises')]
IDX = {p: i for i, (_, p, _) in enumerate(ENTRIES)}
NEVER = [*RB_PREREAD.values(), ACK, MARKER_READ, *REHEARSAL.values(), *ROLLBACK.values(), *DRAFT.values(), *KITPOST.values()]
BEGIN_LINE = f'<!-- gen_4293s4 begin: generated by {REL}/gen_4293s4.py; do not hand-edit -->'
END_LINE = '<!-- gen_4293s4 end -->'
LEDGER = 'supabase_migrations.schema_migrations'
RESULTS = '~/Library/Logs/keepr-prod-apply/release-4272/'


def seq(i):
    return f'{FIRST + i:03d}' if JOINED else f'S4-{i + 1}'


at = lambda p: seq(IDX[p])
s4 = lambda p: f'S4-{IDX[p] + 1}'


# ------------------------------------------------------------------------------------------------ cut from the kits
def block(text, tag):
    assert text.count(f'DO ${tag}$\n') == 1, tag
    return text[text.index(f'DO ${tag}$\n'):text.index(f'\n${tag}$;\n')]


def value_terms(text, end='\n  ) c(k, ok)\n'):
    """[(name, expression)] of a VALUES (name, truth) list, byte for byte; one row per line"""
    a = text.index('FROM (VALUES\n') + len('FROM (VALUES\n')
    rows = text[a:text.index(end, a)].split('\n')
    out = []
    for i, r in enumerate(rows):
        r = r[:-1] if i < len(rows) - 1 and r.endswith(',') else r
        m = re.fullmatch(r"    \('((?:[^']|'')+)', (.+)\)", r)
        assert m, r[:120]
        out.append((m.group(1).replace("''", "'"), m.group(2)))
    return out


pre_block = lambda v: block(rt(g76.mig_path(v)), {G1: 'pre4293p1', G2: 'pre4293p2', W1: 'pre4295w1', P1: 'pre4297p1', G3: 'pre4293p2b'}[v])
rb_block = lambda v: block(rt(ROLLBACK[v]), {G1: 'pre4293p1rb', G2: 'pre4293p2rb', W1: 'pre4295w1rb', P1: 'pre4297p1rb', G3: 'pre4293p2brb'}[v])
kit_terms = lambda v: value_terms(rt(KITPOST[v]), '\n) c(k, ok);')
pins_in = lambda blk: re.findall(r"^      \('(public\.[^']+)', '([0-9a-f]{32})'\)", blk, re.M)


def conditions(blk):
    """the refusing conditions of a pre-check written as IF ... THEN bad := bad || ..., each on one line"""
    return [re.sub(r'\s*\n\s*', ' ', c) for c in re.findall(r'^  IF ((?:(?!\n  IF ).)+?) THEN(?: +/\*[^*\n]*\*/)?\n    bad := bad \|\|', blk, re.M | re.S)]


def at_start():
    """(terms, pins): every pre-check term of the five migrations that can be asked before the first apply"""
    g1, g2, g3 = (value_terms(pre_block(v)) for v in (G1, G2, G3))
    needs_g1 = [t for t in g2 if t[0].startswith('p1 ') or t[0] == f'ledger {G1} present']
    needs_g2 = [t for t in g3 if t[0] in (f'ledger {G1} present', f'ledger {G2} present', 'group tables present', 'pinned my_fully_reviewed_organizations', 'pinned my_reviewable_submitters')]
    assert (len(g1), len(g2), len(needs_g1), len(g3), len(needs_g2)) == (19, 32, 9, 8, 5), (len(g1), len(g2), len(needs_g1), len(g3), len(needs_g2))
    w, p = conditions(pre_block(W1)), conditions(pre_block(P1))
    assert len(w) == 1 and len(p) == 3, (w, p)
    absent = re.findall(r"^      \('(public\.web_[^']+)'\)", pre_block(W1), re.M)
    assert len(absent) == 4, absent
    raw = (g1 + [t for t in g2 if t not in needs_g1] + [(f'ledger {W1} absent', f'NOT ({w[0]})')]
           + [(f'{g76.fname(s)} absent', f"pg_catalog.to_regprocedure('{s}') IS NULL") for s in absent]
           + [(f'ledger {P1} absent', f'NOT ({p[0]})'), (f'objects of {P1} absent', f'NOT ({p[1]})'), ('organizations and organization_members present', f'NOT ({p[2]})')]
           + [t for t in g3 if t not in needs_g2])
    out = {}
    for k, e in raw:
        if out.get(k, e) != e:
            k += ' (owner and mode too)'
        assert out.get(k, e) == e, k
        out[k] = e
    pins = dict(pins_in(pre_block(W1)))
    assert len(pins) == 10 and all(pins[s] == w_ for s, w_ in pins_in(pre_block(P1))), pins
    return list(out.items()), list(pins.items())


FIVE = [re.search(r"to_regprocedure\('(public\.[^']+)'\)", e).group(1) for k, e in value_terms(pre_block(G2)) if k.endswith(' at its current body')]
SETS = ['public.my_fully_reviewed_organizations()', 'public.my_reviewable_submitters()']
assert len(FIVE) == 5, FIVE
made_by = lambda v: [re.sub(r'\s', '', s) for s in re.findall(r'^REVOKE ALL ON FUNCTION (public\.\w+\([^)]*\)) FROM PUBLIC', rt(g76.mig_path(v)), re.M)]
WITNESS = {G1: made_by(G1), G2: FIVE + SETS, W1: re.findall(r"^      \('(public\.web_[^']+)'\)", pre_block(W1), re.M), P1: made_by(P1), G3: made_by(G3)}
assert [len(WITNESS[v]) for v in VERSIONS] == [8, 7, 4, 3, 1], WITNESS
# policies: (table, name, part, md5). Text as pg_get_expr prints it, 'public.' removed, white space collapsed, as the cumulative files do
OLD_POL = [('submission_attempts', 'submission_attempts_select', 'using', '2f0b10c703a1c844dbcc4062e01a4f17'),
           ('transaction_submissions', 'transaction_submissions_select_public', 'using', 'eb31142ae1935bb013b94c5a837812a8'),
           ('transaction_submissions', 'transaction_submissions_update_public', 'using', 'db170996678a2de1f4858415c519823e'),
           ('transaction_submissions', 'transaction_submissions_update_public', 'check', 'f015fa129425ea5a57af5292f4b7fd78')]
KEPT_POL = [('transaction_submissions', 'agents_can_create_submissions', 'check', 'ed84dac7ffe5c86b5d697c2245c1aa9e'),
            ('transaction_submissions', 'agents_can_delete_stale_uploads', 'using', '23be31dbef8682ffbb902f91d2a9dbcd'),
            ('transaction_submissions', 'service_role_full_access_submissions', 'using', 'ea849457c1a771a3ea5e4fe3c0210590')]
GROUP_POL = [('organization_groups', 'organization_groups_select', 'using', 'b679c045bd0aaccbe58f1f3bf66f3d31'),
             ('organization_group_members', 'organization_group_members_select', 'using', '57f4947068edaf9b1d6d7ab1075ca273')]
NEW_POL = [('submission_attempts', 'submission_attempts_select', 'using', '1210bb4a623113db2ca4c22d269b0b16'),
           ('transaction_submissions', 'transaction_submissions_select_public', 'using', 'bb8996a21717fccc45413d5fad8895dc'),
           ('transaction_submissions', 'transaction_submissions_update_public', 'using', 'cb01c5d3ced95b6b7e715b3d0049f3af'),
           ('transaction_submissions', 'transaction_submissions_update_public', 'check', '98088610992b3dd855c2bf593b3e2484')]


# ------------------------------------------------------------------------------------------------ cut from the last final
LIVE = ('mcp_settings.notice_version', 'feature ai_team_tools default')
JOB_HEAD, JOB_TAIL = "  SELECT 'cron job ' || j.name, 'cron job', j.want,\n", '\n    FROM job j\n'


def values_of(final, name, cols):
    m = re.search(rf'^{re.escape(name)}\({re.escape(cols)}\) AS \(VALUES\n(.*?)\)\),$', final, re.M | re.S)
    assert m, name
    rows = re.findall(r"^    \('((?:[^']|'')*)', '((?:[^']|'')*)'\)", m.group(1) + ')', re.M)
    assert len(rows) == m.group(1).count('\n') + 1, name
    return [(a.replace("''", "'"), b.replace("''", "'")) for a, b in rows]


def arm(final, name):
    """the expression of one arm of the final's CASE over its data values"""
    head = f"WHEN '{name}' THEN "
    assert final.count(head) == 1, name
    i = a = final.index(head) + len(head)
    depth = 0
    while depth or not re.match(r' (WHEN|END)\b', final[i:i + 6]):
        if final[i] == "'":
            i = final.index("'", i + 1)
        depth += {'(': 1, ')': -1}.get(final[i], 0)
        i += 1
    return final[a:i]


def live_terms(final=None):
    """the settings the last final pins and a person can change: asked before the first apply, with its values and expressions"""
    final = rt(FINAL) if final is None else final
    want = dict(values_of(final, 'dat', 'name, want'))
    out = [(f'{n} is {want[n]}', f'{arm(final, n)} IS NOT DISTINCT FROM {sql_lit(want[n])}') for n in LIVE]
    a = final.index(JOB_HEAD) + len(JOB_HEAD)
    expr = re.sub(r'\s*\n\s*', ' ', final[a:final.index(JOB_TAIL, a)].strip())
    assert expr.count('j.name') == 1, expr
    jobs = values_of(final, 'job', 'name, want')
    assert len(jobs) == 4, jobs
    return out + [(f'cron job {n}: {w}', f"{expr.replace('j.name', sql_lit(n))} IS NOT DISTINCT FROM {sql_lit(w)}") for n, w in jobs]


# ------------------------------------------------------------------------------------------------ terms
LEDGER_MAX = f"(SELECT max(m.version) FROM {LEDGER} m)"
LEDGER_ROWS = f"(SELECT count(*) FROM {LEDGER} m)"
end_term = lambda v: (f'ledger ends at {v}', f"{LEDGER_MAX} IS NOT DISTINCT FROM '{v}'")
ledger_terms = lambda end, n: [end_term(end), (f'ledger has {n} rows', f"{LEDGER_ROWS} = {n}")]
rows_after = lambda v: ROWS_BEFORE + VERSIONS.index(v) + 1
SEES = ('this session sees the transaction age of every other session', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_stat_activity a WHERE a.query = '<insufficient privilege>')")
NO_GROUPS = [('organization_groups has no row', '(SELECT count(*) FROM public.organization_groups) = 0'), ('organization_group_members has no row', '(SELECT count(*) FROM public.organization_group_members) = 0')]
NO_LIVE_GROUP = [('no brokerage has a live group', 'NOT EXISTS (SELECT 1 FROM public.organization_groups g WHERE g.archived_at IS NULL)')]
OFF = '(SELECT count(*) FROM public.org_ai_connection_settings s WHERE s.connections_enabled IS FALSE)'


def no_old(*tables):
    """no other session has held a lock on one of the tables for more than 10 seconds; one whose start cannot be read counts as old"""
    regs = ', '.join(f"pg_catalog.to_regclass('{t}')" for t in tables)
    return (f"no transaction older than 10 seconds holds a lock on {' or '.join(t.replace('public.', '') for t in tables)}",
            "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_locks l LEFT JOIN pg_catalog.pg_stat_activity a ON a.pid = l.pid WHERE l.granted AND l.pid IS DISTINCT FROM pg_catalog.pg_backend_pid()"
            f" AND l.relation IN ({regs}) AND l.database = (SELECT d.oid FROM pg_catalog.pg_database d WHERE d.datname = pg_catalog.current_database())"
            " AND (a.xact_start IS NULL OR extract(epoch FROM (pg_catalog.now() - a.xact_start)) > 10))")


OLD_G1, OLD_G2, OLD_P1 = no_old('public.organizations', 'public.organization_members'), no_old('public.transaction_submissions', 'public.submission_attempts'), no_old('public.organizations', 'auth.users')


def same_tx(v):
    fns, pols = WITNESS[v], {G1: GROUP_POL, G2: NEW_POL}.get(v, [])
    names = sorted({(t, n) for t, n, _, _ in pols})
    e = (f"(SELECT count(*) FROM unnest(ARRAY[{', '.join(sql_lit(s) for s in fns)}]::text[]) w(sig) JOIN pg_catalog.pg_proc p ON p.oid = pg_catalog.to_regprocedure(w.sig)"
         f" JOIN {LEDGER} m ON m.version = '{v}' AND m.xmin = p.xmin) = {len(fns)}")
    if names:
        e += (f" AND (SELECT count(*) FROM (VALUES {', '.join(f'({sql_lit(t)}, {sql_lit(n)})' for t, n in names)}) w(tbl, name) JOIN pg_catalog.pg_policy y"
              f" ON y.polrelid = pg_catalog.to_regclass('public.' || w.tbl) AND y.polname = w.name JOIN {LEDGER} m ON m.version = '{v}' AND m.xmin = y.xmin) = {len(names)}")
    return (f"one transaction wrote the ledger row of {v}, its {len(fns)} function{'s' if len(fns) > 1 else ''}" + (f' and {len(names)} policies' if names else ''), e)


executes = lambda role, want: [(f"{g76.fname(s)} execute {role}", f"has_function_privilege('{role}', pg_catalog.to_regprocedure('{s}'), 'EXECUTE') = {want}") for s in FIVE]
SELECTS = [(f'{r} can select from {t}', f"has_table_privilege('{r}', 'public.{t}', 'SELECT')") for r in ('authenticated', 'mcp_reader') for t in ('transaction_submissions',)]


def extra_g1():
    """what no cumulative file holds of 20261230100000: column defaults and the two table comments"""
    com = re.findall(r"^COMMENT ON TABLE public\.(\w+) IS ('(?:[^']|'')*');$", rt(g76.mig_path(G1)), re.M)
    assert [t for t, _ in com] == ['organization_groups', 'organization_group_members'], com
    dft = {'organization_groups': 'created_at now(), id gen_random_uuid(), updated_at now()', 'organization_group_members': 'added_at now()'}
    return ([(f'{t} column defaults', "(SELECT string_agg(a.attname::text || ' ' || pg_catalog.pg_get_expr(d.adbin, d.adrelid), ', ' ORDER BY a.attname::text COLLATE \"C\") FROM pg_catalog.pg_attrdef d"
              f" JOIN pg_catalog.pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum WHERE d.adrelid = pg_catalog.to_regclass('public.{t}')) IS NOT DISTINCT FROM {sql_lit(w)}") for t, w in dft.items()]
            + [(f'{t} comment', f"pg_catalog.obj_description(pg_catalog.to_regclass('public.{t}'), 'pg_class') IS NOT DISTINCT FROM {c}") for t, c in com])


def pre_terms(final=None):
    named = [(f'ledger row {v}', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{v}')") for v in NEEDED]
    return ledger_terms(PREV, ROWS_BEFORE) + named + at_start()[0] + executes('service_role', 'true') + executes('public', 'false') + SELECTS + [SEES, OLD_G1] + live_terms(final)


check1_terms = lambda: ledger_terms(G1, rows_after(G1)) + [same_tx(G1)] + kit_terms(G1) + extra_g1() + NO_GROUPS + [SEES, OLD_G2]
check2_terms = lambda: ledger_terms(G2, rows_after(G2)) + [same_tx(G2)] + kit_terms(G2) + executes('service_role', 'true') + executes('public', 'false') + SELECTS
checkw_terms = lambda: ledger_terms(W1, rows_after(W1)) + [same_tx(W1)] + kit_terms(W1) + [SEES, OLD_P1]


def post_terms():
    out = {}
    for k, e in ledger_terms(G3, rows_after(G3)) + [same_tx(v) for v in VERSIONS] + kit_terms(P1) + kit_terms(G3):
        assert out.get(k, e) == e, k
        out[k] = e
    return list(out.items())


def rb_terms(v):
    own = value_terms(rb_block(v)) if v in (G1, G2, G3) else []
    guard = {G3: NO_LIVE_GROUP, G2: NO_LIVE_GROUP, G1: NO_GROUPS, W1: [], P1: [(f'brokerages with AI app connections off: {ACK_OFF}, as acknowledged', f'{OFF} = {ACK_OFF}')]}[v]
    if v == P1:
        c = conditions(rb_block(P1))
        assert len(c) == 3 and 'org_ai_connection_settings' in c[1] and 'v_off' in c[2], c
        guard = guard + [('no other function names the switch', f'NOT ({c[1]})'), SEES, no_old('public.organizations', 'auth.users')]
    if v == G2:
        guard = guard + [SEES, OLD_G2]
    return [end_term(v)] + own + guard


rb_pins = lambda v: pins_in(rb_block(v)) if v in (W1, P1) else []


# ------------------------------------------------------------------------------------------------ the reads
acl = lambda t: f"(SELECT to_jsonb(array_agg(a::text ORDER BY a::text COLLATE \"C\")) FROM pg_catalog.pg_class c, unnest(c.relacl) a WHERE c.oid = pg_catalog.to_regclass('public.{t}'))"


def report(groups, switch):
    """reported values: counts, grants and settings, never an id or a name of a person or an organization"""
    plan = "FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id WHERE fd.key = 'ai_team_tools'"
    rows = [('ledger_max', LEDGER_MAX), ('ledger_rows', LEDGER_ROWS), ('ledger_tail', f"(SELECT jsonb_agg(m.version ORDER BY m.version) FROM {LEDGER} m WHERE m.version >= '20261220200000')"),
            ('submissions', '(SELECT count(*) FROM public.transaction_submissions)'),
            ('largest_brokerage_submissions', '(SELECT max(k.n) FROM (SELECT count(*) AS n FROM public.transaction_submissions t GROUP BY t.organization_id) k)'),
            ('grants_transaction_submissions', acl('transaction_submissions')), ('grants_submission_attempts', acl('submission_attempts')),
            ('team_tools_plan_rows', f'(SELECT count(*) {plan})'), ('team_tools_plan_rows_enabled', f'(SELECT count(*) {plan} AND pf.enabled)')]
    if groups:
        rows += [('groups', '(SELECT count(*) FROM public.organization_groups)'), ('group_members', '(SELECT count(*) FROM public.organization_group_members)')]
    if switch:
        rows += [('ai_connection_settings', '(SELECT count(*) FROM public.org_ai_connection_settings)'), ('ai_connections_off', OFF)]
    rows += [('waiting_locks', '(SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted)'),
             ('oldest_transaction_seconds', "(SELECT round(extract(epoch FROM max(pg_catalog.now() - a.xact_start))::numeric, 1) FROM pg_catalog.pg_stat_activity a WHERE a.pid <> pg_catalog.pg_backend_pid())"),
             ('server_version', "pg_catalog.current_setting('server_version')"), ('now', 'pg_catalog.now()')]
    return ',\n'.join(f"    '{k}', {e}" for k, e in rows)


def raising_read(path, head, label, pins, pols, terms, groups=False, switch=False):
    names = [k for k, _ in terms]
    assert len(set(names)) == len(names), sorted(k for k in names if names.count(k) > 1)
    rows = lambda x: ',\n'.join(x)
    cte = bad = cols = ''
    if pins:
        got = "(SELECT pg_catalog.md5(q.prosrc) FROM pg_catalog.pg_proc q WHERE q.oid = pg_catalog.to_regprocedure(p.sig))"
        cte += 'pin(sig, want) AS (VALUES\n' + rows(f"    ({sql_lit(s)}, {sql_lit(w)})" for s, w in pins) + '),\n'
        bad += (f"  SELECT 'body ' || p.sig || ' is ' || coalesce({got}, 'missing') || ', expected ' || p.want\n    FROM pin p\n   WHERE {got} IS DISTINCT FROM p.want\n  UNION ALL\n")
        cols += '       (SELECT count(*) FROM pin) AS pins_read,\n'
    if pols:
        cte += 'pol(tbl, name, part, want) AS (VALUES\n' + rows(f"    ({', '.join(sql_lit(x) for x in p)})" for p in pols) + '),\n'
        cte += ("poltext(name, part, want, txt) AS (\n"
                "  SELECT p.name, p.part, p.want, (SELECT regexp_replace(replace(pg_catalog.pg_get_expr(CASE p.part WHEN 'using' THEN y.polqual ELSE y.polwithcheck END, y.polrelid), 'public.', ''), '[[:space:]]+', ' ', 'g')\n"
                "            FROM pg_catalog.pg_policy y WHERE y.polrelid = pg_catalog.to_regclass('public.' || p.tbl) AND y.polname = p.name)\n    FROM pol p),\n")
        bad += ("  SELECT 'policy ' || x.name || ' ' || x.part || ' is ' || coalesce(pg_catalog.md5(x.txt), 'missing') || ', expected ' || x.want || ', its text: ' || coalesce(x.txt, '(none)')\n"
                "    FROM poltext x\n   WHERE pg_catalog.md5(x.txt) IS DISTINCT FROM x.want\n  UNION ALL\n")
        cols += '       (SELECT count(*) FROM pol) AS policies_read,\n'
    return (f"-- {os.path.basename(path)}  (generated by {REL}/gen_4293s4.py; do not hand-edit)\n{head}"
            "-- Raises (the sender records refused and deletes the arm) when a term does not hold, with every reported value in the text:\n"
            f"--   ERROR 22P02 invalid input syntax for type integer: \"{label} REFUSED: <term> | ... || VALUES: {{...}}\"\n"
            "-- Prints counts, grants, settings and policy texts, never an id. One SELECT, one row. Writes nothing.\n"
            f"WITH\n{cte}term(k, ok) AS (VALUES\n{rows(f'    ({sql_lit(k)}, {e})' for k, e in terms)}),\n"
            f"bad(d) AS (\n{bad}  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n"
            f"rep(v) AS (SELECT jsonb_build_object(\n{report(groups, switch)}))\n"
            "SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n"
            f"            ELSE ('{label} REFUSED: ' || (SELECT string_agg(b.d, ' | ' ORDER BY b.d COLLATE \"C\") FROM bad b) || ' || VALUES: ' || (SELECT r.v::text FROM rep r))::integer::text END AS answer,\n"
            + cols + "       (SELECT count(*) FROM term) AS terms_read, (SELECT r.v FROM rep r) AS reported;\n")


ONCE = "-- Text of a policy as this server prints it: the wanted md5s were measured on PostgreSQL 17.11; production is 17.6.\n"
preread_text = lambda final=None: raising_read(
    PREREAD, f"-- Entry S4-1 of the card (README.md): read before apply-{G1}.sql; read-only.\n"
    f"-- Guards: the ledger ends at {PREV} with {ROWS_BEFORE} rows; every pre-check term of the five migrations that can be asked now, cut from\n"
    "-- them; the text of the policies the second one replaces and of the three it keeps; the settings postcheck-final-4293p2b.sql pins,\n"
    "-- with that file's values; no old transaction on the tables of the first apply.\n" + ONCE, 'PREREAD 4293S4', at_start()[1], OLD_POL + KEPT_POL, pre_terms(final))
check1_text = lambda: raising_read(
    CHECK1, f"-- Entry S4-4 of the card (README.md): read after apply-{G1}.sql and before apply-{G2}.sql; read-only.\n"
    "-- Guards: the kit's post-check terms, the new policies' text, column defaults, table comments, one transaction wrote it all; no\n"
    "-- group exists; the policies the next apply replaces still have their old text; no old transaction on its two tables.\n" + ONCE,
    'CHECK G1', [], GROUP_POL + OLD_POL + KEPT_POL, check1_terms(), groups=True)
check2_text = lambda: raising_read(
    CHECK2, f"-- Entry S4-7 of the card (README.md): read right after apply-{G2}.sql; read-only.\n"
    "-- Guards: the kit's post-check terms, the new text of the three policies and the unchanged text of the three others, EXECUTE of\n"
    "-- the five replaced functions, one transaction wrote it all.\n" + ONCE, 'CHECK G2', [], NEW_POL + KEPT_POL, check2_terms(), groups=True)
checkw_text = lambda: raising_read(
    CHECKW, f"-- Entry S4-11 of the card (README.md): read after apply-{W1}.sql and before apply-{P1}.sql; read-only.\n"
    "-- Guards: the kit's post-check terms (its ten dependencies too), one transaction wrote it all; no old transaction on the tables\n"
    "-- of the next apply.\n", 'CHECK W1', [], [], checkw_terms(), groups=True)
postread_text = lambda: raising_read(
    POSTREAD, f"-- Entry S4-19 of the card (README.md): read after the last apply and its post-check; read-only.\n"
    f"-- Guards: the ledger ends at {G3} with {rows_after(G3)} rows; one transaction wrote each migration; the post-check terms of the last two kits.\n",
    'POSTREAD 4293S4', [], [], post_terms(), groups=True, switch=True)


def rb_preread_text(v):
    what = {G3: 'a live group exists', G2: 'a live group exists', G1: 'any group or membership row exists', W1: '', P1: f'the number of brokerages off is not the acknowledged one ({ACK_OFF})'}[v]
    return raising_read(RB_PREREAD[v], f"-- NOT an entry of RELEASE-LIST.txt; read-only. Read right before the rollback of {v} in the draft rollback lists.\n"
                        + (f"-- Refuses when {what}: the rollback file itself does not look.\n" if v in (G1, G2, G3) else f'-- Refuses when {what}.\n' if what else ''),
                        f'ROLLBACK PREREAD {TAG[v].upper()}', rb_pins(v), {G2: NEW_POL + KEPT_POL}.get(v, []), rb_terms(v), groups=True, switch=v in (P1, G3))


def ack_text():
    return (f"-- rollback-ack-{P1}.sql  (generated by {REL}/gen_4293s4.py; do not hand-edit). NOT an entry of RELEASE-LIST.txt.\n"
            f"-- The rollback of {P1} with the number of brokerages off acknowledged: {ACK_OFF}. Used in place of {ROLLBACK[P1]}\n"
            f"-- only when the owner accepted that number; ACK_OFF in the generator holds it. Another number found: refused, nothing changed.\n"
            f"SET LOCAL keepr.rollback_4297_ack_off_count = '{ACK_OFF}';\n" + rt(ROLLBACK[P1]))


# ------------------------------------------------------------------------------------------------ the plan reads
PLAN_KEYS = ['viewer', 'query', 'measured', 'largest_brokerage', 'brokerage_submissions', 'all_submissions', 'execution_ms', 'planning_ms', 'rows', 'shared_hits', 'shared_reads', 'hashed_sets', 'set_loops']
PLAN_OUT = "SELECT 'ok' AS answer, pg_catalog.current_setting('keepr4293.plan')::jsonb AS reported;\n"
PLAN_REFUSE = {PLAN1: "NOT x_any", PLAN2: "NOT x_any OR EXISTS (SELECT 1 FROM jsonb_array_elements(x_out) e WHERE (e ->> 'measured')::boolean AND ((e ->> 'hashed_sets')::integer IS DISTINCT FROM 2 OR (e ->> 'set_loops')::numeric > 1))"}


def plan_text(path):
    after = path == PLAN2
    label = 'PLAN AFTER 4293S4' if after else 'PLAN BEFORE 4293S4'
    head = (f"-- Entry {s4(path)} of the card (README.md), {'after ' + G2 if after else 'before the first apply'}; read-only.\n"
            "-- The two queries of the portal's submissions list (broker-portal/app/dashboard/submissions/page.tsx and\n"
            "-- broker-portal/lib/submissions/allowedOrgs.ts) under EXPLAIN (ANALYZE, BUFFERS), as one broker and one admin of the brokerage\n"
            "-- with the most submissions that has one; five runs each, the fastest counts. Who that is stays in the block: the answer\n"
            "-- names no person and no brokerage.\n")
    head += (("-- Refuses unless both sets of the policy are read by a hashed subplan, once per statement, in every measured case; or when nobody\n"
              "-- could be measured. It cannot see the figures of entry S4-2: the operator compares execution_ms with them (README.md).\n") if after else
             "-- The baseline for entry S4-9. Refuses when nobody could be measured. hashed_sets and set_loops say nothing before the change.\n")
    val = lambda k, e: f"          '{k}', {e}"
    out = ',\n'.join([val('viewer', 'x_viewer'), val('query', 'x_query'), val('measured', 'true'), val('largest_brokerage', 'x_n = x_top'), val('brokerage_submissions', 'x_n'), val('all_submissions', 'x_all'),
                      val('execution_ms', "x_best -> 'Execution Time'"), val('planning_ms', "x_best -> 'Planning Time'"), val('rows', "x_best #> '{Plan,Actual Rows}'"),
                      val('shared_hits', "x_best #> '{Plan,Shared Hit Blocks}'"), val('shared_reads', "x_best #> '{Plan,Shared Read Blocks}'"), val('hashed_sets', 'x_hashed'), val('set_loops', 'x_loops')])
    return (f"-- {os.path.basename(path)}  (generated by {REL}/gen_4293s4.py; do not hand-edit)\n{head}"
            f"-- Raises P0001 {label} REFUSED: <figures>, or {label} FAILED: <viewer> <query> <SQLSTATE>. Writes nothing.\n"
            f"""DO $plan4293s4$
DECLARE x_viewer text; x_query text; x_org uuid; x_uid uuid; x_n bigint; x_top bigint; x_all bigint; x_sql text; x_json text; x_plan jsonb; x_best jsonb;
  x_hashed integer; x_loops numeric; x_err text; x_any boolean := false; x_out jsonb := '[]';
BEGIN
  SELECT count(*) INTO x_all FROM public.transaction_submissions t WHERE t.status <> 'uploading';
  SELECT max(k.n) INTO x_top FROM (SELECT count(*) AS n FROM public.transaction_submissions t WHERE t.status <> 'uploading' GROUP BY t.organization_id) k;
  FOREACH x_viewer IN ARRAY ARRAY['broker', 'admin'] LOOP
    x_org := NULL;
    SELECT k.o, m.user_id, k.n INTO x_org, x_uid, x_n
      FROM (SELECT t.organization_id AS o, count(*) AS n FROM public.transaction_submissions t WHERE t.status <> 'uploading' GROUP BY t.organization_id) k
      JOIN public.organization_members m ON m.organization_id = k.o
     WHERE m.role = x_viewer AND m.user_id IS NOT NULL AND public.member_status_grants_access(m.license_status::text) AND NOT public.org_billing_service_off(k.o)
     ORDER BY k.n DESC, k.o, m.user_id LIMIT 1;
    FOREACH x_query IN ARRAY ARRAY['list', 'organizations'] LOOP
      IF x_org IS NULL THEN
        x_out := x_out || jsonb_build_object('viewer', x_viewer, 'query', x_query, 'measured', false);
        CONTINUE;
      END IF;
      x_sql := CASE x_query WHEN 'list' THEN format('SELECT id, parent_submission_id, status, created_at, submitted_by, property_address, property_city, property_state, sale_price, listing_price'
        ' FROM public.transaction_submissions WHERE status <> ''uploading'' AND organization_id = ANY (ARRAY[%L]::uuid[]) ORDER BY id', x_org)
        ELSE 'SELECT organization_id FROM public.transaction_submissions WHERE status <> ''uploading''' END;
      x_best := NULL;
      FOR i IN 1 .. 5 LOOP
        BEGIN
          PERFORM pg_catalog.set_config('request.jwt.claims', jsonb_build_object('sub', x_uid, 'role', 'authenticated')::text, true);
          PERFORM pg_catalog.set_config('request.jwt.claim.sub', x_uid::text, true);
          PERFORM pg_catalog.set_config('request.jwt.claim.role', 'authenticated', true);
          SET LOCAL ROLE authenticated;
          EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || x_sql INTO x_json;
          RAISE EXCEPTION USING ERRCODE = 'PL093', MESSAGE = 'undo';
        EXCEPTION
          WHEN SQLSTATE 'PL093' THEN x_plan := x_json::jsonb -> 0;
          WHEN query_canceled OR OTHERS THEN x_err := SQLSTATE;     -- a timeout too: its own error would carry the query text
        END;
        IF x_err IS NOT NULL THEN
          RAISE EXCEPTION '{label} FAILED: % % %', x_viewer, x_query, x_err;
        END IF;
        IF x_best IS NULL OR (x_plan ->> 'Execution Time')::numeric < (x_best ->> 'Execution Time')::numeric THEN x_best := x_plan; END IF;
      END LOOP;
      -- the subplans a filter reads from a hash table, and the most often one of them ran
      SELECT count(DISTINCT h.m[1]) INTO x_hashed FROM jsonb_path_query(x_best, '$.**.Filter') f(t), regexp_matches(f.t #>> '{{}}', 'hashed SubPlan ([0-9]+)', 'g') h(m);
      SELECT coalesce(max((l.v #>> '{{}}')::numeric), 0) INTO x_loops FROM jsonb_path_query(x_best, '$.** ? (@."Parent Relationship" == "SubPlan")."Actual Loops"') l(v);
      x_any := true;
      x_out := x_out || jsonb_build_object(
{out});
    END LOOP;
  END LOOP;
  IF {PLAN_REFUSE[path]} THEN
    RAISE EXCEPTION '{label} REFUSED: %', x_out::text;
  END IF;
  PERFORM pg_catalog.set_config('keepr4293.plan', x_out::text, true);
END
$plan4293s4$;

{PLAN_OUT}""")


def plan_problems(p, t):
    """a plan read names no person and no brokerage: what it prints, what may touch the two ids, what it returns"""
    bad = []
    if not t.endswith('$plan4293s4$;\n\n' + PLAN_OUT) or t.count('\nSELECT ') != 1:
        bad.append(f'{p}: returns other columns than answer and reported')
    body = t[t.index('DO $plan4293s4$'):t.index('\n$plan4293s4$;\n')]
    outs = re.findall(r'x_out := x_out \|\| jsonb_build_object\((.*?)\);\n', body, re.S)
    keys = [re.findall(r"(?:^|, |\n\s+)'(\w+)', ", o) for o in outs]
    if len(outs) != 2 or keys[0] != PLAN_KEYS[:3] or keys[1] != PLAN_KEYS:
        bad.append(f'{p}: prints other keys than the allowed ones: {sorted({k for x in keys for k in x} ^ set(PLAN_KEYS))}')
    if any(re.search(r'x_org|x_uid|x_sql|x_json|x_plan|organization_id|user_id|submitted_by|email|\bname\b', o) for o in outs):
        bad.append(f'{p}: an id or a query text is among the printed values')
    if body.count('x_out :=') != 2 + 0 or set(re.findall(r"RAISE EXCEPTION '[^']*'(?:, ([^;]+))?;", body)) != {'x_viewer, x_query, x_err', 'x_out::text'} or re.search(r'\bRAISE (NOTICE|WARNING|INFO|LOG|DEBUG)', body):
        bad.append(f'{p}: raises other values than the figures')
    if 'WHEN query_canceled OR OTHERS THEN x_err := SQLSTATE;' not in body:
        bad.append(f'{p}: a timeout would show the query text')
    if re.search(r'\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|GRANT|REVOKE)\b', body):
        bad.append(f'{p}: writes')
    if f'IF {PLAN_REFUSE[p]} THEN\n    RAISE EXCEPTION' not in body:
        bad.append(f'{p}: does not refuse on its rule')
    return bad


def marker_read_text():
    rows = ''.join(f"    ('apply {v}', '{MARKER[v][0]}' || '{MARKER[v][1]}', '{v}'),\n" for v in VERSIONS)
    rows += ',\n'.join([f"    ('rollback {v}', '-- rollback-' || '{v}.sql (generated', '{v}')" for v in VERSIONS] + [f"    ('rollback with acknowledgement {P1}', '-- rollback-ack-' || '{P1}.sql', '{P1}')"])
    return (f"-- marker-read-4293s4.sql  (generated by {REL}/gen_4293s4.py; do not hand-edit)\n"
            "-- NOT a list entry; read-only. Sent outside the sender, each time fresh, after an apply or a rollback with no known result.\n"
            "-- running: other backends, not idle, whose query text holds the line-1 text of that file. The patterns are built by\n"
            "-- concatenation so this query does not match itself. ledger_row: whether that version is in the ledger. How to judge: README.md.\n"
            "-- One SELECT. Writes nothing.\n"
            f"SELECT m.entry, count(a.pid) AS running,\n       EXISTS (SELECT 1 FROM {LEDGER} s WHERE s.version = m.version) AS ledger_row,\n"
            f"       (SELECT max(x.version) FROM {LEDGER} x) AS ledger_max, pg_catalog.clock_timestamp() AS read_at\n"
            f"  FROM (VALUES\n{rows}) m(entry, marker, version)\n"
            "  LEFT JOIN pg_stat_activity a\n"
            "    ON a.pid <> pg_backend_pid() AND a.state IS DISTINCT FROM 'idle' AND strpos(a.query, m.marker) > 0\n"
            " GROUP BY m.entry, m.marker, m.version\n ORDER BY m.version, m.entry;\n")


def reads():
    return {PREREAD: preread_text(), PLAN1: plan_text(PLAN1), CHECK1: check1_text(), CHECK2: check2_text(), PLAN2: plan_text(PLAN2), CHECKW: checkw_text(), POSTREAD: postread_text(),
            **{RB_PREREAD[v]: rb_preread_text(v) for v in VERSIONS}, ACK: ack_text(), MARKER_READ: marker_read_text()}


def harness():
    import harness_4293s4card as H
    H.bind(sys.modules[__name__])
    return H


def sql_files():
    out = reads()
    H = harness()
    return {**out, **{REHEARSAL[w]: H.text(w, out) for w in REHEARSAL}}


# how many pins, policies and terms each read holds, and the md5 of their names: one lost in the generator itself is seen here


def counts_now():
    t = reads()
    n = lambda x, name: x.split(f'\n{name}(', 1)[1].split(')),\n', 1)[0].count('\n    (') if f'\n{name}(' in x else 0
    return {p: (n(x, 'pin'), n(x, 'pol'), len(re.findall(r'^    \(\'', x[x.index('\nterm(k, ok)'):x.index('\nbad(d)')], re.M)),
                hashlib.md5('\n'.join(re.findall(r"^    \('((?:[^']|'')+)', ", x[x.index('WITH\n'):x.index('\nbad(d)')], re.M)).encode()).hexdigest()[:12])
            for p, x in t.items() if '\nterm(k, ok)' in x}


# ------------------------------------------------------------------------------------------------ the lists
def split_list(text):
    """(base, block, what follows)"""
    i = text.find(f'\n# Entries {FIRST}-') if JOINED else -1
    if i < 0:
        return text, '', ''
    k = text.find('\n# Entries ', i + 1)
    return (text[:i + 1], text[i + 1:], '') if k < 0 else (text[:i + 1], text[i + 1:k + 1], text[k + 1:])


def line(n, kind, p, fb=rd):
    return f'{n}|{kind}|{p}|{md5(fb(p))}|{len(fb(p))}'


def block_text(fb=rd):
    return (f"# Entries {seq(0)}-{seq(len(ENTRIES) - 1)} (BACKLOG-4293, 4295, 4297: {', '.join(VERSIONS)}): sitting 4, on a new arm. See README.md in this folder.\n"
            f"# Made by {REL}/gen_4293s4.py write-list; the entries before are pinned by md5; its check recomputes md5 and bytes.\n"
            + ''.join(line(seq(i), k, p, fb) + '\n' for i, (k, p, _) in enumerate(ENTRIES)))


AFTER_UNDO = {G3: FIN[P1], P1: FIN[W1], W1: PER[G2], G2: PER[G1], G1: PREREAD}     # what describes the database once that version is gone


def draft_rows(v):
    return [r for x in reversed(VERSIONS) if x <= v for r in (('read', RB_PREREAD[x]), ('apply', ROLLBACK[x]), ('read', AFTER_UNDO[x]))]


def draft_text(v, base, fb=rd):
    n = IDX[APPLY[v]] + 1
    kept = block_text(fb).split('\n')[:2 + n]
    rows = [line(seq(n + i), k, p, fb) for i, (k, p) in enumerate(draft_rows(v))]
    shape = "Entries before this card are RELEASE-LIST.txt's, unchanged" if JOINED else 'The entries before this card and the numbers are filled in when the card is numbered; the sender refuses this file as it is'
    return (f"# {os.path.basename(DRAFT[v])} (generated by {REL}/gen_4293s4.py; do not hand-edit). DRAFT: NOT a release list, never armed,\n"
            "# never referenced by RELEASE-LIST.txt. Used only on the coordinator's go, when the newest applied migration is\n"
            f"# {v}: then it is copied over RELEASE-LIST.txt on a branch, committed, and armed from that commit.\n"
            f"# {shape}.\n"
            f"# From {seq(n)}, newest first: the read before a rollback, the rollback, the read that describes the state after it. The operator can stop after\n"
            "# any of those last reads.\n"
            + (base if JOINED else '') + '\n'.join(kept) + '\n' + '\n'.join(rows) + '\n')


# ------------------------------------------------------------------------------------------------ README section
def readme_section(base, fb=rd):
    rows = '\n'.join(f'| {seq(i)} | {k} | `{p}` | `{md5(fb(p))}` | {r} |' for i, (k, p, r) in enumerate(ENTRIES))
    of_list = f"`RELEASE-LIST.txt` through entry {seq(len(ENTRIES) - 1)} has md5\n`{md5(base + block_text(fb))}`." if JOINED else 'The entries are not in `RELEASE-LIST.txt` yet.'
    a = {v: at(APPLY[v]) for v in VERSIONS}
    applies = ', '.join(a[v] for v in VERSIONS)
    old = '\n'.join(f'| `{n}` {p} | `{w}` |' for _, n, p, w in OLD_POL + KEPT_POL)
    new = '\n'.join(f'| `{n}` {p} | `{w}` |' for _, n, p, w in GROUP_POL + NEW_POL)
    undo = '\n'.join(f'- `{ROLLBACK[v]}` (md5 `{PIN[ROLLBACK[v]]}`), read first: `{os.path.basename(RB_PREREAD[v])}`, read after: `{os.path.basename(AFTER_UNDO[v])}`; stop point after {v}: `{DRAFT[v]}`' for v in reversed(VERSIONS))
    return f"""{BEGIN_LINE}
## Entries {seq(0)}-{seq(len(ENTRIES) - 1)}: BACKLOG-4293, 4295 and 4297, migrations {', '.join(VERSIONS)}

Sitting 4, on a new arm. Production starts at ledger {PREV}, {ROWS_BEFORE} rows, and ends at {G3}, {rows_after(G3)} rows. {of_list}

| entry | kind | file | md5 | role |
|---|---|---|---|---|
{rows}

### Preconditions

- **P1.** Every entry before {at(PREREAD)} is done.
- **P2.** Armed from a pushed commit; the before-note states its SHA and the list md5.
- **P3.** Each apply file is the one sent on the hosted test database plus the marker at the end of line 1. Nothing else differs.
- **P4.** **NOT TO BE ARMED before the owner's answer on questions-board card q51** (tracker rows c824c396 and daa133c3 on BACKLOG-4297).
- **P5.** The pre-arm query (before-note) was read on production right before arming and shows nothing unexpected.
- **P6.** `{G1}`, `{G2}` and `{G3}` are applied in one sitting.
- **P7.** No send in minutes 20 to 30 of the hour. The clock is read again before the `next` of each apply.

### Locks

| entry | locks on existing tables, until the apply commits | on the hosted test database |
|---|---|---|
| {a[G1]} | SHARE ROW EXCLUSIVE on `organizations`, `organization_members`: writes wait, reads do not | 1 s |
| {a[G2]} | ACCESS EXCLUSIVE on `transaction_submissions`, `submission_attempts`: reads and writes wait | 1 s |
| {a[W1]} | none | 1 s |
| {a[P1]} | SHARE ROW EXCLUSIVE on `organizations`, `auth.users`: writes wait, sign-in included | 2 s |
| {a[G3]} | none | 1 s |

`lock_timeout` is 3 s for each lock. **Expected on production: 1 to 3 s each.** The rollback of {P1} takes more: ACCESS EXCLUSIVE on
`organizations` and `auth.users`.

### What each read guards

- **{at(PREREAD)}**: the ledger; {len(NEEDED)} earlier versions by name, {NEEDED[-2]} and {NEEDED[-1]} among them; every pre-check term of the five migrations that
  can be asked before the first apply; EXECUTE of the five functions {G2} replaces, for service_role and PUBLIC too; the old
  policy texts below; the settings that {at(FINAL)} pins, with that file's values.
- **{at(CHECK1)}, {at(CHECK2)}, {at(CHECKW)}, {at(POSTREAD)}**: the terms of the kits' own post-checks, which return a row and do not raise, so the kit files are not listed.
  {at(CHECK1)} adds column defaults and table comments, and that no group exists. {at(CHECK2)} adds the three policies {G2} does not touch.
  {at(CHECKW)} holds the ten functions the web wrappers use; five of them are in no cumulative file.
- **{at(PREREAD)}, {at(CHECK1)}, {at(CHECKW)}** refuse when another session has held a lock on a table of the next apply for more than 10 seconds, and also when this session cannot
  see the transaction age of every other session.
- **{at(PLAN1)}, {at(PLAN2)}**: the submissions list at real size, see below.
- **No read of this card covers the objects of the BACKLOG-4292 migrations** beyond their ledger rows.
- Reported only: grants of the two submission tables, group rows, brokerages with AI app connections off, plan rows. The operator compares
  `grants_transaction_submissions` and `grants_submission_attempts` of {at(CHECK2)} with those of {at(PREREAD)}: they must be equal.

### Policy texts

md5 of the text the server prints, `public.` removed and white space collapsed, as the cumulative files do. Before {a[G2]}:

| policy | md5 |
|---|---|
{old}

Trap: tracker row f72b10d7 gives 4ff376e6 and fbf8c788 for `transaction_submissions_update_public`. Those are of the text with its line breaks.
Compared with the text used here they differ although the policy is the same.

After {a[G1]} (the first two) and {a[G2]}:

| policy | md5 |
|---|---|
{new}

**PostgreSQL versions.** The hosted test database, where these were measured and the card was rehearsed, is 17.11; production is 17.6. Same
major version. The md5s above depend on how the server prints a policy back. So do, with much shorter texts, the column defaults and index
expressions of the card checks and post-checks, and the plan wording (`hashed SubPlan`) that {at(PLAN2)} reads.

### The submissions list at real size

{at(PLAN1)} and {at(PLAN2)} run the two queries of the portal's list as one broker and one admin of the brokerage with the most submissions, five
times each, and give the fastest. They print no person and no brokerage. {at(PLAN2)} refuses by itself unless both sets of the policy are read by a
hashed subplan, once per statement. It cannot see the answer of {at(PLAN1)}. **The operator compares:** for each `viewer` and `query`,
`execution_ms` of {at(PLAN2)} may be at most that of {at(PLAN1)} plus 25. The baseline is in the sender's log folder, in the `.result` file of {at(PLAN1)}
(`{RESULTS}{at(PLAN1)}.<attempt>.result`). More than that is a stop, although the entry is `ok`: send nothing further, delete the arm file, report.
`measured` false for one role means nobody of that role can be used: the after-line says "not measured" for it, and the sitting goes on. Both reads
refuse only when neither role can be measured. No group exists on that day, so a group reviewer is not measured: repeat both reads when
the first real group exists.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| {at(PREREAD)} | 22P02 `PREREAD 4293S4 REFUSED: ...`; or any other error | nothing was applied; report the terms and values |
| {at(PLAN1)} | P0001 `PLAN BEFORE 4293S4 ...`; or any other error | nothing was applied; report |
| {applies} | P0001 `MIGRATION <version> REFUSED, nothing changed: ...` or `POST-CHECK <version> FAILED: ...`; or any other SQLSTATE | rolled back, that migration is not applied; report |
| {applies} | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| {applies} | result unknown | the lost-answer procedure below |
| {applies} | ok, but `elapsed_ms` above 10000 in `{RESULTS}<entry>.<attempt>.result` | stop even on ok: send nothing further and delete the arm file `~/Library/Application Support/keepr-prod-apply/arm.json`; report the time. The migration is applied; no rollback without a go |
| {at(CHECK1)}, {at(CHECK2)}, {at(CHECKW)} | 22P02 `CHECK G1`, `CHECK G2` or `CHECK W1 REFUSED: ...`; or any other error | stop: the next apply is not sent. Its own apply is in place: the rule below |
| {at(PLAN2)} | P0001 `PLAN AFTER 4293S4 ...`; any other error; or more than the baseline plus 25 ms | stop; {a[G2]} is in place: the rule below; report both answers |
| {', '.join(at(PER[v]) for v in VERSIONS)} | 22P02 `POSTCHECK <version> FAILED: ...`; or any other error | stop; ask before any rollback |
| {', '.join(at(FIN[v]) for v in (W1, P1, G3))} | 22P02 `POSTCHECK final-... FAILED: ...`; or any other error | stop; report; no rollback |
| {at(POSTREAD)} | 22P02 `POSTREAD 4293S4 REFUSED: ...`; or any other error | stop; report the terms and values |

- The operator reads every answer, and the `elapsed_ms` of every apply, before the next `next`. No red is reinterpreted during the sitting.
- A non-empty `report_only` at {at(FIN[W1])}, {at(FIN[P1])} and {at(FIN[G3])} comes back as `ok`. One line is expected at each of the three: the service_role grants of
  `submission_checklist_items` (`../backlog-4263-prod/README.md`, F-12b). Any other line: report it before the next `next`.
- Older copies of `postcheck-final-4295w1.sql` and `postcheck-final-4297p1.sql` (md5 c27f52a4, 48046c93, 120ba953, 80c48dd9) are not used.

### A red read after its apply has committed

Rule of tracker row 81c5bbed. Two cases are named, because the apply before them is already in place:

- **(a)** {at(CHECK1)} or {at(CHECK2)} refuses on a policy text, because PostgreSQL 17.6 prints it differently from 17.11. The refusal holds the whole text.
- **(b)** {at(PLAN2)} refuses, or its figures are above the limit, after {G2} has committed. The refusal holds the figures.

In both:

1. Stop. The migration IS applied. The sender has deleted the arm after a refusal; after an `ok` that breaks the limit, delete the arm file.
2. Compare the printed text or the plan with the migration.
3. The same meaning, only printed or planned differently: a coordinator row accepts it with new md5s. For (a) the cumulative files hold the same md5s and are
   generated again too, `postcheck-final-4297p1.sql` included. Work continues in a **new sitting**.
4. Anything else goes to the owner with a rollback recommendation.

No rollback without the coordinator and the owner. No red is reinterpreted during the sitting.

### After the last entry: the function over REST

The portal reads PostgREST's PGRST202 as "this database has no such function" (`broker-portal/lib/submissions/supportScope.ts`). So before
a groups screen ships, `group_review_scope_for` must answer over REST. Three requests, by the operator, read-only, no person
and no brokerage named; done once after {at(FINAL)} and **again right before the groups screens ship**.

Each: method POST, path `/rest/v1/rpc/group_review_scope_for` on the production project's API host, headers `apikey`, `Authorization` (Bearer, the
same key) and `Content-Type` (application/json).

| # | key | body | expected |
|---|---|---|---|
| 1 | service role | `{{"p_viewer": "00000000-0000-0000-0000-000000000000", "p_org": "00000000-0000-0000-0000-000000000000"}}` | HTTP 200, `{{"ok": false, "reason": "not_a_member"}}` |
| 2 | service role | `{{"p_viewers": "00000000-0000-0000-0000-000000000000", "p_org": "00000000-0000-0000-0000-000000000000"}}` | HTTP 404, code PGRST202: the check can see a missing function |
| 3 | publishable | the body of 1 | HTTP 401 or 403, code 42501 |

Expected answers are read from the function and the portal's code, not measured. PGRST202 on 1 or 3: the API has not reloaded its
schema; wait a minute, repeat once, then report. Any other answer: report.

### Lost answer on an apply or a rollback

1. Never re-send it. Do not run `next`; the sender has deleted the arm.
2. `marker-read-4293s4.sql`, read-only, outside the sender, at least one minute after the send. `running` above 0: not finished; read again later.
   With `running` 0, an **apply** is applied when `ledger_row` is true and not applied when it is false. For a **rollback** it is the reverse:
   `ledger_row` false means the rollback was applied.
3. Report. On the coordinator's go: a new arm, one `state`, then `resolve <entry> applied --read <state answer>` when it was applied.
   `resolve <entry> not-applied` followed by `next` sends it again: only on a separate go.

### Rollback (not list entries)

Newest first, only on the coordinator's go:

{undo}

Each draft list keeps the entries up to that stop point, then sends for each version the read before, the rollback and the read
after it. It is copied over `RELEASE-LIST.txt` on a branch, committed and armed from there; it is never armed as it is. If only {G3} goes
back, the list ends with `postcheck-final-4297p1.sql`: stop there.

- **{G3} and {G2} must not go back while a brokerage has a live group, and {G1} not while any group row exists** (it drops the rows, and there is no
  copy). The rollback files do not look at groups; the reads before them do and refuse. A group made between the read and the rollback is not seen.
- **{P1}** refuses by itself while a brokerage has AI app connections off, unless the exact number is acknowledged. The owner decides that. Then
  `ACK_OFF` in `gen_4293s4.py` is set to the number, the files are written again, and `rollback-ack-{P1}.sql` takes the place of the rollback in
  the list. That moves the rehearsal calls too, so `check` refuses until their pins are moved with them, on the coordinator's word. It leaves two owner-only tables behind with the rows it removed.
- **{W1}** goes back before 20261221100000 of BACKLOG-4275 can: that rollback refuses while the web functions exist.
- Every rollback but that of {P1} refuses while any later version is in the ledger.
- After a rollback `RELEASE-LIST.txt` itself is not used to go forward again: its entries stay recorded as ok.

### Rehearsal

`harness-4293s4-card-rehearsal.sql` is one rolled-back call for the hosted test database, never production; `-a.sql` and `-b.sql` are the same in two calls (a:
the card, its finals and rollbacks; b: the mutations). Order, expected answer and what it cannot show are in the header;
`gen_4293s4.py judge <saved answer> [one|a|b]` reads the answer.

Result: sent on 2026-12-25 at commit d025372e5 as the two calls, each once, each judged `rehearsal: OK`, the database unchanged after each
(tracker row 0efcb487, accepted in row 81c5bbed). The one-call file was not sent. `gen_4293s4.py check` refuses when one of the three moves.

| call | md5 | in the database | locks held at most |
|---|---|---|---|
| a | `{REHEARSAL_PIN['a']}` | 1,795.0 ms | 1,561.3 ms |
| b | `{REHEARSAL_PIN['b']}` | 1,254.1 ms | 1,170.0 ms |

The plan reads ran for the admin only: that database has no broker they can use. They have not run for a broker on any database.
{END_LINE}
"""


def readme_merge(text, section):
    a, b = text.find(BEGIN_LINE), text.find(END_LINE)
    return text.rstrip('\n') + '\n\n' + section if a < 0 else text[:a] + section + text[b + len(END_LINE) + 1:]


# ------------------------------------------------------------------------------------------------ checks
def unmarked(v, b):
    return b.replace(f" marker: {''.join(MARKER[v])}\n".encode(), b'\n', 1)


def pin_problems(fb=rd):
    bad = [f'{p}: md5 {md5(fb(p))} is not the pinned {want}' for p, want in PIN.items() if md5(fb(p)) != want]
    for v in VERSIONS:
        b = fb(APPLY[v])
        if md5(unmarked(v, b)) != SENT[APPLY[v]]:
            bad.append(f'{APPLY[v]}: without its marker it is not the file sent on the hosted test database')
        if fb(g76.mig_path(v)) not in b:
            bad.append(f'{APPLY[v]}: does not hold the migration byte for byte')
        if not b.split(b'\n')[0].endswith(f" marker: {''.join(MARKER[v])}".encode()):
            bad.append(f"{APPLY[v]}: line 1 has no marker {''.join(MARKER[v])}")
        bad += [f"{APPLY[o]}: holds the marker of {v}" for o in VERSIONS if o != v and ''.join(MARKER[v]).encode() in fb(APPLY[o])]
    return bad


def list_problems(list_text, fb=rd):
    bad = [f'RELEASE-LIST.txt: {p} must never be listed' for p in NEVER if f'|{p}|' in list_text]
    if not JOINED:
        return bad + [f'RELEASE-LIST.txt: {p} is listed, but FIRST and BASE_MD5 are not set' for _, p, _ in ENTRIES if f'|{p}|' in list_text]
    base, blk, _ = split_list(list_text)
    if md5(base) != BASE_MD5:
        bad.append(f'RELEASE-LIST.txt: the entries before {FIRST} are not the pinned ones')
    if not blk:
        return bad + [f'RELEASE-LIST.txt: no block from {FIRST}']
    if blk != block_text(fb):
        bad.append(f'RELEASE-LIST.txt: entries {seq(0)}-{seq(len(ENTRIES) - 1)} differ from what gen_4293s4.py makes')
    return bad


RAISES = re.compile(r"\nSELECT CASE WHEN NOT EXISTS \(SELECT 1 FROM bad\) THEN 'ok'\n            ELSE \('[A-Z0-9 ]+ REFUSED: ' \|\| \(SELECT string_agg\(b\.d, ' \| ' ORDER BY b\.d COLLATE \"C\"\) FROM bad b\)"
                    r" \|\| ' \|\| VALUES: ' \|\| \(SELECT r\.v::text FROM rep r\)\)::integer::text END AS answer,\n")


def read_problems(p, t):
    """a raising read must raise, be one SELECT and write nothing; a plan read has rules of its own"""
    if p in PLANS:
        return plan_problems(p, t)
    code = re.sub(r"'(?:[^']|'')*'", "''", re.sub(r'^--[^\n]*\n', '', t, flags=re.M))
    bad = [] if RAISES.search(t) and '\n  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n' in t else [f'{p}: does not raise on a red term']
    if code.count(';') != 1 or not code.startswith('WITH\n') or re.search(r'\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|GRANT|REVOKE|SET|DO|CALL)\b', code):
        bad.append(f'{p}: not one plain SELECT')
    if code.count('(') != code.count(')'):
        bad.append(f'{p}: parentheses do not match')
    return bad


GUARDS = {RB_PREREAD[G3]: NO_LIVE_GROUP, RB_PREREAD[G2]: NO_LIVE_GROUP, RB_PREREAD[G1]: NO_GROUPS, CHECK1: NO_GROUPS}


def guard_problems(p, t):
    return [f'{p}: the guard {k!r} is not in it' for k, e in GUARDS.get(p, []) if f"    ({sql_lit(k)}, {e})" not in t]


def policy_problems(fb=rt):
    """the wanted policy md5s of the cumulative files and of the card checks are the same"""
    bad = []
    for p, pols in ((PER[G1], GROUP_POL), (PER[G2], NEW_POL), (FINAL, GROUP_POL + NEW_POL)):
        bad += [f'{p}: does not want {w} for {n} {part}' for t, n, part, w in pols if f"('{t}', '{n}', '{w}')" not in fb(p)]
    for p, pols in ((PREREAD, OLD_POL + KEPT_POL), (CHECK1, GROUP_POL + OLD_POL + KEPT_POL), (CHECK2, NEW_POL + KEPT_POL)):
        bad += [f'{p}: does not want {w} for {n} {part}' for t, n, part, w in pols if f"    ('{t}', '{n}', '{part}', '{w}')" not in fb(p)]
    return bad


def rehearsal_problems(fb=rd):
    return [f'{REHEARSAL[w]}: md5 {md5(fb(REHEARSAL[w]))}, but the rehearsed text is {h}: a new rehearsal is needed' for w, h in REHEARSAL_PIN.items() if md5(fb(REHEARSAL[w])) != h]


def static_problems():
    bad = []
    files = sql_files()
    for p, t in files.items():
        if not os.path.exists(os.path.join(REPO, p)) or rt(p) != t:
            bad.append(f'{p} differs from what gen_4293s4.py writes')
    if bad:
        return bad
    for p in [*MADE, *RB_PREREAD.values()]:
        bad += read_problems(p, rt(p)) + guard_problems(p, rt(p))
    bad += policy_problems()
    if counts_now() != COUNTS_PINNED:
        bad.append(f'the terms of the reads are not the pinned ones: { {p: c for p, c in counts_now().items() if COUNTS_PINNED.get(p) != c} }')
    base = split_list(rt(LIST_PATH))[0]
    for v in VERSIONS:
        if not os.path.exists(os.path.join(REPO, DRAFT[v])) or rt(DRAFT[v]) != draft_text(v, base):
            bad.append(f'{DRAFT[v]} differs from what gen_4293s4.py writes')
    readme = rt(README_PATH)
    a, b = readme.find(BEGIN_LINE), readme.find(END_LINE)
    if JOINED and (a < 0 or readme[a:b + len(END_LINE) + 1] != readme_section(base)):
        bad.append('README.md: the gen_4293s4 section differs from what gen_4293s4.py makes')
    if not JOINED and a >= 0:
        bad.append('README.md: has a gen_4293s4 section, but FIRST and BASE_MD5 are not set')
    # every body pinned before the card is what the latest earlier migration writes
    for sig, want in [*at_start()[1], *((re.search(r"to_regprocedure\('([^']+)'\)", e).group(1), re.search(r"IS NOT DISTINCT FROM '([0-9a-f]{32})'", e).group(1))
                                        for k, e in at_start()[0] if k.endswith(' at its current body') or k.startswith('pinned '))]:
        w = g76.writer(g76.fname(sig), G1)
        if w is None or w[1] != [want]:
            bad.append(f'{sig}: pinned {want}, last written {w}')
    order = [l[:14] for l in rt(f'{PROD}/apply-order.txt').split('\n') if re.match(r'\d{14} \|', l) and '20261220190000' <= l[:14] <= G3]
    if order != NEEDED + list(VERSIONS):
        bad.append(f'apply-order.txt: the versions from 20261220190000 to the end of the card are {order}')
    t = rt(FINAL)
    if f'-- State after every lane migration through {G3} ' not in t or 'plan_features' in t:
        bad.append(f'{FINAL}: not the state through {G3}, or it reads plan rows')
    return bad + rehearsal_problems()


def check():
    bad = pin_problems()                       # first: the files below are made from the pinned ones
    bad = bad or static_problems() + list_problems(rt(LIST_PATH))
    print('\n'.join(bad) if bad else f'sitting 4 card: entries {seq(0)} to {seq(len(ENTRIES) - 1)}, the reads, the rehearsal calls and the five draft lists match'
          + ('' if JOINED else '; not numbered yet, nothing of it is in RELEASE-LIST.txt'))
    return 1 if bad else 0


def put(rel, text):
    with open(os.path.join(REPO, rel), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    print('wrote', rel, md5(text), len(text.encode()))


def write(with_list=False):
    base, _, tail = split_list(rt(LIST_PATH))
    bad = pin_problems()
    if with_list and not JOINED:
        bad.append('FIRST and BASE_MD5 are not set')
    if JOINED and md5(base) != BASE_MD5:
        bad.append(f'the entries before {FIRST} are not the pinned ones')
    if bad:
        sys.exit('write REFUSED: ' + ' | '.join(bad))
    for p, t in sql_files().items():
        put(p, t)
    if with_list:
        put(LIST_PATH, base + block_text() + tail)
    for v in VERSIONS:
        put(DRAFT[v], draft_text(v, base))
    if with_list:
        put(README_PATH, readme_merge(rt(README_PATH), readme_section(base)))
    return check() if with_list or not JOINED else 0


def red_on_test():
    """the pre-read sent alone to the hosted test database, which holds all five migrations: the terms that must be red, and no other"""
    names = [k for k, _ in pre_terms()]
    red = [k for k in names if k == f'ledger ends at {PREV}' or k.endswith(' absent') or k.endswith(' at its current body')
           or k in ('select policy organization-wide', 'update policy reviewer arms as 4019', 'attempts policy as 4144')]
    return sorted(red + [f'policy {n} {p} is {dict(((a, b), c) for _, a, b, c in NEW_POL)[(n, p)]}, expected {w}, its text: ...' for _, n, p, w in OLD_POL])


# ------------------------------------------------------------------------------------------------ selftest
def selftest(green_ok=False):
    H = harness()
    flip = lambda path: (lambda p: rd(p)[:900] + b'~' + rd(p)[901:] if p == path else rd(p))
    lst = rt(LIST_PATH)
    cases = [('list: as it is', lambda: list_problems(lst), ''),
             ('list: a rollback listed', lambda: list_problems(lst + line('999', 'apply', ROLLBACK[G2]) + '\n'), 'must never be listed'),
             ('list: a kit post-check that does not raise listed', lambda: list_problems(lst + line('999', 'read', KITPOST[G1]) + '\n'), 'must never be listed'),
             ('rehearsal calls: as rehearsed', rehearsal_problems, ''), ('pins: as written', pin_problems, ''), ('policies: as written', policy_problems, '')]
    cases += [(f'one byte changed: {p}', (lambda q: lambda: pin_problems(flip(q)))(p), 'is not the pinned') for p in PIN]
    cases += [(f'one byte changed: {APPLY[v]}', (lambda q: lambda: pin_problems(flip(q)))(APPLY[v]), 'is not the file sent') for v in VERSIONS]
    cases += [(f'one byte changed: {p}', (lambda q: lambda: rehearsal_problems(flip(q)))(p), 'a new rehearsal is needed') for p in REHEARSAL.values()]
    if JOINED:
        base, blk = split_list(lst)[0], block_text()
        cases += [('list: an earlier entry changed', lambda: list_problems(base.replace('100|', '1OO|', 1) + blk), 'are not the pinned ones'), ('list: the block missing', lambda: list_problems(base), 'no block')]
    else:
        cases += [('list: an entry before the numbers are set', lambda: list_problems(lst + line('484', *ENTRIES[2][:2]) + '\n'), 'are not set')]
    for p in [*(m for m in MADE if m not in PLANS), *RB_PREREAD.values()]:
        t = rt(p)
        row = t.replace(")::integer::text END AS answer", ") END AS answer")
        cases += [(f'{os.path.basename(p)}: raises, one SELECT', (lambda a, b: lambda: read_problems(a, b))(p, t), ''),
                  (f'{os.path.basename(p)}: made to return a row instead of raising', (lambda a, b: lambda: read_problems(a, b))(p, row), 'does not raise')]
    for v in VERSIONS:
        cases.append((f"the kit's own {os.path.basename(KITPOST[v])} in its place", (lambda b: lambda: read_problems('x', b))(rt(KITPOST[v])), 'does not raise'))
    for p, gs in GUARDS.items():
        for k, e in gs:
            t = rt(p)
            assert t.count(f"    ({sql_lit(k)}, {e})") == 1, (p, k)
            cases.append((f'{os.path.basename(p)}: without {k!r}', (lambda a, b: lambda: guard_problems(a, b))(p, t.replace(f"    ({sql_lit(k)}, {e})", f"    ({sql_lit(k)}, true)")), 'is not in it'))
    for p in PLANS:
        t = rt(p)
        e = H.edit
        cases += [(f'{os.path.basename(p)}: as written', (lambda a, b: lambda: plan_problems(a, b))(p, t), ''),
                  (f'{os.path.basename(p)}: prints an id', (lambda a, b: lambda: plan_problems(a, b))(p, e(t, "'measured', true,", "'measured', true, 'brokerage', x_org,")), 'an id or a query text'),
                  (f'{os.path.basename(p)}: prints an id under an allowed key', (lambda a, b: lambda: plan_problems(a, b))(p, e(t, "'set_loops', x_loops)", "'set_loops', x_uid)")), 'an id or a query text'),
                  (f'{os.path.basename(p)}: returns an id column', (lambda a, b: lambda: plan_problems(a, b))(p, e(t, "AS reported;", "AS reported, (SELECT m.user_id FROM public.organization_members m LIMIT 1) AS who;")), 'other columns'),
                  (f'{os.path.basename(p)}: raises the query text', (lambda a, b: lambda: plan_problems(a, b))(p, e(t, "x_viewer, x_query, x_err;", "x_viewer, x_sql, x_err;")), 'raises other values'),
                  (f'{os.path.basename(p)}: a timeout not caught', (lambda a, b: lambda: plan_problems(a, b))(p, e(t, 'WHEN query_canceled OR OTHERS', 'WHEN OTHERS')), 'would show the query text'),
                  (f'{os.path.basename(p)}: never refuses', (lambda a, b: lambda: plan_problems(a, b))(p, e(t, f'IF {PLAN_REFUSE[p]} THEN', 'IF false THEN')), 'does not refuse')]
    # a value changed in the final: the pre-read made from it follows, and the md5 pin stops the generator until it is reviewed
    fin = rt(FINAL)
    for old, new in (("('mcp_settings.notice_version', '4')", "('mcp_settings.notice_version', '6')"), ("'41 3 * * * | SELECT", "'42 3 * * * | SELECT"), ("('feature ai_team_tools default', 'false')", "('feature ai_team_tools default', 'true')")):
        assert fin.count(old) == 1, old
        t2 = fin.replace(old, new)
        diff = [b for a, b in zip(preread_text().split('\n'), preread_text(t2).split('\n')) if a != b]
        cases.append((f'the final wants {new[:60]}: the pre-read follows', lambda d=diff: [] if len(d) == 1 else [f'{len(d)} lines moved'], ''))
        cases.append((f'the final wants {new[:60]}: the generator stops', lambda x=t2: pin_problems(lambda p: x.encode() if p == FINAL else rd(p)), 'is not the pinned'))
    for p, pols in ((CHECK1, GROUP_POL), (CHECK2, NEW_POL)):
        for _, n, part, w in pols:
            cases.append((f'{os.path.basename(p)}: another md5 wanted for {n} {part}', (lambda q, a: lambda: policy_problems(lambda x: rt(x).replace(a, 'f' * 32) if x == q else rt(x)))(p, w), 'does not want'))
    wrong = 0
    for i, (name, f, need) in enumerate(cases):
        if green_ok and i == 1:
            need = ''                 # negative control: a refused case declared acceptable must make the selftest fail
        got = f()
        good = not got if not need else any(need in g for g in got)
        wrong += not good
        print('ok   ' if good else 'WRONG', name, '->', 'refused: ' + ' | '.join(got)[:200] if got else 'accepted')
    wrong += H.selftest()
    print(f'selftest: {"OK" if not wrong else f"{wrong} WRONG"} ({len(cases)} cases)')
    return 1 if wrong else 0


COUNTS_PINNED = {PREREAD: (10, 7, 82, 'd0f0a61235c3'), CHECK1: (0, 9, 111, '665c2b9e70cb'), CHECK2: (0, 7, 54, 'a662f555ae46'), CHECKW: (0, 0, 44, 'a84220ff0ed2'), POSTREAD: (0, 0, 69, '4be3c566611a'),
                 RB_PREREAD[G1]: (0, 0, 14, '96b6888dc564'), RB_PREREAD[G2]: (0, 7, 15, '556272a409fd'), RB_PREREAD[W1]: (4, 0, 1, '5b8b9f60aaa7'),
                 RB_PREREAD[P1]: (3, 0, 5, '8c16df3c104f'), RB_PREREAD[G3]: (0, 0, 5, '66968b819ea0')}


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd in ('write', 'write-list'):
        return write(cmd == 'write-list')
    if cmd == 'check':
        return check()
    if cmd == 'section':
        print(readme_section(split_list(rt(LIST_PATH))[0]), end='')
        return 0
    if cmd == 'expected-red':
        print('\n'.join(red_on_test()))
        return 0
    if cmd == 'counts':
        print('\n'.join(f'{p}: {c}' for p, c in counts_now().items()))
        return 0
    if cmd == 'selftest':
        return selftest(green_ok=len(argv) > 2 and argv[2] == '--control-green-ok')
    if cmd == 'judge' and len(argv) in (3, 4) and (len(argv) == 3 or argv[3] in REHEARSAL):
        with open(argv[2], encoding='utf-8') as fh:
            bad = harness().judge(fh.read(), argv[3] if len(argv) == 4 else 'one')
        print('\n'.join(bad) if bad else 'rehearsal: OK (every step as expected, every mutation red where named)')
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
