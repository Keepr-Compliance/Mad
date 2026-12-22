#!/usr/bin/env python3
"""BACKLOG-4271: rolled-back timing probe of migration 20261220130000 (link sort key NOT NULL, index, list reader).
WRITTEN, NOT SENT. For the hosted test database with 20261220100000..20261220130000 applied and kept.

What it measures: how long 20261220130000 holds ACCESS EXCLUSIVE on public.cloud_message_links. That lock is taken
by the ALTER TABLE ... SET NOT NULL at migration line 80 (the pre-check before it reads under ACCESS SHARE) and held
to COMMIT: SET NOT NULL (a full heap scan), CREATE INDEX at line 81 (a sort of every live link), the reader replacement
(lines 84-189, independent of size), and the post-check (lines 191-228; its recount joins every link to its message).

Method (README "Method"): each call is many statements sent as one call (one transaction), ending in an unconditional
RAISE EXCEPTION 'IDX-ANSWER <json>', so nothing persists.
  real run  (s0, m1): on the real table and the rows the test database holds: the 130000 index dropped and sort_at made
            nullable (the state before 130000), then lines 80 to the end of the migration executed byte for byte, one
            EXECUTE per statement, each timed; then the state restored by a forced raise of that block (the lock goes
            with it).
  copies    (all calls): public.idxprobe4271_links / _msgs created in the transaction (LIKE the real tables), loaded
            with the real rows, then grown with synthetic links and messages in ascending stages; at each stage the
            three size-dependent statements run on the copy with only the table and index names changed (the reverse
            change gives the migration's bytes: a static rule). Their files are removed at rollback.

  python3 -I probe_idx.py                 write the call files
  python3 -I probe_idx.py check           the files equal what this writes; the static rules
  python3 -I probe_idx.py judge <answers> [s0|m1|m2 ...] [--prod-msgs-mib X]   breakdown, estimate, problems (exit 1)
  python3 -I probe_idx.py selftest [--control-green-ok]   planted answers and planted texts (the flag inverts one
                                                           case: the run must then exit 1)
"""
import hashlib
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4271-idx'
MIG_REL = 'supabase/migrations/20261220130000_backlog_4271_link_sort_key_index_reader.sql'
MIG_MD5 = '00093db704d2857ef880667537bca0fc'     # at int-portal/checklist-templates-ai 6c58e2566
READER_NEW_MD5 = '2256a4f31b7a4dc604c298158bea93a4'  # the reader body 130000 installs (its post-check pin)
READER_SIG = 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)'
# 20261221100000 (BACKLOG-4275, kept on the hosted test database) drops the 6-argument reader and creates this one; then
# 130000's CREATE OR REPLACE creates the 6-argument reader anew, and its post-check fails on the reader items only
READER7_SIG = 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid,boolean)'
POST_READER_ITEMS = {'pre_read', 'reader body, settings, owner, grants', 'reader passes _mcp_reader_ok'}
MIN_PREV = 5000            # the guard extrapolates only from a window of at least this many links
TEST_MARKER = '53a385187695375e2e8695625a20a77a'    # backlog-4271-sw/gen.py TEST_MARKER (the guard's marker row)

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()

CALLS = ['s0', 'm1', 'm2', 'b1', 'b2', 'c1', 'c2', 'c3', 'c4', 'c5']
PATHS = {'s0': f'{REL}/probe-idx-s0-structure.sql', 'm1': f'{REL}/probe-idx-m1-small.sql', 'm2': f'{REL}/probe-idx-m2-production.sql',
         'b1': f'{REL}/probe-idx-b1-backfill-30k.sql', 'b2': f'{REL}/probe-idx-b2-backfill-60k.sql', 'c1': f'{REL}/probe-idx-c1-chunk-90k.sql',
         'c2': f'{REL}/probe-idx-c2-chunk7500-90k.sql', 'c3': f'{REL}/probe-idx-c3-shapes7500-90k.sql', 'c4': f'{REL}/probe-idx-c4-chunks-b-90k.sql',
         'c5': f'{REL}/probe-idx-c5-chunks-b2500-90k.sql'}
EXPECTED_S = {'s0': '2 to 6', 'm1': '4 to 12', 'm2': '6 to 18', 'b1': '5 to 12', 'b2': '9 to 22', 'c1': '14 to 24', 'c2': '11 to 20', 'c3': '18 to 30',
              'c4': '12 to 22', 'c5': '11 to 20'}
SHAPE_CALLS = ('c3',)        # c3: the chunk statement's shapes timed on c2's copy, each run undone by its inner block (ruling b17a2a2c)
C4_CALLS = ('c4', 'c5')     # c4: four shape-b chunks of 7,500 that accumulate (no undo) on a 90,000 copy with 30,000 NULL (ruling 8ef4086d);
                            # c5: four of 2,500 on 10,000 NULL, all instrumented (ruling 8f61800e)
NEW_FIX = SHAPE_CALLS + C4_CALLS   # c2's fixture without its sort index, window or trace
BACKFILL_CALLS = ('b1', 'b2')
CHUNK_CALLS = ('c1', 'c2')   # one NULL-only chunk of the split 20261220120000 inside a larger copy, and the index-flag trace
FIXTURE_CALLS = BACKFILL_CALLS + CHUNK_CALLS   # copies with production's five link indexes (b1/b2 at fillfactor 84, c1 at 100)
C1_FILLFACTOR = 100         # c1: production's setting (reloptions NULL); full pages, so the chunk is close to 0% HOT
C1_PAD = 48                 # c1: characters added to local_link_id so a link row takes about 320 B a page slot (25.5 a page
                            # at fillfactor 100, production's 5,966 pages / 152,328 rows; the plain synthetic row: 30.0 a page)
C1_LINKS = 90000            # c1: links in the copy (a 153,386 copy with five link indexes does not fit the 246 MiB guard;
                            # at fillfactor 100 with no HOT the chunk adds about 560 B a chunk link: 95,000 would pass the size
                            # guard only below about 483 B a link)
C1_NULL = 30000             # c1: links planted with sort_at NULL (the largest ids: the state the last chunk meets)
CHUNK_N = {'c1': C1_NULL, 'c2': 7500, 'c3': 7500, 'c4': 30000, 'c5': 10000}   # per chunk call: planted NULLs (c3: its CURRENT shape, c2's statement): the chunk statement's LIMIT AND the planted NULL count (the chunk fills every NULL once)
C1_CHUNK_MD5 = '207ca0e739d3d920418d2484719198bc'    # md5 of c1's chunk statement as sent (c1 file 7b0bff77); c2's must equal it apart from the LIMIT literal
C1_LINKIDX_BPR = 145        # c1 size guard: bytes per link of the five link indexes (b2 measured 140)
C1_CHUNK_BPR_BY = {'c1': 560, 'c2': 640}   # c2: c1 measured 624.7 B a chunk link on the database size (18,743,296 B / 30,000), over c1's 560
C1_CHUNK_BPR = 560          # c1 size guard: bytes per chunk link the UPDATE adds (b1 measured 401 at 19% HOT; no HOT and
                            # 48 B wider rows here)
C1_US = 100                 # c1 time guard: microseconds per link for everything after the growth
C1_LIMIT_MS = 30000         # c1: a grow step or the chunk runs only if the call is predicted to stay under this
SIX_S = 6.0                 # ruling 24f3f652: a request's high end must stay under 6 s (uploads fail after 8 s on a locked row)
FILLFACTOR = 84            # backfill copies: 26 links a page, about production's 5,966 pages at 153,386 (25.7 a page)
PROD_LINK_PAGES = 5966     # production links heap pages (card / SR row 1e95cb8d)
PROD_LINKS_WIDTH = (278.0, 232.2)   # production cloud_message_links, pg_stats: sum avg_width, null-weighted (read 2026-12-22, ruling a7792ccf)
PROD_MSGS_WIDTH = (411.0, 336.9)    # production cloud_messages, the same
PROD_RELTUPLES = 152328                             # production cloud_message_links reltuples (ruling fa593279)
PROD_ROWS_PER_PAGE = PROD_RELTUPLES / PROD_LINK_PAGES # 25.5
PROD_MWM = '32MB'          # production maintenance_work_mem; max_parallel_maintenance_workers 1 (card): a serial build
BF_BPR = 760               # backfill stages: bytes per link the size guard adds for the UPDATE and the indexes (heap copy, 5 indexes, growth)
BF_US = 160                # backfill stages: microseconds per link the time guard adds for the index builds and the UPDATE
MARK = 'IDX-ANSWER'
UNDO = 'IDXPROBE-UNDO'
TIMEOUT = '45s'
PROD_LINKS = 153386        # production cloud_message_links, read 2026-12-21 (card row a89b2feb)
PROD_MSGS = 59327
# stages: (label, target total links in the copy as SQL, repeat). 'x_real' is the count of real links copied.
STAGES = {
    's0': [('real', '0', False), ('real+2000', 'x_copied + 2000', False)],
    'm1': [('real', '0', False), ('20k', '20000', False), ('40k', '40000', False), ('80k', '80000', False)],
    'm2': [('153k', str(PROD_LINKS), False), ('153k-repeat', str(PROD_LINKS), True)],   # a 120k window would add 6.6 MiB: no room
    # 20261220120000's backfill: 153,386 does not fit (about 1,140 bytes a link with the UPDATE and the indexes); its own calls
    'b1': [('bf30k', '30000', False)],
    'b2': [('bf60k', '60000', False)],
    'c1': [(f'c1-{C1_LINKS // 1000}k', str(C1_LINKS), False)],
    'c2': [(f'c2-{C1_LINKS // 1000}k', str(C1_LINKS), False)],
    'c3': [(f'c3-{C1_LINKS // 1000}k', str(C1_LINKS), False)],
    'c4': [(f'c4-{C1_LINKS // 1000}k', str(C1_LINKS), False)],
    'c5': [(f'c5-{C1_LINKS // 1000}k', str(C1_LINKS), False)],
}
REAL_RUN = {'s0': True, 'm1': True, 'm2': False, 'b1': False, 'b2': False, 'c1': False, 'c2': False, 'c3': False, 'c4': False, 'c5': False}
CHUNK = 25000              # synthetic links added per grow step (one guard decision each)
CAP_BYTES = 250 * 1048576  # the hard limit on the database size
MARGIN_BYTES = 4 * 1048576
LIMIT_MS = 38000           # a grow step or a window runs only if the call is predicted to stay under this
RESERVE_MS = 3000          # answer assembly, ANALYZE, the reader read, the write list
BPL0 = 600                 # bytes per synthetic link before the first measurement (link + 5/13 message + pkey share)
UPL0 = 60                  # microseconds per synthetic link before the first measurement
WIN_US = 40                # window microseconds per link before the first window
IDX_BPR = 62               # bytes of the built index per link (52 B per entry at fillfactor 90, rounded up)
EXPONENT_GUARD = 1.25      # the guard's growth exponent for the next window
# 21 deals as production has. Weights of a link's first pick; after the sibling moves the largest deal holds 31,587 of
# 153,386 synthetic links (20.6%; production: 31,853 = 20.8%, the only per-deal figure read). The rest invented.
DEAL_WEIGHTS = [280, 140, 110, 90, 75, 62, 52, 45, 40, 35, 30, 25, 21, 18, 15, 12, 10, 8, 6, 5, 3]
COPY_L = 'public.idxprobe4271_links'
COPY_M = 'public.idxprobe4271_msgs'
COPY_IDX = 'idxprobe4271_deal_sort_idx'
REAL_L = 'public.cloud_message_links'
REAL_M = 'public.cloud_messages'
REAL_IDX = 'cloud_message_links_deal_sort_idx'
DB_WRITES = {COPY_L, COPY_M}
SPAN_S = 94608000          # synthetic message times: up to three years before 2026-12-01, denser toward the recent end

# ------------------------------------------------------------------------------------------------ the migration
MIG = open(os.path.join(REPO, MIG_REL), encoding='utf-8').read()
assert md5(MIG) == MIG_MD5, ('migration 20261220130000 drifted', md5(MIG))
LOCK_START = 'ALTER TABLE public.cloud_message_links ALTER COLUMN sort_at SET NOT NULL;\n'
assert MIG.count(LOCK_START) == 1
TAIL_AT = MIG.index(LOCK_START)
TAIL = MIG[TAIL_AT:]
LOCK_LINE = MIG.count('\n', 0, TAIL_AT) + 1


def split_statements(text):
    """top-level statements, each with the comments and blank lines before it and the newline after its ';' (so
    ''.join(out) == text); dollar quotes, single quotes and -- comments are read"""
    out, i, start, n = [], 0, 0, len(text)
    while i < n:
        c = text[i]
        if c == '-' and text.startswith('--', i):
            i = text.find('\n', i)
            i = n if i < 0 else i + 1
            continue
        if c == "'":
            j = i + 1
            while True:
                j = text.index("'", j)
                if text.startswith("''", j):
                    j += 2
                    continue
                break
            i = j + 1
            continue
        if c == '$':
            m = re.match(r'\$[A-Za-z0-9_]*\$', text[i:])
            if m:
                tag = m.group(0)
                i = text.index(tag, i + len(tag)) + len(tag)
                continue
        if c == ';':
            j = i + 1
            if text.startswith('\n', j):
                j += 1
            out.append(text[start:j])
            start = i = j
            continue
        i += 1
    rest = text[start:]
    assert rest.strip() == '', ('text after the last statement', rest[:80])
    if rest:
        out[-1] += rest
    assert ''.join(out) == text
    return out


def stmt_kind(chunk):
    code = '\n'.join(l for l in chunk.split('\n') if not l.lstrip().startswith('--')).strip()
    for pat, k in [(r'ALTER TABLE public\.cloud_message_links ALTER COLUMN sort_at SET NOT NULL;$', 'notnull'),
                   (r'CREATE INDEX cloud_message_links_deal_sort_idx ON ', 'index'),
                   (r'GRANT CREATE ON SCHEMA public TO mcp_reader;$', 'grant_create'),
                   (r'SET ROLE mcp_reader;$', 'set_role'),
                   (r'CREATE OR REPLACE FUNCTION public\._mcp_r_list_deal_messages\(', 'reader'),
                   (r'REVOKE ALL ON FUNCTION ', 'revoke_fn'),
                   (r'GRANT EXECUTE ON FUNCTION ', 'grant_fn'),
                   (r'RESET ROLE;$', 'reset_role'),
                   (r'REVOKE CREATE ON SCHEMA public FROM mcp_reader;$', 'revoke_create'),
                   (r'DO \$post4271x3\$', 'postcheck')]:
        if re.match(pat, code, re.S):
            return k
    raise AssertionError(('unknown statement under the lock', code[:80]))


CHUNKS = split_statements(TAIL)
KINDS = [stmt_kind(c) for c in CHUNKS]
assert KINDS == ['notnull', 'index', 'grant_create', 'set_role', 'reader', 'revoke_fn', 'grant_fn', 'reset_role',
                 'revoke_create', 'postcheck'], KINDS
CHUNK_LINES = []
_off = TAIL_AT
for c in CHUNKS:
    lead = 0
    for l in c.split('\n'):
        if l.strip() and not l.lstrip().startswith('--'):
            break
        lead += len(l) + 1
    CHUNK_LINES.append(MIG.count('\n', 0, _off + lead) + 1)
    _off += len(c)

# ------------------------------------------------------------------------------------------------ 20261220120000
BF_REL = 'supabase/migrations/20261220120000_backlog_4271_link_sort_key_backfill.sql'
BF_MD5 = '43275f40be99ac441fd35d4c263dda1d'
BF = open(os.path.join(REPO, BF_REL), encoding='utf-8').read()
assert md5(BF) == BF_MD5, ('migration 20261220120000 drifted', md5(BF))
_BFL = BF.split('\n')
# its DO block's three statements that grow with the table (lines 41, 42-44, 46-49); the rest of the block reads the catalog
BF_SRC = {'bq1': '\n'.join(_BFL[40:41]) + '\n', 'bq2': '\n'.join(_BFL[41:44]) + '\n', 'bq3': '\n'.join(_BFL[45:49]) + '\n'}
BF_LINES = {'bq1': '41', 'bq2': '42-44', 'bq3': '46-49'}
assert BF_SRC['bq1'].startswith('  SELECT count(*), count(*) FILTER (WHERE l.sort_at IS NULL) INTO n_rows, n_null_before')
assert BF_SRC['bq2'].startswith('  UPDATE public.cloud_message_links l SET sort_at = ') and '/*BACKFILL:null_only*/' in BF_SRC['bq2']
assert BF_SRC['bq3'].startswith('  SELECT count(*) FILTER (WHERE l.sort_at IS NULL),') and BF_SRC['bq3'].rstrip().endswith('l.cloud_message_id;')
assert all(BF.count(v) == 1 for v in BF_SRC.values())
BF_INTO = {'bq1': ' INTO n_rows, n_null_before', 'bq2': None, 'bq3': '    INTO n_null_after, n_mismatch\n'}


def bf_copy(tag):
    """the statement as the copy runs it: its INTO clause taken out (EXECUTE ... INTO takes the values), the two table
    names changed; each change exactly once"""
    s = BF_SRC[tag]
    if BF_INTO[tag]:
        assert s.count(BF_INTO[tag]) == 1
        s = s.replace(BF_INTO[tag], '')
    return rename(s, [(REAL_L, COPY_L)] + ([(REAL_M, COPY_M)] if tag != 'bq1' else []))


# the chunk statement proposed for the split entry 097 (lane row b4d463eb, granted fa593279): NULL-only, at most 30,000
# links by id, re-runnable; the copy runs it with only the table names changed (links twice, messages once)
def chunk_sql(n):
    return ('UPDATE public.cloud_message_links l SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)\n'
            '  FROM public.cloud_messages m\n'
            ' WHERE m.id = l.cloud_message_id\n'
            f'   AND l.id IN (SELECT id FROM public.cloud_message_links WHERE sort_at IS NULL ORDER BY id LIMIT {n})\n'
            '   AND l.sort_at IS NULL;\n')


CHUNK_SQL = chunk_sql(C1_NULL)      # c1's (the proposed statement); a chunk call's own is CHUNK_SQL_BY[call]
CHUNK_SQL_BY = {c: chunk_sql(n) for c, n in CHUNK_N.items()}
CHUNK_NAMES = [(REAL_L, COPY_L, 2), (REAL_M, COPY_M, 1)]


def rename_n(text, pairs, reverse=False):
    for a, b, n in pairs:
        a, b = (b, a) if reverse else (a, b)
        assert text.count(a) == n, (a, text.count(a), n)
        text = text.replace(a, b)
    return text


CHUNK_COPY_BY = {c: rename_n(t, CHUNK_NAMES) for c, t in CHUNK_SQL_BY.items()}
CHUNK_COPY = CHUNK_COPY_BY['c1']
assert md5(CHUNK_COPY) == C1_CHUNK_MD5, ('c1 chunk statement drifted', md5(CHUNK_COPY))

# ------------------------------------------------------------------------------------------------ c3: shapes of the chunk statement
# Each shape runs on c2's copy (90,000 links, the 7,500 largest ids NULL), inside an inner block that ends in a marker raise,
# so the NULL state is back for the next run (counted before every run and once after the last).
C3_NULL = 7500
C3_CUR = CHUNK_COPY_BY['c3']        # CURRENT: c2's statement byte for byte (static rule: equal to c2's $cq$ on disk too)
C2_CQ_MD5 = '35f9ef0da6c8637db82a9d299a4535b3'   # md5 of c2's chunk statement as sent (c2 file b9713ca7)
assert md5(C3_CUR) == C2_CQ_MD5 == md5(CHUNK_COPY_BY['c2']), ('c2 chunk statement drifted', md5(C3_CUR))
_LIM = f' ORDER BY id LIMIT {C3_NULL})'
assert C3_CUR.count(_LIM) == 1
SHAPES = {
    # (b) the same statement without ORDER BY in the subquery: any 7,500 NULL links, in the order the scan meets them
    'c3b': C3_CUR.replace(_LIM, f' LIMIT {C3_NULL})'),
    # (c) an id range, self-contained: start at the smallest NULL id (found by a scan the pkey order cannot serve: the
    # OFFSET 0 subquery is not flattened, so its rows are sorted, not walked in id order), then the next 7,500 ids from there
    # by the pkey; only NULL links are written. No NULL left: the start is NULL, nothing matches, the run ends.
    'c3c': ('WITH s AS (SELECT q.id FROM (SELECT id FROM public.idxprobe4271_links WHERE sort_at IS NULL OFFSET 0) q ORDER BY q.id LIMIT 1)\n'
            'UPDATE public.idxprobe4271_links l SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)\n'
            '  FROM public.idxprobe4271_msgs m\n'
            ' WHERE m.id = l.cloud_message_id\n'
            f'   AND l.id IN (SELECT r.id FROM public.idxprobe4271_links r WHERE r.id >= (SELECT s.id FROM s) ORDER BY r.id LIMIT {C3_NULL})\n'
            '   AND l.sort_at IS NULL;\n'),
    # own shape: the messages side as a correlated subquery in SET (one pkey probe per chunk link; no join, so no hash over
    # the messages). Every link has its message (cloud_message_links_message_fk, ON DELETE CASCADE), so SET never writes NULL.
    'c3o': ('UPDATE public.idxprobe4271_links l SET sort_at = (SELECT coalesce(m.sent_at, m.received_at, m.created_at) FROM public.idxprobe4271_msgs m WHERE m.id = l.cloud_message_id)\n'
            f'   WHERE l.id IN (SELECT id FROM public.idxprobe4271_links WHERE sort_at IS NULL ORDER BY id LIMIT {C3_NULL})\n'
            '   AND l.sort_at IS NULL;\n'),
}
# (a) comparison only: a partial index for the NULL links, built inside the run's inner block (gone with it)
C3_IDX_NAME = 'idxprobe4271_links_null_idx'
C3_IDX = f'CREATE INDEX {C3_IDX_NAME} ON public.idxprobe4271_links (id) WHERE sort_at IS NULL'
C5_SHAPE = SHAPES['c3b'].replace(f' LIMIT {C3_NULL})', ' LIMIT 2500)')
assert SHAPES['c3b'].count(f' LIMIT {C3_NULL})') == 1 and C5_SHAPE != SHAPES['c3b']
SHAPE_TEXT = dict(SHAPES, c3i=C3_IDX, c5b=C5_SHAPE)
SHAPE_MD5 = {'c3b': '9c1b11f9d40bc404173b679974eb9162', 'c3c': '86e717e40a067cb497b3b4dd91317082',
             'c3o': '03afaa2912897cbf73649497491e24bf', 'c3i': 'b9540da2db9a68d3cc18735c13bbd7ad',
             'c5b': 'ccd65f7244fb26644fb023e86e99bfd6'}
assert all(md5(SHAPE_TEXT[k]) == v for k, v in SHAPE_MD5.items()), {k: md5(t) for k, t in SHAPE_TEXT.items()}


def c2_cq_on_disk():
    """c2's chunk statement as the c2 file on disk holds it (what was sent)"""
    p = os.path.join(REPO, PATHS['c2'])
    got = re.findall(r'\$cq\$(.*?)\$cq\$', open(p, encoding='utf-8').read(), re.S) if os.path.exists(p) else []
    return got[0] if len(got) == 1 else None
# the runs, in order (ruling b17a2a2c: CURRENT first and last). (run, shape tag, EXPLAIN ANALYZE?)
C3_RUNS = [('current-1', 'cq', False), ('current-explain', 'cq', True), ('b', 'c3b', False), ('c', 'c3c', False),
           ('a', 'cq', False), ('own', 'c3o', False), ('current-last', 'cq', False)]
C3_SHAPE_OF = {'current-1': 'current', 'current-explain': 'current', 'b': 'b', 'c': 'c', 'a': 'a', 'own': 'own', 'current-last': 'current'}
C3_RUN_BPR = 640            # bytes a chunk link a run may add (c2's reserve; c1 measured 624.7, c2 367): heap, five link indexes
C3_RUN_B = C3_NULL * C3_RUN_BPR              # 4,800,000 a run
C3_IDX_B = 1000000          # (a)'s partial index (7,500 entries, about 0.3 MB) rounded up
C3_GROW_RUNS = 3            # the growth reserves the runs the judge cannot do without: CURRENT first, its EXPLAIN, CURRENT last
C3_US = 110                 # growth time guard: microseconds per link for link indexes, ANALYZE and those three runs (c2: 9.4 s at 90k)
C3_RUN0_MS = 3000           # a run's predicted ms before CURRENT is measured (c2's statement: 2,219 ms)
C3_EXPLAIN_X = 1.6          # predicted EXPLAIN ANALYZE run over a plain run
C3_RUN_X = 1.3              # predicted plain run over the first CURRENT (a run on a copy with more dead versions)
C3_IDX_MS = 500             # predicted partial index build
RESTORE = 'IDXPROBE-RESTORE'
C3_FIXED_MS = 1294.6        # c1/c2 two-point arithmetic (row 86ff11de): 2,219.3 - 7,500 x (4,993.6 - 2,219.3) / 22,500
C2_UPDATE_MS = 2219.3       # c2's chunk statement, measured (C2.msg)
CONFIRM_FRAC = 0.5          # a candidate is CONFIRMED when its node time, scaled to the timed run, is at least this share of the fixed part
RULEOUT_FRAC = 0.15         # and RULED OUT when its node is found and that time is under this share
WALK_X = 10                 # (i) also needs the scan under the Limit to read at least this many rows a returned row
HASH_COVER = 0.9            # (ii) also needs the hash to hold at least this share of the messages copy
REPEAT_X = 1.25             # c3 (ruling 8ef4086d item 2): no WINNER when a repeat of CURRENT (current-explain or current-last) took at most
                            # this many times the candidate's ms: the order, not the shape, then explains the difference

# ------------------------------------------------------------------------------------------------ c4: four shape-b chunks, no undo
C4_NULL = CHUNK_N['c4']     # 30,000 planted NULL (the largest ids)
C4_CHUNKS = 4               # 30,000 / 7,500: 30,000 -> 22,500 -> 15,000 -> 7,500 -> 0
C4_MODES = ['explain', 'plain', 'explain-warm', 'plain']   # chunk 3 instrumented (chunks 2 and 4 plain on either side of it;
                            # chunk 4 is the last request and stays plain so its time and the zero-NULL check are clean)
C4_GROW_B = C4_CHUNKS * C3_RUN_B   # 19,200,000: four chunks at 640 B a chunk link (c1's 30,000 chunk added 18,743,296 B)
C4_US = 110                 # growth time guard after the growth (link indexes, ANALYZE, four chunks, the check): c3's rate
C4_RUN0_MS = 3000           # a chunk's predicted ms before chunk 2 is measured (c3's first statement: 1,890 ms)
C4_CHECK_MS = 500           # the zero-NULL check (c1: 287 ms at 90,000)
C4_WARM_X = 1.5             # a later chunk over chunk 2's measured ms
# CHUNK COST (SR row 62a908b4 J1; replaces FIRST-TOUCH): an instrumented chunk is SLOW when its execution time is at least
# SLOW_X times the fastest instrumented chunk's; a signal SEPARATES the slow chunks from the fast ones when every slow value
# is at least SEP_X times every fast value AND exceeds the largest fast value by the signal's floor. "consistent with X"
# only when exactly one signal separates; otherwise UNTRACED. Never TRACED.
SLOW_X = 2.0
SEP_X = 2.0
COST_FLOORS = {'read': 100, 'dirtied': 100, 'written': 100, 'wfpi': 100, 'wbytes': 1048576, 'idx_growth': 81920}   # blocks, blocks, blocks, FPI, bytes, bytes (10 pages)
PLAN_FLOOR = 0.25           # planning ms separates only if its excess is at least this share of the slow-fast execution-time gap
FLAT_KEYS_C4 = None         # set after FLAT_KEYS (adds written blocks and the WAL counters)
# per call: planted NULL, chunk size, modes, the shape's manifest tag, the growth reserve
C4_CFG = {'c4': {'null': 30000, 'n': C3_NULL, 'modes': C4_MODES, 'tag': 'c3b'},
          'c5': {'null': 10000, 'n': 2500, 'modes': ['explain'] * C4_CHUNKS, 'tag': 'c5b'}}
for _c in C4_CFG.values():
    _c['grow_b'] = C4_CHUNKS * _c['n'] * C3_RUN_BPR    # c4 19,200,000; c5 6,400,000
    _c['run_b'] = _c['n'] * C3_RUN_BPR                  # a chunk's own size guard: c4 4,800,000; c5 1,600,000
assert C4_CFG['c4']['grow_b'] == C4_GROW_B and all(C4_CHUNKS * c['n'] == c['null'] for c in C4_CFG.values())


# the pre-check's lines that record the reader's settings for the post-check (run before the lock, as in 130000)
META = MIG[MIG.index("  SELECT jsonb_build_object('proconfig'"):MIG.index("PERFORM set_config('keepr.m20261220130000_pre', meta::text, true);\n")
           + len("PERFORM set_config('keepr.m20261220130000_pre', meta::text, true);\n")]
assert MIG.count(META) == 1 and META.count('INTO meta') == 1
META_DO = 'DO $idxpre$\nDECLARE meta jsonb;\nBEGIN\n' + META + 'END\n$idxpre$'

# the post-check's recount (under the lock), as a statement of its own
_RC_A = "(SELECT count(*) FROM public.cloud_message_links l\n      JOIN public.cloud_messages m ON m.id = l.cloud_message_id\n"
assert MIG.count(_RC_A) == 1
_rc_i = MIG.index(_RC_A) + 1
RECOUNT = MIG[_rc_i:MIG.index(') = 0),', _rc_i)]
assert RECOUNT.startswith('SELECT count(*) FROM public.cloud_message_links l') and RECOUNT.endswith('m.created_at)')
assert CHUNKS[9].count(RECOUNT) == 1

# copy statements: the migration's with the table and index names changed (each name exactly once)
NAMES_L = [(REAL_L, COPY_L)]
NAMES_I = [(REAL_L, COPY_L), (REAL_IDX, COPY_IDX)]
NAMES_R = [(REAL_L, COPY_L), (REAL_M, COPY_M)]


def rename(text, pairs, reverse=False):
    for a, b in pairs:
        a, b = (b, a) if reverse else (a, b)
        assert text.count(a) == 1, (a, text.count(a))
        text = text.replace(a, b)
    return text


COPY_STMTS = {'notnull': (CHUNKS[0], NAMES_L), 'index': (CHUNKS[1], NAMES_I), 'recount': (RECOUNT, NAMES_R)}
COPY_TEXT = {k: rename(t, p) for k, (t, p) in COPY_STMTS.items()}

# the reader's row query (page 1, limit 50), its plpgsql names bound to literals; {{DEAL}} / {{UID}} filled at run time
_RB = MIG[MIG.index('AS $fn$\n'):MIG.index('\n$fn$;')]
READER_Q = _RB[_RB.index('      SELECT x.id, x.channel_kind'):_RB.index('       LIMIT p_limit + 1') + len('       LIMIT p_limit + 1')]
for _a, _b in [(r'\bp_deal_id\b', '{{DEAL}}'), (r'\bv_uid\b', '{{UID}}'), (r'\bv_hidden\b', 'false'), (r'\bv_hide\b', 'false'),
               (r'\bv_active\b', 'NULL::uuid'), (r'\bp_channel\b', 'NULL::text'), (r'\bp_linked_only\b', 'false'),
               (r'\bp_after_id\b', 'NULL::uuid'), (r'\bp_after_key\b', 'NULL::timestamptz'), (r'\bp_limit\b', '50')]:
    READER_Q = re.sub(_a, _b, READER_Q)
assert not re.findall(r'\b(?:p|v)_[a-z_]+\b', re.sub(r"'(?:[^']|'')*'", "''", READER_Q)), 'reader query: a name left'
READER_Q_COPY = rename(READER_Q, NAMES_R)

# ------------------------------------------------------------------------------------------------ the guard (sw kit)
GUARD = f"""DO $guard4271sw$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'the 4271 index probe refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '{TEST_MARKER}') THEN
    RAISE EXCEPTION 'the 4271 index probe refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
END
$guard4271sw$;
"""
_SWGEN = open(os.path.join(REPO, 'supabase', 'tests', 'backlog-4271-sw', 'gen.py'), encoding='utf-8').read()
assert f"TEST_MARKER = '{TEST_MARKER}'" in _SWGEN


# ------------------------------------------------------------------------------------------------ the call text
def ms(v):
    return f"round((extract(epoch FROM (clock_timestamp() - {v})) * 1000)::numeric, 1)"


def dq(tag, text):
    t = f'${tag}$'
    assert t not in text, tag
    return f'{t}{text}{t}'


# literals of the main block that hold SQL: tag -> (kind, text); the static rule reads every one of them
def manifest(call):
    m = {}
    if call in C4_CALLS:
        # c4: c3's fixture literals, the count of line 41, the zero-NULL check of lines 46-49, and c3's shape b only
        m = {k: v for k, v in manifest('c3').items() if k not in ('cq', 'c3c', 'c3o', 'c3i')}
        m['bq3'] = ('backfill', bf_copy('bq3'))
        if call == 'c5':
            # c5: c3's shape b with only its LIMIT 7500 -> 2500
            del m['c3b']
            m['c5b'] = ('shape', C5_SHAPE)
        return m
    if call in SHAPE_CALLS:
        # c3: c2's copy and link indexes, the count of 20261220120000 line 41 (the restore count), CURRENT, the shapes, (a)'s index
        m['cc1'] = ('probe', f'CREATE TABLE {COPY_L} (LIKE {REAL_L} INCLUDING DEFAULTS) WITH (fillfactor = {C1_FILLFACTOR})')
        m['cc2'] = ('probe', f'CREATE TABLE {COPY_M} (LIKE {REAL_M} INCLUDING DEFAULTS)')
        m['cc3'] = ('probe', f'ALTER TABLE {COPY_M} ADD PRIMARY KEY (id)')
        m['cbn'] = ('probe', f'ALTER TABLE {COPY_L} ALTER COLUMN sort_at DROP NOT NULL')
        m['cbi1'] = ('probe', f'ALTER TABLE {COPY_L} ADD PRIMARY KEY (id)')
        m['cbi2'] = ('probe', f'CREATE UNIQUE INDEX idxprobe4271_links_uq ON {COPY_L} (cloud_message_id, cloud_deal_id)')
        m['cbi3'] = ('probe', f'CREATE INDEX idxprobe4271_links_deal_idx ON {COPY_L} (cloud_deal_id, cloud_message_id)')
        m['cbi4'] = ('probe', f'CREATE INDEX idxprobe4271_links_owner_idx ON {COPY_L} (owner_user_id)')
        m['cbi5'] = ('probe', f'CREATE INDEX idxprobe4271_links_removed_idx ON {COPY_L} (removed_at) WHERE removed_at IS NOT NULL')
        m['can'] = ('probe', f'ANALYZE {COPY_L}')
        m['cam'] = ('probe', f'ANALYZE {COPY_M}')
        m['bq1'] = ('backfill', bf_copy('bq1'))
        m['cq'] = ('chunk', C3_CUR)
        for k, t in SHAPES.items():
            m[k] = ('shape', t)
        m['c3i'] = ('shape', C3_IDX)
        return m
    if REAL_RUN[call]:
        m['ru1'] = ('probe', f'DROP INDEX public.{REAL_IDX}')
        m['ru2'] = ('probe', f'ALTER TABLE {REAL_L} ALTER COLUMN sort_at DROP NOT NULL')
        m['rpre'] = ('meta', META_DO)
        for i, c in enumerate(CHUNKS, 1):
            if KINDS[i - 1] not in ROLE_KINDS:
                m[f'm{i}'] = ('mig', c)
        m['rrc'] = ('recount_real', RECOUNT)
        m['rrq'] = ('reader_real', READER_Q)
    if call in FIXTURE_CALLS:
        m['cc1'] = ('probe', f'CREATE TABLE {COPY_L} (LIKE {REAL_L} INCLUDING DEFAULTS) WITH (fillfactor = {C1_FILLFACTOR if call in CHUNK_CALLS else FILLFACTOR})')
        m['cbn'] = ('probe', f'ALTER TABLE {COPY_L} ALTER COLUMN sort_at DROP NOT NULL')
        # the indexes production's links table has before 130000 (20261203100000:125-132; none on sort_at), so the
        # UPDATE pays the same index upkeep (no HOT where a page has no room)
        m['cbi1'] = ('probe', f'ALTER TABLE {COPY_L} ADD PRIMARY KEY (id)')
        m['cbi2'] = ('probe', f'CREATE UNIQUE INDEX idxprobe4271_links_uq ON {COPY_L} (cloud_message_id, cloud_deal_id)')
        m['cbi3'] = ('probe', f'CREATE INDEX idxprobe4271_links_deal_idx ON {COPY_L} (cloud_deal_id, cloud_message_id)')
        m['cbi4'] = ('probe', f'CREATE INDEX idxprobe4271_links_owner_idx ON {COPY_L} (owner_user_id)')
        m['cbi5'] = ('probe', f'CREATE INDEX idxprobe4271_links_removed_idx ON {COPY_L} (removed_at) WHERE removed_at IS NOT NULL')
        for k in BF_SRC:
            if call in BACKFILL_CALLS or k != 'bq2':
                m[k] = ('backfill', bf_copy(k))
        if call in CHUNK_CALLS:
            m['cq'] = ('chunk', CHUNK_COPY_BY[call])
            m['cpi'] = ('copy', COPY_TEXT['index'])     # the sort index on the copy before its chunk (the plain state)
    else:
        m['cc1'] = ('probe', f'CREATE TABLE {COPY_L} (LIKE {REAL_L} INCLUDING DEFAULTS)')
    m['cc2'] = ('probe', f'CREATE TABLE {COPY_M} (LIKE {REAL_M} INCLUDING DEFAULTS)')
    m['cc3'] = ('probe', f'ALTER TABLE {COPY_M} ADD PRIMARY KEY (id)')
    m['cu1'] = ('probe', f'DROP INDEX IF EXISTS public.{COPY_IDX}')
    m['cu2'] = ('probe', f'ALTER TABLE {COPY_L} ALTER COLUMN sort_at DROP NOT NULL')
    m['cw1'] = ('copy', COPY_TEXT['notnull'])
    m['cw2'] = ('copy', COPY_TEXT['index'])
    m['cw3'] = ('copy', COPY_TEXT['recount'])
    m['can'] = ('probe', f'ANALYZE {COPY_L}')
    m['cam'] = ('probe', f'ANALYZE {COPY_M}')
    m['crq'] = ('reader_copy', READER_Q_COPY)
    return m


ROLE_KINDS = ('set_role', 'reset_role')
ROLE_STMT = {k: CHUNKS[KINDS.index(k)].strip()[:-1] for k in ROLE_KINDS}   # 'SET ROLE mcp_reader' / 'RESET ROLE'
ROLE_LEAD = {k: CHUNKS[KINDS.index(k)][:CHUNKS[KINDS.index(k)].index(ROLE_STMT[k])] for k in ROLE_KINDS}   # the blank line before
assert all(CHUNKS[KINDS.index(k)] == ROLE_LEAD[k] + ROLE_STMT[k] + ';\n' and ROLE_LEAD[k].strip() == '' and "'" not in ROLE_STMT[k]
           for k in ROLE_KINDS)
ROLE_EXEC = re.compile(r"EXECUTE '((?:SET|RESET) ROLE[^']*)';")


def lit(call, tag):
    return dq(tag, manifest(call)[tag][1])


SYN_OWNER = "md5('fx4271idx:owner')::uuid"
SYN_INST = "md5('fx4271idx:install')::uuid"


def thresholds():
    s = float(sum(DEAL_WEIGHTS))
    acc, out = 0.0, []
    for w in DEAL_WEIGHTS[:-1]:
        acc += w / s
        out.append(f'{acc:.6f}')
    return 'ARRAY[' + ', '.join(out) + ']::float8[]'


def hash01(expr):
    return f"(('x' || substr(md5({expr}), 1, 8))::bit(32)::bigint::float8 / 4294967296.0)"


def grow_sql(null_sort=False, chunk=0):
    """add x_k synthetic links (numbers x_syn+1 .. x_syn+x_k) and the messages they need; hash order. chunk: sort_at NULL
    for the links whose id is at or above x_thr (the `chunk` largest ids), the message's key for the others"""
    key = 'coalesce(m.sent_at, m.received_at, m.created_at)'
    sort_expr = (f"CASE WHEN md5('fx4271idx:l:' || c.j)::uuid >= x_thr THEN NULL::timestamptz ELSE {key} END" if chunk
                 else 'NULL::timestamptz' if null_sort else key)
    sort_note = (f'NULL for the {chunk:,} largest ids (the links the last chunk meets), else its message\'s key' if chunk
                 else 'NULL, as a link written before 20261220110000' if null_sort else "is its message's key, as the writer sets it")
    wb = lambda p: f"(width_bucket({hash01(chr(39) + 'fx4271idx:d:' + chr(39) + ' || a.g || ' + chr(39) + ':' + p + chr(39))}, {thresholds()}) + 1)"
    msgs = f"""      IF x_need > x_gm THEN
        -- messages x_gm+1 .. x_need: times over three years before 2026-12-01, squared toward the recent end; one in five
        -- at minute precision (ties); one in ten with received_at instead of sent_at; one in four a text
        INSERT INTO {COPY_M} (id, owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject,
                                body_text, participants, thread_key, sent_at, received_at, created_at, updated_at)
        SELECT md5('fx4271idx:m:' || q.g)::uuid, {SYN_OWNER}, {SYN_INST}, CASE WHEN q.h % 4 = 0 THEN 'text' ELSE 'email' END,
               'fx4271idx-m-' || q.g, CASE WHEN q.h % 4 = 0 THEN 'sms' ELSE 'email' END, CASE WHEN q.h % 2 = 0 THEN 'inbound' ELSE 'outbound' END,
               'Fx 4271 subject ' || q.g, 'Fx body ' || left(md5(q.g::text), 32), '{{"from":"fx-from@example.test","to":["fx-to@example.test"]}}'::jsonb,
               'fx4271idx-t-' || (q.g / 4), CASE WHEN q.h % 10 <> 0 THEN q.ts END, CASE WHEN q.h % 10 = 0 THEN q.ts END,
               q.ts + interval '5 minutes', q.ts + interval '5 minutes'
          FROM (SELECT b.g, b.h, CASE WHEN b.h % 5 = 0 THEN date_trunc('minute', b.t) ELSE b.t END AS ts
                  FROM (SELECT a.g, a.h, timestamptz '2026-12-01 00:00:00+00' - make_interval(secs => floor({SPAN_S} * power(a.h::float8 / 4294967296.0, 2))) AS t
                          FROM (SELECT gs.g, ('x' || substr(md5('fx4271idx:h:' || gs.g), 1, 8))::bit(32)::bigint AS h
                                  FROM generate_series(x_gm + 1, x_need) AS gs(g)) a) b) q
         ORDER BY md5('fx4271idx:mo:' || q.g);
        x_gm := x_need;
      END IF;
"""
    links = f"""      -- links: link j belongs to message (j - 1) * 5 / 13 + 1 (2.6 links per message, as production's 153,386 / 59,327);
      -- its deal is the weighted pick of its message and position, moved past a sibling's deal (never two links of one
      -- message to one deal); sort_at {sort_note}; one in 7,500 removed; hash order
      INSERT INTO {COPY_L} (id, owner_user_id, cloud_message_id, cloud_deal_id, local_link_id, link_source, link_confidence,
                              match_reason, linked_at, link_origin, link_state, hidden_from_export, content_hash, version, origin,
                              created_at, updated_at, removed_at, sort_at)
      SELECT md5('fx4271idx:l:' || c.j)::uuid, m.owner_user_id, m.id, md5('fx4271idx:deal:' || CASE c.pos WHEN 0 THEN c.d0 WHEN 1 THEN c.d1 ELSE c.d2 END)::uuid,
             'fx4271idx-l-' || c.j{f" || repeat('p', {C1_PAD})" if chunk else ''}, 'auto', 0.9, 'address', m.created_at, 'link', CASE WHEN c.j % 20 = 0 THEN 'needs_review' ELSE 'linked' END, false,
             md5('fx4271idx:a:' || c.j) || md5('fx4271idx:b:' || c.j), 1, 'desktop', m.created_at, m.created_at,
             CASE WHEN c.j % 7500 = 0 THEN m.created_at END, {sort_expr}
        FROM (SELECT b.j, b.g, b.pos, b.d0, b.d1,
                     CASE WHEN (CASE WHEN b.b2 IN (b.d0, b.d1) THEN b.b2 % 21 + 1 ELSE b.b2 END) IN (b.d0, b.d1)
                          THEN (CASE WHEN b.b2 IN (b.d0, b.d1) THEN b.b2 % 21 + 1 ELSE b.b2 END) % 21 + 1
                          ELSE (CASE WHEN b.b2 IN (b.d0, b.d1) THEN b.b2 % 21 + 1 ELSE b.b2 END) END AS d2
                FROM (SELECT a.j, a.g, a.pos, a.b0 AS d0, CASE WHEN a.b1 = a.b0 THEN a.b1 % 21 + 1 ELSE a.b1 END AS d1, a.b2
                        FROM (SELECT a.j, a.g, a.pos, {wb('0')} AS b0, {wb('1')} AS b1, {wb('2')} AS b2
                                FROM (SELECT gs.j, (gs.j - 1) * 5 / 13 + 1 AS g,
                                             (gs.j - 1) % 13 - (ARRAY[0, 0, 0, 3, 3, 3, 6, 6, 8, 8, 8, 11, 11])[(gs.j - 1) % 13 + 1] AS pos
                                        FROM generate_series(x_syn + 1, x_syn + x_k) AS gs(j)) a) a) b) c
        JOIN {COPY_M} m ON m.id = md5('fx4271idx:m:' || c.g)::uuid
       ORDER BY md5('fx4271idx:lo:' || c.j);
"""
    return msgs, links


def plan_summary(var):
    return (f"jsonb_build_object('nodes', (SELECT jsonb_agg(DISTINCT v.x) FROM jsonb_path_query({var}, 'strict $.**.\"Node Type\"') v(x)),\n"
            f"          'indexes', (SELECT coalesce(jsonb_agg(DISTINCT v.x), '[]'::jsonb) FROM jsonb_path_query({var}, 'strict $.**.\"Index Name\"') v(x)),\n"
            f"          'exec_ms', {var} -> 0 -> 'Execution Time', 'rows', {var} -> 0 -> 'Plan' -> 'Actual Rows',\n"
            f"          'hit', {var} -> 0 -> 'Plan' -> 'Shared Hit Blocks', 'read', {var} -> 0 -> 'Plan' -> 'Shared Read Blocks')")


def real_run(call):
    timed = []
    for i, (c, k) in enumerate(zip(CHUNKS, KINDS), 1):
        ex = f"'{ROLE_STMT[k]}'" if k in ROLE_KINDS else lit(call, f'm{i}')
        if k == 'postcheck':
            timed.append(f"      x_t := clock_timestamp();\n      BEGIN\n        EXECUTE {ex};\n      EXCEPTION WHEN raise_exception THEN\n"
                         f"        x_rr := x_rr || jsonb_build_object('postcheck_raised', left(SQLERRM, 900));\n      END;\n"
                         f"      x_ts := x_ts || jsonb_build_array(jsonb_build_object('i', {i}, 'kind', '{k}', 'line', {CHUNK_LINES[i - 1]}, 'ms', {ms('x_t')}));\n")
            continue
        timed.append(f"      x_t := clock_timestamp();\n      EXECUTE {ex};\n"
                     f"      x_ts := x_ts || jsonb_build_array(jsonb_build_object('i', {i}, 'kind', '{k}', 'line', {CHUNK_LINES[i - 1]}, 'ms', {ms('x_t')}));\n")
    return f"""    -- ---------------------------------------------------------------- the real table: 20261220130000 lines {LOCK_LINE}-{MIG.count(chr(10))}
    -- byte for byte (one EXECUTE per statement), after the state before 130000 is made (index dropped, sort_at
    -- nullable, the reader's settings recorded as the pre-check records them). The probe's own ACCESS EXCLUSIVE on
    -- cloud_message_links starts at the DROP INDEX and ends at this block's forced raise.
    x_rr := jsonb_build_object('links', x_real);
    x_lk := clock_timestamp();
    BEGIN
      EXECUTE {lit(call, 'ru1')};
      EXECUTE {lit(call, 'ru2')};
      EXECUTE {lit(call, 'rpre')};
      x_rr := x_rr || jsonb_build_object('undo_ms', {ms('x_lk')}, 'pre_meta_set', current_setting('keepr.m20261220130000_pre', true) IS NOT NULL);
      x_w0 := pg_catalog.pg_current_wal_insert_lsn();
      x_bf := pg_catalog.pg_stat_get_xact_blocks_fetched('public.cloud_message_links'::regclass);
      x_bh := pg_catalog.pg_stat_get_xact_blocks_hit('public.cloud_message_links'::regclass);
      x_ts := '[]';
      x_a := clock_timestamp();
{''.join(timed)}      x_win := {ms('x_a')};
      x_rr := x_rr || jsonb_build_object('statements', x_ts, 'window_ms', x_win,
        'wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0),
        'blocks_fetched', pg_catalog.pg_stat_get_xact_blocks_fetched('public.cloud_message_links'::regclass) - x_bf,
        'blocks_hit', pg_catalog.pg_stat_get_xact_blocks_hit('public.cloud_message_links'::regclass) - x_bh,
        'index_def', pg_catalog.pg_get_indexdef(pg_catalog.to_regclass('public.{REAL_IDX}')),
        'index_bytes', pg_catalog.pg_relation_size(pg_catalog.to_regclass('public.{REAL_IDX}')),
        'reader_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{READER_SIG}')));
      -- the post-check's recount alone (second run), and its plan
      x_q := {lit(call, 'rrc')};
      x_t := clock_timestamp();
      EXECUTE x_q INTO x_n;
      x_rr := x_rr || jsonb_build_object('recount_ms', {ms('x_t')}, 'recount', x_n);
      EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) ' || x_q INTO x_pt;
      x_plan := x_pt::jsonb;
      x_rr := x_rr || jsonb_build_object('recount_plan', {plan_summary('x_plan')});
      -- the reader's page 1 on the largest real deal (when there is one)
      SELECT l.cloud_deal_id, l.owner_user_id INTO x_deal, x_uid FROM public.cloud_message_links l WHERE l.removed_at IS NULL
       GROUP BY 1, 2 ORDER BY count(*) DESC, 1 LIMIT 1;
      IF x_deal IS NOT NULL THEN
        x_q := replace(replace({lit(call, 'rrq')}, '{{{{DEAL}}}}', quote_literal(x_deal) || '::uuid'), '{{{{UID}}}}', quote_literal(x_uid) || '::uuid');
        EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || x_q INTO x_pt;
        x_plan := x_pt::jsonb;
        x_rr := x_rr || jsonb_build_object('reader', {plan_summary('x_plan')});
      END IF;
      RAISE EXCEPTION '{UNDO}';
    EXCEPTION WHEN OTHERS THEN
      GET STACKED DIAGNOSTICS x_e_state = RETURNED_SQLSTATE, x_e_msg = MESSAGE_TEXT, x_e_ctx = PG_EXCEPTION_CONTEXT;
      IF x_e_msg IS DISTINCT FROM '{UNDO}' THEN
        x_rr := x_rr || jsonb_build_object('err', x_e_state || ' ' || left(x_e_msg, 300), 'context', left(x_e_ctx, 400));
      END IF;
    END;
    x_rr := x_rr || jsonb_build_object('ae_held_ms', {ms('x_lk')}, 'restored', jsonb_build_object(
      'index_def', pg_catalog.pg_get_indexdef(pg_catalog.to_regclass('public.{REAL_IDX}')),
      'index_valid', (SELECT x.indisvalid FROM pg_catalog.pg_index x WHERE x.indexrelid = pg_catalog.to_regclass('public.{REAL_IDX}')),
      'sort_at_not_null', (SELECT a.attnotnull FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_message_links'::regclass AND a.attname = 'sort_at' AND NOT a.attisdropped),
      'reader_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{READER_SIG}')),
      'reader7_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{READER7_SIG}')),
      'pre_setting', nullif(current_setting('keepr.m20261220130000_pre', true), '')));
    x_ans := x_ans || jsonb_build_object('real', x_rr);
"""


def window_sql(call):
    """the 130000 window on the copy (the state before 130000, then the three timed statements) and the reads after it"""
    return f"""      -- the state before 130000 on the copy (index absent, sort_at nullable), then the three statements that grow with
      -- the table, timed; their text is the migration's with the table and index names changed
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'cu1')};
      EXECUTE {lit(call, 'cu2')};
      x_s := x_s || jsonb_build_object('undo_ms', {ms('x_t')});
      x_bf := pg_catalog.pg_stat_get_xact_blocks_fetched('{COPY_L}'::regclass);
      x_bh := pg_catalog.pg_stat_get_xact_blocks_hit('{COPY_L}'::regclass);
      x_w0 := pg_catalog.pg_current_wal_insert_lsn();
      x_a := clock_timestamp();
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'cw1')};
      x_s := x_s || jsonb_build_object('notnull_ms', {ms('x_t')});
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'cw2')};
      x_s := x_s || jsonb_build_object('index_ms', {ms('x_t')});
      x_q := {lit(call, 'cw3')};
      x_t := clock_timestamp();
      EXECUTE x_q INTO x_n;
      x_s := x_s || jsonb_build_object('recount_ms', {ms('x_t')}, 'recount', x_n);
      x_win := {ms('x_a')};
      x_s := x_s || jsonb_build_object('window_ms', x_win, 'wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0),
        'blocks_fetched', pg_catalog.pg_stat_get_xact_blocks_fetched('{COPY_L}'::regclass) - x_bf,
        'blocks_hit', pg_catalog.pg_stat_get_xact_blocks_hit('{COPY_L}'::regclass) - x_bh,
        'links_heap_bytes', pg_catalog.pg_relation_size('{COPY_L}'), 'msgs_heap_bytes', pg_catalog.pg_relation_size('{COPY_M}'),
        'index_bytes', pg_catalog.pg_relation_size(pg_catalog.to_regclass('public.{COPY_IDX}')),
        'index_def', pg_catalog.pg_get_indexdef(pg_catalog.to_regclass('public.{COPY_IDX}')), 'db_bytes', pg_catalog.pg_database_size(current_database()));
      IF x_nl >= {MIN_PREV} THEN
        x_prev_n := x_nl;
        x_prev_ms := x_win;
      END IF;
      -- outside the measured window: the recount's plan before and after ANALYZE, the copy's shape, the reader's page 1
      EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) ' || x_q INTO x_pt;
      x_plan := x_pt::jsonb;
      x_s := x_s || jsonb_build_object('recount_plan', {plan_summary('x_plan')},
        'msgs', (SELECT count(*) FROM {COPY_M}), 'links_live', (SELECT count(*) FROM {COPY_L} l WHERE l.removed_at IS NULL),
        'deals', (SELECT count(DISTINCT l.cloud_deal_id) FROM {COPY_L} l),
        'max_deal_links', (SELECT max(d.n) FROM (SELECT count(*) AS n FROM {COPY_L} l GROUP BY l.cloud_deal_id) d),
        'pairs_unique', (SELECT count(*) = count(DISTINCT (l.cloud_message_id, l.cloud_deal_id)) FROM {COPY_L} l),
        'sort_at_distinct', (SELECT count(DISTINCT l.sort_at) FROM {COPY_L} l));
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'can')};
      EXECUTE {lit(call, 'cam')};
      x_s := x_s || jsonb_build_object('analyze_ms', {ms('x_t')});
      EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) ' || x_q INTO x_pt;
      x_plan := x_pt::jsonb;
      x_s := x_s || jsonb_build_object('recount_plan_analyzed', {plan_summary('x_plan')});
      SELECT l.cloud_deal_id INTO x_deal FROM {COPY_L} l WHERE l.owner_user_id = {SYN_OWNER} AND l.removed_at IS NULL
       GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1;
      IF x_deal IS NOT NULL THEN
        x_q := replace(replace({lit(call, 'crq')}, '{{{{DEAL}}}}', quote_literal(x_deal) || '::uuid'), '{{{{UID}}}}', quote_literal({SYN_OWNER}) || '::uuid');
        EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || x_q INTO x_pt;
        x_plan := x_pt::jsonb;
        x_s := x_s || jsonb_build_object('reader', {plan_summary('x_plan')});
      END IF;
"""


def grow_loop(call, target, bf):
    ck = call in CHUNK_CALLS
    sh = call in NEW_FIX
    msgs, links = grow_sql(null_sort=bf, chunk=CHUNK_N[call] if ck or sh else 0)
    if sh:
        # c3: the five link indexes (no sort index is built) and the runs the judge needs (C3_GROW_RUNS at C3_RUN_B each);
        # every other run has its own guard on the measured database size. c4: the four chunks, none undone (C4_GROW_B)
        pred_b = f'x_db + x_k * x_bpl + (x_nl + x_k) * {C1_LINKIDX_BPR} + {C3_GROW_RUNS * C3_RUN_B if call in SHAPE_CALLS else C4_CFG[call]["grow_b"]}'
        pred_ms = f'x_k * x_upl / 1000.0 + (x_nl + x_k) * {C3_US if call in SHAPE_CALLS else C4_US} / 1000.0'
        limit = C1_LIMIT_MS
    elif ck:
        # c1: the five link indexes and two sort indexes on every link, plus the chunk's growth; everything after the
        # growth at C1_US a link
        pred_b = f'x_db + x_k * x_bpl + (x_nl + x_k) * {C1_LINKIDX_BPR + 2 * IDX_BPR} + {CHUNK_N[call] * C1_CHUNK_BPR_BY[call]}'
        pred_ms = f'x_k * x_upl / 1000.0 + (x_nl + x_k) * {C1_US} / 1000.0'
        limit = C1_LIMIT_MS
    else:
        extra_b = f' + (x_nl + x_k) * {BF_BPR}' if bf else ''
        extra_ms = f' + (x_nl + x_k) * {BF_US} / 1000.0' if bf else ''
        pred_b = f'x_db + x_k * x_bpl + (x_nl + x_k) * {IDX_BPR}{extra_b}'
        pred_ms = (f'x_k * x_upl / 1000.0 + coalesce(x_prev_ms * power((x_nl + x_k)::numeric / greatest(x_prev_n, 1), {EXPONENT_GUARD}),\n'
                   f'                                                      (x_nl + x_k) * {WIN_US} / 1000.0 + 300){extra_ms}')
        limit = LIMIT_MS
    return f"""    WHILE x_nl < {target} LOOP
      x_k := least({CHUNK}, {target} - x_nl);
      x_db := pg_catalog.pg_database_size(current_database());
      x_pred_b := {pred_b};
      x_pred_ms := {pred_ms};
      IF x_pred_b > {CAP_BYTES - MARGIN_BYTES} THEN
        x_g := x_g || jsonb_build_object('stop', 'size', 'at', x_nl, 'db_bytes', x_db, 'pred_bytes', round(x_pred_b));
        EXIT;
      END IF;
      IF extract(epoch FROM (clock_timestamp() - x_started)) * 1000 + x_pred_ms + {RESERVE_MS} > {limit} THEN
        x_g := x_g || jsonb_build_object('stop', 'time', 'at', x_nl, 'pred_ms', round(x_pred_ms));
        EXIT;
      END IF;
      x_need := ((x_syn + x_k - 1) * 5) / 13 + 1;
      x_t := clock_timestamp();
{msgs}{links}      GET DIAGNOSTICS x_n = ROW_COUNT;
      IF x_n <> x_k THEN
        RAISE EXCEPTION 'grow wrote % links, expected %', x_n, x_k;
      END IF;
      x_syn := x_syn + x_k;
      x_nl := x_nl + x_k;
      x_upl := greatest(extract(epoch FROM (clock_timestamp() - x_t)) * 1000000 / x_k, 1);
      x_bpl := greatest((pg_catalog.pg_database_size(current_database()) - x_db)::numeric / x_k, 100);
      x_g := x_g || jsonb_build_object('added', x_k, 'ms', {ms('x_t')}, 'us_per_link', round(x_upl, 1), 'bytes_per_link', round(x_bpl));
    END LOOP;
"""


def backfill_sql(call):
    """production's link indexes built on the copy, ANALYZE, then 120000's three statements timed (the UPDATE alone too)"""
    return f"""    -- production's link indexes before 130000, built on the copy (timed: part of the fixture, not of the backfill)
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'cbi1')};
    EXECUTE {lit(call, 'cbi2')};
    EXECUTE {lit(call, 'cbi3')};
    EXECUTE {lit(call, 'cbi4')};
    EXECUTE {lit(call, 'cbi5')};
    x_s := x_s || jsonb_build_object('link_indexes_ms', {ms('x_t')});
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'can')};
    EXECUTE {lit(call, 'cam')};
    x_s := x_s || jsonb_build_object('analyze_before_ms', {ms('x_t')});
    x_pred_ms := x_nl * {BF_US} / 1000.0 + coalesce(x_prev_ms * power(x_nl::numeric / greatest(x_prev_n, 1), {EXPONENT_GUARD}), x_nl * {WIN_US} / 1000.0 + 300);
    IF extract(epoch FROM (clock_timestamp() - x_started)) * 1000 + x_pred_ms + {RESERVE_MS} > {LIMIT_MS} THEN
      x_s := x_s || jsonb_build_object('backfill_skipped', true, 'why', 'time', 'pred_ms', round(x_pred_ms));
    ELSE
      -- 20261220120000 lines 41, 42-44 and 46-49 on the copy (names changed, INTO taken out); the time between them in the
      -- migration is plpgsql assignments only
      x_bf := pg_catalog.pg_stat_get_xact_tuples_updated('{COPY_L}'::regclass);
      x_bh := pg_catalog.pg_stat_get_xact_tuples_hot_updated('{COPY_L}'::regclass);
      x_s := x_s || jsonb_build_object('bf_heap_before', pg_catalog.pg_relation_size('{COPY_L}'), 'bf_indexes_before', pg_catalog.pg_indexes_size('{COPY_L}'),
        'bf_db_before', pg_catalog.pg_database_size(current_database()));
      x_w0 := pg_catalog.pg_current_wal_insert_lsn();
      x_a := clock_timestamp();
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'bq1')} INTO x_n, x_k;
      x_s := x_s || jsonb_build_object('bf_count_ms', {ms('x_t')}, 'bf_rows', x_n, 'bf_null_before', x_k);
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'bq2')};
      GET DIAGNOSTICS x_n = ROW_COUNT;
      x_s := x_s || jsonb_build_object('bf_update_ms', {ms('x_t')}, 'bf_updated', x_n,
        'bf_update_wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0));
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'bq3')} INTO x_n, x_k;
      x_s := x_s || jsonb_build_object('bf_check_ms', {ms('x_t')}, 'bf_null_after', x_n, 'bf_mismatched', x_k, 'bf_ms', {ms('x_a')},
        'bf_wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0),
        'bf_heap_after', pg_catalog.pg_relation_size('{COPY_L}'), 'bf_indexes_after', pg_catalog.pg_indexes_size('{COPY_L}'),
        'bf_db_after', pg_catalog.pg_database_size(current_database()),
        'bf_tuples_updated', pg_catalog.pg_stat_get_xact_tuples_updated('{COPY_L}'::regclass) - x_bf,
        'bf_hot_updated', pg_catalog.pg_stat_get_xact_tuples_hot_updated('{COPY_L}'::regclass) - x_bh);
    END IF;
"""


IDX_FLAGS = (f"(SELECT jsonb_build_object('indcheckxmin', x.indcheckxmin, 'indisvalid', x.indisvalid, 'indisready', x.indisready, "
             f"'indislive', x.indislive, 'pg_index_xmin', x.xmin::text, 'xact', pg_catalog.pg_current_xact_id_if_assigned()::text) "
             f"FROM pg_catalog.pg_index x WHERE x.indexrelid = pg_catalog.to_regclass('public.{COPY_IDX}'))")


def chunk_stage_sql(call, label, target):
    """c1, c2: the copy grown with the CHUNK_N[call] largest ids NULL; production's five link indexes; the plain state (sort index
    built on the INSERT-filled copy, its pg_index flags, the reader's page 1, the index dropped); the chunk statement and
    the zero-NULL check (20261220120000 lines 46-49), timed; then the 130000 window, the flags again, and the reader's
    page 1 before and after ANALYZE of the copies"""
    rd = lambda key, ind: (f"{ind}EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || x_rq INTO x_pt;\n{ind}x_plan := x_pt::jsonb;\n"
                           f"{ind}x_s := x_s || jsonb_build_object('{key}', {plan_summary('x_plan')});\n")
    return f"""    -- ---------------------------------------------------------------- stage {label}: the copy grown to {target} links, the {CHUNK_N[call]:,} largest ids with sort_at NULL;
    -- the plain state traced; one chunk of the split 20261220120000; the 130000 window and the trace again
    x_s := jsonb_build_object('label', '{label}', 'repeat', false); x_g := '[]'; x_a := clock_timestamp();
    SELECT t.id INTO x_thr FROM (SELECT md5('fx4271idx:l:' || gs.j)::uuid AS id FROM generate_series(1, {target}) AS gs(j) ORDER BY 1 DESC LIMIT {CHUNK_N[call]}) t ORDER BY t.id LIMIT 1;
{grow_loop(call, target, False)}    x_s := x_s || jsonb_build_object('grow', x_g, 'grow_ms', {ms('x_a')}, 'links', x_nl, 'synthetic_links', x_syn, 'synthetic_messages', x_gm);
    -- production's link indexes before 130000, built on the copy, and ANALYZE (part of the fixture)
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'cbi1')};
    EXECUTE {lit(call, 'cbi2')};
    EXECUTE {lit(call, 'cbi3')};
    EXECUTE {lit(call, 'cbi4')};
    EXECUTE {lit(call, 'cbi5')};
    x_s := x_s || jsonb_build_object('link_indexes_ms', {ms('x_t')});
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'can')};
    EXECUTE {lit(call, 'cam')};
    x_s := x_s || jsonb_build_object('analyze_before_ms', {ms('x_t')});
    -- the plain state: the sort index on the INSERT-filled copy (no row of it updated), its flags, the reader's page 1
    SELECT l.cloud_deal_id INTO x_deal FROM {COPY_L} l WHERE l.owner_user_id = {SYN_OWNER} AND l.removed_at IS NULL
     GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1;
    x_rq := replace(replace({lit(call, 'crq')}, '{{{{DEAL}}}}', quote_literal(x_deal) || '::uuid'), '{{{{UID}}}}', quote_literal({SYN_OWNER}) || '::uuid');
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'cpi')};
    x_s := x_s || jsonb_build_object('plain_index_ms', {ms('x_t')}, 'plain_flags', {IDX_FLAGS});
{rd('plain_reader', '    ')}    EXECUTE {lit(call, 'cu1')};
    x_pred_ms := x_nl * {C1_US} / 1000.0;
    IF extract(epoch FROM (clock_timestamp() - x_started)) * 1000 + x_pred_ms + {RESERVE_MS} > {C1_LIMIT_MS} THEN
      x_s := x_s || jsonb_build_object('skipped', true, 'why', 'time', 'pred_ms', round(x_pred_ms));
    ELSE
      -- the chunk: the count of 20261220120000 line 41, the chunk statement, the zero-NULL check of lines 46-49 (names changed)
      x_bf := pg_catalog.pg_stat_get_xact_tuples_updated('{COPY_L}'::regclass);
      x_bh := pg_catalog.pg_stat_get_xact_tuples_hot_updated('{COPY_L}'::regclass);
      x_s := x_s || jsonb_build_object('bf_heap_before', pg_catalog.pg_relation_size('{COPY_L}'), 'bf_indexes_before', pg_catalog.pg_indexes_size('{COPY_L}'),
        'bf_db_before', pg_catalog.pg_database_size(current_database()));
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'bq1')} INTO x_n, x_k;
      x_s := x_s || jsonb_build_object('bf_count_ms', {ms('x_t')}, 'bf_rows', x_n, 'bf_null_before', x_k);
      x_w0 := pg_catalog.pg_current_wal_insert_lsn();
      x_a := clock_timestamp();
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'cq')};
      GET DIAGNOSTICS x_n = ROW_COUNT;
      x_s := x_s || jsonb_build_object('bf_update_ms', {ms('x_t')}, 'bf_updated', x_n,
        'bf_update_wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0));
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'bq3')} INTO x_n, x_k;
      x_s := x_s || jsonb_build_object('bf_check_ms', {ms('x_t')}, 'bf_null_after', x_n, 'bf_mismatched', x_k, 'bf_ms', {ms('x_a')},
        'bf_wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0),
        'bf_heap_after', pg_catalog.pg_relation_size('{COPY_L}'), 'bf_indexes_after', pg_catalog.pg_indexes_size('{COPY_L}'),
        'bf_db_after', pg_catalog.pg_database_size(current_database()),
        'bf_tuples_updated', pg_catalog.pg_stat_get_xact_tuples_updated('{COPY_L}'::regclass) - x_bf,
        'bf_hot_updated', pg_catalog.pg_stat_get_xact_tuples_hot_updated('{COPY_L}'::regclass) - x_bh);
      x_db := pg_catalog.pg_database_size(current_database());
      IF x_db + x_nl * {IDX_BPR} > {CAP_BYTES - MARGIN_BYTES} THEN
        x_s := x_s || jsonb_build_object('skipped', true, 'why', 'size', 'db_bytes', x_db, 'pred_bytes', x_db + x_nl * {IDX_BPR});
      ELSE
        -- the 130000 window on the chunked copy (no vacuum), timed; its text is the migration's with the names changed
        x_t := clock_timestamp();
        EXECUTE {lit(call, 'cu1')};
        EXECUTE {lit(call, 'cu2')};
        x_s := x_s || jsonb_build_object('undo_ms', {ms('x_t')});
        x_w0 := pg_catalog.pg_current_wal_insert_lsn();
        x_a := clock_timestamp();
        x_t := clock_timestamp();
        EXECUTE {lit(call, 'cw1')};
        x_s := x_s || jsonb_build_object('notnull_ms', {ms('x_t')});
        x_t := clock_timestamp();
        EXECUTE {lit(call, 'cw2')};
        x_s := x_s || jsonb_build_object('index_ms', {ms('x_t')});
        x_q := {lit(call, 'cw3')};
        x_t := clock_timestamp();
        EXECUTE x_q INTO x_n;
        x_s := x_s || jsonb_build_object('recount_ms', {ms('x_t')}, 'recount', x_n);
        x_win := {ms('x_a')};
        x_s := x_s || jsonb_build_object('window_ms', x_win, 'wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0),
          'links_heap_bytes', pg_catalog.pg_relation_size('{COPY_L}'), 'msgs_heap_bytes', pg_catalog.pg_relation_size('{COPY_M}'),
          'index_bytes', pg_catalog.pg_relation_size(pg_catalog.to_regclass('public.{COPY_IDX}')),
          'index_def', pg_catalog.pg_get_indexdef(pg_catalog.to_regclass('public.{COPY_IDX}')), 'db_bytes', pg_catalog.pg_database_size(current_database()),
          'idx_flags', {IDX_FLAGS});
        -- outside the measured window: the reader's page 1 before ANALYZE, the recount's plan, ANALYZE of the copies only,
        -- the flags and the reader's page 1 again
{rd('reader_before', '        ')}        EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) ' || x_q INTO x_pt;
        x_plan := x_pt::jsonb;
        x_s := x_s || jsonb_build_object('recount_plan', {plan_summary('x_plan')});
        x_t := clock_timestamp();
        EXECUTE {lit(call, 'can')};
        EXECUTE {lit(call, 'cam')};
        x_s := x_s || jsonb_build_object('analyze_ms', {ms('x_t')}, 'idx_flags_analyzed', {IDX_FLAGS});
        EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) ' || x_q INTO x_pt;
        x_plan := x_pt::jsonb;
        x_s := x_s || jsonb_build_object('recount_plan_analyzed', {plan_summary('x_plan')});
{rd('reader', '        ')}        x_s := x_s || jsonb_build_object('msgs', (SELECT count(*) FROM {COPY_M}), 'links_live', (SELECT count(*) FROM {COPY_L} l WHERE l.removed_at IS NULL),
          'deals', (SELECT count(DISTINCT l.cloud_deal_id) FROM {COPY_L} l),
          'max_deal_links', (SELECT max(d.n) FROM (SELECT count(*) AS n FROM {COPY_L} l GROUP BY l.cloud_deal_id) d),
          'pairs_unique', (SELECT count(*) = count(DISTINCT (l.cloud_message_id, l.cloud_deal_id)) FROM {COPY_L} l),
          'links_width', (SELECT jsonb_build_object('sum_avg_width', sum(st.avg_width), 'null_weighted', round(sum(st.avg_width * (1 - st.null_frac))::numeric, 1), 'columns', count(*))
                            FROM pg_catalog.pg_stats st WHERE st.schemaname = 'public' AND st.tablename = 'idxprobe4271_links'),
          'msgs_width', (SELECT jsonb_build_object('sum_avg_width', sum(st.avg_width), 'null_weighted', round(sum(st.avg_width * (1 - st.null_frac))::numeric, 1), 'columns', count(*))
                           FROM pg_catalog.pg_stats st WHERE st.schemaname = 'public' AND st.tablename = 'idxprobe4271_msgs'));
      END IF;
    END IF;
    x_st := x_st || jsonb_build_array(x_s);
"""


FLAT_KEYS = [('t', 'Node Type'), ('rel', 'Relation Name'), ('idx', 'Index Name'), ('par', 'Parent Relationship'), ('sp', 'Subplan Name'),
             ('jt', 'Join Type'), ('ms', 'Actual Total Time'), ('rows', 'Actual Rows'), ('loops', 'Actual Loops'), ('rf', 'Rows Removed by Filter'),
             ('hit', 'Shared Hit Blocks'), ('read', 'Shared Read Blocks'), ('dirtied', 'Shared Dirtied Blocks'), ('sm', 'Sort Method'),
             ('mem', 'Peak Memory Usage'), ('cost', 'Total Cost'), ('est', 'Plan Rows')]


FLAT_KEYS_C4 = FLAT_KEYS + [('written', 'Shared Written Blocks'), ('wrec', 'WAL Records'), ('wfpi', 'WAL FPI'), ('wbytes', 'WAL Bytes')]


def flat_sql(var, into, flat_keys=None):
    """every plan node of EXPLAIN (FORMAT JSON) output `var` as one flat row: its path ('0', '0.1', ...: parent = path less its
    last part) and the FLAT_KEYS fields (times inclusive and per loop, as EXPLAIN gives them)"""
    keys = ', '.join(f"'{k}', z.n -> '{v}'" for k, v in (flat_keys or FLAT_KEYS))
    return (f"SELECT jsonb_agg(jsonb_strip_nulls(jsonb_build_object('p', z.p, {keys})) ORDER BY z.p){(' INTO ' + into) if into else ''}\n"
            f"            FROM (WITH RECURSIVE t(p, n) AS (SELECT '0'::text, {var} -> 0 -> 'Plan'\n"
            f"                                             UNION ALL\n"
            f"                                             SELECT t.p || '.' || (e.i - 1)::text, e.v FROM t CROSS JOIN LATERAL jsonb_array_elements(t.n -> 'Plans') WITH ORDINALITY AS e(v, i))\n"
            f"                  SELECT t.p, t.n FROM t) z;\n")


def shape_stage_sql(call, label, target):
    """c3: c2's copy (grown the same way, the CHUNK_N largest ids NULL, production's five link indexes, ANALYZE); then the runs
    of C3_RUNS in order, each in an inner block that ends in the RESTORE raise, so the NULL state is back for the next run.
    Before each run: its time and size guards and the restore count; in it: (a)'s index for run a, the shape's plan
    (EXPLAIN without ANALYZE), the run timed (or EXPLAIN ANALYZE for current-explain), rows updated, WAL, block counters."""
    nruns = len(C3_RUNS)
    names = ', '.join(f"'{r}'" for r, _, _ in C3_RUNS)
    texts = ', '.join('x_cur' if t == 'cq' else lit(call, t) for _, t, _ in C3_RUNS)
    ix = f"pg_catalog.to_regclass('public.{C3_IDX_NAME}')"
    counters = lambda sfx: (f"pg_catalog.pg_stat_get_xact_tuples_updated('{COPY_L}'::regclass){sfx[0]}, pg_catalog.pg_stat_get_xact_tuples_hot_updated('{COPY_L}'::regclass){sfx[1]},\n"
                            f"            pg_catalog.pg_stat_get_xact_blocks_fetched('{COPY_L}'::regclass){sfx[2]}, pg_catalog.pg_stat_get_xact_blocks_hit('{COPY_L}'::regclass){sfx[3]},\n"
                            f"            pg_catalog.pg_stat_get_xact_blocks_fetched('{COPY_M}'::regclass){sfx[4]}, pg_catalog.pg_stat_get_xact_blocks_hit('{COPY_M}'::regclass){sfx[5]}")
    return f"""    -- ---------------------------------------------------------------- stage {label}: c2's copy grown to {target} links, the {CHUNK_N[call]:,} largest ids with sort_at NULL;
    -- then {nruns} runs of the chunk statement's shapes, each undone by its inner block's raise
    x_s := jsonb_build_object('label', '{label}', 'repeat', false); x_g := '[]'; x_a := clock_timestamp();
    SELECT t.id INTO x_thr FROM (SELECT md5('fx4271idx:l:' || gs.j)::uuid AS id FROM generate_series(1, {target}) AS gs(j) ORDER BY 1 DESC LIMIT {CHUNK_N[call]}) t ORDER BY t.id LIMIT 1;
{grow_loop(call, target, False)}    x_s := x_s || jsonb_build_object('grow', x_g, 'grow_ms', {ms('x_a')}, 'links', x_nl, 'synthetic_links', x_syn, 'synthetic_messages', x_gm);
    -- production's link indexes before 130000, built on the copy, and ANALYZE (part of the fixture)
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'cbi1')};
    EXECUTE {lit(call, 'cbi2')};
    EXECUTE {lit(call, 'cbi3')};
    EXECUTE {lit(call, 'cbi4')};
    EXECUTE {lit(call, 'cbi5')};
    x_s := x_s || jsonb_build_object('link_indexes_ms', {ms('x_t')});
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'can')};
    EXECUTE {lit(call, 'cam')};
    x_s := x_s || jsonb_build_object('analyze_before_ms', {ms('x_t')}, 'msgs', (SELECT count(*) FROM {COPY_M}),
      'jit', jsonb_build_object('jit', current_setting('jit'), 'jit_above_cost', current_setting('jit_above_cost'),
        'jit_inline_above_cost', current_setting('jit_inline_above_cost'), 'jit_optimize_above_cost', current_setting('jit_optimize_above_cost')),
      'heap_bytes', pg_catalog.pg_relation_size('{COPY_L}'), 'indexes_bytes', pg_catalog.pg_indexes_size('{COPY_L}'), 'db_bytes', pg_catalog.pg_database_size(current_database()));
    -- the runs: the restore count (20261220120000 line 41 on the copy), CURRENT (c2's statement), the shapes
    x_cnt := {lit(call, 'bq1')};
    x_cur := {lit(call, 'cq')};
    x_names := ARRAY[{names}];
    x_texts := ARRAY[{texts}];
    FOR x_i IN 1 .. {nruns} LOOP
      x_r := jsonb_build_object('i', x_i, 'run', x_names[x_i]);
      -- time: this run, and the last CURRENT unless this is it, before {C1_LIMIT_MS} ms less {RESERVE_MS} for the answer
      x_pred_ms := coalesce(x_cur_ms, {C3_RUN0_MS}) * CASE WHEN x_names[x_i] = 'current-explain' THEN {C3_EXPLAIN_X} ELSE {C3_RUN_X} END
                   + CASE WHEN x_names[x_i] = 'a' THEN {C3_IDX_MS} ELSE 0 END + CASE WHEN x_i < {nruns} THEN coalesce(x_cur_ms, {C3_RUN0_MS}) * {C3_RUN_X} ELSE 0 END;
      -- size: this run and the last CURRENT at {C3_RUN_BPR} B a chunk link ({C3_RUN_B:,} B a run), plus (a)'s index, under the guard
      x_db := pg_catalog.pg_database_size(current_database());
      x_pred_b := x_db + {C3_RUN_B} * CASE WHEN x_i < {nruns} THEN 2 ELSE 1 END + CASE WHEN x_names[x_i] = 'a' THEN {C3_IDX_B} ELSE 0 END;
      x_r := x_r || jsonb_build_object('elapsed_ms', {ms('x_started')}, 'pred_ms', round(x_pred_ms), 'db_bytes', x_db,
        'heap_bytes', pg_catalog.pg_relation_size('{COPY_L}'), 'indexes_bytes', pg_catalog.pg_indexes_size('{COPY_L}'));
      IF extract(epoch FROM (clock_timestamp() - x_started)) * 1000 + x_pred_ms + {RESERVE_MS} > {C1_LIMIT_MS} THEN
        x_r := x_r || jsonb_build_object('skipped', true, 'why', 'time');
      ELSIF x_pred_b > {CAP_BYTES - MARGIN_BYTES} THEN
        x_r := x_r || jsonb_build_object('skipped', true, 'why', 'size', 'pred_bytes', round(x_pred_b));
      ELSE
        EXECUTE x_cnt INTO x_n, x_k;
        x_r := x_r || jsonb_build_object('rows_before', x_n, 'null_before', x_k);
        BEGIN
          IF x_names[x_i] = 'a' THEN
            x_t := clock_timestamp();
            EXECUTE {lit(call, 'c3i')};
            x_r := x_r || jsonb_build_object('index_ms', {ms('x_t')}, 'index_bytes', pg_catalog.pg_relation_size({ix}),
              'index_flags', (SELECT jsonb_build_object('indcheckxmin', x.indcheckxmin, 'indisvalid', x.indisvalid, 'indisready', x.indisready) FROM pg_catalog.pg_index x WHERE x.indexrelid = {ix}));
          END IF;
          EXECUTE 'EXPLAIN (FORMAT JSON) ' || x_texts[x_i] INTO x_pt;
          x_plan := x_pt::jsonb;
          x_r := x_r || jsonb_build_object('plan', jsonb_build_object('nodes', (SELECT jsonb_agg(DISTINCT v.x) FROM jsonb_path_query(x_plan, 'strict $.**."Node Type"') v(x)),
            'indexes', (SELECT coalesce(jsonb_agg(DISTINCT v.x), '[]'::jsonb) FROM jsonb_path_query(x_plan, 'strict $.**."Index Name"') v(x)),
            'cost', x_plan -> 0 -> 'Plan' -> 'Total Cost'));
          SELECT {counters(('', '', '', '', '', ''))}
            INTO x_up0, x_hot0, x_f0, x_h0, x_mf0, x_mh0;
          x_w0 := pg_catalog.pg_current_wal_insert_lsn();
          x_t := clock_timestamp();
          IF x_names[x_i] = 'current-explain' THEN
            EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || x_texts[x_i] INTO x_pt;
            x_r := x_r || jsonb_build_object('ms', {ms('x_t')});
            x_plan := x_pt::jsonb;
            {flat_sql('x_plan', 'x_flat')}            x_r := x_r || jsonb_build_object('explain', jsonb_build_object('top', (x_plan -> 0) - 'Plan', 'nodes', x_flat));
          ELSE
            EXECUTE x_texts[x_i];
            GET DIAGNOSTICS x_n = ROW_COUNT;
            x_r := x_r || jsonb_build_object('ms', {ms('x_t')}, 'row_count', x_n);
          END IF;
          x_r := x_r || jsonb_build_object('wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0));
          SELECT {counters((' - x_up0', ' - x_hot0', ' - x_f0', ' - x_h0', ' - x_mf0', ' - x_mh0'))}
            INTO x_up0, x_hot0, x_f0, x_h0, x_mf0, x_mh0;
          x_r := x_r || jsonb_build_object('updated', x_up0, 'hot', x_hot0, 'links_fetched', x_f0, 'links_hit', x_h0, 'msgs_fetched', x_mf0, 'msgs_hit', x_mh0);
          RAISE EXCEPTION '{RESTORE}';
        EXCEPTION WHEN OTHERS THEN
          GET STACKED DIAGNOSTICS x_e_state = RETURNED_SQLSTATE, x_e_msg = MESSAGE_TEXT, x_e_ctx = PG_EXCEPTION_CONTEXT;
          IF x_e_msg IS DISTINCT FROM '{RESTORE}' THEN
            x_r := x_r || jsonb_build_object('err', x_e_state || ' ' || left(x_e_msg, 300), 'context', left(x_e_ctx, 300));
          END IF;
        END;
        x_r := x_r || jsonb_build_object('index_gone', {ix} IS NULL);
        IF x_i = 1 AND x_r ? 'ms' AND NOT x_r ? 'err' THEN
          x_cur_ms := (x_r ->> 'ms')::numeric;
        END IF;
      END IF;
      x_runs := x_runs || jsonb_build_array(x_r);
    END LOOP;
    EXECUTE x_cnt INTO x_n, x_k;
    x_s := x_s || jsonb_build_object('runs', x_runs, 'rows_after', x_n, 'null_after', x_k, 'db_bytes_after', pg_catalog.pg_database_size(current_database()),
      'heap_bytes_after', pg_catalog.pg_relation_size('{COPY_L}'), 'indexes_bytes_after', pg_catalog.pg_indexes_size('{COPY_L}'));
    x_st := x_st || jsonb_build_array(x_s);
"""


C5_AFTER = (f",\n          'heap_bytes_after', pg_catalog.pg_relation_size('{COPY_L}'), 'indexes_bytes_after', pg_catalog.pg_indexes_size('{COPY_L}')")


def c4_stage_sql(call, label, target):
    """c4: c3's fixture with 30,000 NULL; the page counts; four chunks of shape b that accumulate (no undo, no inner block:
    the chunks run as c1/c2's chunk did, inside the main block only). Chunk 1 and chunk 3 under EXPLAIN (ANALYZE, BUFFERS,
    WAL, FORMAT JSON), chunks 2 and 4 plain; the NULL count before and after each; then the zero-NULL check, timed.
    The stage is written into x_st after every chunk, so an error later keeps what was measured."""
    bs = "current_setting('block_size')::int"
    counters = lambda sfx: (f"pg_catalog.pg_stat_get_xact_tuples_updated('{COPY_L}'::regclass){sfx[0]}, pg_catalog.pg_stat_get_xact_tuples_hot_updated('{COPY_L}'::regclass){sfx[1]},\n"
                            f"            pg_catalog.pg_stat_get_xact_blocks_fetched('{COPY_L}'::regclass){sfx[2]}, pg_catalog.pg_stat_get_xact_blocks_hit('{COPY_L}'::regclass){sfx[3]},\n"
                            f"            pg_catalog.pg_stat_get_xact_blocks_fetched('{COPY_M}'::regclass){sfx[4]}, pg_catalog.pg_stat_get_xact_blocks_hit('{COPY_M}'::regclass){sfx[5]}")
    cfg = C4_CFG[call]
    modes = ', '.join(f"'{m}'" for m in cfg['modes'])
    pred_one = f"(CASE WHEN x_cur_ms IS NULL THEN {C4_RUN0_MS} ELSE x_cur_ms * {C4_WARM_X} END)"
    return f"""    -- ---------------------------------------------------------------- stage {label}: the copy grown to {target} links, the {CHUNK_N[call]:,} largest ids with sort_at NULL;
    -- then {C4_CHUNKS} chunks of shape b that are NOT undone (the NULL count falls {cfg['null']:,} -> 0), then the zero-NULL check
    x_s := jsonb_build_object('label', '{label}', 'repeat', false); x_g := '[]'; x_a := clock_timestamp();
    SELECT t.id INTO x_thr FROM (SELECT md5('fx4271idx:l:' || gs.j)::uuid AS id FROM generate_series(1, {target}) AS gs(j) ORDER BY 1 DESC LIMIT {CHUNK_N[call]}) t ORDER BY t.id LIMIT 1;
{grow_loop(call, target, False)}    x_s := x_s || jsonb_build_object('grow', x_g, 'grow_ms', {ms('x_a')}, 'links', x_nl, 'synthetic_links', x_syn, 'synthetic_messages', x_gm);
    -- production's link indexes before 130000, built on the copy, and ANALYZE (part of the fixture)
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'cbi1')};
    EXECUTE {lit(call, 'cbi2')};
    EXECUTE {lit(call, 'cbi3')};
    EXECUTE {lit(call, 'cbi4')};
    EXECUTE {lit(call, 'cbi5')};
    x_s := x_s || jsonb_build_object('link_indexes_ms', {ms('x_t')});
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'can')};
    EXECUTE {lit(call, 'cam')};
    -- the copies' page counts before chunk 1{' (the FIRST-TOUCH line compares chunk 1' + chr(39) + 's dirtied blocks with them)' if call == 'c4' else ''}
    x_s := x_s || jsonb_build_object('analyze_before_ms', {ms('x_t')}, 'msgs', (SELECT count(*) FROM {COPY_M}),
      'jit', jsonb_build_object('jit', current_setting('jit'), 'jit_above_cost', current_setting('jit_above_cost')),
      'block_size', {bs}, 'links_pages', pg_catalog.pg_relation_size('{COPY_L}') / {bs}, 'links_index_pages', pg_catalog.pg_indexes_size('{COPY_L}') / {bs},
      'msgs_pages', pg_catalog.pg_relation_size('{COPY_M}') / {bs}, 'msgs_index_pages', pg_catalog.pg_indexes_size('{COPY_M}') / {bs},
      'heap_bytes', pg_catalog.pg_relation_size('{COPY_L}'), 'indexes_bytes', pg_catalog.pg_indexes_size('{COPY_L}'), 'db_bytes', pg_catalog.pg_database_size(current_database()));
    x_cnt := {lit(call, 'bq1')};
    x_cur := {lit(call, cfg['tag'])};
    x_names := ARRAY[{modes}];
    x_stop := false;
    FOR x_i IN 1 .. {C4_CHUNKS} LOOP
      x_mode := x_names[x_i];
      x_r := jsonb_build_object('chunk', x_i, 'mode', x_mode);
      -- time: this chunk, the chunks after it and the check, before {C1_LIMIT_MS} ms less {RESERVE_MS} for the answer; chunk 3 runs plain
      -- if its instrumented prediction does not fit (the answer says so)
      x_pred_ms := {pred_one} * CASE WHEN x_mode = 'plain' THEN 1 ELSE {C3_EXPLAIN_X} END + ({C4_CHUNKS} - x_i) * {pred_one} + {C4_CHECK_MS};
      IF x_i = 3 AND extract(epoch FROM (clock_timestamp() - x_started)) * 1000 + x_pred_ms + {RESERVE_MS} > {C1_LIMIT_MS} THEN
        x_mode := 'plain';
        x_r := x_r || jsonb_build_object('mode', 'plain', 'instrument_dropped', 'time');
        x_pred_ms := {pred_one} + ({C4_CHUNKS} - x_i) * {pred_one} + {C4_CHECK_MS};
      END IF;
      -- size: this chunk at {C3_RUN_BPR} B a chunk link ({cfg['run_b']:,} B), under the guard
      x_db := pg_catalog.pg_database_size(current_database());
      x_pred_b := x_db + {cfg['run_b']};
      x_r := x_r || jsonb_build_object('elapsed_ms', {ms('x_started')}, 'pred_ms', round(x_pred_ms), 'db_bytes', x_db,
        'heap_bytes', pg_catalog.pg_relation_size('{COPY_L}'), 'indexes_bytes', pg_catalog.pg_indexes_size('{COPY_L}'));
      IF x_stop THEN
        x_r := x_r || jsonb_build_object('skipped', true, 'why', 'an earlier chunk was skipped');
      ELSIF extract(epoch FROM (clock_timestamp() - x_started)) * 1000 + x_pred_ms + {RESERVE_MS} > {C1_LIMIT_MS} THEN
        x_r := x_r || jsonb_build_object('skipped', true, 'why', 'time');
        x_stop := true;
      ELSIF x_pred_b > {CAP_BYTES - MARGIN_BYTES} THEN
        x_r := x_r || jsonb_build_object('skipped', true, 'why', 'size', 'pred_bytes', round(x_pred_b));
        x_stop := true;
      ELSE
        EXECUTE x_cnt INTO x_n, x_k;
        x_r := x_r || jsonb_build_object('rows_before', x_n, 'null_before', x_k);
        SELECT {counters(('', '', '', '', '', ''))}
          INTO x_up0, x_hot0, x_f0, x_h0, x_mf0, x_mh0;
        x_w0 := pg_catalog.pg_current_wal_insert_lsn();
        x_t := clock_timestamp();
        IF x_mode = 'plain' THEN
          EXECUTE x_cur;
          GET DIAGNOSTICS x_n = ROW_COUNT;
          x_r := x_r || jsonb_build_object('ms', {ms('x_t')}, 'row_count', x_n);
        ELSE
          EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON) ' || x_cur INTO x_pt;
          x_r := x_r || jsonb_build_object('ms', {ms('x_t')});
          x_plan := x_pt::jsonb;
          {flat_sql('x_plan', 'x_flat', FLAT_KEYS_C4)}          x_r := x_r || jsonb_build_object('explain', jsonb_build_object('top', (x_plan -> 0) - 'Plan', 'nodes', x_flat));
        END IF;
        x_r := x_r || jsonb_build_object('wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0));
        SELECT {counters((' - x_up0', ' - x_hot0', ' - x_f0', ' - x_h0', ' - x_mf0', ' - x_mh0'))}
          INTO x_up0, x_hot0, x_f0, x_h0, x_mf0, x_mh0;
        x_r := x_r || jsonb_build_object('updated', x_up0, 'hot', x_hot0, 'links_fetched', x_f0, 'links_hit', x_h0, 'msgs_fetched', x_mf0, 'msgs_hit', x_mh0);
        EXECUTE x_cnt INTO x_n, x_k;
        x_r := x_r || jsonb_build_object('rows_after', x_n, 'null_after', x_k{C5_AFTER if call == 'c5' else ''});
        IF x_i = 2 THEN
          x_cur_ms := (x_r ->> 'ms')::numeric;
        END IF;
      END IF;
      x_runs := x_runs || jsonb_build_array(x_r);
      x_st := jsonb_build_array(x_s || jsonb_build_object('chunks', x_runs, 'partial', true));
    END LOOP;
    -- the zero-NULL check of 20261220120000 lines 46-49 (names changed): the last request's extra, timed
    IF NOT x_stop THEN
      x_t := clock_timestamp();
      EXECUTE {lit(call, 'bq3')} INTO x_n, x_k;
      x_s := x_s || jsonb_build_object('check_ms', {ms('x_t')}, 'check_null', x_n, 'check_mismatched', x_k);
    END IF;
    x_s := x_s || jsonb_build_object('chunks', x_runs, 'db_bytes_after', pg_catalog.pg_database_size(current_database()),
      'heap_bytes_after', pg_catalog.pg_relation_size('{COPY_L}'), 'indexes_bytes_after', pg_catalog.pg_indexes_size('{COPY_L}'));
    x_st := jsonb_build_array(x_s);
"""


def stage_sql(call, label, target, repeat):
    if call in C4_CALLS:
        return c4_stage_sql(call, label, target)
    if call in SHAPE_CALLS:
        return shape_stage_sql(call, label, target)
    if call in CHUNK_CALLS:
        return chunk_stage_sql(call, label, target)
    bf = call in BACKFILL_CALLS
    grow = '' if repeat else grow_loop(call, target, bf)
    what = (' (the window again, no growth)' if repeat else
            f': the copy grown to {target} links with sort_at NULL, then 20261220120000, then the 130000 window on the bloated heap' if bf
            else f': the copy grown to {target} links')
    return f"""    -- ---------------------------------------------------------------- stage {label}{what}
    x_s := jsonb_build_object('label', '{label}', 'repeat', {str(repeat).lower()}); x_g := '[]'; x_a := clock_timestamp();
{grow}    x_s := x_s || jsonb_build_object('grow', x_g, 'grow_ms', {ms('x_a')}, 'links', x_nl, 'synthetic_links', x_syn, 'synthetic_messages', x_gm);
{backfill_sql(call) if bf else ''}    x_pred_ms := coalesce(x_prev_ms * power(x_nl::numeric / greatest(x_prev_n, 1), {EXPONENT_GUARD}), x_nl * {WIN_US} / 1000.0 + 300);
    x_db := pg_catalog.pg_database_size(current_database());
    IF extract(epoch FROM (clock_timestamp() - x_started)) * 1000 + x_pred_ms + {RESERVE_MS} > {LIMIT_MS} THEN
      x_s := x_s || jsonb_build_object('skipped', true, 'why', 'time', 'pred_ms', round(x_pred_ms));
    ELSIF x_db + x_nl * {IDX_BPR} > {CAP_BYTES - MARGIN_BYTES} THEN
      x_s := x_s || jsonb_build_object('skipped', true, 'why', 'size', 'db_bytes', x_db, 'pred_bytes', x_db + x_nl * {IDX_BPR});
    ELSE
{window_sql(call)}    END IF;
    x_st := x_st || jsonb_build_array(x_s);
"""


def head(call):
    st = ', '.join(f'{l} ({t})' for l, t, _ in STAGES[call])
    return f"""-- (generated by {REL}/probe_idx.py; do not hand-edit). Many statements sent as one call (one transaction). Ends in RAISE: nothing persists.
-- A call that answers HTTP 200 COMMITTED: stop and report.
-- BACKLOG-4271 lock timing of migration 20261220130000, call {call} (send order s0, m1, m2; stop unless s0 is OK). Expected {EXPECTED_S[call]} s.
-- Needs: 20261220130000 applied and kept. Writes only {COPY_L} and {COPY_M} (created in this call, removed at rollback).
-- {'Real run: ACCESS EXCLUSIVE on public.cloud_message_links for about the window at the test database size (see README). ' if REAL_RUN[call] else 'No lock stronger than ACCESS SHARE on any real table. '}Stages: {st}.
-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I probe_idx.py judge <saved answers>
SET LOCAL statement_timeout = '{TIMEOUT}';
SET LOCAL lock_timeout = '3s';
SET LOCAL idle_in_transaction_session_timeout = '60s';
"""


C3_DECLARE = ('  x_thr uuid; x_cnt text; x_cur text; x_names text[]; x_texts text[]; x_i integer; x_r jsonb; x_runs jsonb := \'[]\'; x_cur_ms numeric;\n'
              '  x_flat jsonb; x_up0 bigint; x_hot0 bigint; x_f0 bigint; x_h0 bigint; x_mf0 bigint; x_mh0 bigint;\n')


C4_DECLARE = C3_DECLARE + '  x_mode text; x_stop boolean;\n'


def main_block(call):
    stages = ''.join(stage_sql(call, l, t, r) for l, t, r in STAGES[call])
    return f"""DO $probe$
DECLARE
  x_ans jsonb := '{{}}'; x_meta jsonb := jsonb_build_object('call', '{call}'); x_err text; x_fin text; x_started timestamptz := clock_timestamp();
  x_t timestamptz; x_a timestamptz; x_lk timestamptz; x_w0 pg_lsn; x_n bigint; x_k bigint; x_q text; x_pt text; x_plan jsonb; x_rr jsonb := '{{}}';
  x_st jsonb := '[]'; x_s jsonb; x_g jsonb; x_ts jsonb; x_real bigint := 0; x_nl bigint := 0; x_syn bigint := 0; x_gm bigint := 0; x_need bigint;
  x_db bigint; x_bpl numeric := {BPL0}; x_upl numeric := {UPL0}; x_prev_n numeric; x_prev_ms numeric; x_pred_b numeric; x_pred_ms numeric;
  x_bf bigint; x_bh bigint; x_win numeric; x_deal uuid; x_uid uuid; x_copied bigint := 0; x_skip boolean := false; x_e_state text; x_e_msg text; x_e_ctx text;
{'  x_thr uuid; x_rq text;' + chr(10) if call in CHUNK_CALLS else ''}{C3_DECLARE if call in SHAPE_CALLS else ''}{C4_DECLARE if call in C4_CALLS else ''}BEGIN
  -- the measurement code runs in a block whose error is recorded (main_err); a statement timeout is not caught
  BEGIN
    SELECT count(*) INTO x_real FROM public.cloud_message_links;
    x_meta := x_meta || jsonb_build_object('probe', '4271-idx', 'server_version_num', current_setting('server_version_num')::int,
      'settings', jsonb_build_object('maintenance_work_mem', current_setting('maintenance_work_mem'),
        'max_parallel_maintenance_workers', current_setting('max_parallel_maintenance_workers'), 'max_parallel_workers', current_setting('max_parallel_workers'),
        'min_parallel_table_scan_size', current_setting('min_parallel_table_scan_size'), 'work_mem', current_setting('work_mem'),
        'shared_buffers', current_setting('shared_buffers'), 'wal_level', current_setting('wal_level'), 'statement_timeout', current_setting('statement_timeout'),
        'lock_timeout', current_setting('lock_timeout')),
      'ledger', (SELECT coalesce(jsonb_agg(m.version ORDER BY m.version), '[]'::jsonb) FROM supabase_migrations.schema_migrations m WHERE m.version >= '20261220100000'),
      'reader_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{READER_SIG}')),
      'reader7_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{READER7_SIG}')),
      'index_def', pg_catalog.pg_get_indexdef(pg_catalog.to_regclass('public.{REAL_IDX}')),
      'sort_at_not_null', (SELECT a.attnotnull FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_message_links'::regclass AND a.attname = 'sort_at' AND NOT a.attisdropped),
      'copies_absent', pg_catalog.to_regclass('{COPY_L}') IS NULL AND pg_catalog.to_regclass('{COPY_M}') IS NULL,
      'real', jsonb_build_object('links', x_real, 'links_live', (SELECT count(*) FROM public.cloud_message_links l WHERE l.removed_at IS NULL),
        'messages', (SELECT count(*) FROM public.cloud_messages), 'deals', (SELECT count(DISTINCT l.cloud_deal_id) FROM public.cloud_message_links l),
        'links_heap_bytes', pg_catalog.pg_relation_size('public.cloud_message_links'), 'messages_heap_bytes', pg_catalog.pg_relation_size('public.cloud_messages'),
        'links_dead', (SELECT s.n_dead_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = 'public.cloud_message_links'::regclass)),
      'db_bytes_start', pg_catalog.pg_database_size(current_database()));
    IF (x_meta -> 'ledger') ? '20261220130000' IS NOT TRUE
       OR x_meta ->> 'index_def' IS NULL OR (x_meta ->> 'sort_at_not_null')::boolean IS NOT TRUE OR (x_meta ->> 'copies_absent')::boolean IS NOT TRUE THEN
      RAISE EXCEPTION 'REFUSED: the database is not at the state after 20261220130000, or an idxprobe4271 table exists';
    END IF;
{TIMEOUT_REFUSAL}{FORCE_SERIAL}{real_run(call) if REAL_RUN[call] else ''}    -- ---------------------------------------------------------------- the copies: created here, loaded with the real rows
    x_t := clock_timestamp();
    EXECUTE {lit(call, 'cc1')};
    EXECUTE {lit(call, 'cc2')};
    -- the real rows are copied only if the database stays under the size limit with them (heap and TOAST of both
    -- tables, and a messages primary key); otherwise the copies start empty and the answer says so
    x_skip := pg_catalog.pg_database_size(current_database()) + pg_catalog.pg_table_size('public.cloud_message_links')
              + pg_catalog.pg_table_size('public.cloud_messages') + coalesce(pg_catalog.pg_relation_size(pg_catalog.to_regclass('public.cloud_messages_pkey')), 0) > {CAP_BYTES - MARGIN_BYTES};
    IF NOT x_skip THEN
      INSERT INTO {COPY_M} SELECT * FROM public.cloud_messages;
      INSERT INTO {COPY_L} SELECT * FROM public.cloud_message_links;
      GET DIAGNOSTICS x_nl = ROW_COUNT;
    END IF;
    x_copied := x_nl;
    EXECUTE {lit(call, 'cc3')};
{f"    EXECUTE {lit(call, 'cbn')};{chr(10)}" if call in FIXTURE_CALLS + NEW_FIX else ''}    x_ans := x_ans || jsonb_build_object('copy_load', jsonb_build_object('links', x_nl, 'real_rows_skipped_for_size', x_skip, 'ms', {ms('x_t')},
      'not_null_copied', (SELECT a.attnotnull FROM pg_catalog.pg_attribute a WHERE a.attrelid = '{COPY_L}'::regclass AND a.attname = 'sort_at' AND NOT a.attisdropped)));
{stages}    x_ans := x_ans || jsonb_build_object('stages', x_st, 'writes', (SELECT coalesce(jsonb_object_agg(xs.schemaname::text || '.' || xs.relname::text,
        jsonb_build_object('ins', xs.n_tup_ins, 'upd', xs.n_tup_upd, 'del', xs.n_tup_del)), '{{}}'::jsonb)
        FROM pg_catalog.pg_stat_xact_user_tables xs WHERE xs.schemaname::text NOT LIKE 'pg\\_temp%' AND xs.n_tup_ins + xs.n_tup_upd + xs.n_tup_del > 0),
      'db_bytes_end', pg_catalog.pg_database_size(current_database()));
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS x_e_state = RETURNED_SQLSTATE, x_e_msg = MESSAGE_TEXT, x_e_ctx = PG_EXCEPTION_CONTEXT;
    x_err := 'ERROR ' || x_e_state || ' ' || left(x_e_msg, 300) || ' / ' || left(x_e_ctx, 300);
    x_ans := x_ans || jsonb_build_object('stages', x_st);
  END;
  BEGIN
    x_fin := (jsonb_build_object('meta', x_meta || jsonb_build_object('total_s', round(extract(epoch FROM (clock_timestamp() - x_started))::numeric, 3)),
                                 'main_err', x_err) || x_ans)::text;
  EXCEPTION WHEN OTHERS THEN
    x_fin := jsonb_build_object('meta', jsonb_build_object('call', '{call}'), 'main_err', 'answer assembly: ' || SQLERRM)::text;
  END;
  RAISE EXCEPTION '{MARK} %', x_fin;
END
$probe$;
"""


STAGE_TAGS = {'cu1', 'cu2', 'cw1', 'cw2', 'cw3', 'can', 'cam', 'crq'}   # once per stage (can, cam twice in a backfill stage)
TIMEOUT_REFUSAL = f"""    IF current_setting('lock_timeout') IS DISTINCT FROM '3s' OR current_setting('statement_timeout') IS DISTINCT FROM '{TIMEOUT}' THEN
      RAISE EXCEPTION 'REFUSED: lock_timeout is % and statement_timeout is %, not 3s and {TIMEOUT}', current_setting('lock_timeout'), current_setting('statement_timeout');
    END IF;
"""
# production builds the index serially (maintenance_work_mem 32MB, one maintenance worker): the call builds serially too
FORCE_SERIAL = f"""    SET LOCAL max_parallel_maintenance_workers = 0;
    SET LOCAL maintenance_work_mem = '{PROD_MWM}';
    x_meta := x_meta || jsonb_build_object('settings_forced', jsonb_build_object('max_parallel_maintenance_workers',
      current_setting('max_parallel_maintenance_workers'), 'maintenance_work_mem', current_setting('maintenance_work_mem')));
"""
FORCE_LINES = ['SET LOCAL max_parallel_maintenance_workers = 0;', f"SET LOCAL maintenance_work_mem = '{PROD_MWM}';"]
ANSWER_END = f"  RAISE EXCEPTION '{MARK} %', x_fin;\nEND\n$probe$;"


def probe_text(call):
    return head(call) + GUARD + main_block(call)


def probe_texts():
    return {c: probe_text(c) for c in CALLS}


# ------------------------------------------------------------------------------------------------ static rules
FORBIDDEN = [r'\bdblink\b', r'\bpg_notify\b', r'\bNOTIFY\b', r'\bLISTEN\b', r'\bcron\.', r'\bnet\.', r'\bhttp_\w+\(', r'\bCOPY\b',
             r'\bpg_sleep\b', r'\bTRUNCATE\b', r'\bVACUUM\b', r'\bCLUSTER\b', r'\bREINDEX\b', r'\blo_\w+\(', r'\bpg_terminate_backend\b',
             r'\bpg_cancel_backend\b', r'\bALTER\s+SYSTEM\b', r'\bSAVEPOINT\b', r'\bROLLBACK\b', r'\bPREPARE\s+TRANSACTION\b', r'\bstorage\.\w+\(',
             r'\bpg_advisory\w*\(', r'\bsession_replication_role\b']
LIT_RE = re.compile(r'\$([a-z][a-z0-9]*)\$(.*?)\$\1\$', re.S)


def own(text):
    """the call's own text: the manifest literals of the main block blanked, full-line comments dropped"""
    i = text.find('DO $probe$') + len('DO $probe$')
    j = text.rfind('$probe$')
    t = text[:i] + LIT_RE.sub("''", text[i:j]) + text[j:]
    return '\n'.join('' if l.lstrip().startswith('--') else l for l in t.split('\n'))


LAYOUT_REL = 'supabase/migrations/20261203100000_backlog_4271_message_layout.sql'
LAYOUT = open(os.path.join(REPO, LAYOUT_REL), encoding='utf-8').read()


def uuid_columns():
    """the uuid-typed columns of public.cloud_messages and public.cloud_message_links, read from the migration that creates them"""
    cols = set()
    for t in ('cloud_messages', 'cloud_message_links'):
        a = LAYOUT.index(f'CREATE TABLE IF NOT EXISTS public.{t} (')
        blk = LAYOUT[a:LAYOUT.index('\n);', a)]
        cols |= set(re.findall(r'^\s+([a-z_0-9]+)\s+uuid\b', blk, re.M))
    return cols


UUID_COLS = uuid_columns()
assert {'id', 'owner_user_id', 'cloud_message_id', 'cloud_deal_id'} <= UUID_COLS, UUID_COLS
NO_UUID_AGG = re.compile(r'\b(min|max|avg|sum)\s*\(', re.I)


def uuid_aggregates(text):
    """PostgreSQL has no min/max/avg/sum for uuid. Flags such a call whose argument is a bare uuid column, or contains
    ::uuid (no ::text cast). A subquery alias that carries a uuid under another name is not seen: see the README"""
    out = []
    for m in NO_UUID_AGG.finditer(text):
        i, depth = m.end(), 1
        while i < len(text) and depth:
            depth += {'(': 1, ')': -1}.get(text[i], 0)
            i += 1
        arg = text[m.end():i - 1]
        bare = re.fullmatch(r'\s*(?:distinct\s+)?(?:[a-z_0-9]+\.)?([a-z_0-9]+)\s*', arg, re.I)
        if '::text' not in arg and ((bare and bare.group(1) in UUID_COLS) or re.search(r'::uuid\b', arg, re.I)):
            out.append(text[m.start():i])
    return out


def static_problems(text, call):
    bad = []
    bad += [f'{call}: {m.group(1).lower()}() over a uuid: {x[:90]!r} (PostgreSQL has no min/max/avg/sum for uuid)'
            for x in uuid_aggregates(text) for m in [NO_UUID_AGG.match(x)]]
    man = manifest(call)
    # 1. every SQL literal of the main block is a manifest entry, byte for byte, exactly once
    mb_at = text.find('DO $probe$')
    if mb_at < 0 or text.count('DO $probe$') != 1:
        return [f'{call}: not exactly one main block']
    mb = text[mb_at + len('DO $probe$'):text.rfind('$probe$')]
    seen = {}
    for m in LIT_RE.finditer(mb):
        tag, body = m.group(1), m.group(2)
        if tag not in man:
            bad.append(f'{call}: literal ${tag}$ is not in the manifest')
            continue
        seen[tag] = seen.get(tag, 0) + 1
        kind, want = man[tag]
        if body != want:
            bad.append(f'{call}: literal ${tag}$ ({kind}) differs from what it must be')
        if kind == 'mig':
            i = int(tag[1:])
            if body != CHUNKS[i - 1] or MIG.count(body) != 1:
                bad.append(f'{call}: migration statement {i} is not byte-equal to 20261220130000 line {CHUNK_LINES[i - 1]}')
        if kind == 'copy':
            k = {'cw1': 'notnull', 'cw2': 'index', 'cw3': 'recount', 'cpi': 'index'}[tag]
            src, pairs = COPY_STMTS[k]
            try:
                back = rename(body, pairs, reverse=True)
            except AssertionError as e:
                back = f'<rename failed {e}>'
            if back != src or (k != 'recount' and MIG.count(back) != 1) or (k == 'recount' and CHUNKS[9].count(back) != 1):
                bad.append(f'{call}: copy statement {k}: changing the names back does not give the migration\'s bytes')
        if kind == 'backfill' and body != bf_copy(tag):
            bad.append(f'{call}: backfill statement {tag} is not 20261220120000 lines {BF_LINES[tag]} with only the names changed and INTO taken out')
        if kind == 'meta' and (META not in body or MIG.count(META) != 1):
            bad.append(f'{call}: the pre-check settings lines are not the migration\'s')
        if kind == 'shape' and (body != SHAPE_TEXT.get(tag) or md5(body) != SHAPE_MD5.get(tag)):
            bad.append(f'{call}: shape ${tag}$ is not its pinned text (md5 {SHAPE_MD5.get(tag)})')
        if tag == 'c5b' and (body.count(' LIMIT 2500)') != 1 or md5(body.replace(' LIMIT 2500)', f' LIMIT {C3_NULL})')) != SHAPE_MD5['c3b']):
            bad.append(f"{call}: shape $c5b$ is not c3's shape b (md5 {SHAPE_MD5['c3b']}) with only its LIMIT {C3_NULL} -> 2500")
        if kind == 'chunk' and call in SHAPE_CALLS and (md5(body) != C2_CQ_MD5 or body != c2_cq_on_disk()):
            bad.append(f"{call}: CURRENT is not c2's chunk statement byte for byte (c2's $cq$ on disk, md5 {C2_CQ_MD5})")
        if kind == 'chunk':
            try:
                back = rename_n(body, CHUNK_NAMES, reverse=True)
            except AssertionError as e:
                back = f'<rename failed {e}>'
            if body != CHUNK_COPY_BY.get(call) or back != CHUNK_SQL_BY.get(call):
                bad.append(f'{call}: the chunk statement is not the proposed statement with only the table names changed')
            # c2 (and any later chunk call): c1's statement, byte for byte, apart from the LIMIT literal; c1's pinned by md5
            lim = f'ORDER BY id LIMIT {CHUNK_N.get(call)})'
            if body.count(lim) != 1 or md5(body.replace(lim, f'ORDER BY id LIMIT {C1_NULL})')) != C1_CHUNK_MD5:
                bad.append(f"{call}: the chunk statement differs from c1's (md5 {C1_CHUNK_MD5}) in more than its LIMIT literal {CHUNK_N.get(call)}")
    for tag in man:
        want_n = len(STAGES[call]) if tag in STAGE_TAGS else 1
        if call in FIXTURE_CALLS and tag in ('can', 'cam'):
            want_n = 2 * len(STAGES[call])
        if call in CHUNK_CALLS and tag == 'cu1':
            want_n = 2 * len(STAGES[call])
        if seen.get(tag) != want_n:
            bad.append(f'{call}: literal ${tag}$ appears {seen.get(tag, 0)} times, not {want_n}')
    if REAL_RUN[call]:
        spans = [(m.start(), m.end()) for m in LIT_RE.finditer(mb)]
        ev = [(m.start(), m.group(2)) for m in LIT_RE.finditer(mb) if m.group(1) in man and man[m.group(1)][0] == 'mig']
        roles = [(m.start(), m.group(1)) for m in ROLE_EXEC.finditer(mb) if not any(a <= m.start() < b for a, b in spans)]
        if sorted(r for _, r in roles) != sorted(ROLE_STMT.values()):
            bad.append(f'{call}: the role switches are not exactly SET ROLE mcp_reader and RESET ROLE, once each')
        lead = {ROLE_STMT[k]: ROLE_LEAD[k] for k in ROLE_KINDS}
        ev += [(p_, lead.get(r, '') + r + ';\n') for p_, r in roles]
        if ''.join(x for _, x in sorted(ev)) != TAIL:
            bad.append(f'{call}: the migration statements in file order are not 20261220130000 from line {LOCK_LINE} to its end')
        blk = mb[mb.find('    BEGIN\n      EXECUTE $ru1$'):]
        if f"      RAISE EXCEPTION '{UNDO}';\n    EXCEPTION WHEN OTHERS THEN" not in blk[:blk.find('\n    END;\n') + 11] \
                or blk.find('EXECUTE $m10$') > blk.find(f"RAISE EXCEPTION '{UNDO}'"):
            bad.append(f'{call}: the real run is not inside a block undone by its forced raise')
    o = own(text)
    first = '\n'.join(o.split('\n')[:10])
    if f"SET LOCAL statement_timeout = '{TIMEOUT}';" not in first or "SET LOCAL lock_timeout = '3s';" not in first \
            or "SET LOCAL idle_in_transaction_session_timeout = '60s';" not in first:
        bad.append(f'{call}: statement_timeout {TIMEOUT} / lock_timeout 3s / idle 60s not set first')
    if not o.rstrip().endswith(ANSWER_END):
        bad.append(f'{call}: the main block does not end in the unconditional answer RAISE')
    if re.search(r'^\s*RETURN\b', o[o.find('DO $probe$'):], re.M):
        bad.append(f'{call}: the main block has a RETURN')
    if re.search(r'\bCOMMIT\b', re.sub(r'COMMITTED', '', o)):
        bad.append(f'{call}: COMMIT')
    if re.search(r"set_config\s*\(\s*'session_replication_role'", text, re.I):
        bad.append(f'{call}: session_replication_role set by set_config() (only a SET LOCAL statement in the main block may set it)')
    for p in FORBIDDEN:
        if re.search(p, o, re.I):
            bad.append(f'{call}: forbidden: {p}')
    for m in re.finditer(r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(?:ONLY\s+)?([a-z_0-9]+(?:\.[a-z_0-9]+)?)', o, re.I):
        if m.group(1) not in DB_WRITES:
            bad.append(f'{call}: writes {m.group(1)}, outside {sorted(DB_WRITES)}')
    for m in re.finditer(r'\b(CREATE|ALTER|DROP|GRANT|REVOKE|COMMENT\s+ON|SECURITY\s+LABEL|SET\s+(?:LOCAL\s+)?ROLE|RESET\s+ROLE)\b', o, re.I):
        line = o[o.rfind('\n', 0, m.start()) + 1:o.find('\n', m.start())]
        if line.startswith('--') or line.lstrip().startswith('--'):
            continue
        if line.startswith('SET LOCAL ') and m.group(1).upper() != 'SET LOCAL ROLE':
            continue
        if REAL_RUN[call] and line.strip() in (f"EXECUTE '{ROLE_STMT['set_role']}';", f"EXECUTE '{ROLE_STMT['reset_role']}';"):
            continue
        bad.append(f'{call}: DDL or role switch outside the manifest: {line.strip()[:90]!r}')
    mbo = own(text)[own(text).find('DO $probe$'):]
    if mbo.count(TIMEOUT_REFUSAL) != 1:
        bad.append(f'{call}: the refusal unless lock_timeout 3s and statement_timeout {TIMEOUT} is not in the main block once')
    if mbo.count(FORCE_SERIAL) != 1:
        bad.append(f'{call}: the serial-build SET LOCAL lines are not in the main block once')
    for m in re.finditer(r'^\s*(SET|RESET)\b[^;]*;', mbo, re.M | re.I):
        if m.group(0).strip() not in FORCE_LINES:
            bad.append(f'{call}: a SET in the main block other than the serial-build lines: {m.group(0).strip()[:80]!r}')
    if call in SHAPE_CALLS:
        # every run ends in the RESTORE raise, caught by its own block, which records any other error and goes on
        blk = f"          RAISE EXCEPTION '{RESTORE}';\n        EXCEPTION WHEN OTHERS THEN\n"
        if mb.count(f"RAISE EXCEPTION '{RESTORE}'") != 1 or mb.count(blk) != 1 or mb.count(f"IF x_e_msg IS DISTINCT FROM '{RESTORE}' THEN") != 1:
            bad.append(f'{call}: the runs are not each undone by the {RESTORE} raise of their own block')
    if re.search(r'pg_temp\.', mb):
        bad.append(f'{call}: the main block names a pg_temp object (it runs part of its time as mcp_reader)')
    return bad


def all_static(texts):
    bad = []
    for c, t in texts.items():
        bad += static_problems(t, c)
    return bad


# ------------------------------------------------------------------------------------------------ judge
def unwrap(text):
    try:
        w = json.loads(text)
        if isinstance(w, dict) and isinstance(w.get('message'), str):
            return w['message']
    except ValueError:
        pass
    return text


def extract_all(text):
    out, errs = {}, []
    parts = [text] + [unwrap(line) for line in text.split('\n') if line.strip().startswith('{')]
    seen = set()
    for t in parts:
        i = t.find(MARK + ' {')
        while i >= 0:
            try:
                a, _ = json.JSONDecoder().raw_decode(t[i + len(MARK) + 1:])
                key = json.dumps(a, sort_keys=True)
                if isinstance(a, dict) and key not in seen:
                    seen.add(key)
                    out[(a.get('meta') or {}).get('call', '?')] = a
            except ValueError as e:
                errs.append(f'unreadable answer: {e}')
            i = t.find(MARK + ' {', i + 1)
    if not out and not errs:
        errs.append(f'no {MARK} in the answers')
    return out, errs


def fnum(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def idx_norm(d):
    return re.sub(r'\bON (?:public\.)?', 'ON ', d or '')


WANT_REAL_IDX = idx_norm(f'CREATE INDEX {REAL_IDX} ON public.cloud_message_links USING btree (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE (removed_at IS NULL)')
WANT_COPY_IDX = idx_norm(f'CREATE INDEX {COPY_IDX} ON public.idxprobe4271_links USING btree (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE (removed_at IS NULL)')


def measured(a):
    return [s for s in (a.get('stages') or []) if isinstance(s, dict) and not s.get('skipped') and fnum(s.get('window_ms')) is not None]


def comps(s):
    return {k: fnum(s.get(k + '_ms')) or 0.0 for k in ('notnull', 'index', 'recount')}


def post_failed(msg):
    """(set of failed post-check items, index definition) from 'POST-CHECK 20261220130000 FAILED: {a,"b c"} (index <def>)'"""
    import csv
    mm = re.search(r'FAILED: \{(.*)\} \(index (.*)\)\s*$', msg or '', re.S)
    if not mm:
        return None, None
    return set(next(csv.reader([mm.group(1)], quotechar='"'))), mm.group(2)


def real_const(r):
    """the size-independent part of the real window: everything but SET NOT NULL, CREATE INDEX and the recount"""
    st = {x.get('kind'): fnum(x.get('ms')) for x in (r.get('statements') or [])}
    w, rc = fnum(r.get('window_ms')), fnum(r.get('recount_ms'))
    if w is None or st.get('notnull') is None or st.get('index') is None or rc is None:
        return None
    return max(w - st['notnull'] - st['index'] - rc, 0.0)


def fit_exponent(pts):
    pts = sorted((n, w) for n, w in pts if n >= 10000 and w > 0)
    if len(pts) < 2:
        return None, None, None
    xs, ys = [math.log(n) for n, _ in pts], [math.log(w) for _, w in pts]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None, None, None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    pair = [math.log(pts[i + 1][1] / pts[i][1]) / math.log(pts[i + 1][0] / pts[i][0]) for i in range(len(pts) - 1) if pts[i + 1][0] > pts[i][0]]
    return b, (min(pair) if pair else b), (max(pair) if pair else b)


def mem_bytes(v):
    mm = re.match(r'^\s*(\d+)\s*(kB|MB|GB|TB)?\s*$', str(v or ''))
    return None if not mm else int(mm.group(1)) * {'kB': 1024, 'MB': 1048576, 'GB': 1073741824, 'TB': 1099511627776, None: 8192}[mm.group(2)]


def join_nodes(plan):
    return sorted(x for x in ((plan or {}).get('nodes') or []) if 'Join' in str(x) or 'Nested Loop' in str(x))


def six_s_line(what, low, centre, high):
    """low / centre / high in seconds, the band x1.2 on the low to x2.0 on the high, and the 6 s line (ruling 24f3f652)"""
    top = high * 2.0
    return (f'  {what} low/centre/high: {low:.2f} / {centre:.2f} / {high:.2f} s; wide band x1.2 on low to x2.0 on high: {low * 1.2:.2f}-{top:.2f} s; '
            f'6 s line: band top {top:.2f} s ' + ('is under 6 s' if top < SIX_S else 'is NOT under 6 s'))


def uses_sort_idx(r):
    return COPY_IDX in ((r or {}).get('indexes') or [])


def chunk_trace(s):
    """(traced, text): traced only if the backfilled copy's sort index has indcheckxmin true, the plain state's false, both
    valid, the plain reader used the sort index and the reader after the chunk did not (before and after ANALYZE)"""
    pf, bf = s.get('plain_flags') or {}, s.get('idx_flags') or {}
    pr, rb, ra = s.get('plain_reader'), s.get('reader_before'), s.get('reader')
    vals = (f"backfilled indcheckxmin {bf.get('indcheckxmin')} indisvalid {bf.get('indisvalid')}; plain indcheckxmin {pf.get('indcheckxmin')} "
            f"indisvalid {pf.get('indisvalid')}; reader on {COPY_IDX}: plain {uses_sort_idx(pr)}, after the chunk before ANALYZE {uses_sort_idx(rb)}, "
            f"after ANALYZE {uses_sort_idx(ra)}")
    traced = (bf.get('indcheckxmin') is True and pf.get('indcheckxmin') is False and bf.get('indisvalid') is True and pf.get('indisvalid') is True
              and uses_sort_idx(pr) and not uses_sort_idx(rb) and not uses_sort_idx(ra))
    return traced, vals


def plan_line(name, r):
    r = r or {}
    return f"  {name}: {r.get('exec_ms')} ms via {r.get('indexes')} (nodes {r.get('nodes')}; hit {r.get('hit')}, read {r.get('read')})"


def chunk_scale(s, n):
    """(factor, how, width line): linear by links unless production's link rows are wider than the copy's (pg_stats
    null-weighted width) or the width was not read; then by production's 5,966 pages over the copy's heap pages before the
    chunk (the larger of the two when the width is missing)"""
    lw, mw = s.get('links_width') or {}, s.get('msgs_width') or {}
    cw = fnum(lw.get('null_weighted'))
    pages = (fnum(s.get('bf_heap_before')) or 0) / 8192
    f_links = PROD_LINKS / n
    f_pages = PROD_LINK_PAGES / pages if pages else None
    rpp = n / pages if pages else None
    if cw is not None and PROD_LINKS_WIDTH[1] <= cw:
        f, how = f_links, f'linearly by links ({int(n):,} to {PROD_LINKS:,}); production link rows are not wider than the copy\'s'
    elif cw is not None and f_pages:
        f, how = f_pages, f'SCALED BY PRODUCTION PAGES ({PROD_LINK_PAGES:,} over the copy\'s {pages:,.0f}): production link rows are wider than the copy\'s'
    else:
        f = max(f_links, f_pages or 0)
        how = f'by the larger of links and pages (the copy\'s row width was not read)'
    wline = (f"  ROW WIDTH (pg_stats sum avg_width / null-weighted): copy links {lw.get('sum_avg_width')} / {lw.get('null_weighted')} B, "
             f"production {PROD_LINKS_WIDTH[0]:g} / {PROD_LINKS_WIDTH[1]:g} B; copy messages {mw.get('sum_avg_width')} / {mw.get('null_weighted')} B, "
             f"production {PROD_MSGS_WIDTH[0]:g} / {PROD_MSGS_WIDTH[1]:g} B; copy {('%.1f' % rpp) if rpp else '?'} links a page "
             f"({pages:,.0f} pages before the chunk, fillfactor {C1_FILLFACTOR}), production {PROD_ROWS_PER_PAGE:.1f} ({PROD_LINK_PAGES:,} / {PROD_RELTUPLES:,})")
    return f, how, wline


def chunk_lines(ans):
    """c1: the chunk at production size (an extrapolation), the 6 s verdict, the reader plans and the index-flag trace"""
    lines = []
    for c in CHUNK_CALLS:
        for s in (ans.get(c) or {}).get('stages') or []:
            n, k = fnum(s.get('links')), fnum(s.get('bf_updated'))
            upd, chk = fnum(s.get('bf_update_ms')), fnum(s.get('bf_check_ms'))
            if not n or not k or upd is None or chk is None:
                lines.append(f"CHUNK ESTIMATE: no chunk measured ({c} {s.get('label')}: {s.get('why') or 'no bf_update_ms'})")
                continue
            f, how, wline = chunk_scale(s, n)
            x = (upd + chk) * f / 1000
            lo, hi = x * 1.2, x * 2.0
            lines.append(f'CHUNK ESTIMATE at {int(k):,} of {PROD_LINKS:,}: {x:.2f} s, band x1.2-x2.0: {lo:.2f}-{hi:.2f} s '
                         f'(EXTRAPOLATED {how}: the chunk statement {upd:.0f} ms + the zero-NULL check {chk:.0f} ms, '
                         f'x{f:.2f}; the last chunk\'s request, the largest)')
            lines.append(f'CHUNK VERDICT: band top {hi:.2f} s ' + (f'is under {SIX_S:.0f} s' if hi < SIX_S else f'is NOT under {SIX_S:.0f} s'))
            lines.append(wline)
            u = upd * f / 1000
            hot = (fnum(s.get('bf_hot_updated')) or 0) / max(fnum(s.get('bf_tuples_updated')) or 1, 1)
            lines.append(f'  the chunk statement alone (a middle chunk): {u:.2f} s, band {u * 1.2:.2f}-{u * 2.0:.2f} s; measured: WAL '
                         f"{(fnum(s.get('bf_wal_bytes')) or 0) / 1048576:.1f} MiB, links heap +{((fnum(s.get('bf_heap_after')) or 0) - (fnum(s.get('bf_heap_before')) or 0)) / 1048576:.1f} MiB, "
                         f"link indexes +{((fnum(s.get('bf_indexes_after')) or 0) - (fnum(s.get('bf_indexes_before')) or 0)) / 1048576:.1f} MiB, "
                         f"HOT {hot * 100:.0f}% of {int(fnum(s.get('bf_tuples_updated')) or 0):,} updated at fillfactor {C1_FILLFACTOR}")
            lines.append(plan_line('READER plain state (sort index on the INSERT-filled copy, before the chunk)', s.get('plain_reader'))
                         + f"; flags {json.dumps(s.get('plain_flags'), sort_keys=True)}")
            lines.append(plan_line('READER after the chunk and the 130000 window, BEFORE ANALYZE', s.get('reader_before'))
                         + f"; flags {json.dumps(s.get('idx_flags'), sort_keys=True)}")
            lines.append(plan_line('READER after ANALYZE of the idxprobe4271 copies', s.get('reader'))
                         + f"; flags {json.dumps(s.get('idx_flags_analyzed'), sort_keys=True)}")
            traced, vals = chunk_trace(s)
            lines.append(('TRACED: ' if traced else 'UNTRACED: ') + vals)
    # both chunk sizes measured: is the statement linear in the chunk size (the c2 extrapolation assumes it)?
    lin = []
    for c in CHUNK_CALLS:
        for s in (ans.get(c) or {}).get('stages') or []:
            k, upd, chk, n = fnum(s.get('bf_updated')), fnum(s.get('bf_update_ms')), fnum(s.get('bf_check_ms')), fnum(s.get('links'))
            if k and upd is not None and chk is not None and n:
                lin.append((int(k), upd, chk, n))
                break
    if len(lin) == len(CHUNK_CALLS) > 1:
        lines.append('CHUNK LINEARITY, ms per chunk link (statement) and per link of the copy (statement + zero-NULL check): '
                     + '; '.join(f'{k:,}: {u / k:.4f} ({u:.0f} ms) and {(u + ck) / n:.4f} ({u + ck:.0f} ms over {int(n):,})' for k, u, ck, n in lin)
                     + f'; statement per chunk link, {lin[-1][0]:,} over {lin[0][0]:,}: x{(lin[-1][1] / lin[-1][0]) / (lin[0][1] / lin[0][0]):.2f}')
    return lines


def estimate(ans, prod_msgs_mib=None, prod_links_pages=None):
    """lines: the lock estimate at production size (copy windows of the calls without a backfill), then the same window
    after the backfill's UPDATE (the backfill calls), then the production heap scaling"""
    lines = []
    pts, stg = [], []
    for c in CALLS:
        if c in FIXTURE_CALLS:
            continue
        for s in measured(ans.get(c) or {}):
            n = fnum(s.get('links'))
            if n:
                pts.append((n, sum(comps(s).values())))
                stg.append((c, s))
    consts = [real_const((ans.get(c) or {}).get('real') or {}) for c in CALLS]
    consts = [x for x in consts if x is not None]
    const = sorted(consts)[len(consts) // 2] if consts else None
    reals = [((ans.get(c) or {}).get('real') or {}) for c in CALLS if (ans.get(c) or {}).get('real')]
    if not pts:
        return ['ESTIMATE: no measured stage']
    b, lo, hi = fit_exponent(pts)
    near = [(c, s) for c, s in stg if abs(fnum(s.get('links')) - PROD_LINKS) <= 0.02 * PROD_LINKS]
    if near:
        vals = [sum(comps(s).values()) for _, s in near]
        base = sum(vals) / len(vals)
        cp = {k: sum(comps(s)[k] for _, s in near) / len(near) for k in ('notnull', 'index', 'recount')}
        spread = (max(vals) - min(vals)) / base if base else 0
        how = f'measured at {int(fnum(near[0][1].get("links"))):,} links ({len(near)} run(s), spread {spread * 100:.0f}%)'
        rng = (min(vals), max(vals))
        ref = near[0][1]
    else:
        n0, w0 = max(pts)
        ref = [s for _, s in stg if fnum(s.get('links')) == n0][0]
        if b is None:
            return [f'ESTIMATE: one size only ({int(n0):,} links, {w0:.0f} ms); no exponent, no extrapolation']
        f = lambda e: w0 * (PROD_LINKS / n0) ** e
        base = f(b)
        cp = {k: v * (PROD_LINKS / n0) ** b for k, v in comps(ref).items()}
        rng = (f(lo), f(hi))
        how = f'EXTRAPOLATED from {int(n0):,} links with exponent {b:.2f} (pairwise {lo:.2f}-{hi:.2f})'
    c_ms = const if const is not None else 0.0
    lines.append(f'LOCK ESTIMATE at {PROD_LINKS:,} links (hot cache): {(base + c_ms) / 1000:.2f} s, range {(rng[0] + c_ms) / 1000:.2f}-{(rng[1] + c_ms) / 1000:.2f} s; {how}')
    lines.append(six_s_line('LOCK', (rng[0] + c_ms) / 1000, (base + c_ms) / 1000, (rng[1] + c_ms) / 1000))
    lines.append(f'  components: SET NOT NULL {cp["notnull"]:.0f} ms, CREATE INDEX {cp["index"]:.0f} ms, recount {cp["recount"]:.0f} ms, '
                 f'size-independent part {("%.0f ms (real run, median of %d)" % (c_ms, len(consts))) if const is not None else "NOT MEASURED (no real run)"}')
    if b is not None:
        lines.append(f'  exponent (copy windows, N >= 10,000, {len(pts)} points): {b:.2f}, pairwise {lo:.2f}-{hi:.2f}')
    big = [r for r in reals if (fnum(r.get('links')) or 0) >= 5000]
    if big:
        r = big[0]
        st = {x.get('kind'): fnum(x.get('ms')) for x in (r.get('statements') or [])}
        same = [s for c, s in stg if s.get('label') == 'real']
        if same and None not in (st.get('notnull'), st.get('index'), fnum(r.get('recount_ms'))):
            rw = st['notnull'] + st['index'] + fnum(r['recount_ms'])
            cw = sum(comps(same[0]).values())
            if cw:
                lines.append(f'  calibration real/copy at {int(fnum(r.get("links"))):,} links: {rw / cw:.2f} (x that factor: {(base * rw / cw + c_ms) / 1000:.2f} s)')
    else:
        lines.append('  calibration real/copy: none (the test database holds fewer than 5,000 real links); the copy stands in for the table')
    lh, mh = fnum(ref.get('links_heap_bytes')), fnum(ref.get('msgs_heap_bytes'))
    if lh and mh:
        lines.append(f'  cold cache: the window reads the links heap ({lh / 1048576:.1f} MiB here) twice and the messages heap ({mh / 1048576:.1f} MiB here) once; '
                     f'pages not in memory on production are read from disk on top of the figure above')
        if prod_msgs_mib:
            rc = cp['recount'] * (prod_msgs_mib * 1048576 / mh)
            lines.append(f'  with production messages heap {prod_msgs_mib} MiB (recount scaled by heap size): {(base - cp["recount"] + rc + c_ms) / 1000:.2f} s')
    total = base + c_ms
    cpages = (lh or 0) / 8192
    if prod_links_pages and cpages:
        f_ = prod_links_pages / cpages
        sc = (cp['notnull'] + cp['index']) * f_ + cp['recount'] + c_ms
        lines.append(f'  with production links heap {prod_links_pages:,} pages (SET NOT NULL and CREATE INDEX scaled by {prod_links_pages:,} / {cpages:,.0f} copy pages '
                     f'= x{f_:.2f}): {sc / 1000:.2f} s')
    lines.append(f'  BAND x1.2-x2.0 (SR row 1e95cb8d: production heap shape, {PROD_LINK_PAGES:,} pages now and a fresh row version per link from '
                 f'20261220120000, cold reads of about 49 MB links and 23 MB messages): {total * 1.2 / 1000:.2f}-{total * 2.0 / 1000:.2f} s')
    # the window again after the backfill's UPDATE (bloated heap, no vacuum), from the backfill calls
    after = [s for c in BACKFILL_CALLS for s in measured(ans.get(c) or {}) if fnum(s.get('links'))]
    if after and b is not None:
        n0, w0 = max(pts)
        ratios = []
        for s in after:
            n = fnum(s.get('links'))
            plain = w0 * (n / n0) ** b
            ratios.append(sum(comps(s).values()) / plain if plain else None)
        ratios = [r for r in ratios if r]
        if ratios:
            r_ = max(ratios)
            lines.append(f'  AFTER THE BACKFILL (the order of sitting B: 120000, then 130000 on the bloated heap, no vacuum): window x{r_:.2f} of the plain '
                         f'copy at the same size (backfill calls, {len(ratios)} size(s)): {(base * r_ + c_ms) / 1000:.2f} s, band {(base * r_ + c_ms) * 1.2 / 1000:.2f}-'
                         f'{(base * r_ + c_ms) * 2.0 / 1000:.2f} s')
    lines.append('  not included: the wait to acquire the lock (up to lock_timeout 3 s), the ledger INSERT and the COMMIT (WAL flush; window WAL below)')
    return lines


def backfill_estimate(ans):
    """lines: 20261220120000's statement at production size, from the backfill calls"""
    pts = []
    for c in BACKFILL_CALLS:
        for s in (ans.get(c) or {}).get('stages') or []:
            if fnum(s.get('bf_ms')) is not None and fnum(s.get('bf_updated')):
                pts.append((fnum(s.get('bf_updated')), s))
    if not pts:
        return ['BACKFILL ESTIMATE: no backfill measured']
    pts.sort(key=lambda x: x[0])
    n0, s0_ = pts[-1]
    if len(pts) >= 2 and pts[-1][0] > pts[0][0]:
        e = math.log(fnum(pts[-1][1]['bf_ms']) / fnum(pts[0][1]['bf_ms'])) / math.log(pts[-1][0] / pts[0][0])
        how = f'exponent {e:.2f} from {int(pts[0][0]):,} and {int(n0):,} links'
    else:
        e, how = 1.0, f'one size ({int(n0):,} links), linear assumed'
    f = (PROD_LINKS / n0) ** max(e, 1.0)
    fl = PROD_LINKS / n0
    bf = fnum(s0_['bf_ms']) * f
    upd = fnum(s0_.get('bf_update_ms')) * f
    wal = (fnum(s0_.get('bf_wal_bytes')) or 0) * fl
    heap = ((fnum(s0_.get('bf_heap_after')) or 0) - (fnum(s0_.get('bf_heap_before')) or 0)) * fl
    idx = ((fnum(s0_.get('bf_indexes_after')) or 0) - (fnum(s0_.get('bf_indexes_before')) or 0)) * fl
    hot = (fnum(s0_.get('bf_hot_updated')) or 0) / max(fnum(s0_.get('bf_tuples_updated')) or 1, 1)
    return [f'BACKFILL ESTIMATE (20261220120000, the DO block\'s three statements) at {PROD_LINKS:,} links (hot cache): {bf / 1000:.2f} s '
            f'(linear {fnum(s0_["bf_ms"]) * fl / 1000:.2f} s); {how}; measured {fnum(s0_["bf_ms"]) / 1000:.2f} s at {int(n0):,} links',
            f'  the UPDATE alone: {upd / 1000:.2f} s; WAL {wal / 1048576:.0f} MiB; links heap +{heap / 1048576:.0f} MiB; link indexes +{idx / 1048576:.0f} MiB; '
            f'HOT {hot * 100:.0f}% of updated rows at fillfactor {FILLFACTOR}',
            f'  BAND x1.2-x2.0 (cold pages, production heap shape): {bf * 1.2 / 1000:.2f}-{bf * 2.0 / 1000:.2f} s; plus the ledger INSERT and the COMMIT; '
            f'the request also carries the pre-check catalog reads (milliseconds)']


def breakdown(ans):
    lines = []
    for c in CALLS:
        a = ans.get(c)
        if not a:
            continue
        m = a.get('meta') or {}
        rl = m.get('real') or {}
        lines.append(f"{c}: {m.get('total_s')} s; server {m.get('server_version_num')}; real links {rl.get('links')} (deals {rl.get('deals')}, "
                     f"messages {rl.get('messages')}); db {round((fnum(m.get('db_bytes_start')) or 0) / 1048576, 1)} -> "
                     f"{round((fnum(a.get('db_bytes_end')) or 0) / 1048576, 1)} MiB; settings {json.dumps(m.get('settings'), sort_keys=True)}; "
                     f"forced {json.dumps(m.get('settings_forced'), sort_keys=True)}")
        st_ = m.get('settings') or {}
        if (mem_bytes(st_.get('maintenance_work_mem')) or 0) >= 64 * 1048576 and str(st_.get('max_parallel_maintenance_workers')) not in ('0', 'None'):
            lines.append(f"  NOTE {c}: the test database could build the index in parallel ({st_.get('max_parallel_maintenance_workers')} workers, "
                         f"{st_.get('maintenance_work_mem')}); production builds serially ({PROD_MWM}, 1 worker); the call forced the serial path")
        r = a.get('real')
        if r:
            st = ', '.join(f"{x.get('kind')} {x.get('ms')}" for x in (r.get('statements') or []))
            lines.append(f"  real run on {r.get('links')} links: window {r.get('window_ms')} ms ({st}); recount alone {r.get('recount_ms')} ms; "
                         f"probe ACCESS EXCLUSIVE held {r.get('ae_held_ms')} ms; wal {r.get('wal_bytes')} B" + (f"; ERROR {r.get('err')}" if r.get('err') else ''))
        for s in a.get('stages') or []:
            g = [x for x in (s.get('grow') or []) if 'stop' in x]
            note = ('; GROWTH STOPPED: ' + ', '.join(f"{x['stop']} at {x.get('at')}" for x in g)) if g else ''
            if s.get('skipped'):
                lines.append(f"  {s.get('label')}: skipped ({s.get('why')}, predicted {s.get('pred_ms') or s.get('pred_bytes')}) at {s.get('links')} links{note}")
                continue
            if c in NEW_FIX:
                lines.append(f"  {s.get('label')}: grown to {s.get('links')} links ({s.get('synthetic_messages')} messages) in {s.get('grow_ms')} ms; link indexes "
                             f"{s.get('link_indexes_ms')} ms; ANALYZE {s.get('analyze_before_ms')} ms; db {round((fnum(s.get('db_bytes')) or 0) / 1048576, 1)} MiB "
                             f"before the runs, {round((fnum(s.get('db_bytes_after')) or 0) / 1048576, 1)} MiB after{note}")
                continue
            if fnum(s.get('bf_ms')) is not None:
                lines.append(f"  {s.get('label')} BACKFILL: {s.get('bf_updated')} links updated in {s.get('bf_ms')} ms (count {s.get('bf_count_ms')}, "
                             f"UPDATE {s.get('bf_update_ms')}, check {s.get('bf_check_ms')}); WAL {round((fnum(s.get('bf_wal_bytes')) or 0) / 1048576, 1)} MiB; "
                             f"heap {round((fnum(s.get('bf_heap_before')) or 0) / 1048576, 1)} -> {round((fnum(s.get('bf_heap_after')) or 0) / 1048576, 1)} MiB; "
                             f"indexes {round((fnum(s.get('bf_indexes_before')) or 0) / 1048576, 1)} -> {round((fnum(s.get('bf_indexes_after')) or 0) / 1048576, 1)} MiB; "
                             f"HOT {s.get('bf_hot_updated')} of {s.get('bf_tuples_updated')}")
            jb, ja = join_nodes(s.get('recount_plan')), join_nodes(s.get('recount_plan_analyzed'))
            if jb != ja:
                lines.append(f"  {s.get('label')}: NOTE the recount's join changed after ANALYZE: {jb} -> {ja} (production runs 130000 with the stats it has)")
            rd = s.get('reader') or {}
            lines.append(f"  {s.get('label')}: {s.get('links')} links ({s.get('msgs')} messages, {s.get('deals')} deals, max deal {s.get('max_deal_links')}): "
                         f"window {s.get('window_ms')} ms = notnull {s.get('notnull_ms')} + index {s.get('index_ms')} + recount {s.get('recount_ms')}; "
                         f"index {round((fnum(s.get('index_bytes')) or 0) / 1048576, 2)} MiB; links heap {round((fnum(s.get('links_heap_bytes')) or 0) / 1048576, 1)} MiB; "
                         f"wal {round((fnum(s.get('wal_bytes')) or 0) / 1048576, 1)} MiB; reader page 1 {rd.get('exec_ms')} ms via {rd.get('indexes')} "
                         f"(hit {rd.get('hit')}, read {rd.get('read')}){note}")
    return lines


C3_ORDER = [r for r, _, _ in C3_RUNS]
C3_MANDATORY = ('current-1', 'current-explain', 'current-last')
C3_NO_OBJECT = ('current', 'b', 'c', 'own')     # shapes production may use without an extra object (ruling b17a2a2c item 3)


def c3_factor(s):
    return PROD_LINKS / (fnum(s.get('links')) or C1_LINKS)


def c3_band(ms_, f):
    x = ms_ * f / 1000
    return x, x * 1.2, x * 2.0


def c3_ran(r):
    return isinstance(r, dict) and not r.get('skipped')


def plan_nodes(nodes):
    """{path: node} with 'incl' (inclusive ms over all loops) and 'self' (incl less its children's incl)"""
    by = {}
    for n in nodes or []:
        if isinstance(n, dict) and isinstance(n.get('p'), str):
            d = dict(n)
            d['incl'] = (fnum(n.get('ms')) or 0.0) * (fnum(n.get('loops')) or 1.0)
            by[n['p']] = d
    for p, d in by.items():
        kids = [k for q, k in by.items() if q.rsplit('.', 1)[0] == p and q != p and q.count('.') == p.count('.') + 1]
        d['kids'] = sorted(q for q in by if q.rsplit('.', 1)[0] == p and q.count('.') == p.count('.') + 1)
        d['self'] = max(d['incl'] - sum(k['incl'] for k in kids), 0.0)
    return by


def below(by, p):
    return [d for q, d in by.items() if q.startswith(p + '.')]


def fixed_part(s, runs):
    """(lines, verdicts): where CURRENT's time is, from the EXPLAIN ANALYZE nodes, each candidate CONFIRMED / RULED OUT / UNDECIDED.
    Node times are scaled to the timed run by (current-1 ms / EXPLAIN execution ms); FIXED is C3_FIXED_MS."""
    ex, t1 = runs.get('current-explain') or {}, runs.get('current-1') or {}
    top, nodes = (ex.get('explain') or {}).get('top'), (ex.get('explain') or {}).get('nodes')
    tms, exe = fnum(t1.get('ms')), fnum((top or {}).get('Execution Time'))
    if not nodes or not tms or not exe:
        return ['FIXED PART: not made (no EXPLAIN nodes, no execution time or no timed CURRENT)'], {}
    sc = tms / exe
    by = plan_nodes(nodes)
    hi_, lo_ = CONFIRM_FRAC * C3_FIXED_MS, RULEOUT_FRAC * C3_FIXED_MS
    v, out = {}, []
    out.append(f'FIXED PART (c1/c2 two-point arithmetic {C3_FIXED_MS:,.1f} ms; CURRENT timed {tms:,.1f} ms, EXPLAIN execution {exe:,.1f} ms, '
               f'planning {fnum(top.get("Planning Time"))} ms; node ms x{sc:.3f}; CONFIRMED at >= {hi_:,.0f} ms, RULED OUT when the node is found and < {lo_:,.0f} ms):')
    # (i) the subquery's walk: the Limit over a scan of the links copy
    lims = [d for d in by.values() if d.get('t') == 'Limit' and any(x.get('rel') == 'idxprobe4271_links' for x in below(by, d['p']))]
    if not lims:
        v['i'] = 'UNDECIDED'
        out.append('  (i) the ORDER BY id LIMIT walk: UNDECIDED (no Limit over a scan of the links copy in the plan)')
    else:
        lim = max(lims, key=lambda d: d['incl'])
        scans = [x for x in below(by, lim['p']) if x.get('rel') == 'idxprobe4271_links']
        sc_n = max(scans, key=lambda x: (fnum(x.get('rows')) or 0) + (fnum(x.get('rf')) or 0))
        loops = fnum(sc_n.get('loops')) or 1.0
        scanned = ((fnum(sc_n.get('rows')) or 0) + (fnum(sc_n.get('rf')) or 0)) * loops
        ret = (fnum(lim.get('rows')) or 0) * (fnum(lim.get('loops')) or 1.0)
        imp = lim['incl'] * sc
        how = f"{sc_n.get('t')}{(' on ' + sc_n['idx']) if sc_n.get('idx') else ''}{' + Sort' if any(x.get('t') == 'Sort' for x in below(by, lim['p'])) else ''}"
        if imp >= hi_ and scanned >= WALK_X * max(ret, 1):
            v['i'] = 'CONFIRMED'
        elif imp < lo_:
            v['i'] = 'RULED OUT'
        else:
            v['i'] = 'UNDECIDED'
        out.append(f"  (i) the ORDER BY id LIMIT walk: {v['i']}: Limit {lim['incl']:,.1f} ms (x{sc:.3f} = {imp:,.1f} ms) over {how}, "
                   f"{scanned:,.0f} rows read for {ret:,.0f} returned (rule also needs >= {WALK_X}x)")
    # (ii) a hash over the messages copy
    hashes = [d for d in by.values() if d.get('t') == 'Hash' and any(x.get('rel') == 'idxprobe4271_msgs' for x in below(by, d['p']))]
    mreads = [d for d in by.values() if d.get('rel') == 'idxprobe4271_msgs']
    nm = fnum(s.get('msgs'))
    if hashes:
        h = max(hashes, key=lambda d: d['incl'])
        hrows = (fnum(h.get('rows')) or 0)
        imp = h['incl'] * sc
        cover = nm and hrows >= HASH_COVER * nm
        v['ii'] = 'CONFIRMED' if imp >= hi_ and cover else 'RULED OUT' if imp < lo_ else 'UNDECIDED'
        out.append(f"  (ii) a full hash over the messages copy: {v['ii']}: Hash {h['incl']:,.1f} ms (x{sc:.3f} = {imp:,.1f} ms), {hrows:,.0f} rows of "
                   f"{(nm or 0):,.0f} messages (rule also needs >= {HASH_COVER:.0%} of them)")
    elif mreads:
        v['ii'] = 'RULED OUT'
        out.append(f"  (ii) a full hash over the messages copy: RULED OUT: no Hash over it; it is read by "
                   + ', '.join(f"{d.get('t')}{(' on ' + d['idx']) if d.get('idx') else ''} ({d['incl']:,.1f} ms, {fnum(d.get('loops')) or 1:,.0f} loops)" for d in mreads))
    else:
        v['ii'] = 'UNDECIDED'
        out.append('  (ii) a full hash over the messages copy: UNDECIDED (no node reads the messages copy in the plan)')
    # (iii) JIT: EXPLAIN ANALYZE prints a JIT block exactly when it compiled
    jit = (top or {}).get('JIT')
    if jit is None:
        v['iii'] = 'RULED OUT'
        out.append(f"  (iii) JIT compilation: RULED OUT: no JIT block in the EXPLAIN ANALYZE output (settings {json.dumps(s.get('jit'), sort_keys=True)}; plan cost "
                   f"{(runs.get('current-1') or {}).get('plan', {}).get('cost')})")
    else:
        tt = (jit.get('Timing') or {}).get('Total') if isinstance(jit, dict) else None
        tt = fnum(tt) if not isinstance(tt, dict) else fnum(tt.get('Total'))
        imp = (tt or 0) * sc
        v['iii'] = 'UNDECIDED' if tt is None else 'CONFIRMED' if imp >= hi_ else 'RULED OUT' if imp < lo_ else 'UNDECIDED'
        out.append(f"  (iii) JIT compilation: {v['iii']}: JIT total {tt} ms (x{sc:.3f} = {imp:,.1f} ms); {json.dumps(jit, sort_keys=True)[:200]}")
    mt = [d for d in by.values() if d.get('t') == 'ModifyTable']
    top3 = sorted(by.values(), key=lambda d: -d['self'])[:3]
    out.append(f"  ELSEWHERE: ModifyTable self {(mt[0]['self'] if mt else 0):,.1f} ms (x{sc:.3f} = {(mt[0]['self'] if mt else 0) * sc:,.1f} ms: the row writes and the index upkeep); "
               f"largest self times: " + ', '.join(f"{d.get('t')}{(' ' + d['rel']) if d.get('rel') else ''} {d['self']:,.1f} ms" for d in top3)
               + ('' if 'CONFIRMED' in v.values() else '; NO candidate CONFIRMED: the fixed part is not located by (i)-(iii)'))
    return out, v


def shape_lines(ans):
    lines = []
    for c in SHAPE_CALLS:
        for s in (ans.get(c) or {}).get('stages') or []:
            runs_l = [r for r in (s.get('runs') or []) if isinstance(r, dict)]
            runs = {r.get('run'): r for r in runs_l}
            f = c3_factor(s)
            lines.append(f"C3 RUN ORDER: {', '.join(str(r.get('run')) + (' (skipped: ' + str(r.get('why')) + ')' if r.get('skipped') else '') for r in runs_l)}; "
                         f"copy {s.get('links')} links, {s.get('msgs')} messages; jit {json.dumps(s.get('jit'), sort_keys=True)}")
            for r in runs_l:
                nm = f"RUN {r.get('i')} {r.get('run')} (shape {C3_SHAPE_OF.get(r.get('run'), '?')})"
                if r.get('skipped'):
                    lines.append(f"{nm}: SKIPPED ({r.get('why')}; at {r.get('elapsed_ms')} ms, db {r.get('db_bytes')} B)")
                    continue
                ms_ = fnum(r.get('ms'))
                dead = sum(1 for q in runs_l if c3_ran(q) and q.get('i', 0) < r.get('i', 0)) * C3_NULL
                base = (f"{nm}: {ms_} ms (after {dead:,} undone versions), updated {r.get('updated')}, restore count {r.get('null_before')} NULL of {r.get('rows_before')}; "
                        f"WAL {(fnum(r.get('wal_bytes')) or 0) / 1048576:.1f} MiB; links fetched/hit {r.get('links_fetched')}/{r.get('links_hit')}, "
                        f"messages {r.get('msgs_fetched')}/{r.get('msgs_hit')}; plan {((r.get('plan') or {}).get('nodes'))} via {((r.get('plan') or {}).get('indexes'))}; "
                        f"heap {(fnum(r.get('heap_bytes')) or 0) / 1048576:.1f} MiB, link indexes {(fnum(r.get('indexes_bytes')) or 0) / 1048576:.1f} MiB before it")
                if r.get('run') == 'a':
                    base += f"; partial index {r.get('index_ms')} ms, flags {json.dumps(r.get('index_flags'), sort_keys=True)}, gone after: {r.get('index_gone')}"
                if r.get('err'):
                    lines.append(base + f"; ERROR {r.get('err')}")
                    continue
                if r.get('run') == 'current-explain':
                    ex = (r.get('explain') or {}).get('top') or {}
                    lines.append(base + f"; under EXPLAIN ANALYZE (instrumented, no verdict): execution {ex.get('Execution Time')} ms")
                    continue
                if ms_ is None:
                    lines.append(base + '; no time')
                    continue
                x, lo, hi = c3_band(ms_, f)
                lines.append(base + f"; scaled x{f:.2f} to {PROD_LINKS:,}: {x:.2f} s, band x1.2-x2.0: {lo:.2f}-{hi:.2f} s: "
                             + ('UNDER 6 s' if hi < SIX_S else 'NOT under 6 s') + (' (comparison only: extra object)' if r.get('run') == 'a' else ''))
            a1, a2 = fnum((runs.get('current-1') or {}).get('ms')), fnum((runs.get('current-last') or {}).get('ms'))
            if a1 and a2:
                h1, h2 = fnum((runs.get('current-1') or {}).get('heap_bytes')) or 0, fnum((runs.get('current-last') or {}).get('heap_bytes')) or 0
                i1, i2 = fnum((runs.get('current-1') or {}).get('indexes_bytes')) or 0, fnum((runs.get('current-last') or {}).get('indexes_bytes')) or 0
                dead = sum(1 for r in runs_l if c3_ran(r) and r.get('i', 0) < (runs.get('current-last') or {}).get('i', 0) and not r.get('err')) * C3_NULL
                lines.append(f"CACHE: CURRENT last / first = {a2:,.1f} / {a1:,.1f} ms = x{a2 / a1:.2f}; warming and bloat are NOT separated: "
                             f"{dead:,} undone versions written between them, heap +{(h2 - h1) / 1048576:.1f} MiB, link indexes +{(i2 - i1) / 1048576:.1f} MiB; "
                             f"c2 measured the statement at {C2_UPDATE_MS:,.1f} ms (first CURRENT here x{a1 / C2_UPDATE_MS:.2f})")
            else:
                lines.append('CACHE: not made (CURRENT first or last not timed)')
            fl, _ = fixed_part(s, runs)
            lines += fl
            # WINNER: the fastest shape with no extra object whose slowest plain run passes; CURRENT's verdict ms is its slower plain run
            cand = {}
            for r in runs_l:
                sh = C3_SHAPE_OF.get(r.get('run'))
                if r.get('run') == 'current-explain' or sh not in C3_NO_OBJECT or not c3_ran(r):
                    continue
                ms_ = fnum(r.get('ms'))
                ok = ms_ is not None and not r.get('err') and r.get('updated') == C3_NULL and r.get('null_before') == C3_NULL
                cand.setdefault(sh, []).append(ms_ if ok else None)
            passing = []
            for sh, xs in cand.items():
                if any(x is None for x in xs):
                    continue
                worst = max(xs)
                if c3_band(worst, f)[2] < SIX_S:
                    passing.append((worst, sh))
            # ruling 8ef4086d item 2: no WINNER when a repeat of CURRENT is as fast as the candidate (within REPEAT_X)
            reps = [(r.get('run'), fnum(r.get('ms'))) for r in runs_l if r.get('run') in ('current-explain', 'current-last') and c3_ran(r)
                    and not r.get('err') and fnum(r.get('ms')) is not None]
            if passing:
                w, sh = min(passing)
                fast = [(rn, rm) for rn, rm in reps if rm <= REPEAT_X * w]
                if sh != 'current' and fast:
                    lines.append(f"WINNER: none shown: CURRENT's repeat {fast[0][0]} took {fast[0][1]:,.1f} ms, within x{REPEAT_X} of shape {sh}'s "
                                 f"{w:,.1f} ms: run order, not the shape, explains the difference")
                else:
                    lines.append(f"WINNER: shape {sh} ({w:,.1f} ms, band top {c3_band(w, f)[2]:.2f} s under 6 s; no extra object)")
            else:
                lines.append('WINNER: none passes (no shape without an extra object has a band top under 6 s)')
            lines.append(f"  the zero-NULL check of the last request is not in these runs: c2 measured 75.4 ms (x{f:.2f} = {75.4 * f / 1000:.2f} s)")
    return lines


def c4_expected_null(k, c='c4'):
    return C4_CFG[c]['null'] - C4_CFG[c]['n'] * (k - 1)


def c4_root(ch):
    """the root node (ModifyTable) of an instrumented chunk: its counters are the statement's (EXPLAIN buffers are inclusive)"""
    nodes = ((ch or {}).get('explain') or {}).get('nodes') or []
    return next((n for n in nodes if isinstance(n, dict) and n.get('p') == '0'), None)


def idx_growth(s, chunks, ch):
    """link-index bytes a chunk added: its own after-read (c5), else the next chunk's before-read, else the stage's after-read"""
    b = fnum(ch.get('indexes_bytes'))
    a = fnum(ch.get('indexes_bytes_after'))
    if a is None:
        nxt = [x for x in chunks if x.get('chunk') == (ch.get('chunk') or 0) + 1 and not x.get('skipped')]
        a = fnum(nxt[0].get('indexes_bytes')) if nxt else (fnum(s.get('indexes_bytes_after')) if ch is chunks[-1] else None)
    return None if a is None or b is None else a - b


COST_SIGNALS = [('planning', 'planning ms'), ('read', 'shared read'), ('dirtied', 'shared dirtied'), ('written', 'shared written'), ('wfpi', 'WAL FPI'),
                ('wbytes', 'WAL bytes'), ('idx_growth', 'link-index growth (B)')]


def chunk_cost(s, chunks):
    """CHUNK COST lines (SR row 62a908b4 J1). Never TRACED: 'consistent with X' only when exactly one signal separates
    the slow instrumented chunks from the fast ones (SLOW_X, SEP_X, COST_FLOORS, PLAN_FLOOR); otherwise UNTRACED"""
    inst = [ch for ch in chunks if not ch.get('skipped') and c4_root(ch)]
    rows = {}
    for ch in inst:
        rt, top = c4_root(ch), (ch.get('explain') or {}).get('top') or {}
        rows[ch['chunk']] = {'exec': fnum(top.get('Execution Time')), 'planning': fnum(top.get('Planning Time')), 'read': fnum(rt.get('read')), 'dirtied': fnum(rt.get('dirtied')),
                             'written': fnum(rt.get('written')), 'wfpi': fnum(rt.get('wfpi')), 'wbytes': fnum(rt.get('wbytes')),
                             'idx_growth': idx_growth(s, chunks, ch)}
    out = []
    for k, r in rows.items():
        out.append(f"  chunk {k}: execution {r['exec']} ms, planning {r['planning']} ms, shared read {r['read']}, shared dirtied {r['dirtied']}, shared written {r['written']}, "
                   f"WAL FPI {r['wfpi']}, WAL bytes {r['wbytes']}, link-index growth {r['idx_growth']} B")
    plain = [ch for ch in chunks if not ch.get('skipped') and not c4_root(ch) and fnum(ch.get('ms')) is not None]
    if plain:
        out.append('  plain chunks (not in the rule): ' + '; '.join(f"chunk {ch['chunk']} {fnum(ch.get('ms')):,.1f} ms, WAL bytes {ch.get('wal_bytes')}, "
                                                                     f"link-index growth {idx_growth(s, chunks, ch)} B" for ch in plain))
    ex = {k: r['exec'] for k, r in rows.items() if r['exec'] is not None}
    rule = (f"slow = execution >= x{SLOW_X} the fastest instrumented chunk; a signal separates when every slow value >= x{SEP_X} every fast value "
            f"and exceeds the largest fast value by its floor ({', '.join(f'{k} {v:,}' for k, v in COST_FLOORS.items())}; planning: {PLAN_FLOOR:.0%} of the "
            f"slow-fast execution gap)")
    if len(ex) < 2:
        return [f'CHUNK COST: UNTRACED (fewer than two instrumented chunks); {rule}'] + out
    lo = min(ex.values())
    slow = [k for k, v in ex.items() if v >= SLOW_X * lo]
    fast = [k for k in ex if k not in slow]
    if not slow:
        return [f'CHUNK COST: UNTRACED (no slow chunk: every instrumented chunk is within x{SLOW_X} of the fastest); {rule}'] + out
    gap = min(ex[k] for k in slow) - max(ex[k] for k in fast)
    sep = []
    for key, name in COST_SIGNALS:
        sv, fv = [rows[k][key] for k in slow], [rows[k][key] for k in fast]
        if any(v is None for v in sv + fv):
            continue
        floor = PLAN_FLOOR * gap if key == 'planning' else COST_FLOORS[key]
        if min(sv) >= SEP_X * max(fv) and min(sv) - max(fv) >= floor:
            sep.append(name)
    head = f"slow chunks {slow}, fast chunks {fast}"
    if len(sep) == 1:
        return [f'CHUNK COST: consistent with {sep[0]} ({head}; the only separating signal; not a traced mechanism); {rule}'] + out
    return [f"CHUNK COST: UNTRACED ({head}; {len(sep)} signals separate: {', '.join(sep) or 'none'}); {rule}"] + out


def c4_lines(ans):
    lines = []
    for c in C4_CALLS:
        for s in (ans.get(c) or {}).get('stages') or []:
            chunks = [x for x in (s.get('chunks') or []) if isinstance(x, dict)]
            f = c3_factor(s)
            lines.append(f"{c.upper()} COPY: {s.get('links')} links, {s.get('msgs')} messages; pages before chunk 1: links heap {s.get('links_pages')}, link indexes "
                         f"{s.get('links_index_pages')}, messages {s.get('msgs_pages')} (+{s.get('msgs_index_pages')} index); block {s.get('block_size')}")
            verdicts = {}
            for ch in chunks:
                k = ch.get('chunk')
                if ch.get('skipped'):
                    lines.append(f"CHUNK {k}: SKIPPED ({ch.get('why')})")
                    verdicts[k] = None
                    continue
                ms_ = fnum(ch.get('ms'))
                if ms_ is None:
                    lines.append(f"CHUNK {k}: no time")
                    verdicts[k] = None
                    continue
                req, extra = ms_, ''
                if k == C4_CHUNKS and fnum(s.get('check_ms')) is not None:
                    req = ms_ + fnum(s.get('check_ms'))
                    extra = f" + the zero-NULL check {fnum(s.get('check_ms')):,.1f} ms = {req:,.1f} ms (the last request)"
                x, lo, hi = c3_band(req, f)
                verdicts[k] = hi < SIX_S
                inst = ' INSTRUMENTED (EXPLAIN ANALYZE, BUFFERS, WAL): wall time of the instrumented statement' if ch.get('mode') != 'plain' else ''
                rt = c4_root(ch) or {}
                lines.append(f"CHUNK {k} ({ch.get('mode')}{', instrumentation dropped: ' + str(ch.get('instrument_dropped')) if ch.get('instrument_dropped') else ''}): "
                             f"{ms_:,.1f} ms{extra}{inst}; NULL {ch.get('null_before')} -> {ch.get('null_after')}, updated {ch.get('updated')}, HOT {ch.get('hot')}; "
                             f"WAL {(fnum(ch.get('wal_bytes')) or 0) / 1048576:.1f} MiB; links fetched/hit {ch.get('links_fetched')}/{ch.get('links_hit')}"
                             + (f"; dirtied {rt.get('dirtied')}, written {rt.get('written')}, WAL FPI {rt.get('wfpi')}" if rt else '')
                             + f"; scaled x{f:.2f} to {PROD_LINKS:,}: {x:.2f} s, band x1.2-x2.0: {lo:.2f}-{hi:.2f} s: " + ('UNDER 6 s' if hi < SIX_S else 'NOT under 6 s'))
            if fnum(s.get('check_ms')) is not None:
                lines.append(f"  zero-NULL check: {s.get('check_ms')} ms, NULL {s.get('check_null')}, mismatched {s.get('check_mismatched')}")
            lines += chunk_cost(s, chunks)
            ks = list(range(1, C4_CHUNKS + 1))
            if c == 'c5':
                # ruling 8f61800e item 2: PASS only if every chunk's band top is under 6 s
                miss = [k for k in ks if verdicts.get(k) is None]
                fail = [k for k in ks if verdicts.get(k) is False]
                lines.append('OVERALL: PASS (every chunk\'s band top is under 6 s)' if not miss and not fail else
                             'OVERALL: FAIL (' + '; '.join(x for x in ([f"not measured: chunks {', '.join(map(str, miss))}"] if miss else [])
                                                         + ([f"NOT under 6 s: chunks {', '.join(map(str, fail))}"] if fail else [])) + ')')
                continue
            if any(verdicts.get(k) is None for k in ks):
                ov = 'other (a chunk was not measured: ' + ', '.join(str(k) for k in ks if verdicts.get(k) is None) + ')'
            elif all(verdicts[k] for k in ks):
                ov = 'all pass'
            elif not verdicts[1] and all(verdicts[k] for k in ks[1:]):
                ov = 'only chunk 1 fails'
            else:
                ov = 'other (NOT under 6 s: chunks ' + ', '.join(str(k) for k in ks if not verdicts[k]) + ')'
            lines.append(f'OVERALL: {ov}')
    return lines


def c4_problems(c, a):
    bad = []
    for s in a.get('stages') or []:
        g = [x for x in (s.get('grow') or []) if 'stop' in x]
        if s.get('links') != C1_LINKS or g:
            bad.append(f"{c} {s.get('label')}: the growth was short: {s.get('links')} links, not {C1_LINKS:,} ({g})")
        if s.get('partial'):
            bad.append(f"{c} {s.get('label')}: the stage ended early (partial)")
        chunks = [x for x in (s.get('chunks') or []) if isinstance(x, dict)]
        if [x.get('chunk') for x in chunks] != list(range(1, C4_CHUNKS + 1)):
            bad.append(f"{c}: chunks {[x.get('chunk') for x in chunks]}, expected 1..{C4_CHUNKS}")
        for ch in chunks:
            k = ch.get('chunk')
            if ch.get('skipped'):
                bad.append(f"{c} chunk {k}: skipped ({ch.get('why')}): the NULL sequence is incomplete")
                continue
            n = C4_CFG[c]['n']
            want = c4_expected_null(k, c) if isinstance(k, int) else None
            if ch.get('null_before') != want or ch.get('null_after') != (want or 0) - n or ch.get('rows_before') != C1_LINKS or ch.get('rows_after') != C1_LINKS:
                bad.append(f"{c} chunk {k}: NULL {ch.get('null_before')} -> {ch.get('null_after')} of {ch.get('rows_before')}/{ch.get('rows_after')}, "
                           f"expected {want} -> {(want or 0) - n} of {C1_LINKS:,}")
            if ch.get('updated') != n:
                bad.append(f"{c} chunk {k}: updated {ch.get('updated')}, not {n:,}")
            if ch.get('mode') != 'plain' and not c4_root(ch):
                bad.append(f"{c} chunk {k}: instrumented but no plan nodes")
            if c == 'c5' and not c4_root(ch):
                bad.append(f"{c} chunk {k}: not instrumented (c5 instruments all four)")
        if not any(x.get('chunk') == 1 and x.get('mode') == 'explain' and c4_root(x) for x in chunks):
            bad.append(f"{c}: chunk 1 was not measured under EXPLAIN (ANALYZE, BUFFERS, WAL)")
        if fnum(s.get('check_ms')) is None or s.get('check_null') != 0 or s.get('check_mismatched') != 0:
            bad.append(f"{c}: the zero-NULL check: {s.get('check_ms')} ms, NULL {s.get('check_null')}, mismatched {s.get('check_mismatched')} (expected 0 and 0)")
    if not a.get('stages'):
        bad.append(f'{c}: no stage')
    return bad


def c3_problems(c, a):
    bad = []
    for s in a.get('stages') or []:
        g = [x for x in (s.get('grow') or []) if 'stop' in x]
        if s.get('links') != C1_LINKS or g:
            bad.append(f"{c} {s.get('label')}: the growth was short: {s.get('links')} links, not {C1_LINKS:,} ({g})")
        runs_l = [r for r in (s.get('runs') or []) if isinstance(r, dict)]
        if [r.get('run') for r in runs_l] != C3_ORDER:
            bad.append(f"{c} {s.get('label')}: runs {[r.get('run') for r in runs_l]}, expected {C3_ORDER}")
        for r in runs_l:
            nm = f"{c} run {r.get('i')} {r.get('run')}"
            if r.get('skipped'):
                if r.get('run') in C3_MANDATORY:
                    bad.append(f"{nm}: skipped ({r.get('why')}): CURRENT first, its EXPLAIN and CURRENT last are needed")
                continue
            if r.get('null_before') != C3_NULL or r.get('rows_before') != C1_LINKS:
                bad.append(f"{nm}: restore count {r.get('null_before')} NULL of {r.get('rows_before')}, not {C3_NULL:,} of {C1_LINKS:,}")
            if r.get('err'):
                bad.append(f"{nm}: {r.get('err')}")
            elif r.get('updated') != C3_NULL:
                bad.append(f"{nm}: updated {r.get('updated')}, not {C3_NULL:,}")
            if r.get('index_gone') is not True:
                bad.append(f"{nm}: (a)'s partial index still exists after the run")
        if s.get('null_after') != C3_NULL or s.get('rows_after') != C1_LINKS:
            bad.append(f"{c} {s.get('label')}: restore count after the last run {s.get('null_after')} NULL of {s.get('rows_after')}, not {C3_NULL:,} of {C1_LINKS:,}")
    if not a.get('stages'):
        bad.append(f'{c}: no stage')
    return bad


def problems(c, a):
    bad = []
    m = a.get('meta') or {}
    if a.get('main_err'):
        bad.append(f"{c}: main block: {str(a['main_err'])[:200]}")
    if '20261220130000' not in (m.get('ledger') or []):
        bad.append(f'{c}: 20261220130000 not in the ledger')
    if m.get('reader_md5') not in (READER_NEW_MD5, None) or (m.get('reader_md5') is None and not m.get('reader7_md5')):
        bad.append(f"{c}: the 6-argument reader is {m.get('reader_md5')} (7-argument {m.get('reader7_md5')}): neither the 130000 body "
                   f"{READER_NEW_MD5} nor dropped by 20261221100000")
    st_ = m.get('settings') or {}
    if not st_:
        bad.append(f'{c}: no settings')
    elif st_.get('lock_timeout') != '3s' or st_.get('statement_timeout') != TIMEOUT:
        bad.append(f"{c}: lock_timeout {st_.get('lock_timeout')} / statement_timeout {st_.get('statement_timeout')}, not 3s / {TIMEOUT}")
    if not a.get('main_err') and m.get('settings_forced') != {'max_parallel_maintenance_workers': '0', 'maintenance_work_mem': PROD_MWM}:
        bad.append(f"{c}: the serial index build was not forced: {m.get('settings_forced')}")
    if a.get('writes') is None:
        bad.append(f'{c}: no write list')
    for t in sorted(set((a.get('writes') or {}).keys()) - DB_WRITES):
        bad.append(f'{c}: wrote {t}, outside the listed tables')
    if REAL_RUN[c]:
        r = a.get('real')
        if not isinstance(r, dict):
            bad.append(f'{c}: no real run')
        else:
            if r.get('err'):
                bad.append(f"{c}: real run: {r['err'][:160]}")
            kinds = [x.get('kind') for x in (r.get('statements') or [])]
            if kinds != KINDS:
                bad.append(f'{c}: real run statements {kinds}, expected the ten of 130000 from line {LOCK_LINE}')
            if idx_norm(r.get('index_def')) != WANT_REAL_IDX:
                bad.append(f"{c}: real run index {r.get('index_def')}")
            if r.get('reader_md5') != READER_NEW_MD5 or (m.get('reader_md5') == READER_NEW_MD5 and r.get('pre_meta_set') is not True):
                bad.append(f'{c}: real run: the reader or the pre-check settings were not as 130000 leaves them')
            pr = r.get('postcheck_raised')
            if pr is not None:
                failed, idx = post_failed(pr)
                if m.get('reader_md5') is not None or failed is None or not failed <= POST_READER_ITEMS or idx_norm(idx) != WANT_REAL_IDX:
                    bad.append(f'{c}: real run: the post-check failed beyond the reader items 20261221100000 explains: {pr[:200]}')
            if r.get('recount') != 0:
                bad.append(f"{c}: real run recount {r.get('recount')}, expected 0")
            rs = r.get('restored') or {}
            if idx_norm(rs.get('index_def')) != WANT_REAL_IDX or rs.get('index_valid') is not True or rs.get('sort_at_not_null') is not True \
                    or rs.get('reader_md5') != m.get('reader_md5') or rs.get('reader7_md5') != m.get('reader7_md5') or rs.get('pre_setting') is not None:
                bad.append(f'{c}: real run: the state after the undo is not the state before it: {json.dumps(rs)[:160]}')
    sts = a.get('stages') or []
    labels = [s.get('label') for s in sts]
    want = [l for l, _, _ in STAGES[c]]
    if not a.get('main_err') and labels != want:
        bad.append(f'{c}: stages {labels}, expected {want}')
    for s in measured(a):
        if s.get('recount') != 0:
            bad.append(f"{c} {s.get('label')}: recount {s.get('recount')}, expected 0 (the copy's links do not carry their message's key)")
        if idx_norm(s.get('index_def')) != WANT_COPY_IDX:
            bad.append(f"{c} {s.get('label')}: copy index {s.get('index_def')}")
        for k in ('notnull_ms', 'index_ms', 'recount_ms', 'links', 'links_heap_bytes', 'msgs_heap_bytes', 'wal_bytes'):
            if fnum(s.get(k)) is None:
                bad.append(f"{c} {s.get('label')}: no {k}")
        if c not in CHUNK_CALLS and (fnum(s.get('links')) or 0) >= 20000 and COPY_IDX not in json.dumps((s.get('reader') or {}).get('indexes')):
            bad.append(f"{c} {s.get('label')}: the reader's page 1 did not use the new index: {(s.get('reader') or {}).get('indexes')}")
        if s.get('pairs_unique') is not True:
            bad.append(f"{c} {s.get('label')}: two links of one message to one deal")
    if not a.get('main_err') and not measured(a) and c not in NEW_FIX:
        bad.append(f'{c}: no stage measured')
    if c in SHAPE_CALLS and not a.get('main_err'):
        bad += c3_problems(c, a)
    if c in C4_CALLS and not a.get('main_err'):
        bad += c4_problems(c, a)
    if c == 's0':
        cl = a.get('copy_load') or {}
        if cl.get('real_rows_skipped_for_size') is not True and abs((fnum(cl.get('links')) or 0) - (fnum((m.get('real') or {}).get('links')) or 0)) > 50:
            bad.append(f's0: the copy did not take the real links: {json.dumps(cl)}')
        ms_ = {s.get('label'): s for s in measured(a)}
        if set(ms_) != {'real', 'real+2000'}:
            bad.append(f's0: measured stages {sorted(ms_)}, expected real and real+2000')
        elif ms_['real+2000'].get('synthetic_links') != 2000 or ms_['real+2000'].get('links') != cl.get('links', -1) + 2000:
            bad.append('s0: the grow step did not add exactly 2,000 links')
        w = (a.get('writes') or {}).get(COPY_L) or {}
        if not (fnum(w.get('ins')) or 0) > 0:
            bad.append('s0: the write list does not show the copy inserts (the write counter cannot be trusted)')
    big = {fnum(s.get('links')) for s in measured(a) if (fnum(s.get('links')) or 0) >= 10000}
    if c == 'm1' and not a.get('main_err') and len(big) < 2:
        bad.append(f'm1: {len(big)} distinct sizes of 10,000 links or more measured, at least 2 needed (the growth stopped: see GROWTH STOPPED)')
    if c == 'm2' and not a.get('main_err') and not big:
        bad.append('m2: no size of 10,000 links or more measured')
    if c in BACKFILL_CALLS and not a.get('main_err'):
        for s in sts:
            if fnum(s.get('bf_ms')) is None:
                bad.append(f"{c} {s.get('label')}: the backfill was not measured ({s.get('why') or 'no bf_ms'})")
                continue
            n = fnum(s.get('links'))
            if not (s.get('bf_rows') == n and s.get('bf_null_before') == n and s.get('bf_updated') == n and s.get('bf_null_after') == 0
                    and s.get('bf_mismatched') == 0 and s.get('bf_tuples_updated') == n):
                bad.append(f"{c} {s.get('label')}: the backfill did not fill every link once: rows {s.get('bf_rows')}, NULL before {s.get('bf_null_before')}, "
                           f"updated {s.get('bf_updated')} ({s.get('bf_tuples_updated')} counted), NULL after {s.get('bf_null_after')}, mismatched {s.get('bf_mismatched')}")
            for k in ('bf_update_ms', 'bf_wal_bytes', 'bf_heap_before', 'bf_heap_after'):
                if fnum(s.get(k)) is None:
                    bad.append(f"{c} {s.get('label')}: no {k}")
    if c in CHUNK_CALLS and not a.get('main_err'):
        for s in sts:
            if fnum(s.get('bf_update_ms')) is None or fnum(s.get('bf_check_ms')) is None:
                bad.append(f"{c} {s.get('label')}: the chunk was not measured ({s.get('why') or 'no bf_update_ms'})")
                continue
            n0 = s.get('bf_null_before')
            if s.get('links') != C1_LINKS or n0 != CHUNK_N[c]:
                bad.append(f"{c} {s.get('label')}: the copy holds {s.get('links')} links with {n0} NULL, not {C1_LINKS:,} with {CHUNK_N[c]:,} "
                           f"(the guard stopped the growth: the chunk is not the one the ruling asked for)")
            if not (isinstance(n0, int) and 0 < n0 <= CHUNK_N[c] and s.get('bf_rows') == s.get('links') and s.get('bf_updated') == n0
                    and s.get('bf_tuples_updated') == n0 and s.get('bf_null_after') == 0 and s.get('bf_mismatched') == 0):
                bad.append(f"{c} {s.get('label')}: the chunk did not fill every NULL link once: rows {s.get('bf_rows')} of {s.get('links')}, NULL before {n0}, "
                           f"updated {s.get('bf_updated')} ({s.get('bf_tuples_updated')} counted), NULL after {s.get('bf_null_after')}, mismatched {s.get('bf_mismatched')}")
            for k in ('plain_flags', 'idx_flags', 'plain_reader', 'reader_before', 'reader'):
                if not isinstance(s.get(k), dict):
                    bad.append(f"{c} {s.get('label')}: no {k}")
            traced, vals = chunk_trace(s)
            if not traced:
                bad.append(f"{c} {s.get('label')}: the reader's plan after the chunk is UNTRACED: {vals}")
    return bad


def judge(text, want=tuple(CALLS), prod_msgs_mib=None, prod_links_pages=None):
    ans, errs = extract_all(text)
    bad = list(errs) if not ans else []
    for c in want:
        if c not in ans:
            bad.append(f'call {c}: no answer')
            continue
        bad += problems(c, ans[c])
    got = {c: ans[c] for c in want if c in ans}
    lines = breakdown(got)
    if 's0' in want and 's0' in ans:
        p0 = problems('s0', ans['s0'])
        lines.append('s0: structure OK' if not p0 else 's0: STRUCTURE FAILED: ' + p0[0])
    if any(c in got for c in ('m1', 'm2')):
        lines += estimate(got, prod_msgs_mib, prod_links_pages)
    if any(c in got for c in BACKFILL_CALLS):
        lines += backfill_estimate(got)
    if any(c in got for c in CHUNK_CALLS):
        cl = chunk_lines(got)
        if not any(x.startswith('CHUNK ESTIMATE at ') for x in cl) or not any(x.startswith('CHUNK VERDICT: ') for x in cl):
            bad.append(f"{'/'.join(c for c in CHUNK_CALLS if c in got)}: no CHUNK ESTIMATE / CHUNK VERDICT line could be made from the answer")
        lines += cl
    if any(c in got for c in SHAPE_CALLS):
        sl = shape_lines(got)
        for w in ('FIXED PART', 'WINNER: '):
            if not any(x.startswith(w) for x in sl):
                bad.append(f"{'/'.join(c for c in SHAPE_CALLS if c in got)}: no {w.strip()} line could be made from the answer")
        if any(x.startswith('FIXED PART: not made') for x in sl):
            bad.append(f"{'/'.join(c for c in SHAPE_CALLS if c in got)}: the FIXED PART could not be made")
        lines += sl
    if any(c in got for c in C4_CALLS):
        cl4 = c4_lines(got)
        for w in ('CHUNK 1 ', 'CHUNK COST: ', 'OVERALL: '):
            if not any(x.startswith(w) for x in cl4):
                bad.append(f"{'/'.join(c for c in C4_CALLS if c in got)}: no {w.strip()} line could be made from the answer")
        lines += cl4
    return lines, bad


# ------------------------------------------------------------------------------------------------ selftest
def planted():
    def stage(label, n, syn, w=None, extra=None):
        w = w or {'notnull': 0.0012 * n + 2, 'index': 0.004 * n + 5, 'recount': 0.0015 * n + 3}
        s = {'label': label, 'repeat': label.endswith('repeat'), 'grow': [], 'grow_ms': 10, 'links': n, 'synthetic_links': syn,
             'synthetic_messages': (syn * 5 + 12) // 13, 'undo_ms': 1.0, 'notnull_ms': round(w['notnull'], 1), 'index_ms': round(w['index'], 1),
             'recount_ms': round(w['recount'], 1), 'recount': 0, 'window_ms': round(sum(w.values()), 1), 'wal_bytes': n * 70,
             'blocks_fetched': n // 25, 'blocks_hit': n // 25, 'links_heap_bytes': n * 280, 'msgs_heap_bytes': n * 130, 'index_bytes': n * 55,
             'index_def': f'CREATE INDEX {COPY_IDX} ON public.idxprobe4271_links USING btree (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE (removed_at IS NULL)',
             'db_bytes': 170 * 1048576, 'recount_plan': {'nodes': ['Aggregate', 'Hash Join'], 'indexes': []},
             'recount_plan_analyzed': {'nodes': ['Aggregate', 'Hash Join'], 'indexes': []}, 'msgs': n * 5 // 13, 'links_live': n,
             'deals': 21, 'max_deal_links': n // 5, 'pairs_unique': True, 'sort_at_distinct': n // 3, 'analyze_ms': 30,
             'reader': {'nodes': ['Limit', 'Nested Loop', 'Index Scan'], 'indexes': [COPY_IDX, 'idxprobe4271_msgs_pkey'], 'exec_ms': 0.4, 'rows': 51, 'hit': 160, 'read': 0}}
        s.update(extra or {})
        return s
    meta = lambda c: {'call': c, 'probe': '4271-idx', 'server_version_num': 170004, 'total_s': 5.0,
                      'settings': {'maintenance_work_mem': '64MB', 'max_parallel_maintenance_workers': '2', 'wal_level': 'logical',
                                   'lock_timeout': '3s', 'statement_timeout': TIMEOUT},
                      'settings_forced': {'max_parallel_maintenance_workers': '0', 'maintenance_work_mem': PROD_MWM},
                      'ledger': ['20261220100000', '20261220110000', '20261220120000', '20261220130000', '20261221110000'],
                      'reader_md5': None, 'reader7_md5': 'e' * 32, 'index_def': WANT_REAL_IDX.replace('ON ', 'ON public.'), 'sort_at_not_null': True, 'copies_absent': True,
                      'real': {'links': 0, 'links_live': 0, 'messages': 0, 'deals': 0, 'links_heap_bytes': 0, 'messages_heap_bytes': 0, 'links_dead': 0},
                      'db_bytes_start': 162 * 1048576}
    real = {'links': 0, 'undo_ms': 3.0, 'pre_meta_set': True,
            'statements': [{'i': i, 'kind': k, 'line': CHUNK_LINES[i - 1], 'ms': 1.0 if k != 'postcheck' else 40.0} for i, k in enumerate(KINDS, 1)],
            'window_ms': 49.0, 'wal_bytes': 9000, 'pre_meta_set': False, 'blocks_fetched': 3, 'blocks_hit': 3,
            'index_def': WANT_REAL_IDX.replace('ON ', 'ON public.'), 'index_bytes': 8192, 'reader_md5': READER_NEW_MD5, 'recount_ms': 0.5, 'recount': 0,
            'recount_plan': {'nodes': ['Aggregate', 'Hash Join']}, 'ae_held_ms': 80.0,
            'postcheck_raised': 'POST-CHECK 20261220130000 FAILED: {pre_read,"reader body, settings, owner, grants"} (index '
                                + WANT_REAL_IDX.replace('ON ', 'ON public.') + ')',
            'restored': {'index_def': WANT_REAL_IDX.replace('ON ', 'ON public.'), 'index_valid': True, 'sort_at_not_null': True, 'reader_md5': None,
                         'reader7_md5': 'e' * 32, 'pre_setting': None}}
    writes = {COPY_L: {'ins': 2000, 'upd': 0, 'del': 0}, COPY_M: {'ins': 770, 'upd': 0, 'del': 0}}
    s0 = {'meta': meta('s0'), 'main_err': None, 'real': real, 'copy_load': {'links': 0, 'real_rows_skipped_for_size': False, 'ms': 5, 'not_null_copied': True},
          'stages': [stage('real', 0, 0, {'notnull': 0.5, 'index': 1.0, 'recount': 0.3}), stage('real+2000', 2000, 2000)], 'writes': writes, 'db_bytes_end': 163 * 1048576}
    m1 = {'meta': meta('m1'), 'main_err': None, 'real': real, 'copy_load': {'links': 0, 'real_rows_skipped_for_size': False, 'ms': 5, 'not_null_copied': True},
          'stages': [stage('real', 0, 0, {'notnull': 0.5, 'index': 1.0, 'recount': 0.3})] + [stage(l, n, n) for l, n in (('20k', 20000), ('40k', 40000), ('80k', 80000))],
          'writes': writes, 'db_bytes_end': 200 * 1048576}
    m2 = {'meta': meta('m2'), 'main_err': None, 'copy_load': {'links': 0, 'real_rows_skipped_for_size': False, 'ms': 5, 'not_null_copied': True},
          'stages': [stage('153k', PROD_LINKS, PROD_LINKS), stage('153k-repeat', PROD_LINKS, PROD_LINKS)],
          'writes': writes, 'db_bytes_end': 233 * 1048576}
    def bfs(label, n):
        heap0 = n * 315
        return stage(label, n, n, {'notnull': 0.0024 * n + 2, 'index': 0.006 * n + 5, 'recount': 0.0016 * n + 3}, {
            'link_indexes_ms': n * 0.012, 'analyze_before_ms': 60, 'bf_heap_before': heap0, 'bf_indexes_before': n * 130, 'bf_db_before': 200 * 1048576,
            'bf_count_ms': n * 0.004, 'bf_rows': n, 'bf_null_before': n, 'bf_update_ms': n * 0.11, 'bf_updated': n,
            'bf_update_wal_bytes': n * 700, 'bf_check_ms': n * 0.006, 'bf_null_after': 0, 'bf_mismatched': 0, 'bf_ms': round(n * 0.12, 1),
            'bf_wal_bytes': n * 720, 'bf_heap_after': heap0 * 2, 'bf_indexes_after': n * 300, 'bf_db_after': 230 * 1048576,
            'bf_tuples_updated': n, 'bf_hot_updated': n // 8, 'links_heap_bytes': heap0 * 2})
    b1 = {'meta': meta('b1'), 'main_err': None, 'copy_load': {'links': 0, 'real_rows_skipped_for_size': False, 'ms': 5, 'not_null_copied': True},
          'stages': [bfs('bf30k', 30000)], 'writes': writes, 'db_bytes_end': 205 * 1048576}
    b2 = {'meta': meta('b2'), 'main_err': None, 'copy_load': {'links': 0, 'real_rows_skipped_for_size': False, 'ms': 5, 'not_null_copied': True},
          'stages': [bfs('bf60k', 60000)], 'writes': writes, 'db_bytes_end': 237 * 1048576}
    def c1s(n, k, call='c1', upd=1000.0):
        heap0 = n * 315
        rdr = lambda idx: {'nodes': ['Limit', 'Nested Loop', 'Index Scan'], 'indexes': idx, 'exec_ms': 0.6, 'rows': 51, 'hit': 200, 'read': 0}
        flags = lambda cx: {'indcheckxmin': cx, 'indisvalid': True, 'indisready': True, 'indislive': True, 'pg_index_xmin': '900', 'xact': '900'}
        return stage(f'{call}-{n // 1000}k', n, n, {'notnull': 0.0024 * n + 2, 'index': 0.006 * n + 5, 'recount': 0.0016 * n + 3}, {
            'link_indexes_ms': n * 0.012, 'analyze_before_ms': 60, 'plain_index_ms': n * 0.003, 'plain_flags': flags(False),
            'plain_reader': rdr([COPY_IDX, 'idxprobe4271_msgs_pkey']), 'bf_heap_before': heap0, 'bf_indexes_before': n * 140, 'bf_db_before': 220 * 1048576,
            'bf_count_ms': n * 0.004, 'bf_rows': n, 'bf_null_before': k, 'bf_update_ms': upd, 'bf_updated': k, 'bf_update_wal_bytes': k * 700,
            'bf_check_ms': 600.0, 'bf_null_after': 0, 'bf_mismatched': 0, 'bf_ms': upd + 600.0, 'bf_wal_bytes': k * 720, 'bf_heap_after': heap0 + k * 140,
            'bf_indexes_after': n * 140 + k * 60, 'bf_db_after': 228 * 1048576, 'bf_tuples_updated': k, 'bf_hot_updated': k // 2,
            'idx_flags': flags(True), 'idx_flags_analyzed': flags(True),
            'reader_before': rdr(['idxprobe4271_links_deal_idx', 'idxprobe4271_msgs_pkey']), 'reader': rdr(['idxprobe4271_links_deal_idx', 'idxprobe4271_msgs_pkey']),
            'links_width': {'sum_avg_width': 290, 'null_weighted': 280.4, 'columns': 19}, 'msgs_width': {'sum_avg_width': 330, 'null_weighted': 301.2, 'columns': 23}})
    c1 = {'meta': meta('c1'), 'main_err': None, 'copy_load': {'links': 0, 'real_rows_skipped_for_size': False, 'ms': 5, 'not_null_copied': True},
          'stages': [c1s(C1_LINKS, C1_NULL)], 'writes': writes, 'db_bytes_end': 240 * 1048576}
    c2 = {'meta': meta('c2'), 'main_err': None, 'copy_load': {'links': 0, 'real_rows_skipped_for_size': False, 'ms': 5, 'not_null_copied': True},
          'stages': [c1s(C1_LINKS, CHUNK_N['c2'], 'c2', 250.0)], 'writes': writes, 'db_bytes_end': 228 * 1048576}
    return {'s0': s0, 'm1': m1, 'm2': m2, 'b1': b1, 'b2': b2, 'c1': c1, 'c2': c2, 'c3': c3_planted(meta('c3'), writes), 'c4': c4_planted(meta('c4')),
            'c5': c4_planted(meta('c5'), d1=1200, dw=300, call='c5')}


# planted c3 EXPLAIN nodes (INVENTED: no c3 answer exists yet). Execution time = the timed CURRENT, so node ms are the
# scaled ms (x1.000). Index: 0 ModifyTable, 1 Hash Join, 2 Nested Loop, 3 HashAggregate, 4 Limit (the walk), 5 its pkey
# scan, 6 the inner pkey probe, 7 Hash (over the messages), 8 the messages Seq Scan
C3_PLANT_NODES = [
    {'p': '0', 't': 'ModifyTable', 'rel': 'idxprobe4271_links', 'ms': 2219.3, 'rows': 0, 'loops': 1},
    {'p': '0.0', 't': 'Hash Join', 'jt': 'Inner', 'ms': 1100.0, 'rows': 7500, 'loops': 1},
    {'p': '0.0.0', 't': 'Nested Loop', 'jt': 'Inner', 'ms': 1000.0, 'rows': 7500, 'loops': 1},
    {'p': '0.0.0.0', 't': 'Aggregate', 'ms': 945.0, 'rows': 7500, 'loops': 1},
    {'p': '0.0.0.0.0', 't': 'Limit', 'ms': 940.0, 'rows': 7500, 'loops': 1},
    {'p': '0.0.0.0.0.0', 't': 'Index Scan', 'rel': 'idxprobe4271_links', 'idx': 'idxprobe4271_links_pkey', 'ms': 935.0, 'rows': 7500, 'rf': 82500, 'loops': 1},
    {'p': '0.0.0.1', 't': 'Index Scan', 'rel': 'idxprobe4271_links', 'idx': 'idxprobe4271_links_pkey', 'ms': 0.005, 'rows': 1, 'loops': 7500},
    {'p': '0.0.1', 't': 'Hash', 'ms': 60.0, 'rows': 34616, 'loops': 1},
    {'p': '0.0.1.0', 't': 'Seq Scan', 'rel': 'idxprobe4271_msgs', 'ms': 30.0, 'rows': 34616, 'loops': 1},
]
C3_PLANT_MS = {'current-1': 2219.3, 'current-explain': 3000.0, 'b': 1200.0, 'c': 1500.0, 'a': 800.0, 'own': 1761.0, 'current-last': 2300.0}


def c3_planted(meta_, writes):
    runs = []
    for i, (name, _, ex) in enumerate(C3_RUNS, 1):
        r = {'i': i, 'run': name, 'elapsed_ms': 9600.0 + 2500 * i, 'pred_ms': 5800, 'db_bytes': 224800000 + 2900000 * i,
             'heap_bytes': 29491200 + 2400000 * i, 'indexes_bytes': 12525568 + 300000 * i, 'rows_before': C1_LINKS, 'null_before': C3_NULL,
             'plan': {'nodes': ['Hash', 'Hash Join', 'Index Scan', 'Limit', 'ModifyTable', 'Nested Loop', 'Seq Scan'], 'indexes': ['idxprobe4271_links_pkey'], 'cost': 31000.5},
             'ms': C3_PLANT_MS[name], 'wal_bytes': 5754472, 'updated': C3_NULL, 'hot': 4, 'links_fetched': 40000, 'links_hit': 40000,
             'msgs_fetched': 1500, 'msgs_hit': 1500, 'index_gone': True}
        if ex:
            r['explain'] = {'top': {'Planning Time': 0.6, 'Execution Time': 2219.3, 'Triggers': []}, 'nodes': json.loads(json.dumps(C3_PLANT_NODES))}
        else:
            r['row_count'] = C3_NULL
        if name == 'a':
            r.update({'index_ms': 60.0, 'index_bytes': 237568, 'index_flags': {'indcheckxmin': False, 'indisvalid': True, 'indisready': True}})
        runs.append(r)
    st = {'label': f'c3-{C1_LINKS // 1000}k', 'repeat': False, 'grow': [], 'grow_ms': 7900.0, 'links': C1_LINKS, 'synthetic_links': C1_LINKS,
          'synthetic_messages': 34616, 'link_indexes_ms': 540.0, 'analyze_before_ms': 800.0, 'msgs': 34616,
          'jit': {'jit': 'on', 'jit_above_cost': '100000', 'jit_inline_above_cost': '500000', 'jit_optimize_above_cost': '500000'},
          'heap_bytes': 29491200, 'indexes_bytes': 12525568, 'db_bytes': 224800000, 'runs': runs, 'rows_after': C1_LINKS, 'null_after': C3_NULL,
          'db_bytes_after': 245000000, 'heap_bytes_after': 46000000, 'indexes_bytes_after': 15000000}
    return {'meta': meta_, 'main_err': None, 'copy_load': {'links': 0, 'real_rows_skipped_for_size': False, 'ms': 5, 'not_null_copied': True},
            'stages': [st], 'writes': {COPY_L: {'ins': C1_LINKS, 'upd': 7 * C3_NULL, 'del': 0}, COPY_M: {'ins': 34616, 'upd': 0, 'del': 0}},
            'db_bytes_end': 245000000}


def c4_plan(exec_ms, dirt, seq_dirty=False, fpi=0):
    """planted shape-b plan (INVENTED, the node shape of c3's measured plans without the Sort): ModifyTable over a Nested Loop
    over a semi Hash Join (links Seq Scan; Hash over the LIMIT subquery's Seq Scan) and a messages pkey probe. Root time =
    execution time; dirtied on the root, or on the outer Seq Scan (and so, inclusive, on every node above it)"""
    sd = dirt if seq_dirty else 0
    n = [
        {'p': '0', 't': 'ModifyTable', 'rel': 'idxprobe4271_links', 'ms': exec_ms, 'rows': 0, 'loops': 1, 'read': 0, 'dirtied': dirt, 'written': 0, 'wrec': 15000, 'wfpi': fpi, 'wbytes': 5800000},
        {'p': '0.0', 't': 'Nested Loop', 'jt': 'Inner', 'ms': 100.0, 'rows': 7500, 'loops': 1, 'dirtied': sd},
        {'p': '0.0.0', 't': 'Hash Join', 'jt': 'Semi', 'ms': 65.0, 'rows': 7500, 'loops': 1, 'dirtied': sd},
        {'p': '0.0.0.0', 't': 'Seq Scan', 'rel': 'idxprobe4271_links', 'ms': 33.0, 'rows': 7500, 'rf': 82500, 'loops': 1, 'dirtied': sd},
        {'p': '0.0.0.1', 't': 'Hash', 'ms': 20.0, 'rows': 7500, 'loops': 1, 'dirtied': 0},
        {'p': '0.0.0.1.0', 't': 'Subquery Scan', 'ms': 19.0, 'rows': 7500, 'loops': 1, 'dirtied': 0},
        {'p': '0.0.0.1.0.0', 't': 'Limit', 'ms': 18.0, 'rows': 7500, 'loops': 1, 'dirtied': 0},
        {'p': '0.0.0.1.0.0.0', 't': 'Seq Scan', 'rel': 'idxprobe4271_links', 'ms': 17.0, 'rows': 7500, 'rf': 20000, 'loops': 1, 'dirtied': 0},
        {'p': '0.0.1', 't': 'Index Scan', 'rel': 'idxprobe4271_msgs', 'idx': 'idxprobe4271_msgs_pkey', 'ms': 0.004, 'rows': 1, 'loops': 7500, 'dirtied': 0},
    ]
    return {'top': {'Planning Time': 0.4, 'Execution Time': exec_ms, 'Triggers': []}, 'nodes': n}


C4_PLANT_MS = [1800.0, 560.0, 545.0, 580.0]


C5_PLANT_MS = [1500.0, 450.0, 460.0, 700.0]


def c4_planted(meta_, d1=3600, dw=310, seq_dirty=False, call='c4'):
    cfg = C4_CFG[call]
    chunks = []
    for k in range(1, C4_CHUNKS + 1):
        mode = cfg['modes'][k - 1]
        nb = c4_expected_null(k, call)
        pms = (C4_PLANT_MS if call == 'c4' else C5_PLANT_MS)[k - 1]
        ch = {'chunk': k, 'mode': mode, 'elapsed_ms': 9300.0 + 1500 * k, 'pred_ms': 9000, 'db_bytes': 224900000 + 3000000 * k,
              'heap_bytes': 29491200 + 2400000 * k, 'indexes_bytes': 12525568 + 300000 * k, 'rows_before': C1_LINKS, 'null_before': nb,
              'ms': pms, 'wal_bytes': 5800000, 'updated': cfg['n'], 'hot': 3, 'links_fetched': 60000, 'links_hit': 60000,
              'msgs_fetched': 7502, 'msgs_hit': 7502, 'rows_after': C1_LINKS, 'null_after': nb - cfg['n']}
        if call == 'c5':
            ch.update({'heap_bytes_after': ch['heap_bytes'] + 800000, 'indexes_bytes_after': ch['indexes_bytes'] + 300000})
        if mode == 'plain':
            ch['row_count'] = cfg['n']
        else:
            ch['explain'] = c4_plan(pms - 2, d1 if k == 1 else dw, seq_dirty and k == 1, fpi=0)
        chunks.append(ch)
    st = {'label': f'{call}-{C1_LINKS // 1000}k', 'repeat': False, 'grow': [], 'grow_ms': 7900.0, 'links': C1_LINKS, 'synthetic_links': C1_LINKS,
          'synthetic_messages': 34616, 'link_indexes_ms': 410.0, 'analyze_before_ms': 850.0, 'msgs': 34616, 'jit': {'jit': 'off', 'jit_above_cost': '100000'},
          'block_size': 8192, 'links_pages': 3600, 'links_index_pages': 1529, 'msgs_pages': 1443, 'msgs_index_pages': 160,
          'heap_bytes': 29491200, 'indexes_bytes': 12525568, 'db_bytes': 224900000, 'chunks': chunks, 'check_ms': 300.0, 'check_null': 0,
          'check_mismatched': 0, 'db_bytes_after': 243600000, 'heap_bytes_after': 39000000, 'indexes_bytes_after': 13800000}
    return {'meta': meta_, 'main_err': None, 'copy_load': {'links': 0, 'real_rows_skipped_for_size': False, 'ms': 5, 'not_null_copied': True},
            'stages': [st], 'writes': {COPY_L: {'ins': C1_LINKS, 'upd': cfg['null'], 'del': 0}, COPY_M: {'ins': 34616, 'upd': 0, 'del': 0}},
            'db_bytes_end': 243600000}


def c3_run_walk(elapsed0=9700.0, db0=224500000.0, run_ms=None, run_b=2900000.0):
    """the c3 run guards replayed (a mirror of shape_stage_sql): [(run, None | 'time' | 'size')], end ms, end bytes, peak bytes"""
    run_ms = run_ms or {'current-1': 2219.3, 'current-explain': 3000.0, 'b': 1500.0, 'c': 1800.0, 'a': 1900.0, 'own': 2000.0, 'current-last': 2400.0}
    cur, el, db, out, peak = None, elapsed0, db0, [], db0
    n = len(C3_RUNS)
    for i, (name, _, _) in enumerate(C3_RUNS, 1):
        base = cur if cur is not None else C3_RUN0_MS
        pred = base * (C3_EXPLAIN_X if name == 'current-explain' else C3_RUN_X) + (C3_IDX_MS if name == 'a' else 0) + (base * C3_RUN_X if i < n else 0)
        pred_b = db + C3_RUN_B * (2 if i < n else 1) + (C3_IDX_B if name == 'a' else 0)
        if el + pred + RESERVE_MS > C1_LIMIT_MS:
            out.append((name, 'time'))
            continue
        if pred_b > CAP_BYTES - MARGIN_BYTES:
            out.append((name, 'size'))
            continue
        el += run_ms[name] + 60
        db += run_b
        peak = max(peak, db)
        if i == 1:
            cur = run_ms[name]
        out.append((name, None))
    return out, el, db, peak


def guard_walk_shape(call, real, grow_us=80.0, db0=169735859, true_bpl=475.0):
    """c3's and c4's growth guard replayed (a mirror of grow_loop's c3/c4 branch): [(label, links, skipped)]"""
    nl, bpl, upl, elapsed = real, float(BPL0), float(UPL0), 300.0
    db = db0 + real * true_bpl
    out = []
    for label, target, _ in STAGES[call]:
        tgt = int(target)
        while nl < tgt:
            k = min(CHUNK, tgt - nl)
            if db + k * bpl + (nl + k) * C1_LINKIDX_BPR + (C3_GROW_RUNS * C3_RUN_B if call in SHAPE_CALLS else C4_CFG[call]['grow_b']) > CAP_BYTES - MARGIN_BYTES:
                break
            if elapsed + k * upl / 1000.0 + (nl + k) * (C3_US if call in SHAPE_CALLS else C4_US) / 1000.0 + RESERVE_MS > C1_LIMIT_MS:
                break
            elapsed += k * grow_us / 1000.0
            db += k * true_bpl
            nl += k
            upl, bpl = grow_us, true_bpl
        out.append((label, nl, False))
    return out


def guard_walk(call, real, grow_us=30.0, win_us=15.0, true_bpl=420.0, idx_bpl=58.0, db0=169678515, min_prev=None,
               bf_true_bpl=470.0, bf_us=120.0, bf_bytes=650.0):
    """the call's time and size guards replayed in Python (a mirror of stage_sql, kept beside it): what each stage would
    reach, at nominal rates, on a database holding `real` links. Returns [(label, links, skipped)]."""
    min_prev = MIN_PREV if min_prev is None else min_prev
    if call in NEW_FIX:
        return guard_walk_shape(call, real)
    if call in CHUNK_CALLS:
        return guard_walk_chunk(call, real, grow_us=grow_us, db0=db0, true_bpl=bf_true_bpl)
    nl, prev_n, prev_ms, bpl, upl = real, None, None, float(BPL0), float(UPL0)
    elapsed = 2000.0 if REAL_RUN[call] else 300.0
    db = db0 + real * true_bpl
    out = []
    pred_win = lambda n: prev_ms * (n / max(prev_n, 1)) ** EXPONENT_GUARD if prev_ms is not None else n * WIN_US / 1000.0 + 300
    bfc = call in BACKFILL_CALLS
    tb = bf_true_bpl if bfc else true_bpl
    for label, target, repeat in STAGES[call]:
        tgt = {'0': 0, 'x_copied + 2000': real + 2000}.get(target, None)
        tgt = int(target) if tgt is None else tgt
        while not repeat and nl < tgt:
            k = min(CHUNK, tgt - nl)
            if db + k * bpl + (nl + k) * (IDX_BPR + (BF_BPR if bfc else 0)) > CAP_BYTES - MARGIN_BYTES:
                break
            if elapsed + k * upl / 1000.0 + pred_win(nl + k) + (nl + k) * (BF_US if bfc else 0) / 1000.0 + RESERVE_MS > LIMIT_MS:
                break
            elapsed += k * grow_us / 1000.0
            db += k * tb
            nl += k
            upl, bpl = grow_us, tb
        if bfc:
            if elapsed + nl * BF_US / 1000.0 + pred_win(nl) + RESERVE_MS > LIMIT_MS:
                out.append((label + ' backfill', nl, True))
            else:
                elapsed += nl * bf_us / 1000.0 + 500
                db += nl * bf_bytes
        if elapsed + pred_win(nl) + RESERVE_MS > LIMIT_MS or db + nl * IDX_BPR > CAP_BYTES - MARGIN_BYTES:
            out.append((label, nl, True))
            continue
        win = nl * win_us / 1000.0 + 5
        elapsed += win + nl * 0.005 + 200
        db += nl * idx_bpl
        if nl >= min_prev:
            prev_n, prev_ms = nl, win
        out.append((label, nl, False))
    return out


def guard_walk_chunk(call, real, grow_us=80.0, db0=169711283, true_bpl=470.0, after_us=70.0, after_bytes=None):
    """c1's guards replayed (a mirror of chunk_stage_sql and grow_loop): [(label, links, skipped)]"""
    nl, bpl, upl, elapsed = real, float(BPL0), float(UPL0), 300.0
    db = db0 + real * true_bpl
    out = []
    for label, target, _ in STAGES[call]:
        tgt = int(target)
        while nl < tgt:
            k = min(CHUNK, tgt - nl)
            if db + k * bpl + (nl + k) * (C1_LINKIDX_BPR + 2 * IDX_BPR) + CHUNK_N[call] * C1_CHUNK_BPR_BY[call] > CAP_BYTES - MARGIN_BYTES:
                break
            if elapsed + k * upl / 1000.0 + (nl + k) * C1_US / 1000.0 + RESERVE_MS > C1_LIMIT_MS:
                break
            elapsed += k * grow_us / 1000.0
            db += k * true_bpl
            nl += k
            upl, bpl = grow_us, true_bpl
        db += nl * (140 + IDX_BPR)
        if elapsed + nl * C1_US / 1000.0 + RESERVE_MS > C1_LIMIT_MS:
            out.append((label, nl, True))
            continue
        elapsed += nl * after_us / 1000.0
        db += min(CHUNK_N[call], nl) * (after_bytes if after_bytes is not None else 520.0)
        if db + nl * IDX_BPR > CAP_BYTES - MARGIN_BYTES:
            out.append((label, nl, True))
            continue
        out.append((label, nl, False))
    return out


def mutate(ans, path, value):
    """a deep copy with path set to value (KeyError: removed)"""
    out = json.loads(json.dumps(ans))
    d = out
    for p in path[:-1]:
        d = d[p]
    if value is KeyError:
        if isinstance(d, dict):
            d.pop(path[-1], None)
        else:
            d.pop(path[-1])
    else:
        d[path[-1]] = value
    return out


def wrap_all(answers, sep='\nkt-sql: HTTP 400\n'):
    return sep.join('ERROR: P0001: ' + MARK + ' ' + json.dumps(a) for a in answers.values())


def selftest(green_ok=False):
    good = planted()
    mut = mutate
    m2_short = mut(mut(good, ['m2', 'stages', 0], dict(good['m2']['stages'][0], links=140000, synthetic_links=140000,
                                                       grow=[{'stop': 'size', 'at': 140000}])),
                   ['m2', 'stages', 1], {'label': '153k-repeat', 'repeat': True, 'skipped': True, 'why': 'size', 'links': 140000})
    cases = [  # (what, answers, calls judged, expect problems, path proven changed, a line the output must contain)
        ('three good answers', good, None, False, None, 'LOCK ESTIMATE at 153,386 links'),
        ('a write to a table outside the list (m2 public.cloud_message_links)', mut(good, ['m2', 'writes', 'public.cloud_message_links'], {'ins': 1, 'upd': 0, 'del': 0}),
         None, True, ['m2', 'writes', 'public.cloud_message_links'], None),
        ('a write to auth.users (s0)', mut(good, ['s0', 'writes', 'auth.users'], {'ins': 1, 'upd': 0, 'del': 0}), ('s0',), True, ['s0', 'writes', 'auth.users'], 'STRUCTURE FAILED'),
        ('no write list (m1)', mut(good, ['m1', 'writes'], KeyError), None, True, ['m1', 'writes'], None),
        ('the write counter saw no copy insert (s0)', mut(good, ['s0', 'writes', COPY_L, 'ins'], 0), ('s0',), True, ['s0', 'writes', COPY_L, 'ins'], 'STRUCTURE FAILED'),
        ('a main-block error (m2)', mut(good, ['m2', 'main_err'], 'ERROR 55P03 lock timeout'), None, True, ['m2', 'main_err'], None),
        ('the real run errored (s0)', mut(good, ['s0', 'real', 'err'], '42501 must be owner of index'), ('s0',), True, ['s0', 'real', 'err'], 'STRUCTURE FAILED'),
        ('the real run left the index out (s0 restored)', mut(good, ['s0', 'real', 'restored', 'index_valid'], None), ('s0',), True,
         ['s0', 'real', 'restored', 'index_valid'], 'STRUCTURE FAILED'),
        ('the real run ran nine statements (s0)', mut(good, ['s0', 'real', 'statements', 9], KeyError), ('s0',), True, ['s0', 'real', 'statements', 9], 'STRUCTURE FAILED'),
        ('the 6-argument reader at an older body (m1)', mut(good, ['m1', 'meta', 'reader_md5'], 'affe14f625104362c901139075341e9c'), None, True, ['m1', 'meta', 'reader_md5'], None),
        ('the post-check failed on the index too (s0)', mut(good, ['s0', 'real', 'postcheck_raised'], 'POST-CHECK 20261220130000 FAILED: {pre_read,"index definition"} (index '
         + WANT_REAL_IDX + ')'), ('s0',), True, ['s0', 'real', 'postcheck_raised'], 'STRUCTURE FAILED'),
        ('the restore left a 6-argument reader behind (s0)', mut(good, ['s0', 'real', 'restored', 'reader_md5'], READER_NEW_MD5), ('s0',), True,
         ['s0', 'real', 'restored', 'reader_md5'], 'STRUCTURE FAILED'),
        ('the state right after 130000 (6-argument reader live, post-check clean)', mut(mut(mut(mut(mut(mut(good, ['s0', 'meta', 'reader_md5'], READER_NEW_MD5),
         ['s0', 'real', 'postcheck_raised'], KeyError), ['s0', 'real', 'restored', 'reader_md5'], READER_NEW_MD5), ['s0', 'real', 'pre_meta_set'], True),
         ['s0', 'meta', 'reader7_md5'], None), ['s0', 'real', 'restored', 'reader7_md5'], None), ('s0',), False, ['s0', 'meta', 'reader_md5'], 's0: structure OK'),
        ('m1 grew to one size only (the guard stopped it)', mut(mut(good, ['m1', 'stages', 2], {'label': '40k', 'skipped': True, 'why': 'time', 'links': 20000}),
         ['m1', 'stages', 3], {'label': '80k', 'skipped': True, 'why': 'time', 'links': 20000}), None, True, ['m1', 'stages', 2], None),
        ('130000 not in the ledger (s0)', mut(good, ['s0', 'meta', 'ledger'], ['20261220120000']), ('s0',), True, ['s0', 'meta', 'ledger'], 'STRUCTURE FAILED'),
        ('a copy recount of 3 (m2 153k-repeat)', mut(good, ['m2', 'stages', 1, 'recount'], 3), None, True, ['m2', 'stages', 1, 'recount'], None),
        ('a copy index of another shape (m1 40k)', mut(good, ['m1', 'stages', 2, 'index_def'], 'CREATE INDEX idxprobe4271_deal_sort_idx ON public.idxprobe4271_links USING btree (cloud_deal_id, sort_at, cloud_message_id) WHERE (removed_at IS NULL)'),
         None, True, ['m1', 'stages', 2, 'index_def'], None),
        ('duplicate message-deal pairs (m2 153k)', mut(good, ['m2', 'stages', 0, 'pairs_unique'], False), None, True, ['m2', 'stages', 0, 'pairs_unique'], None),
        ('s0 reader page 1 not on the new index at 2,000 links: reported, not a problem', mut(good, ['s0', 'stages', 1, 'reader', 'indexes'], ['idxprobe4271_msgs_pkey']),
         ('s0',), False, ['s0', 'stages', 1, 'reader', 'indexes'], 's0: structure OK'),
        ('m1 80k reader page 1 not on the new index', mut(good, ['m1', 'stages', 3, 'reader', 'indexes'], ['idxprobe4271_msgs_pkey']), None, True,
         ['m1', 'stages', 3, 'reader', 'indexes'], None),
        ('s0 grow added 1,999', mut(good, ['s0', 'stages', 1, 'synthetic_links'], 1999), ('s0',), True, ['s0', 'stages', 1, 'synthetic_links'], 'STRUCTURE FAILED'),
        ('m2 stopped by the size guard at 140,000: extrapolated, not a problem', m2_short, None, False, ['m2', 'stages', 1], 'EXTRAPOLATED from 140,000 links'),
        ('a stage without notnull_ms (m1 20k)', mut(good, ['m1', 'stages', 1, 'notnull_ms'], KeyError), None, True, ['m1', 'stages', 1, 'notnull_ms'], None),
        ('a missing call (m1)', mut(good, ['m1'], KeyError), None, True, ['m1'], None),
        ('lock_timeout 0 in the session (m2)', mut(good, ['m2', 'meta', 'settings', 'lock_timeout'], '0'), None, True, ['m2', 'meta', 'settings', 'lock_timeout'], None),
        ('statement_timeout 2min in the session (s0)', mut(good, ['s0', 'meta', 'settings', 'statement_timeout'], '2min'), ('s0',), True,
         ['s0', 'meta', 'settings', 'statement_timeout'], 'STRUCTURE FAILED'),
        ('the serial build not forced (b2)', mut(good, ['b2', 'meta', 'settings_forced'], {'max_parallel_maintenance_workers': '2', 'maintenance_work_mem': '64MB'}),
         None, True, ['b2', 'meta', 'settings_forced'], None),
        ('the backfill left 2 links off their key (b1)', mut(good, ['b1', 'stages', 0, 'bf_mismatched'], 2), None, True, ['b1', 'stages', 0, 'bf_mismatched'], None),
        ('the backfill updated a link twice (b2)', mut(good, ['b2', 'stages', 0, 'bf_tuples_updated'], 60001), None, True, ['b2', 'stages', 0, 'bf_tuples_updated'], None),
        ('the backfill skipped by the time guard (b2)', mut(good, ['b2', 'stages', 0, 'bf_ms'], KeyError), None, True, ['b2', 'stages', 0, 'bf_ms'], None),
        ('the recount join changed after ANALYZE: a note', mut(good, ['m2', 'stages', 0, 'recount_plan_analyzed', 'nodes'], ['Aggregate', 'Merge Join']), None, False,
         ['m2', 'stages', 0, 'recount_plan_analyzed', 'nodes'], "the recount's join changed after ANALYZE"),
        ('the test database could build in parallel: a note', good, None, False, None, 'could build the index in parallel'),
        ('only the backfill calls: the backfill estimate', {'b1': good['b1'], 'b2': good['b2']}, ('b1', 'b2'), False, None, 'BACKFILL ESTIMATE'),
        ('only s0 sent, judged as s0', {'s0': good['s0']}, ('s0',), False, None, 's0: structure OK'),
        ('the lock estimate as low/centre/high with the 6 s line', good, None, False, None, 'LOCK low/centre/high: 1.08 / 1.08 / 1.08 s; wide band x1.2 on low to x2.0 on high: 1.30-2.17 s; 6 s line: band top 2.17 s is under 6 s'),
        ('c1 alone: the chunk estimate', {'c1': good['c1']}, ('c1',), False, None, f'CHUNK ESTIMATE at {C1_NULL:,} of {PROD_LINKS:,}:'),
        ('c1 alone: traced', {'c1': good['c1']}, ('c1',), False, None, 'TRACED: '),
        ('c1 alone: band top under 6 s', {'c1': good['c1']}, ('c1',), False, None, 'CHUNK VERDICT: band top 5.45 s is under 6 s'),
        ('c1 chunk slow: band top NOT under 6 s (reported, not a problem)', mut(good, ['c1', 'stages', 0, 'bf_update_ms'], 4000.0), ('c1',), False,
         ['c1', 'stages', 0, 'bf_update_ms'], 'is NOT under 6 s'),
        ('c1 plain index flagged too: UNTRACED', mut(good, ['c1', 'stages', 0, 'plain_flags', 'indcheckxmin'], True), ('c1',), True,
         ['c1', 'stages', 0, 'plain_flags', 'indcheckxmin'], 'UNTRACED: '),
        ('c1 backfilled index not flagged: UNTRACED', mut(good, ['c1', 'stages', 0, 'idx_flags', 'indcheckxmin'], False), ('c1',), True,
         ['c1', 'stages', 0, 'idx_flags', 'indcheckxmin'], 'UNTRACED: '),
        ('c1 plain reader off the sort index: UNTRACED', mut(good, ['c1', 'stages', 0, 'plain_reader', 'indexes'], ['idxprobe4271_links_deal_idx']), ('c1',), True,
         ['c1', 'stages', 0, 'plain_reader', 'indexes'], 'UNTRACED: '),
        ('c1 reader after ANALYZE back on the sort index: UNTRACED', mut(good, ['c1', 'stages', 0, 'reader', 'indexes'], [COPY_IDX]), ('c1',), True,
         ['c1', 'stages', 0, 'reader', 'indexes'], 'UNTRACED: '),
        ('c1 chunk updated a link twice', mut(good, ['c1', 'stages', 0, 'bf_tuples_updated'], C1_NULL + 1), ('c1',), True, ['c1', 'stages', 0, 'bf_tuples_updated'], None),
        ('c1 chunk left a NULL', mut(good, ['c1', 'stages', 0, 'bf_null_after'], 1), ('c1',), True, ['c1', 'stages', 0, 'bf_null_after'], None),
        ('c1 chunk not measured', mut(good, ['c1', 'stages', 0, 'bf_update_ms'], KeyError), ('c1',), True, ['c1', 'stages', 0, 'bf_update_ms'], 'CHUNK ESTIMATE: no chunk measured'),
        ('c1 grown to 75,000 only (guard stop): a problem', mut(mut(mut(mut(mut(good, ['c1', 'stages', 0, 'links'], 75000), ['c1', 'stages', 0, 'bf_rows'], 75000),
         ['c1', 'stages', 0, 'bf_null_before'], 22500), ['c1', 'stages', 0, 'bf_updated'], 22500), ['c1', 'stages', 0, 'bf_tuples_updated'], 22500), ('c1',), True,
         ['c1', 'stages', 0, 'links'], None),
        ('c1 production rows wider than the copy: scaled by production pages', mut(good, ['c1', 'stages', 0, 'links_width', 'null_weighted'], 200.0), ('c1',), False,
         ['c1', 'stages', 0, 'links_width', 'null_weighted'], 'SCALED BY PRODUCTION PAGES (5,966 over the copy'),
        ('c1 copy rows at least as wide: linear by links', good, ('c1',), False, None, 'EXTRAPOLATED linearly by links (90,000 to 153,386)'),
        ('c1 width not read: the larger factor', mut(good, ['c1', 'stages', 0, 'links_width'], KeyError), ('c1',), False,
         ['c1', 'stages', 0, 'links_width'], 'by the larger of links and pages'),
        ('c1 the row-width line quotes production', good, ('c1',), False, None, 'production 278 / 232.2 B; copy messages 330 / 301.2 B, production 411 / 336.9 B'),
        ('c1 wrote a real table', mut(good, ['c1', 'writes', 'public.cloud_message_links'], {'ins': 0, 'upd': 1, 'del': 0}), ('c1',), True,
         ['c1', 'writes', 'public.cloud_message_links'], None),
        # SR row 14ebbfaf S1: the production-pages case asserts the verdict number (5.52 s by pages, 5.45 s by links), and the width
        # comparison is swept at and around production's null-weighted 232.2 B and between it and the summed 278 B
        ('c1 production rows wider (copy 200 B): the verdict number is the pages factor', mut(good, ['c1', 'stages', 0, 'links_width', 'null_weighted'], 200.0), ('c1',), False, ['c1', 'stages', 0, 'links_width', 'null_weighted'],
         'CHUNK VERDICT: band top 5.52 s is under 6 s'),
        ('c1 copy 232.1 B (just under production): pages', mut(good, ['c1', 'stages', 0, 'links_width', 'null_weighted'], 232.1), ('c1',), False, ['c1', 'stages', 0, 'links_width', 'null_weighted'], 'SCALED BY PRODUCTION PAGES (5,966 over the copy'),
        ('c1 copy 232.2 B (equal to production): linear', mut(good, ['c1', 'stages', 0, 'links_width', 'null_weighted'], 232.2), ('c1',), False, ['c1', 'stages', 0, 'links_width', 'null_weighted'], 'EXTRAPOLATED linearly by links (90,000 to 153,386)'),
        ('c1 copy 250 B (between 232.2 and 278): linear, label', mut(good, ['c1', 'stages', 0, 'links_width', 'null_weighted'], 250.0), ('c1',), False, ['c1', 'stages', 0, 'links_width', 'null_weighted'], 'EXTRAPOLATED linearly by links (90,000 to 153,386)'),
        ('c1 copy 250 B (between 232.2 and 278): the verdict number is the links factor', mut(good, ['c1', 'stages', 0, 'links_width', 'null_weighted'], 250.0), ('c1',), False, ['c1', 'stages', 0, 'links_width', 'null_weighted'],
         'CHUNK VERDICT: band top 5.45 s is under 6 s'),
        # c2: the chunk of 7,500 on the same 90,000 copy
        ('c2 alone: the chunk estimate', {'c2': good['c2']}, ('c2',), False, None, f"CHUNK ESTIMATE at {CHUNK_N['c2']:,} of {PROD_LINKS:,}:"),
        ('c2 alone: the verdict number', {'c2': good['c2']}, ('c2',), False, None, 'CHUNK VERDICT: band top 2.90 s is under 6 s'),
        ('c2 alone: traced', {'c2': good['c2']}, ('c2',), False, None, 'TRACED: '),
        ('c2 chunk slow: band top NOT under 6 s (reported, not a problem)', mut(good, ['c2', 'stages', 0, 'bf_update_ms'], 3000.0), ('c2',), False,
         ['c2', 'stages', 0, 'bf_update_ms'], 'CHUNK VERDICT: band top 12.27 s is NOT under 6 s'),
        ('c2 grown to 75,000 only (guard stop): a problem', mut(mut(mut(mut(mut(good, ['c2', 'stages', 0, 'links'], 75000), ['c2', 'stages', 0, 'bf_rows'], 75000),
         ['c2', 'stages', 0, 'bf_null_before'], 5625), ['c2', 'stages', 0, 'bf_updated'], 5625), ['c2', 'stages', 0, 'bf_tuples_updated'], 5625), ('c2',), True,
         ['c2', 'stages', 0, 'links'], None),
        ("c2 planted c1's 30,000 NULL: a problem", mut(good, ['c2', 'stages', 0, 'bf_null_before'], C1_NULL), ('c2',), True, ['c2', 'stages', 0, 'bf_null_before'], None),
        ('c2 chunk left a NULL', mut(good, ['c2', 'stages', 0, 'bf_null_after'], 1), ('c2',), True, ['c2', 'stages', 0, 'bf_null_after'], None),
        ('c1 and c2: the chunk statement is linear in the chunk size', good, ('c1', 'c2'), False, None, 'CHUNK LINEARITY'),
        ('c1 and c2: the ratio line reads x1.00 when linear', good, ('c1', 'c2'), False, None, 'x1.00'),
        ('c1 and c2: the ratio line reads x2.00 when c2 costs twice a link', mut(good, ['c2', 'stages', 0, 'bf_update_ms'], 500.0), ('c1', 'c2'), False,
         ['c2', 'stages', 0, 'bf_update_ms'], 'x2.00'),
    ]
    # c3: the shapes. R(k, ...) a run's field, N(i, ...) an EXPLAIN node's field (C3_PLANT_NODES order)
    R = lambda k, *x: ['c3', 'stages', 0, 'runs', k] + list(x)
    N = lambda i, *x: R(1, 'explain', 'nodes', i) + list(x)
    c3o = ('c3',)
    msg_ix = {'p': '0.0.1', 't': 'Index Scan', 'rel': 'idxprobe4271_msgs', 'idx': 'idxprobe4271_msgs_pkey', 'ms': 0.004, 'rows': 1, 'loops': 7500}
    cases += [
        ('c3 alone: clean, the run order', good, c3o, False, None, 'C3 RUN ORDER: current-1, current-explain, b, c, a, own, current-last'),
        ('c3 alone: the winner is b ((a) faster but an extra object)', good, c3o, False, None, 'WINNER: shape b (1,200.0 ms, band top 4.09 s under 6 s'),
        ('c3 (a) the only shape passing: none passes', mut(mut(good, R(2, 'ms'), 3000.0), R(3, 'ms'), 3000.0), c3o, False, R(2, 'ms'), 'WINNER: none passes'),
        ('c3 b at 1,760 ms: band top under 6 s', mut(good, R(2, 'ms'), 1760.0), c3o, False, R(2, 'ms'), '1760.0 ms (after 15,000 undone versions), updated 7500'),
        ('c3 b at 1,760 ms: the verdict', mut(good, R(2, 'ms'), 1760.0), c3o, False, R(2, 'ms'), 'band x1.2-x2.0: 3.60-6.00 s: UNDER 6 s'),
        ('c3 b at 1,761 ms: band top NOT under 6 s', mut(good, R(2, 'ms'), 1761.0), c3o, False, R(2, 'ms'), 'band x1.2-x2.0: 3.60-6.00 s: NOT under 6 s'),
        ('c3 CURRENT verdict on its slower plain run (first 1,000 under, last 1,800 not: none passes)', mut(mut(mut(mut(good, R(0, 'ms'), 1000.0), R(6, 'ms'), 1800.0),
         R(2, 'ms'), 3000.0), R(3, 'ms'), 3000.0), c3o, False, R(6, 'ms'), 'WINNER: none passes'),
        ('c3 the cache line', good, c3o, False, None, 'CACHE: CURRENT last / first = 2,300.0 / 2,219.3 ms = x1.04'),
        ('c3 restore count 7,499 before run b', mut(good, R(2, 'null_before'), 7499), c3o, True, R(2, 'null_before'), None),
        ('c3 restore count 0 before run c, c fast on 0 rows', mut(mut(mut(good, R(3, 'null_before'), 0), R(3, 'updated'), 0), R(3, 'ms'), 5.0), c3o, True,
         R(3, 'null_before'), None),
        ('c3 restore count after the last run 7,499', mut(good, ['c3', 'stages', 0, 'null_after'], 7499), c3o, True, ['c3', 'stages', 0, 'null_after'], None),
        ('c3 shape c updated 7,499', mut(good, R(3, 'updated'), 7499), c3o, True, R(3, 'updated'), None),
        ('c3 shape c updated 7,499 cannot win', mut(mut(mut(good, R(3, 'updated'), 7499), R(3, 'ms'), 100.0), R(2, 'ms'), 3000.0), c3o, True, R(3, 'updated'), 'WINNER: none passes'),
        ('c3 the EXPLAIN run updated 7,499', mut(good, R(1, 'updated'), 7499), c3o, True, R(1, 'updated'), None),
        ('c3 growth short (75,000, guard stop)', mut(mut(good, ['c3', 'stages', 0, 'links'], 75000), ['c3', 'stages', 0, 'grow'], [{'stop': 'size', 'at': 75000}]), c3o, True,
         ['c3', 'stages', 0, 'links'], None),
        ("c3 (a)'s index left behind", mut(good, R(4, 'index_gone'), False), c3o, True, R(4, 'index_gone'), None),
        ('c3 a shape errored', mut(good, R(5, 'err'), '42883 operator does not exist: uuid >= text'), c3o, True, R(5, 'err'), None),
        ('c3 CURRENT last skipped: a problem', mut(good, R(6), {'i': 7, 'run': 'current-last', 'skipped': True, 'why': 'time'}), c3o, True, R(6), None),
        ('c3 the EXPLAIN run skipped: a problem, no FIXED PART', mut(good, R(1), {'i': 2, 'run': 'current-explain', 'skipped': True, 'why': 'time'}), c3o, True, R(1),
         'FIXED PART: not made'),
        ('c3 own skipped for time: reported, not a problem', mut(good, R(5), {'i': 6, 'run': 'own', 'skipped': True, 'why': 'time'}), c3o, False, R(5), 'RUN 6 own (shape own): SKIPPED (time'),
        ('c3 runs out of order', mut(mut(good, R(2, 'run'), 'c'), R(3, 'run'), 'b'), c3o, True, R(2, 'run'), None),
        ('c3 FIXED PART: the planted walk CONFIRMED, hash and JIT RULED OUT', good, c3o, False, None, '(i) the ORDER BY id LIMIT walk: CONFIRMED'),
        ('c3 FIXED PART: hash small: RULED OUT', good, c3o, False, None, '(ii) a full hash over the messages copy: RULED OUT: Hash 60.0 ms'),
        ('c3 FIXED PART: no JIT block: RULED OUT', good, c3o, False, None, '(iii) JIT compilation: RULED OUT: no JIT block'),
        ('c3 FIXED PART: walk 648 ms: CONFIRMED', mut(good, N(4, 'ms'), 648.0), c3o, False, N(4, 'ms'), '(i) the ORDER BY id LIMIT walk: CONFIRMED: Limit 648.0 ms'),
        ('c3 FIXED PART: walk 647 ms: UNDECIDED', mut(good, N(4, 'ms'), 647.0), c3o, False, N(4, 'ms'), '(i) the ORDER BY id LIMIT walk: UNDECIDED: Limit 647.0 ms'),
        ('c3 FIXED PART: walk 194 ms: RULED OUT', mut(good, N(4, 'ms'), 194.0), c3o, False, N(4, 'ms'), '(i) the ORDER BY id LIMIT walk: RULED OUT: Limit 194.0 ms'),
        ('c3 FIXED PART: walk 195 ms: UNDECIDED', mut(good, N(4, 'ms'), 195.0), c3o, False, N(4, 'ms'), '(i) the ORDER BY id LIMIT walk: UNDECIDED: Limit 195.0 ms'),
        ('c3 FIXED PART: walk long but reads 7,500 for 7,500: UNDECIDED', mut(good, N(5, 'rf'), 0), c3o, False, N(5, 'rf'), '(i) the ORDER BY id LIMIT walk: UNDECIDED'),
        ('c3 FIXED PART: no Limit over the links: UNDECIDED', mut(good, N(4, 't'), 'Materialize'), c3o, False, N(4, 't'), '(i) the ORDER BY id LIMIT walk: UNDECIDED (no Limit'),
        ('c3 FIXED PART: hash 700 ms over every message: CONFIRMED', mut(good, N(7, 'ms'), 700.0), c3o, False, N(7, 'ms'), '(ii) a full hash over the messages copy: CONFIRMED'),
        ('c3 FIXED PART: hash 700 ms over 20,000 of 34,616: UNDECIDED', mut(mut(good, N(7, 'ms'), 700.0), N(7, 'rows'), 20000), c3o, False, N(7, 'rows'),
         '(ii) a full hash over the messages copy: UNDECIDED'),
        ('c3 FIXED PART: messages by pkey probes, no hash: RULED OUT', mut(mut(good, N(8), KeyError), N(7), msg_ix), c3o, False, N(7), '(ii) a full hash over the messages copy: RULED OUT: no Hash'),
        ('c3 FIXED PART: JIT 800 ms: CONFIRMED', mut(good, R(1, 'explain', 'top', 'JIT'), {'Functions': 20, 'Timing': {'Generation': {'Deform': 1.0, 'Total': 5.0}, 'Inlining': 300.0,
         'Optimization': 400.0, 'Emission': 95.0, 'Total': 800.0}}), c3o, False, R(1, 'explain', 'top', 'JIT'), '(iii) JIT compilation: CONFIRMED'),
        ('c3 FIXED PART: none confirmed: says so', mut(good, N(4, 'ms'), 300.0), c3o, False, N(4, 'ms'), 'NO candidate CONFIRMED'),
        ('c3 FIXED PART: the update itself', good, c3o, False, None, 'ELSEWHERE: ModifyTable self 1,119.3 ms'),
        ('c3 with every other call: judged together', good, None, False, None, 'WINNER: shape b'),
        # ruling 8ef4086d item 2: no WINNER when a repeat of CURRENT is as fast as the candidate (C3.msg's times)
        ('c3 the measured c3 times: no winner', mut(good, ['c3', 'stages', 0, 'runs'], [dict(r, ms=v) for r, v in zip(good['c3']['stages'][0]['runs'],
         [1889.9, 544.6, 542.5, 635.3, 651.6, 754.2, 1035.1])]), c3o, False, ['c3', 'stages', 0, 'runs'], "WINNER: none shown: CURRENT's repeat current-explain took 544.6 ms"),
        ('c3 current-last 1,500 ms = x1.25 of b: no winner', mut(good, R(6, 'ms'), 1500.0), c3o, False, R(6, 'ms'), 'WINNER: none shown'),
        ('c3 current-last 1,501 ms > x1.25 of b: winner b', mut(good, R(6, 'ms'), 1501.0), c3o, False, R(6, 'ms'), 'WINNER: shape b (1,200.0 ms'),
        ('c3 dead versions beside each run', good, c3o, False, None, 'RUN 6 own (shape own): 1761.0 ms (after 37,500 undone versions)'),
    ]
    # c4: four shape-b chunks that accumulate. K(k, ...) a chunk's field; T(k, i, ...) a node of an instrumented chunk
    K = lambda k, *x: ['c4', 'stages', 0, 'chunks', k - 1] + list(x)
    T = lambda k, i, *x: K(k, 'explain', 'nodes', i) + list(x)
    c4o = ('c4',)
    g4 = good['c4']
    cases += [
        ('c4 alone: clean, chunk 1 instrumented', good, c4o, False, None, 'CHUNK 1 (explain): 1,800.0 ms INSTRUMENTED (EXPLAIN ANALYZE, BUFFERS, WAL)'),
        ('c4 chunk 1 NOT under 6 s', good, c4o, False, None, 'band x1.2-x2.0: 3.68-6.14 s: NOT under 6 s'),
        ('c4 only chunk 1 fails', good, c4o, False, None, 'OVERALL: only chunk 1 fails'),
        ('c4 chunk 4 carries the zero-NULL check', good, c4o, False, None, 'CHUNK 4 (plain): 580.0 ms + the zero-NULL check 300.0 ms = 880.0 ms (the last request)'),
        ('c4 chunk 1 at 1,760 ms: under, all pass', mut(good, K(1, 'ms'), 1760.0), c4o, False, K(1, 'ms'), 'OVERALL: all pass'),
        ('c4 chunk 1 at 1,761 ms: not under', mut(good, K(1, 'ms'), 1761.0), c4o, False, K(1, 'ms'), 'OVERALL: only chunk 1 fails'),
        ('c4 chunk 4 + check over 6 s: other', mut(good, K(4, 'ms'), 1500.0), c4o, False, K(4, 'ms'), 'OVERALL: other (NOT under 6 s: chunks 1, 4)'),
        ('c4 chunk 4 at 1,460 + check 300 = 1,760: under', mut(mut(good, K(4, 'ms'), 1460.0), K(1, 'ms'), 1000.0), c4o, False, K(4, 'ms'), 'OVERALL: all pass'),
        # CHUNK COST (SR J1): never TRACED; 'consistent with X' only when exactly one signal separates slow from fast
        ('c4 CHUNK COST: only dirtied separates', good, c4o, False, None, 'CHUNK COST: consistent with shared dirtied (slow chunks [1], fast chunks [3]'),
        ('c4 CHUNK COST: reads alone separate (dirtied equal)', mut(mut(good, T(1, 0, 'dirtied'), 310), T(1, 0, 'read'), 1210), c4o, False, T(1, 0, 'read'),
         'CHUNK COST: consistent with shared read (slow chunks [1], fast chunks [3]'),
        ('c4 CHUNK COST: reads and dirtied both separate: untraced', mut(good, T(1, 0, 'read'), 1210), c4o, False, T(1, 0, 'read'),
         'CHUNK COST: UNTRACED (slow chunks [1], fast chunks [3]; 2 signals separate: shared read, shared dirtied)'),
        ('c4 CHUNK COST: chunk 1 read 100 over 0 separates (floor)', mut(mut(good, T(1, 0, 'dirtied'), 310), T(1, 0, 'read'), 100), c4o, False, T(1, 0, 'read'),
         'CHUNK COST: consistent with shared read'),
        ('c4 CHUNK COST: chunk 1 read 99 over 0 does not separate (floor)', mut(mut(good, T(1, 0, 'dirtied'), 310), T(1, 0, 'read'), 99), c4o, False, T(1, 0, 'read'),
         '0 signals separate'),
        ('c4 CHUNK COST: chunk 1 dirtied 620 = x2.0 of 310: separates', mut(good, T(1, 0, 'dirtied'), 620), c4o, False, T(1, 0, 'dirtied'), 'CHUNK COST: consistent with shared dirtied'),
        ('c4 CHUNK COST: chunk 1 dirtied 619: no signal, untraced', mut(good, T(1, 0, 'dirtied'), 619), c4o, False, T(1, 0, 'dirtied'), 'CHUNK COST: UNTRACED (slow chunks [1], fast chunks [3]; 0 signals separate: none)'),
        ('c4 CHUNK COST: dirtied 410 over 310 (x1.32): no signal', mut(good, T(1, 0, 'dirtied'), 410), c4o, False, T(1, 0, 'dirtied'), '0 signals separate'),
        ('c4 CHUNK COST: dirtied and written both separate: untraced', mut(good, T(1, 0, 'written'), 500), c4o, False, T(1, 0, 'written'), 'CHUNK COST: UNTRACED (slow chunks [1], fast chunks [3]; 2 signals separate: shared dirtied, shared written)'),
        ('c4 CHUNK COST: planning 15 ms of a 1,255 ms gap does not separate', mut(good, K(1, 'explain', 'top', 'Planning Time'), 15.0), c4o, False, K(1, 'explain', 'top', 'Planning Time'),
         'CHUNK COST: consistent with shared dirtied'),
        ('c4 CHUNK COST: planning 400 ms separates too: untraced', mut(good, K(1, 'explain', 'top', 'Planning Time'), 400.0), c4o, False, K(1, 'explain', 'top', 'Planning Time'),
         '2 signals separate: planning ms, shared dirtied'),
        ('c4 CHUNK COST (SR nit): chunk 1 execution no slower than chunk 3: no slow chunk', mut(good, K(1, 'explain', 'top', 'Execution Time'), 543.0), c4o, False,
         K(1, 'explain', 'top', 'Execution Time'), 'CHUNK COST: UNTRACED (no slow chunk'),
        ('c4 CHUNK COST: chunk 1 at x1.99 of chunk 3: no slow chunk', mut(good, K(1, 'explain', 'top', 'Execution Time'), 1080.5), c4o, False,
         K(1, 'explain', 'top', 'Execution Time'), 'CHUNK COST: UNTRACED (no slow chunk'),
        ('c4 CHUNK COST: chunk 3 ran plain: fewer than two instrumented', mut(mut(mut(good, K(3, 'mode'), 'plain'), K(3, 'explain'), KeyError), K(3, 'instrument_dropped'), 'time'),
         c4o, False, K(3, 'mode'), 'CHUNK COST: UNTRACED (fewer than two instrumented chunks)'),
        ('c4 CHUNK COST: plain chunks listed with their index growth', good, c4o, False, None, 'plain chunks (not in the rule): chunk 2 560.0 ms'),
        ('c4 NULL sequence: chunk 2 began at 22,499', mut(good, K(2, 'null_before'), 22499), c4o, True, K(2, 'null_before'), None),
        ('c4 NULL sequence: chunk 3 ended at 7,501', mut(good, K(3, 'null_after'), 7501), c4o, True, K(3, 'null_after'), None),
        ('c4 NULL sequence: chunk 4 ended at 1', mut(good, K(4, 'null_after'), 1), c4o, True, K(4, 'null_after'), None),
        ('c4 chunk 2 updated 7,499', mut(good, K(2, 'updated'), 7499), c4o, True, K(2, 'updated'), None),
        ('c4 a chunk skipped', mut(good, K(4), {'chunk': 4, 'mode': 'plain', 'skipped': True, 'why': 'time'}), c4o, True, K(4), 'OVERALL: other (a chunk was not measured: 4)'),
        ('c4 the zero-NULL check found a NULL', mut(good, ['c4', 'stages', 0, 'check_null'], 1), c4o, True, ['c4', 'stages', 0, 'check_null'], None),
        ('c4 growth short', mut(good, ['c4', 'stages', 0, 'links'], 75000), c4o, True, ['c4', 'stages', 0, 'links'], None),
        ('c4 ended early (partial)', mut(good, ['c4', 'stages', 0, 'partial'], True), c4o, True, ['c4', 'stages', 0, 'partial'], None),
        ('c4 chunk 1 not instrumented', mut(mut(good, K(1, 'mode'), 'plain'), K(1, 'explain'), KeyError), c4o, True, K(1, 'mode'), None),
    ]
    # c5: four 2,500 chunks, all instrumented; PASS only if every band top is under 6 s
    K5 = lambda k, *x: ['c5', 'stages', 0, 'chunks', k - 1] + list(x)
    c5o = ('c5',)
    cases += [
        ('c5 alone: PASS', good, c5o, False, None, "OVERALL: PASS (every chunk's band top is under 6 s)"),
        ('c5 the NULL sequence and the size', good, c5o, False, None, 'CHUNK 2 (explain): 450.0 ms INSTRUMENTED (EXPLAIN ANALYZE, BUFFERS, WAL): wall time of the instrumented statement; NULL 7500 -> 5000, updated 2500'),
        ('c5 chunk 1 at 1,760 ms: PASS', mut(good, K5(1, 'ms'), 1760.0), c5o, False, K5(1, 'ms'), 'OVERALL: PASS'),
        ('c5 chunk 1 at 1,761 ms: FAIL', mut(good, K5(1, 'ms'), 1761.0), c5o, False, K5(1, 'ms'), 'OVERALL: FAIL (NOT under 6 s: chunks 1)'),
        ('c5 chunk 3 at 1,761 ms: FAIL', mut(good, K5(3, 'ms'), 1761.0), c5o, False, K5(3, 'ms'), 'OVERALL: FAIL (NOT under 6 s: chunks 3)'),
        ('c5 chunk 4 at 1,460 + check 300: PASS', mut(good, K5(4, 'ms'), 1460.0), c5o, False, K5(4, 'ms'), 'OVERALL: PASS'),
        ('c5 chunk 4 at 1,461 + check 300: FAIL', mut(good, K5(4, 'ms'), 1461.0), c5o, False, K5(4, 'ms'), 'OVERALL: FAIL (NOT under 6 s: chunks 4)'),
        ('c5 a chunk skipped: FAIL and a problem', mut(good, K5(4), {'chunk': 4, 'mode': 'explain', 'skipped': True, 'why': 'time'}), c5o, True, K5(4), 'OVERALL: FAIL (not measured: chunks 4)'),
        ('c5 CHUNK COST: only dirtied separates', good, c5o, False, None, 'CHUNK COST: consistent with shared dirtied (slow chunks [1], fast chunks [2, 3, 4]'),
        ('c5 CHUNK COST: reads alone separate (dirtied equal)', mut(mut(good, K5(1, 'explain', 'nodes', 0, 'dirtied'), 310), K5(1, 'explain', 'nodes', 0, 'read'), 1120), c5o, False,
         K5(1, 'explain', 'nodes', 0, 'read'), 'CHUNK COST: consistent with shared read (slow chunks [1], fast chunks [2, 3, 4]'),
        ('c5 CHUNK COST: reads and dirtied both separate: untraced', mut(good, K5(1, 'explain', 'nodes', 0, 'read'), 1120), c5o, False, K5(1, 'explain', 'nodes', 0, 'read'),
         '2 signals separate: shared read, shared dirtied'),
        ('c5 CHUNK COST: index growth from its own after-read', good, c5o, False, None, 'link-index growth 300000.0 B'),
        ('c5 NULL sequence: chunk 2 began at 7,499', mut(good, K5(2, 'null_before'), 7499), c5o, True, K5(2, 'null_before'), None),
        ('c5 NULL sequence: chunk 4 ended at 1', mut(good, K5(4, 'null_after'), 1), c5o, True, K5(4, 'null_after'), None),
        ("c5 NULL sequence: c4's 7,500 steps", mut(mut(good, K5(1, 'null_after'), 2500), K5(2, 'null_before'), 2500), c5o, True, K5(1, 'null_after'), None),
        ('c5 chunk 2 updated 2,499', mut(good, K5(2, 'updated'), 2499), c5o, True, K5(2, 'updated'), None),
        ('c5 chunk 2 updated 7,500', mut(good, K5(2, 'updated'), 7500), c5o, True, K5(2, 'updated'), None),
        ('c5 chunk 3 ran plain: a problem', mut(mut(good, K5(3, 'mode'), 'plain'), K5(3, 'explain'), KeyError), c5o, True, K5(3, 'mode'), None),
        ('c5 the zero-NULL check found a NULL', mut(good, ['c5', 'stages', 0, 'check_null'], 1), c5o, True, ['c5', 'stages', 0, 'check_null'], None),
        ('c5 growth short', mut(good, ['c5', 'stages', 0, 'links'], 75000), c5o, True, ['c5', 'stages', 0, 'links'], None),
        ('c4 and c5 judged together', good, ('c4', 'c5'), False, None, 'OVERALL: only chunk 1 fails'),
    ]
    if green_ok:
        cases[1] = (cases[1][0] + ' (expected green: negative control)',) + cases[1][1:3] + (False,) + cases[1][4:]
    wrong = 0
    for what, ans, want, expect_bad, path, need in cases:
        if path is not None:
            g_, m_ = good, ans
            for p_ in path[:-1]:
                g_ = g_[p_] if p_ in g_ or isinstance(g_, list) else {}
                m_ = m_[p_] if (isinstance(m_, dict) and p_ in m_) or (isinstance(m_, list) and isinstance(p_, int) and p_ < len(m_)) else {}
            gk = (g_.get(path[-1], '<absent>') if isinstance(g_, dict) else (g_[path[-1]] if path[-1] < len(g_) else '<absent>'))
            mk = (m_.get(path[-1], '<absent>') if isinstance(m_, dict) else (m_[path[-1]] if isinstance(m_, list) and path[-1] < len(m_) else '<absent>'))
            if gk == mk:
                print(f'BAD {what}: the planted mutation did not apply')
                wrong += 1
                continue
            print(f'MUTATION APPLIED {what}: {path[-1]} {str(gk)[:40]} -> {str(mk)[:40]}')
        lines, probs = judge(wrap_all(ans), want or tuple(CALLS))
        ok = bool(probs) == expect_bad and (need is None or any(need in line for line in lines))
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (f' (problems: {probs[0][:100]})' if probs else ' (clean)'))
    for what, text in [('no answer', 'kt-sql: HTTP 200'), ('a refusal (no answer)', 'ERROR: P0001: the 4271 index probe refuses to run: TEST DATABASE ONLY')]:
        _, probs = judge(text)
        wrong += 0 if probs else 1
        print(('ok  ' if probs else 'BAD ') + what)
    # the guards replayed: every stage reaches its size on a database with 0 and with 30,000 real links; the control replays
    # the guard that extrapolated from an empty window (min_prev 0) and must stop growth
    for real in (0, 30000):
        for c in CALLS:
            w = guard_walk(c, real)
            short = [(l, n) for (l, n, sk), (_, tg, _) in zip(w, STAGES[c]) if sk or n < {'0': real, 'x_copied + 2000': real + 2000}.get(tg, max(int(tg) if tg.isdigit() else 0, real))]
            print(('ok  ' if not short else 'BAD ') + f'guard walk {c} real={real}: ' + ', '.join(f'{l} {n}{" SKIPPED" if sk else ""}' for l, n, sk in w))
            wrong += 1 if short else 0
    w = guard_walk('m1', 0, min_prev=0)
    stopped = all(n == 0 for _, n, _ in w)
    print(('ok  ' if stopped else 'BAD ') + 'guard walk control (extrapolating from an empty window) stops growth: ' + ', '.join(f'{l} {n}' for l, n, _ in w))
    wrong += 0 if stopped else 1
    # c3's run guards replayed: at c2's rates every run executes; at slow rates the mandatory runs still execute and own goes first
    for what, kw, want_skip in [('c2 rates', {}, set()),
                                ('every run 3,000 ms, 4.8 MB', {'run_ms': {r: 3000.0 for r, _, _ in C3_RUNS}, 'run_b': float(C3_RUN_B)}, None)]:
        w, el, db, peak = c3_run_walk(**kw)
        skipped = {r for r, why in w if why}
        ok = (skipped == want_skip) if want_skip is not None else (not skipped & set(C3_MANDATORY) and 'own' in skipped)
        print(('ok  ' if ok else 'BAD ') + f'c3 run walk at {what}: ' + ', '.join(f'{r}{" SKIPPED " + why if why else ""}' for r, why in w)
              + f'; ends at {el / 1000:.1f} s, peak {peak / 1048576:.1f} MiB')
        wrong += 0 if ok else 1
    # the estimate on the good answers: measured at 153k, both repeats, constant from the real runs
    est = estimate(good)
    print('estimate on planted answers: ' + est[0])
    texts = probe_texts()
    b0 = all_static(texts)
    if b0:
        print('BAD static rules red on the generated calls: ' + '; '.join(b0[:3]))
        wrong += 1
    s0 = texts['s0']
    tail = ANSWER_END
    plants = {  # name: (call, old, new, words the problem must hold)
        'the extracted index statement altered by one token': ('s0', 'cloud_message_links (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE',
                                                               'cloud_message_links (cloud_deal_id, sort_at ASC, cloud_message_id DESC) WHERE', 'migration statement 2'),
        'the copy index statement altered by one token': ('m2', 'idxprobe4271_links (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE',
                                                          'idxprobe4271_links (cloud_deal_id, sort_at DESC, cloud_message_id ASC) WHERE', 'changing the names back'),
        'the recount altered on the copy': ('m1', 'JOIN public.idxprobe4271_msgs m ON m.id = l.cloud_message_id', 'JOIN public.idxprobe4271_msgs m ON m.id = l.id', 'copy statement recount'),
        'the ANSWER raise removed': ('m2', tail, "  PERFORM 1;\nEND\n$probe$;", 'unconditional answer RAISE'),
        'the ANSWER raise made a NOTICE': ('s0', tail, tail.replace('RAISE EXCEPTION', 'RAISE NOTICE'), 'unconditional answer RAISE'),
        'a COMMIT': ('m1', tail, '  COMMIT;\n' + tail, 'COMMIT'),
        "set_config('session_replication_role')": ('s0', tail, "  PERFORM set_config('session_replication_role', 'replica', true);\n" + tail, 'set_config'),
        'a SET LOCAL session_replication_role': ('s0', tail, '  SET LOCAL session_replication_role = replica;\n' + tail, 'session_replication_role'),
        'a write to a real table': ('m2', tail, "  INSERT INTO public.cloud_message_links (id) VALUES (NULL);\n" + tail, 'outside'),
        'an UPDATE of a real table': ('m1', tail, "  UPDATE public.cloud_messages SET subject = NULL WHERE false;\n" + tail, 'outside'),
        'DDL on a product object': ('m2', tail, "  EXECUTE 'x'; DROP INDEX public.cloud_message_links_deal_idx;\n" + tail, 'DDL'),
        'a GRANT': ('m1', tail, '  GRANT SELECT ON public.cloud_messages TO anon;\n' + tail, 'DDL'),
        'a literal outside the manifest': ('m2', tail, '  EXECUTE $zz$SELECT 1$zz$;\n' + tail, 'not in the manifest'),
        'a dblink': ('m1', tail, "  PERFORM dblink('x', 'SELECT 1');\n" + tail, 'dblink'),
        'a NOTIFY': ('s0', tail, '  NOTIFY fx4271;\n' + tail, 'NOTIFY'),
        'a cron call': ('m2', tail, "  PERFORM cron.schedule('x', '* * * * *', 'SELECT 1');\n" + tail, 'cron'),
        'a pg_sleep': ('m1', tail, '  PERFORM pg_sleep(1);\n' + tail, 'pg_sleep'),
        'a RETURN in the main block': ('m2', tail, '  RETURN;\n' + tail, 'RETURN'),
        'statement_timeout 90s': ('s0', f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL statement_timeout = '90s';", 'statement_timeout'),
        'the real run outside its undone block': ('s0', f"      RAISE EXCEPTION '{UNDO}';\n", '', 'forced raise'),
        'a migration statement left out': ('m1', lit('m1', 'm6') + ';\n', '', '$m6$'),
        'the role switch made SET ROLE postgres': ('s0', "EXECUTE 'SET ROLE mcp_reader';", "EXECUTE 'SET ROLE postgres';", 'role switches'),
        'the backfill UPDATE altered by one token': ('b2', 'AND l.sort_at IS NULL;', 'AND l.sort_at IS NOT NULL;', 'backfill statement bq2'),
        'the backfill count lost its FILTER': ('b1', 'SELECT count(*), count(*) FILTER (WHERE l.sort_at IS NULL) FROM', 'SELECT count(*), count(*) FROM', 'backfill statement bq1'),
        'parallel maintenance workers 2': ('m2', 'SET LOCAL max_parallel_maintenance_workers = 0;', 'SET LOCAL max_parallel_maintenance_workers = 2;', 'serial-build'),
        'the timeout refusal removed': ('s0', TIMEOUT_REFUSAL, '', 'refusal unless lock_timeout'),
        'the chunk statement altered by one token': ('c1', 'ORDER BY id LIMIT 30000', 'ORDER BY id LIMIT 3000', 'chunk statement'),
        'the c2 chunk statement altered by one token': ('c2', 'ORDER BY id LIMIT 7500', 'ORDER BY id LIMIT 7600', 'chunk statement'),
        'the c2 chunk statement differs from c1 beyond its LIMIT': ('c2', 'WHERE sort_at IS NULL ORDER BY id LIMIT 7500', 'WHERE sort_at IS NULL ORDER BY l.id LIMIT 7500', "differs from c1's"),
        # SR row 5caf6e8a nit (f): a one-token change that leaves 'ORDER BY id LIMIT 7500)' intact, so only the md5 half can see it
        'the c2 chunk statement differs from c1 in a token its LIMIT rule does not see': ('c2', 'SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)\n  FROM',
                                                                                          'SET sort_at = coalesce(m.received_at, m.sent_at, m.created_at)\n  FROM', "differs from c1's"),
        'c3 CURRENT differs from c2 by one token': ('c3', '$cq$UPDATE public.idxprobe4271_links l SET sort_at = coalesce(',
                                                    '$cq$UPDATE public.idxprobe4271_links l SET sort_at = COALESCE(', "CURRENT is not c2's"),
        'c3 shape b altered by one token': ('c3', 'WHERE sort_at IS NULL LIMIT 7500)', 'WHERE sort_at IS NOT NULL LIMIT 7500)', 'shape $c3b$'),
        'c3 shape c lost its OFFSET 0 fence': ('c3', 'WHERE sort_at IS NULL OFFSET 0) q', 'WHERE sort_at IS NULL) q', 'shape $c3c$'),
        'c3 own shape altered by one token': ('c3', 'WHERE m.id = l.cloud_message_id)\n', 'WHERE m.id = l.id)\n', 'shape $c3o$'),
        "c3 (a)'s index lost its predicate": ('c3', '(id) WHERE sort_at IS NULL$c3i$', '(id)$c3i$', 'shape $c3i$'),
        'c3 a run not undone (its raise removed)': ('c3', f"          RAISE EXCEPTION '{RESTORE}';\n", '', f'{RESTORE} raise'),
        'c3 a run error swallowed as the marker': ('c3', f"IF x_e_msg IS DISTINCT FROM '{RESTORE}' THEN", 'IF false THEN', f'{RESTORE} raise'),
        'c5 shape b LIMIT altered': ('c5', 'WHERE sort_at IS NULL LIMIT 2500)', 'WHERE sort_at IS NULL LIMIT 2600)', 'only its LIMIT'),
        'c5 shape b altered beside its LIMIT': ('c5', 'SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)\n  FROM', 'SET sort_at = coalesce(m.received_at, m.sent_at, m.created_at)\n  FROM', 'only its LIMIT'),
        'the chunk statement lost its NULL-only guard': ('c1', 'WHERE sort_at IS NULL ORDER BY id', 'ORDER BY id', 'chunk statement'),
        'the plain-state index altered by one token': ('c1', "$cpi$CREATE INDEX idxprobe4271_deal_sort_idx ON public.idxprobe4271_links (cloud_deal_id, sort_at DESC,",
                                                       "$cpi$CREATE INDEX idxprobe4271_deal_sort_idx ON public.idxprobe4271_links (cloud_deal_id, sort_at ASC,", 'copy statement index'),
        'an extra SET LOCAL in the main block': ('b1', '    SET LOCAL max_parallel_maintenance_workers = 0;\n',
                                                '    SET LOCAL max_parallel_maintenance_workers = 0;\n    SET LOCAL work_mem = \'1GB\';\n', 'a SET in the main block other'),
    }
    for name, (call, old, new, need) in plants.items():
        base = texts[call]
        n_ = base.count(old)
        if n_ < 1:
            print(f'BAD static {name}: the planted text matches {n_} times')
            wrong += 1
            continue
        planted_text = base.replace(old, new, 1)
        if planted_text == base:
            print(f'BAD static {name}: the plant did not change the text')
            wrong += 1
            continue
        ln = base.count('\n', 0, base.index(old)) + 1
        print(f'MUTATION APPLIED static {name}: {call} line {ln}')
        probs = static_problems(planted_text, call)
        hit = [p_ for p_ in probs if need in p_]
        print(('STATIC RED ' if hit else 'BAD STATIC GREEN ') + f'{name}: ' + (hit[0][:110] if hit else 'its rule did not fire: ' + '; '.join(probs[:2])))
        wrong += 0 if hit else 1
    print(f'calls: {", ".join(CALLS)}; migration statements under the lock: {len(CHUNKS)} (lines {", ".join(map(str, CHUNK_LINES))})')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


PLAN_LITERAL = ('\'[{"Plan": {"Node Type": "ModifyTable", "Relation Name": "x", "Actual Total Time": 2.5, "Actual Rows": 0, "Actual Loops": 1, '
                '"Shared Dirtied Blocks": 40, "Shared Written Blocks": 0, "WAL Records": 12, "WAL FPI": 3, "WAL Bytes": 4096, '
                '"Plans": [{"Node Type": "Limit", "Actual Total Time": 1.5, "Actual Rows": 3, "Actual Loops": 1, '
                '"Plans": [{"Node Type": "Index Scan", "Index Name": "i", "Actual Total Time": 1.4, "Actual Rows": 3, "Rows Removed by Filter": 30, "Actual Loops": 1}]}, '
                '{"Node Type": "Hash", "Actual Total Time": 0.2, "Actual Rows": 9, "Actual Loops": 1}]}, "Planning Time": 0.1, "Execution Time": 2.6}]\'::jsonb')


def precheck_text():
    """read-only statements to run before sending c4: what c4 has that no earlier call executed. Each takes at most
    ACCESS SHARE on a real table (SR row e6c2ba4a P1: no EXPLAIN of an UPDATE on a real table)"""
    bs = "current_setting('block_size')::int"
    q = []
    q.append(('the page counts (block_size, relation size / block size)',
              f"SELECT {bs} AS block_size, pg_catalog.pg_relation_size('public.cloud_message_links') / {bs} AS links_pages,\n"
              f"       pg_catalog.pg_indexes_size('public.cloud_message_links') / {bs} AS link_index_pages, pg_catalog.pg_relation_size('public.cloud_messages') / {bs} AS msgs_pages;"))
    q.append(('the WAL option of EXPLAIN and its JSON keys, on a SELECT (executes a read; ACCESS SHARE). Expect on every node "Shared Dirtied Blocks", '
              '"Shared Written Blocks", "WAL Records", "WAL FPI", "WAL Bytes"',
              'EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON) SELECT count(*) FROM public.cloud_message_links;'))
    q.append(("the plan flattener with c4's keys on a literal plan (expect one row: an array of 4 nodes, paths 0, 0.0, 0.0.0, 0.1; the root with dirtied 40, "
              'wrec 12, wfpi 3, wbytes 4096)',
              flat_sql(PLAN_LITERAL, None, FLAT_KEYS_C4).rstrip().rstrip(';') + ';'))
    return '\n'.join(f'-- {i}. {w}\n{s.rstrip()}\n' for i, (w, s) in enumerate(q, 1))


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'precheck':
        print(precheck_text())
        return 0
    if cmd == 'write':
        texts = probe_texts()
        for c, t in texts.items():
            with open(os.path.join(REPO, PATHS[c]), 'w', encoding='utf-8') as f:
                f.write(t)
            print(f'wrote {PATHS[c]} ({md5(t)}, {len(t.encode())} bytes)')
        bad = all_static(texts)
        print('\n'.join(bad) if bad else 'static rules: OK')
        return 1 if bad else 0
    if cmd == 'check':
        texts = probe_texts()
        bad = [f'{PATHS[c]} differs from what probe_idx.py writes' for c, t in texts.items()
               if not (os.path.exists(os.path.join(REPO, PATHS[c])) and open(os.path.join(REPO, PATHS[c]), encoding='utf-8').read() == t)]
        stale = [p for p in sorted(os.listdir(HERE)) if p.endswith('.sql') and f'{REL}/{p}' not in PATHS.values()]
        bad += [f'{REL}/{p}: a file probe_idx.py does not write' for p in stale]
        bad += all_static(texts)
        # the static rules on the files as they are on disk (what would be sent), not only on what this writes
        for c in CALLS:
            fp = os.path.join(REPO, PATHS[c])
            if os.path.exists(fp):
                bad += [f'{PATHS[c]} on disk: {x}' for x in static_problems(open(fp, encoding='utf-8').read(), c)]
        print('\n'.join(bad) if bad else 'index probe calls match (' + ', '.join(f'{c} {md5(t)}' for c, t in texts.items()) + '); static rules OK')
        return 1 if bad else 0
    if cmd in ('judge', 'summary') and len(argv) >= 3:
        rest = argv[3:]
        pm = None
        pl = None
        if '--prod-links-pages' in rest:
            i = rest.index('--prod-links-pages')
            pl = float(rest[i + 1])
            rest = rest[:i] + rest[i + 2:]
        if '--prod-msgs-mib' in rest:
            i = rest.index('--prod-msgs-mib')
            pm = float(rest[i + 1])
            rest = rest[:i] + rest[i + 2:]
        want = tuple(rest) or tuple(CALLS)
        if any(w not in CALLS for w in want):
            print(__doc__)
            return 2
        lines, probs = judge(open(argv[2], encoding='utf-8').read(), want, pm, pl)
        print('\n'.join(lines))
        if cmd == 'summary':
            return 0 if lines else 1
        print('\n'.join(['PROBLEMS:'] + ['  ' + p for p in probs]) if probs else f"index probe: {', '.join(want)} complete")
        return 1 if probs else 0
    if cmd == 'selftest':
        return selftest('--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
