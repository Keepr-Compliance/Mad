# BACKLOG-4271: lock timing probe of migration 20261220130000

Rolled-back calls for the hosted test database. They measure how long `20261220130000` (link sort key NOT NULL, index,
list reader) holds ACCESS EXCLUSIVE on `public.cloud_message_links`, at the test database's own size and at production
size (153,386 links). Nothing here is sent by the generator; the calls are sent one at a time by the main session.

```
python3 -I probe_idx.py                      write the three call files
python3 -I probe_idx.py check                the files equal what probe_idx.py writes; the static rules
python3 -I probe_idx.py judge <answers> [s0|m1|m2 ...] [--prod-msgs-mib X]
python3 -I probe_idx.py selftest [--control-green-ok]
```

After changing `probe_idx.py`, run `python3 -I supabase/tests/backlog-4263-sync2-t/gen.py`: its `roles-report.txt` pins
the md5 of every `.sql` file in this folder (the folder is listed in `roles.FOLDERS`).

## What runs under the lock in 20261220130000

Migration md5 `00093db704d2857ef880667537bca0fc` (int-portal/checklist-templates-ai 6c58e2566).

| Lines | Statement | Lock | Size-dependent |
|---|---|---|---|
| 29 | `SET LOCAL lock_timeout = '3s'` | none | no |
| 31-77 | pre-check: two counts over the links (one joined to messages), catalog reads, the reader's settings recorded | ACCESS SHARE (blocks no read or upload) | yes, but **not under the lock** |
| 80 | `ALTER TABLE ... ALTER COLUMN sort_at SET NOT NULL`: **takes ACCESS EXCLUSIVE**, then scans every heap page | ACCESS EXCLUSIVE from here to COMMIT | yes (heap scan) |
| 81 | `CREATE INDEX cloud_message_links_deal_sort_idx ... (cloud_deal_id, sort_at DESC, cloud_message_id DESC) WHERE removed_at IS NULL`: non-unique, not CONCURRENTLY | held | yes (heap scan and sort) |
| 84-189 | GRANT CREATE to mcp_reader; SET ROLE; the reader replaced; REVOKE/GRANT on it; RESET ROLE; REVOKE CREATE | held (plus the reader's pg_proc row) | no |
| 191-228 | post-check DO block; its recount (lines 209-211) joins every link to its message | held | yes (the recount) |
| apply file | the ledger INSERT, then COMMIT (WAL flush) | held | the flush grows with the index |

No ANALYZE runs in the transaction (the header says it runs after commit, as its own statement). The production card's
"pre/post recounts under the lock" is half right: the pre-check counts run before line 80 under ACCESS SHARE.

## Method

Each call is one transaction: the test-database guard (the 4271 sw guard), then one main block that ends in an
unconditional `RAISE EXCEPTION 'IDX-ANSWER <json>'`, so everything rolls back.

- **Real run** (s0, m1). On the real table, with the rows the test database holds: the 130000 index dropped and
  `sort_at` made nullable (the state before 130000), the pre-check's settings lines run (so the post-check can compare),
  then lines 80 to the end of the migration executed **byte for byte**, one EXECUTE per statement, each timed. The two
  role switches are executed as `EXECUTE 'SET ROLE mcp_reader'` / `EXECUTE 'RESET ROLE'` (the statement without its
  `;` and the blank line before it, which the static rule adds back). Then a forced raise of that block restores the
  index, the NOT NULL and the reader, and releases the lock. This gives the size-independent part (lines 84-189 and the
  post-check minus its recount) and proves the extraction.
- **The test database is one migration past 130000.** `20261221100000` (BACKLOG-4275, committed and kept there)
  drops the 6-argument reader and creates a 7-argument one. So on the test database 130000's `CREATE OR REPLACE`
  creates the 6-argument reader anew (rolled back), the pre-check's settings lines find no reader, and the post-check
  raises on its reader items. The call catches that raise (only `raise_exception`), keeps the post-check's full time,
  and records the message. The judge accepts it only if the failed items are within `pre_read`, `reader body,
  settings, owner, grants` and `reader passes _mcp_reader_ok`, and the index definition the message carries is 130000's.
  On a database where the 6-argument reader is still at the 130000 body, the post-check must not raise at all.
  The calls refuse unless 130000 is in the ledger, its index exists and `sort_at` is NOT NULL; the restore is judged
  against the state read at the start of the call (both readers included).
- **Copies** (all calls). `public.idxprobe4271_links` / `public.idxprobe4271_msgs` are created in the transaction
  (`LIKE ... INCLUDING DEFAULTS`), loaded with the real rows, then grown with synthetic rows in ascending stages. At
  each stage the copy is put in the before-130000 state and the three size-dependent statements run, timed: line 80
  and line 81 and the post-check's recount, with only the table and index names changed. Changing the names back gives
  the migration's bytes (a static rule). The copies' files are removed at rollback, so no space or dead rows are left
  on the real tables, and no lock is taken on them beyond ACCESS SHARE.

Why not grow the real table (method A): rolled-back inserts leave dead rows and grown index files on the real table
until autovacuum, so later calls measure a bloated table, and the parent rows (about 59,000 messages and their five
indexes) do not fit the 250 MiB limit together with the links (estimate: about 280 MiB). Why not a temporary table
(method B as written): temporary tables use local buffers, are never logged and never build indexes in parallel, which
production's table is and does.

### Synthetic rows (key distribution)

- Links per message 2.6 (production 153,386 / 59,327): link *j* belongs to message `(j - 1) * 5 / 13 + 1`.
- 21 deals as production has. The largest holds 31,587 of 153,386 links (20.6%; production 31,853 = 20.8%, the only
  per-deal figure read); the rest of the weights are invented. Two links of one message never go to one deal (a
  sibling's pick is moved on), as the unique key `(cloud_message_id, cloud_deal_id)` requires; the judge checks it.
- `sort_at` is its message's key `coalesce(sent_at, received_at, created_at)`, as the writer sets it (the recount
  must be 0). Message times run over three years before 2026-12-01, squared toward the recent end; one in five at
  minute precision (ties inside a deal); one in ten with `received_at` instead of `sent_at`.
- One link in 7,500 removed (production: 20 of 153,386), so the partial predicate filters something.
- Rows are inserted in hash order, not key order: the sort gets no help from presorted input (conservative).
- Message rows are narrow (subject 21 chars, body 40 chars): about 340 bytes each. Production's are wider and
  unknown, which matters only for the recount (see "How to read the result").

## Calls, send order, expected time

| Call | File | Stages (total links in the copy) | Real run | Expected |
|---|---|---|---|---|
| s0 | `probe-idx-s0-structure.sql` | real rows; real + 2,000 | yes | 2 to 6 s |
| m1 | `probe-idx-m1-small.sql` | real rows; 20,000; 40,000; 80,000 | yes | 4 to 12 s |
| m2 | `probe-idx-m2-production.sql` | 153,386; 153,386 again (the window only) | no | 6 to 18 s |

**The SQL has never run anywhere**: no database was used to build this kit. s0 is its first execution, and
every expected time above is an estimate.

The task brief puts about 30,000 links on the test database; the production card (row a89b2feb, section 1) says the
committed 120000 and 130000 there ran on 0 links, and the 30,000 figure matches the rolled-back backfill timing call
(`backlog-4271-sw/harness.py` `TIMING_LINKS`). The calls read the count; stage sizes are totals either way (with 30,000
real links, m1's `20k` stage measures at 30,000).

Send **s0, then m1, then m2**, one at a time. After each, save the whole answer and run `judge`. Stop unless
`judge <answers> s0` prints `s0: structure OK`. Expected times are estimates, not measured.

Every call sets `statement_timeout 45s`, `lock_timeout 3s`, `idle_in_transaction_session_timeout 60s` first.

### Guards inside each call

- **Time**: before each grow step of 25,000 links and before each window, the call predicts the step from the last one
  (microseconds per link measured on the previous grow step; the next window as the last window times
  `(N_next / N_last)^1.25`) and stops growing or skips the window if the call would pass 38 s. A stop or skip is in
  the answer (`stop: time` / `skipped: time`) and the judge extrapolates from the sizes reached.
- The time guard extrapolates only from a window of at least 5,000 links (an empty or tiny window measures only fixed
  costs; extrapolating from it would stop all growth). `selftest` replays both guards in Python for 0 and 30,000 real
  links, and a control replays the old rule, which must stop growth.
- **Size**: before each grow step the call reads `pg_database_size` and predicts the step's growth from the bytes per
  link measured on the previous step, plus the index the window will build; it stops at 246 MiB (250 MiB less 4 MiB).
  The real rows are copied only if the database plus both real tables' heap and TOAST stays under 246 MiB.

### Stop rules

- No `IDX-ANSWER` in the reply, or HTTP 200 / COMMITTED: stop and report (a timeout gives no answer).
- `main_err` set, or `judge` prints PROBLEMS: stop and report; do not re-send without reading it.
- `real run: 55P03` (lock timeout): another session held the table; re-send once at a quiet minute.
- s0 not `structure OK`: do not send m1 or m2.

## Size estimate (peak database size)

Base 162 MiB (stated). The copies' files exist only during the call; at rollback they are removed and the database
returns to its size before the call.

Row widths (heap tuple header 32 bytes with the null bitmap, plus a 4-byte line pointer; 8,168 usable bytes a page):

| Object at 153,386 links (m2) | Arithmetic | MiB |
|---|---|---|
| links copy heap | 32 + 232 = 264 B, + 4 = 268 B; 30 rows a page; 153,386 / 30 = 5,113 pages | 39.9 |
| messages copy heap | 32 + 304 = 336 B, + 4 = 340 B; 24 rows a page; 58,995 messages / 24 = 2,459 pages | 19.2 |
| messages primary key | 28 B an entry, random order about 70% full; 58,995 x 28 / (8,168 x 0.7) = 289 pages | 2.3 |
| the built index | 48 B + 4 B an entry, fillfactor 90: 141 a page; 153,386 / 141 = 1,088 pages | 8.5 |
| **m2 peak** (one window) | 162 + 39.9 + 19.2 + 2.3 + 8.5 | **231.9** |
| m2 with the repeat window | + 8.5 (a dropped index's file stays until the transaction ends) | 240.4 |
| (not done) a 120,000 window in m2 as well | + 6.6 | 247.0: over the guard, so m2 has no 120k stage |
| m1 peak (80,000 links) | 162 + 32.0 (heap and key at 80k) + 7.8 (four built indexes, 140,000 entries) | about 202 |
| s0 peak | 162 + about 1 | about 163 |

Every figure is under the 250 MiB limit; the size guard stops growth at 246 MiB measured, so a wrong estimate gives a
smaller N (extrapolated, and said so), not a larger database. If the test database holds real links, the total stays
the same (targets are totals) and their real messages are copied as well (their size is read before copying).

**WAL** (not database size, but disk writes on the hosted test database): about 85-95 MiB for m2, about 45 MiB for m1,
1-2 MiB for s0 (heap and index pages of the copies, logged as production's table is). Every window reports its WAL.

## The probe's own lock footprint on the test database

- **s0 and m1, real run**: ACCESS EXCLUSIVE on `public.cloud_message_links` from the DROP INDEX to the forced raise
  of its block: the window at the test database's size plus three short reads (`ae_held_ms` in the answer). The
  committed 130000 apply took 1.00 s on 0 links including its pre-check, so expect well under 2 s. In the same span:
  the reader's pg_proc row and schema public's ACL row (GRANT/REVOKE CREATE). If the DROP INDEX has to wait, it waits
  up to 3 s (`lock_timeout`), and requests that arrive meanwhile queue behind it.
- **Who waits during that span**: uploads (the deal writer writes links), AI-app message list and get reads, the
  `cloud-blob-erase` job at minute :23 (its claim and scrub, `20261203100000`, read `cloud_message_links`), and any
  other lane's DDL on the table.
- **Every call, the whole call** (at most about 38 s by the guard, 45 s by the timeout): ACCESS SHARE on
  `cloud_message_links` and `cloud_messages` (the counts and the copy load). That blocks only ACCESS EXCLUSIVE
  requests: another lane's migration or DDL on those two tables waits until the call ends.
- The copy tables are invisible to other sessions (never committed).
- **Send at minutes :30-:40 or :45-:59** (clear of :17-:29 around the erase job at :23, and of :41).

## Write list

`public.idxprobe4271_links`, `public.idxprobe4271_msgs` (created in the call, removed at rollback). Nothing else: no
row of any real table is inserted, updated or deleted. The DDL on the real table (DROP INDEX, DROP NOT NULL, the
migration's statements) is undone by the block's forced raise and again by the final raise. The judge fails a call
whose `pg_stat_xact_user_tables` shows any other table written. `session_replication_role` is not used at all (no
parent rows are written, so no trigger or foreign key is involved); the static rule forbids it.

## How to read the result

`judge` prints, per call, the stages with the three timed statements, and then:

```
LOCK ESTIMATE at 153,386 links (hot cache): X.XX s, range A-B s; measured at 153,386 links (2 run(s), spread P%)
  components: SET NOT NULL a ms, CREATE INDEX b ms, recount c ms, size-independent part d ms (real run, median of 2)
  exponent (copy windows, N >= 10,000, k points): e, pairwise lo-hi
```

- **Lock seconds at 153k** = the copy window at 153,386 (mean of its two runs) + the size-independent part from the
  real runs. If m2 stopped below 153,386 (size or time guard), the line says `EXTRAPOLATED from N links with
  exponent e`, and the range uses the smallest and largest pairwise exponents.
- **Uncertainty stated**: the repeat spread at 153k and the pairwise exponent range. With at least 5,000 real links
  on the test database, a real/copy calibration factor is printed too; with fewer, the copy stands in for the table.
- `--prod-msgs-mib X`: scale the recount by production's `cloud_messages` heap size in MiB (a read-only
  `pg_relation_size` on production, not part of this kit); the synthetic messages are narrower than real ones.

## What the probe cannot show

- **Cold cache**: every page the window reads was just written by the call and is in memory. On production, pages
  not in memory are read from disk on top of the figure (the links heap twice, the messages heap once).
- **Production's machine and settings**: the answer carries the test database's `maintenance_work_mem`,
  `max_parallel_maintenance_workers`, `shared_buffers`, `wal_level`; production's are not read here.
- **The wait to acquire the lock** (up to 3 s, with requests queueing behind) and the **ledger INSERT and COMMIT**
  (the WAL flush; each window's WAL is reported).
- **Production's table shape**: bloat and dead rows in the links heap, real row widths, the messages heap width (see
  `--prod-msgs-mib`).
- **The copy is not the table**: it has no other indexes (none of the three statements uses them) and is freshly
  packed. With almost no real links on the test database there is no calibration.
- **The pre-check's duration** (before the lock, ACCESS SHARE): not timed.
- **The copies' rows are this transaction's own uncommitted rows**: the visibility check takes a slightly different
  path than for committed rows on production.
- A parallel index build's temporary sort files are outside `pg_database_size` (the size guard does not see them).
- On the test database, the reader block (lines 84-189) creates the 6-argument reader instead of replacing it;
  the time is milliseconds either way.
- The reader's page 1 is a sanity check: at 2,000 links a sequential scan is a fair plan, so the judge requires the
  new index only from 20,000 links. Both copies are ANALYZEd first (outside the timed window).
