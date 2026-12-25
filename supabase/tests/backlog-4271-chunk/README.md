# BACKLOG-4271: chunk cost of the 20261220120000 fill (phase 2)

Rolled-back calls for the hosted test database (keepr-test). They measure what the production fill chunk spends its time
on. Background is in rulings c80a0d69 (phase 1) and cd235973 (phase 2 go, production statistics), both pm_comments rows
on BACKLOG-4271.

**The SQL has never run anywhere.** No database was used to build this kit. s0 is its first execution, and every
expected time below is an estimate.

```
python3 -I chunk_cost.py                       write the call files and the proposed production chunk file
python3 -I chunk_cost.py check                 the files on disk equal what chunk_cost.py writes; the static rules
python3 -I chunk_cost.py read <saved output>   one table per call from the raw kt-sql output; exit 1 on a problem
python3 -I chunk_cost.py selftest [--control-green-ok]   16 planted texts, 6 planted answers; with the flag, exit 1
```

After changing `chunk_cost.py`, run `python3 -I supabase/tests/backlog-4263-sync2-t/gen.py`. Its `roles-report.txt` pins
the md5 of every `.sql` file in this folder, because the folder is listed in `roles.FOLDERS`.

## What production showed (cd235973, statistics only)

- The chunk UPDATE: 3 calls, 5,000 rows, 131,162 buffer hits against 11 reads, so the pages were not cold.
- About 6 WAL records a row (30,318 over 5,000 rows), so the updates were not HOT. The copy has one more expectation to
  test: a non-HOT update writes the heap record plus 4 index entries, because the partial removed index takes none for a
  live link. That is about 5 a row. What makes production's sixth record is UNTRACED.
- 4,295 full-page images and 17.5 MB of WAL.
- The full NULL count in the check block: about 0.7 s a chunk, inside the 3,000 ms window.

## Method

Each call is one transaction:

1. `SET LOCAL` statement_timeout 29s, lock_timeout 3s, idle_in_transaction_session_timeout 60s and
   stats_fetch_consistency none. The last one stops `pg_stat_checkpointer` reading as one cached snapshot for the whole
   transaction.
2. The 4271 test-database guard (the idx kit's).
3. One main DO block. It ends in an unconditional `RAISE EXCEPTION 'CHUNKCOST-ANSWER <json>'`, so everything rolls back.
   An error inside the measurement is recorded as `main_err`, and the answer still comes back. A statement timeout is
   not caught: no answer, nothing kept.

The main block:

- **Refuses** unless lock_timeout is 3s and statement_timeout is 29s, no `cc4271_` table exists, the links sort key
  column exists on the real table, and the database has room for the copies under the 246 MiB guard.
- **Builds the copies.**
  - `public.cc4271_links` is `LIKE cloud_message_links INCLUDING DEFAULTS` at the call's fillfactor (100, or 80 in h1),
    with sort_at made nullable. `public.cc4271_msgs` is `LIKE cloud_messages`, with a primary key.
  - Production's five link indexes before 130000 (20261203100000:125-132) are created on the empty copy, so they fill
    by random inserts during the load, as production's did through uploads. No FKs: PostgreSQL runs the fk-side RI
    check for rows inserted in the current transaction even when the keys are unchanged (ri_triggers.c, from the
    source, not run here). FKs on an in-transaction copy would therefore add cost production does not pay.
  - Load: 34,616 messages, then 90,000 links in 6 timed steps of 15,000 (ruling cd235973 (1)). A step runs only if it is
    predicted (last step x1.3) to end before 21 s, so at least 5 s are left for chunks. A short copy is reported
    (`build_stop`) and the reader flags it. The links are all sort_at NULL (the production state before the
    first chunk). Rows go in hash order, so keys and pages are random. Links are padded to about 25.5 a page, as
    production's 152,328 rows on 5,966 pages.
  - `ANALYZE` of the links copy WITHOUT sort_at (production's last autoanalyze predates the column), then of the
    messages copy.
  - Each step is timed (`build`).
- **Runs consecutive chunks**, which are kept, so each starts where the last ended, as production's would.
  - CURRENT is production's statement byte for byte: `backlog-4271-sw/gen.py` `chunk_ruled(n)`, names swapped (a
    static rule), under `EXPLAIN (ANALYZE, BUFFERS, WAL, TIMING OFF, FORMAT JSON)`. It is followed by production's
    count (`chunk-1250.sql` line 46, names swapped), timed separately.
  - `window_ms` is production's update_ms (from just before the UPDATE to the end of the count).
  - Recorded per chunk:
    - `update_ms`, `count_ms`, `window_ms`, `in_db_ms`;
    - n_tup_upd and n_tup_hot_upd deltas from `pg_stat_xact_user_tables` for the copy;
    - WAL records / FPI / bytes and shared hit / read / dirtied / written (from the plan root);
    - the WAL LSN delta, the checkpoints completed during the chunk, the count's blocks fetched / hit, heap and index
      sizes before and after;
    - plan node types, index names, fired triggers.
  - Before each chunk: a time guard (elapsed plus the predicted chunk, max(floor, last x1.5 + 100 ms), under 26 s) and
    a size guard (640 B a chunk link, under 246 MiB). A chunk that does not fit is not run, and `stop` says why.

**First chunk after a checkpoint versus later ones.** CHECKPOINT cannot be issued, and every page of a copy is written
by the call itself, after the last checkpoint. So a chunk shows full-page images only if a timed checkpoint
(checkpoint_timeout 300 s) completes during the call. The answer then shows `checkpoints` >= 1 on that chunk, and FPI on
the chunk after it. Otherwise FPI stays 0, and the measured cost is the floor without full-page images.

Each chunk's `dirtied` count is the number of pages a post-checkpoint chunk would have to log as images (production:
3,287 dirtied, 4,295 FPI, 5,000 rows). The gap between the measured floor and production's UPDATE time (mean 1,513 ms)
is the part no rolled-back call here can measure.

## Calls

Every call:

- **Locks:** ACCESS SHARE on `public.cloud_message_links` and `public.cloud_messages` (from CREATE TABLE ... LIKE and the
  meta counts), held to the end of the call. ACCESS EXCLUSIVE on the two `cc4271_` copies only, which nobody else sees.
  No DDL or DML on any real table (static rule: the real names occur only in the two LIKE clauses and the fixed meta
  reads).
- **Writes:** only the copies. Their files are removed at rollback.

| Send | Call | File | What it measures | Chunks | Expected (estimate) |
|---|---|---|---|---|---|
| 1 | s0 | `cc-s0.sql` | structure and the build, timed per step; a plain 250-link chunk, then an instrumented one. They are also the first and second chunk, so their difference is not only instrument overhead | 2 x 250 | 10-16 s |
| 2 | k1 | `cc-k1.sql` | CURRENT at 2,500, fillfactor 100 | up to 6 | 13-22 s |
| 3 | k2 | `cc-k2.sql` | CURRENT at 1,250 | up to 8 | 12-20 s |
| 4 | k3 | `cc-k3.sql` | CURRENT at 500 | up to 10 | 11-18 s |
| 5 | k4 | `cc-k4.sql` | CURRENT at 250 | up to 12 | 11-18 s |
| 6 | d1 | `cc-d1.sql` | production's order: 2,500 (full window) in a savepoint, rolled back; then 1,250 kept; then 1,250 chunks | 1 + up to 7 | 13-22 s |
| 7 | h1 | `cc-h1.sql` | CURRENT at 1,250 on a fillfactor-80 copy: HOT share and its cost | up to 8 | 12-20 s |
| 8 | x1 | `cc-x1.sql` | alternating CURRENT / PROPOSED (count before t0, null_after = before - updated) / PROPOSED with a ctid-join shape (no pkey lookup) | up to 12 (4 each) | 13-22 s |

Send order as above, one at a time. Stop unless s0 answers. If s0's `build.build_ms` is above 14 s, re-plan before k1:
the chunk budget is 26 s less the build. That makes 8 sends, then once on TEST: `select extensions.pg_stat_statements_reset()`.

Notes:

- h1 at fillfactor 80: a page holds about 20 links and room for about 5 more versions, so a fill of every row is at most
  about 25% HOT even with free space. The same bound holds on production.
- x1's ctid shape relies on a parameterized TID scan. The answer's plan nodes show whether the planner chose one.

## Reading an answer

Save the raw kt-sql output of each send (stdout, as printed) to a file, then:

```
python3 -I supabase/tests/backlog-4271-chunk/chunk_cost.py read <saved file>
```

It prints:

- the build (step times, pages, links a page, index bytes);
- one row per chunk: i, mode, limit, upd_ms, cnt_ms, win_ms, in_db, upd, hot, hot%, walrec/row, fpi, wal_kB, hit, read,
  dirt, wrt, ckpt, null_after;
- the plan shapes and the stop reason.

It also prints count ms a heap page beside production's 0.1158 (690.7 ms over 5,966 pages). That is the anchor between
the two instances: without it, a fast warm UPDATE here could not separate full-page images from a slower instance.

The answer shape was checked against a saved idx-kit answer (kt-sql stdout: the API's JSON wrapper around
`ERROR:  P0001: <MARK> {...}`, marker swapped).

It exits 1 on a PROBLEMS line: main_err, a copy not 90,000 / 90,000 NULL, a short chunk with NULLs left, a NULL count
off the sequence, a savepoint that did not restore, or no answer. Several outputs may be concatenated into one file.

## The production chunk file (moved to the sw kit)

The chunk request with the count before t0 is now `../backlog-4271-sw/chunk-500-pre.sql`, written by
`backlog-4271-sw/gen.py` `chunk_pre_file(500)` (ruling a5cd8ac1: 500 links). It replaces the earlier
`proposed/chunk-1250-pre.sql` of this kit. Against that file it differs in the LIMIT (500), the marker (`chunk4271bpre500`),
line 1 (it names the sw generator) and the wrap of one comment line; the statements are otherwise the same.
`chunk_cost.py`'s static rules read it from disk:

- the UPDATE is chunk-500's ruled statement, byte for byte;
- the NULL count runs once, before t0 and before the UPDATE, and no count follows the UPDATE;
- the 3,000 ms bound uses null_before - updated;
- the marker is on line 1 and ends within the first 900 bytes with the sender's prefix.

The release list is `../backlog-4272-release/RELEASE-LIST.txt` (gen_4271b.py). This kit's draft rollback list for
20261220130000, `DRAFT-ROLLBACK-LIST-130000.txt`, is written by that generator, never listed and never armed.

Concurrency: an upload that fills NULL keys between the count and the UPDATE makes null_after too high. A short chunk
then raises and rolls back, which fails closed.

## Phase 2 results (sent 2026-12-24, 05:35-05:36 UTC; answers read with `read`)

| call | update ms a chunk | count ms | HOT | WAL records a row |
|---|---|---|---|---|
| k1 2,500 | 178.2-223.9 | 23.2-24.8 | 0% | 6.1 |
| k2 1,250 | 41.6-51.9 | 22.7-23.4 | 0% | 6.1 |
| k3 500 | 16.1-21.6 | 22.3-23.1 | 0% | 6.0-6.1 |
| k4 250 | 9.8-15.4 | 23.0-27.9 | 0% | 6.0-6.1 |
| d1 2,500 rolled back, then 1,250 | 102.5; then 69.7-105.8 | 22.9-26.5 | 0% | 6.1-6.2 |
| h1 1,250, fillfactor 80 | 76.7-130.7 | 24.0-29.4 | 23.7-24.0% | 4.8-4.9 |
| x1 1,250 current / proposed / ctid | 50.4-71.8 / 61.6-66.4 / 53.9-70.8 | 22.5-26.1 | 0% | 6.1 |

- No full-page image in any chunk, and no checkpoint completed in any call.
- Non-HOT updates wrote about 6.1 WAL records a row on the copy too. The expected 5 (the heap and 4 index entries) was
  wrong; what makes the sixth record is UNTRACED.
- Per 500-link chunk (k3), the heap grew 20 pages and the indexes about 6 (pkey 2.2, uq 1.5, deal 1.9, owner 0.5,
  removed 0): about 214 kB.
- d1: the space the rolled-back chunk wrote was not reused by the chunks after it.

## Limits

- Pages are warm and written by the call. A rolled-back call cannot show production's full-page images, cold reads,
  hint-bit writes on committed rows or checkpoint timing.
- 90,000 links, not 153,527. The count scales with heap pages (about 3,530 here against 5,966), the UPDATE with the
  chunk size.
- Synthetic rows. Index leaf fill comes from random inserts, but production's sizes were not read.
- PostgreSQL 17.11 here against 17.6 on production.
- `chunk_cost.py` (check, selftest, its negative control) runs in `ci.yml`, part rest of "Harness Python Gates". The folder's role report
  (`backlog-4263-sync2-t/roles-report.txt`) and the repo-wide helper-name and cast checks cover it in CI.
