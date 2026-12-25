#!/usr/bin/env python3
"""BACKLOG-4276 production release list, migrations 20261229100000 and 20261229110000 (sitting 3). No database access.

Writes and checks:
  preread-4276s3.sql           read, raises: what both migrations need, the seven ledger rows of BACKLOG-4275 and BACKLOG-4292, the
                               grants, and the settings the last cumulative post-check pins (cut from that file).
  postcheck-q30-4276s3.sql     read, raises: 20261229100000's own post-check terms, cut from the migration, plus the ledger.
  postread-4276s3.sql          read, raises: ledger end and row count, one transaction per migration.
  rollback-preread-4276s3-q27.sql, rollback-preread-4276s3-q30.sql   never listed: the read before each rollback.
  marker-read-4276s3.sql       never listed: the lost-answer read.
  harness-4276s3-card-rehearsal.sql   never listed: one rolled-back call for the hosted test database (harness_4276s3card.py).
  ../backlog-4276-q30/DRAFT-ROLLBACK-LIST-20261229100000.txt, ../backlog-4276/DRAFT-ROLLBACK-LIST-20261229110000.txt
                               one draft rollback list per stop point (never armed).
  README.md, RELEASE-LIST.txt  the section and the entries, only by write-list and only once FIRST and BASE_MD5 are set.
Until FIRST and BASE_MD5 are set the entries are named S3-1 to S3-7 and nothing of this card may be in RELEASE-LIST.txt. The
SQL files name entries as S3-n, so their bytes do not move when the numbers are set.
The applies, rollbacks and post-checks are other generators' files, pinned here by md5.

Usage: gen_4276s3.py [write | write-list | check | section | selftest [--control-green-ok] | judge <saved answer>]
"""
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_4276 as g76                                                                                  # noqa: E402

REPO, REL, PROD, rd, rt, md5, sql_lit = g76.REPO, g76.REL, g76.PROD, g76.rd, g76.rt, g76.md5, g76.sql_lit
LIST_PATH, README_PATH = g76.LIST_PATH, g76.README_PATH
# ---- set when this card goes behind the BACKLOG-4292 card
FIRST = 477                                        # the entry after the last one of that card
BASE_MD5 = '9b7a67537c86d35f98e3c32bdc201e49'                                    # md5 of RELEASE-LIST.txt through the entry before FIRST
ROWS_BEFORE = 382                                  # ledger rows once 20261222130000 is applied
# ----
JOINED = FIRST is not None and BASE_MD5 is not None
K30, K27 = 'supabase/tests/backlog-4276-q30', 'supabase/tests/backlog-4276'
V30, V27 = VERSIONS = ('20261229100000', '20261229110000')
PREV = '20261222130000'
NEEDED = ['20261221100000', '20261221110000', '20261221115000', '20261222100000', '20261222110000', '20261222120000', '20261222130000']
PREREAD, CHECK30, POSTREAD = f'{REL}/preread-4276s3.sql', f'{REL}/postcheck-q30-4276s3.sql', f'{REL}/postread-4276s3.sql'
RB_PREREAD = {V27: f'{REL}/rollback-preread-4276s3-q27.sql', V30: f'{REL}/rollback-preread-4276s3-q30.sql'}
MARKER_READ, REHEARSAL = f'{REL}/marker-read-4276s3.sql', f'{REL}/harness-4276s3-card-rehearsal.sql'
APPLY = {V30: f'{K30}/apply-{V30}.sql', V27: f'{K27}/apply-{V27}.sql'}
ROLLBACK = {V30: f'{K30}/rollback-{V30}.sql', V27: f'{K27}/rollback-{V27}.sql'}
DRAFT = {V30: f'{K30}/DRAFT-ROLLBACK-LIST-{V30}.txt', V27: f'{K27}/DRAFT-ROLLBACK-LIST-{V27}.txt'}
KIT27, FINAL = f'{PROD}/postcheck-{V27}.sql', f'{PROD}/postcheck-final-4276t6.sql'
MARKER = {V30: ('pre4276', 'q30'), V27: ('pre4276', 't6')}
# the bytes applied on the hosted test database (tracker rows 1658024b, 399f8314, f54681a1, d45cf1c4), and the reads taken as they are
PIN = {g76.mig_path(V30): '6c2c8c082d581f3f38e26198a564ac03', g76.mig_path(V27): 'b9fa105ba63b4e3c5ebdcc651a06cc62',
       APPLY[V30]: '4396d3dee24b64e0c26aad5e3dfefded', APPLY[V27]: 'ecfd61c361211ae70bd1cb1423c7c86b',
       ROLLBACK[V30]: '9ba4dd33acde1ad211427c056cfed063', ROLLBACK[V27]: '988a3f5d4fec70c2e45336bc51df098f',
       KIT27: 'fb56995329f6de55601a9981ba7a1fa8', FINAL: 'a18cf43f75637f9196875ba089fa2339'}
REHEARSAL_RUN_MD5 = 'a6168fdc18a80de6053ec97f8bb22acc'   # the bytes sent on the hosted test database (tracker row 2e02bf95)
APPLY_STOP_S = 10                                  # stop when an apply took longer than this, even when it answers ok
LOGS = '~/Library/Logs/keepr-prod-apply/release-4272'
ARM = '~/Library/Application Support/keepr-prod-apply/arm.json'
ENTRIES = [('read', PREREAD, 'pre-read: raises unless the database is in the state the two migrations need'),
           ('apply', APPLY[V30], f'migration {V30} unchanged and its ledger row (marker `pre4276q30`)'),
           ('read', CHECK30, f'post-check of {V30}; raises'),
           ('apply', APPLY[V27], f'migration {V27} unchanged and its ledger row (marker `pre4276t6`)'),
           ('read', KIT27, f'post-check of {V27}; raises'),
           ('read', POSTREAD, 'post-read: ledger, one transaction per migration; raises'),
           ('read', FINAL, f'cumulative post-check, state through {V27}; raises')]
IDX = {p: i for i, (_, p, _) in enumerate(ENTRIES)}
MADE = [PREREAD, CHECK30, POSTREAD]
NEVER = [*RB_PREREAD.values(), MARKER_READ, REHEARSAL, *ROLLBACK.values(), *DRAFT.values(), f'{K30}/postcheck-{V30}.sql']
BEGIN_LINE = f'<!-- gen_4276s3 begin: generated by {REL}/gen_4276s3.py; do not hand-edit -->'
END_LINE = '<!-- gen_4276s3 end -->'
LEDGER = 'supabase_migrations.schema_migrations'
ROWS_SIG = 'public.broker_report_submissions_rows_multi(uuid,uuid,text[],uuid[],timestamptz,timestamptz,text,integer,integer)'
GETTER = 'public.get_org_ai_team_tools(uuid)'
WITNESS = {V30: ROWS_SIG, V27: GETTER}


def seq(i):
    return f'{FIRST + i:03d}' if JOINED else f'S3-{i + 1}'


at = lambda p: seq(IDX[p])


# ------------------------------------------------------------------------------------------------ cut from the migrations
def block(text, tag):
    a, b = text.index(f'DO ${tag}$\n'), text.index(f'\n${tag}$;\n')
    assert text.count(f'DO ${tag}$\n') == 1 and b > a, tag
    return text[a:b]


def value_terms(blk):
    """[(name, expression)] of a block's VALUES (name, truth) rows, byte for byte; one row per line"""
    a = blk.index('FROM (VALUES\n') + len('FROM (VALUES\n')
    rows = blk[a:blk.index('\n  ) c(k, ok)\n', a)].split('\n')
    out = []
    for i, r in enumerate(rows):
        r = r[:-1] if i < len(rows) - 1 and r.endswith(',') else r
        m = re.fullmatch(r"    \('([^']+)', (.+)\)", r)
        assert m, r[:120]
        out.append((m.group(1), m.group(2)))
    return out


ACL_AS_BEFORE = 'rows owner language result arguments acl as before'


def q30_terms(when, fr=rt):
    """20261229100000's own terms: 'pre' (the old body), 'post' (the new body), 'rb' (its rollback's pre-check). The term that
    compares with a value the apply call kept for itself cannot be asked later; the reads report the grants instead"""
    path, tag = {'pre': (g76.mig_path(V30), 'pre4276q30'), 'post': (g76.mig_path(V30), 'post4276q30'), 'rb': (ROLLBACK[V30], 'pre4276q30rb')}[when]
    t = value_terms(block(fr(path), tag))
    left = [x for x in t if x[0] != ACL_AS_BEFORE]
    assert len(t) - len(left) == (when == 'post') and all('current_setting' not in e for _, e in left), when
    assert [k for k, _ in left] == ['rows body', 'rows owner mode config', 'rows language plpgsql', 'rows execute public', 'rows execute anon', 'rows execute authenticated'], when
    return left


def q27_pins():
    """[(signature, body md5)] of 20261229110000's pre-check"""
    p = re.findall(r"^      \('(public\.[^']+)', '([0-9a-f]{32})'\)", block(rt(g76.mig_path(V27)), 'pre4276t6'), re.M)
    assert len(p) == 4 and p[0][0] == GETTER, p
    return p


def q27_terms():
    """20261229110000's post-check terms that hold before it too: the getter's mode and grants, the settings tables' grants"""
    t = value_terms(block(rt(g76.mig_path(V27)), 'post4276t6'))
    left = [x for x in t if x[0] not in ('getter body', 'setter unchanged')]
    assert len(t) == 8 and len(left) == 6, [k for k, _ in t]
    return left


def rb27_pins():
    m = re.findall(r"^  IF v IS DISTINCT FROM '([0-9a-f]{32})' THEN$", block(rt(ROLLBACK[V27]), 'pre4276t6rb'), re.M)
    assert len(m) == 1, m
    return [(GETTER, m[0]), *[p for p in q27_pins() if 'set_org_ai_team_tools' in p[0]]]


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
    expr = re.sub(r'\s*\n\s*', ' ', final[a:final.index(JOB_TAIL, a)].strip())      # one line; no quoted text of it holds a line break
    assert expr.count('j.name') == 1, expr
    jobs = values_of(final, 'job', 'name, want')
    assert len(jobs) == 4, jobs
    return out + [(f'cron job {n}: {w}', f"{expr.replace('j.name', sql_lit(n))} IS NOT DISTINCT FROM {sql_lit(w)}") for n, w in jobs]


# ------------------------------------------------------------------------------------------------ terms
LEDGER_MAX = f"(SELECT max(m.version) FROM {LEDGER} m)"
LEDGER_ROWS = f"(SELECT count(*) FROM {LEDGER} m)"
ledger_terms = lambda end, n: [(f'ledger ends at {end}', f"{LEDGER_MAX} IS NOT DISTINCT FROM '{end}'"), (f'ledger has {n} rows', f"{LEDGER_ROWS} = {n}")]
same_tx = lambda v: (f'one transaction wrote the ledger row of {v} and {g76.fname(WITNESS[v])}',
                     f"(SELECT m.xmin FROM {LEDGER} m WHERE m.version = '{v}') = (SELECT p.xmin FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{WITNESS[v]}'))")
can_select = lambda r: (f'{r} can select from transaction_submissions', f"has_table_privilege('{r}', 'public.transaction_submissions', 'SELECT')")
READER_EXEC = ('rows execute mcp_reader', f"has_function_privilege('mcp_reader', pg_catalog.to_regprocedure('{ROWS_SIG}'), 'EXECUTE')")


def deps():
    """the ledger rows the two migrations' own pre-checks require"""
    out = []
    for v, tag in ((V30, 'pre4276q30'), (V27, 'pre4276t6')):
        d = re.findall(r"IF NOT EXISTS \(SELECT 1 FROM supabase_migrations\.schema_migrations m WHERE m\.version = '(\d{14})'\)", block(rt(g76.mig_path(v)), tag))
        assert len(d) == 1, (v, d)
        out += d
    return sorted(out)


def pre_terms(final=None):
    return (ledger_terms(PREV, ROWS_BEFORE) + [(f'ledger row {v}', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{v}')") for v in deps() + NEEDED]
            + q30_terms('pre') + q27_terms() + [can_select('authenticated'), can_select('mcp_reader'), READER_EXEC] + live_terms(final))


def check30_terms(fr=rt):
    return ledger_terms(V30, ROWS_BEFORE + 1) + [same_tx(V30)] + q30_terms('post', fr) + [READER_EXEC]


def post_terms():
    return ledger_terms(V27, ROWS_BEFORE + 2) + [same_tx(v) for v in VERSIONS]


def rb_terms(v):
    return [(f'ledger ends at {v}', f"{LEDGER_MAX} IS NOT DISTINCT FROM '{v}'")] + q30_terms('rb')


# ------------------------------------------------------------------------------------------------ the reads
def report():
    """reported values: counts, grants and settings, never an id or a name of a person or an organization"""
    acl = lambda sig: f"(SELECT to_jsonb(array_agg(a::text ORDER BY a::text COLLATE \"C\")) FROM pg_catalog.pg_proc p, unnest(p.proacl) a WHERE p.oid = pg_catalog.to_regprocedure('{sig}'))"
    fact = lambda f: f"(SELECT pg_catalog.md5({f}(p.oid)) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{ROWS_SIG}'))"
    plan = "FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id WHERE fd.key = 'ai_team_tools'"
    rows = [('ledger_max', LEDGER_MAX), ('ledger_rows', LEDGER_ROWS),
            ('ledger_tail', f"(SELECT jsonb_agg(m.version ORDER BY m.version) FROM {LEDGER} m WHERE m.version >= '20261220200000')"),
            ('rows_grants', acl(ROWS_SIG)), ('rows_result_md5', fact('pg_catalog.pg_get_function_result')), ('rows_arguments_md5', fact('pg_catalog.pg_get_function_arguments')),
            ('getter_grants', acl(GETTER)),
            ('submissions', '(SELECT count(*) FROM public.transaction_submissions)'),
            ('largest_brokerage_submissions', '(SELECT max(k.n) FROM (SELECT count(*) AS n FROM public.transaction_submissions t GROUP BY t.organization_id) k)'),
            ('team_tools_plan_rows', f'(SELECT count(*) {plan})'), ('team_tools_plan_rows_enabled', f'(SELECT count(*) {plan} AND pf.enabled)'),
            ('team_tools_switches', '(SELECT count(*) FROM public.org_ai_settings)'), ('team_tools_switches_on', '(SELECT count(*) FROM public.org_ai_settings s WHERE s.team_tools_enabled)'),
            ('waiting_locks', '(SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted)'),
            ('idle_in_transaction', "(SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.state LIKE 'idle in transaction%')"),
            ('oldest_transaction_seconds', "(SELECT round(extract(epoch FROM max(pg_catalog.now() - a.xact_start))::numeric, 1) FROM pg_catalog.pg_stat_activity a WHERE a.pid <> pg_catalog.pg_backend_pid())"),
            ('server_version', "pg_catalog.current_setting('server_version')"),
            ('statement_timeout', "pg_catalog.current_setting('statement_timeout')"), ('now', 'pg_catalog.now()')]
    return ',\n'.join(f"    '{k}', {e}" for k, e in rows)


def raising_read(path, head, label, pin_rows, terms):
    term_rows = ',\n'.join(f"    ({sql_lit(k)}, {e})" for k, e in terms)
    pin_cte, pin_bad, pin_col = '', '', ''
    if pin_rows:
        got = "(SELECT pg_catalog.md5(q.prosrc) FROM pg_catalog.pg_proc q WHERE q.oid = pg_catalog.to_regprocedure(p.sig))"
        pin_cte = 'pin(sig, want) AS (VALUES\n' + ',\n'.join(f"    ({sql_lit(s)}, {sql_lit(w)})" for s, w in pin_rows) + '),\n'
        pin_bad = (f"  SELECT 'body ' || p.sig || ' is ' || coalesce({got}, 'missing') || ', expected ' || p.want\n    FROM pin p\n"
                   f"   WHERE {got} IS DISTINCT FROM p.want\n  UNION ALL\n")
        pin_col = '       (SELECT count(*) FROM pin) AS pins_read,\n'
    return (f"-- {os.path.basename(path)}  (generated by {REL}/gen_4276s3.py; do not hand-edit)\n{head}"
            "-- Raises (the sender records refused and deletes the arm) when a term does not hold, with every reported value in the text:\n"
            f"--   ERROR 22P02 invalid input syntax for type integer: \"{label} REFUSED: <term> | ... || VALUES: {{...}}\"\n"
            "-- Prints counts, grants and settings only, never an id. One SELECT, one row. Writes nothing.\n"
            f"WITH\n{pin_cte}term(k, ok) AS (VALUES\n{term_rows}),\n"
            f"bad(d) AS (\n{pin_bad}  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n"
            f"rep(v) AS (SELECT jsonb_build_object(\n{report()}))\n"
            "SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n"
            f"            ELSE ('{label} REFUSED: ' || (SELECT string_agg(b.d, ' | ' ORDER BY b.d) FROM bad b) || ' || VALUES: ' || (SELECT r.v::text FROM rep r))::integer::text END AS answer,\n"
            + pin_col + "       (SELECT count(*) FROM term) AS terms_read, (SELECT r.v FROM rep r) AS reported;\n")


def preread_text(final=None):
    return raising_read(PREREAD,
                        f"-- BACKLOG-4276; entry S3-1 of the card (README.md): read before apply-{V30}.sql; read-only.\n"
                        f"-- Guards: the ledger ends at {PREV} with {ROWS_BEFORE} rows and holds each version of BACKLOG-4275 and BACKLOG-4292; the function\n"
                        "-- bodies both pre-checks pin; the grants; and the settings postcheck-final-4276t6.sql pins (S3-7), with that file's values.\n"
                        "-- It says nothing about BACKLOG-4292's objects beyond their ledger rows.\n",
                        'PREREAD 4276S3', q27_pins(), pre_terms(final))


def check30_text():
    return raising_read(CHECK30,
                        f"-- BACKLOG-4276; entry S3-3 of the card (README.md): read after apply-{V30}.sql; read-only.\n"
                        f"-- Guards: the terms of {V30}'s own post-check, cut from the migration; the ledger; one transaction wrote both.\n"
                        f"-- Compare rows_grants, rows_result_md5 and rows_arguments_md5 with the pre-read's: they must be equal.\n",
                        'POSTCHECK Q30', [], check30_terms())


def postread_text():
    return raising_read(POSTREAD,
                        f"-- BACKLOG-4276; entry S3-6 of the card (README.md): read after apply-{V27}.sql and its post-check; read-only.\n"
                        f"-- Guards: the ledger ends at {V27} with {ROWS_BEFORE + 2} rows; each migration's ledger row and its function carry the\n"
                        "-- same transaction id.\n",
                        'POSTREAD 4276S3', [], post_terms())


def rb_preread_text(v):
    return raising_read(RB_PREREAD[v],
                        f"-- BACKLOG-4276; NOT an entry of RELEASE-LIST.txt; read-only. Read before rollback-{v}.sql in the draft rollback lists.\n"
                        f"-- Guards: {v} is the newest migration; the bodies the rollbacks from there down to {V30} need.\n",
                        f"ROLLBACK PREREAD {'Q27' if v == V27 else 'Q30'}", rb27_pins() if v == V27 else [], rb_terms(v))


def marker_read_text():
    rows = ''.join(f"    ('apply {v}', '{MARKER[v][0]}' || '{MARKER[v][1]}', '{v}'),\n" for v in VERSIONS)
    rows += ',\n'.join(f"    ('rollback {v}', '-- rollback-' || '{v}.sql (generated', '{v}')" for v in VERSIONS)
    return (f"-- marker-read-4276s3.sql  (generated by {REL}/gen_4276s3.py; do not hand-edit)\n"
            "-- BACKLOG-4276; NOT a list entry; read-only. Sent outside the sender, each time fresh, after an apply or a rollback with no\n"
            "-- known result. running: other backends, not idle, whose query text holds the line-1 text of that file. The patterns are built\n"
            "-- by concatenation so this query does not match itself. ledger_row: whether that version is in the ledger. How to judge: README.md.\n"
            "-- One SELECT. Writes nothing.\n"
            f"SELECT m.entry, count(a.pid) AS running,\n       EXISTS (SELECT 1 FROM {LEDGER} s WHERE s.version = m.version) AS ledger_row,\n"
            f"       (SELECT max(x.version) FROM {LEDGER} x) AS ledger_max, pg_catalog.clock_timestamp() AS read_at\n"
            f"  FROM (VALUES\n{rows}) m(entry, marker, version)\n"
            "  LEFT JOIN pg_stat_activity a\n"
            "    ON a.pid <> pg_backend_pid() AND a.state IS DISTINCT FROM 'idle' AND strpos(a.query, m.marker) > 0\n"
            " GROUP BY m.entry, m.marker, m.version\n ORDER BY m.version, m.entry;\n")


def sql_files():
    import harness_4276s3card as H
    H.bind(sys.modules[__name__])
    out = {PREREAD: preread_text(), CHECK30: check30_text(), POSTREAD: postread_text(), MARKER_READ: marker_read_text(), **{RB_PREREAD[v]: rb_preread_text(v) for v in VERSIONS}}
    out[REHEARSAL] = H.text(out)
    return out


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
    return (f"# Entries {seq(0)}-{seq(len(ENTRIES) - 1)} (BACKLOG-4276 {V30}, {V27}): sitting 3, on a new arm. See README.md in this folder.\n"
            f"# Made by {REL}/gen_4276s3.py write-list; the entries before are pinned by md5; its check recomputes md5 and bytes.\n"
            + ''.join(line(seq(i), k, p, fb) + '\n' for i, (k, p, _) in enumerate(ENTRIES)))


def draft_rows(v):
    down = [x for x in (V27, V30) if x <= v]
    return [r for x in down for r in (('read', RB_PREREAD[x]), ('apply', ROLLBACK[x]))] + [('read', PREREAD)]


def draft_text(v, base, fb=rd):
    n = IDX[APPLY[v]] + 1
    kept = block_text(fb).split('\n')[:2 + n]
    rows = [line(seq(n + i), k, p, fb) for i, (k, p) in enumerate(draft_rows(v))]
    shape = "Entries before this card are RELEASE-LIST.txt's, unchanged" if JOINED else 'The entries before this card and the numbers are filled in when the card is numbered; the sender refuses this file as it is'
    return (f"# {os.path.basename(DRAFT[v])} (generated by {REL}/gen_4276s3.py; do not hand-edit). DRAFT: NOT a release list, never armed,\n"
            "# never referenced by RELEASE-LIST.txt. Used only on the coordinator's go, when the newest applied migration is\n"
            f"# {v}: then it is copied over RELEASE-LIST.txt on a branch, committed, and armed from that commit.\n"
            f"# {shape}.\n"
            f"# From {seq(n)} each rollback after its read, newest first; the last is the pre-read of entry {seq(0)} again.\n"
            + (base if JOINED else '') + '\n'.join(kept) + '\n' + '\n'.join(rows) + '\n')


# ------------------------------------------------------------------------------------------------ README section
def readme_section(base, fb=rd):
    rows = '\n'.join(f'| {seq(i)} | {k} | `{p}` | `{md5(fb(p))}` | {r} |' for i, (k, p, r) in enumerate(ENTRIES))
    a30, a27, pre, chk, kit, post, fin = (at(p) for p in (APPLY[V30], APPLY[V27], PREREAD, CHECK30, KIT27, POSTREAD, FINAL))
    of_list = f"`RELEASE-LIST.txt` through entry {seq(len(ENTRIES) - 1)} has md5\n`{md5(base + block_text(fb))}`." if JOINED else 'The entries are not in `RELEASE-LIST.txt` yet.'
    live = '\n'.join(f'  - {k}' for k, _ in live_terms())
    return f"""{BEGIN_LINE}
## Entries {seq(0)}-{seq(len(ENTRIES) - 1)}: BACKLOG-4276, migrations {V30} and {V27}

Sitting 3, on a new arm. Production starts at ledger {PREV}, {ROWS_BEFORE} rows. {of_list}

| entry | kind | file | md5 | role |
|---|---|---|---|---|
{rows}

### Preconditions

- **P1.** BACKLOG-4275 and BACKLOG-4292 are applied and every entry before {pre} is done.
- **P2.** Armed from a pushed commit; the before-note states its SHA and the list md5.
- **P3.** Both apply files are byte for byte the ones applied on the hosted test database.
- **P4.** A quiet window, outside minutes 20 to 26 of the hour (the erase job runs at :23).

PostgreSQL: production answered 17.6 on 2026-12-25, the hosted test database 17.11: the same major version.

No portal or desktop deploy has to go first. The settings card for IT admins appears with the portal that has it.

### Locks

Each apply replaces one function: its catalogue row only, no table. Callers do not wait. `lock_timeout` is 3 s. **Expected on
production: about 1 s each.**

`elapsed_ms` of a send is in `{LOGS}/<entry>.<attempt>.result`. Read it after {a30} and after {a27}.

### What each read guards

- **{pre}** guards the ledger end, the row count and each version of BACKLOG-4275 and BACKLOG-4292 by name; the five function
  bodies the two migrations replace or use; the grants on both functions, on the two settings tables and on
  `transaction_submissions`; and the settings that {fin} pins, with that file's values:
{live}
- **{chk}** guards what {V30} checks inside its own transaction, the ledger, and that one transaction wrote both.
  The kit's own `postcheck-{V30}.sql` returns true or false and does not raise, so it is not listed.
- **{post}** guards the ledger end and row count (+2) and that one transaction wrote each ledger row and that migration's function.
- **{fin}** covers every migration through {V27} except two groups: it holds nothing on the function of {V30}
  ({chk} does) and nothing on BACKLOG-4292.
- **No read of this card covers BACKLOG-4292's objects.** {pre} requires their four ledger rows; their checks are the entries of
  the BACKLOG-4292 section above.
- Reported only: submissions in all and of the largest brokerage, the plan rows and switches of the team tools, the grants, locks.
  The operator compares `rows_grants`, `rows_result_md5` and `rows_arguments_md5` of {chk} with those of {pre}: they must be equal.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| {pre} | 22P02 `PREREAD 4276S3 REFUSED: ...`; or any other error | nothing was applied; report the terms and values |
| {a30}, {a27} | P0001 `MIGRATION <version> REFUSED, nothing changed: ...` or `POST-CHECK <version> FAILED: ...`; or any other SQLSTATE | rolled back, that migration is not applied; report |
| {a30}, {a27} | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| {a30}, {a27} | result unknown | the lost-answer procedure below |
| {a30}, {a27} | **ok, but `elapsed_ms` in its result file is above {APPLY_STOP_S * 1000}** | send nothing further, even on ok; delete `{ARM}`; report the time. The migration is applied: no rollback without a go |
| {chk} | 22P02 `POSTCHECK Q30 REFUSED: ...`; or any other error | {V27} is not sent; ask the coordinator before any rollback |
| {chk} | **ok, but `rows_grants`, `rows_result_md5` or `rows_arguments_md5` is not the value {pre} answered** | send nothing further, even on ok; delete `{ARM}`; report both answers. {V27} is not sent |
| {kit} | 22P02 `POSTCHECK {V27} FAILED: ...`; or any other error | stop; ask the coordinator before any rollback |
| {post} | 22P02 `POSTREAD 4276S3 REFUSED: ...`; or any other error | stop; report the terms and values |
| {fin} | 22P02 `POSTCHECK final-4276t6 FAILED: ...`; or any other error | stop; report; no rollback |
| {fin} | **ok, but `report_only` holds more than the one line below** | report the lines; no rollback |

- The operator reads every answer before the next `next`. No red is reinterpreted during the sitting.
- On a red the sender deletes the arm itself (not on a first 55P03 or 40P01). On an ok it keeps it until the last
  entry is done: a stop on an ok answer is the operator's, by deleting `{ARM}`.
- The one `report_only` line expected at {fin} is the service_role grants of `submission_checklist_items`
  (`../backlog-4263-prod/README.md`, F-12b).
- A stop between the two applies leaves a working state: the two migrations do not use each other.

### Lost answer on an apply

1. Never re-send it. Do not run `next`; the sender has deleted the arm.
2. `marker-read-4276s3.sql`, read-only, outside the sender, at least one minute after the send. `ledger_row` true: applied.
   `ledger_row` false and `running` 0: not applied. `running` above 0: not finished; read again later. While a rollback runs, the
   apply row of the same version can count it too: read the rollback row first.
3. Report. On the coordinator's go: a new arm, one `state`, then `resolve <entry> applied --read <state answer>` when the ledger row
   is present. `resolve <entry> not-applied` followed by `next` sends the apply again: only on a separate go.

A rollback is sent as an apply too. For it `marker-read-4276s3.sql` reads the other way round: `ledger_row` false and `running` 0
on its row means the rollback **was applied**; `ledger_row` true and `running` 0 means it was not.

### Rollback (not list entries)

Newest first, only on the coordinator's go:

- `{ROLLBACK[V27]}` (md5 `{PIN[ROLLBACK[V27]]}`), read first: `{os.path.basename(RB_PREREAD[V27])}`; stop point after {V27}: `{DRAFT[V27]}`
- `{ROLLBACK[V30]}` (md5 `{PIN[ROLLBACK[V30]]}`), read first: `{os.path.basename(RB_PREREAD[V30])}`; stop point after {V30}: `{DRAFT[V30]}`

Each draft list keeps the entries up to that stop point, then sends each rollback after its read, then the pre-read again. It is
copied over `RELEASE-LIST.txt` on a branch, committed and armed from there; it is never armed as it is.

Both refuse, changing nothing, when the body is not this card's or any later version is in the ledger: once a version of the
next sitting is applied, that one goes first.

**These two go back before anything of BACKLOG-4292 or BACKLOG-4275 does.** The SQL does not protect that order downwards: a
rollback of those two items does not look at these versions. After one of BACKLOG-4275, {kit} and {fin} no longer describe the
database; after one of BACKLOG-4292 they do not notice.

### Rehearsal

`harness-4276s3-card-rehearsal.sql` is one rolled-back call for the hosted test database, never production. Its order, its
expected answer and what it cannot show are in its header; `gen_4276s3.py judge <saved answer>` reads the answer.

Result: sent once on 2026-12-25 at commit 2df0dfa70, file md5 `{REHEARSAL_RUN_MD5}`, judged `rehearsal: OK`; 1,039.1 ms in
all, locks held at most 954.9 ms; {fin}'s file ran at its own state for the first time and was ok (pm_comments row 2e02bf95,
accepted in row d2505b80). The file here is the one that was sent: the check refuses when it moves. {pre}'s file was sent
alone just before and refused there on the four terms expected of a database that is past this card.
{END_LINE}
"""


def readme_merge(text, section):
    a, b = text.find(BEGIN_LINE), text.find(END_LINE)
    return text.rstrip('\n') + '\n\n' + section if a < 0 else text[:a] + section + text[b + len(END_LINE) + 1:]


# ------------------------------------------------------------------------------------------------ checks
def pin_problems(fb=rd):
    bad = [f'{p}: md5 {md5(fb(p))} is not the pinned {want}' for p, want in PIN.items() if md5(fb(p)) != want]
    for v in VERSIONS:
        b = fb(APPLY[v])
        if fb(g76.mig_path(v)) not in b:
            bad.append(f'{APPLY[v]}: does not hold the migration byte for byte')
        if not b.split(b'\n')[0].endswith(f" marker: {''.join(MARKER[v])}".encode()):
            bad.append(f"{APPLY[v]}: line 1 has no marker {''.join(MARKER[v])}")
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
        bad.append(f'RELEASE-LIST.txt: entries {seq(0)}-{seq(len(ENTRIES) - 1)} differ from what gen_4276s3.py makes')
    return bad


def static_problems():
    bad = []
    for p, t in sql_files().items():
        if not os.path.exists(os.path.join(REPO, p)) or rt(p) != t:
            bad.append(f'{p} differs from what gen_4276s3.py writes')
    base = split_list(rt(LIST_PATH))[0]
    for v in VERSIONS:
        if not os.path.exists(os.path.join(REPO, DRAFT[v])) or rt(DRAFT[v]) != draft_text(v, base):
            bad.append(f'{DRAFT[v]} differs from what gen_4276s3.py writes')
    readme = rt(README_PATH)
    a, b = readme.find(BEGIN_LINE), readme.find(END_LINE)
    if JOINED and (a < 0 or readme[a:b + len(END_LINE) + 1] != readme_section(base)):
        bad.append('README.md: the gen_4276s3 section differs from what gen_4276s3.py makes')
    if not JOINED and a >= 0:
        bad.append('README.md: has a gen_4276s3 section, but FIRST and BASE_MD5 are not set')
    # every body pinned before the card is what the latest earlier migration writes
    for sig, want in [(ROWS_SIG, re.search(r"'([0-9a-f]{32})'$", dict(q30_terms('pre'))['rows body']).group(1)), *q27_pins()]:
        w = g76.writer(g76.fname(sig), V30)
        if w is None or w[1] != [want]:
            bad.append(f'{sig}: pinned {want}, last written {w}')
    # the witness of each version is written by it and by no other migration between BACKLOG-4275 and the end of the card
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase/migrations'))):
        if '20261220200000' <= f[:14] <= V27:
            t = rt(f'supabase/migrations/{f}')
            wrote = [v for v in VERSIONS if re.search(rf'FUNCTION public\.{g76.fname(WITNESS[v])}\(', t)]
            if wrote != [v for v in VERSIONS if v == f[:14]]:
                bad.append(f'{f}: writes the function of {wrote}')
    order = [l[:14] for l in rt(f'{PROD}/apply-order.txt').split('\n') if re.match(r'\d{14} \|', l) and '20261220200000' < l[:14] <= V27]
    if order != NEEDED + list(VERSIONS):
        bad.append(f'apply-order.txt: the versions of the sittings 1 to 3 are {order}')
    t = rt(FINAL)
    if f'-- State after every lane migration through {V27} ' not in t or 'plan_features' in t:
        bad.append(f'{FINAL}: not the state through {V27}, or it reads plan rows')
    if REHEARSAL_RUN_MD5 and md5(rd(REHEARSAL)) != REHEARSAL_RUN_MD5:
        bad.append(f'{REHEARSAL}: not the file that was sent and judged; the README states its result')
    return bad


def check():
    bad = pin_problems()                       # first: the files below are made from the pinned ones
    bad = bad or static_problems() + list_problems(rt(LIST_PATH))
    print('\n'.join(bad) if bad else f'BACKLOG-4276 sitting 3 card: entries {seq(0)} to {seq(len(ENTRIES) - 1)}, the reads, the rehearsal call and the two draft lists match'
          + ('' if JOINED else '; not numbered yet, nothing of it is in RELEASE-LIST.txt'))
    return 1 if bad else 0


def put(rel, text):
    with open(os.path.join(REPO, rel), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    print('wrote', rel, md5(text))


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


# ------------------------------------------------------------------------------------------------ selftest
def to_sqlite(sql):
    """the guard part of a raising read (the CTEs through bad), as SQLite text"""
    guard = sql[sql.index('WITH\n'):sql.index(',\nrep(v) AS (')]
    guard = re.sub(r"ARRAY\[('(?:[^']|'')*')\]", r'\1', guard).replace("string_agg(c.schedule", "group_concat(c.schedule").replace(" ORDER BY c.jobid)", ")")
    parts = re.split(r"('(?:[^']|'')*')", guard)
    for i in range(0, len(parts), 2):
        t = re.sub(r'\b(?:pg_catalog|public|supabase_migrations|cron)\.', '', parts[i])
        parts[i] = re.sub(r'::\w+', '', t)
    return ''.join(parts) + '\nSELECT d FROM bad ORDER BY d'


SCHEMA = {'schema_migrations': 'version, xmin', 'pg_proc': 'oid, prosrc, proowner, prosecdef, provolatile, proconfig, prolang, xmin', 'pg_language': 'oid, lanname',
          'mcp_settings': 'id, notice_version', 'feature_definitions': 'key, default_value', 'job': 'jobid, jobname, schedule, command, username, active, database'}


def run_guard(sql, st):
    db = sqlite3.connect(':memory:')
    for name, n, f in (('md5', 1, lambda x: x), ('to_regprocedure', 1, lambda x: x), ('pg_get_userbyid', 1, lambda x: x), ('current_database', 0, lambda: 'db'),
                       ('has_function_privilege', 3, lambda r, s, p: int((r, s) in st['exec'])),
                       ('has_table_privilege', 3, lambda r, t, p: int(any((r, t, x) in st['tab'] for x in p.split(','))))):
        db.create_function(name, n, f)
    for t, cols in SCHEMA.items():
        db.execute(f'CREATE TABLE {t} ({cols})')
        rows = st.get(t, [])
        if rows:
            db.executemany(f'INSERT INTO {t} VALUES ({",".join("?" * len(rows[0]))})', rows)
    return [r[0] for r in db.execute(to_sqlite(sql))]


def planted():
    """clean model states: before the card, after the first apply, after the second"""
    body = lambda w: re.search(r"'([0-9a-f]{32})'$", dict(q30_terms(w))['rows body']).group(1)
    need = deps() + NEEDED
    ledger = [(f'2025{i:010d}', 10) for i in range(ROWS_BEFORE - len(need))] + [(v, 400) for v in need]
    rows = lambda b, x: (ROWS_SIG, b, 'postgres', 0, 's', 'search_path=public', 1, x)
    getter = lambda b, x: (GETTER, b, 'postgres', 1, 's', 'search_path=""', 1, x)
    pins = dict(q27_pins())
    rest = [(s, w, 'postgres', 1, 'v', 'search_path=""', 1, 300) for s, w in pins.items() if s != GETTER]
    jobs = [(i, n, *w.split(' | ')[:3], 1, 'db') for i, (n, w) in enumerate(values_of(rt(FINAL), 'job', 'name, want'))]
    pre = {'schema_migrations': ledger, 'pg_proc': [rows(body('pre'), 300), getter(pins[GETTER], 300), *rest], 'pg_language': [(1, 'plpgsql'), (2, 'sql')],
           'mcp_settings': [(1, '4')], 'feature_definitions': [('ai_team_tools', 'false'), ('other', 'true')], 'job': jobs,
           'exec': {('authenticated', ROWS_SIG), ('mcp_reader', ROWS_SIG), ('authenticated', GETTER)},
           'tab': {('authenticated', 'public.transaction_submissions', 'SELECT'), ('mcp_reader', 'public.transaction_submissions', 'SELECT')}}
    one = dict(pre, schema_migrations=ledger + [(V30, 500)], pg_proc=[rows(body('post'), 500), getter(pins[GETTER], 300), *rest])
    two = dict(pre, schema_migrations=ledger + [(V30, 500), (V27, 600)], pg_proc=[rows(body('post'), 500), getter(dict(rb27_pins())[GETTER], 600), *rest])
    return pre, one, two


def guard_cases():
    pre, one, two = planted()
    P, C, Q, R27, R30 = rt(PREREAD), rt(CHECK30), rt(POSTREAD), rt(RB_PREREAD[V27]), rt(RB_PREREAD[V30])
    fn = lambda st, sig, i, x: dict(st, pg_proc=[tuple(x if j == i else c for j, c in enumerate(r)) if r[0] == sig else r for r in st['pg_proc']])
    without = lambda st, t, k: dict(st, **{t: [r for r in st[t] if k not in r]})
    grant = lambda st, key, x: dict(st, **{key: st[key] | {x}})
    revoke = lambda st, key, x: dict(st, **{key: st[key] - {x}})
    later = lambda st: dict(st, schema_migrations=st['schema_migrations'][1:] + [('20261230100000', 900)])
    live = [k for k, _ in live_terms()]
    settings = 'settings tables no API privilege'
    # (name, sql, state, the refusals expected, each by its start ([] = accepted))
    cs = [('pre-read: before the card', P, pre, []),
          ('pre-read: one ledger row too few', P, dict(pre, schema_migrations=pre['schema_migrations'][1:]), [f'ledger has {ROWS_BEFORE} rows']),
          ('pre-read: a later version', P, later(pre), [f'ledger ends at {PREV}']),
          ('pre-read: the approval page moved', P, dict(pre, mcp_settings=[(1, '5')]), [live[0]]), ('pre-read: no settings row', P, dict(pre, mcp_settings=[]), [live[0]]),
          ('pre-read: the feature default moved', P, dict(pre, feature_definitions=[('ai_team_tools', 'true')]), [live[1]]),
          ('pre-read: the feature gone', P, dict(pre, feature_definitions=[]), [live[1]]),
          ('pre-read: authenticated cannot select', P, revoke(pre, 'tab', ('authenticated', 'public.transaction_submissions', 'SELECT')), [can_select('authenticated')[0]]),
          ('pre-read: the reader cannot select', P, revoke(pre, 'tab', ('mcp_reader', 'public.transaction_submissions', 'SELECT')), [can_select('mcp_reader')[0]])]
    cs += [(f'pre-read: ledger row {v} missing', P, dict(pre, schema_migrations=[(f'20240101{v[8:]}', 1) if r[0] == v else r for r in pre['schema_migrations']]),
            [f'ledger ends at {PREV}', f'ledger row {v}'] if v == PREV else [f'ledger row {v}']) for v in deps() + NEEDED]
    for i, j in enumerate(pre['job']):
        for what, col, x in (('paused', 5, 0), ('rescheduled', 2, '0 0 * * *'), ('with another command', 3, 'SELECT 1'), ('of another user', 4, 'other'), ('in another database', 6, 'x')):
            cs.append((f'pre-read: job {j[1]} {what}', P, dict(pre, job=[tuple(x if n == col else c for n, c in enumerate(r)) if r is j else r for r in pre['job']]), [live[2 + i]]))
        cs.append((f'pre-read: job {j[1]} gone', P, without(pre, 'job', j[1]), [live[2 + i]]))
    cs += [(f'pre-read: the body of {g76.fname(s)} changed', P, fn(pre, s, 1, 'f' * 32), [f'body {s} is ']) for s, _ in q27_pins()]
    cs += [(f'pre-read: {g76.fname(s)} missing', P, without(pre, 'pg_proc', s), [f'body {s} is missing']) for s, _ in q27_pins() if s != GETTER]
    cs += [(f'pre-read: the getter: {what}', P, fn(pre, GETTER, i, x), ['getter owner definer config']) for what, i, x in (('another owner', 2, 'x'), ('invoker', 3, 0), ('another search_path', 5, 'search_path=public'))]
    cs += [('pre-read: the getter for anon', P, grant(pre, 'exec', ('anon', GETTER)), ['getter execute anon']), ('pre-read: the getter for PUBLIC', P, grant(pre, 'exec', ('public', GETTER)), ['getter execute public']),
           ('pre-read: the getter for service_role', P, grant(pre, 'exec', ('service_role', GETTER)), ['getter execute service_role']),
           ('pre-read: the getter not for authenticated', P, revoke(pre, 'exec', ('authenticated', GETTER)), ['getter execute authenticated'])]
    cs += [(f'pre-read: {r} on {t}', P, grant(pre, 'tab', (r, f'public.{t}', p)), [settings]) for r, t, p in (('anon', 'org_ai_settings', 'SELECT'), ('authenticated', 'org_ai_settings', 'UPDATE'), ('authenticated', 'org_ai_settings_audit', 'TRUNCATE'))]
    for name, q, st in (('pre-read', P, pre), ('q30 check', C, one), ('rollback read q30', R30, one), ('rollback read q27', R27, two)):
        cs += [(f'{name}: the report function: {what}', q, fn(st, ROWS_SIG, i, x), [k]) for what, i, x, k in (('another body', 1, 'f' * 32, 'rows body'), ('another owner', 2, 'x', 'rows owner mode config'),
               ('definer', 3, 1, 'rows owner mode config'), ('volatile', 4, 'v', 'rows owner mode config'), ('another search_path', 5, 'search_path=""', 'rows owner mode config'), ('another language', 6, 2, 'rows language plpgsql'))]
        cs += [(f'{name}: the report function for anon', q, grant(st, 'exec', ('anon', ROWS_SIG)), ['rows execute anon']), (f'{name}: the report function for PUBLIC', q, grant(st, 'exec', ('public', ROWS_SIG)), ['rows execute public']),
               (f'{name}: the report function not for authenticated', q, revoke(st, 'exec', ('authenticated', ROWS_SIG)), ['rows execute authenticated'])]
    cs += [(f'{n}: the report function not for the reader', q, revoke(st, 'exec', ('mcp_reader', ROWS_SIG)), [READER_EXEC[0]]) for n, q, st in (('pre-read', P, pre), ('q30 check', C, one))]
    relog = lambda st, v: dict(st, schema_migrations=[(a, 900 if a == v else x) for a, x in st['schema_migrations']])
    cs += [('q30 check: after the first apply', C, one, []), ('q30 check: a later version', C, later(one), [f'ledger ends at {V30}']),
           ('q30 check: one ledger row too few', C, dict(one, schema_migrations=one['schema_migrations'][1:]), [f'ledger has {ROWS_BEFORE + 1} rows']),
           ('q30 check: before the apply', C, pre, [f'ledger ends at {V30}', f'ledger has {ROWS_BEFORE + 1} rows', same_tx(V30)[0], 'rows body']),
           ('q30 check: the ledger row written again', C, relog(one, V30), [same_tx(V30)[0]]),
           ('post-read: after the card', Q, two, []), ('post-read: a later version', Q, later(two), [f'ledger ends at {V27}']),
           ('post-read: one ledger row too few', Q, dict(two, schema_migrations=two['schema_migrations'][1:]), [f'ledger has {ROWS_BEFORE + 2} rows'])]
    cs += [(f'post-read: the ledger row of {v} written again', Q, relog(two, v), [same_tx(v)[0]]) for v in VERSIONS]
    cs += [(f'post-read: the function of {v} written again', Q, fn(two, WITNESS[v], 7, 900), [same_tx(v)[0]]) for v in VERSIONS]
    cs += [('rollback read q30: nothing in the way', R30, one, []), ('rollback read q30: a later version', R30, later(one), [f'ledger ends at {V30}']),
           ('rollback read q27: nothing in the way', R27, two, []), ('rollback read q27: a later version', R27, later(two), [f'ledger ends at {V27}'])]
    cs += [(f'rollback read q27: the body of {g76.fname(s)} changed', R27, fn(two, s, 1, 'f' * 32), [f'body {s} is ']) for s, _ in rb27_pins()]
    return cs


RAISES = re.compile(r"\nSELECT CASE WHEN NOT EXISTS \(SELECT 1 FROM bad\) THEN 'ok'\n            ELSE \('[A-Z0-9 ]+ REFUSED: ' \|\| \(SELECT string_agg\(b\.d, ' \| ' ORDER BY b\.d\) FROM bad b\)"
                    r" \|\| ' \|\| VALUES: ' \|\| \(SELECT r\.v::text FROM rep r\)\)::integer::text END AS answer,\n")


def read_problems(p, t):
    """a listed read must raise, be one SELECT and write nothing"""
    code = re.sub(r"'(?:[^']|'')*'", "''", re.sub(r'^--[^\n]*\n', '', t, flags=re.M))
    bad = [] if RAISES.search(t) else [f'{p}: does not raise on a red term']
    if code.count(';') != 1 or not code.startswith('WITH\n') or re.search(r'\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|GRANT|REVOKE|SET|DO|CALL)\b', code):
        bad.append(f'{p}: not one plain SELECT')
    return bad


def selftest(green_ok=False):
    import harness_4276s3card as H
    H.bind(sys.modules[__name__])
    flip = lambda path: (lambda p: rd(p)[:900] + b'~' + rd(p)[901:] if p == path else rd(p))
    lst = rt(LIST_PATH)
    cases = [('list: as it is', lambda: list_problems(lst), ''),
             ('list: a rollback listed', lambda: list_problems(lst + line('999', 'apply', ROLLBACK[V30]) + '\n'), 'must never be listed'),
             ('list: the kit check that does not raise listed', lambda: list_problems(lst + line('999', 'read', f'{K30}/postcheck-{V30}.sql') + '\n'), 'must never be listed'),
             ('pins: as written', pin_problems, '')]
    cases += [(f'one byte changed: {p}', (lambda q: lambda: pin_problems(flip(q)))(p), 'is not the pinned') for p in PIN]
    if JOINED:
        base, blk = split_list(lst)[0], block_text()
        cases += [('list: an earlier entry changed', lambda: list_problems(base.replace('100|', '1OO|', 1) + blk), 'are not the pinned ones'), ('list: the block missing', lambda: list_problems(base), 'no block'),
                  ('list: an apply changed after the list was made', lambda: list_problems(base + blk, flip(APPLY[V27])), 'differ from what')]
    else:
        cases += [('list: an entry before the numbers are set', lambda: list_problems(lst + line('466', *ENTRIES[1][:2]) + '\n'), 'are not set')]
    for p in [*MADE, *RB_PREREAD.values()]:
        t = rt(p)
        row = re.sub(r"\)::integer::text END AS answer", ") END AS answer", t)
        cases += [(f'{os.path.basename(p)}: raises, one SELECT', (lambda a, b: lambda: read_problems(a, b))(p, t), ''),
                  (f'{os.path.basename(p)}: made to return a row instead of raising', (lambda a, b: lambda: read_problems(a, b))(p, row), 'does not raise')]
    kit = rt(f'{K30}/postcheck-{V30}.sql')
    cases.append(("the kit's own q30 check in its place", lambda: read_problems('x', kit), 'does not raise'))
    # a value changed in the final: the pre-read made from it follows, and the md5 pin stops the generator until it is reviewed
    fin = rt(FINAL)
    for old, new in (("('mcp_settings.notice_version', '4')", "('mcp_settings.notice_version', '6')"), ("'41 3 * * * | SELECT", "'42 3 * * * | SELECT"), ("('feature ai_team_tools default', 'false')", "('feature ai_team_tools default', 'true')")):
        assert fin.count(old) == 1, old
        t2 = fin.replace(old, new)
        diff = [b for a, b in zip(preread_text().split('\n'), preread_text(t2).split('\n')) if a != b]
        cases.append((f'the final wants {new[:60]}: the pre-read follows', lambda d=diff: [] if len(d) == 1 else [f'{len(d)} lines moved'], ''))
        cases.append((f'the final wants {new[:60]}: the generator stops', lambda x=t2: pin_problems(lambda p: x.encode() if p == FINAL else rd(p)), 'is not the pinned'))
    guards = guard_cases()
    cases += [(n, (lambda s, x: lambda: run_guard(s, x))(sql, st), want) for n, sql, st, want in guards]
    wrong = 0
    for i, (name, f, need) in enumerate(cases):
        if green_ok and i == 1:
            need = ''                 # negative control: a refused case declared acceptable must make the selftest fail
        got = f()
        if isinstance(need, list):
            good = len(got) == len(need) and all(g.startswith(n) for g, n in zip(got, sorted(need)))
        else:
            good = not got if not need else any(need in g for g in got)
        wrong += not good
        if not good or not isinstance(need, list):
            print('ok   ' if good else 'WRONG', name, '->', 'refused: ' + ' | '.join(got)[:200] if got else 'accepted')
    # every term is needed: with its own line made true, a case refused only by it is accepted
    n = 0
    for path, terms in ((PREREAD, pre_terms()), (CHECK30, check30_terms()), (POSTREAD, post_terms()), *((RB_PREREAD[v], rb_terms(v)) for v in VERSIONS)):
        text = rt(path)
        for k, e in terms:
            row = f"    ({sql_lit(k)}, {e})"
            assert text.count(row) == 1, k
            mutant = text.replace(row, f"    ({sql_lit(k)}, 1)")
            mine = [(st, [w for w in want if w != k]) for _, sql, st, want in guards if sql == text and k in want]
            if not mine or any(run_guard(mutant, st) != sorted(left) for st, left in mine):
                wrong += 1
                print('WRONG', f'{path}: term {k!r} neutralised, still refused or no case for it')
            n += 1
    wrong += H.selftest()
    print(f'{len(guards)} guard cases on planted rows; terms neutralised one at a time: {n}')
    print(f'selftest: {"OK" if not wrong else f"{wrong} WRONG"} ({len(cases)} cases)')
    return 1 if wrong else 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd in ('write', 'write-list'):
        return write(cmd == 'write-list')
    if cmd == 'check':
        return check()
    if cmd == 'section':
        print(readme_section(split_list(rt(LIST_PATH))[0]), end='')
        return 0
    if cmd == 'selftest':
        return selftest(green_ok=len(argv) > 2 and argv[2] == '--control-green-ok')
    if cmd == 'judge' and len(argv) == 3:
        import harness_4276s3card as H
        H.bind(sys.modules[__name__])
        with open(argv[2], encoding='utf-8') as fh:
            bad = H.judge(fh.read())
        print('\n'.join(bad) if bad else 'rehearsal: OK (every step as expected, every mutation red where named)')
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
