#!/usr/bin/env python3
"""Production release list, the reads before sitting 5A and sittings 5A and 5B: migrations 20270103100000 (BACKLOG-4275), 20270105100000 (BACKLOG-4297),
20270106100000, 20270108100000 (BACKLOG-4294), 20270109100000 (BACKLOG-4297), 20270110100000 (BACKLOG-4305). No database access.

Writes and checks, in this folder:
  preread-4297s5.sql        read, raises: every pre-check term of the six migrations that can be asked before the first apply, the
                            card's conditions, and the settings the last cumulative post-check pins (cut from that file).
  check-c03-, -c05-, -c06-, -c08-, -c09-4297s5.sql   reads, raise: the kit's post-check of that version, every pre-check term of the
                            next one, the conditions, one transaction wrote it all.
  postread-4297s5.sql       read, raises: the ledger, the thirteen replaced functions with their access lists, the conditions.
  survey-*-4297s5.sql       the seven reads again, word for word, answering the red terms in a row instead of raising: listed first, on an arm of
                            their own (tracker rows 8f1776ba, c405d1ba). Read-only on any database; expected-reads-4297s5.txt says what each answers on the hosted test database and on production.
  rollback-preread-4297s5-*.sql, rollback-guarded-*.sql, marker-read-4297s5.sql, readback-4297s5.sql   never listed.
  DRAFT-ROLLBACK-LIST-<version>.txt in each kit's folder: one per stop point (never armed).
  README.md, RELEASE-LIST.txt   the section and the entries, only by write-list.
The applies, rollbacks and post-checks are other generators' files, pinned here by md5. As long as the files of 20270110100000 are not
in the tree, nothing is written and check says that it waits.

Usage: gen_4297s5.py [write | write-list | check | section | table | selftest [--control-green-ok] |
       judge-survey <test-9|test-10|production> <read> <saved answer> | judge-lines <state>]
"""
import functools
import json
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_4276 as g76                                                                                  # noqa: E402
import gen_4293s4 as s4                                                                                 # noqa: E402

REPO, REL, PROD, rd, rt, md5, sql_lit = g76.REPO, g76.REL, g76.PROD, g76.rd, g76.rt, g76.md5, g76.sql_lit
LIST_PATH, README_PATH = g76.LIST_PATH, g76.README_PATH
FIRST = 504                                        # the entry after the last one of sitting 4
BASE_MD5 = 'ceb72412671072befbca1eb8c2fc4373'      # md5 of RELEASE-LIST.txt through the entry before FIRST
ROWS_BEFORE = 389                                  # ledger rows once 20270102100000 is applied (tracker row f4c09c5d)
TEST_LOG_ROWS = 101                                # rows of mcp_call_log on the hosted test database when 20270110100000 was measured there
LOG_LIMIT = 10 * TEST_LOG_ROWS                     # above it, a measurement on the test database first (coordinator, row 5d77c682)
LIMIT_LINE = "SET LOCAL statement_timeout = '10s';"   # in the kit's apply of 20270110100000 (coordinator, row 166afcd2, 3)
T = 'supabase/tests'
TRIM, SWITCH, HIST, MOVE, NOTE, DISC = VERSIONS = ('20270103100000', '20270105100000', '20270106100000', '20270108100000', '20270109100000', '20270110100000')
PREV = '20270102100000'
KIT = {TRIM: f'{T}/backlog-4275-trim', SWITCH: f'{T}/backlog-4297-p2', HIST: f'{T}/backlog-4294', MOVE: f'{T}/backlog-4294-p2', NOTE: f'{T}/backlog-4297-notices', DISC: f'{T}/backlog-4305'}
MARKER = {TRIM: ('pre4275', 'trim'), SWITCH: ('pre4297', 'p2'), HIST: ('pre4294', 'p1'), MOVE: ('pre4294', 'p2'), NOTE: ('pre4297', 'n'), DISC: ('pre', '4305')}
TAG = {v: 'c' + v[6:8] for v in VERSIONS}          # c03, c05, c06, c08, c09, c10
KIT_APPLY = {v: f'{KIT[v]}/apply-{v}.sql' for v in VERSIONS}
APPLY = KIT_APPLY
ROLLBACK = {v: f'{KIT[v]}/rollback-{v}.sql' for v in VERSIONS}
KITPOST = {v: f'{KIT[v]}/postcheck-{v}.sql' for v in VERSIONS}
PER = {v: f'{PROD}/postcheck-{v}.sql' for v in VERSIONS}
FIN = {v: f'{PROD}/postcheck-final-{n}.sql' for v, n in zip(VERSIONS, ('4275trim', '4297p2', '4294p1', '4294p2', '4297n', '4305'))}
DRAFT = {v: f'{KIT[v]}/DRAFT-ROLLBACK-LIST-{v}.txt' for v in VERSIONS}
PREREAD, POSTREAD = f'{REL}/preread-4297s5.sql', f'{REL}/postread-4297s5.sql'
CHECK = {v: f'{REL}/check-{TAG[v]}-4297s5.sql' for v in VERSIONS[:-1]}
MARKER_READ, READBACK = f'{REL}/marker-read-4297s5.sql', f'{REL}/readback-4297s5.sql'
RB_PREREAD = {v: f'{REL}/rollback-preread-4297s5-{TAG[v]}.sql' for v in VERSIONS if v not in (TRIM, HIST)}
GUARDED = {v: f'{REL}/rollback-guarded-{v}.sql' for v in (TRIM, HIST)}     # the read that refuses and the rollback in one call (row 166afcd2)
READS = {'preread': PREREAD, **{f'check-{TAG[v]}': p for v, p in CHECK.items()}, 'postread': POSTREAD}
SURVEY = {n: f'{REL}/survey-{n}-4297s5.sql' for n in READS}
EXPECTED = f'{REL}/expected-reads-4297s5.txt'
WAITS = not os.path.exists(os.path.join(REPO, KIT_APPLY[DISC]))
# the bytes applied on the hosted test database: the applies are pinned without the marker at the end of line 1
SENT = {TRIM: '439710066f5198f28eb0971cc530067b', SWITCH: '5818845d986597511868c16136e0cc77', HIST: 'd0bc46cbe9c71100d7b8ac8eea93db02',
        MOVE: '4ac0ce3125c799ee4a4ce529e0a80a8c', NOTE: 'e9f79c88214ac7eb96ec54c4776c7c32', DISC: '656c04662d69d8d310cdd69134f85708'}
SENT_WITH_MARKER = (SWITCH, NOTE, DISC)            # these three had the marker when they were sent there
PIN = {g76.mig_path(v) if not (WAITS and v == DISC) else 'waits': m for v, m in zip(VERSIONS, (
    'afd84818ba93c9fec65aa8091e658f3f', '7b99b03b69e96571c0739455a01f51a4', '5e61c14004f18e3808b4b19a33ed813f',
    '480d00dc0b1474153d6ae469cbc210ad', '0f002e586d006fbb4fe4d364c293ea5d', 'e25456683d8ea9dc4aec769d00737b81'))}
PIN.update(zip((ROLLBACK[v] for v in VERSIONS), ('c04eea19cf9fc78942b5a47c36bc48fe', '1204bddf85dea06766f341002e93829d', '7e37ff7264162c8e10b93a67eb9f7239',
                                                  '1845d5901c5fb57895aa6ce942f6a81d', 'f50698d532a8f5246259514d2f932f69', 'faae12558084be632ae7de16c85b291b')))
PIN.update(zip((KITPOST[v] for v in VERSIONS), ('6d4859ca67f7fa08aa88a50b04279285', '535545782c93f1585c06b895a40a3cf2', 'f051191f03888758d22007226e052ad2', '25b2b036a7f570b946de058c3132f131', '84e0105852aea13b92def12aa2e2644e', '4d14bcc5f9dbff3515a2651d2ad91dcf')))
PIN.update(zip((PER[v] for v in VERSIONS), ('21acd124ce611da67a6b53b1a5c8c096', '127690578a5affc9733390209dab8615', 'b957d9bf45198b896880b7b2826d9e47', 'f93e4d1e5880f5b401fd91fe1b53039a', '9f313b6e4e98e42bbf98ca7783b6d938', '6328b2974eef1280901929d039d35f05')))
PIN.update(zip((FIN[v] for v in VERSIONS), ('c74a4a8def212ed493885ef489acabd8', '2720f4b7547fcc6430562a3b34fa5c3f', 'fe5f076ba57edcb955c6f5689d111fa0',
                                             '0f48335510d6f847b3398124ae184411', 'f37d79a98821d02be4a845d11754bfc3', '7bfcb4de2f9a3b24d1a07ce24c1039b5')))
WITHDRAWN = {'9a034b3775756426281b7e6b96ff9610': 'the first per-version post-check of 20270109100000: its reading could never pass'}
ENTRIES = [('read', p, f'the read {n}, answering its red terms in a row: judged against {os.path.basename(EXPECTED)}') for n, p in SURVEY.items()]
A_FIRST = len(ENTRIES)
ENTRIES += [('read', PREREAD, 'pre-read: raises unless the database is in the state the six migrations need and every condition of the card holds')]
for _v, _n in zip(VERSIONS, (*VERSIONS[1:], None)):
    if _v == MOVE:
        ENTRIES.append(('read', CHECK[HIST], f'opening read of sitting 5B: the file of the last check of {HIST} again; raises'))
    ENTRIES.append(('apply', APPLY[_v], f"migration {_v} unchanged and its ledger row (marker `{''.join(MARKER[_v])}`)"))
    ENTRIES.append(('read', CHECK[_v], f'card check of {_v}, and the pre-check of {_n}; raises') if _n else ('read', KITPOST[_v], f"the kit's own post-check of {_v}; raises"))
    ENTRIES.append(('read', PER[_v], f'cumulative post-check of {_v}; raises'))
    if not _n:
        ENTRIES.append(('read', POSTREAD, 'post-read: ledger, the thirteen replaced functions, their access lists, the conditions; raises'))
    ENTRIES.append(('read', FIN[_v], f'cumulative post-check, state through {_v}; raises'))
B_FIRST = [p for _, p, _ in ENTRIES].index(APPLY[MOVE]) - 1
SITTINGS = {'reads': ENTRIES[:A_FIRST], '5A': ENTRIES[A_FIRST:B_FIRST], '5B': ENTRIES[B_FIRST:]}
assert [len(x) for x in SITTINGS.values()] == [7, 13, 14] and all(len(x) <= 20 for x in SITTINGS.values()), {k: len(x) for k, x in SITTINGS.items()}
NEVER = [*RB_PREREAD.values(), MARKER_READ, READBACK, *ROLLBACK.values(), *DRAFT.values(), *GUARDED.values(), *(KITPOST[v] for v in VERSIONS[:-1])]
BEGIN_LINE = f'<!-- gen_4297s5 begin: generated by {REL}/gen_4297s5.py; do not hand-edit -->'
END_LINE = '<!-- gen_4297s5 end -->'
LEDGER = 'supabase_migrations.schema_migrations'
KEY = 'ai_connections_switch'
seq = lambda i: f'{FIRST + i:03d}'
at = lambda p: seq([q for _, q, _ in ENTRIES].index(p))


# ------------------------------------------------------------------------------------------------ cut from the kits
def rows_of(text, start):
    """[(name, truth)] of a VALUES list, one row a line, from the line after start; the list ends where a line does not open a row"""
    out = []
    for r in text[text.index(start) + len(start):].split('\n'):
        m = re.fullmatch(r"    \('((?:[^']|'')+)', (.+)", r)
        if not m:
            break
        e, depth, i, q = m.group(2), 1, 0, False
        while depth:
            ch = e[i]
            q ^= ch == "'"
            depth += 0 if q else {'(': 1, ')': -1}.get(ch, 0)
            i += 1
        out.append((m.group(1).replace("''", "'"), e[:i - 1]))
        if e[i:] != ',':
            break
    assert out, start
    return out


PRE_TAG = dict(zip(VERSIONS, ('pre4275trim', 'pre4297p2', 'pre4294', 'pre4294p2', 'pre4297n', 'pre4305')))
BODY_IF = re.compile(r"to_regprocedure\('(public\.[^']+)'\)\);\n  IF \(f ->> 'md5' = '([0-9a-f]{32})' AND f ->> 'owner' = '(\w+)' AND f -> 'secdef' = '(true|false)'::jsonb AND f ->> 'vol' = '(\w)'\n"
                     r"      AND f -> 'config' = to_jsonb\(ARRAY\['search_path=\"\"'\]\)\) IS NOT TRUE THEN\n")
PLAIN_IF = re.compile(r"^  IF ((?:(?!f ->|cardinality)(?!\n  (?:IF|END IF)).)+?) THEN(?: +/\*[^*\n]*\*/)?\n    bad := bad \|\| '([^'\n]+)'(?:::text)?;", re.M | re.S)
N_PRE = {TRIM: 8, SWITCH: 16, HIST: 7, MOVE: 6, NOTE: 13, DISC: 21}


@functools.lru_cache(maxsize=None)
def pre_terms_of(v):
    """every pre-check term of the migration, as (name, truth)"""
    blk = s4.block(rt(g76.mig_path(v)), PRE_TAG[v])
    if v in (SWITCH, NOTE, DISC):
        out = rows_of(blk, 'FROM (VALUES\n')
    else:
        out = [(f"{sig} is the text this migration starts from, with owner, mode and settings",
                f"(SELECT md5(p.prosrc) = '{m}' AND pg_catalog.pg_get_userbyid(p.proowner) = '{o}' AND p.prosecdef = {sd} AND p.provolatile = '{vol}' AND p.proconfig = ARRAY['search_path=\"\"']"
                f" FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}')) IS TRUE") for sig, m, o, sd, vol in BODY_IF.findall(blk)]
        out += [('not: ' + what, 'NOT (' + re.sub(r'\s*\n\s*', ' ', c) + ')') for c, what in PLAIN_IF.findall(blk)]
        if v == HIST:
            job = re.search(r"\n  ELSIF (EXISTS \(SELECT 1 FROM cron\.job j WHERE j\.jobname = '[\w-]+'\)) THEN\n    bad := bad \|\| '([^']+)'", blk)
            out.append(('not: ' + job.group(2), f'NOT ({job.group(1)})'))
    n = blk.count('bad := bad ||') if v not in (SWITCH, NOTE, DISC) else len(out)
    assert len(out) == n == N_PRE[v], (v, len(out), n)
    return out


KIT_START = {TRIM: '  FROM (VALUES\n', SWITCH: 'WITH term(k, ok) AS (VALUES\n', HIST: 'FROM (VALUES\n', MOVE: 'FROM (VALUES\n', NOTE: 'WITH term(k, ok) AS (VALUES\n', DISC: 'WITH term(k, ok) AS (VALUES\n'}


@functools.lru_cache(maxsize=None)
def kit_terms(v):
    t = rt(KITPOST[v])
    out = rows_of(t, KIT_START[v])
    assert len(out) == len(re.findall(r"^    \('", t, re.M)), (v, len(out))
    return out


LATER = {f'ledger {v} present' for v in VERSIONS}


def merged(groups):
    """one list of terms: a term asked twice once, two terms of one name told apart by the version they come from"""
    out, seen = {}, set()
    for tag, terms in groups:
        for k, e in terms:
            if e in seen:
                continue
            k = k if k not in out else f'{k} ({tag})'
            assert k not in out, k
            out[k] = e
            seen.add(e)
    return list(out.items())


# ------------------------------------------------------------------------------------------------ the card's conditions
KEY_ROWS = f"FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id WHERE fd.key = '{KEY}'"
OFF = '(SELECT count(*) FROM public.org_ai_connection_settings s WHERE s.connections_enabled IS FALSE)'
LIVE_RUN = "EXISTS (SELECT 1 FROM public.cloud_blob_erase_runs r WHERE r.mode IS DISTINCT FROM 'dry_run')"
CONDITIONS = [('no run of the erase job on record is anything but a practice run', f'NOT {LIVE_RUN}'),
              (f'enabled plan rows of {KEY}: 0', f'(SELECT count(*) {KEY_ROWS} AND pf.enabled) = 0'),
              (f'organization overrides naming {KEY}: 0', f"(SELECT count(*) FROM public.organization_plans op WHERE op.feature_overrides ? '{KEY}') = 0"),
              ('brokerages with AI app connections off: 0', f'{OFF} = 0')]
# a table that may not be there yet: counted through query_to_xml, so that every read runs on a database in any state (the idiom of entries 426 and 448)
counted = lambda t: (f"(CASE WHEN pg_catalog.to_regclass('public.{t}') IS NULL THEN NULL ELSE (pg_catalog.xpath('/row/n/text()', pg_catalog.query_to_xml('SELECT count(*) AS n FROM public.{t}', false, true, '')))[1]::text::bigint END)")
HISTORY_OFF = [('the deal history switch is off', "(SELECT count(*) = 1 AND bool_and((to_jsonb(w) ->> 'deal_history') = 'false') FROM public.cloud_release_switches w)"),
               ('no deal history row', f"{counted('cloud_deal_history')} = 0")]
# from the apply of 20270105100000 on; its transaction time is the created_at of the plan key
PLAN_QUIET = [(f'no plan row of {KEY}, enabled or not: nobody created a plan', f'(SELECT count(*) {KEY_ROWS}) = 0'),
              (f'no plan created and no plan feature saved since {SWITCH} was applied',
               f"(SELECT count(*) FROM public.feature_definitions f WHERE f.key = '{KEY}') = 1 AND NOT EXISTS (SELECT 1 FROM public.admin_audit_logs a JOIN public.feature_definitions f ON f.key = '{KEY}'"
               " WHERE a.action IN ('plan.created', 'plan_feature.updated') AND a.created_at >= f.created_at)")]
CANNOT_WRITE = [('this transaction is read-only', "pg_catalog.current_setting('transaction_read_only') = 'on'")]
LOG_SIZE = [(f'mcp_call_log has at most {LOG_LIMIT} rows, ten times the hosted test database', f'(SELECT count(*) FROM public.mcp_call_log) <= {LOG_LIMIT}')]
FRESH_RUN = [('the newest run of the erase job is a practice run of the last 3 hours',
              "(SELECT r.mode = 'dry_run' AND r.started_at > pg_catalog.now() - interval '3 hours' FROM public.cloud_blob_erase_runs r ORDER BY r.started_at DESC LIMIT 1) IS TRUE")]
conditions_after = lambda v: CONDITIONS + FRESH_RUN + (PLAN_QUIET if v >= SWITCH else []) + (HISTORY_OFF if v >= HIST else []) + (LOG_SIZE if v < DISC else []) + CANNOT_WRITE
LOCKED = {TRIM: ('public.cloud_message_files', 'public.cloud_autosave_settings'), SWITCH: ('public.org_ai_connection_settings',),
          HIST: ('public.cloud_release_switches', 'public.cloud_deals', 'public.cloud_deal_parties'), MOVE: (), NOTE: ('public.org_ai_connection_settings_audit',),
          DISC: ('public.organizations', 'public.mcp_call_log')}
no_old = lambda v: [s4.SEES, s4.no_old(*LOCKED[v])] if LOCKED[v] else []
rows_after = lambda v: ROWS_BEFORE + (VERSIONS.index(v) + 1 if v in VERSIONS else 0)
ledger_terms = lambda v: [(f'ledger ends at {v}', f"(SELECT max(m.version) FROM {LEDGER} m) IS NOT DISTINCT FROM '{v}'"), (f'ledger has {rows_after(v)} rows', f'(SELECT count(*) FROM {LEDGER} m) = {rows_after(v)}')]


# ------------------------------------------------------------------------------------------------ cut from the last final
NOT_YET = (f'feature {KEY} default and tier', 'default of org_ai_disconnect_events.kind')
NEW_JOB = 'cloud-deal-history-purge'


def live_terms(final=None):
    """every data value and scheduled job the last final pins that is there before the first apply, with its values and expressions"""
    final = rt(FIN[DISC]) if final is None else final
    want = dict(s4.values_of(final, 'dat', 'name, want'))
    assert all(n in want for n in NOT_YET), want.keys()
    out = [(f'{n} is {w}', f'{s4.arm(final, n)} IS NOT DISTINCT FROM {sql_lit(w)}') for n, w in want.items() if n not in NOT_YET]
    a = final.index(s4.JOB_HEAD) + len(s4.JOB_HEAD)
    expr = re.sub(r'\s*\n\s*', ' ', final[a:final.index(s4.JOB_TAIL, a)].strip())
    jobs = s4.values_of(final, 'job', 'name, want')
    assert len(jobs) == 5 and NEW_JOB in dict(jobs) and expr.count('j.name') == 1, jobs
    return out + [(f'cron job {n}: {w}', f"{expr.replace('j.name', sql_lit(n))} IS NOT DISTINCT FROM {sql_lit(w)}") for n, w in jobs if n != NEW_JOB]


ROLES = ('PUBLIC', 'anon', 'authenticated', 'service_role', 'mcp_reader')


@functools.lru_cache(maxsize=None)
def functions_of(v):
    """[(signature as the final spells it, body md5)] of the functions a migration writes"""
    names = re.findall(r'^CREATE (?:OR REPLACE )?FUNCTION (public\.\w+)\(', rt(g76.mig_path(v)), re.M)
    out = [m for m in re.findall(r"^    \('(public\.\w+\([^']*\))', '([0-9a-f]{32})', '", rt(FIN[DISC]), re.M) if m[0].split('(')[0] in names]
    assert len(out) == len(names) == {TRIM: 4, SWITCH: 7, HIST: 5, MOVE: 3, NOTE: 6, DISC: 6}[v], (v, names, out)
    return out


@functools.lru_cache(maxsize=None)
def replaced():
    """the thirteen functions the six migrations replace: written by an earlier migration too"""
    out = [(v, s, m) for v in VERSIONS for s, m in functions_of(v) if g76.writer(g76.fname(s), TRIM) is not None]
    assert len(out) == 13, [s for _, s, _ in out]
    return out


@functools.lru_cache(maxsize=None)
def final_rights():
    """{(signature, role): 'true' | 'false'}: whether the function's own access list names the role, as the last final pins it"""
    return {(s, r): w for s, r, w in re.findall(r"^    \('(public\.\w+\([^']*\))', '(\w+)', '(true|false)', 'function execute api role'\)", rt(FIN[DISC]), re.M)}


def execute_term(s, r, want):
    """an entry of the function's own access list that names the role: what the finals read. A right that comes through a membership is not in it. No function: red"""
    grantee = '0' if r == 'PUBLIC' else f"pg_catalog.to_regrole('{r}')::oid"
    return (f"{s} EXECUTE granted to {r} itself: {want}",
            f"(SELECT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))) a WHERE a.privilege_type = 'EXECUTE' AND a.grantee = {grantee})"
            f" FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{s}')) IS {want.upper()}")


def execute_terms():
    return [execute_term(s, r, final_rights()[s, r]) for _, s, _ in replaced() for r in ROLES]


def same_tx(v):
    fns = [s for s, _ in functions_of(v)]
    return (f'one transaction wrote the ledger row of {v} and its {len(fns)} functions',
            f"(SELECT count(*) FROM unnest(ARRAY[{', '.join(sql_lit(s) for s in fns)}]::text[]) w(sig) JOIN pg_catalog.pg_proc p ON p.oid = pg_catalog.to_regprocedure(w.sig)"
            f" JOIN {LEDGER} m ON m.version = '{v}' AND m.xmin = p.xmin) = {len(fns)}")


def who_term():
    """the one rule of the new tables whose text no other listed read requires (SR row 3017383c, S1)"""
    m = re.search(r"^    \('org_ai_disconnect_notices', 'org_ai_disconnect_notices_who', '(CHECK (?:[^']|'')*)'\)", rt(FIN[DISC]), re.M)
    assert m, 'who'
    return [('org_ai_disconnect_notices_who has the text the last post-check reports',
             "(SELECT pg_catalog.pg_get_constraintdef(k.oid) FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.org_ai_disconnect_notices')"
             f" AND k.conname = 'org_ai_disconnect_notices_who') IS NOT DISTINCT FROM '{m.group(1)}'")]


# ------------------------------------------------------------------------------------------------ terms of each read
def preread_terms(final=None):
    pres = [(TAG[v], [t for t in pre_terms_of(v) if t[0] not in LATER]) for v in VERSIONS]
    left = [t[0] for v in VERSIONS for t in pre_terms_of(v) if t[0] in LATER]
    assert left == [f'ledger {SWITCH} present', f'ledger {SWITCH} present', f'ledger {NOTE} present'], left
    return merged([('card', ledger_terms(PREV)), *pres, ('card', CONDITIONS + LOG_SIZE + FRESH_RUN + CANNOT_WRITE), ('final', live_terms(final)), ('card', no_old(TRIM))])


def check_terms(v):
    n = VERSIONS[VERSIONS.index(v) + 1]
    return merged([('card', ledger_terms(v) + [same_tx(v)]), (TAG[v], kit_terms(v)), (TAG[n], pre_terms_of(n)), ('card', conditions_after(v) + no_old(n))])


def postread_terms():
    return merged([('card', ledger_terms(DISC) + [same_tx(v) for v in VERSIONS]),
                   ('card', [(f'{s} has the body of {v}', f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{s}')) IS NOT DISTINCT FROM '{m}'") for v, s, m in replaced()]),
                   ('card', execute_terms() + who_term() + conditions_after(DISC))])


RB_GUARD = {
    DISC: [('the action was never used', f"{counted('org_ai_disconnect_events')} = 0"),
           ('no log row of the three new events', "NOT EXISTS (SELECT 1 FROM public.mcp_call_log l WHERE l.event IN ('org_disconnect', 'removed_from_org', 'deactivated_in_org'))")],
    NOTE: [('no notice of a switch change waits to be sent', "NOT EXISTS (SELECT 1 FROM public.org_ai_connection_notices n WHERE n.status = 'due')")],
    MOVE: [CONDITIONS[0]],
    HIST: HISTORY_OFF,
    SWITCH: [PLAN_QUIET[0], CONDITIONS[2], CONDITIONS[3]],
    TRIM: [CONDITIONS[0]]}
RB_LOCKED = {**LOCKED, MOVE: ('public.cloud_blob_erase_runs',), HIST: LOCKED[HIST] + ('public.cloud_deal_history',), NOTE: LOCKED[NOTE] + ('public.org_ai_connection_notices',),
             DISC: ('public.org_ai_disconnect_events', 'public.org_ai_disconnect_notices', 'public.mcp_call_log')}


def rb_terms(v):
    bodies = [(f'{s} has the body of {v}', f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{s}')) IS NOT DISTINCT FROM '{m}'") for s, m in functions_of(v)]
    return merged([('card', ledger_terms(v)[:1] + bodies + RB_GUARD[v] + [s4.SEES, s4.no_old(*RB_LOCKED[v])])])


# ------------------------------------------------------------------------------------------------ the reads
# the hosted test database is known by its marker account (md5 of its id, as in every kit's guard)
DATABASE = "(SELECT CASE WHEN EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '53a385187695375e2e8695625a20a77a') THEN 'hosted test database' ELSE 'not the hosted test database' END)"


def report(v):
    """reported values: counts, settings and times, never an id or a name of a person or an organization"""
    rows = [('database', DATABASE), ('transaction_read_only', "pg_catalog.current_setting('transaction_read_only')"),
            ('ledger_max', f'(SELECT max(m.version) FROM {LEDGER} m)'), ('ledger_rows', f'(SELECT count(*) FROM {LEDGER} m)'),
            ('ledger_tail', f"(SELECT jsonb_agg(m.version ORDER BY m.version) FROM {LEDGER} m WHERE m.version >= '{PREV}')"),
            ('erase_runs_by_mode', '(SELECT jsonb_object_agg(k.mode, k.n) FROM (SELECT r.mode, count(*) AS n FROM public.cloud_blob_erase_runs r GROUP BY r.mode) k)'),
            ('newest_erase_run', '(SELECT max(r.started_at) FROM public.cloud_blob_erase_runs r)'),
            ('switch_key_plan_rows', f'(SELECT count(*) {KEY_ROWS})'), ('switch_key_plan_rows_enabled', f'(SELECT count(*) {KEY_ROWS} AND pf.enabled)'),
            ('switch_key_overrides', f"(SELECT count(*) FROM public.organization_plans op WHERE op.feature_overrides ? '{KEY}')"),
            ('brokerages_off', OFF), ('plans', '(SELECT count(*) FROM public.plans)'),
            ('plan_changes_last_24_hours', "(SELECT count(*) FROM public.admin_audit_logs a WHERE a.action IN ('plan.created', 'plan_feature.updated') AND a.created_at > pg_catalog.now() - interval '24 hours')"),
            ('mcp_call_log_rows', '(SELECT count(*) FROM public.mcp_call_log)')]
    if v in VERSIONS and v >= HIST:
        rows += [('deal_history_switch', "(SELECT string_agg(to_jsonb(w) ->> 'deal_history', ',') FROM public.cloud_release_switches w)"), ('deal_history_rows', counted('cloud_deal_history'))]
    if v in VERSIONS and v >= NOTE:
        rows += [('switch_notices', counted('org_ai_connection_notices'))]
    if v == DISC:
        rows += [('disconnect_events', counted('org_ai_disconnect_events'))]
    rows += [('waiting_locks', '(SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted)'),
             ('oldest_transaction_seconds', "(SELECT round(extract(epoch FROM max(pg_catalog.now() - a.xact_start))::numeric, 1) FROM pg_catalog.pg_stat_activity a WHERE a.pid <> pg_catalog.pg_backend_pid())"),
             ('server_version', "pg_catalog.current_setting('server_version')"), ('now', 'pg_catalog.now()')]
    return ',\n'.join(f"    '{k}', {e}" for k, e in rows)


def raising_read(path, head, label, terms, state):
    names = [k for k, _ in terms]
    assert len(set(names)) == len(names), sorted(k for k in names if names.count(k) > 1)
    body = ',\n'.join(f'    ({sql_lit(k)}, {e})' for k, e in terms)
    return (f"-- {os.path.basename(path)}  (generated by {REL}/gen_4297s5.py; do not hand-edit)\n{head}"
            "-- Raises (the sender records refused and deletes the arm) when a term does not hold, with every reported value in the text:\n"
            f"--   ERROR 22P02 invalid input syntax for type integer: \"{label} REFUSED: <term> | ... || VALUES: {{...}}\"\n"
            "-- Prints counts, settings and times, never an id. One SELECT, one row. Writes nothing.\n"
            f"WITH\nterm(k, ok) AS (VALUES\n{body}),\n"
            "bad(d) AS (\n  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n"
            f"rep(v) AS (SELECT jsonb_build_object(\n{report(state)}))\n"
            + ANSWER.replace('@@LABEL@@', label))


ANSWER = ("SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n"
          "            ELSE ('@@LABEL@@ REFUSED: ' || (SELECT string_agg(b.d, ' | ' ORDER BY b.d COLLATE \"C\") FROM bad b) || ' || VALUES: ' || (SELECT r.v::text FROM rep r))::integer::text END AS answer,\n"
          "       (SELECT count(*) FROM term) AS terms_read, (SELECT r.v FROM rep r) AS reported;\n")
SURVEY_ANSWER = ("SELECT '@@NAME@@' AS read, (SELECT r.v ->> 'database' FROM rep r) AS database, (SELECT count(*) FROM term) AS terms_read, (SELECT count(*) FROM bad) AS terms_red,\n"
                 "       (SELECT coalesce(jsonb_agg(b.d ORDER BY b.d COLLATE \"C\"), '[]'::jsonb) FROM bad b) AS red, (SELECT r.v FROM rep r) AS reported;\n")


def survey_text(name):
    """the read, word for word from WITH to its last statement; that one answers the red terms"""
    t = raw_read(name)
    body = t[t.index('\nWITH\n') + 1:]
    label = re.search(r"ELSE \('([A-Z0-9 ]+) REFUSED: '", body).group(1)
    tail = ANSWER.replace('@@LABEL@@', label)
    assert body.endswith(tail), name
    return (f"-- survey-{name}-4297s5.sql  (generated by {REL}/gen_4297s5.py; do not hand-edit). An entry of RELEASE-LIST.txt, on the arm before sitting 5A.\n"
            f"-- The read {os.path.basename(READS[name])}, word for word, with another last statement: it answers the red terms in a row and does not raise.\n"
            f"-- For the hosted test database and for production before the first apply; what is expected on each: {os.path.basename(EXPECTED)}.\n"
            "-- The first statement makes the transaction read-only: nothing in it can write. The answer says which database it is.\n"
            "SET TRANSACTION READ ONLY;\n" + body[:-len(tail)] + SURVEY_ANSWER.replace('@@NAME@@', name))


raw_read = lambda name: {'preread': preread_text, 'postread': postread_text}.get(name, lambda: check_text(next(v for v in CHECK if name == f'check-{TAG[v]}')))()


def preread_text(final=None):
    return raising_read(PREREAD, f"-- README.md: read before {os.path.basename(APPLY[TRIM])}; read-only.\n"
                        f"-- Guards: the ledger ends at {PREV} with {ROWS_BEFORE} rows; every pre-check term of the six migrations that can be asked now, cut from\n"
                        f"-- them; the card's conditions; the settings {os.path.basename(FIN[DISC])} pins, with that file's values; no old\n"
                        "-- transaction on the tables of the first apply.\n", 'PREREAD 4297S5', preread_terms(final), PREV)


def check_text(v):
    n = VERSIONS[VERSIONS.index(v) + 1]
    return raising_read(CHECK[v], f"-- README.md: read after {os.path.basename(APPLY[v])} and before {os.path.basename(APPLY[n])}; read-only.\n"
                        f"-- Guards: every term of the kit's own post-check of {v}; every pre-check term of {n}; one transaction\n"
                        "-- wrote it all; the card's conditions; no old transaction on the tables of the next apply.\n", f'CHECK {TAG[v].upper()} 4297S5', check_terms(v), v)


def postread_text():
    return raising_read(POSTREAD, f"-- README.md: read after the last apply and its post-checks; read-only.\n"
                        f"-- Guards: the ledger ends at {DISC} with {rows_after(DISC)} rows; one transaction wrote each migration; the thirteen replaced\n"
                        "-- functions have the new bodies, and their access lists name the same roles; one rule's text; the card's conditions.\n", 'POSTREAD 4297S5', postread_terms(), DISC)


def rb_preread_text(v):
    return raising_read(RB_PREREAD[v], f"-- NOT an entry of RELEASE-LIST.txt; read-only. Read right before the rollback of {v} in the draft rollback lists.\n", f'ROLLBACK PREREAD {TAG[v].upper()} 4297S5', rb_terms(v), v)


def guarded_text(v):
    """the read that refuses, then the rollback file byte for byte: one call, one transaction; an error in the first undoes and stops everything"""
    t = raising_read(GUARDED[v], '', f'ROLLBACK {v}', rb_terms(v), v)
    return (f"-- rollback-guarded-{v}.sql (generated by {REL}/gen_4297s5.py; do not hand-edit). NOT an entry of RELEASE-LIST.txt.\n"
            f"-- One call: a read that raises, then {ROLLBACK[v]}, byte for byte.\n"
            f"-- The rollback file does not refuse while a later version is in the ledger; the read does, and then nothing is rolled back:\n"
            f"--   ERROR 22P02 invalid input syntax for type integer: \"ROLLBACK {v} REFUSED: <term> | ... || VALUES: {{...}}\"\n"
            "SET LOCAL lock_timeout = '3s';\n" + t[t.index('\nWITH\n') + 1:] + rt(ROLLBACK[v]))


def marker_read_text():
    rows = ',\n'.join([f"    ('apply {v}', '{MARKER[v][0]}' || '{MARKER[v][1]}', '{v}')" for v in VERSIONS]
                     + [f"    ('rollback {v}', '-- rollback-' || '{'guarded-' if v in GUARDED else ''}{v}.sql (generated', '{v}')" for v in VERSIONS])
    return (f"-- marker-read-4297s5.sql  (generated by {REL}/gen_4297s5.py; do not hand-edit)\n"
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


def readback_text():
    """one plain SELECT the read-only SQL tool takes: no call that starts with pg_"""
    terms = merged([('card', ledger_terms(DISC)[:1] + [(f'{s} has the body of {v}', f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{s}')) IS NOT DISTINCT FROM '{m}'") for v, s, m in replaced()]),
                    ('card', [(k, e.replace('pg_catalog.now()', 'now()')) for k, e in CONDITIONS + FRESH_RUN + PLAN_QUIET + [HISTORY_OFF[0], ('no deal history row', '(SELECT count(*) FROM public.cloud_deal_history) = 0')]])])
    rows = ',\n'.join(f'    ({sql_lit(k)}, {e})' for k, e in terms)
    return (f"-- readback-4297s5.sql  (generated by {REL}/gen_4297s5.py; do not hand-edit). NOT a list entry; read-only.\n"
            "-- Read after the last entry, right before the main merge and again after it. ok must be true and bad empty.\n"
            "-- plan_rows_any or plan_changes above 0: somebody created a plan or saved plan features, against the card's rule: report it;\n"
            "-- plan_rows_enabled above 0 is a grant: stop.\n"
            f"-- Since the apply of {SWITCH}: the plan key's created_at is its transaction time. One SELECT. Writes nothing.\n"
            f"WITH since(t) AS (SELECT f.created_at FROM public.feature_definitions f WHERE f.key = '{KEY}'),\nterm(k, ok) AS (VALUES\n{rows})\n"
            "SELECT bool_and(t.ok IS TRUE) AS ok, count(*) AS terms_read, coalesce(array_agg(t.k ORDER BY t.k) FILTER (WHERE t.ok IS NOT TRUE), ARRAY[]::text[]) AS bad,\n"
            f"       (SELECT count(*) {KEY_ROWS}) AS plan_rows_any, (SELECT count(*) {KEY_ROWS} AND pf.enabled) AS plan_rows_enabled,\n"
            "       (SELECT count(*) FROM public.admin_audit_logs a, since s WHERE a.action IN ('plan.created', 'plan_feature.updated') AND a.created_at > s.t) AS plan_changes,\n"
            "       (SELECT count(*) FROM public.org_ai_connection_notices) AS switch_notices, (SELECT count(*) FROM public.org_ai_disconnect_events) AS disconnect_events, now() AS read_at\n"
            "  FROM term t;\n")


def sql_files():
    return {PREREAD: preread_text(), **{CHECK[v]: check_text(v) for v in CHECK}, POSTREAD: postread_text(),
            **{SURVEY[n]: survey_text(n) for n in SURVEY},
            **{RB_PREREAD[v]: rb_preread_text(v) for v in RB_PREREAD}, **{GUARDED[v]: guarded_text(v) for v in GUARDED}, MARKER_READ: marker_read_text(), READBACK: readback_text(), EXPECTED: expected_text()}


# ------------------------------------------------------------------------------------------------ the lists
def split_list(text):
    i = text.find(f'\n# Entries {FIRST}-')
    if i < 0:
        return text, '', ''
    k = text.find('\n# Entries ', i + 1)
    return (text[:i + 1], text[i + 1:], '') if k < 0 else (text[:i + 1], text[i + 1:k + 1], text[k + 1:])


line = lambda n, kind, p, fb=rd: f'{n}|{kind}|{p}|{md5(fb(p))}|{len(fb(p))}'


def block_text(fb=rd):
    return (f"# Entries {seq(0)}-{seq(len(ENTRIES) - 1)} (BACKLOG-4275, 4297, 4294, 4305: {', '.join(VERSIONS)}): the seven reads through {seq(A_FIRST - 1)}, sitting 5A through {seq(B_FIRST - 1)}, sitting 5B from {seq(B_FIRST)}, each on a new arm. See README.md in this folder.\n"
            f"# Made by {REL}/gen_4297s5.py write-list; the entries before are pinned by md5; its check recomputes md5 and bytes.\n"
            + ''.join(line(seq(i), k, p, fb) + '\n' for i, (k, p, _) in enumerate(ENTRIES)))


AFTER_UNDO = {DISC: FIN[NOTE], NOTE: FIN[MOVE], MOVE: FIN[HIST], HIST: FIN[SWITCH], SWITCH: FIN[TRIM], TRIM: PREREAD}


def draft_text(v, base, fb=rd):
    n = [p for _, p, _ in ENTRIES].index(APPLY[v]) + 1
    kept = block_text(fb).split('\n')[:2 + n]
    undo = [r for x in reversed(VERSIONS) if x <= v for r in ((('apply', GUARDED[x]),) if x in GUARDED else (('read', RB_PREREAD[x]), ('apply', ROLLBACK[x]))) + (('read', AFTER_UNDO[x]),)]
    return (f"# {os.path.basename(DRAFT[v])} (generated by {REL}/gen_4297s5.py; do not hand-edit). DRAFT: NOT a release list, never armed,\n"
            "# never referenced by RELEASE-LIST.txt. Used only on the coordinator's go, when the newest applied migration is\n"
            f"# {v}: then it is copied over RELEASE-LIST.txt on a branch, committed, and armed from that commit.\n"
            "# Entries before this card are RELEASE-LIST.txt's, unchanged.\n"
            f"# From {seq(n)}, newest first: the read before a rollback and the rollback, or both in one call, then the read that describes the state after it. The operator can stop after\n"
            "# any of those last reads.\n" + base + '\n'.join(kept) + '\n' + ''.join(line(seq(n + i), k, p, fb) + '\n' for i, (k, p) in enumerate(undo)))


def table(fb=rd):
    return '\n'.join(f"| {seq(i)} | {'reads' if i < A_FIRST else '5A' if i < B_FIRST else '5B'} | {k} | `{p}` | `{md5(fb(p))}` | {len(fb(p))} | {r} |" for i, (k, p, r) in enumerate(ENTRIES))


def readme_section(base, fb=rd):
    a = {v: at(APPLY[v]) for v in VERSIONS}
    undo = '\n'.join(f'- `{ROLLBACK[v]}` (md5 `{PIN[ROLLBACK[v]]}`), ' + (f'sent as `{os.path.basename(GUARDED[v])}`' if v in GUARDED else f'read first: `{os.path.basename(RB_PREREAD[v])}`') + f', read after: `{os.path.basename(AFTER_UNDO[v])}`; stop point after {v}: `{DRAFT[v]}`' for v in reversed(VERSIONS))
    finals = '\n'.join(f'| {a[v]} | {v} | {at(FIN[v])} | `{os.path.basename(FIN[v])}` |' for v in VERSIONS)
    checks = ', '.join(at(CHECK[v]) for v in CHECK)
    commands = '```\n' + '\n'.join(judge_lines('production')) + '\n```'
    surveys = '\n'.join(f"| `{os.path.basename(SURVEY[n])}` | `{md5(fb(SURVEY[n]))}` | {len(terms_of_read(n))} | " + ' | '.join(str(len(red_expected(n, st))) for st in STATES) + ' |' for n in READS)
    return f"""{BEGIN_LINE}
## Entries {seq(0)}-{seq(len(ENTRIES) - 1)}: BACKLOG-4275, 4297, 4294 and 4305, migrations {', '.join(VERSIONS)}

On one day, each on a new arm: **the seven reads**, {seq(0)} to {seq(A_FIRST - 1)}; **5A**, {seq(A_FIRST)} to {seq(B_FIRST - 1)} ({len(SITTINGS['5A'])} sends); **5B**, {seq(B_FIRST)} to {seq(len(ENTRIES) - 1)} ({len(SITTINGS['5B'])} sends). Production starts at ledger {PREV}, {ROWS_BEFORE} rows,
stands at {HIST}, {rows_after(HIST)} rows, between them, and ends at {DISC}, {rows_after(DISC)} rows. `RELEASE-LIST.txt` through entry {seq(len(ENTRIES) - 1)} has md5
`{md5(base + block_text(fb))}`.

| entry | sitting | kind | file | md5 | bytes | role |
|---|---|---|---|---|---|---|
{table(fb)}

The order is fixed: each migration refuses once its own or a later version is in the ledger, so one that is skipped can only come back
renumbered. {TRIM} must be in before {SWITCH}, although {SWITCH} does not ask for it: the reads do.

### Which final belongs to which apply

A final describes the state through one version. It is read right after that version's apply and at no other time: the finals before
`{os.path.basename(FIN[NOTE])}` pin that `org_ai_connection_settings_audit` has no trigger and are red once {NOTE} is in.

| after apply | version | entry | final |
|---|---|---|---|
{finals}

### Preconditions

- **P1.** Every entry before the first one of the arm is done: {seq(0)} for the seven reads, {seq(A_FIRST)} for 5A, {seq(B_FIRST)} for 5B. Each arm needs the owner's go and a
  slot of the coordinator.
- **P2.** Armed from a pushed commit; the before-note states its SHA and the list md5.
- **P3.** Each apply is the file applied on the hosted test database, plus the marker at the end of line 1 for {TRIM}, {HIST} and
  {MOVE}. `embed_check_4297s5.py` proves it byte for byte against the commit each was sent from. {a[DISC]} holds the line
  `{LIMIT_LINE}` in the kit's own file, so it ran on the hosted test database first.
- **P4.** {DISC} is applied on the hosted test database, and both forms of its two-session run are done there.
- **P5.** The two sittings and the main merge are on the same day, the sittings first. If 5B cannot run that day, production stays at {HIST}, the main
  merge waits, and 5B needs a new slot. It then opens with {seq(B_FIRST)}, the last check of 5A again.
- **P6.** From {seq(A_FIRST)} until the read-back after the main merge nobody saves plan features and nobody creates a plan on production, and nobody gives the plan key
  `{KEY}` to a plan or an organization.
- **P7.** No send in minutes 20 to 30 of the hour (the erase job runs at 23) and none from 04:05 to 04:25 UTC (from {a[HIST]} on a job runs at 04:13).
  The clock is read again before the `next` of each apply.
- **P8.** `mcp_call_log` holds at most {LOG_LIMIT} rows, ten times the {TEST_LOG_ROWS} of the hosted test database. {at(PREREAD)} and the checks up to {a[DISC]} refuse above it: then a
  measurement on the test database comes first.
- **P9.** The version of the deployed `cloud-blob-erase` function is read from the project's function list and written into the before-note. It is not in the
  database. Version: ______ , read at: ______ .
- **P10.** The seven reads were answered as expected by the hosted test database (state `test-10`), any difference explained; and by production, as entries {seq(0)} to
  {seq(A_FIRST - 1)}, on the day of 5A and before it.

- **P11.** Nobody switches the erase job to live from {a[TRIM]} on until the read-backs of this release are done, the one after the main merge included. The reads do not
  prevent it: they look at the runs on record, so they only notice a live run afterwards.

### Conditions every read holds

| condition | where | when it does not hold |
|---|---|---|
| no run of the erase job on record is anything but a practice run | every read of this card | stop |
| the newest run is a practice run of the last 3 hours | every read | stop. The setting itself is not in the database: these two lines are the evidence |
| enabled plan rows of `{KEY}`: 0 | every read | stop |
| organization overrides naming it: 0 | every read | stop |
| brokerages with AI app connections off: 0 | every read | stop |
| no plan row of the key, enabled or not; no plan created and no plan feature saved since {a[SWITCH]} | from {at(CHECK[SWITCH])} on, so {seq(B_FIRST)} asks it between the sittings | stop |
| the deal history switch is off and its table is empty | from {at(CHECK[HIST])} on | stop |
| the thirteen replaced functions have the new bodies, and their access lists name the same roles as before | {at(POSTREAD)} | stop |

A plan that is created gets a row of the key that is not enabled. That is no grant, but it breaks P6, and the rollback of {SWITCH} then refuses.
`plan_changes_last_24_hours` counts plans created and plan features saved in the admin log, before {a[SWITCH]} too.

### The seven reads before 5A: entries {seq(0)} to {seq(A_FIRST - 1)}

They show that every read of this card runs on production without an error before anything there changes. Read-only, no COMMIT; the generator refuses a file
that has one. `survey-*.sql` hold the seven reads of this card word for word, with another last statement: they answer the red terms in a row instead of raising. Their first
statement makes the transaction read-only, and the answer names the database. `expected-reads-4297s5.txt` lists the red terms of each by name, on the
hosted test database and on production before 5A.

**Pass rule** (tracker row c405d1ba). Every answer names production (`not the hosted test database`); the pre-read has 0 red; each of the other six is red in EXACTLY its
expected terms, no more and no fewer. The sender records each as `ok` whatever is red, so nothing stops by itself: after each send the operator runs
`gen_4297s5.py judge-survey production <read> <the .answer file>`, and reads the answer too. An error, a difference or a missing answer: **5A does not start**, and the
coordinator is told. The six are sent again inside 5A and 5B, raising, each at its own point.

{commands}

| read | md5 | terms | red, test database ({NOTE[4:8]} in) | red, test database ({DISC[4:8]} in) | red, production before 5A |
|---|---|---|---|---|---|
{surveys}

On the hosted test database one term is red in every read for a reason of its own: the override of the plan key that the owner's test left on one brokerage.

**On the hosted test database first**, one read-only sitting of the same seven files on its own note, once {DISC} is applied there. Each answer is judged with
`gen_4297s5.py judge-survey test-10 <read> <answer>`. A difference: stop and explain; this card does not go to production until it is explained.
Read there on 2026-12-26 (tracker row cfc84efd): the first six were red in exactly their expected terms. `{os.path.basename(SURVEY['postread'])}` was not: seven of its
EXECUTE terms asked for the effective right, which counts memberships. They now read the function's own access list, as the finals do, and that file is read there again.

### Locks

`lock_timeout` is 3 s for each lock. An apply that does not get a lock changes nothing.

| entry | locks until the apply commits | who waits |
|---|---|---|
| {a[TRIM]} | ACCESS EXCLUSIVE on `cloud_message_files`, `cloud_autosave_settings` | every Keepr Cloud call of a desktop, every AI app call that checks the person's settings |
| {a[SWITCH]} | SHARE on `org_ai_connection_settings` | a change of the switch; the deletion of a brokerage |
| {a[HIST]} | ACCESS EXCLUSIVE on `cloud_release_switches`, `cloud_deals`, `cloud_deal_parties` | every Keepr Cloud save, My deals, every AI app call that reads deals |
| {a[MOVE]} | no table | nobody |
| {a[NOTE]} | SHARE ROW EXCLUSIVE on `org_ai_connection_settings_audit` | a change of the switch |
| {a[DISC]} | SHARE ROW EXCLUSIVE on `organizations`, then ACCESS EXCLUSIVE on `mcp_call_log` while its rows are read once | a change of a brokerage; every AI app call |

The first five took 1 to 2 s each on the hosted test database. {a[DISC]}, measured there on 2026-12-26 at 14:32:06 UTC: one call, HTTP 200, 0.8 s of wall time, with
{TEST_LOG_ROWS} rows in `mcp_call_log`, no wait for a lock (tracker row c20e9d54). A desktop call gives up after 30 s.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| {at(PREREAD)} | 22P02 `PREREAD 4297S5 REFUSED: ...`; or any other error | nothing was applied; report the terms and values |
| {', '.join(a.values())} | P0001 `MIGRATION <version> REFUSED, nothing changed: ...` or `POST-CHECK <version> FAILED: ...`; or any other SQLSTATE | rolled back, that migration is not applied; report |
| {', '.join(a.values())} | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| {a[DISC]} | 57014: a statement ran into its 10 s | rolled back; nothing more is sent; tell the coordinator, with the number of rows. The limit is for each statement, not for the whole apply |
| {', '.join(a.values())} | result unknown | the lost-answer procedure below |
| {', '.join(a.values())} | ok, but `elapsed_ms` above 10000 in the `.result` file | stop even on ok: send nothing further and delete the arm file; report the time. The migration is applied; no rollback without a go |
| {checks}, {at(KITPOST[DISC])}, {at(POSTREAD)} | 22P02 `CHECK ...`, `POSTCHECK ...` or `POSTREAD 4297S5 REFUSED: ...`; or any other error | stop: the next apply is not sent. Its own apply is in place: ask before any rollback |
| {', '.join(at(PER[v]) for v in VERSIONS)} | 22P02 `POSTCHECK <version> FAILED: ...`; or any other error | stop; ask before any rollback |
| {', '.join(at(FIN[v]) for v in VERSIONS)} | 22P02 `POSTCHECK final-... FAILED: ...`; or any other error | stop; report; no rollback |

- The operator reads every answer, and the `elapsed_ms` of every apply, before the next `next`. No red is reinterpreted during a sitting.
- The sender has one way past a red read, its command `accept`. It is not used on this card without the coordinator's go.
- A check whose ONLY red term is an old transaction or a lock says nothing about the migration: stop, report; on the coordinator's word the
  same read is sent again under a new arm.
- `report_only` of a final comes back as `ok`. One line is expected at each: the service_role grants of `submission_checklist_items`
  (`../backlog-4263-prod/README.md`, F-12b). **Any other line is a stop**, one about `org_ai_disconnect_notices_who` at {at(FIN[DISC])} included. {at(POSTREAD)} reads that text too and refuses.
- The sender deletes the arm after any result but `ok`. After {seq(A_FIRST - 1)} the arm of the seven reads is deleted by hand, after {seq(B_FIRST - 1)} that of 5A.
- The per-version post-check of {NOTE} on this card is md5 `{PIN[PER[NOTE]]}`, the only one that can pass; an older copy is not used.

### After the last entry

`readback-4297s5.sql`, read-only, outside the sender: once after {at(FIN[DISC])}, once right before the main merge, once after it. `ok` true, `bad` empty, `plan_rows_enabled` 0. `plan_changes`
counts plans created and plan features saved since {a[SWITCH]}.

### Lost answer on an apply or a rollback

1. Never re-send it. Do not run `next`; the sender has deleted the arm.
2. `marker-read-4297s5.sql`, read-only, outside the sender, at least one minute after the send. `running` above 0: not finished; read again later.
   With `running` 0, an **apply** is applied when `ledger_row` is true and not applied when it is false. For a **rollback** it is the reverse.
3. Report. On the coordinator's go: a new arm, one `state`, then `resolve <entry> applied --read <state answer>` when it was applied.
   `resolve <entry> not-applied` followed by `next` sends it again: only on a separate go.

### Lost answer on a read inside 5A or 5B

Never re-send it. Do not run `next`. One `state` read, then report. A read changes nothing, but what it would have refused is not known: the sitting does not
continue until the answer of the lost read is known, on the coordinator's word.

### Rollback (not list entries)

**There is no go to use any of these, the two guarded ones included** (tracker row 8f1776ba). Newest first, only on a separate ruling of the coordinator and the owner's go:

{undo}

| version | its rollback can be used |
|---|---|
| {DISC} | until the action is used once. After that it refuses; the action is stopped with `REVOKE EXECUTE ON FUNCTION public.disconnect_org_ai_apps(uuid) FROM authenticated` |
| {NOTE} | while no notice waits to be sent, or with their exact number acknowledged; not before {DISC} is gone |
| {MOVE} | while no live run of the erase job is on record and no later version is in the ledger. Messages of an earlier computer are hidden again |
| {HIST} | while its switch is off and the table is empty. The file itself does not refuse for {MOVE}, {NOTE} or {DISC}: it is only sent as `{os.path.basename(GUARDED[HIST])}`, one call that reads, refuses or rolls back |
| {SWITCH} | while no plan row, enabled or not, and no override names the plan key, and no brokerage is off. The read before it finds such a row: stop, ask the coordinator |
| {TRIM} | while the erase job only practises. The file itself does not refuse for later versions: it is only sent as `{os.path.basename(GUARDED[TRIM])}`, one call. Before any rollback of 20261221115000, 20261221110000 or 20261221100000 |

After a rollback `RELEASE-LIST.txt` itself is not used to go forward again: its entries stay recorded as ok.
{END_LINE}
"""


# ------------------------------------------------------------------------------------------------ checks
def unmarked(v, b):
    return b if v in SENT_WITH_MARKER else b.replace(f" marker: {''.join(MARKER[v])}\n".encode(), b'\n', 1)


def pin_problems(fb=rd):
    bad = [f'{p}: md5 {md5(fb(p))} is not the pinned {want}' for p, want in PIN.items() if md5(fb(p)) != want]
    for v in VERSIONS:
        b = fb(KIT_APPLY[v])
        if md5(unmarked(v, b)) != SENT[v]:
            bad.append(f'{KIT_APPLY[v]}: without its marker it is not the file applied on the hosted test database')
        if fb(g76.mig_path(v)) not in b:
            bad.append(f'{KIT_APPLY[v]}: does not hold the migration byte for byte')
        if not b.split(b'\n')[0].endswith(f" marker: {''.join(MARKER[v])}".encode()):
            bad.append(f"{KIT_APPLY[v]}: line 1 has no marker {''.join(MARKER[v])}")
        bad += [f"{KIT_APPLY[o]}: holds the marker of {v}" for o in VERSIONS if o != v and ''.join(MARKER[v]).encode() in fb(KIT_APPLY[o])]
    return bad


def limit_problems(fb=rt):
    """the limit for each statement is in the kit's own apply, once and before the migration text; the card adds nothing to that file"""
    t = fb(KIT_APPLY[DISC])
    return [] if t.split(rt(g76.mig_path(DISC)))[0].count(LIMIT_LINE + '\n') == 1 == t.count(LIMIT_LINE) else [f'{KIT_APPLY[DISC]}: not one line {LIMIT_LINE!r}, before the migration text']


def list_problems(list_text, fb=rd):
    bad = [f'RELEASE-LIST.txt: {p} must never be listed' for p in NEVER if f'|{p}|' in list_text]
    bad += [f'RELEASE-LIST.txt: names the withdrawn file {m}, {why}' for m, why in WITHDRAWN.items() if m in list_text]
    base, blk, _ = split_list(list_text)
    if md5(base) != BASE_MD5:
        bad.append(f'RELEASE-LIST.txt: the entries before {FIRST} are not the pinned ones')
    if not blk:
        bad.append(f'RELEASE-LIST.txt: no block from {FIRST}')
    elif blk != block_text(fb):
        bad.append(f'RELEASE-LIST.txt: entries {seq(0)}-{seq(len(ENTRIES) - 1)} differ from what gen_4297s5.py makes')
    return bad


def plain_select(p, t):
    code = re.sub(r"'(?:[^']|'')*'", "''", re.sub(r'^--[^\n]*\n', '', t, flags=re.M))
    bad = []
    if code.count(';') != 1 or not code.startswith('WITH') or re.search(r'\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|GRANT|REVOKE|SET|DO|CALL)\b', code):
        bad.append(f'{p}: not one plain SELECT')
    if code.count('(') != code.count(')'):
        bad.append(f'{p}: parentheses do not match')
    return bad


def read_problems(p, t):
    bad = plain_select(p, t)
    if not (s4.RAISES.search(t) and '\n  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n' in t):
        bad.append(f'{p}: does not raise on a red term')
    return bad


def guard_problems(p, t, terms):
    return [f'{p}: the term {k!r} is not in it' for k, e in terms if f'    ({sql_lit(k)}, {e})' not in t]


GUARDS = {PREREAD: CONDITIONS + LOG_SIZE + FRESH_RUN + CANNOT_WRITE, **{CHECK[v]: conditions_after(v) for v in CHECK}, POSTREAD: conditions_after(DISC), **{RB_PREREAD[v]: RB_GUARD[v] for v in RB_PREREAD}, **{GUARDED[v]: RB_GUARD[v] for v in GUARDED}}


def readback_problems(t):
    bad = plain_select(READBACK, t)
    if re.search(r'\b(pg_|lo_)\w*\s*\(|current_setting|set_config|dblink', re.sub(r'^--[^\n]*\n', '', t, flags=re.M)):
        bad.append(f'{READBACK}: calls a function the read-only SQL tool refuses')
    return bad


def survey_problems(name, t):
    """a survey is the read's own terms and reports, read-only from its first statement on, and answers a row"""
    p, code = SURVEY[name], re.sub(r'^--[^\n]*\n', '', t, flags=re.M)
    bad = [] if code.startswith('SET TRANSACTION READ ONLY;\nWITH\n') else [f'{p}: does not start read-only']
    bad += plain_select(p, code[code.index('WITH\n'):])
    a, b = (x[x.index('\nWITH\n'):x.index('\nSELECT ', x.index('\nrep(v) AS'))] for x in (rt(READS[name]), t))
    if a != b:
        bad.append(f'{p}: other terms or reports than {READS[name]}')
    if '::integer' in t[t.index('\nSELECT ', t.index('\nrep(v) AS')):]:
        bad.append(f'{p}: raises')
    if re.search(r'\bcommit\b', t, re.I):
        bad.append(f'{p}: holds the word COMMIT')
    return bad


def guarded_problems(v, t):
    p, rb = GUARDED[v], rt(ROLLBACK[v])
    if not t.endswith(rb):
        return [f'{p}: does not end with the rollback file byte for byte']
    head = re.sub(r'^--[^\n]*\n', '', t[:-len(rb)], flags=re.M)
    bad = [] if head.startswith("SET LOCAL lock_timeout = '3s';\nWITH\n") and s4.RAISES.search(head) else [f'{p}: the read before the rollback does not raise on a red term']
    if ledger_terms(v)[0][1] not in head:
        bad.append(f'{p}: does not refuse while a later version is in the ledger')
    return bad + guard_problems(p, t, RB_GUARD[v])


def static_problems():
    bad = []
    for p, t in sql_files().items():
        if not os.path.exists(os.path.join(REPO, p)) or rt(p) != t:
            bad.append(f'{p} differs from what gen_4297s5.py writes')
    if bad:
        return bad
    for p in [PREREAD, *CHECK.values(), POSTREAD, *RB_PREREAD.values()]:
        bad += read_problems(p, rt(p)) + guard_problems(p, rt(p), GUARDS[p])
    bad += readback_problems(rt(READBACK))
    for n in SURVEY:
        bad += survey_problems(n, rt(SURVEY[n]))
    for v in GUARDED:
        bad += guarded_problems(v, rt(GUARDED[v]))
    base = split_list(rt(LIST_PATH))[0]
    bad += [f'{DRAFT[v]} differs from what gen_4297s5.py writes' for v in VERSIONS if not os.path.exists(os.path.join(REPO, DRAFT[v])) or rt(DRAFT[v]) != draft_text(v, base)]
    readme = rt(README_PATH)
    a, b = readme.find(BEGIN_LINE), readme.find(END_LINE)
    if a < 0 or readme[a:b + len(END_LINE) + 1] != readme_section(base):
        bad.append('README.md: the gen_4297s5 section differs from what gen_4297s5.py makes')
    order = [x[:14] for x in rt(f'{PROD}/apply-order.txt').split('\n') if re.match(r'\d{14} \|', x) and PREV < x[:14] <= DISC]
    if order != list(VERSIONS):
        bad.append(f'apply-order.txt: the versions after {PREV} through {DISC} are {order}')
    return bad


def check():
    if WAITS:
        print(f'WAITS: the files of {DISC} are not in this tree; nothing of this card is written or listed')
        return 1 if f'\n# Entries {FIRST}-' in rt(LIST_PATH) or os.path.exists(os.path.join(REPO, PREREAD)) else 0
    bad = pin_problems()
    bad = bad or static_problems() + list_problems(rt(LIST_PATH)) + limit_problems() + model_problems() + pinned_problems() + log_size_problems() + effective_all()
    print('\n'.join(bad) if bad else f'the seven reads, sittings 5A and 5B: entries {seq(0)} to {seq(len(ENTRIES) - 1)}, the reads, the surveys, the two guarded rollbacks and the six draft lists match')
    return 1 if bad else 0


def put(rel, text):
    with open(os.path.join(REPO, rel), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    print('wrote', rel, md5(text), len(text.encode()))


def write(with_list=False):
    if WAITS:
        sys.exit(f'write REFUSED: the files of {DISC} are not in this tree')
    base, _, tail = split_list(rt(LIST_PATH))
    bad = pin_problems() + ([] if md5(base) == BASE_MD5 else [f'the entries before {FIRST} are not the pinned ones'])
    if bad:
        sys.exit('write REFUSED: ' + ' | '.join(bad))
    for p, t in sql_files().items():
        put(p, t)
    for v in VERSIONS:
        put(DRAFT[v], draft_text(v, base))
    if with_list:
        put(LIST_PATH, base + block_text() + tail)
        text, section = rt(README_PATH), readme_section(base)
        a, b = text.find(BEGIN_LINE), text.find(END_LINE)
        put(README_PATH, text.rstrip('\n') + '\n\n' + section if a < 0 else text[:a] + section + text[b + len(END_LINE) + 1:])
    return check() if with_list else 0


# ------------------------------------------------------------------------------------------------ what each read answers on a database in a known state
STATES = {'test-9': (VERSIONS[:5], 389, True, 'hosted test database'), 'test-10': (VERSIONS, 390, True, 'hosted test database'), 'production': ((), ROWS_BEFORE, False, 'not the hosted test database')}
STATE_TEXT = {'test-9': f'the hosted test database with {TRIM} to {NOTE} applied (its state since 2026-12-26 05:44 UTC)', 'test-10': f'the same once {DISC} is applied too',
              'production': 'production before sitting 5A'}


def holds(tag, k, e, state):
    """whether a term is expected to hold: by the versions applied, never by running it"""
    done, rows, override, _ = STATES[state]
    newest = max((PREV, *done))
    there = lambda v: v in done or v <= PREV
    m = re.fullmatch(r'ledger ends at (\d{14})', k)
    if m:
        return newest == m.group(1)
    m = re.fullmatch(r'ledger has (\d+) rows', k)
    if m:
        return rows == int(m.group(1))
    m = re.search(r"m\.version (=|>=) '(\d{14})'", e)
    if m and 'pg_proc' not in e:
        hit = there(m.group(2)) if m.group(1) == '=' else newest >= m.group(2)
        return hit if (e.count('NOT EXISTS') + e.count('NOT (')) % 2 == 0 else not hit
    m = re.search(r"m\.version = '(\d{14})' AND m\.xmin = p\.xmin", e)
    if m:
        return m.group(1) in done
    m = re.fullmatch(r'not: an object of (\d{14}) already present', k)
    if m:
        return m.group(1) not in done
    sig, body = re.search(r"to_regprocedure\('(public\.\w+)\(", e), re.search(r"(?:IS NOT DISTINCT FROM|IS DISTINCT FROM|=) '([0-9a-f]{32})'", e)
    writer = next((v for v in VERSIONS if sig and sig.group(1) in [x.split('(')[0] for x, _ in functions_of(v)]), None)
    old = {x.split('(')[0] for _, x, _ in replaced()}
    if sig and body:
        if writer is None:                          # none of the six writes it, so its body stays: true in every state, if an earlier migration wrote it
            return True if g76.writer(g76.fname(sig.group(1) + '('), TRIM) else None
        is_new = body.group(1) in [m5 for _, m5 in functions_of(writer)]
        return is_new == (writer in done)
    if sig and writer and 'IS NULL' not in e and re.search(r'( execute (public|anon|authenticated|service_role|mcp_reader)| EXECUTE granted to \w+ itself: (true|false)| exact grants| owner (mode|definer) config)$', k):
        return sig.group(1) in old or writer in done
    fixed = {f'organization overrides naming {KEY}: 0': not override, 'functions naming the active computer': MOVE in done, 'cloud_deal_history no privilege public': True,
             'the log accepts the nine events as read': DISC not in done, 'feature ai_connections_switch absent': SWITCH not in done, 'feature ai_connections_switch': SWITCH in done,
             PLAN_QUIET[1][0]: SWITCH in done, 'the deal history switch is off': HIST in done, 'no deal history row': HIST in done, 'no trigger on the history table': NOTE not in done,
             'the trigger: after insert, each row, enabled, the only one': NOTE in done, 'one notice per change and person': NOTE in done, 'no notice table yet': NOTE not in done,
             'notice table: row security, no policy, no API role': NOTE in done, 'no table of this migration yet': DISC not in done, 'cron job cloud-deal-history-purge': HIST in done,
             'public.get_my_ai_connections_allowed() absent': SWITCH not in done, 'org_ai_disconnect_notices_who has the text the last post-check reports': DISC in done,
             'not: cron job cloud-deal-history-purge already present': HIST not in done, 'switch column default false': HIST in done}
    if k in fixed:
        return fixed[k]
    if k.startswith('no function of this migration yet'):
        return (DISC if 'disconnect_org_ai_apps' in e else NOTE) not in done
    if re.match(r'column (cloud_message_files\.trimmed_at|cloud_autosave_settings\.files_over)', k):
        return TRIM in done
    if re.match(r'cloud_deal_history|cloud_deals\.part_meta|cloud_deal_parties\.part_meta', k):
        return HIST in done
    return True if always(k) else None


# the terms that hold in every state, each with its reason; a term that is in no rule of the model makes check fail
ALWAYS = {
    'a rule of the card about data; red is a stop': [
        'no run of the erase job on record is anything but a practice run', 'not: an erase run has already scrubbed rows: find out whose before applying this', f'enabled plan rows of {KEY}: 0',
        'brokerages with AI app connections off: 0', 'no brokerage has connections off', PLAN_QUIET[0][0], LOG_SIZE[0][0], FRESH_RUN[0][0]],
    'about the moment of the read, not about a migration': [s4.SEES[0], CANNOT_WRITE[0][0], *(s4.no_old(*t)[0] for t in LOCKED.values() if t)],
    'tables, columns, rules and the extension of earlier migrations, which none of the six changes': [
        'the account columns', 'the code columns', 'the connection columns', 'the log columns', 'the member columns', 'the name columns', 'the request columns', 'the switch columns', 'the token columns',
        'the history table carries who, when, before and after', 'the call log accepts refused', 'ending a connection ends its codes and tokens, and nothing else refers to one', 'not: pg_cron is not installed',
        'org_ai_connection_settings no API role, row security, no policy', 'org_ai_connection_settings_audit no API role, row security, no policy'],
    'the reader role and its two functions, which are replaced and never dropped': [
        'mcp_reader cannot create in schema public', '_mcp_r_list_deal_messages passes _mcp_reader_ok', '_mcp_r_get_message passes _mcp_reader_ok']}
PINNED_WHY = 'a setting or a job the last final pins after the six, and none of the six writes'


@functools.lru_cache(maxsize=None)
def always(k):
    """the reason a term holds in every state, or None"""
    return next((why for why, names in ALWAYS.items() if k in names), PINNED_WHY if k in {n for n, _ in live_terms()} else None)


@functools.lru_cache(maxsize=None)
def terms_of_read(name):
    v = next((x for x in CHECK if name == f'check-{TAG[x]}'), None)
    return preread_terms() if name == 'preread' else postread_terms() if name == 'postread' else check_terms(v)


red_expected = functools.lru_cache(maxsize=None)(lambda name, state: sorted((k for k, e in terms_of_read(name) if not holds(name, k, e, state)), key=lambda x: x.encode()))


def judge_lines(state):
    """one command a read, in the order they are sent"""
    where = (lambda n: f'{s4.RESULTS}{at(SURVEY[n])}.1.answer') if state == 'production' else (lambda n: f'answers/{n}.json')
    return [f'python3 -I {REL}/gen_4297s5.py judge-survey {state} {n} {where(n)}' for n in READS]


def expected_text():
    out = [f'# {os.path.basename(EXPECTED)} (generated by {REL}/gen_4297s5.py; do not hand-edit)', '# The red terms each survey is expected to answer, derived from the versions applied, not measured. Anything else, more or less: report it.',
           '# A term about locks, sessions or the newest run of the erase job is expected to hold; red there is a passing state: report it.', '']
    for state, text in STATE_TEXT.items():
        out += [f'== {state}: {text}', f"   database: {STATES[state][3]}; transaction_read_only: on; ledger rows: {STATES[state][1]}", '']
        for n in READS:
            red = red_expected(n, state)
            out += [f'{n}: {len(terms_of_read(n))} terms, {len(red)} red'] + ['  - ' + k for k in red] + ['']
    return '\n'.join(out)


# the names of the terms of each read, and of the red ones in each state: (how many, md5 of the names, one a line). A term dropped, added or renamed,
# and a change of the model, is seen here even when the numbers stay the same
TERMS_PINNED = {'preread': (96, 'b6d72815e1e4a68dde4a63c67604bc1f'),
                'check-c03': (78, '8b8349233b365faab4a38979dfe2435d'),
                'check-c05': (51, '8024a09c04b0df6f291906c54dcf0b6e'),
                'check-c06': (65, '70496312f355a139b9272685b0edf43e'),
                'check-c08': (55, '84683b0f6821ccac17f02ce57ab51c94'),
                'check-c09': (59, '4d91b03413c08548066f14dc1168083a'),
                'postread': (97, '23167c6fc468cdbbb3332f869ae659cc')}
RED_PINNED = {'test-9': {'preread': (28, '419c27f125933510b476853556f37dd0'),
                           'check-c03': (12, '529d7b146644eb0a5742774b88aa3c99'),
                           'check-c05': (9, '4ad400f5c36a5970facf2f6a6f081838'),
                           'check-c06': (7, 'f4f9f2fe752ca9d527df55153f9dac88'),
                           'check-c08': (7, 'cad646cf28c545959f28a644e85b293e'),
                           'check-c09': (2, '5111d45daa468b75137385a7ba765aa4'),
                           'postread': (5, 'cfc0f865566403de532488ab7f2ed76a')},
              'test-10': {'preread': (33, '26370e8de391116e33f08b282eea2f07'),
                           'check-c03': (11, 'd8a61c05e1e96e49fd22ea249f82b1c5'),
                           'check-c05': (9, '4ad400f5c36a5970facf2f6a6f081838'),
                           'check-c06': (7, 'f4f9f2fe752ca9d527df55153f9dac88'),
                           'check-c08': (7, 'cad646cf28c545959f28a644e85b293e'),
                           'check-c09': (7, 'e404e71535ca46f91360f9e356f43384'),
                           'postread': (2, '5d745abd2238971c9b522b9ab40cc7e2')},
              'production': {'preread': (0, 'd41d8cd98f00b204e9800998ecf8427e'),
                           'check-c03': (43, 'f6e665dd9a9e58ac3dc7fc79616e9b0f'),
                           'check-c05': (15, 'f2be1b9c0c1eaac1b707bec291becd40'),
                           'check-c06': (35, '31abca770ed6e1e85102c2b795cb8478'),
                           'check-c08': (12, '213cbe1348c7520eb99196c872f9572e'),
                           'check-c09': (29, '4aa343cc3c280fbdcca532ba490838b1'),
                           'postread': (25, '165f359f8f40149ac77c1d50f059dd7e')}}
LOG_TERM = '(SELECT count(*) FROM public.mcp_call_log) <= 1010'


named = lambda names: (len(names), md5('\n'.join(names)))


def pinned_problems(terms=None, red=None):
    terms, red = terms or (lambda n: [k for k, _ in terms_of_read(n)]), red or red_expected
    bad = [f'{n}: the terms are {named(terms(n))}, pinned {TERMS_PINNED[n]}' for n in READS if named(terms(n)) != TERMS_PINNED[n]]
    return bad + [f'{st}, {n}: the expected red terms are {named(red(n, st))}, pinned {ws[n]}' for st, ws in RED_PINNED.items() for n in READS if named(red(n, st)) != ws[n]]


def log_size_problems(fb=rt):
    """every read before the apply that reads mcp_call_log row by row asks its size (README, P8)"""
    return [f'{p}: does not refuse above 1010 rows of mcp_call_log' for p in (PREREAD, *CHECK.values()) if f', {LOG_TERM}),\n' not in fb(p)]


def model_problems(read=None):
    """a term no rule of the model knows is an error, never a term that is taken to hold"""
    read = read or terms_of_read
    return [f'{n}: the model does not know the term {k!r}' for n in READS for k, e in read(n) if any(holds(n, k, e, st) is None for st in STATES)]


# ------------------------------------------------------------------------------------------------ rights that come through a membership
@functools.lru_cache(maxsize=None)
def members():
    """{role: the roles whose rights it has without asking}: every GRANT <role> TO <role> of the migrations that inherits; PUBLIC for everyone"""
    out = {r: {'PUBLIC'} for r in ROLES if r != 'PUBLIC'}
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase/migrations'))):
        if f.endswith('.sql'):
            for parent, role, how in re.findall(r'^\s*GRANT\s+(\w+)\s+TO\s+(\w+)([^;]*);', rt(f'supabase/migrations/{f}'), re.M):
                if 'INHERIT FALSE' not in how.upper():
                    out.setdefault(role, {'PUBLIC'}).add(parent)
    while any((more := {r: {x for p in ps for x in out.get(p, ())} - ps for r, ps in out.items()}).values()):
        for r, x in more.items():
            out[r] |= x
    return out


HAS = re.compile(r"\bhas_(\w+?)_privilege\('(\w+)', ")


def effective_problems(name, terms):
    """has_*_privilege answers the effective right. A term that expects none for a role although a role it is a member of has it can never hold"""
    asked, bad = [], []
    for k, e in terms:
        no, yes = re.match(r'NOT has_', e) or re.search(r"(= false|IS FALSE|IS NOT DISTINCT FROM '\(none\)')$", e), re.search(r'(= true|IS TRUE)$', e)
        for m in HAS.finditer(e):
            i, depth = m.end(), 1
            while depth:
                depth += {'(': 1, ')': -1}.get(e[i], 0)
                i += 1
            if not (no or yes):
                bad.append(f'{name}: {k!r}: cannot tell what it expects')
            asked.append((k, (m.group(1), e[m.end():i - 1]), 'PUBLIC' if m.group(2) == 'public' else m.group(2), not no))
    has = {(what, r) for _, what, r, yes in asked if yes}
    for k, what, r, yes in asked:
        sig = re.search(r"to_regprocedure\('([^']+)'\)", what[1]) if what[0] == 'function' else None
        for parent in sorted(members().get(r, ())):
            if not yes and ((what, parent) in has or sig and final_rights().get((sig.group(1), parent)) == 'true'):
                bad.append(f'{name}: {k!r} expects no right, but {r} is a member of {parent}, which has it')
    return bad


effective_all = lambda: [b for n in READS for b in effective_problems(n, terms_of_read(n))] + [b for v in VERSIONS for b in effective_problems(f'rollback {v}', rb_terms(v))]


def access_model(terms, more=(), less=(), gone=()):
    """The names of the EXECUTE terms that are red, their own text run in SQLite over a model: one row for each entry of an access list, made from what the
    last final pins, and memberships from the migrations. It shows what the text of a term tells apart. It is not PostgreSQL: aclexplode, acldefault (a function
    without a list), to_regrole and has_function_privilege are replaced by the model."""
    db = sqlite3.connect(':memory:')
    db.executescript('CREATE TABLE pg_proc (oid); CREATE TABLE acl (fn, grantee, privilege_type);')
    entries = {k for k, w in final_rights().items() if w == 'true'} | set(more)
    db.executemany('INSERT INTO pg_proc VALUES (?)', [(s,) for s in {s for s, _ in final_rights()} - set(gone)])
    db.executemany("INSERT INTO acl VALUES (?, ?, 'EXECUTE')", [(s, 0 if r == 'PUBLIC' else r) for s, r in entries - set(less)])
    db.create_function('has_function_privilege', 3, lambda r, s, _: int(any((s, x) in entries - set(less) for x in {'PUBLIC' if r == 'public' else r} | members().get(r, set()))))
    red = []
    for k, e in terms:
        e = e.replace("pg_catalog.aclexplode(coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))) a WHERE ", 'acl a WHERE a.fn = p.oid AND ')
        e = re.sub(r"pg_catalog\.to_regrole\(('\w+')\)::oid", r'\1', re.sub(r"pg_catalog\.to_regprocedure\(('[^']+')\)", r'\1', e)).replace('pg_catalog.', '')
        if db.execute(f'SELECT ({e}) IS TRUE').fetchone()[0] != 1:
            red.append(k)
    return red


def judge_survey(state, name, text):
    """[what is not as expected] of one saved answer: the row, or the array the API wraps it in"""
    row = json.loads(text)
    row = row[0] if isinstance(row, list) and row else row
    if not isinstance(row, dict) or 'red' not in row:
        return [f'no answer row: {text.strip()[:300]}']
    red = row['red'] if isinstance(row['red'], list) else json.loads(row['red'])
    rep = row['reported'] if isinstance(row['reported'], dict) else json.loads(row['reported'])
    want, bad = red_expected(name, state), []
    if (row['read'], row['database'], rep['transaction_read_only'], int(row['terms_read'])) != (name, STATES[state][3], 'on', len(terms_of_read(name))):
        bad.append(f"read {row['read']}, database {row['database']}, read-only {rep['transaction_read_only']}, {row['terms_read']} terms: expected {name}, {STATES[state][3]}, on, {len(terms_of_read(name))}")
    return bad + [f'red, not expected: {k}' for k in red if k not in want] + [f'expected red, but holds: {k}' for k in want if k not in red]


# ------------------------------------------------------------------------------------------------ selftest
def selftest(green_ok=False):
    if WAITS:
        print('selftest: waits like check')
        return 1 if green_ok else 0
    flip = lambda path: (lambda p: rd(p)[:900] + b'~' + rd(p)[901:] if p == path else rd(p))
    lst = rt(LIST_PATH)
    base, blk, _ = split_list(lst)
    cases = [('list: as it is', lambda: list_problems(lst), ''),
             ('list: a rollback listed', lambda: list_problems(lst + line('999', 'apply', ROLLBACK[MOVE]) + '\n'), 'must never be listed'),
             ('list: one of the seven reads missing', lambda: list_problems(re.sub(r'(?m)^\d+\|read\|' + re.escape(SURVEY['check-c06']) + r'\|.*\n', '', lst)), 'differ from'),
             ('list: a guarded rollback listed', lambda: list_problems(lst + line('999', 'apply', GUARDED[TRIM]) + '\n'), 'must never be listed'),
             ('list: a kit post-check that does not raise listed', lambda: list_problems(lst + line('999', 'read', KITPOST[TRIM]) + '\n'), 'must never be listed'),
             ('list: the withdrawn check named', lambda: list_problems(lst.replace(PIN[PER[NOTE]], next(iter(WITHDRAWN)))), 'withdrawn'),
             ('list: an earlier entry changed', lambda: list_problems(base.replace('100|', '1OO|', 1) + blk), 'are not the pinned ones'),
             ('list: the block missing', lambda: list_problems(base), 'no block'),
             ('list: two entries swapped', lambda: list_problems(base + '\n'.join((lambda r: r[:3] + [r[4], r[3]] + r[5:])(blk.split('\n')))), 'differ from'),
             ('pins: as written', pin_problems, ''), ('limit line: as written', limit_problems, ''),
             ('limit line: gone', lambda: limit_problems(lambda p: rt(p).replace(LIMIT_LINE + '\n', '')), 'not one line'),
             ('limit line: twice', lambda: limit_problems(lambda p: rt(p).replace(LIMIT_LINE, LIMIT_LINE + '\n' + LIMIT_LINE)), 'not one line')]
    cases += [(f'one byte changed: {p}', (lambda q: lambda: pin_problems(flip(q)))(p), 'is not the pinned') for p in PIN]
    cases += [(f'one byte changed: {KIT_APPLY[v]}', (lambda q: lambda: pin_problems(flip(q)))(KIT_APPLY[v]), 'is not the file applied') for v in VERSIONS]
    for p in [PREREAD, *CHECK.values(), POSTREAD, *RB_PREREAD.values()]:
        t = rt(p)
        cases += [(f'{os.path.basename(p)}: raises, one SELECT', (lambda a, b: lambda: read_problems(a, b))(p, t), ''),
                  (f'{os.path.basename(p)}: made to return a row instead of raising', (lambda a, b: lambda: read_problems(a, b))(p, t.replace(')::integer::text END AS answer', ') END AS answer')), 'does not raise')]
        for k, e in GUARDS[p]:
            row = f'    ({sql_lit(k)}, {e})'
            assert t.count(row) == 1, (p, k)
            cases.append((f'{os.path.basename(p)}: without {k!r}', (lambda a, b, g: lambda: guard_problems(a, b, g))(p, t.replace(row, f'    ({sql_lit(k)}, true)'), GUARDS[p]), 'is not in it'))
    rb = rt(READBACK)
    cases += [('read-back: as written', lambda: readback_problems(rb), ''), ('read-back: a call the tool refuses', lambda: readback_problems(rb.replace('now() AS read_at', 'pg_catalog.pg_backend_pid() AS read_at')), 'refuses')]
    for n in SURVEY:
        t = rt(SURVEY[n])
        first = terms_of_read(n)[0]
        cases += [(f'survey {n}: as written', (lambda a, b: lambda: survey_problems(a, b))(n, t), ''),
                  (f'survey {n}: not read-only', (lambda a, b: lambda: survey_problems(a, b))(n, t.replace('SET TRANSACTION READ ONLY;\n', '')), 'does not start read-only'),
                  (f'survey {n}: a COMMIT at its end', (lambda a, b: lambda: survey_problems(a, b))(n, t + 'COMMIT;\n'), 'holds the word COMMIT'),
                  (f'survey {n}: a term made to hold', (lambda a, b: lambda: survey_problems(a, b))(n, t.replace(f'    ({sql_lit(first[0])}, {first[1]})', f'    ({sql_lit(first[0])}, true)')), 'other terms')]
    for v in GUARDED:
        t = rt(GUARDED[v])
        cases += [(f'guarded rollback {v}: as written', (lambda a, b: lambda: guarded_problems(a, b))(v, t), ''),
                  (f'guarded rollback {v}: a byte of the rollback changed', (lambda a, b: lambda: guarded_problems(a, b))(v, t[:-3] + '~' + t[-2:]), 'byte for byte'),
                  (f'guarded rollback {v}: does not raise', (lambda a, b: lambda: guarded_problems(a, b))(v, t.replace(')::integer::text END AS answer', ') END AS answer', 1)), 'does not raise'),
                  (f'guarded rollback {v}: does not look at later versions', (lambda a, b: lambda: guarded_problems(a, b))(v, t.replace(ledger_terms(v)[0][1], 'true', 1)), 'later version')]
    answer = lambda n, st: json.dumps([{'read': n, 'database': STATES[st][3], 'terms_read': len(terms_of_read(n)), 'red': red_expected(n, st), 'reported': {'transaction_read_only': 'on'}}])
    for st in STATES:
        cases += [(f'judge {st}: {n}, the expected answer', (lambda a, b: lambda: judge_survey(b, a, answer(a, b)))(n, st), '') for n in READS]
    cases += [('judge: an error in place of an answer', lambda: judge_survey('production', 'preread', '{"message": "Failed to run sql query: ERROR:  42703: x"}'), 'no answer row'),
              ('judge: an empty answer', lambda: judge_survey('production', 'preread', '[]'), 'no answer row'),
              ('judge: the answer of the other database', lambda: judge_survey('production', 'preread', answer('preread', 'test-9')), 'database'),
              ('judge: one term more red', lambda: judge_survey('production', 'preread', answer('preread', 'production').replace('"red": []', '"red": ["brokerages with AI app connections off: 0"]')), 'not expected'),
              ('judge: one expected term holds', lambda: judge_survey('test-9', 'check-c09', answer('check-c09', 'test-9').replace(json.dumps(red_expected('check-c09', 'test-9')[0]) + ', ', '')), 'expected red, but holds')]
    swap = lambda n, st: red_expected(n, st) if (n, st) != ('preread', 'test-10') else sorted(red_expected(n, st)[1:] + ['mcp_settings.notice_version is 4'])
    drop = lambda gone: lambda n: [k for k, _ in terms_of_read(n) if not k.startswith(gone)]
    cases += [('pinned names: as written', pinned_problems, ''), ('pinned names: one expected red exchanged for another, as many as before', lambda: pinned_problems(red=swap), 'test-10, preread: the expected red'),
              ('pinned names: the size condition dropped from every read', lambda: pinned_problems(terms=drop('mcp_call_log has at most')), 'check-c09: the terms'),
              ('model: as written', model_problems, ''), ('model: a term it does not know', lambda: model_problems(lambda n: [*terms_of_read(n), ('something new', 'true')]), "does not know the term 'something new'"),
              ('size condition: as written', log_size_problems, '')]
    cases += [(f'size condition: not in {os.path.basename(p)}', (lambda q: lambda: log_size_problems(lambda x: rt(x).replace(LOG_TERM, 'true') if x == q else rt(x)))(p), 'does not refuse above 1010') for p in (PREREAD, *CHECK.values())]
    cases += [(f'size condition: another limit in {os.path.basename(CHECK[NOTE])}', lambda: log_size_problems(lambda x: rt(x).replace('<= 1010)', '<= 10100)')), 'does not refuse above 1010')]
    # the EXECUTE terms as they were until 2026-12-26: the effective right
    was = [(f'{s} execute {r}: {w}', f"has_function_privilege('{r.lower()}', pg_catalog.to_regprocedure('{s}'), 'EXECUTE') = {w}") for _, s, _ in replaced() for r in ROLES for w in [final_rights()[s, r]]]
    seven = [f'{s} execute mcp_reader: false' for _, s, _ in replaced() if final_rights()[s, 'authenticated'] == 'true']
    own, exact = execute_terms(), lambda got, want: [] if got == want else [f'{len(got)} red: {got}']
    cases += [('memberships: from the migrations', lambda: exact(sorted((r, sorted(p)) for r, p in members().items()),
                                                                [('anon', ['PUBLIC']), ('authenticated', ['PUBLIC']), ('mcp_reader', ['PUBLIC', 'authenticated']), ('service_role', ['PUBLIC'])]), ''),
              ('effective rights: every read as written', effective_all, ''),
              ('effective rights: the terms as they were name exactly the seven', lambda: exact([b.split("'")[1] for b in effective_problems('old', was)], seven) + exact(len(seven), 7), ''),
              ('effective rights: the terms as they were are refused', lambda: effective_problems('old', was), 'mcp_reader is a member of authenticated'),
              ('access list, model: as pinned', lambda: access_model(own), ''),
              ('access list, model: the terms as they were are red in the seven measured on the hosted test database', lambda: exact(access_model(was), seven), '')]
    for _, f, _ in replaced():
        for r in ROLES:
            k, has = execute_term(f, r, final_rights()[f, r])[0], final_rights()[f, r] == 'true'
            cases.append((f"access list, model: {f}: {'no entry' if has else 'an entry'} for {r}", (lambda q, h, n: lambda: exact(access_model(own, **{'less' if h else 'more': [q]}), [n]))((f, r), has, k), ''))
    cases += [('access list, model: a function is gone', lambda: exact(access_model(own, gone=[replaced()[0][1]]), [k for k, _ in own[:5]]), '')]
    fin = rt(FIN[DISC])
    for old, new in (("('mcp_settings.notice_version', '4')", "('mcp_settings.notice_version', '6')"), ("'skips row security false, ", "'skips row security true, ")):
        t2 = fin.replace(old, new)
        assert t2 != fin, old
        diff = [b for a, b in zip(preread_text().split('\n'), preread_text(t2).split('\n')) if a != b]
        cases.append((f'the final wants {new[:50]}: the pre-read follows', lambda d=diff: [] if len(d) == 1 else [f'{len(d)} lines moved'], ''))
        cases.append((f'the final wants {new[:50]}: the generator stops', lambda x=t2: pin_problems(lambda p: x.encode() if p == FIN[DISC] else rd(p)), 'is not the pinned'))
    wrong = 0
    for i, (name, f, need) in enumerate(cases):
        if green_ok and i == 1:
            need = ''                 # negative control: a refused case declared acceptable must make the selftest fail
        got = f()
        good = not got if not need else any(need in g for g in got)
        wrong += not good
        print('ok   ' if good else 'WRONG', name, '->', 'refused: ' + ' | '.join(got)[:160] if got else 'accepted')
    print(f'selftest: {"OK" if not wrong else f"{wrong} WRONG"} ({len(cases)} cases)')
    return 1 if wrong else 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd in ('write', 'write-list'):
        return write(cmd == 'write-list')
    if cmd == 'check':
        return check()
    if cmd == 'selftest':
        return selftest(green_ok=len(argv) > 2 and argv[2] == '--control-green-ok')
    if cmd == 'judge-survey' and len(argv) == 5 and argv[2] in STATES and argv[3] in READS and not WAITS:
        with open(argv[4], encoding='utf-8') as fh:
            bad = judge_survey(argv[2], argv[3], fh.read())
        print('\n'.join(bad) if bad else f'{argv[3]} on {argv[2]}: OK, {len(red_expected(argv[3], argv[2]))} terms red as expected')
        return 1 if bad else 0
    if cmd == 'judge-lines' and len(argv) == 3 and argv[2] in STATES and not WAITS:
        print('\n'.join(judge_lines(argv[2])))
        return 0
    if cmd in ('section', 'table') and not WAITS:
        print({'section': lambda: readme_section(split_list(rt(LIST_PATH))[0]), 'table': table}[cmd](), end='\n')
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
