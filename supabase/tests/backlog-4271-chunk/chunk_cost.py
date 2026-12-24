#!/usr/bin/env python3
"""BACKLOG-4271 phase 2: rolled-back cost measurement of the 20261220120000 fill chunk (rulings c80a0d69 / cd235973).
WRITTEN, NOT SENT. For the hosted test database (keepr-test) only; the main session sends the calls one at a time.

Every call is one transaction: SET LOCAL timeouts, the 4271 test-database guard, one main DO block that builds its own
copies (public.cc4271_links / public.cc4271_msgs, LIKE the real tables), runs consecutive chunks on them, and ends in an
unconditional RAISE EXCEPTION 'CHUNKCOST-ANSWER <json>', so nothing persists. No DDL or DML on any real table: the real
table names appear only in the two CREATE TABLE ... LIKE statements and the fixed read-only meta reads (a static rule).

  python3 -I chunk_cost.py                       write the call files and the proposed production chunk file
  python3 -I chunk_cost.py check                 the files on disk equal what this writes; the static rules
  python3 -I chunk_cost.py read <saved output>   one table per call from the raw kt-sql output (exit 1 on a problem)
  python3 -I chunk_cost.py selftest [--control-green-ok]   planted answers and planted texts (the flag inverts one
                                                            case: the run must then exit 1)
"""
import hashlib
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4271-chunk'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# the production chunk files come from backlog-4271-sw/gen.py: its chunk_file() is the source of the CURRENT statement,
# the count and the proposed file's shared parts (the same slices of the migration, so nothing here can drift from it)
SW = _load('sw4271gen', 'supabase/tests/backlog-4271-sw/gen.py')
SW_CHUNK_1250_MD5 = 'cd94e595b51088a8c6830fe75527423d'   # chunk-1250.sql as armed in sitting B (ruling 5e9dd0c1)
assert md5(SW.chunk_file(1250)) == SW_CHUNK_1250_MD5, 'backlog-4271-sw chunk_file(1250) drifted'
TEST_MARKER = SW.TEST_MARKER

REAL_L = 'public.cloud_message_links'
REAL_M = 'public.cloud_messages'
COPY_L = 'public.cc4271_links'
COPY_M = 'public.cc4271_msgs'
MARK = 'CHUNKCOST-ANSWER'
UNDO = 'CC4271-UNDO'
TIMEOUT = '29s'            # the main DO block is one statement: no call runs past 29 s (0db0fe2e: no send past 30 s)
LINKS = 90000              # ruling cd235973 (1): copies capped at 90,000 rows
PAD = 48                   # characters added to local_link_id: about 25.5 links a page at fillfactor 100 (idx kit C1_PAD,
                           # production 152,328 rows / 5,966 pages)
CAP_BYTES = 246 * 1024 * 1024   # the idx kit's database size guard
BUILD_BYTES = 70 * 1024 * 1024   # reserve for the build: estimate about 62 MB (links heap 29, link indexes 16, messages 17) plus
                                 # about 11 MB margin; keepr-test held 171,374,259 B on 2026-12-24, leaving about 13 MB spare
CHUNK_BPR = 640            # bytes a chunk link adds (idx kit c2..c5 reserve; c1 measured 624.7)
TIME_CAP_MS = 26000        # a chunk runs only if the call is predicted to stay under this (statement_timeout 29 s)
STEPS = 6                  # the links are loaded in 6 timed steps of 15,000; the next runs only if predicted to end before
BUILD_CAP_MS = 21000       # this (at least 5 s left for chunks); a short copy is reported and flagged by the reader
PROD_COUNT_MS_PER_PAGE = 690.7 / 5966   # production's check block: 690.7 ms over relpages 5,966 (cd235973)
PRED_MIN_MS = {2500: 1800, 1250: 1100, 500: 700, 250: 500}   # a chunk's predicted cost before one is measured
DEAL_WEIGHTS = [280, 140, 110, 90, 75, 62, 52, 45, 40, 35, 30, 25, 21, 18, 15, 12, 10, 8, 6, 5, 3]   # idx kit
SPAN_S = 94608000

# per call: fillfactor, chunk size, maximum chunks, the sequence of modes, expected seconds (estimates, never measured)
CALLS = ['s0', 'k1', 'k2', 'k3', 'k4', 'd1', 'h1', 'x1']
SPEC = {
    's0': dict(ff=100, n=250, max=2, modes=['plain', 'current'], exp='10 to 16',
               what='structure: the 90,000-link build timed per step, then a plain 250-link chunk and an instrumented one (first and second chunk too, so their difference is not only instrument overhead)'),
    'k1': dict(ff=100, n=2500, max=6, modes=['current'], exp='13 to 22', what='CURRENT chunk at 2,500, consecutive'),
    'k2': dict(ff=100, n=1250, max=8, modes=['current'], exp='12 to 20', what='CURRENT chunk at 1,250, consecutive'),
    'k3': dict(ff=100, n=500, max=10, modes=['current'], exp='11 to 18', what='CURRENT chunk at 500, consecutive'),
    'k4': dict(ff=100, n=250, max=12, modes=['current'], exp='11 to 18', what='CURRENT chunk at 250, consecutive'),
    'd1': dict(ff=100, n=1250, max=7, modes=['current'], exp='13 to 22',
               what="production's order: 2,500 rolled back by a savepoint, 1,250 kept, then 1,250 chunks measured"),
    'h1': dict(ff=80, n=1250, max=8, modes=['current'], exp='12 to 20', what='CURRENT chunk at 1,250 on a fillfactor-80 copy (HOT share)'),
    'x1': dict(ff=100, n=1250, max=12, modes=['current', 'proposed', 'proposed_ctid'], exp='13 to 22',
               what='CURRENT vs PROPOSED (count before t0) vs PROPOSED with a ctid-join shape, alternating, 1,250'),
}
PATHS = {c: f'{REL}/cc-{c}.sql' for c in CALLS}
PROPOSED_N = 1250
PROPOSED_MARKER = 'chunk4271bpre1250'   # holds 'chunk4271b' (chunk-read-4271.sql's pattern), not the old markers
PROPOSED_PATH = f'{REL}/proposed/chunk-1250-pre.sql'
OLD_MARKERS = ('chunk4271b1250', 'chunk4271b2500', 'final4271sk')


# ------------------------------------------------------------------------------------------------ statements
def swap(t):
    t2 = re.sub(r'\bpublic\.cloud_message_links\b', COPY_L, t)
    return re.sub(r'\bpublic\.cloud_messages\b', COPY_M, t2)


def unswap(t):
    t2 = t.replace(COPY_L, REAL_L)
    return t2.replace(COPY_M, REAL_M)


def current_stmt(n):
    """the production chunk UPDATE (backlog-4271-sw chunk_ruled), names swapped, the final ';\\n' taken off"""
    t = SW.chunk_ruled(n)
    assert t.endswith(';\n')
    return swap(t[:-2])


COUNT_PROD = "  SELECT count(*) INTO n_null FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n"
assert SW.chunk_file(1250).count(COUNT_PROD) == 1, 'the count line of chunk-1250.sql moved'
COUNT_COPY = swap(COUNT_PROD.strip().replace(' INTO n_null', '')[:-1])   # SELECT count(*) FROM <copy> l WHERE ...


def ctid_stmt(n):
    """the ctid-join shape: the NULL rows picked by ctid, joined back by a TID scan (no primary-key lookup)"""
    return (f"UPDATE {COPY_L} l SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)\n"
            f"  FROM {COPY_M} m, (SELECT ctid AS t FROM {COPY_L} WHERE sort_at IS NULL LIMIT {n}) p\n"
            f" WHERE l.ctid = p.t\n"
            f"   AND m.id = l.cloud_message_id\n"
            f"   AND l.sort_at IS NULL")


def dq(tag, text):
    t = f'${tag}$'
    assert t not in text, tag
    return f'{t}{text}{t}'


def ms(v):
    return f"round((extract(epoch FROM (clock_timestamp() - {v})) * 1000)::numeric, 1)"


# ------------------------------------------------------------------------------------------------ the guard (idx kit)
GUARD = f"""DO $guard4271sw$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'the 4271 chunk cost probe refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '{TEST_MARKER}') THEN
    RAISE EXCEPTION 'the 4271 chunk cost probe refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
END
$guard4271sw$;
"""

# the only texts that name a real table (static rule: after these are removed, no real table name is left)
META_REAL = f"""    x_meta := x_meta || jsonb_build_object('real_links', (SELECT count(*) FROM {REAL_L}), 'real_messages', (SELECT count(*) FROM {REAL_M}),
      'real_sort_at', (SELECT a.attnotnull FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('{REAL_L}') AND a.attname = 'sort_at' AND NOT a.attisdropped));
"""


def create_links(ff):
    return f'CREATE TABLE {COPY_L} (LIKE {REAL_L} INCLUDING DEFAULTS) WITH (fillfactor = {ff})'


CREATE_MSGS = f'CREATE TABLE {COPY_M} (LIKE {REAL_M} INCLUDING DEFAULTS)'
# production's five link indexes before 130000 (20261203100000:125-132), built on the empty copy so they grow by random
# inserts during the load, as production's did by uploads
DDL_AFTER = [f'ALTER TABLE {COPY_L} ALTER COLUMN sort_at DROP NOT NULL',
             f'ALTER TABLE {COPY_M} ADD PRIMARY KEY (id)',
             f'ALTER TABLE {COPY_L} ADD PRIMARY KEY (id)',
             f'CREATE UNIQUE INDEX cc4271_links_uq ON {COPY_L} (cloud_message_id, cloud_deal_id)',
             f'CREATE INDEX cc4271_links_deal_idx ON {COPY_L} (cloud_deal_id, cloud_message_id)',
             f'CREATE INDEX cc4271_links_owner_idx ON {COPY_L} (owner_user_id)',
             f'CREATE INDEX cc4271_links_removed_idx ON {COPY_L} (removed_at) WHERE removed_at IS NOT NULL']
# production's links statistics predate sort_at (last autoanalyze before 20261220110000): the copy is analyzed without it
ANALYZE_L = f'ANALYZE {COPY_L} (id, owner_user_id, cloud_message_id, cloud_deal_id, removed_at)'
ANALYZE_M = f'ANALYZE {COPY_M}'
SIZES = (f"jsonb_build_object('heap', pg_catalog.pg_relation_size('{COPY_L}'), 'pkey', pg_catalog.pg_relation_size(pg_catalog.to_regclass('public.cc4271_links_pkey')),"
         f" 'uq', pg_catalog.pg_relation_size(pg_catalog.to_regclass('public.cc4271_links_uq')), 'deal', pg_catalog.pg_relation_size(pg_catalog.to_regclass('public.cc4271_links_deal_idx')),"
         f" 'owner', pg_catalog.pg_relation_size(pg_catalog.to_regclass('public.cc4271_links_owner_idx')), 'removed', pg_catalog.pg_relation_size(pg_catalog.to_regclass('public.cc4271_links_removed_idx')))")


def thresholds():
    s = float(sum(DEAL_WEIGHTS))
    acc, out = 0.0, []
    for w in DEAL_WEIGHTS[:-1]:
        acc += w / s
        out.append(f'{acc:.6f}')
    return 'ARRAY[' + ', '.join(out) + ']::float8[]'


def hash01(expr):
    return f"(('x' || substr(md5({expr}), 1, 8))::bit(32)::bigint::float8 / 4294967296.0)"


NMSG = (LINKS - 1) * 5 // 13 + 1
LOAD_MSGS = f"""    INSERT INTO {COPY_M} (id, owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject,
                          body_text, participants, thread_key, sent_at, received_at, created_at, updated_at)
    SELECT md5('fx4271cc:m:' || q.g)::uuid, md5('fx4271cc:owner')::uuid, md5('fx4271cc:install')::uuid, CASE WHEN q.h % 4 = 0 THEN 'text' ELSE 'email' END,
           'fx4271cc-m-' || q.g, CASE WHEN q.h % 4 = 0 THEN 'sms' ELSE 'email' END, CASE WHEN q.h % 2 = 0 THEN 'inbound' ELSE 'outbound' END,
           'Fx 4271 subject ' || q.g, 'Fx body ' || left(md5(q.g::text), 32), '{{"from":"fx-from@example.test","to":["fx-to@example.test"]}}'::jsonb,
           'fx4271cc-t-' || (q.g / 4), CASE WHEN q.h % 10 <> 0 THEN q.ts END, CASE WHEN q.h % 10 = 0 THEN q.ts END,
           q.ts + interval '5 minutes', q.ts + interval '5 minutes'
      FROM (SELECT b.g, b.h, CASE WHEN b.h % 5 = 0 THEN date_trunc('minute', b.t) ELSE b.t END AS ts
              FROM (SELECT a.g, a.h, timestamptz '2026-12-01 00:00:00+00' - make_interval(secs => floor({SPAN_S} * power(a.h::float8 / 4294967296.0, 2))) AS t
                      FROM (SELECT gs.g, ('x' || substr(md5('fx4271cc:h:' || gs.g), 1, 8))::bit(32)::bigint AS h
                              FROM generate_series(1, {NMSG}) AS gs(g)) a) b) q
     ORDER BY md5('fx4271cc:mo:' || q.g);
"""
# link j belongs to message (j - 1) * 5 / 13 + 1 (2.6 links a message; production 153,527 / 59,468 = 2.58); its deal is
# (the message's weighted deal bucket + its position) mod 21, so two links of one message never share a deal; sort_at NULL
# (every link written before 20261220110000); one in 7,500 removed; inserted in hash order (random keys, random pages)
LOAD_LINKS = f"""    INSERT INTO {COPY_L} (id, owner_user_id, cloud_message_id, cloud_deal_id, local_link_id, link_source, link_confidence,
                          match_reason, linked_at, link_origin, link_state, hidden_from_export, content_hash, version, origin,
                          created_at, updated_at, removed_at, sort_at)
    SELECT md5('fx4271cc:l:' || c.j)::uuid, m.owner_user_id, m.id, md5('fx4271cc:deal:' || ((c.b + c.pos) % 21))::uuid,
           'fx4271cc-l-' || c.j || repeat('p', {PAD}), 'auto', 0.9, 'address', m.created_at, 'link', CASE WHEN c.j % 20 = 0 THEN 'needs_review' ELSE 'linked' END, false,
           md5('fx4271cc:a:' || c.j) || md5('fx4271cc:b:' || c.j), 1, 'desktop', m.created_at, m.created_at,
           CASE WHEN c.j % 7500 = 0 THEN m.created_at END, NULL::timestamptz
      FROM (SELECT a.j, a.g, a.pos, width_bucket({hash01(chr(39) + 'fx4271cc:d:' + chr(39) + ' || a.g')}, {thresholds()}) AS b
              FROM (SELECT gs.j, (gs.j - 1) * 5 / 13 + 1 AS g,
                           (gs.j - 1) % 13 - (ARRAY[0, 0, 0, 3, 3, 3, 6, 6, 8, 8, 8, 11, 11])[(gs.j - 1) % 13 + 1] AS pos
                      FROM generate_series(x_lo, x_hi) AS gs(j)) a) c
      JOIN {COPY_M} m ON m.id = md5('fx4271cc:m:' || c.g)::uuid
     ORDER BY md5('fx4271cc:lo:' || c.j);
"""


def build_sql(ff):
    ddl = ''.join(f"    EXECUTE {dq('cd' + str(i), t)};\n" for i, t in enumerate(DDL_AFTER, 1))
    return f"""    -- ---------------------------------------------------------------- the copies (created here, removed at rollback)
    IF pg_catalog.pg_database_size(current_database()) + {BUILD_BYTES} > {CAP_BYTES} THEN
      RAISE EXCEPTION 'REFUSED: the database (% B) has no room for the copies under the size guard', pg_catalog.pg_database_size(current_database());
    END IF;
    x_t := clock_timestamp();
    EXECUTE {dq('cl', create_links(ff))};
    EXECUTE {dq('cm', CREATE_MSGS)};
{ddl}    x_oid := pg_catalog.to_regclass('{COPY_L}');
    x_b := jsonb_build_object('ddl_ms', {ms('x_t')});
    x_t := clock_timestamp();
{LOAD_MSGS}    GET DIAGNOSTICS x_n = ROW_COUNT;
    x_b := x_b || jsonb_build_object('messages', x_n, 'messages_ms', {ms('x_t')});
    x_t := clock_timestamp();
    x_steps := '[]'; x_lo := 1; x_nl := 0; x_sp := 0;
    WHILE x_lo <= {LINKS} LOOP
      IF x_sp > 0 AND {ms('x_started')} + x_sp * 1.3 > {BUILD_CAP_MS} THEN x_stop := 'build time'; EXIT; END IF;
      x_hi := least({LINKS}, x_lo + {LINKS // STEPS} - 1);
      x_t1 := clock_timestamp();
{LOAD_LINKS}      GET DIAGNOSTICS x_n = ROW_COUNT;
      x_nl := x_nl + x_n;
      x_sp := {ms('x_t1')};
      x_steps := x_steps || jsonb_build_array(jsonb_build_object('to', x_hi, 'rows', x_n, 'ms', x_sp));
      x_lo := x_hi + 1;
    END LOOP;
    x_b := x_b || jsonb_build_object('links', x_nl, 'links_ms', {ms('x_t')}, 'link_steps', x_steps, 'build_stop', x_stop);
    x_stop := NULL;
    x_t := clock_timestamp();
    EXECUTE {dq('al', ANALYZE_L)};
    EXECUTE {dq('am', ANALYZE_M)};
    x_b := x_b || jsonb_build_object('analyze_ms', {ms('x_t')}, 'build_ms', {ms('x_started')}, 'fillfactor', {ff},
      'links_pages', pg_catalog.pg_relation_size('{COPY_L}') / current_setting('block_size')::int,
      'messages_pages', pg_catalog.pg_relation_size('{COPY_M}') / current_setting('block_size')::int,
      'sizes', {SIZES}, 'db_bytes', pg_catalog.pg_database_size(current_database()),
      'null', (SELECT count(*) FROM {COPY_L} l WHERE l.sort_at IS NULL));
    x_ans := x_ans || jsonb_build_object('build', x_b);
"""


def chunk_body(mode, n, ind='      '):
    """one chunk; leaves its record in x_c. CURRENT: production's window (t0, the UPDATE, the count). PROPOSED: the count
    before t0, then t0, the UPDATE, null_after = before - updated. plain: CURRENT without EXPLAIN."""
    upd = ctid_stmt(n) if mode == 'proposed_ctid' else current_stmt(n)
    tag = {'plain': 'qp', 'current': 'qc', 'proposed': 'qc', 'proposed_ctid': 'qx'}[mode]
    pre = mode.startswith('proposed')
    if mode == 'plain':
        run = f"{ind}EXECUTE {dq(tag, upd)};\n{ind}x_pt := NULL;\n"
    else:
        run = f"{ind}EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, WAL, TIMING OFF, FORMAT JSON) ' || {dq(tag, upd)} INTO x_pt;\n"
    count_after = ('' if pre else
                   f"{ind}x_t1 := clock_timestamp();\n{ind}x_f1 := pg_catalog.pg_stat_get_xact_blocks_fetched(x_oid); x_h1 := pg_catalog.pg_stat_get_xact_blocks_hit(x_oid);\n"
                   f"{ind}EXECUTE {dq('cn', COUNT_COPY)} INTO x_nn;\n{ind}x_cnt_ms := {ms('x_t1')};\n")
    count_before = ('' if not pre else
                    f"{ind}x_t1 := clock_timestamp();\n{ind}x_f1 := pg_catalog.pg_stat_get_xact_blocks_fetched(x_oid); x_h1 := pg_catalog.pg_stat_get_xact_blocks_hit(x_oid);\n"
                    f"{ind}EXECUTE {dq('cn', COUNT_COPY)} INTO x_nb;\n{ind}x_cnt_ms := {ms('x_t1')};\n"
                    f"{ind}x_f2 := pg_catalog.pg_stat_get_xact_blocks_fetched(x_oid); x_h2 := pg_catalog.pg_stat_get_xact_blocks_hit(x_oid);\n")
    null_after = (f"{ind}x_nn := x_nb - (x_s.n_tup_upd - x_u0);\n" if pre else
                  f"{ind}x_f2 := pg_catalog.pg_stat_get_xact_blocks_fetched(x_oid); x_h2 := pg_catalog.pg_stat_get_xact_blocks_hit(x_oid);\n")
    return f"""{ind}x_c0 := clock_timestamp();
{ind}SELECT xs.n_tup_upd, xs.n_tup_hot_upd INTO x_u0, x_hu0 FROM pg_catalog.pg_stat_xact_user_tables xs WHERE xs.relid = x_oid;
{ind}x_w0 := pg_catalog.pg_current_wal_insert_lsn();
{ind}x_ck0 := (SELECT ck.num_timed + ck.num_requested FROM pg_catalog.pg_stat_checkpointer ck);
{ind}x_sz0 := {SIZES};
{count_before}{ind}x_t0 := clock_timestamp();
{run}{ind}x_upd_ms := {ms('x_t0')};
{count_after}{ind}SELECT xs.n_tup_upd, xs.n_tup_hot_upd INTO x_s FROM pg_catalog.pg_stat_xact_user_tables xs WHERE xs.relid = x_oid;
{null_after}{ind}x_win := {ms('x_t0')};
{ind}x_plan := x_pt::jsonb;
{ind}x_c := jsonb_build_object('i', x_i, 'mode', '{mode}', 'limit', {n}, 'update_ms', x_upd_ms, 'count_ms', x_cnt_ms, 'count_before_t0', {'true' if pre else 'false'},
{ind}  'window_ms', x_win, 'in_db_ms', {ms('x_c0')}, 'n_tup_upd', x_s.n_tup_upd - x_u0, 'n_tup_hot_upd', x_s.n_tup_hot_upd - x_hu0, 'null_after', x_nn,
{ind}  'wal_lsn_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_insert_lsn(), x_w0),
{ind}  'checkpoints', (SELECT ck.num_timed + ck.num_requested FROM pg_catalog.pg_stat_checkpointer ck) - x_ck0,
{ind}  'count_fetched', x_f2 - x_f1, 'count_hit', x_h2 - x_h1, 'size_before', x_sz0, 'size_after', {SIZES});
{ind}IF x_plan IS NOT NULL THEN
{ind}  x_c := x_c || jsonb_build_object('exec_ms', x_plan -> 0 -> 'Execution Time', 'plan_ms', x_plan -> 0 -> 'Planning Time',
{ind}    'wal_records', x_plan -> 0 -> 'Plan' -> 'WAL Records', 'wal_fpi', x_plan -> 0 -> 'Plan' -> 'WAL FPI', 'wal_bytes', x_plan -> 0 -> 'Plan' -> 'WAL Bytes',
{ind}    'hit', x_plan -> 0 -> 'Plan' -> 'Shared Hit Blocks', 'read', x_plan -> 0 -> 'Plan' -> 'Shared Read Blocks',
{ind}    'dirtied', x_plan -> 0 -> 'Plan' -> 'Shared Dirtied Blocks', 'written', x_plan -> 0 -> 'Plan' -> 'Shared Written Blocks',
{ind}    'triggers', coalesce(x_plan -> 0 -> 'Triggers', '[]'::jsonb),
{ind}    'nodes', (SELECT coalesce(jsonb_agg(DISTINCT v.x), '[]'::jsonb) FROM jsonb_path_query(x_plan, 'strict $.**."Node Type"') v(x)),
{ind}    'indexes', (SELECT coalesce(jsonb_agg(DISTINCT v.x), '[]'::jsonb) FROM jsonb_path_query(x_plan, 'strict $.**."Index Name"') v(x)));
{ind}END IF;
"""


def loop_sql(call):
    sp = SPEC[call]
    n, modes = sp['n'], sp['modes']
    branches = ''
    for k, m in enumerate(modes):
        kw = 'IF' if k == 0 else 'ELSIF'
        branches += f"      {kw} x_mode = '{m}' THEN\n{chunk_body(m, n, '        ')}"
    branches += '      END IF;\n' if len(modes) > 1 else ''
    if len(modes) == 1:
        branches = chunk_body(modes[0], n)
    pick = (f"      x_mode := (ARRAY[{', '.join(repr(m) for m in modes)}])[x_i];\n" if call == 's0' else
            f"      x_mode := (ARRAY[{', '.join(repr(m) for m in modes)}])[(x_i - 1) % {len(modes)} + 1];\n")
    return f"""    -- ---------------------------------------------------------------- consecutive chunks of {n:,} (kept: each starts where the last ended)
    x_pred := {PRED_MIN_MS[n]};
    x_i := 0;
    LOOP
      EXIT WHEN x_i >= {sp['max']};
      IF {ms('x_started')} + x_pred > {TIME_CAP_MS} THEN x_stop := 'time'; EXIT; END IF;
      IF pg_catalog.pg_database_size(current_database()) + {n * CHUNK_BPR} > {CAP_BYTES} THEN x_stop := 'size'; EXIT; END IF;
      x_i := x_i + 1;
{pick}{branches}      x_chunks := x_chunks || jsonb_build_array(x_c);
      x_ans := x_ans || jsonb_build_object('chunks', x_chunks);
      x_pred := greatest({PRED_MIN_MS[n]}, (x_c ->> 'in_db_ms')::numeric * 1.5 + 100);
      IF x_nn = 0 THEN x_stop := 'no NULL left'; EXIT; END IF;
    END LOOP;
    x_ans := x_ans || jsonb_build_object('stop', coalesce(x_stop, 'max chunks'));
"""


def d1_prefix():
    """production's order: the 2,500 chunk (CURRENT, its full window) inside a savepoint that is then rolled back"""
    return f"""    -- ---------------------------------------------------------------- d1: 2,500 rolled back by a savepoint (production 097.1)
    x_i := 0;
    BEGIN
{chunk_body('current', 2500, '      ')}      x_rb := x_c;
      RAISE EXCEPTION '{UNDO}';
    EXCEPTION WHEN raise_exception THEN
      IF SQLERRM IS DISTINCT FROM '{UNDO}' THEN RAISE; END IF;
    END;
    x_rb := x_rb || jsonb_build_object('null_after_rollback', (SELECT count(*) FROM {COPY_L} l WHERE l.sort_at IS NULL),
      'size_after_rollback', {SIZES});
    x_ans := x_ans || jsonb_build_object('rolled_back', x_rb);
"""


def head(call):
    sp = SPEC[call]
    return f"""-- cc-{call}.sql (generated by {REL}/chunk_cost.py; do not hand-edit). One call, one transaction. Ends in RAISE: nothing persists.
-- A call that answers HTTP 200 COMMITTED: stop and report.
-- BACKLOG-4271 chunk cost, call {call}: {sp['what']}. Expected {sp['exp']} s (an estimate; never run).
-- Copies {COPY_L} (fillfactor {sp['ff']}, {LINKS:,} links, sort_at NULL) and {COPY_M} ({NMSG:,} messages), created in this call.
-- Locks: ACCESS SHARE on {REAL_L} and {REAL_M} (CREATE TABLE ... LIKE, and the counts), to the end of the call;
--   ACCESS EXCLUSIVE on the two copies only. No DDL or DML on any real table.
-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/chunk_cost.py read <saved output>
SET LOCAL statement_timeout = '{TIMEOUT}';
SET LOCAL lock_timeout = '3s';
SET LOCAL idle_in_transaction_session_timeout = '60s';
SET LOCAL stats_fetch_consistency = 'none';
"""


ANSWER_END = f"  RAISE EXCEPTION '{MARK} %', x_fin;\nEND\n$cc4271$;\n"


def call_text(call):
    sp = SPEC[call]
    return head(call) + GUARD + f"""DO $cc4271$
DECLARE
  x_ans jsonb := '{{}}'; x_meta jsonb := jsonb_build_object('call', '{call}', 'probe', '4271-chunk'); x_err text; x_fin text;
  x_started timestamptz := clock_timestamp(); x_t timestamptz; x_t0 timestamptz; x_t1 timestamptz; x_c0 timestamptz;
  x_oid oid; x_n bigint; x_nn bigint; x_nb bigint; x_b jsonb; x_c jsonb; x_rb jsonb; x_chunks jsonb := '[]'; x_pt text; x_plan jsonb;
  x_i integer; x_mode text; x_stop text; x_pred numeric; x_upd_ms numeric; x_cnt_ms numeric; x_win numeric;
  x_u0 bigint; x_hu0 bigint; x_s record; x_w0 pg_lsn; x_ck0 bigint; x_sz0 jsonb; x_f1 bigint; x_h1 bigint; x_f2 bigint; x_h2 bigint;
  x_lo bigint; x_hi bigint; x_nl bigint; x_sp numeric; x_steps jsonb;
  x_e_state text; x_e_msg text; x_e_ctx text;
BEGIN
  BEGIN
    IF current_setting('lock_timeout') IS DISTINCT FROM '3s' OR current_setting('statement_timeout') IS DISTINCT FROM '{TIMEOUT}' THEN
      RAISE EXCEPTION 'REFUSED: lock_timeout is % and statement_timeout is %, not 3s and {TIMEOUT}', current_setting('lock_timeout'), current_setting('statement_timeout');
    END IF;
    IF pg_catalog.to_regclass('{COPY_L}') IS NOT NULL OR pg_catalog.to_regclass('{COPY_M}') IS NOT NULL THEN
      RAISE EXCEPTION 'REFUSED: a cc4271 table exists';
    END IF;
    x_meta := x_meta || jsonb_build_object('server_version_num', current_setting('server_version_num')::int,
      'settings', jsonb_build_object('shared_buffers', current_setting('shared_buffers'), 'wal_buffers', current_setting('wal_buffers'),
        'work_mem', current_setting('work_mem'), 'checkpoint_timeout', current_setting('checkpoint_timeout'), 'full_page_writes', current_setting('full_page_writes'),
        'wal_compression', current_setting('wal_compression'), 'data_checksums', current_setting('data_checksums'), 'synchronous_commit', current_setting('synchronous_commit'),
        'stats_fetch_consistency', current_setting('stats_fetch_consistency'), 'statement_timeout', current_setting('statement_timeout'), 'lock_timeout', current_setting('lock_timeout')),
      'db_bytes_start', pg_catalog.pg_database_size(current_database()));
{META_REAL}    IF (x_meta ->> 'real_sort_at') IS NULL THEN
      RAISE EXCEPTION 'REFUSED: the links sort key column is absent (20261220110000 not applied)';
    END IF;
{build_sql(sp['ff'])}{d1_prefix() if call == 'd1' else ''}{loop_sql(call)}    x_ans := x_ans || jsonb_build_object('db_bytes_end', pg_catalog.pg_database_size(current_database()));
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS x_e_state = RETURNED_SQLSTATE, x_e_msg = MESSAGE_TEXT, x_e_ctx = PG_EXCEPTION_CONTEXT;
    x_err := 'ERROR ' || x_e_state || ' ' || left(x_e_msg, 300) || ' / ' || left(x_e_ctx, 300);
  END;
  BEGIN
    x_fin := (jsonb_build_object('meta', x_meta || jsonb_build_object('total_s', round(extract(epoch FROM (clock_timestamp() - x_started))::numeric, 3)),
                                 'main_err', x_err) || x_ans)::text;
  EXCEPTION WHEN OTHERS THEN
    x_fin := jsonb_build_object('meta', jsonb_build_object('call', '{call}'), 'main_err', 'answer assembly: ' || SQLERRM)::text;
  END;
""" + ANSWER_END


# ------------------------------------------------------------------------------------------------ the proposed chunk file
def proposed_file():
    """chunk-1250.sql (backlog-4271-sw chunk_file) with ruling cd235973 (2) applied: the NULL count runs BEFORE t0 and the
    UPDATE (no row locks yet); null_after = before - updated; the short-chunk term on that. The UPDATE, the refusal, the
    3,000 ms bound and its timing (from just before the UPDATE to the end of the request) are unchanged."""
    base = SW.chunk_file(PROPOSED_N)
    mk = PROPOSED_MARKER
    old = SW.CHUNK_MARKER[PROPOSED_N]
    t = base
    reps = [
        (f'-- chunk-{PROPOSED_N}.sql (generated by {SW.REL}/gen.py; do not hand-edit) marker: {old}\n',
         f'-- chunk-{PROPOSED_N}-pre.sql (generated by {REL}/chunk_cost.py from {SW.REL}/gen.py chunk_file; do not hand-edit) marker: {mk}\n'),
        ('-- Answer: one row, chunk = {"updated", "null_after", "update_ms", "in_db_ms" (since the request started), "limit"}.\n',
         '-- The NULL count runs before t0 and before the UPDATE (no row locks yet); null_after = null_before - updated (ruling\n'
         '--   cd235973 (2)). The zero-NULL check stays in the final request.\n'
         '-- Answer: one row, chunk = {"updated", "null_before", "null_after", "update_ms", "in_db_ms" (since the request started), "limit"}.\n'),
        (f'DO ${old}$\n', f'DO ${mk}$\n'), (f'${old}$;\n', f'${mk}$;\n'),
        (f"DO ${old}t0$\nBEGIN\n  PERFORM pg_catalog.set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true);\nEND\n${old}t0$;\n",
         f"DO ${mk}t0$\nDECLARE n_before bigint;\nBEGIN\n  SELECT count(*) INTO n_before FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n"
         f"  PERFORM pg_catalog.set_config('keepr4271.chunk_null_before', n_before::text, true);\n"
         f"  PERFORM pg_catalog.set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true);\nEND\n${mk}t0$;\n"),
        (f'DO ${old}chk$\n', f'DO ${mk}chk$\n'), (f'${old}chk$;\n', f'${mk}chk$;\n'),
        ("        n_null bigint; ms_req numeric; ms_upd numeric;\nBEGIN\n" + COUNT_PROD,
         "        n_before bigint := pg_catalog.current_setting('keepr4271.chunk_null_before')::bigint;\n"
         "        n_null bigint; ms_req numeric; ms_upd numeric;\nBEGIN\n  n_null := n_before - n_upd;\n"),
        ("jsonb_build_object('updated', n_upd, 'null_after', n_null,", "jsonb_build_object('updated', n_upd, 'null_before', n_before, 'null_after', n_null,"),
    ]
    for a, b in reps:
        assert t.count(a) == 1, ('proposed: piece not once in chunk_file', a[:70], t.count(a))
        t = t.replace(a, b)
    assert old not in t
    return t


SEND_PREFIX = SW.SEND_APPLY_PREFIX


def files():
    out = {PATHS[c]: call_text(c) for c in CALLS}
    out[PROPOSED_PATH] = proposed_file()
    return out


# ------------------------------------------------------------------------------------------------ static rules
def strip_comments(t):
    return re.sub(r'(?m)--[^\n]*', '', t)


def static_problems(texts):
    bad = []
    for c in CALLS:
        p = PATHS[c]
        t = texts.get(p)
        if t is None:
            bad.append(f'{c}: missing')
            continue
        body = strip_comments(t)
        first = t.split(GUARD, 1)[0] if GUARD in t else t
        for s in (f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL lock_timeout = '3s';", "SET LOCAL idle_in_transaction_session_timeout = '60s';"):
            if s not in first:
                bad.append(f'{c}: {s} not set before the guard')
        if t.count(GUARD) != 1:
            bad.append(f'{c}: the test-database guard is not in the file once')
        if not t.endswith(ANSWER_END) or t.count(f"RAISE EXCEPTION '{MARK} %'") != 1:
            bad.append(f'{c}: the file does not end in the one unconditional answer RAISE')
        if re.search(r'(?i)\b(COMMIT|ROLLBACK|SAVEPOINT|CHECKPOINT|VACUUM|CLUSTER|REINDEX|TRUNCATE|LOCK\s+TABLE|SET\s+ROLE|COPY)\b', body):
            bad.append(f'{c}: a transaction-control, maintenance, lock, role or COPY statement')
        # the real table names appear only in the two LIKE clauses and the fixed meta reads
        rest = body.replace(META_REAL, '', 1).replace(f'(LIKE {REAL_L} INCLUDING DEFAULTS)', '', 1).replace(f'(LIKE {REAL_M} INCLUDING DEFAULTS)', '', 1)
        if META_REAL not in body or re.search(r'cloud_message_links|cloud_messages', rest):
            bad.append(f'{c}: a real table is named outside the LIKE clauses and the meta reads')
        for m in re.finditer(r'(?i)\b(?:UPDATE|INSERT\s+INTO|DELETE\s+FROM|ALTER\s+TABLE|DROP\s+(?:TABLE|INDEX|VIEW|FUNCTION|TRIGGER)(?:\s+IF\s+EXISTS)?|CREATE\s+(?:UNIQUE\s+)?INDEX\s+\w+\s+ON|CREATE\s+TABLE)\s+(\S+)', body):
            if m.group(1) not in (COPY_L, COPY_M):
                bad.append(f'{c}: a write or DDL on {m.group(1)}')
        sp = SPEC[c]
        if 'current' in sp['modes'] or 'plain' in sp['modes'] or 'proposed' in sp['modes']:
            q = current_stmt(sp['n'])
            if unswap(q) + ';\n' != SW.chunk_ruled(sp['n']) or dq('qc', q) not in t and dq('qp', q) not in t:
                bad.append(f'{c}: the CURRENT chunk statement is not production\'s (names swapped)')
        if c == 'd1' and dq('qc', current_stmt(2500)) not in t:
            bad.append('d1: the rolled-back 2,500 chunk is not production\'s statement')
        cns = re.findall(r'\$cn\$(.*?)\$cn\$', t, re.S)
        if not cns or any(q != COUNT_COPY for q in cns) or swap(COUNT_PROD).replace(' INTO n_null', '').strip()[:-1] != COUNT_COPY:
            bad.append(f'{c}: the count is not chunk-1250.sql\'s count (names swapped)')
        for q in re.findall(r"\$q[pcx]\$(.*?)\$q[pcx]\$", t, re.S):
            if not (q.startswith(f'UPDATE {COPY_L} l SET sort_at') and q.rstrip().endswith('AND l.sort_at IS NULL')):
                bad.append(f'{c}: a chunk statement that is not NULL-only on the copy')
    pt = texts.get(PROPOSED_PATH)
    if pt is None:
        bad.append('proposed: missing')
        return bad
    line1 = pt.split('\n', 1)[0]
    if not line1.endswith(f'marker: {PROPOSED_MARKER}') or 'chunk4271b' not in PROPOSED_MARKER:
        bad.append('proposed: the marker is not on line 1, or does not hold chunk4271b')
    if any(o in pt for o in OLD_MARKERS):
        bad.append('proposed: an old chunk or final marker is in the file')
    sent = (SEND_PREFIX + pt).encode('utf-8')
    at = sent.find(PROPOSED_MARKER.encode('utf-8'))
    if at < 0 or at + len(PROPOSED_MARKER) > 900:
        bad.append('proposed: the marker is not within the first 900 bytes with the sender\'s prefix')
    if pt.count('\n\n' + SW.chunk_ruled(PROPOSED_N) + '\n') != 1:
        bad.append('proposed: the UPDATE is not chunk-1250.sql\'s, as a top-level paragraph')
    upd_at = pt.find(SW.chunk_ruled(PROPOSED_N))
    cnt = 'SELECT count(*) INTO n_before FROM public.cloud_message_links l WHERE l.sort_at IS NULL;'
    t0 = "set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true)"
    if pt.count(cnt) != 1 or pt.count(t0) != 1 or not (0 <= pt.find(cnt) < pt.find(t0) < upd_at):
        bad.append('proposed: the NULL count is not once, before t0 and before the UPDATE')
    if re.search(r'(?i)count\(\*\)', pt[upd_at:]):
        bad.append('proposed: a count after the UPDATE')
    if "IF ms_upd > 3000 OR (n_upd < 1250 AND n_null > 0) THEN" not in pt or 'n_null := n_before - n_upd;' not in pt:
        bad.append('proposed: the 3,000 ms bound or the short-chunk term on before - updated is not as ruled')
    if not pt.startswith('-- ') or "SET LOCAL lock_timeout = '3s';" not in pt:
        bad.append('proposed: lock_timeout 3s missing')
    return bad


# ------------------------------------------------------------------------------------------------ reading the answers
def unwrap(text):
    try:
        w = json.loads(text)
        if isinstance(w, dict) and isinstance(w.get('message'), str):
            return w['message']
    except ValueError:
        pass
    return text


def extract_all(text):
    out, errs, seen = {}, [], set()
    # kt-sql prints the API's JSON wrapper, {"message": "Failed to run sql query: ERROR:  P0001: <MARK> {...}"}: the answer
    # is read from the unwrapped message; the raw text is read only when no line is such a wrapper
    wrapped = [unwrap(line) for line in text.split('\n') if line.strip().startswith('{')]
    parts = [w for w in wrapped if MARK in w] or [text]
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
        errs.append(f'no {MARK} in the output')
    return out, errs


def _f(v, nd=1):
    if v is None:
        return '-'
    if isinstance(v, float):
        return f'{v:.{nd}f}'
    return str(v)


COLS = ['i', 'mode', 'limit', 'upd_ms', 'cnt_ms', 'win_ms', 'in_db', 'upd', 'hot', 'hot%', 'walrec/row', 'fpi', 'wal_kB', 'hit', 'read', 'dirt', 'wrt', 'ckpt', 'null_after']


def chunk_row(c):
    upd = c.get('n_tup_upd') or 0
    wr = c.get('wal_records')
    return [c.get('i'), c.get('mode'), c.get('limit'), c.get('update_ms'), c.get('count_ms'), c.get('window_ms'), c.get('in_db_ms'),
            upd, c.get('n_tup_hot_upd'), (round(100.0 * (c.get('n_tup_hot_upd') or 0) / upd, 1) if upd else None),
            (round(wr / upd, 2) if (wr is not None and upd) else None), c.get('wal_fpi'),
            (round((c.get('wal_bytes') if c.get('wal_bytes') is not None else c.get('wal_lsn_bytes') or 0) / 1024.0, 1)),
            c.get('hit'), c.get('read'), c.get('dirtied'), c.get('written'), c.get('checkpoints'), c.get('null_after')]


def read_answers(text):
    lines, probs = [], []
    out, errs = extract_all(text)
    probs += errs
    for call in sorted(out, key=lambda k: CALLS.index(k) if k in CALLS else 99):
        a = out[call]
        m, b = a.get('meta') or {}, a.get('build') or {}
        lines.append(f"== {call}: total {m.get('total_s')} s; server {m.get('server_version_num')}; real links {m.get('real_links')}, messages {m.get('real_messages')}")
        if a.get('main_err'):
            probs.append(f"{call}: main_err {a['main_err']}")
        if b:
            rpp = round(b['links'] / b['links_pages'], 1) if b.get('links') and b.get('links_pages') else None
            lines.append(f"   build {b.get('build_ms')} ms (ddl {b.get('ddl_ms')}, messages {b.get('messages_ms')}, links {b.get('links_ms')}, analyze {b.get('analyze_ms')}); "
                         f"fillfactor {b.get('fillfactor')}; links {b.get('links')} on {b.get('links_pages')} pages ({rpp} a page); messages {b.get('messages')} "
                         f"on {b.get('messages_pages')} pages; NULL {b.get('null')}; db {b.get('db_bytes')} B")
            lines.append(f"   index bytes {json.dumps(b.get('sizes'), sort_keys=True)}; link load steps {json.dumps(b.get('link_steps'))}")
            if b.get('build_stop'):
                probs.append(f"{call}: the build stopped early ({b.get('build_stop')})")
            if b.get('links') != LINKS or b.get('null') != LINKS:
                probs.append(f"{call}: the copy holds {b.get('links')} links with {b.get('null')} NULL, not {LINKS:,} / {LINKS:,}")
        else:
            probs.append(f'{call}: no build record')
        rows = []
        rb = a.get('rolled_back')
        if rb:
            rows.append(['rb'] + chunk_row(rb)[1:])
            lines.append(f"   rolled back: NULL after rollback {rb.get('null_after_rollback')}")
            if rb.get('null_after_rollback') != LINKS:
                probs.append(f'{call}: the savepoint rollback did not restore every NULL')
        ch = a.get('chunks') or []
        prev = (a.get('build') or {}).get('null')
        for c in ch:
            rows.append(chunk_row(c))
            n = c.get('limit')
            if c.get('n_tup_upd') != n and (c.get('null_after') or 0) > 0:
                probs.append(f"{call}: chunk {c.get('i')} updated {c.get('n_tup_upd')}, not {n}, with NULL left")
            if prev is not None and c.get('null_after') is not None and c.get('null_after') != prev - (c.get('n_tup_upd') or 0):
                probs.append(f"{call}: chunk {c.get('i')} NULL {c.get('null_after')} is not {prev} - {c.get('n_tup_upd')}")
            prev = c.get('null_after')
        if not ch:
            probs.append(f'{call}: no chunk measured')
        w = [max(len(_f(r[k])) for r in rows + [COLS]) for k in range(len(COLS))] if rows else []
        if rows:
            lines.append('   ' + '  '.join(h.rjust(w[k]) for k, h in enumerate(COLS)))
            for r in rows:
                lines.append('   ' + '  '.join(_f(v).rjust(w[k]) for k, v in enumerate(r)))
            plans = sorted({(json.dumps(c.get('nodes')), json.dumps(c.get('indexes'))) for c in ch + ([rb] if rb else []) if c.get('nodes') is not None})
            for nd, ix in plans:
                lines.append(f'   plan nodes {nd} indexes {ix}')
            pg = (b or {}).get('links_pages')
            cms = [c.get('count_ms') for c in ch if c.get('count_ms') is not None and not c.get('count_before_t0')]
            if pg and cms:
                lines.append(f"   count ms a heap page: {round(min(cms) / pg, 4)}-{round(max(cms) / pg, 4)} here ({pg} pages); production "
                             f"{round(PROD_COUNT_MS_PER_PAGE, 4)} (690.7 ms / 5,966 pages): the instance-speed anchor")
            trg = [c.get('i') for c in ch if c.get('triggers')]
            if trg:
                lines.append(f'   triggers fired in chunks {trg}')
        lines.append(f"   stop: {a.get('stop')}; db end {a.get('db_bytes_end')} B")
    missing = [c for c in CALLS if c not in out]
    if out:
        lines.append(f"calls read: {', '.join(k for k in CALLS if k in out)}; not in this output: {', '.join(missing) or 'none'}")
    return lines, probs


# ------------------------------------------------------------------------------------------------ selftest
def planted_answer(call, n=1250, k=3, **over):
    ch = []
    left = LINKS
    for i in range(1, k + 1):
        left -= n
        ch.append({'i': i, 'mode': 'current', 'limit': n, 'update_ms': 150.0, 'count_ms': 270.0, 'window_ms': 420.5, 'in_db_ms': 421.0,
                   'n_tup_upd': n, 'n_tup_hot_upd': 0, 'null_after': left, 'wal_records': 6 * n, 'wal_fpi': 0, 'wal_bytes': 900 * n,
                   'hit': 20000, 'read': 3, 'dirtied': 400, 'written': 0, 'checkpoints': 0, 'nodes': ['ModifyTable', 'Nested Loop'], 'indexes': ['cc4271_links_pkey']})
    a = {'meta': {'call': call, 'total_s': 14.2, 'server_version_num': 170011, 'real_links': 0, 'real_messages': 0}, 'main_err': None,
         'build': {'build_ms': 9000.0, 'links': LINKS, 'null': LINKS, 'links_pages': 3530, 'messages': NMSG, 'messages_pages': 1500, 'fillfactor': 100,
                   'sizes': {'heap': 1}, 'db_bytes': 1}, 'chunks': ch, 'stop': 'max chunks', 'db_bytes_end': 1}
    a.update(over)
    return a


def wrap(answers):
    return '\n'.join(json.dumps({'message': 'Failed to run sql query: ERROR:  P0001: ' + MARK + ' ' + json.dumps(a)}) for a in answers)


def selftest(control_green_ok=False):
    fails = []
    real = files()

    def case(name, problems, want_problem):
        got = bool(problems)
        if got != want_problem:
            fails.append(f'{name}: problems {problems[:2]} (want {"a problem" if want_problem else "none"})')

    case('the generated files', static_problems(real), False)
    k = PATHS['k2']
    muts = [
        ('the CURRENT statement drifted (LIMIT)', k, lambda t: t.replace('LIMIT 1250)', 'LIMIT 1200)', 1)),
        ('an ORDER BY in the picked ids', k, lambda t: t.replace('WHERE sort_at IS NULL LIMIT 1250)', 'WHERE sort_at IS NULL ORDER BY id LIMIT 1250)', 1)),
        ('a DDL on a real table', k, lambda t: t.replace('    x_oid := ', f"    EXECUTE 'ALTER TABLE {REAL_L} ALTER COLUMN sort_at DROP NOT NULL';\n    x_oid := ", 1)),
        ('a write on a real table', k, lambda t: t.replace('    x_oid := ', f"    UPDATE {REAL_L} SET sort_at = NULL;\n    x_oid := ", 1)),
        ('the answer RAISE made conditional', k, lambda t: t.replace(ANSWER_END, f"  IF x_err IS NULL THEN\n  RAISE EXCEPTION '{MARK} %', x_fin;\n  END IF;\nEND\n$cc4271$;\n")),
        ('a COMMIT', k, lambda t: t + 'COMMIT;\n'),
        ('the guard removed', k, lambda t: t.replace(GUARD, '')),
        ('the count drifted', k, lambda t: t.replace(COUNT_COPY, COUNT_COPY.replace('IS NULL', 'IS NOT NULL'))),
        ('statement_timeout not set first', k, lambda t: t.replace(f"SET LOCAL statement_timeout = '{TIMEOUT}';\n", '')),
        ('a chunk that is not NULL-only', PATHS['x1'], lambda t: t.replace('   AND l.sort_at IS NULL$qx$', '$qx$')),
        ('proposed: count after the UPDATE', PROPOSED_PATH, lambda t: t.replace('  n_null := n_before - n_upd;\n',
                                                                                 '  SELECT count(*) INTO n_null FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n')),
        ('proposed: the 3,000 ms bound changed', PROPOSED_PATH, lambda t: t.replace('ms_upd > 3000', 'ms_upd > 6000')),
        ('proposed: marker moved off line 1', PROPOSED_PATH, lambda t: '-- moved\n' + t),
        ('proposed: an old marker', PROPOSED_PATH, lambda t: t.replace(f'marker: {PROPOSED_MARKER}', 'marker: chunk4271b1250', 1)),
        ('proposed: the UPDATE drifted', PROPOSED_PATH, lambda t: t.replace('LIMIT 1250)', 'LIMIT 1251)')),
        ('proposed: count after t0', PROPOSED_PATH, lambda t: t.replace(
            "  SELECT count(*) INTO n_before FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n  PERFORM pg_catalog.set_config('keepr4271.chunk_null_before', n_before::text, true);\n  PERFORM pg_catalog.set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true);\n",
            "  PERFORM pg_catalog.set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true);\n  SELECT count(*) INTO n_before FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n  PERFORM pg_catalog.set_config('keepr4271.chunk_null_before', n_before::text, true);\n")),
    ]
    for i, (name, path, f) in enumerate(muts):
        t2 = dict(real)
        t2[path] = f(real[path])
        if t2[path] == real[path]:
            fails.append(f'{name}: the mutation did not apply')
            continue
        want = not (control_green_ok and i == 0)   # the control: the first mutation must then be accepted, which it is not
        case(name, static_problems(t2), want)
    # the reader on planted answers
    good = wrap([planted_answer('k2')])
    lines, probs = read_answers(good)
    case('reader: a good answer', probs, False)
    if not any('walrec/row' in ln for ln in lines) or not any(re.search(r'\b6\.0\b', ln) for ln in lines):
        fails.append('reader: the table or the WAL records a row (6.0) is missing')
    short = planted_answer('k2')
    short['chunks'][1]['n_tup_upd'] = 1000
    case('reader: a short chunk', read_answers(wrap([short]))[1], True)
    case('reader: main_err', read_answers(wrap([planted_answer('k2', main_err='ERROR 42P01 x')]))[1], True)
    case('reader: no answer', read_answers('{"message": "kt-sql: HTTP 500"}')[1], True)
    small = planted_answer('k2')
    small['build']['links'] = 30000
    case('reader: a short copy', read_answers(wrap([small]))[1], True)
    rbad = planted_answer('d1', rolled_back=dict(planted_answer('d1')['chunks'][0], null_after_rollback=LINKS - 2500))
    case('reader: a savepoint that did not restore', read_answers(wrap([rbad]))[1], True)
    if fails:
        print('SELFTEST FAILED:\n  ' + '\n  '.join(fails))
        return 1
    print(f'selftest OK: {len(muts)} planted texts, 6 planted answers')
    return 0


# ------------------------------------------------------------------------------------------------ main
def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    out = files()
    if cmd == 'write':
        bad = static_problems(out)
        if bad:
            print('NOT WRITTEN:\n  ' + '\n  '.join(bad))
            return 1
        for p, t in out.items():
            ap = os.path.join(REPO, p)
            os.makedirs(os.path.dirname(ap), exist_ok=True)
            with open(ap, 'w', encoding='utf-8') as f:
                f.write(t)
        for p in sorted(out):
            print(f'{md5(out[p])}  {len(out[p].encode("utf-8")):>6} B  {p}')
        return 0
    if cmd == 'check':
        bad = []
        for p, t in out.items():
            ap = os.path.join(REPO, p)
            if not os.path.isfile(ap) or open(ap, encoding='utf-8').read() != t:
                bad.append(f'{p}: differs from what chunk_cost.py writes')
        disk = {p: open(os.path.join(REPO, p), encoding='utf-8').read() for p in out if os.path.isfile(os.path.join(REPO, p))}
        bad += static_problems(disk)
        extra = sorted(f for f in os.listdir(HERE) if f.endswith('.sql') and f'{REL}/{f}' not in out)
        bad += [f'{REL}/{f}: a .sql file this generator does not write' for f in extra]
        if bad:
            print('CHECK FAILED:\n  ' + '\n  '.join(bad))
            return 1
        print(f'check OK: {len(out)} files')
        return 0
    if cmd == 'read' and len(argv) >= 3:
        lines, probs = read_answers(open(argv[2], encoding='utf-8').read())
        print('\n'.join(lines))
        if probs:
            print('PROBLEMS:\n  ' + '\n  '.join(probs))
            return 1
        return 0
    if cmd == 'selftest':
        return selftest('--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
