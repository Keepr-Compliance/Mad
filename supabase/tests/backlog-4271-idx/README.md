# BACKLOG-4271: timing probe of migrations 20261220120000 and 20261220130000

Rolled-back calls for the hosted test database (keepr-test). They measure, at production size (153,386 links):

- how long `20261220130000` (link sort key NOT NULL, index, list reader) holds ACCESS EXCLUSIVE on
  `public.cloud_message_links`;
- how long `20261220120000` (the sort key backfill) runs as one request, with its WAL and the bloat it leaves.

Nothing is sent by the generator. The main session sends the calls one at a time. These call files are sent by hand to
the hosted test database only and are never sent to production.

```
python3 -I probe_idx.py                      write the six call files
python3 -I probe_idx.py check                the files equal what probe_idx.py writes; the static rules, on the files on disk too
python3 -I probe_idx.py judge <answers> [s0|m1|m2|b1|b2|c1|c2|c3|c4|c5 ...] [--prod-links-pages N] [--prod-msgs-mib X]
python3 -I probe_idx.py selftest [--control-green-ok]
python3 -I probe_idx.py precheck             c4: read-only statements to run before sending it (prints, sends nothing)
```

After changing `probe_idx.py`, run `python3 -I supabase/tests/backlog-4263-sync2-t/gen.py`. Its `roles-report.txt` pins
the md5 of every `.sql` file in this folder, because the folder is listed in `roles.FOLDERS`.

`check` also fails on min/max/avg/sum over a uuid: a bare uuid column of `cloud_messages` / `cloud_message_links` (read from 20261203100000) or an expression with `::uuid` and no `::text`. It cannot see a uuid carried under another alias.

**The SQL has never run anywhere.** No database was used to build this kit. s0 is its first execution, and every
expected time below is an estimate.

## Results

| Call | File md5 (first 8) | Outcome | Record |
|---|---|---|---|
| s0 | 219b06e8 | OK | pm_comments row f6b1eef0 |
| m1 | b43a23c7 | measured | pm_comments row f6b1eef0 |
| m2 | 4b12a2c2 | measured | pm_comments row f6b1eef0 |
| b1 | 568ca2ba | measured | pm_comments row f6b1eef0 |
| b2 | 4793d5f1 | measured | pm_comments row f6b1eef0 |
| c1 | 7b0bff77 | measured | pm_comments row 53941eb0 (30,000 chunk: not under 6 s; index flag traced) |
| c2 | b9713ca7 | measured | pm_comments row 86ff11de (7,500: not under 6 s) |
| c3 | 99a98a2a | measured | pm_comments row 30a701f6 (statement shapes; the judge's WINNER line is not relied on) |
| c4 | 60ee549b | measured | pm_comments row 9727f563 (7,500 x4: chunks 1 and 4 not under 6 s) |
| c5 | 870885ca | PASS | pm_comments row 90b85b5b (2,500 x4) |

Closing row: pm_comments row b6e87d25.

## The test database's state

- 0 rows in `cloud_message_links` and in `cloud_messages` (read by the coordinator, 2026-12-21). Every size measured
  here is synthetic rows inserted inside the rolled-back call, parent messages included. The "30,000 links" once
  recorded for keepr-test was a fixture of a rolled-back backfill run.
- 20261220100000-130000 are applied and kept, and so are 20261221100000 and 20261221110000 (BACKLOG-4275).
  20261221100000 drops the 6-argument list reader and creates a 7-argument one (see "Real run").

## 20261220120000: what runs

Migration md5 `43275f40be99ac441fd35d4c263dda1d`. Apply file `backlog-4271-sw/apply-20261220120000.sql` (md5
`c53a7405`) = the migration followed by the ledger INSERT. One request runs:

| Lines | Statement | Size-dependent |
|---|---|---|
| 22 | `SET LOCAL lock_timeout = '3s'` | no |
| 24-40 | DO block: pre-check (ledger, column, trigger, writer body): catalog reads | no |
| 41 | `SELECT count(*), count(*) FILTER (WHERE l.sort_at IS NULL) ... FROM cloud_message_links` | yes (heap scan) |
| 42-44 | `UPDATE cloud_message_links l SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at) FROM cloud_messages m WHERE m.id = l.cloud_message_id AND l.sort_at IS NULL` | yes: every link on production |
| 46-49 | post-check count joined to messages | yes |
| 50-55 | NOTICE, RAISE if wrong | no |
| apply | ledger INSERT, COMMIT | the flush grows with the WAL |

- **Locks**: ROW EXCLUSIVE on links plus a row lock on every updated link, until commit. Reads are not blocked.
  Uploads touching those links wait (their own 8 s limit).
- **Triggers**: none fire. There is no trigger on `cloud_message_links`. `cloud_messages_sort_at_upd` is on
  `cloud_messages`, AFTER UPDATE OF sent_at, received_at (20261220110000:90), and the backfill does not update messages.
- **Constraint checks**: the foreign keys' check triggers on the links table skip rows whose key columns did not change,
  and only `sort_at` changes. The copies have no foreign keys, so they skip nothing.
- **Indexes on production's links table when 120000 runs** (20261203100000:125-132; the sort key index comes later,
  in 130000): primary key (id), unique (cloud_message_id, cloud_deal_id), (cloud_deal_id, cloud_message_id),
  (owner_user_id), and (removed_at) WHERE removed_at IS NOT NULL. None is on `sort_at`, so an update can be HOT
  whenever the row's page has room. Where it has none, the new row version goes to another page and every index takes
  a new entry.

## 20261220130000: what runs under the lock

Migration md5 `00093db704d2857ef880667537bca0fc` (int-portal/checklist-templates-ai 6c58e2566).

| Lines | Statement | Lock | Size-dependent |
|---|---|---|---|
| 29 | `SET LOCAL lock_timeout = '3s'` | none | no |
| 31-77 | pre-check: two counts (one joined to messages), catalog reads, the reader's settings recorded | ACCESS SHARE (blocks no read or upload) | yes, but **not under the lock** |
| 80 | `ALTER TABLE ... ALTER COLUMN sort_at SET NOT NULL`: **takes ACCESS EXCLUSIVE**, then scans every heap page | held to COMMIT | yes |
| 81 | `CREATE INDEX cloud_message_links_deal_sort_idx ... (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE removed_at IS NULL` (non-unique, not CONCURRENTLY) | held | yes |
| 84-189 | GRANT CREATE to mcp_reader; SET ROLE; the reader replaced; REVOKE/GRANT on it; RESET ROLE; REVOKE CREATE | held (plus the reader's pg_proc row) | no |
| 191-228 | post-check DO block; its recount (209-211) joins every link to its message | held | yes |
| apply | ledger INSERT, COMMIT (WAL flush) | held | the flush grows with the index |

## Method

Each call is one transaction. It runs the test-database guard (the 4271 sw guard), then one main block that ends in an
unconditional `RAISE EXCEPTION 'IDX-ANSWER <json>'`, so everything rolls back.

Before anything else, the main block:

- **refuses** unless `lock_timeout` is `3s` and `statement_timeout` is `45s` in the session (SR S2);
- runs `SET LOCAL max_parallel_maintenance_workers = 0` and `SET LOCAL maintenance_work_mem = '32MB'`. Production builds
  indexes serially (maintenance_work_mem 32 MB, one maintenance worker; card). The answer carries the session's
  settings before the SET and the forced ones. The judge notes when the test database could have built in parallel,
  and goes red if the forcing did not take effect (SR S3).

### Real run (s0, m1)

On the real table and its 0 rows:

1. The 130000 index is dropped and `sort_at` made nullable (the state before 130000).
2. The pre-check's settings lines run.
3. Lines 80 to the end are executed **byte for byte**, one EXECUTE per statement, each timed. The two role switches run as
   `EXECUTE 'SET ROLE mcp_reader'` / `EXECUTE 'RESET ROLE'`; the static rule adds back their `;` and the blank line before.
4. A forced raise of that block restores the index, the NOT NULL and the readers, and releases the lock.

This gives the size-independent part and proves the extraction.

Because 20261221100000 is kept on the test database, 130000's `CREATE OR REPLACE` creates the 6-argument reader anew
(rolled back), and its post-check raises on the reader items:

- The call catches that raise (`raise_exception` only) and keeps the post-check's full time.
- The judge accepts it only if the failed items are within `pre_read`, `reader body, settings, owner, grants` and
  `reader passes _mcp_reader_ok`, and the index definition in the message is 130000's.
- The restore is judged against the state read at the start of the call.

### Copies (every call)

`public.idxprobe4271_links` and `public.idxprobe4271_msgs` are created in the transaction
(`LIKE ... INCLUDING DEFAULTS`) and grown with synthetic rows in 25,000-link steps. Their files are removed at rollback.

- **The 130000 window**: the copy is put in the before-130000 state, then line 80, line 81 and the post-check's recount
  run with only the table and index names changed. Changing the names back gives the migration's bytes (a static rule).
  The recount's plan is recorded before and after ANALYZE, and the judge notes a change of join (SR N3).
- **The 120000 backfill (b1, b2)**:
  1. The links copy is created `WITH (fillfactor = 84)` (26 links a page, near production's 25.7 at 5,966 pages) and
     grown with `sort_at` NULL.
  2. Production's five link indexes are built on it, and both copies are ANALYZEd.
  3. Lines 41, 42-44 and 46-49 run on it, each timed, with their text changed only by the two table names and the INTO
     clause taken out. EXECUTE ... INTO takes the values; a static rule recomputes the text from the migration.
  4. Recorded: wall time of each and of the three together, WAL bytes (`pg_current_wal_insert_lsn` before and after),
     the links heap and its indexes before and after, rows updated, and rows updated HOT.
  5. Then the 130000 window runs on that bloated heap, without a vacuum, in the order of sitting B (SR S1).
- **Why not grow the real tables**: rolled-back inserts and updates leave dead rows and grown files on the real table
  until autovacuum, and the parent rows do not fit the size limit.
- **Why not temporary tables**: they use local buffers, are never logged, and never build in parallel.

### Synthetic rows

- 2.6 links per message: link *j* belongs to message `(j - 1) * 5 / 13 + 1`.
- 21 deals, the largest with 20.6% of links (production: 20.8%, the only per-deal figure read).
- Never two links of one message to one deal.
- `sort_at` is the message's key: three years of times before 2026-12-01, denser toward the recent end. One in five is
  at minute precision (ties). One in ten has `received_at` instead of `sent_at`.
- One link in 7,500 removed.
- Hash insert order: no presorted help for the sort.
- Messages are narrow: about 348 bytes a row.

## Calls, send order, expected time, size, locks

Send **s0, m1, m2, b1, b2**, one at a time; **c1** and **c2** each on its own. Base: 169,678,515 bytes = 161.8 MiB.

| Call | File | Stages (links) | Expected | Peak | WAL | Locks on real tables |
|---|---|---|---|---|---|---|
| s0 | `probe-idx-s0-structure.sql` | real run; 0; 2,000 | 2-6 s | about 163 MiB | 1-2 MiB | ACCESS EXCLUSIVE on links for the real run (0 rows; expected under 2 s, `ae_held_ms`); ACCESS SHARE on links and messages for the call |
| m1 | `probe-idx-m1-small.sql` | real run; 0; 20k; 40k; 80k | 4-12 s | about 202 MiB | about 45 MiB | as s0 |
| m2 | `probe-idx-m2-production.sql` | 153,386; 153,386 again | 6-18 s | about 232.5 / 241.0 MiB | about 90-110 MiB | ACCESS SHARE only |
| b1 | `probe-idx-b1-backfill-30k.sql` | 30,000: backfill, then window | 5-12 s | about 192 MiB | about 43 MiB | ACCESS SHARE only |
| b2 | `probe-idx-b2-backfill-60k.sql` | 60,000: backfill, then window | 9-22 s | about 223 MiB | about 85 MiB | ACCESS SHARE only |
| c1 | `probe-idx-c1-chunk-90k.sql` | 90,000 with 30,000 NULL, fillfactor 100: plain-state trace, one chunk, window, trace | 14-24 s | about 239 MiB | about 90-110 MiB | ACCESS SHARE only |
| c2 | `probe-idx-c2-chunk7500-90k.sql` | c1 with only the chunk LIMIT and the planted NULL count at 7,500 (copy still 90,000): same trace, one chunk of 7,500, window | 11-20 s | about 229 MiB (c1: 243.5) | about 90-110 MiB | ACCESS SHARE only |

Every call sets `statement_timeout 45s`, `lock_timeout 3s` and `idle_in_transaction_session_timeout 60s` first, and refuses
inside the main block if the first two are not in force.

### Guards inside each call

- **Time**: before each grow step and each window, the next step is predicted from the last one: microseconds per link
  of the last grow step; the last window of at least 5,000 links times `(N_next / N_last)^1.25`; in backfill calls,
  160 microseconds a link for the indexes and the UPDATE. Growth stops, or the step is skipped, if the call would pass
  38 s.
- **Size**: before each grow step, `pg_database_size` plus the step's bytes (measured on the last step) plus the index
  the window builds (62 bytes a link) must stay under 246 MiB; backfill calls add 760 bytes a link for the UPDATE and
  the indexes.
- **Reporting**: a stop or skip is in the answer, and the judge extrapolates from the sizes reached.
- **Replayed in selftest**: both guards for 0 and 30,000 real links. A control replays the old rule that extrapolated
  from an empty window, and it must stop growth.

## Size arithmetic (peak database size)

Page: 8,168 usable bytes; tuple header 32 bytes with the null bitmap; line pointer 4 bytes.

| Object | Arithmetic | MiB |
|---|---|---|
| link row | 232 + 32 + 4 = 268 B (260 B with sort_at NULL) | |
| message row | about 312 + 32 + 4 = 348 B; 23 a page | |
| **m2 at 153,386** | links heap 153,386 / 30 = 5,113 pages = 39.9; messages 58,995 / 23 = 2,565 pages = 20.0; messages pkey 28 B at about 70% full = 2.3; built index 52 B at fillfactor 90 = 8.5 | 70.7 |
| m2 peak | 161.8 + 70.7 (repeat window + 8.5) | 232.5 (241.0) |
| m1 peak at 80,000 | heap 20.8 + messages 10.5 + pkey 1.2 + four built indexes (140,000 entries) 7.8 | 202.1 |
| **b2 at 60,000** | links heap at fillfactor 84: 60,000 / 26 = 2,308 pages = 18.0; messages 23,077 / 23 = 1,004 pages = 7.8; pkey 0.9; five link indexes built at 90% (pkey 229, unique 359, deal 359, owner about 49, removed 1 pages) = 7.8 | 34.5 |
| b2 backfill | about 19% of updates HOT (5 free slots of 26 a page); 48,600 new row versions on new pages = 14.6; 48,600 new entries in four indexes with page splits (about 67% full) = 8.3 | 22.9 |
| b2 window | the built index on 60,000 = 3.3 | 3.3 |
| b2 peak | 161.8 + 34.5 + 22.9 + 3.3 | 222.5 |
| b1 peak at 30,000 | half of b2's growth | about 192 |
| (not done) backfill at 153,386 | about 1,140 bytes a link: about 167 MiB of growth | about 329: over the cap |

Every figure is under 246 MiB. b2's size is set by the size guard's 760-byte margin, which stops a 70,000 call at
50,000. 60,000 passes it.

**WAL**: about 90-110 MiB (m2), 85 (b2), 45 (m1), 43 (b1), 1-2 (s0); about 270 MiB for the batch. Dropped relations'
dirty pages are discarded at abort, so much of the data is never written to the table files.

## c1: one chunk of the split backfill, and the index-flag trace

Sent alone, after b2. Same guard, timeouts, refusals, serial build and final raise as the other calls.

- **Copy**: fillfactor 100 (production's setting: reloptions NULL), the five link indexes, 90,000 links. Each link's
  `local_link_id` carries 48 more characters, so a row takes about 320 B of a page and a page holds about 25.5 links,
  as production's links heap does (5,966 pages / 152,328 rows). The plain synthetic row holds 30.0 a page (m2). Full
  pages leave no room for HOT, so the chunk is measured near 0% HOT (b1/b2 at fillfactor 84: 19%).
  The 30,000 links with the largest ids have `sort_at` NULL; the others carry their message's key (the state the last
  chunk meets). A 153,386 copy with the five indexes does not fit 246 MiB; with no HOT, 95,000 passes the size guard
  only below about 483 B a link, 90,000 below about 525 (expected about 468).
- **Row width**: after the last ANALYZE the call reads `pg_stats` for both copies (sum of `avg_width`, and weighted by
  `1 - null_frac`). Production (read 2026-12-22): links 278 / 232.2 B over 20 columns, messages 411 / 336.9 B over 23.
  The judge prints both. If production's link rows are wider than the copy's, the chunk estimate is scaled by
  production's 5,966 pages over the copy's heap pages, and the line says so; otherwise linearly by links.
- **Plain state**: the 130000 index statement (names changed) on the INSERT-filled copy; `pg_index.indcheckxmin`,
  `indisvalid` and the reader's page 1 read; the index dropped again before the chunk (so the chunk can be HOT).
- **Chunk**: line 41's count, then the chunk statement below with only the table names changed, then lines 46-49 (the
  zero-NULL check), each timed; WAL, heap and index growth, HOT share.

  ```
  UPDATE public.cloud_message_links l SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)
    FROM public.cloud_messages m
   WHERE m.id = l.cloud_message_id
     AND l.id IN (SELECT id FROM public.cloud_message_links WHERE sort_at IS NULL ORDER BY id LIMIT 30000)
     AND l.sort_at IS NULL;
  ```
- **Window and trace**: the 130000 window on the chunked copy, then the flags again, the reader's page 1 before ANALYZE,
  ANALYZE of the two copies only, the flags and the reader's page 1 again.
- **Guards**: growth stops if the database would pass 246 MiB with the five link indexes (145 B a link), two sort
  indexes (62 B a link each) and the chunk (560 B a chunk link), or the call would pass 30 s (100 us a link after the
  growth). The chunk is skipped by the same time rule.

The judge prints:

```
CHUNK ESTIMATE at 30,000 of 153,386: X s, band x1.2-x2.0: lo-hi s (EXTRAPOLATED linearly by links | SCALED BY PRODUCTION PAGES ...)
CHUNK VERDICT: band top hi s is under 6 s | is NOT under 6 s
  ROW WIDTH (pg_stats ...): copy and production widths, links a page
  READER plain state / after the chunk BEFORE ANALYZE / after ANALYZE: plan, indexes, buffers, flags
TRACED: ... | UNTRACED: ...
```

TRACED only when the chunked copy's sort index has `indcheckxmin` true, the plain state's false, both valid, the plain
reader used the sort index and the reader after the chunk did not (before and after ANALYZE). Anything else is UNTRACED
with the values, and a PROBLEMS line.

The lock estimate also prints `LOCK low/centre/high` with a wide band (x1.2 on the low to x2.0 on the high) and the 6 s
line. The BAND line above it (x1.2-x2.0 on the centre) is unchanged.

## What a rollback does NOT undo (SR N1)

- **s0/m1 real run**: the real run's CREATE INDEX writes `pg_class.relpages` / `reltuples` of the real table in place
  (`index_update_stats`). On keepr-test those equal the true 0-row state.
- **Statistics counters** on the real tables (scans, blocks read): `pg_stat_*`.
- **The call text in `pg_stat_statements`**: about 60-90 KB a call. Reset at the end of the batch (C5).
- **WAL**: it was written, and it is replayed and archived like any other.
- **Event triggers, possibly**: pg_graphql's DDL watch, if installed, may call `nextval` on its schema-version sequence.
  This is not verified; read the event trigger list once before s0.
- The copies' rows count in `n_tup_ins` / `n_tup_upd` of tables that no longer exist after the call.

## c2: the same copy, a chunk of 7,500

c2 is c1 with two things changed: the chunk statement's LIMIT literal (30,000 to 7,500) and the planted NULL count (30,000 to 7,500),
so the chunk still fills every NULL once and the zero-NULL check and SET NOT NULL still pass. The chunk statement is byte-equal to c1's
apart from that literal (`check` enforces it: c1's statement is pinned by md5 `207ca0e739d3d920418d2484719198bc`). Also changed: the size
guard's reserved chunk term, 7,500 x 640 B = 4,800,000 B (c1: 30,000 x 560 B = 16,800,000 B; c1 measured 624.7 B a chunk link on the
database size). Time guard unchanged. Expected: peak about 229 MiB, in-database time about 14 s (the chunk statement about 1.25 s if linear in
the chunk size; the check, the fixture and the window do not shrink by much).
`judge <answers> c2` prints `CHUNK ESTIMATE at 7,500 of 153,386` and the 6 s verdict by the same rule as c1 (linear by links, band x1.2-x2.0).
With both c1 and c2 answers it also prints a `CHUNK LINEARITY` line: ms per chunk link at each chunk size.

## c3: shapes of the chunk statement on c2's copy (ruling b17a2a2c)

`probe-idx-c3-shapes7500-90k.sql`. The fixture is c2's: the same growth code, 90,000 links at fillfactor 100, the 7,500
largest ids with sort_at NULL, production's five link indexes, ANALYZE. No sort index, no window, no trace.

Then seven runs, in this order. Each run is inside its own `BEGIN ... EXCEPTION` block that ends in
`RAISE EXCEPTION 'IDXPROBE-RESTORE'`. The handler records any other error on that run and goes on, so a failing shape
costs one run, not the call. Before every run, and once after the last, the restore count (20261220120000 line 41 on the
copy) must read 7,500 NULL of 90,000.

| # | run | statement |
|---|---|---|
| 1 | current-1 | CURRENT: c2's `$cq$`, byte for byte (static rule: equal to the c2 file on disk, md5 `35f9ef0d`) |
| 2 | current-explain | CURRENT under `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`; every node kept as a flat row (path, times, rows, loops, rows removed, buffers) |
| 3 | b | CURRENT without `ORDER BY id` in the subquery |
| 4 | c | id range: the smallest NULL id found through an `OFFSET 0` subquery (sorted, not walked in pkey order), then the next 7,500 ids from it by the pkey; NULL links only |
| 5 | a | CURRENT after `CREATE INDEX idxprobe4271_links_null_idx ... (id) WHERE sort_at IS NULL` in the same block (comparison only; gone with the block) |
| 6 | own | CURRENT with the messages side as a correlated subquery in SET (no join, so no hash over the messages) |
| 7 | current-last | CURRENT again (the cache control) |

Each run records: ms, rows updated (the `pg_stat_get_xact_tuples_updated` delta, read before the raise; `ROW_COUNT` is 1
under EXPLAIN), HOT, WAL bytes, heap block fetches and hits of both copies, the plan without ANALYZE, and the heap and
link-index sizes before it.

**A rolled-back run still leaves its files.** Each run writes 7,500 new versions and their index entries, so every run
after the first meets more dead versions. The CACHE line (last CURRENT over first) mixes warming with that bloat and says so.

Guards: the growth reserves the five link indexes (145 B a link) and three runs at 640 B a chunk link (4,800,000 B a run):
CURRENT first, its EXPLAIN, CURRENT last. Every run then has its own guards on the measured size and the elapsed time:
the run and the last CURRENT must fit under 246 MiB and under 30 s less 3 s. A run that does not fit is skipped and the
answer says so; at slow rates `own` (and then `a`) go first, and the last CURRENT keeps its room.

`judge <answers> c3` prints one line per run (ms, scaled x1.70 by links to 153,386, band x1.2-x2.0, UNDER / NOT under 6 s),
the CACHE line, the FIXED PART lines and the WINNER line.

- **FIXED PART.** Node times are inclusive over loops; each is scaled to the timed run by (current-1 ms / EXPLAIN
  execution ms). Against the fixed part 1,294.6 ms (c1/c2 arithmetic): a candidate is CONFIRMED at >= 50% (647 ms),
  RULED OUT when its node is found and < 15% (194 ms), else UNDECIDED.
  (i) the walk: the Limit over the links scan; CONFIRMED also needs >= 10 rows read for each row returned.
  (ii) the hash: a Hash over the messages copy; CONFIRMED also needs >= 90% of the messages in it; no Hash while a node reads
  the messages = RULED OUT; no node reads them = UNDECIDED.
  (iii) JIT: EXPLAIN ANALYZE prints a JIT block exactly when it compiled; none = RULED OUT.
  The ELSEWHERE line gives ModifyTable's own time (the row writes and index upkeep) and the three largest own times.
- **WINNER.** The fastest shape needing no extra object (current, b, c, own) whose slowest plain run has a band top under
  6 s, updated 7,500 and has no error; (a) never wins. CURRENT's verdict uses its slower plain run, never the EXPLAIN run.
- **PROBLEMS:** a restore count other than 7,500 of 90,000 (before any run, or after the last), a run that updated other
  than 7,500, a run error, (a)'s index left behind, the growth short, the runs out of order, or one of the three needed
  runs skipped.

Limits: shape (c) still reads every link once to find its start (a seq scan, not a pkey walk); with no carried state and no
extra object, the first NULL cannot be found without reading the filled rows. The zero-NULL check of the
last request is not in the runs (c2: 75.4 ms).

### c3 judge change (ruling 8ef4086d item 2)

No WINNER when a repeat of CURRENT (current-explain or current-last) took at most x1.25 of the candidate's ms: the line
then reads `WINNER: none shown` (C3.msg: current-explain 544.6 ms against b 542.5 ms). Each run line also prints the
undone versions written before it.

## c4: four shape-b chunks that accumulate (ruling 8ef4086d)

`probe-idx-c4-chunks-b-90k.sql`. c3's fixture code with the 30,000 largest ids NULL (90,000 links, fillfactor 100), then
the links and messages copies' page counts (relation size / block_size), then four chunks of c3's shape b (static rule:
byte-equal to c3's `$c3b$`, md5 `9c1b11f9`), **not undone**: NULL 30,000 -> 22,500 -> 15,000 -> 7,500 -> 0. Then the
zero-NULL check (20261220120000 lines 46-49), timed: the last request's extra.

| chunk | mode |
|---|---|
| 1 | `EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON)`: every node with its times, hits/reads/dirtied/written, WAL records/FPI/bytes |
| 2 | plain, timed |
| 3 | instrumented again (warm), unless its prediction does not fit the time limit; then plain and the answer says so |
| 4 | plain, timed (the last request; its verdict adds the check) |

Chunk 3, not 4, is the warm instrumented one: chunks 2 and 4 stay plain on either side of it, and the last request's time
and its check stay uninstrumented. No chunk runs in an inner block (the chunks run as c1/c2's chunk did); the stage is
written into the answer after every chunk, so a later error keeps what was measured.

Guards: the growth reserves 145 B a link for the link indexes and 19,200,000 B for the four chunks (640 B a chunk link;
c1's 30,000 chunk added 18,743,296 B). Each chunk: its own size guard (+4.8 MB) and a time guard covering it, the chunks
after it and the check (500 ms). A skipped chunk stops the rest.

`judge <answers> c4`: one line per chunk (ms, scaled x1.70, band x1.2-x2.0, UNDER / NOT under 6 s; chunk 1 is marked
INSTRUMENTED and judged on its instrumented wall time), the CHUNK COST lines and the OVERALL line (all pass / only chunk 1
fails / other).

**CHUNK COST** (SR row 62a908b4 J1; it replaced FIRST-TOUCH, whose candidate cannot occur in this probe). For every
instrumented chunk, side by side: execution ms, planning ms, shared read, shared dirtied, shared written, WAL FPI, WAL bytes, link-index
growth. Plain chunks are listed with their time, WAL and index growth, outside the rule. An instrumented chunk is SLOW at
>= x2.0 the fastest instrumented chunk's execution time. A signal separates the slow from the fast chunks when every slow
value is >= x2.0 every fast value AND exceeds the largest fast value by a floor (read / dirtied / written 100 blocks, FPI 100,
WAL 1 MiB, index growth 81,920 B; planning: 25% of the slow-fast execution gap). "consistent with X" only when exactly one
signal separates, else UNTRACED. The judge never prints TRACED. C4.msg reads UNTRACED (shared read and shared dirtied both separate;
planning 15.0 vs 0.4 ms is under its floor).

## c5: four 2,500 chunks, all instrumented (ruling 8f61800e)

`probe-idx-c5-chunks-b2500-90k.sql`. c4 with: 10,000 planted NULL; shape b at `LIMIT 2500` (static rule: c3's `$c3b$`
with only `LIMIT 7500` -> `LIMIT 2500`, md5 of the result `ccd65f72`); all four chunks under
`EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON)`; heap and link-index bytes read after each chunk too; growth reserve
6,400,000 B (4 x 2,500 x 640) and 1,600,000 B a chunk. NULL 10,000 -> 7,500 -> 5,000 -> 2,500 -> 0, then the zero-NULL
check (judged with chunk 4). Nothing executes that c4 did not (only literals and two size reads already used): no new
pre-check.

`judge <answers> c5`: the c4 chunk lines and CHUNK COST; `OVERALL: PASS` only if every chunk's band top is under 6 s,
else `OVERALL: FAIL (...)` naming the failing or unmeasured chunks. PROBLEMS as c4, plus any chunk not instrumented.

PROBLEMS: a NULL count off the sequence (before or after any chunk), a chunk that updated other than 7,500, a skipped
chunk, chunk 1 not instrumented, the check not 0 NULL / 0 mismatched, the growth short, the stage partial.

`precheck` now prints c4's read-only statements only (each at most ACCESS SHARE on a real table; SR row e6c2ba4a P1: the
EXPLAINs of an UPDATE on a real table are gone).

## Send conditions (SR row 1e95cb8d, C1-C5)

- **C1** Before m1: s0's answer shows `lock_timeout 3s` and `statement_timeout 45s` (now refused inside the call and red in
  the judge), and the judge prints `s0: structure OK`.
- **C2** Each call is sent once. At most one re-send, and only of a call that answered `55P03` (lock timeout), at a
  quiet minute. **No re-send on a lost answer**: wait until no backend runs the call, read the after-state, and ask 247
  for the log line.
- **C3** Send at minutes **:30-:40 or :45-:59** UTC, never :17-:29 (the erase job at :23 reads links), not at :41, and not
  while the founder is hand-testing on keepr-test.
- **C4** One trivial timed read before s0 (a transport check). After any unanswered or failed call, read the activity and
  locks plus the after-state, then stop.
- **C5** `select extensions.pg_stat_statements_reset()` at the end of the batch, once every call has answered.

## Stop rules

- No `IDX-ANSWER` in the reply, or HTTP 200 / COMMITTED: stop and report.
- `main_err`, a REFUSED message, or `judge` PROBLEMS: stop and report.
- s0 not `structure OK`: send nothing else.

## Write list

`public.idxprobe4271_links` and `public.idxprobe4271_msgs` only. Both are created in the call and removed at rollback.

- No row of a real table is inserted, updated or deleted. The judge fails a call whose `pg_stat_xact_user_tables` shows
  another table.
- The DDL on the real table in s0/m1 is undone by its block's forced raise and again by the final raise.
- `session_replication_role` is not used; the static rule forbids it.

## How to read the result

`judge` prints the stages, then:

```
LOCK ESTIMATE at 153,386 links (hot cache): X s, range A-B s; ...
  components: SET NOT NULL, CREATE INDEX, recount, size-independent part (real run)
  with production links heap N pages (...): Y s           (--prod-links-pages N)
  BAND x1.2-x2.0 (...): P-Q s
  AFTER THE BACKFILL (...): window xR of the plain copy at the same size: Z s, band ...
BACKFILL ESTIMATE (20261220120000, the DO block's three statements) at 153,386 links (hot cache): S s ...
  the UPDATE alone: U s; WAL W MiB; links heap +H MiB; link indexes +I MiB; HOT h%
  BAND x1.2-x2.0 (cold pages, production heap shape): ...
```

- **130000 lock seconds**: the plain copy's window at 153,386 plus the size-independent part. The **AFTER THE BACKFILL**
  line is the one for sitting B: 130000 directly after 120000, with no vacuum between.
  - `--prod-links-pages 5966` scales SET NOT NULL and CREATE INDEX by production's heap pages over the copy's.
  - `--prod-msgs-mib` scales the recount by production's messages heap.
  - The x1.2-x2.0 band is the SR's: heap shape, cold reads of about 49 MB of links and 23 MB of messages on a
    small-tier disk.
- **120000 request seconds**: the backfill calls' three statements, extrapolated from 60,000 to 153,386 with the exponent
  of the two sizes (at least linear). Add the
  ledger INSERT and the COMMIT flush of the reported WAL, and read the band for cold pages.

### VACUUM between 097 and 101?

- **What it would buy**: after 120000 the links heap holds a dead version of nearly every link. A VACUUM before 130000
  would not shrink the heap (only empty tail pages are truncated), so SET NOT NULL still reads every page. CREATE INDEX
  and the recount would skip far fewer dead tuples. The AFTER THE BACKFILL factor measures the no-vacuum case.
- **The sender cannot run it**: VACUUM cannot run inside a transaction block, and the sender sends every file in one
  transaction.
- **What can be proposed instead (to 247)**: wait between 097 and 101 until `pg_stat_user_tables.last_autovacuum` for
  `cloud_message_links` is later than 097's commit. 153k dead rows pass autovacuum's threshold (50 + 20%) at once, and
  its naptime is one minute. This costs nothing to send. Proposing it is a list change, not this kit.

## What the probe cannot show

- **Cold cache**: the calls read pages they just wrote.
- **Production's machine**: its disk, its CPU and how busy it is. Its settings are matched only for the index build
  (serial, 32 MB).
- **Waits and flushes**: the wait to acquire locks (up to 3 s, with requests queueing behind), the ledger INSERT, the
  COMMIT flush.
- **Production's table shape**: real row widths, bloat and free space per page, which decide its HOT share. The copy's
  fillfactor 84 only approximates the page count. Committed old versions on production versus this transaction's own
  rows on the copy (the visibility path differs; index builds treat own-transaction dead versions differently from
  committed dead ones).
- **The backfill at 153,386 itself**: it does not fit the size cap. It is extrapolated from 30,000 and 60,000.
- **Foreign keys**: the copies have none, so the UPDATE skips the foreign-key trigger work production does for every
  updated row. That work is small, because the key columns do not change.
- **Calibration**: no copy against real table comparison; keepr-test has 0 links.
- **Temporary sort files** are outside `pg_database_size`.
- **The pre-checks' durations** (catalog reads, milliseconds) are not timed.
